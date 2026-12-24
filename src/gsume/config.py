"""Locations under GSUME_HOME and the config.toml file.

config.toml::

    [accounts]
    work = "you@example.com"

    [profiles.dev]
    account = "work"
    project = "my-project"

    [profiles.deploy]
    account = "work"
    project = "my-project"
    service_account = "deployer@my-project.iam.gserviceaccount.com"

    [settings]
    project_cache_ttl_hours = 24
    exclude_projects = ["sys-*"]
"""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from pathlib import Path

from gsume import environment, model, parsed
from gsume.errors import GsumeError
from gsume.fsutil import ensure_private_dir, write_private
from gsume.model import Alias, Email, ProfileName, Project, ProjectId, ServiceAccount
from gsume.parsed import Table

DEFAULT_CACHE_TTL_HOURS = 24.0
# Project IDs hidden from listings, the picker and completion. Apps Script
# creates a "sys-<digits>" project per script, which can bury the real ones.
DEFAULT_EXCLUDE_PROJECTS = ("sys-*",)

_NEW_CONFIG_HEADER = """\
# gsume configuration
#
# [accounts]           alias = "email"   (added by `gsume login <alias> <email>`)
# [profiles.<name>]    account = "<alias>", project = "<project id>"   (optional)
#                      service_account = "<address>" to act as a service account
"""


def home() -> Path:
    return environment.gsume_home_override() or Path.home() / ".config" / "gsume"


def config_path() -> Path:
    return home() / "config.toml"


def adc_dir() -> Path:
    return home() / "adc"


def cache_dir() -> Path:
    return home() / "cache" / "projects"


@dataclass(frozen=True)
class Profile:
    account: Alias
    project: ProjectId
    service_account: ServiceAccount | None = None


def _no_accounts() -> dict[Alias, Email]:
    return {}


def _no_profiles() -> dict[ProfileName, Profile]:
    return {}


@dataclass
class Config:
    path: Path
    accounts: dict[Alias, Email] = field(default_factory=_no_accounts)
    profiles: dict[ProfileName, Profile] = field(default_factory=_no_profiles)
    cache_ttl_seconds: float = DEFAULT_CACHE_TTL_HOURS * 3600
    exclude_projects: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_PROJECTS))

    def email(self, alias: Alias) -> Email:
        try:
            return self.accounts[alias]
        except KeyError:
            known = ", ".join(sorted(self.accounts)) or "(none)"
            raise GsumeError(
                f"unknown account '{alias}' (known: {known}). "
                f"Register it with: gsume login {alias} <email>"
            ) from None

    def is_excluded(self, project_id: ProjectId) -> bool:
        return any(fnmatch.fnmatchcase(project_id, pattern) for pattern in self.exclude_projects)

    def visible(self, projects: list[Project]) -> list[Project]:
        """``projects`` without the ones matching ``exclude_projects``.

        Exclusion only affects what is shown; an excluded project can still be
        switched to by giving its ID.
        """
        return [p for p in projects if not self.is_excluded(p.id)]


class _Reader:
    """Turns the parsed TOML into a Config, naming the file in every complaint."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def bad(self, message: str) -> GsumeError:
        return GsumeError(f"{self.path}: {message}")

    def table(self, data: Table, key: str, shape: str) -> Table:
        table = parsed.as_table(data.get(key, {}))
        if table is None:
            raise self.bad(f"[{key}] must be {shape}")
        return table

    def accounts(self, data: Table) -> dict[Alias, Email]:
        accounts: dict[Alias, Email] = {}
        for name, value in self.table(data, "accounts", 'a table of alias = "email"').items():
            if not isinstance(value, str):
                raise self.bad(f"accounts.{name} must be a string (an email address)")
            try:
                accounts[model.parse_alias(name)] = model.parse_email(value)
            except GsumeError as e:
                raise self.bad(str(e)) from None
        return accounts

    def profile(self, name: str, value: object, accounts: dict[Alias, Email]) -> Profile:
        entry = parsed.as_table(value)
        if entry is None:
            raise self.bad(f"profiles.{name} must be a table with 'account' and 'project'")
        account, project = entry.get("account"), entry.get("project")
        if not isinstance(account, str) or not isinstance(project, str):
            raise self.bad(f"profiles.{name} needs string values for 'account' and 'project'")
        acting_as = entry.get("service_account")
        if acting_as is not None and not isinstance(acting_as, str):
            raise self.bad(f"profiles.{name}.service_account must be a string")
        try:
            project_id = model.parse_project_id(project)
            service_account = None if acting_as is None else model.parse_service_account(acting_as)
        except GsumeError as e:
            raise self.bad(str(e)) from None
        if name in accounts:
            raise self.bad(f"profile '{name}' has the same name as an account alias")
        alias = next((known for known in accounts if known == account), None)
        if alias is None:
            raise self.bad(f"profiles.{name}.account refers to unknown account '{account}'")
        return Profile(account=alias, project=project_id, service_account=service_account)

    def profiles(self, data: Table, accounts: dict[Alias, Email]) -> dict[ProfileName, Profile]:
        profiles: dict[ProfileName, Profile] = {}
        for name, value in self.table(data, "profiles", "a table of tables").items():
            try:
                profile_name = model.parse_profile_name(name)
            except GsumeError as e:
                raise self.bad(str(e)) from None
            profiles[profile_name] = self.profile(name, value, accounts)
        return profiles

    def cache_ttl_seconds(self, settings: Table) -> float:
        ttl = settings.get("project_cache_ttl_hours", DEFAULT_CACHE_TTL_HOURS)
        if isinstance(ttl, bool) or not isinstance(ttl, int | float) or ttl < 0:
            raise self.bad("settings.project_cache_ttl_hours must be a non-negative number")
        return float(ttl) * 3600

    def exclude_projects(self, settings: Table) -> list[str]:
        if "exclude_projects" not in settings:
            return list(DEFAULT_EXCLUDE_PROJECTS)
        items = parsed.as_list(settings["exclude_projects"])
        patterns = [item for item in items or [] if isinstance(item, str) and item]
        if items is None or len(patterns) != len(items):
            raise self.bad("settings.exclude_projects must be a list of glob patterns (strings)")
        return patterns


def load_config() -> Config:
    path = config_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return Config(path=path)
    try:
        top = parsed.toml_table(raw.decode("utf-8"))
    except ValueError as e:  # not UTF-8, or not TOML
        raise GsumeError(f"cannot parse {path}: {e}") from None

    reader = _Reader(path)
    accounts = reader.accounts(top)
    settings = reader.table(top, "settings", "a table")
    return Config(
        path=path,
        accounts=accounts,
        profiles=reader.profiles(top, accounts),
        cache_ttl_seconds=reader.cache_ttl_seconds(settings),
        exclude_projects=reader.exclude_projects(settings),
    )


_TABLE_HEADER_RE = re.compile(r"^\s*\[")
_ACCOUNTS_HEADER_RE = re.compile(r"^\s*\[\s*accounts\s*\]\s*(#.*)?$")


def insert_account(text: str, alias: Alias, email: Email) -> str:
    """``text`` with ``alias = "email"`` added to its [accounts] table.

    The rest of the text, comments included, is kept as it is.
    """
    entry = f"{alias} = {parsed.toml_string(email)}"
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if _ACCOUNTS_HEADER_RE.match(line)), None)
    if start is None:
        if not lines:
            return f"{_NEW_CONFIG_HEADER}\n[accounts]\n{entry}\n"
        # Top-level tables can follow any table, so appending is always valid.
        return "\n".join([*lines, "", "[accounts]", entry]) + "\n"
    end = next(
        (i for i in range(start + 1, len(lines)) if _TABLE_HEADER_RE.match(lines[i])),
        len(lines),
    )
    insert_at = end
    while insert_at > start + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines.insert(insert_at, entry)
    return "\n".join(lines) + "\n"


def _has_account(text: str, alias: Alias, email: Email) -> bool:
    try:
        accounts = parsed.as_table(parsed.toml_table(text).get("accounts"))
    except ValueError:
        return False
    return accounts is not None and accounts.get(alias) == email


def register_account(alias: Alias, email: Email) -> bool:
    """Record ``alias -> email`` in config.toml. Returns True if the file changed.

    The file is edited as text so comments and formatting survive; the result
    is re-parsed before it replaces the original.
    """
    config = load_config()
    if config.accounts.get(alias) == email:
        return False
    if alias in config.accounts:
        raise GsumeError(
            f"account '{alias}' is already registered as {config.accounts[alias]} "
            f"in {config.path}; edit that file to change it"
        )
    if alias in config.profiles:
        raise GsumeError(f"'{alias}' is already used as a profile name in {config.path}")

    path = config.path
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    new_text = insert_account(text, alias, email)
    if not _has_account(new_text, alias, email):
        raise GsumeError(
            f"could not add the account to {path} automatically; "
            f"add this line to its [accounts] table: {alias} = {parsed.toml_string(email)}"
        )
    ensure_private_dir(home())
    write_private(path, new_text)
    return True
