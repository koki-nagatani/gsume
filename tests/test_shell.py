"""End-to-end tests through the real shells: rc line -> `gsume` function -> gsume-core.

The `gsume-core` on PATH is a shim (see conftest) that runs this checkout, and
`gcloud` is the stub, so these tests need neither an installed gsume nor a
Google account.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import DEPLOYER, PERSONAL, SHELL_ARGS, WORK, Sandbox, require_shell

from gsume.environment import MANAGED_VARS

pytestmark = pytest.mark.e2e

# Prints the managed variables as NAME=value (or NAME=<unset>), one per line.
SHOW = "; ".join(f'echo "{name}=${{{name}-<unset>}}"' for name in MANAGED_VARS)


def run_shell(shell: str, script: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    require_shell(shell)
    full = f'eval "$(gsume-core shell-init {shell})"\n{script}\n'
    return subprocess.run(
        [*SHELL_ARGS[shell], "-c", full],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def shown(stdout: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in stdout.splitlines() if "=" in line)


UNSET = dict.fromkeys(MANAGED_VARS, "<unset>")


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_switch_and_unset_in_the_current_shell(two_accounts: Sandbox, shell: str) -> None:
    result = run_shell(
        shell,
        f"{SHOW}; echo ---; gsume work my-project; {SHOW}; echo ---; "
        f"gsume personal hobby-project; {SHOW}; echo ---; gsume -u; {SHOW}",
    )
    assert result.returncode == 0, result.stderr
    before, work, personal, after = (shown(part) for part in result.stdout.split("---\n"))

    adc_root = two_accounts.gsume_home / "adc"
    assert before == UNSET
    assert work == {
        "CLOUDSDK_CORE_ACCOUNT": WORK,
        "CLOUDSDK_CORE_PROJECT": "my-project",
        "GOOGLE_APPLICATION_CREDENTIALS": str(adc_root / "work" / "my-project.json"),
        "GOOGLE_CLOUD_PROJECT": "my-project",
        "GOOGLE_CLOUD_QUOTA_PROJECT": "my-project",
        "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT": "<unset>",
        "GSUME_PROFILE": "work/my-project",
    }
    assert personal == {
        "CLOUDSDK_CORE_ACCOUNT": PERSONAL,
        "CLOUDSDK_CORE_PROJECT": "hobby-project",
        "GOOGLE_APPLICATION_CREDENTIALS": str(adc_root / "personal" / "hobby-project.json"),
        "GOOGLE_CLOUD_PROJECT": "hobby-project",
        "GOOGLE_CLOUD_QUOTA_PROJECT": "hobby-project",
        "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT": "<unset>",
        "GSUME_PROFILE": "personal/hobby-project",
    }
    assert after == UNSET
    quota = json.loads((adc_root / "personal" / "hobby-project.json").read_text())
    assert quota["quota_project_id"] == "hobby-project"


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_act_as_a_service_account_and_back(two_accounts: Sandbox, shell: str) -> None:
    result = run_shell(
        shell,
        f"gsume work my-project --as {DEPLOYER}; {SHOW}; echo ---; "
        f"gsume work my-project; {SHOW}; echo ---; "
        f"gsume personal hobby-project --as {DEPLOYER}; gsume -u; {SHOW}",
    )
    assert result.returncode == 0, result.stderr
    acting, plain, after = (shown(part) for part in result.stdout.split("---\n"))

    adc_root = two_accounts.gsume_home / "adc" / "work"
    assert acting == {
        "CLOUDSDK_CORE_ACCOUNT": WORK,
        "CLOUDSDK_CORE_PROJECT": "my-project",
        "GOOGLE_APPLICATION_CREDENTIALS": str(adc_root / "my-project.as" / f"{DEPLOYER}.json"),
        "GOOGLE_CLOUD_PROJECT": "my-project",
        "GOOGLE_CLOUD_QUOTA_PROJECT": "<unset>",
        "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT": DEPLOYER,
        "GSUME_PROFILE": f"work/my-project as {DEPLOYER}",
    }
    # Switching without --as leaves nothing of the service account behind.
    assert plain == {
        "CLOUDSDK_CORE_ACCOUNT": WORK,
        "CLOUDSDK_CORE_PROJECT": "my-project",
        "GOOGLE_APPLICATION_CREDENTIALS": str(adc_root / "my-project.json"),
        "GOOGLE_CLOUD_PROJECT": "my-project",
        "GOOGLE_CLOUD_QUOTA_PROJECT": "my-project",
        "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT": "<unset>",
        "GSUME_PROFILE": "work/my-project",
    }
    assert after == UNSET
    assert two_accounts.gcloud_calls() == []


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_gsume_runs_gcloud_as_the_user_while_acting_as_a_service_account(
    two_accounts: Sandbox, shell: str
) -> None:
    result = run_shell(
        shell,
        f"gsume work my-project --as {DEPLOYER}; gsume refresh work; gsume login work; {SHOW}",
    )
    assert result.returncode == 0, result.stderr
    # The shell is still acting as the service account ...
    assert shown(result.stdout)["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"] == DEPLOYER
    # ... but the gcloud that gsume started saw none of the switch.
    calls = two_accounts.gcloud_calls()
    assert [call["argv"][:2] for call in calls] == [
        ["projects", "list"],
        ["auth", "login"],
        ["projects", "list"],
    ]
    assert [call["env"] for call in calls] == [{}, {}, {}]


# What a client library gets from Application Default Credentials. Loading
# only reads the file and the environment; nothing goes on the network.
PROBE = """
import json, sys
import google.auth
credentials, project = google.auth.default()
json.dump(
    {
        "class": type(credentials).__module__,
        "service_account": getattr(credentials, "service_account_email", None),
        "refresh_token": getattr(credentials, "refresh_token", None),
        "quota_project": credentials.quota_project_id,
        "project": project,
    },
    sys.stdout,
)
"""


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_google_auth_reads_what_a_switch_sets_up(two_accounts: Sandbox, shell: str) -> None:
    require_shell(shell)
    script = (
        f'eval "$(gsume-core shell-init {shell})"\n'
        f'gsume work my-project --as {DEPLOYER} && "$1" -c "$2" && echo && '
        'gsume work my-project && "$1" -c "$2"\n'
    )
    result = subprocess.run(
        [*SHELL_ARGS[shell], "-c", script, "probe", sys.executable, PROBE],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    acting, plain = (json.loads(line) for line in result.stdout.splitlines())

    assert acting == {
        "class": "google.auth.impersonated_credentials",
        "service_account": DEPLOYER,
        "refresh_token": None,
        "quota_project": None,
        "project": "my-project",
    }
    assert plain == {
        "class": "google.oauth2.credentials",
        "service_account": None,
        "refresh_token": f"fake-refresh-token-for-{WORK}",
        "quota_project": "my-project",
        "project": "my-project",
    }


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_two_shells_do_not_affect_each_other(two_accounts: Sandbox, shell: str) -> None:
    require_shell(shell)
    init = f'eval "$(gsume-core shell-init {shell})"\n'
    # The first shell switches, then waits on its stdin while the second one
    # switches to another account and exits.
    first = subprocess.Popen(
        [*SHELL_ARGS[shell], "-c", f"{init}gsume work my-project; read -r _; {SHOW}"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        second = run_shell(shell, f"gsume personal hobby-project; {SHOW}")
        first_out, first_err = first.communicate("\n", timeout=60)
    finally:
        first.kill()

    assert second.returncode == 0, second.stderr
    assert first.returncode == 0, first_err
    assert shown(second.stdout)["GSUME_PROFILE"] == "personal/hobby-project"
    assert shown(first_out)["GSUME_PROFILE"] == "work/my-project"
    assert shown(first_out)["CLOUDSDK_CORE_ACCOUNT"] == WORK
    # Switching is local to each shell: gcloud was not run, and nothing was
    # written to gcloud's own configuration directory.
    assert two_accounts.gcloud_calls() == []
    assert list(two_accounts.gcloud_config.iterdir()) == []


# Directory names a shell would mangle or run if the path were not quoted.
AWKWARD_NAMES = [
    "two words",
    "it's",
    'say "hi"',
    "$(touch pwned)",
    "`touch pwned`",
    "; touch pwned;",
    "line one\nline two",
    "back\\slash",
    "*glob? [a-z] {a,b} ~ ! #",
    "\u65e5\u672c\u8a9e",
]


@pytest.mark.parametrize("shell", ["zsh", "bash"])
@pytest.mark.parametrize("name", AWKWARD_NAMES)
def test_switch_survives_an_awkward_gsume_home(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, shell: str, name: str
) -> None:
    require_shell(shell)
    home = two_accounts.root / name
    two_accounts.gsume_home.rename(home)
    monkeypatch.setenv("GSUME_HOME", str(home))
    workdir = two_accounts.root / "empty"
    workdir.mkdir()

    full = (
        f'eval "$(gsume-core shell-init {shell})"\n'
        "gsume work my-project && printf '%s' \"$GOOGLE_APPLICATION_CREDENTIALS\"\n"
    )
    result = subprocess.run(
        [*SHELL_ARGS[shell], "-c", full],
        capture_output=True,
        check=False,
        timeout=60,
        cwd=workdir,
    )

    assert result.returncode == 0, result.stderr
    exported = Path(result.stdout.decode("utf-8"))
    assert exported == home / "adc" / "work" / "my-project.json"
    assert exported.is_file()
    assert list(workdir.iterdir()) == []  # nothing in the path was run as a command


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_variables_are_exported_to_child_processes(two_accounts: Sandbox, shell: str) -> None:
    pattern = "^(" + "|".join(MANAGED_VARS) + ")="
    result = run_shell(shell, f"gsume dev; env | grep -c -E '{pattern}'")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "6"


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_failed_switch_keeps_the_environment(two_accounts: Sandbox, shell: str) -> None:
    (two_accounts.gsume_home / "adc" / "personal.json").unlink()
    result = run_shell(
        shell,
        f'gsume work my-project; gsume personal hobby-project; echo "rc=$?"; {SHOW}',
    )
    values = shown(result.stdout)
    assert values["rc"] == "1"
    assert values["CLOUDSDK_CORE_ACCOUNT"] == WORK
    assert values["GSUME_PROFILE"] == "work/my-project"
    assert "gsume login personal" in result.stderr


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_picker_through_the_wrapper(two_accounts: Sandbox, shell: str) -> None:
    result = run_shell(shell, f"gsume; {SHOW}", stdin="4\n")
    assert result.returncode == 0, result.stderr
    assert shown(result.stdout)["GSUME_PROFILE"] == "work/other-project"


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_text_output_is_shown_not_evaluated(two_accounts: Sandbox, shell: str) -> None:
    result = run_shell(
        shell,
        f"gsume refresh 2>/dev/null; gsume --help; gsume -l | head -n 1; "
        f"gsume -l OTHER | cat; gsume --bogus; {SHOW}",
    )
    assert "usage: gsume" in result.stdout
    assert "Current shell: (not switched)" in result.stdout
    assert "Projects of work matching 'OTHER' (1 of 2):\n  other-project" in result.stdout
    assert shown(result.stdout)["GSUME_PROFILE"] == "<unset>"
    assert "unknown option" in result.stderr


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_login_through_the_wrapper(sandbox: Sandbox, shell: str) -> None:
    sandbox.set_projects(WORK, ["my-project"])
    result = run_shell(shell, f"gsume login work {WORK} && gsume work my-project; {SHOW}")
    assert result.returncode == 0, result.stderr
    assert shown(result.stdout)["CLOUDSDK_CORE_ACCOUNT"] == WORK
    assert "fake-refresh-token" not in result.stdout + result.stderr


def test_zsh_completion(two_accounts: Sandbox) -> None:
    """Drive the completion function with stand-ins for compdef and _describe."""
    script = r"""
_describe() { shift 3; print -l -- "${(@P)1}"; }
_message() { print -r -- "message: $1"; }
words=(gsume ''); CURRENT=2; _gsume; echo ---
words=(gsume work ''); CURRENT=3; _gsume; echo ---
words=(gsume login ''); CURRENT=3; _gsume; echo ---
words=(gsume -l ''); CURRENT=3; _gsume; echo ---
words=(gsume work my-project ''); CURRENT=4; _gsume; echo ---
words=(gsume work my-project --as ''); CURRENT=5; _gsume
"""
    prelude = "typeset -A registered; compdef() { registered[$2]=$1 }\n"
    require_shell("zsh")
    subprocess.run(["gsume-core", "refresh"], check=True, capture_output=True)
    result = subprocess.run(
        [
            "zsh",
            "-f",
            "-c",
            prelude
            + 'eval "$(gsume-core shell-init zsh)"\necho "compdef=${registered[gsume]}"\n'
            + script,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    head, first, second, third, fourth, fifth, sixth = result.stdout.replace(
        "compdef=_gsume\n", "HEAD\n---\n", 1
    ).split("---\n")
    assert head == "HEAD\n"
    assert f"work:{WORK}" in first.splitlines()
    assert "dev:work / my-project" in first.splitlines()
    assert any(line.startswith("login:") for line in first.splitlines())
    as_option = "--as:also act as a service account (impersonation)"
    assert second.splitlines() == [
        "my-project:Name of my-project",
        "other-project:Name of other-project",
        as_option,
    ]
    assert third.splitlines() == [f"personal:{PERSONAL}", f"work:{WORK}"]
    assert fourth.startswith("message: word to filter projects by")
    assert fifth.splitlines() == [as_option]
    assert sixth.startswith("message: service account address")


def test_bash_completion(two_accounts: Sandbox) -> None:
    require_shell("bash")
    subprocess.run(["gsume-core", "refresh"], check=True, capture_output=True)
    script = """
COMP_WORDS=(gsume w); COMP_CWORD=1; _gsume; echo "${COMPREPLY[*]}"
COMP_WORDS=(gsume work o); COMP_CWORD=2; _gsume; echo "${COMPREPLY[*]}"
COMP_WORDS=(gsume login ''); COMP_CWORD=2; _gsume; echo "${COMPREPLY[*]}"
COMP_WORDS=(gsume -l ''); COMP_CWORD=2; _gsume; echo "[${COMPREPLY[*]}]"
COMP_WORDS=(gsume work my-project --); COMP_CWORD=3; _gsume; echo "${COMPREPLY[*]}"
COMP_WORDS=(gsume work my-project --as ''); COMP_CWORD=4; _gsume; echo "[${COMPREPLY[*]}]"
"""
    result = run_shell("bash", script)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "work",
        "other-project",
        "personal work",
        "[]",
        "--as",
        "[]",
    ]
