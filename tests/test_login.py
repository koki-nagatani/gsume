from __future__ import annotations

import json

import pytest
from conftest import DEPLOYER, PERSONAL, WORK, Sandbox, fake_adc

from gsume import cli, config
from gsume.login import BACKUP_SUFFIX

USER_ADC = '{"type": "authorized_user", "note": "the ADC the user already had"}'


def secrets_of(email: str) -> list[str]:
    data = fake_adc(email)
    return [data["refresh_token"], data["client_secret"]]


def test_login_stores_adc_registers_account_and_caches_projects(
    sandbox: Sandbox, capfd: pytest.CaptureFixture[str]
) -> None:
    sandbox.set_projects(WORK, ["my-project", "other-project"])

    assert cli.main(["login", "work", WORK]) == 0

    stored = sandbox.gsume_home / "adc" / "work.json"
    assert json.loads(stored.read_text()) == fake_adc(WORK)
    assert stored.stat().st_mode & 0o777 == 0o600
    assert config.load_config().accounts == {"work": WORK}
    # The ADC was moved, not copied: gcloud's well-known path is empty again.
    assert not sandbox.well_known_adc.exists()
    assert not sandbox.well_known_adc.with_name(
        sandbox.well_known_adc.name + BACKUP_SUFFIX
    ).exists()

    login_call, list_call = sandbox.gcloud_calls()
    assert login_call["argv"] == ["auth", "login", WORK, "--update-adc", "--no-activate"]
    assert list_call["argv"] == ["projects", "list", f"--account={WORK}", "--format=json"]
    cache = json.loads((sandbox.gsume_home / "cache" / "projects" / "work.json").read_text())
    assert [p["projectId"] for p in cache["projects"]] == ["my-project", "other-project"]

    out, err = capfd.readouterr()
    assert out == ""  # gcloud's stdout is redirected; nothing reaches ours
    assert "You are now logged in" in err
    for secret in secrets_of(WORK):
        assert secret not in out + err


def test_login_puts_the_existing_adc_back(sandbox: Sandbox) -> None:
    sandbox.well_known_adc.write_text(USER_ADC)
    sandbox.well_known_adc.chmod(0o600)

    assert cli.main(["login", "work", WORK]) == 0

    assert sandbox.well_known_adc.read_text() == USER_ADC
    assert sandbox.well_known_adc.stat().st_mode & 0o777 == 0o600
    assert json.loads((sandbox.gsume_home / "adc" / "work.json").read_text()) == fake_adc(WORK)
    assert sorted(p.name for p in sandbox.gcloud_config.iterdir()) == [sandbox.well_known_adc.name]


def test_failed_login_changes_nothing(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    sandbox.well_known_adc.write_text(USER_ADC)
    monkeypatch.setenv("GCLOUD_STUB_LOGIN_EXIT", "1")

    assert cli.main(["login", "work", WORK]) == 1

    assert sandbox.well_known_adc.read_text() == USER_ADC
    assert not (sandbox.gsume_home / "adc").exists()
    assert not (sandbox.gsume_home / "config.toml").exists()
    assert "nothing was changed" in capfd.readouterr().err


def test_login_without_adc_output_is_an_error(
    sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    sandbox.well_known_adc.write_text(USER_ADC)
    monkeypatch.setenv("GCLOUD_STUB_SKIP_ADC", "1")

    assert cli.main(["login", "work", WORK]) == 1

    assert sandbox.well_known_adc.read_text() == USER_ADC
    assert not (sandbox.gsume_home / "adc").exists()
    assert "--update-adc" in capfd.readouterr().err


def test_login_hides_gsume_variables_from_gcloud(
    two_accounts: Sandbox, monkeypatch: pytest.MonkeyPatch
) -> None:
    # As if the shell had already been switched: the real gcloud would stop to
    # ask about GOOGLE_APPLICATION_CREDENTIALS (the stub fails outright).
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", "/somewhere/adc.json")
    monkeypatch.setenv("CLOUDSDK_CORE_ACCOUNT", PERSONAL)
    monkeypatch.setenv("CLOUDSDK_CORE_PROJECT", "hobby-project")
    # ... and gcloud would log in and list projects as the service account.
    monkeypatch.setenv("CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT", DEPLOYER)

    assert cli.main(["login", "work"]) == 0

    for call in two_accounts.gcloud_calls():
        assert call["env"] == {}


def test_login_reuses_registered_email_and_passes_force(two_accounts: Sandbox) -> None:
    assert cli.main(["login", "work", "--force"]) == 0
    assert two_accounts.gcloud_calls()[0]["argv"] == [
        "auth",
        "login",
        WORK,
        "--update-adc",
        "--no-activate",
        "--force",
    ]


def test_login_needs_an_email_for_a_new_alias(
    sandbox: Sandbox, capfd: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["login", "work"]) == 1
    assert "gsume login work <email>" in capfd.readouterr().err
    assert sandbox.gcloud_calls() == []


def test_login_refuses_to_repoint_an_alias(
    two_accounts: Sandbox, capfd: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["login", "work", PERSONAL]) == 1
    assert "already registered" in capfd.readouterr().err
    assert two_accounts.gcloud_calls() == []


@pytest.mark.parametrize("alias", ["login", "refresh", "bad/alias", "-x"])
def test_login_rejects_bad_aliases(sandbox: Sandbox, alias: str) -> None:
    assert cli.main(["login", alias, WORK]) != 0
    assert sandbox.gcloud_calls() == []


def test_interrupted_login_backup_is_restored_on_the_next_run(sandbox: Sandbox) -> None:
    backup = sandbox.well_known_adc.with_name(sandbox.well_known_adc.name + BACKUP_SUFFIX)
    backup.write_text(USER_ADC)

    assert cli.main(["login", "work", WORK]) == 0

    assert sandbox.well_known_adc.read_text() == USER_ADC
    assert not backup.exists()


def test_leftover_backup_next_to_an_adc_stops_the_login(
    sandbox: Sandbox, capfd: pytest.CaptureFixture[str]
) -> None:
    backup = sandbox.well_known_adc.with_name(sandbox.well_known_adc.name + BACKUP_SUFFIX)
    backup.write_text(USER_ADC)
    sandbox.well_known_adc.write_text('{"type": "authorized_user", "note": "newer"}')

    assert cli.main(["login", "work", WORK]) == 1

    assert "interrupted" in capfd.readouterr().err
    assert backup.read_text() == USER_ADC
    assert "newer" in sandbox.well_known_adc.read_text()
    assert sandbox.gcloud_calls() == []


def test_login_succeeds_even_if_the_project_list_fails(
    sandbox: Sandbox, capfd: pytest.CaptureFixture[str]
) -> None:
    # No project data for the account: the stub's `projects list` exits 1.
    assert cli.main(["login", "work", WORK]) == 0
    assert "project list could not be fetched" in capfd.readouterr().err
    assert (sandbox.gsume_home / "adc" / "work.json").exists()
