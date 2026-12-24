from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from conftest import DEPLOYER, MY_PROJECT, WORK, WORK_ALIAS, Sandbox, fake_adc

from gsume import adc
from gsume.errors import GsumeError
from gsume.parsed import Table


def mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


def test_store_account_adc_is_private_and_has_no_quota_project(sandbox: Sandbox) -> None:
    data: Table = {**fake_adc(WORK), "quota_project_id": "leftover"}
    path = adc.store_account_adc(WORK_ALIAS, data)

    assert path == sandbox.gsume_home / "adc" / "work.json"
    assert mode(path) == 0o600
    assert mode(path.parent) == 0o700
    assert json.loads(path.read_text()) == fake_adc(WORK)


def test_project_adc_is_the_account_adc_plus_quota_project(sandbox: Sandbox) -> None:
    sandbox.write_account_adc("work", WORK)
    path = adc.ensure_project_adc(WORK_ALIAS, MY_PROJECT)

    assert path == sandbox.gsume_home / "adc" / "work" / "my-project.json"
    assert mode(path) == 0o600
    assert mode(path.parent) == 0o700
    assert json.loads(path.read_text()) == {**fake_adc(WORK), "quota_project_id": "my-project"}


def test_project_adc_is_not_rewritten_when_current(sandbox: Sandbox) -> None:
    sandbox.write_account_adc("work", WORK)
    path = adc.ensure_project_adc(WORK_ALIAS, MY_PROJECT)
    os.utime(path, (1_000_000, 1_000_000))
    path.chmod(0o644)

    assert adc.ensure_project_adc(WORK_ALIAS, MY_PROJECT) == path
    assert path.stat().st_mtime == 1_000_000
    assert mode(path) == 0o600  # permissions are repaired even without a rewrite


def test_project_adc_follows_a_new_login(sandbox: Sandbox) -> None:
    sandbox.write_account_adc("work", WORK)
    path = adc.ensure_project_adc(WORK_ALIAS, MY_PROJECT)

    renewed: Table = {**fake_adc(WORK), "refresh_token": "fake-refresh-token-renewed"}
    adc.store_account_adc(WORK_ALIAS, renewed)
    adc.ensure_project_adc(WORK_ALIAS, MY_PROJECT)

    assert json.loads(path.read_text())["refresh_token"] == "fake-refresh-token-renewed"
    assert json.loads(path.read_text())["quota_project_id"] == "my-project"


def test_missing_account_adc_points_to_login(sandbox: Sandbox) -> None:
    with pytest.raises(GsumeError, match="gsume login work"):
        adc.ensure_project_adc(WORK_ALIAS, MY_PROJECT)
    assert not (sandbox.gsume_home / "adc" / "work").exists()


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        ("not json", "is not a JSON credentials file"),
        ("[]", "is not a JSON credentials file"),
        (json.dumps({"type": "service_account"}), "type 'service_account'"),
        (json.dumps({"type": "authorized_user", "client_id": "x"}), "missing required"),
    ],
)
def test_invalid_adc_is_rejected_without_leaking_values(
    sandbox: Sandbox, content: str, fragment: str
) -> None:
    path = sandbox.root / "candidate.json"
    with pytest.raises(GsumeError) as excinfo:
        adc.parse_user_adc(content, path)
    assert fragment in str(excinfo.value)


def test_error_for_incomplete_adc_names_fields_not_values(sandbox: Sandbox) -> None:
    data = {**fake_adc(WORK), "client_secret": ""}
    with pytest.raises(GsumeError) as excinfo:
        adc.parse_user_adc(json.dumps(data), sandbox.root / "x.json")
    message = str(excinfo.value)
    assert "client_secret" in message
    assert data["refresh_token"] not in message


def test_impersonated_adc_wraps_the_account_adc(sandbox: Sandbox) -> None:
    sandbox.write_account_adc("work", WORK)
    path = adc.ensure_impersonated_adc(WORK_ALIAS, MY_PROJECT, DEPLOYER)

    assert path == sandbox.gsume_home / "adc" / "work" / "my-project.as" / f"{DEPLOYER}.json"
    assert mode(path) == 0o600
    assert mode(path.parent) == 0o700
    assert json.loads(path.read_text()) == {
        "type": "impersonated_service_account",
        "service_account_impersonation_url": (
            "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/"
            f"{DEPLOYER}:generateAccessToken"
        ),
        "source_credentials": fake_adc(WORK),
        "delegates": [],
    }


def test_impersonated_adc_is_not_rewritten_when_current(sandbox: Sandbox) -> None:
    sandbox.write_account_adc("work", WORK)
    path = adc.ensure_impersonated_adc(WORK_ALIAS, MY_PROJECT, DEPLOYER)
    os.utime(path, (1_000_000, 1_000_000))
    path.chmod(0o644)

    assert adc.ensure_impersonated_adc(WORK_ALIAS, MY_PROJECT, DEPLOYER) == path
    assert path.stat().st_mtime == 1_000_000
    assert mode(path) == 0o600


def test_impersonated_adc_does_not_disturb_the_project_adc(sandbox: Sandbox) -> None:
    sandbox.write_account_adc("work", WORK)
    project_file = adc.ensure_project_adc(WORK_ALIAS, MY_PROJECT)
    before = project_file.read_text()

    adc.ensure_impersonated_adc(WORK_ALIAS, MY_PROJECT, DEPLOYER)

    assert project_file.read_text() == before
    assert json.loads(before)["type"] == "authorized_user"


def test_impersonated_adc_uses_the_universe_of_the_account(sandbox: Sandbox) -> None:
    data: Table = {**fake_adc(WORK), "universe_domain": "example-universe.test"}
    adc.store_account_adc(WORK_ALIAS, data)
    path = adc.ensure_impersonated_adc(WORK_ALIAS, MY_PROJECT, DEPLOYER)
    url = json.loads(path.read_text())["service_account_impersonation_url"]
    assert url.startswith("https://iamcredentials.example-universe.test/v1/")


@pytest.mark.parametrize(
    "domain", ["", "evil.example.com/x?", "a b.com", "googleapis.com:8080", "localhost", 5]
)
def test_impersonated_adc_refuses_an_unusable_universe(sandbox: Sandbox, domain: object) -> None:
    data: Table = {**fake_adc(WORK), "universe_domain": domain}
    adc.store_account_adc(WORK_ALIAS, data)
    with pytest.raises(GsumeError, match="universe_domain"):
        adc.ensure_impersonated_adc(WORK_ALIAS, MY_PROJECT, DEPLOYER)
    assert not (sandbox.gsume_home / "adc" / "work").exists()
