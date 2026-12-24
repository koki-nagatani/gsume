"""Shared fixtures. Every test runs against temporary directories and a fake gcloud.

The `sandbox` fixture is autouse, so this holds for every test without the
test asking for it: no test can read or write the real ~/.config/gcloud or
~/.config/gsume, and none can run a real gcloud.

- HOME, GSUME_HOME and CLOUDSDK_CONFIG all point into tmp_path.
- PATH is replaced by two directories: one whose `gcloud` is
  tests/stubs/gcloud_stub.py, and one that holds links to a short allow-list
  of system tools (shells, grep, ...). The machine's own PATH is never
  searched, so a gcloud or fzf installed there cannot be found.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from hypothesis import settings

from gsume.environment import MANAGED_VARS
from gsume.model import parse_alias, parse_email, parse_project_id, parse_service_account
from gsume.shellenv import EVAL_MARKER

REPO = Path(__file__).resolve().parent.parent
STUB = REPO / "tests" / "stubs" / "gcloud_stub.py"

WORK = parse_email("you@example.com")
PERSONAL = parse_email("me@example.org")
WORK_ALIAS = parse_alias("work")
PERSONAL_ALIAS = parse_alias("personal")
MY_PROJECT = parse_project_id("my-project")
DEPLOYER = parse_service_account("deployer@my-project.iam.gserviceaccount.com")

# The only programs from the host that tests may run by name.
SYSTEM_TOOLS = ("sh", "zsh", "bash", "env", "cat", "grep", "head", "tail", "tee", "sleep")

SHELL_ARGS = {"zsh": ["zsh", "-f"], "bash": ["bash", "--noprofile", "--norc"], "sh": ["sh"]}

# Generated examples: the same ones on every run under `scripts/gates.sh`, so a
# red gate can be reproduced; new random ones on a plain `uv run pytest`, so
# local runs keep exploring. No deadline: many properties start a subprocess.
settings.register_profile("gates", derandomize=True, deadline=None)
settings.register_profile("explore", deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "explore"))


def decided(code: str) -> dict[str, str | None]:
    """What shell code decides for each variable: its value, or None for unset.

    Read the way a POSIX shell splits words, so a value that was not quoted
    properly shows up as a different value or as extra words.
    """
    assert code.startswith(EVAL_MARKER + "\n"), code
    words = shlex.split(code, comments=True)
    variables: dict[str, str | None] = {}
    while words:
        command = words.pop(0)
        if command == "export":
            name, value = words.pop(0).split("=", 1)
            variables[name] = value
        else:
            assert command == "unset", code
            variables.update(dict.fromkeys(words))
            words = []
    return variables


def require_shell(shell: str) -> None:
    """Skip the test if ``shell`` is missing; fail instead when the gate demands shells."""
    if shutil.which(shell) is not None:
        return
    if os.environ.get("GSUME_REQUIRE_SHELLS"):
        pytest.fail(f"{shell} is not installed, and GSUME_REQUIRE_SHELLS is set")
    pytest.skip(f"{shell} is not installed")


def write_script(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


@dataclass
class Sandbox:
    root: Path
    home: Path
    gsume_home: Path
    gcloud_config: Path
    stub_dir: Path
    bin: Path

    @property
    def well_known_adc(self) -> Path:
        return self.gcloud_config / "application_default_credentials.json"

    def set_projects(
        self, email: str, project_ids: list[str], names: dict[str, str] | None = None
    ) -> None:
        """What the fake `gcloud projects list` returns for ``email``."""
        directory = self.stub_dir / "projects"
        directory.mkdir(parents=True, exist_ok=True)
        payload = [
            {
                "projectId": pid,
                "name": (names or {}).get(pid, f"Name of {pid}"),
                "lifecycleState": "ACTIVE",
            }
            for pid in project_ids
        ]
        (directory / f"{email}.json").write_text(json.dumps(payload), encoding="utf-8")

    def gcloud_calls(self) -> list[dict[str, Any]]:
        log = self.stub_dir / "calls.jsonl"
        if not log.exists():
            return []
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    def write_config(self, text: str) -> None:
        self.gsume_home.mkdir(parents=True, exist_ok=True)
        (self.gsume_home / "config.toml").write_text(text, encoding="utf-8")

    def write_account_adc(self, alias: str, email: str) -> Path:
        directory = self.gsume_home / "adc"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{alias}.json"
        path.write_text(json.dumps(fake_adc(email)), encoding="utf-8")
        path.chmod(0o600)
        return path


def fake_adc(email: str) -> dict[str, str]:
    return {
        "account": "",
        "client_id": "fake-client-id.apps.googleusercontent.com",
        "client_secret": "fake-client-secret",
        "refresh_token": f"fake-refresh-token-for-{email}",
        "type": "authorized_user",
        "universe_domain": "googleapis.com",
    }


@pytest.fixture(scope="session")
def system_tools(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A directory with links to the allow-listed host tools, and nothing else."""
    directory = tmp_path_factory.mktemp("system-tools")
    for name in SYSTEM_TOOLS:
        found = shutil.which(name)
        if found:
            (directory / name).symlink_to(Path(found).resolve())
    return directory


@pytest.fixture(autouse=True)
def sandbox(tmp_path: Path, system_tools: Path, monkeypatch: pytest.MonkeyPatch) -> Sandbox:
    box = Sandbox(
        root=tmp_path,
        home=tmp_path / "home",
        gsume_home=tmp_path / "gsume-home",
        gcloud_config=tmp_path / "gcloud-config",
        stub_dir=tmp_path / "gcloud-stub",
        bin=tmp_path / "bin",
    )
    for directory in (box.home, box.gcloud_config, box.stub_dir, box.bin):
        directory.mkdir()

    write_script(box.bin / "gcloud", f'#!/bin/sh\nexec "{sys.executable}" "{STUB}" "$@"\n')
    # `gsume-core` as the shell wrapper will find it, running this checkout.
    write_script(
        box.bin / "gsume-core",
        f'#!/bin/sh\nPYTHONPATH="{REPO / "src"}" exec "{sys.executable}" -m gsume "$@"\n',
    )

    for name in (*MANAGED_VARS, "GCLOUD_STUB_LOGIN_EXIT", "GCLOUD_STUB_SKIP_ADC"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(box.home))
    monkeypatch.setenv("GSUME_HOME", str(box.gsume_home))
    monkeypatch.setenv("CLOUDSDK_CONFIG", str(box.gcloud_config))
    monkeypatch.setenv("GCLOUD_STUB_DIR", str(box.stub_dir))
    monkeypatch.setenv("GSUME_NO_FZF", "1")
    monkeypatch.setenv("PATH", os.pathsep.join([str(box.bin), str(system_tools)]))
    assert shutil.which("gcloud") == str(box.bin / "gcloud")
    return box


@pytest.fixture
def two_accounts(sandbox: Sandbox) -> Sandbox:
    """Two logged-in accounts: work (two projects) and personal (one project)."""
    sandbox.write_config(
        f'[accounts]\nwork = "{WORK}"\npersonal = "{PERSONAL}"\n\n'
        '[profiles.dev]\naccount = "work"\nproject = "my-project"\n'
    )
    sandbox.write_account_adc("work", WORK)
    sandbox.write_account_adc("personal", PERSONAL)
    sandbox.set_projects(WORK, ["my-project", "other-project"])
    sandbox.set_projects(PERSONAL, ["hobby-project"])
    return sandbox
