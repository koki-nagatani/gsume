from __future__ import annotations

import io
import json
import shutil
import time
from pathlib import Path
from typing import Any

import pytest
from conftest import DEPLOYER, PERSONAL, WORK, Sandbox, decided, fake_adc, write_script

from gsume import __version__, cli
from gsume.environment import MANAGED_VARS
from gsume.shellenv import EVAL_MARKER


def parse_exports(stdout: str) -> dict[str, str]:
    """The variables a switch exports. Every other managed variable must be unset."""
    variables = decided(stdout)
    assert set(variables) == set(MANAGED_VARS)
    return {name: value for name, value in variables.items() if value is not None}


def read_cache(box: Sandbox, alias: str) -> dict[str, Any]:
    return json.loads((box.gsume_home / "cache" / "projects" / f"{alias}.json").read_text())


# --- switching ---------------------------------------------------------------


def test_switch_exports_the_six_variables(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["work", "my-project"]) == 0

    out, err = capsys.readouterr()
    adc_file = two_accounts.gsume_home / "adc" / "work" / "my-project.json"
    assert parse_exports(out) == {
        "CLOUDSDK_CORE_ACCOUNT": WORK,
        "CLOUDSDK_CORE_PROJECT": "my-project",
        "GOOGLE_APPLICATION_CREDENTIALS": str(adc_file),
        "GOOGLE_CLOUD_PROJECT": "my-project",
        "GOOGLE_CLOUD_QUOTA_PROJECT": "my-project",
        "GSUME_PROFILE": "work/my-project",
    }
    assert decided(out)["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"] is None
    assert json.loads(adc_file.read_text()) == {**fake_adc(WORK), "quota_project_id": "my-project"}
    assert adc_file.stat().st_mode & 0o777 == 0o600
    assert "work / my-project" in err
    assert two_accounts.gcloud_calls() == []  # switching never runs gcloud


def test_switch_never_prints_credentials(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.main(["work", "my-project"])
    cli.main(["-l"])
    out, err = capsys.readouterr()
    data = fake_adc(WORK)
    for secret in (data["refresh_token"], data["client_secret"]):
        assert secret not in out + err


def test_switch_by_profile(two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["dev"]) == 0
    exports = parse_exports(capsys.readouterr().out)
    assert exports["CLOUDSDK_CORE_ACCOUNT"] == WORK
    assert exports["GSUME_PROFILE"] == "work/my-project"


def test_switch_to_a_project_that_is_not_cached_is_allowed(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["refresh", "work"]) == 0
    capsys.readouterr()

    assert cli.main(["work", "brand-new-project"]) == 0
    out, err = capsys.readouterr()
    assert parse_exports(out)["GOOGLE_CLOUD_PROJECT"] == "brand-new-project"
    assert "not in the cached project list" in err


def test_switch_without_login_fails_and_prints_no_code(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    sandbox.write_config(f'[accounts]\nwork = "{WORK}"\n')

    assert cli.main(["work", "my-project"]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "gsume login work" in err


@pytest.mark.parametrize(
    ("args", "fragment"),
    [
        (["nobody", "my-project"], "unknown account 'nobody'"),
        (["nobody"], "neither an account nor a profile"),
        (["work", "bad/project"], "invalid project ID"),
        (["work", "$(touch pwned)"], "invalid project ID"),
        (["work", "my-project", "extra"], "too many arguments"),
        (["--bogus"], "unknown option"),
        (["work", "--bogus"], "unknown option"),
    ],
)
def test_bad_arguments_fail_and_print_no_code(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str], args: list[str], fragment: str
) -> None:
    assert cli.main(args) != 0
    out, err = capsys.readouterr()
    assert out == ""
    assert fragment in err


def test_values_are_quoted_for_the_shell(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    odd_home = sandbox.root / "it's a home; $(echo no)"
    monkeypatch.setenv("GSUME_HOME", str(odd_home))
    odd_home.mkdir()
    (odd_home / "config.toml").write_text(f'[accounts]\nwork = "{WORK}"\n')
    (odd_home / "adc").mkdir()
    (odd_home / "adc" / "work.json").write_text(json.dumps(fake_adc(WORK)))

    assert cli.main(["work", "my-project"]) == 0
    exports = parse_exports(capsys.readouterr().out)
    assert exports["GOOGLE_APPLICATION_CREDENTIALS"] == str(
        odd_home / "adc" / "work" / "my-project.json"
    )


def test_unset(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["-u"]) == 0
    out = capsys.readouterr().out
    assert out == f"{EVAL_MARKER}\nunset {' '.join(MANAGED_VARS)}\n"


# --- picker ------------------------------------------------------------------


def test_pick_from_all_accounts_with_numbered_menu(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Menu order: profiles first, then accounts by alias, projects by ID:
    #   1) profile dev   2) personal/hobby-project   3) work/my-project   4) work/other-project
    monkeypatch.setattr("sys.stdin", io.StringIO("4\n"))

    assert cli.main([]) == 0

    out, err = capsys.readouterr()
    exports = parse_exports(out)
    assert exports["CLOUDSDK_CORE_ACCOUNT"] == WORK
    assert exports["CLOUDSDK_CORE_PROJECT"] == "other-project"
    assert "4) work" in err and "other-project" in err
    assert "profile: dev" in err
    # First use: one `projects list` per account, in alias order.
    assert [c["argv"][2] for c in two_accounts.gcloud_calls()] == [
        f"--account={PERSONAL}",
        f"--account={WORK}",
    ]


def test_pick_uses_the_cache_on_the_second_run(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("2\n"))
    assert cli.main([]) == 0
    calls_after_first = len(two_accounts.gcloud_calls())
    capsys.readouterr()

    monkeypatch.setattr("sys.stdin", io.StringIO("2\n"))
    assert cli.main([]) == 0

    assert len(two_accounts.gcloud_calls()) == calls_after_first
    out, err = capsys.readouterr()
    assert parse_exports(out)["CLOUDSDK_CORE_PROJECT"] == "hobby-project"
    assert "fetching projects" not in err


def test_pick_refetches_an_expired_cache(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["refresh"]) == 0
    path = two_accounts.gsume_home / "cache" / "projects" / "work.json"
    stale = json.loads(path.read_text())
    stale["fetched_at"] = time.time() - 25 * 3600
    path.write_text(json.dumps(stale))
    two_accounts.set_projects(WORK, ["my-project", "newly-created"])
    calls_before = len(two_accounts.gcloud_calls())

    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))  # cancel
    assert cli.main(["work"]) == 130

    assert len(two_accounts.gcloud_calls()) == calls_before + 1
    assert [p["projectId"] for p in read_cache(two_accounts, "work")["projects"]] == [
        "my-project",
        "newly-created",
    ]
    assert capsys.readouterr().out == ""


def test_pick_falls_back_to_an_expired_cache_when_gcloud_fails(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["refresh", "work"]) == 0
    path = two_accounts.gsume_home / "cache" / "projects" / "work.json"
    stale = json.loads(path.read_text())
    stale["fetched_at"] = time.time() - 25 * 3600
    path.write_text(json.dumps(stale))
    (two_accounts.stub_dir / "projects" / f"{WORK}.json").unlink()  # gcloud now fails

    monkeypatch.setattr("sys.stdin", io.StringIO("1\n"))
    assert cli.main(["work"]) == 0

    out, err = capsys.readouterr()
    assert parse_exports(out)["CLOUDSDK_CORE_PROJECT"] == "my-project"
    assert "using the cached list" in err


def test_pick_within_one_account(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("2\n"))

    assert cli.main(["work"]) == 0

    out, err = capsys.readouterr()
    assert parse_exports(out)["GSUME_PROFILE"] == "work/other-project"
    assert "hobby-project" not in err
    assert [c["argv"][2] for c in two_accounts.gcloud_calls()] == [f"--account={WORK}"]


@pytest.mark.parametrize("answer", ["", "\n", "q\n"])
def test_cancelled_pick_changes_nothing(
    two_accounts: Sandbox,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str,
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(answer))
    assert cli.main([]) == 130
    assert capsys.readouterr().out == ""


def test_pick_reprompts_on_invalid_input(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO("99\nabc\n3\n"))
    assert cli.main([]) == 0
    out, err = capsys.readouterr()
    assert parse_exports(out)["CLOUDSDK_CORE_PROJECT"] == "my-project"
    assert "'99' is not a number" in err


def test_pick_skips_accounts_that_are_not_logged_in(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (two_accounts.gsume_home / "adc" / "work.json").unlink()
    monkeypatch.setattr("sys.stdin", io.StringIO("1\n"))

    assert cli.main([]) == 0

    out, err = capsys.readouterr()
    assert parse_exports(out)["CLOUDSDK_CORE_ACCOUNT"] == PERSONAL
    assert "skipping 'work'" in err
    assert "profile: dev" not in err


def test_pick_with_no_accounts(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "gsume login" in err


def test_pick_with_fzf(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    # A fake fzf that records what it was offered and "selects" the last line.
    offered = two_accounts.root / "fzf-input.txt"
    write_script(two_accounts.bin / "fzf", f'#!/bin/sh\ntee "{offered}" | tail -n 1\n')
    monkeypatch.delenv("GSUME_NO_FZF")

    assert cli.main([]) == 0

    out, _err = capfd.readouterr()
    assert parse_exports(out)["GSUME_PROFILE"] == "work/other-project"
    lines = offered.read_text().splitlines()
    assert len(lines) == 4
    assert lines[1].split()[:2] == ["personal", "hobby-project"]


def test_cancelled_fzf_changes_nothing(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    write_script(two_accounts.bin / "fzf", "#!/bin/sh\ncat >/dev/null\nexit 130\n")
    monkeypatch.delenv("GSUME_NO_FZF")
    assert cli.main([]) == 130
    assert capfd.readouterr().out == ""


# --- refresh / list / completion / misc ---------------------------------------


def test_refresh_all_and_one(two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["refresh"]) == 0
    assert [p["projectId"] for p in read_cache(two_accounts, "work")["projects"]] == [
        "my-project",
        "other-project",
    ]
    assert read_cache(two_accounts, "personal")["email"] == PERSONAL

    two_accounts.set_projects(WORK, ["my-project"])
    assert cli.main(["refresh", "work"]) == 0
    assert [p["projectId"] for p in read_cache(two_accounts, "work")["projects"]] == ["my-project"]
    out, err = capsys.readouterr()
    assert out == ""
    assert "work: 1 project" in err


def test_refresh_reports_failures(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    (two_accounts.stub_dir / "projects" / f"{PERSONAL}.json").unlink()
    assert cli.main(["refresh"]) == 1
    err = capsys.readouterr().err
    assert "personal: `gcloud projects list` failed" in err
    assert "work: 2 projects" in err


def test_refresh_unknown_account(two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["refresh", "nobody"]) == 1
    assert two_accounts.gcloud_calls() == []


def test_list_shows_accounts_projects_and_current(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (two_accounts.gsume_home / "adc" / "personal.json").unlink()
    assert cli.main(["refresh", "work"]) == 0
    capsys.readouterr()

    assert cli.main(["-l"]) == 0
    out = capsys.readouterr().out
    assert "Current shell: (not switched)" in out
    assert f"  work      {WORK}  logged in, 2 projects (cached just now)" in out
    assert f"  personal  {PERSONAL}  not logged in (gsume login personal)" in out
    assert "  dev  work / my-project" in out
    assert "  other-project  Name of other-project" in out

    monkeypatch.setenv("GSUME_PROFILE", "work/my-project")
    monkeypatch.setenv("CLOUDSDK_CORE_ACCOUNT", WORK)
    monkeypatch.setenv("CLOUDSDK_CORE_PROJECT", "my-project")
    assert cli.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert f"Current shell: work/my-project  ({WORK} / my-project)" in out
    assert f"* work      {WORK}" in out
    assert "* dev  work / my-project" in out
    assert "* my-project     Name of my-project" in out
    assert "  other-project  Name of other-project" in out
    assert two_accounts.gcloud_calls() == [
        {"argv": ["projects", "list", f"--account={WORK}", "--format=json"], "env": {}}
    ]


def test_list_with_nothing_configured(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["-l"]) == 0
    assert "gsume login <account> <email>" in capsys.readouterr().out


def test_complete(two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["refresh", "work"]) == 0
    capsys.readouterr()

    assert cli.main(["complete", "targets"]) == 0
    assert capsys.readouterr().out.split() == ["personal", "work", "dev"]

    assert cli.main(["complete", "accounts", "--describe"]) == 0
    assert capsys.readouterr().out.splitlines() == [f"personal:{PERSONAL}", f"work:{WORK}"]

    assert cli.main(["complete", "projects", "work"]) == 0
    assert capsys.readouterr().out.split() == ["my-project", "other-project"]

    # No cache for this account, and completion must not call gcloud to get one.
    calls = len(two_accounts.gcloud_calls())
    assert cli.main(["complete", "projects", "personal"]) == 0
    assert capsys.readouterr().out == ""
    assert len(two_accounts.gcloud_calls()) == calls


def test_complete_escapes_colons_for_zsh(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    two_accounts.set_projects(WORK, ["example.com:legacy"])
    assert cli.main(["refresh", "work"]) == 0
    capsys.readouterr()
    assert cli.main(["complete", "projects", "work", "--describe"]) == 0
    assert capsys.readouterr().out == "example.com\\:legacy:Name of example.com:legacy\n"


def test_complete_is_silent_with_a_broken_config(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    sandbox.write_config("[accounts\n")
    assert cli.main(["complete", "targets"]) == 0
    out, err = capsys.readouterr()
    assert out == "" and err == ""


def test_help_and_version(sandbox: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--help"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: gsume")
    assert not out.startswith(EVAL_MARKER)

    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out == f"gsume {__version__}\n"


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_shell_init_prints_wrapper_and_completion(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str], shell: str
) -> None:
    assert cli.main(["shell-init", shell]) == 0
    out = capsys.readouterr().out
    assert "gsume() {" in out
    assert "_gsume() {" in out
    assert ("compdef _gsume gsume" in out) == (shell == "zsh")
    assert ("complete -F _gsume gsume" in out) == (shell == "bash")


def test_shell_init_rejects_unknown_shells(
    sandbox: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["shell-init", "fish"]) == 2
    assert capsys.readouterr().out == ""


def test_missing_gcloud_is_explained(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (two_accounts.bin / "gcloud").unlink()
    assert cli.main(["refresh"]) == 1
    assert "gcloud was not found on PATH" in capsys.readouterr().err
    # Switching does not need gcloud at all.
    assert cli.main(["work", "my-project"]) == 0


# --- hidden projects (exclude_projects) and `gsume -l <word>` -----------------


@pytest.fixture
def noisy(two_accounts: Sandbox) -> Sandbox:
    """The work account also sees generated `sys-*` projects; all lists are cached."""
    two_accounts.set_projects(
        WORK,
        ["my-project", "other-project", "sys-1001", "sys-1002", "sys-1003"],
        names={"my-project": "Billing Reports", "sys-1002": "Other generated"},
    )
    assert cli.main(["refresh"]) == 0
    return two_accounts


def test_cache_keeps_excluded_projects(noisy: Sandbox) -> None:
    assert [p["projectId"] for p in read_cache(noisy, "work")["projects"]] == [
        "my-project",
        "other-project",
        "sys-1001",
        "sys-1002",
        "sys-1003",
    ]


def test_list_hides_excluded_projects_and_says_how_many(
    noisy: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert cli.main(["-l"]) == 0
    out = capsys.readouterr().out

    assert "sys-" not in out.replace('"sys-*"', "")
    assert f"  work      {WORK}  logged in, 2 projects, 3 hidden (cached just now)" in out
    assert f"  personal  {PERSONAL}  logged in, 1 project (cached just now)" in out
    assert "Projects of work (cached, 3 hidden):" in out
    assert "Projects of personal (cached):" in out
    assert 'Hidden projects match exclude_projects = ["sys-*"]' in out
    assert str(noisy.gsume_home / "config.toml") in out


def test_list_has_no_hidden_note_when_nothing_is_hidden(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["refresh"]) == 0
    capsys.readouterr()
    assert cli.main(["-l"]) == 0
    out = capsys.readouterr().out
    assert "hidden" not in out.lower()


def test_empty_exclude_list_shows_everything(
    noisy: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    config_file = noisy.gsume_home / "config.toml"
    config_file.write_text(config_file.read_text() + "\n[settings]\nexclude_projects = []\n")
    capsys.readouterr()

    assert cli.main(["-l"]) == 0
    out = capsys.readouterr().out
    assert "logged in, 5 projects (cached just now)" in out
    assert "  sys-1002       Other generated" in out
    assert "hidden" not in out.lower()


def test_custom_exclude_patterns(noisy: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    config_file = noisy.gsume_home / "config.toml"
    config_file.write_text(
        config_file.read_text() + '\n[settings]\nexclude_projects = ["other-*", "sys-1001"]\n'
    )
    capsys.readouterr()

    assert cli.main(["complete", "projects", "work"]) == 0
    assert capsys.readouterr().out.split() == ["my-project", "sys-1002", "sys-1003"]


def test_picker_hides_excluded_projects(
    noisy: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", io.StringIO("2\n"))

    assert cli.main(["work"]) == 0

    out, err = capsys.readouterr()
    assert parse_exports(out)["CLOUDSDK_CORE_PROJECT"] == "other-project"
    assert "sys-" not in err
    assert "Select [1-2]" in err


def test_picker_explains_when_everything_is_hidden(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    two_accounts.set_projects(WORK, ["sys-1", "sys-2"])

    assert cli.main(["work"]) == 1

    out, err = capsys.readouterr()
    assert out == ""
    assert "all 2 projects are hidden by exclude_projects" in err


def test_completion_hides_excluded_projects(
    noisy: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert cli.main(["complete", "projects", "work"]) == 0
    assert capsys.readouterr().out.split() == ["my-project", "other-project"]


def test_switching_to_an_excluded_project_works_without_a_note(
    noisy: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert cli.main(["work", "sys-1001"]) == 0

    out, err = capsys.readouterr()
    assert parse_exports(out)["GSUME_PROFILE"] == "work/sys-1001"
    assert "not in the cached project list" not in err
    adc_file = noisy.gsume_home / "adc" / "work" / "sys-1001.json"
    assert json.loads(adc_file.read_text())["quota_project_id"] == "sys-1001"


def test_list_word_matches_project_ids_case_insensitively(
    noisy: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert cli.main(["-l", "PROJECT"]) == 0
    out, err = capsys.readouterr()
    assert out == (
        "Projects of personal matching 'PROJECT' (1 of 1):\n"
        "  hobby-project  Name of hobby-project\n"
        "\n"
        "Projects of work matching 'PROJECT' (2 of 2):\n"
        "  my-project     Billing Reports\n"
        "  other-project  Name of other-project\n"
    )
    assert err == ""


def test_list_word_matches_display_names(
    noisy: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GSUME_PROFILE", "work/my-project")
    capsys.readouterr()
    assert cli.main(["--list", "billing"]) == 0
    assert capsys.readouterr().out == (
        "Projects of work matching 'billing' (1 of 2):\n* my-project  Billing Reports\n"
    )


def test_list_word_applies_exclusion_first(
    noisy: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    # "other" matches a visible ID and the name of a hidden project.
    assert cli.main(["-l", "other"]) == 0
    assert capsys.readouterr().out == (
        "Projects of work matching 'other' (1 of 2):\n  other-project  Name of other-project\n"
    )

    assert cli.main(["-l", "sys-100"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "no cached project matches 'sys-100'" in err
    assert "3 projects hidden by exclude_projects would match" in err


def test_list_word_without_a_match(noisy: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    capsys.readouterr()
    assert cli.main(["-l", "nothing-like-this"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == "gsume: no cached project matches 'nothing-like-this'\n"


def test_list_word_mentions_accounts_without_a_cache(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["refresh", "work"]) == 0
    capsys.readouterr()
    assert cli.main(["-l", "my"]) == 0
    out, err = capsys.readouterr()
    assert out.startswith("Projects of work matching 'my' (1 of 2):")
    assert "personal: projects not cached (gsume refresh personal)" in err
    assert len(two_accounts.gcloud_calls()) == 1  # listing never runs gcloud


@pytest.mark.parametrize("args", [["-l", "one", "two"], ["-l", "--bogus"]])
def test_list_rejects_extra_arguments(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str], args: list[str]
) -> None:
    assert cli.main(args) == 2
    assert capsys.readouterr().out == ""


def test_tests_cannot_reach_a_real_gcloud(sandbox: Sandbox) -> None:
    """PATH holds the stub and an allow-list of tools; nothing else is searchable."""
    assert shutil.which("gcloud") == str(sandbox.bin / "gcloud")
    (sandbox.bin / "gcloud").unlink()
    assert shutil.which("gcloud") is None
    assert shutil.which("fzf") is None


# --- acting as a service account (--as) ---------------------------------------

DEPLOYER_URL = (
    "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
    f"{DEPLOYER}:generateAccessToken"
)


def impersonated_adc_file(box: Sandbox) -> Path:
    return box.gsume_home / "adc" / "work" / "my-project.as" / f"{DEPLOYER}.json"


@pytest.mark.parametrize("argv", [["--as", DEPLOYER], [f"--as={DEPLOYER}"]])
def test_switch_as_a_service_account(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    assert cli.main(["work", "my-project", *argv]) == 0

    out, err = capsys.readouterr()
    adc_file = impersonated_adc_file(two_accounts)
    assert decided(out) == {
        "CLOUDSDK_CORE_ACCOUNT": WORK,
        "CLOUDSDK_CORE_PROJECT": "my-project",
        "GOOGLE_APPLICATION_CREDENTIALS": str(adc_file),
        "GOOGLE_CLOUD_PROJECT": "my-project",
        # A service account needs no quota project; a stale one must go.
        "GOOGLE_CLOUD_QUOTA_PROJECT": None,
        "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT": DEPLOYER,
        "GSUME_PROFILE": f"work/my-project as {DEPLOYER}",
    }
    # The shape `gcloud auth application-default login
    # --impersonate-service-account` writes, with the account's ADC as the source.
    assert json.loads(adc_file.read_text()) == {
        "type": "impersonated_service_account",
        "service_account_impersonation_url": DEPLOYER_URL,
        "source_credentials": fake_adc(WORK),
        "delegates": [],
    }
    assert adc_file.stat().st_mode & 0o777 == 0o600
    assert adc_file.parent.stat().st_mode & 0o777 == 0o700
    assert f"work / my-project as {DEPLOYER}  (through {WORK})" in err
    assert fake_adc(WORK)["refresh_token"] not in out + err
    assert two_accounts.gcloud_calls() == []  # no gcloud, no network: only a file and exports


def test_as_can_come_before_the_target(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["--as", DEPLOYER, "work", "my-project"]) == 0
    assert parse_exports(capsys.readouterr().out)["GSUME_PROFILE"] == (
        f"work/my-project as {DEPLOYER}"
    )


def test_switching_without_as_drops_the_service_account(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["work", "my-project", "--as", DEPLOYER]) == 0
    capsys.readouterr()

    assert cli.main(["work", "my-project"]) == 0
    variables = decided(capsys.readouterr().out)
    assert variables["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"] is None
    assert variables["GOOGLE_CLOUD_QUOTA_PROJECT"] == "my-project"
    assert variables["GSUME_PROFILE"] == "work/my-project"
    assert variables["GOOGLE_APPLICATION_CREDENTIALS"] == str(
        two_accounts.gsume_home / "adc" / "work" / "my-project.json"
    )


@pytest.mark.parametrize(
    ("address", "fragment"),
    [
        (WORK, "is not a service account address"),  # a user cannot be impersonated
        ("-x@my-project.iam.gserviceaccount.com", "is not a service account address"),
        ("a b@my-project.iam.gserviceaccount.com", "is not a service account address"),
        ("../x@my-project.iam.gserviceaccount.com", "is not a service account address"),
        ("a@gserviceaccount.com.example.com", "is not a service account address"),
        ("", "is not a service account address"),
    ],
)
def test_as_rejects_what_is_not_a_service_account(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str], address: str, fragment: str
) -> None:
    assert cli.main(["work", "my-project", "--as", address]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert fragment in err
    assert not (two_accounts.gsume_home / "adc" / "work").exists()


def test_as_needs_a_value(two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["work", "my-project", "--as"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "--as needs a service account address" in err


def test_as_requires_a_logged_in_account(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    (two_accounts.gsume_home / "adc" / "work.json").unlink()
    assert cli.main(["work", "my-project", "--as", DEPLOYER]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "gsume login work" in err


def test_impersonated_adc_follows_a_new_login(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["work", "my-project", "--as", DEPLOYER]) == 0
    renewed = {**fake_adc(WORK), "refresh_token": "fake-refresh-token-renewed"}
    (two_accounts.gsume_home / "adc" / "work.json").write_text(json.dumps(renewed))

    assert cli.main(["work", "my-project", "--as", DEPLOYER]) == 0
    capsys.readouterr()
    stored = json.loads(impersonated_adc_file(two_accounts).read_text())
    assert stored["source_credentials"]["refresh_token"] == "fake-refresh-token-renewed"


def with_deploy_profile(box: Sandbox) -> None:
    box.write_config(
        f'[accounts]\nwork = "{WORK}"\npersonal = "{PERSONAL}"\n\n'
        '[profiles.dev]\naccount = "work"\nproject = "my-project"\n\n'
        '[profiles.deploy]\naccount = "work"\nproject = "my-project"\n'
        f'service_account = "{DEPLOYER}"\n'
    )


def test_profile_can_name_a_service_account(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    with_deploy_profile(two_accounts)

    assert cli.main(["deploy"]) == 0
    variables = decided(capsys.readouterr().out)
    assert variables["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"] == DEPLOYER
    assert variables["GSUME_PROFILE"] == f"work/my-project as {DEPLOYER}"

    # The profile without one still switches to the plain user account.
    assert cli.main(["dev"]) == 0
    assert decided(capsys.readouterr().out)["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"] is None


def test_as_overrides_the_service_account_of_a_profile(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    with_deploy_profile(two_accounts)
    other = "reader@my-project.iam.gserviceaccount.com"

    assert cli.main(["deploy", "--as", other]) == 0
    variables = decided(capsys.readouterr().out)
    assert variables["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"] == other


def test_picker_applies_as_and_profile_service_accounts(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with_deploy_profile(two_accounts)

    # 1) profile: deploy   2) profile: dev   3) personal ...   4) work my-project ...
    monkeypatch.setattr("sys.stdin", io.StringIO("1\n"))
    assert cli.main([]) == 0
    out, err = capsys.readouterr()
    assert "profile: deploy" in err
    assert decided(out)["CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"] == DEPLOYER

    monkeypatch.setattr("sys.stdin", io.StringIO("1\n"))
    assert cli.main(["work", "--as", DEPLOYER]) == 0
    variables = decided(capsys.readouterr().out)
    assert variables["GSUME_PROFILE"] == f"work/my-project as {DEPLOYER}"


def test_list_shows_the_active_service_account(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with_deploy_profile(two_accounts)
    assert cli.main(["refresh", "work"]) == 0
    capsys.readouterr()

    monkeypatch.setenv("GSUME_PROFILE", f"work/my-project as {DEPLOYER}")
    monkeypatch.setenv("CLOUDSDK_CORE_ACCOUNT", WORK)
    monkeypatch.setenv("CLOUDSDK_CORE_PROJECT", "my-project")
    monkeypatch.setenv("CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT", DEPLOYER)
    assert cli.main(["-l"]) == 0
    out = capsys.readouterr().out
    assert f"Current shell: work/my-project as {DEPLOYER}  ({WORK} / my-project)" in out
    assert f"* deploy  work / my-project as {DEPLOYER}" in out
    assert "  dev     work / my-project" in out  # same target, but not as the service account
    assert "* my-project     Name of my-project" in out


def test_completion_describes_a_profile_with_its_service_account(
    two_accounts: Sandbox, capsys: pytest.CaptureFixture[str]
) -> None:
    with_deploy_profile(two_accounts)
    assert cli.main(["complete", "profiles", "--describe"]) == 0
    assert f"deploy:work / my-project as {DEPLOYER}" in capsys.readouterr().out.splitlines()


def test_help_mentions_as(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--help"]) == 0
    assert "--as <service-account>" in capsys.readouterr().out
