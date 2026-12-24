"""Properties that must hold for any input, checked with generated examples.

The example-based tests say "this input gives that output". These say "no
input can break this promise", and let Hypothesis look for one that does.
"""

from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from unittest import mock

import pytest
from conftest import (
    DEPLOYER,
    PERSONAL,
    SHELL_ARGS,
    WORK,
    WORK_ALIAS,
    Sandbox,
    decided,
    fake_adc,
    require_shell,
)
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from gsume import adc, cli, config, model, shellenv
from gsume.environment import MANAGED_VARS
from gsume.errors import GsumeError
from gsume.parsed import Table
from gsume.shellenv import EVAL_MARKER

# Anything an environment variable can hold: no NUL, and encodable as UTF-8.
VALUES = st.text(
    alphabet=st.characters(exclude_characters="\x00", exclude_categories=["Cs"]), max_size=60
)
# What a switch decides: every managed variable gets a value or is unset.
STATES = st.fixed_dictionaries({name: st.none() | VALUES for name in MANAGED_VARS})

# Values a shell would mangle or run if they were not quoted.
AWKWARD_VALUES = [
    "",
    "two words",
    "it's",
    'say "hi"',
    "'; touch pwned; '",
    "$(touch pwned)",
    "`touch pwned`",
    "; touch pwned;",
    "> pwned",
    "$HOME ${PATH}",
    "line one\nline two",
    "trailing newline\n",
    "back\\slash\\",
    "!history ~tilde *glob? [a-z] {a,b}",
    "# not a comment",
    "-n",
    "tab\there",
    "\r\x1b[31m",
    "\u65e5\u672c\u8a9e \U0001f600",
]

ALIASES = st.from_regex(r"[a-z][a-z0-9_-]{0,8}", fullmatch=True).filter(
    lambda name: name not in model.RESERVED_NAMES
)
EMAILS = st.from_regex(
    r"[a-z0-9][a-z0-9._%+-]{0,7}@[a-z0-9][a-z0-9-]{0,7}\.(com|org)", fullmatch=True
)
PROJECT_IDS = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9.:_-]{0,30}", fullmatch=True)
SERVICE_ACCOUNTS = st.from_regex(
    r"[a-z0-9][a-z0-9._-]{0,20}@[a-z0-9][a-z0-9.-]{0,20}\.gserviceaccount\.com", fullmatch=True
)


# --- shell code ---------------------------------------------------------------


@given(state=STATES)
def test_shell_code_parses_back_to_the_same_state(state: dict[str, str | None]) -> None:
    assert decided(shellenv.render_environment(state)) == state


@given(names=st.sets(st.sampled_from(MANAGED_VARS), max_size=len(MANAGED_VARS) - 1))
def test_shell_code_must_decide_every_managed_variable(names: set[str]) -> None:
    with pytest.raises(ValueError, match="every managed variable"):
        shellenv.render_environment(dict.fromkeys(names, "x"))


def test_shell_code_cannot_name_other_variables() -> None:
    state = {**dict.fromkeys(MANAGED_VARS, "x"), "PATH": "/tmp"}
    with pytest.raises(ValueError, match="only those"):
        shellenv.render_environment(state)


@given(
    alias=ALIASES,
    email=EMAILS,
    project=PROJECT_IDS,
    path=VALUES,
    service_account=st.none() | SERVICE_ACCOUNTS,
)
def test_a_switch_decides_every_variable(
    alias: str, email: str, project: str, path: str, service_account: str | None
) -> None:
    acting_as = None if service_account is None else model.parse_service_account(service_account)
    code = shellenv.render_switch(
        model.parse_alias(alias),
        model.parse_email(email),
        model.parse_project_id(project),
        Path(path),
        acting_as,
    )

    state = decided(code)
    assert set(state) == set(MANAGED_VARS)
    assert state["CLOUDSDK_CORE_ACCOUNT"] == email
    assert state["GOOGLE_APPLICATION_CREDENTIALS"] == str(Path(path))
    assert state["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"] == service_account
    # A quota project goes with user credentials only.
    assert state["GOOGLE_CLOUD_QUOTA_PROJECT"] == (project if service_account is None else None)


# Prints the managed variables of its own environment as JSON.
DUMP = (
    "import json, os, sys; "
    f"json.dump({{name: os.environ.get(name) for name in {list(MANAGED_VARS)!r}}}, sys.stdout)"
)


def eval_in_shell(shell: str, *codes: str) -> dict[str, str | None]:
    """Eval each of ``codes`` in turn in one real shell, the way the wrapper does.

    The shell starts with every managed variable already set to "stale", as
    if left by an earlier switch. Returns the managed variables a child
    process then sees. Fails if the shell printed anything, or created a file
    in its (empty) working directory: either would mean part of a value ran
    as a command.
    """
    with tempfile.TemporaryDirectory() as tmp:
        for number, code in enumerate(codes):
            (Path(tmp) / f"code{number}").write_text(code, encoding="utf-8")
        workdir = Path(tmp) / "empty"
        workdir.mkdir()
        script = "".join(f'eval "$(cat ../code{number})"; ' for number in range(len(codes)))
        result = subprocess.run(
            [
                *SHELL_ARGS[shell],
                "-c",
                script + 'exec "$1" -c "$2"',
                "eval-check",
                sys.executable,
                DUMP,
            ],
            cwd=workdir,
            env={**os.environ, **dict.fromkeys(MANAGED_VARS, "stale")},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        leftovers = [path.name for path in workdir.iterdir()]
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert leftovers == []
    exports: dict[str, str | None] = json.loads(result.stdout)
    return exports


@pytest.mark.e2e
@pytest.mark.parametrize("shell", ["zsh", "bash", "sh"])
@pytest.mark.parametrize("value", AWKWARD_VALUES)
def test_real_shells_read_awkward_values_back_unchanged(shell: str, value: str) -> None:
    require_shell(shell)
    state: dict[str, str | None] = dict.fromkeys(MANAGED_VARS, value)
    assert eval_in_shell(shell, shellenv.render_environment(state)) == state


@pytest.mark.e2e
@pytest.mark.parametrize("shell", ["zsh", "bash", "sh"])
@settings(max_examples=50)
@given(before=STATES, after=STATES)
def test_real_shells_end_up_in_exactly_the_last_state(
    shell: str, before: dict[str, str | None], after: dict[str, str | None]
) -> None:
    """Whatever was set before, the environment is what the last switch decided."""
    require_shell(shell)
    codes = [shellenv.render_environment(state) for state in (before, after)]
    assert eval_in_shell(shell, *codes) == after


# --- names --------------------------------------------------------------------


@given(text=st.one_of(st.text(max_size=80), ALIASES, PROJECT_IDS))
def test_a_parsed_name_is_safe_as_a_file_name_and_a_shell_word(text: str) -> None:
    base = Path("/base")
    for parse in (model.parse_alias, model.parse_profile_name, model.parse_project_id):
        try:
            name = parse(text)
        except GsumeError:
            continue
        assert name == text
        assert (base / f"{name}.json").parent == base
        assert (base / name).parent == base
        assert not name.startswith(("-", "."))
        assert shlex.quote(name) == name


# How google-auth finds the service account in the URL of an impersonated ADC
# file (impersonated_credentials.Credentials.from_impersonated_service_account_info).
def target_principal(url: str) -> str:
    return url[url.rfind("/") + 1 : url.find(":generateAccessToken")]


@given(text=st.one_of(st.text(max_size=80), SERVICE_ACCOUNTS, EMAILS))
def test_a_parsed_service_account_is_safe_in_a_path_a_shell_and_a_url(text: str) -> None:
    try:
        service_account = model.parse_service_account(text)
    except GsumeError:
        return
    assert service_account == text
    base = Path("/base")
    assert (base / f"{service_account}.json").parent == base
    assert not service_account.startswith(("-", "."))
    assert shlex.quote(service_account) == service_account
    url = adc.impersonation_url("googleapis.com", service_account)
    assert target_principal(url) == service_account
    assert url.startswith("https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/")


@given(text=st.one_of(st.text(max_size=80), EMAILS))
def test_a_parsed_email_is_one_plain_shell_word(text: str) -> None:
    try:
        email = model.parse_email(text)
    except GsumeError:
        return
    assert email == text
    assert shlex.quote(email) == email
    assert not email.startswith("-")


# --- config.toml --------------------------------------------------------------

COMMENTS = st.from_regex(r"# [ -~]{0,20}", fullmatch=True)
HEADERS = st.sampled_from(["[accounts]", "  [accounts]", "[ accounts ]", "[accounts]  # mine"])


@st.composite
def account_tables(draw: st.DrawFn) -> list[str]:
    entries = draw(st.dictionaries(ALIASES, EMAILS, max_size=3))
    lines = [draw(HEADERS)]
    for alias, email in entries.items():
        lines.append(f'{alias} = "{email}"' + draw(st.sampled_from(["", "  # note"])))
        lines += draw(st.lists(st.sampled_from(["", "# between entries"]), max_size=1))
    return lines


OTHER_TABLES = st.sampled_from(
    [
        ["[settings]", "project_cache_ttl_hours = 1"],
        ["[settings]", "exclude_projects = [", '  "sys-*",', '  "tmp-*",', "]"],
        ["[profiles.dev]", 'account = "work"', 'project = "my-project"'],
        ["[profiles.a-b]", "account = 'work'", 'project = "example.com:my-project"'],
    ]
)


@st.composite
def config_texts(draw: st.DrawFn) -> str:
    """config.toml files as people write them: tables in any order, comments, blank lines."""
    tables = draw(st.lists(OTHER_TABLES, max_size=3, unique_by=lambda table: table[0]))
    if draw(st.booleans()):
        tables.insert(draw(st.integers(0, len(tables))), draw(account_tables()))
    lines: list[str] = draw(st.lists(COMMENTS, max_size=2))
    for table in tables:
        lines += draw(st.lists(st.sampled_from(["", "# a comment"]), max_size=2))
        lines += table
    lines += draw(st.lists(st.just(""), max_size=2))
    return "\n".join(lines) + draw(st.sampled_from(["", "\n"]))


def is_subsequence(needles: list[str], haystack: list[str]) -> bool:
    remaining = iter(haystack)
    return all(needle in remaining for needle in needles)


@given(text=config_texts(), alias=ALIASES, email=EMAILS)
def test_adding_an_account_changes_nothing_else(text: str, alias: str, email: str) -> None:
    before = tomllib.loads(text)
    assume(alias not in before.get("accounts", {}))

    result = config.insert_account(text, model.parse_alias(alias), model.parse_email(email))

    after = tomllib.loads(result)
    assert after == {**before, "accounts": {**before.get("accounts", {}), alias: email}}
    # Every line the user wrote, comments included, is still there in order.
    assert is_subsequence(text.splitlines(), result.splitlines())


# --- ADC files ----------------------------------------------------------------

JSON_VALUES = st.one_of(st.text(max_size=20), st.integers(), st.booleans(), st.none())


@given(
    extra=st.dictionaries(st.text(min_size=1, max_size=10), JSON_VALUES, max_size=4),
    project=PROJECT_IDS,
)
def test_project_adc_differs_from_the_account_adc_only_in_the_quota_project(
    extra: dict[str, object], project: str
) -> None:
    project_id = model.parse_project_id(project)
    account: Table = {**extra, **fake_adc(WORK)}

    account_file = adc.store_account_adc(WORK_ALIAS, account)
    project_file = adc.ensure_project_adc(WORK_ALIAS, project_id)

    stored = json.loads(account_file.read_text())
    assert stored == {key: value for key, value in account.items() if key != "quota_project_id"}
    assert json.loads(project_file.read_text()) == {**stored, "quota_project_id": project}
    assert project_file.parent == config.adc_dir() / "work"
    for path in (account_file, project_file):
        assert path.stat().st_mode & 0o777 == 0o600
        # No temporary file is left next to it.
        assert all(
            sibling.suffix == ".json" for sibling in path.parent.iterdir() if sibling.is_file()
        )


@given(
    extra=st.dictionaries(st.text(min_size=1, max_size=10), JSON_VALUES, max_size=4),
    project=PROJECT_IDS,
    service_account=SERVICE_ACCOUNTS,
)
def test_impersonated_adc_wraps_the_account_adc_unchanged(
    extra: dict[str, object], project: str, service_account: str
) -> None:
    acting_as = model.parse_service_account(service_account)
    account: Table = {**extra, **fake_adc(WORK)}  # the universe is the default one

    account_file = adc.store_account_adc(WORK_ALIAS, account)
    path = adc.ensure_impersonated_adc(WORK_ALIAS, model.parse_project_id(project), acting_as)

    written = json.loads(path.read_text())
    assert set(written) == {
        "type",
        "service_account_impersonation_url",
        "source_credentials",
        "delegates",
    }
    assert written["type"] == "impersonated_service_account"
    assert written["source_credentials"] == json.loads(account_file.read_text())
    assert target_principal(written["service_account_impersonation_url"]) == service_account
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.is_relative_to(config.adc_dir() / "work")
    assert all(sibling.suffix == ".json" for sibling in path.parent.iterdir())


TARGETS = st.tuples(ALIASES, PROJECT_IDS, st.none() | SERVICE_ACCOUNTS)


def credential_file(target: tuple[str, str, str | None]) -> Path:
    alias, project = model.parse_alias(target[0]), model.parse_project_id(target[1])
    if target[2] is None:
        return adc.project_adc_path(alias, project)
    return adc.impersonated_adc_path(alias, project, model.parse_service_account(target[2]))


@given(one=TARGETS, other=TARGETS)
def test_two_targets_never_share_a_credential_file(
    one: tuple[str, str, str | None], other: tuple[str, str, str | None]
) -> None:
    assume(one != other)
    first, second = credential_file(one), credential_file(other)
    assert first != second
    # Nor is one target's file a directory on the way to another's.
    assert first not in second.parents
    assert second not in first.parents
    assert adc.account_adc_path(model.parse_alias(one[0])) not in (first, *first.parents)


# --- the command line ---------------------------------------------------------

KNOWN_WORDS = [
    *("work", "personal", "dev", "my-project", "other-project", "hobby-project", "nobody"),
    *("-l", "--list", "list", "-u", "--unset", "unset", "refresh", "-h", "--help", "help"),
    *("-V", "--version", "complete", "targets", "accounts", "profiles", "projects"),
    *("--describe", "shell-init", "zsh", "bash", "--force", "--bogus", "", "../x", "a b"),
    *("--as", DEPLOYER, f"--as={DEPLOYER}", "--as=", f"--as={WORK}", "deploy"),
]
COMMAND_LINES = st.lists(st.one_of(st.sampled_from(KNOWN_WORDS), st.text(max_size=12)), max_size=4)


# The two_accounts fixture is set up once for all examples. That is fine here:
# no generated command line logs in, so the accounts never change.
@settings(suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(argv=COMMAND_LINES)
def test_no_command_line_breaks_the_standard_output_promises(
    two_accounts: Sandbox, argv: list[str]
) -> None:
    assume("login" not in argv)  # the one command that changes accounts (see test_login.py)
    two_accounts.write_config(
        f'[accounts]\nwork = "{WORK}"\npersonal = "{PERSONAL}"\n\n'
        '[profiles.dev]\naccount = "work"\nproject = "my-project"\n\n'
        '[profiles.deploy]\naccount = "work"\nproject = "my-project"\n'
        f'service_account = "{DEPLOYER}"\n'
    )

    stderr = io.StringIO()
    # A picker sees end of input.
    with mock.patch.object(sys, "stdin", io.StringIO("")), mock.patch.object(sys, "stderr", stderr):
        result = cli.run(argv)

    if result.status != 0:
        assert result.stdout == ""
    if not result.is_shell_code:
        assert not result.stdout.startswith(EVAL_MARKER)
    elif result.stdout != shellenv.render_unset():
        variables = decided(result.stdout)
        assert set(variables) == set(MANAGED_VARS)
        assert variables["CLOUDSDK_CORE_ACCOUNT"] in (WORK, PERSONAL)
        credentials = Path(variables["GOOGLE_APPLICATION_CREDENTIALS"] or "")
        assert credentials.is_file()
        assert credentials.is_relative_to(two_accounts.gsume_home / "adc")
        # Acting as a service account shows in all three places, or in none.
        acting_as = variables["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"]
        kind = json.loads(credentials.read_text())["type"]
        label = variables["GSUME_PROFILE"] or ""
        if acting_as is None:
            assert kind == "authorized_user"
            assert " as " not in label
        else:
            assert acting_as == model.parse_service_account(acting_as)
            assert kind == "impersonated_service_account"
            assert label.endswith(f" as {acting_as}")
    # gsume never writes gcloud's own configuration.
    assert list(two_accounts.gcloud_config.iterdir()) == []
    # Whatever was asked, no part of a stored credential is shown.
    for email in (WORK, PERSONAL):
        for secret in (fake_adc(email)["refresh_token"], fake_adc(email)["client_secret"]):
            assert secret not in result.stdout + stderr.getvalue()
