"""gsume-core: the program behind the `gsume` shell function.

Each command returns an Outcome; `main` hands it to `outcome.deliver`, the
only code that writes standard output. What a command tells the user while it
works goes through gsume.console to standard error.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import dataclass
from importlib import resources

from gsume import (
    __version__,
    adc,
    config,
    console,
    environment,
    login,
    model,
    outcome,
    picker,
    projects,
    shellenv,
)
from gsume.config import Config
from gsume.errors import GsumeError
from gsume.model import Alias, Project, ProjectId, ServiceAccount
from gsume.outcome import Outcome

USAGE = """\
usage: gsume <account> <project>   switch this shell to the account and project
       gsume <profile>             switch to a profile from config.toml
       gsume <account>             choose one of the account's projects
       gsume                       choose from all accounts and projects
       gsume ... --as <service-account>
                                   also act as that service account (impersonation)
       gsume -u, --unset           unset everything gsume exported
       gsume -l, --list            show accounts, cached projects and the current state
       gsume -l <word>             show only projects whose ID or name contains <word>
       gsume login <account> [email] [--force]
                                   log in once per account (opens a browser)
       gsume refresh [account ...] re-fetch the cached project lists
       gsume -h, --help | -V, --version

setup: add this line to ~/.zshrc (or ~/.bashrc with `bash`):
       eval "$(gsume-core shell-init zsh)"
"""

SHELLS = ("zsh", "bash")
CANCELLED = 130
USAGE_ERROR = 2


def _count(n: int) -> str:
    return f"{n} project" if n == 1 else f"{n} projects"


def _usage_error(message: str) -> Outcome:
    console.info(message)
    console.write(USAGE)
    return Outcome.failed(USAGE_ERROR)


def _first_option(args: list[str]) -> str | None:
    return next((arg for arg in args if arg.startswith("-")), None)


# --- switching ---------------------------------------------------------------


def _switch(
    cfg: Config, alias: Alias, project: ProjectId, service_account: ServiceAccount | None
) -> Outcome:
    email = cfg.email(alias)
    if service_account is None:
        adc_file = adc.ensure_project_adc(alias, project)
    else:
        adc_file = adc.ensure_impersonated_adc(alias, project, service_account)
    cached = projects.read_cache(alias, email)
    if cached is not None and project not in cached.ids():
        console.info(
            f"note: '{project}' is not in the cached project list of '{alias}' "
            f"(refresh it with: gsume refresh {alias})"
        )
    if service_account is None:
        console.info(f"{alias} / {project}  ({email})")
    else:
        console.info(f"{alias} / {project} as {service_account}  (through {email})")
    return Outcome.shell(shellenv.render_switch(alias, email, project, adc_file, service_account))


@dataclass(frozen=True)
class Choice:
    """An entry of the picker: where it switches to, and a note to show."""

    alias: Alias
    project: ProjectId
    note: str
    service_account: ServiceAccount | None = None


def _target(profile: config.Profile) -> str:
    target = f"{profile.account} / {profile.project}"
    return target if profile.service_account is None else f"{target} as {profile.service_account}"


def _profile_choices(cfg: Config) -> list[Choice]:
    return [
        Choice(profile.account, profile.project, f"profile: {name}", profile.service_account)
        for name, profile in sorted(cfg.profiles.items())
        if adc.has_account_adc(profile.account)
    ]


def _account_choices(cfg: Config, aliases: list[Alias]) -> tuple[list[Choice], int, int]:
    """The visible projects of ``aliases``, plus how many were hidden and how many lists failed."""
    choices: list[Choice] = []
    hidden = failures = 0
    for alias in aliases:
        if not adc.has_account_adc(alias):
            console.info(f"skipping '{alias}': not logged in (gsume login {alias})")
            continue
        try:
            cache = projects.get(alias, cfg.accounts[alias], cfg.cache_ttl_seconds)
        except GsumeError as e:
            console.info(f"skipping '{alias}': {e}")
            failures += 1
            continue
        shown = cfg.visible(cache.projects)
        hidden += len(cache.projects) - len(shown)
        choices += [Choice(alias, project.id, project.name) for project in shown]
    return choices, hidden, failures


def _pick(cfg: Config, only_alias: Alias | None, service_account: ServiceAccount | None) -> Outcome:
    if only_alias is not None:
        cfg.email(only_alias)
        adc.load_account_adc(only_alias)
        choices, hidden, failures = _account_choices(cfg, [only_alias])
    else:
        if not cfg.accounts:
            raise GsumeError("no accounts yet. Start with: gsume login <account> <email>")
        choices, hidden, failures = _account_choices(cfg, sorted(cfg.accounts))
        choices = _profile_choices(cfg) + choices

    if not choices:
        if failures:
            raise GsumeError("could not get a project list for any account")
        if hidden:
            raise GsumeError(
                f"nothing to choose from: all {_count(hidden)} are hidden by "
                f"exclude_projects in {cfg.path}"
            )
        raise GsumeError("nothing to choose from: no logged-in account has visible projects")

    alias_width = max(len(choice.alias) for choice in choices)
    project_width = max(len(choice.project) for choice in choices)
    lines = [
        f"{choice.alias:<{alias_width}}  {choice.project:<{project_width}}  {choice.note}".rstrip()
        for choice in choices
    ]
    index = picker.choose(lines)
    if index is None:
        return Outcome.failed(CANCELLED)
    chosen = choices[index]
    # An explicit --as wins over the service account of a chosen profile.
    return _switch(cfg, chosen.alias, chosen.project, service_account or chosen.service_account)


def _split_as(args: list[str]) -> tuple[list[str], ServiceAccount | None]:
    """Take `--as <address>` (or `--as=<address>`) out of ``args``."""
    rest: list[str] = []
    given: str | None = None
    words = iter(args)
    for word in words:
        if word == "--as":
            given = next(words, None)
            if given is None:
                raise GsumeError(
                    "--as needs a service account address, "
                    "like --as NAME@PROJECT.iam.gserviceaccount.com"
                )
        elif word.startswith("--as="):
            given = word.removeprefix("--as=")
        else:
            rest.append(word)
    return rest, None if given is None else model.parse_service_account(given)


def _cmd_switch(args: list[str]) -> Outcome:
    """`gsume`, `gsume <account>`, `gsume <profile>` and `gsume <account> <project>`."""
    args, service_account = _split_as(args)
    option = _first_option(args)
    if option is not None:
        return _usage_error(f"unknown option: {option}")
    cfg = config.load_config()
    if not args:
        return _pick(cfg, None, service_account)
    if len(args) == 1:
        return _switch_by_name(cfg, args[0], service_account)
    if len(args) == 2:
        alias, project = model.parse_alias(args[0]), model.parse_project_id(args[1])
        return _switch(cfg, alias, project, service_account)
    return _usage_error("too many arguments")


def _switch_by_name(cfg: Config, word: str, service_account: ServiceAccount | None) -> Outcome:
    profile = next((p for name, p in cfg.profiles.items() if name == word), None)
    if profile is not None:
        # An explicit --as wins over the profile's own service account.
        acting_as = service_account or profile.service_account
        return _switch(cfg, profile.account, profile.project, acting_as)
    alias = next((known for known in cfg.accounts if known == word), None)
    if alias is not None:
        return _pick(cfg, alias, service_account)
    known = ", ".join(sorted([*cfg.accounts, *cfg.profiles])) or "(none)"
    raise GsumeError(f"'{word}' is neither an account nor a profile (known: {known})")


def _cmd_unset(_args: list[str]) -> Outcome:
    return Outcome.shell(shellenv.render_unset())


# --- listing -----------------------------------------------------------------


def _format_age(seconds: float) -> str:
    if seconds < 90:
        return "just now"
    if seconds < 90 * 60:
        return f"{round(seconds / 60)}m ago"
    if seconds < 36 * 3600:
        return f"{round(seconds / 3600)}h ago"
    return f"{round(seconds / 86400)}d ago"


def _matches(project: Project, word: str) -> bool:
    needle = word.casefold()
    return needle in project.id.casefold() or needle in project.name.casefold()


def _project_lines(alias: Alias, shown: list[Project], target: str | None) -> list[str]:
    width = max(len(project.id) for project in shown)
    return [
        f"{'*' if target == shellenv.profile_label(alias, project.id) else ' '} "
        f"{project.id:<{width}}  {project.name}".rstrip()
        for project in shown
    ]


Listing = tuple[list[Project], int]
"""An account's visible cached projects, and how many more are hidden."""


def _account_state(cfg: Config, alias: Alias, cache: projects.ProjectCache | None) -> str:
    if not adc.has_account_adc(alias):
        return f"not logged in (gsume login {alias})"
    if cache is None:
        return "logged in, projects not cached (gsume refresh)"
    shown = cfg.visible(cache.projects)
    hidden = len(cache.projects) - len(shown)
    hidden_note = f", {hidden} hidden" if hidden else ""
    expired = ", expired" if cache.age() > cfg.cache_ttl_seconds else ""
    return (
        f"logged in, {_count(len(shown))}{hidden_note} (cached {_format_age(cache.age())}{expired})"
    )


def _accounts_section(
    cfg: Config, active: environment.ActiveSwitch | None
) -> tuple[list[str], dict[Alias, Listing]]:
    lines = ["", "Accounts:"]
    if not cfg.accounts:
        lines.append("  (none)  add one with: gsume login <account> <email>")
    width = max((len(alias) for alias in cfg.accounts), default=0)
    listings: dict[Alias, Listing] = {}
    for alias, email in sorted(cfg.accounts.items()):
        cache = projects.read_cache(alias, email)
        if cache is not None:
            shown = cfg.visible(cache.projects)
            listings[alias] = (shown, len(cache.projects) - len(shown))
        marker = "*" if active is not None and email == active.account else " "
        lines.append(f"{marker} {alias:<{width}}  {email}  {_account_state(cfg, alias, cache)}")
    return lines, listings


def _profiles_section(cfg: Config, label: str | None) -> list[str]:
    if not cfg.profiles:
        return []
    width = max(len(name) for name in cfg.profiles)
    lines = ["", "Profiles:"]
    for name, profile in sorted(cfg.profiles.items()):
        own = shellenv.profile_label(profile.account, profile.project, profile.service_account)
        lines.append(f"{'*' if label == own else ' '} {name:<{width}}  {_target(profile)}")
    return lines


def _list_everything(cfg: Config) -> Outcome:
    active = environment.active_switch()
    label = active.label if active else None
    if active is None:
        lines = ["Current shell: (not switched)"]
    else:
        lines = [
            f"Current shell: {active.label}  ({active.account or '?'} / {active.project or '?'})"
        ]
    account_lines, listings = _accounts_section(cfg, active)
    lines += account_lines
    lines += _profiles_section(cfg, label)
    for alias, (shown, hidden) in listings.items():
        if shown:
            hidden_note = f", {hidden} hidden" if hidden else ""
            lines += ["", f"Projects of {alias} (cached{hidden_note}):"]
            lines += _project_lines(alias, shown, active.target if active else None)
    if any(hidden for _shown, hidden in listings.values()):
        patterns = ", ".join(f'"{pattern}"' for pattern in cfg.exclude_projects)
        lines += [
            "",
            f"Hidden projects match exclude_projects = [{patterns}] ([settings] in {cfg.path}).",
        ]
    return Outcome.text("\n".join(lines) + "\n")


def _list_matching(cfg: Config, word: str) -> Outcome:
    """`gsume -l <word>`: cached, non-excluded projects whose ID or name contains ``word``."""
    active = environment.active_switch()
    target = active.target if active else None
    sections: list[str] = []
    hidden_matches = 0
    for alias, email in sorted(cfg.accounts.items()):
        cache = projects.read_cache(alias, email)
        if cache is None:
            if adc.has_account_adc(alias):
                console.info(f"{alias}: projects not cached (gsume refresh {alias})")
            continue
        visible = cfg.visible(cache.projects)
        matching = [project for project in visible if _matches(project, word)]
        hidden_matches += sum(
            1 for p in cache.projects if cfg.is_excluded(p.id) and _matches(p, word)
        )
        if matching:
            header = f"Projects of {alias} matching '{word}' ({len(matching)} of {len(visible)}):"
            sections.append("\n".join([header, *_project_lines(alias, matching, target)]) + "\n")
    if sections:
        return Outcome.text("\n".join(sections))
    hint = (
        f" ({_count(hidden_matches)} hidden by exclude_projects would match)"
        if hidden_matches
        else ""
    )
    console.info(f"no cached project matches '{word}'{hint}")
    return Outcome.failed(1)


def _cmd_list(args: list[str]) -> Outcome:
    option = _first_option(args)
    if option is not None:
        return _usage_error(f"unknown option: {option}")
    if len(args) > 1:
        return _usage_error("usage: gsume -l [word]")
    cfg = config.load_config()
    return _list_matching(cfg, args[0]) if args else _list_everything(cfg)


# --- other commands ----------------------------------------------------------


def _cmd_refresh(args: list[str]) -> Outcome:
    cfg = config.load_config()
    targets = [model.parse_alias(arg) for arg in args] or sorted(cfg.accounts)
    if not targets:
        raise GsumeError("no accounts yet. Start with: gsume login <account> <email>")
    for alias in targets:
        cfg.email(alias)
    status = 0
    for alias in targets:
        try:
            cache = projects.fetch(alias, cfg.accounts[alias])
        except GsumeError as e:
            console.info(f"{alias}: {e}")
            status = 1
            continue
        console.info(f"{alias}: {_count(len(cache.projects))}")
    return Outcome.failed(status) if status else Outcome()


def _cmd_login(args: list[str]) -> Outcome:
    force = "--force" in args
    positional = [arg for arg in args if arg != "--force"]
    if _first_option(positional) is not None or not 1 <= len(positional) <= 2:
        return _usage_error("usage: gsume login <account> [email] [--force]")
    alias = model.parse_alias(positional[0])
    given = model.parse_email(positional[1]) if len(positional) == 2 else None
    email = login.run_login(alias, given, force=force)
    try:
        cache = projects.fetch(alias, email)
        console.info(f"{_count(len(cache.projects))} visible. Switch with: gsume {alias} <project>")
    except GsumeError as e:
        console.info(f"warning: login succeeded, but the project list could not be fetched: {e}")
    return Outcome()


def _cmd_shell_init(args: list[str]) -> Outcome:
    if len(args) != 1 or args[0] not in SHELLS:
        return _usage_error(f"usage: gsume-core shell-init {{{'|'.join(SHELLS)}}}")
    files = resources.files("gsume") / "shell"
    wrapper = (files / "wrapper.sh").read_text(encoding="utf-8")
    completion = (files / f"completion.{args[0]}").read_text(encoding="utf-8")
    return Outcome.text(f"{wrapper}\n{completion}")


def _candidate(name: str, description: str, *, describe: bool) -> str:
    if not describe:
        return name
    # zsh's _describe format: ':' separates the name from its description.
    escaped = name.replace("\\", "\\\\").replace(":", "\\:")
    return f"{escaped}:{description}" if description else escaped


def _candidates(cfg: Config, kind: str, account: str | None) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if kind in ("accounts", "targets"):
        found += sorted(cfg.accounts.items())
    if kind in ("profiles", "targets"):
        found += [(name, _target(profile)) for name, profile in sorted(cfg.profiles.items())]
    alias = next((known for known in cfg.accounts if known == account), None)
    if kind == "projects" and alias is not None:
        cache = projects.read_cache(alias, cfg.accounts[alias])
        found += [(p.id, p.name) for p in cfg.visible(cache.projects if cache else [])]
    return found


def _cmd_complete(args: list[str]) -> Outcome:
    """Candidates for shell completion. Reads only local files; never fails loudly."""
    describe = "--describe" in args
    words = [arg for arg in args if arg != "--describe"]
    try:
        cfg = config.load_config()
    except GsumeError:
        return Outcome()
    kind = words[0] if words else ""
    account = words[1] if len(words) == 2 else None
    lines = [
        _candidate(name, description, describe=describe)
        for name, description in _candidates(cfg, kind, account)
    ]
    return Outcome.text("".join(f"{line}\n" for line in lines))


def _cmd_help(_args: list[str]) -> Outcome:
    return Outcome.text(USAGE)


def _cmd_version(_args: list[str]) -> Outcome:
    return Outcome.text(f"gsume {__version__}\n")


# --- entry point -------------------------------------------------------------

Command = Callable[[list[str]], Outcome]

_COMMANDS: dict[str, Command] = {
    **dict.fromkeys(("-h", "--help", "help"), _cmd_help),
    **dict.fromkeys(("-V", "--version"), _cmd_version),
    **dict.fromkeys(("-u", "--unset", "unset"), _cmd_unset),
    **dict.fromkeys(("-l", "--list", "list"), _cmd_list),
    "login": _cmd_login,
    "refresh": _cmd_refresh,
    "shell-init": _cmd_shell_init,
    "complete": _cmd_complete,
}


def run(args: list[str]) -> Outcome:
    """Run one command line and return what it produced."""
    command = _COMMANDS.get(args[0]) if args else None
    try:
        return command(args[1:]) if command else _cmd_switch(args)
    except GsumeError as e:
        console.info(f"error: {e}")
        return Outcome.failed(1)
    except KeyboardInterrupt:
        console.write("\n")
        return Outcome.failed(CANCELLED)


def main(argv: list[str] | None = None) -> int:
    return outcome.deliver(run(list(sys.argv[1:] if argv is None else argv)))
