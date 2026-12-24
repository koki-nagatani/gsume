from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from conftest import DEPLOYER, PERSONAL, PERSONAL_ALIAS, WORK, WORK_ALIAS, Sandbox

from gsume import config, model
from gsume.errors import GsumeError

project_id = model.parse_project_id


def test_home_defaults_to_dot_config(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GSUME_HOME")
    assert config.home() == sandbox.home / ".config" / "gsume"


def test_home_follows_gsume_home(sandbox: Sandbox) -> None:
    assert config.home() == sandbox.gsume_home
    assert config.config_path() == sandbox.gsume_home / "config.toml"


def test_missing_config_is_empty(sandbox: Sandbox) -> None:
    cfg = config.load_config()
    assert cfg.accounts == {}
    assert cfg.profiles == {}
    assert cfg.cache_ttl_seconds == 24 * 3600
    assert cfg.exclude_projects == ["sys-*"]


def test_load_accounts_profiles_and_settings(sandbox: Sandbox) -> None:
    sandbox.write_config(
        f'[accounts]\nwork = "{WORK}"\n\n'
        '[profiles.dev]\naccount = "work"\nproject = "my-project"\n\n'
        "[settings]\nproject_cache_ttl_hours = 0.5\n"
    )
    cfg = config.load_config()
    assert cfg.accounts == {"work": WORK}
    assert cfg.profiles == {
        "dev": config.Profile(account=WORK_ALIAS, project=project_id("my-project"))
    }
    assert cfg.cache_ttl_seconds == 1800


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("[accounts\n", "cannot parse"),
        ('accounts = "x"\n', "[accounts] must be a table"),
        ("[accounts]\nwork = 1\n", "must be a string"),
        ('[accounts]\nwork = "not-an-email"\n', "invalid email"),
        ('[accounts]\nwork = "-x@example.com"\n', "invalid email"),
        ('[accounts]\nlogin = "you@example.com"\n', "gsume command"),
        ('[accounts]\n"bad name" = "you@example.com"\n', "invalid account name"),
        ('[profiles.dev]\naccount = "work"\nproject = "my-project"\n', "unknown account"),
        (
            '[accounts]\nwork = "you@example.com"\n[profiles.dev]\naccount = "work"\n',
            "needs string values",
        ),
        (
            '[accounts]\nwork = "you@example.com"\n'
            '[profiles.work]\naccount = "work"\nproject = "my-project"\n',
            "same name as an account",
        ),
        (
            '[accounts]\nwork = "you@example.com"\n'
            '[profiles.dev]\naccount = "work"\nproject = "bad/project"\n',
            "invalid project ID",
        ),
        (
            '[accounts]\nwork = "you@example.com"\n'
            '[profiles.dev]\naccount = "work"\nproject = "my-project"\nservice_account = 1\n',
            "service_account must be a string",
        ),
        (
            '[accounts]\nwork = "you@example.com"\n'
            '[profiles.dev]\naccount = "work"\nproject = "my-project"\n'
            'service_account = "you@example.com"\n',
            "is not a service account address",
        ),
        ("[settings]\nproject_cache_ttl_hours = -1\n", "non-negative"),
        ('[settings]\nexclude_projects = "sys-*"\n', "list of glob patterns"),
        ("[settings]\nexclude_projects = [1]\n", "list of glob patterns"),
        ('[settings]\nexclude_projects = [""]\n', "list of glob patterns"),
    ],
)
def test_invalid_config_is_rejected(sandbox: Sandbox, text: str, fragment: str) -> None:
    sandbox.write_config(text)
    with pytest.raises(GsumeError, match=r"config\.toml") as excinfo:
        config.load_config()
    assert fragment in str(excinfo.value)


@pytest.mark.parametrize("project", ["my-project", "example.com:my-project", "p123456"])
def test_valid_project_ids(project: str) -> None:
    assert model.parse_project_id(project) == project


@pytest.mark.parametrize("project", ["", "../etc", "a b", "-x", ".hidden", "a/b", "a'b", "$(x)"])
def test_invalid_project_ids(project: str) -> None:
    with pytest.raises(GsumeError):
        model.parse_project_id(project)


def test_register_account_creates_the_file(sandbox: Sandbox) -> None:
    assert config.register_account(WORK_ALIAS, WORK) is True
    path = sandbox.gsume_home / "config.toml"
    assert tomllib.loads(path.read_text())["accounts"] == {"work": WORK}
    assert config.register_account(WORK_ALIAS, WORK) is False


def test_register_account_keeps_comments_and_other_tables(sandbox: Sandbox) -> None:
    original = (
        "# my notes\n"
        "[accounts]\n"
        f'work = "{WORK}"  # day job\n'
        "\n"
        "[profiles.dev]\n"
        'account = "work"\n'
        'project = "my-project"\n'
    )
    sandbox.write_config(original)
    config.register_account(PERSONAL_ALIAS, PERSONAL)

    text = (sandbox.gsume_home / "config.toml").read_text()
    assert "# my notes" in text
    assert "# day job" in text
    cfg = config.load_config()
    assert cfg.accounts == {"work": WORK, "personal": PERSONAL}
    assert set(cfg.profiles) == {"dev"}
    # The new entry lands inside [accounts], before the next table.
    assert text.index("personal =") < text.index("[profiles.dev]")


def test_register_account_appends_accounts_table_when_missing(sandbox: Sandbox) -> None:
    sandbox.write_config("[settings]\nproject_cache_ttl_hours = 1\n")
    config.register_account(WORK_ALIAS, WORK)
    cfg = config.load_config()
    assert cfg.accounts == {"work": WORK}
    assert cfg.cache_ttl_seconds == 3600


def test_register_account_refuses_to_repoint_an_alias(sandbox: Sandbox) -> None:
    sandbox.write_config(f'[accounts]\nwork = "{WORK}"\n')
    with pytest.raises(GsumeError, match="already registered"):
        config.register_account(WORK_ALIAS, PERSONAL)


def test_register_account_reports_a_layout_it_cannot_edit(sandbox: Sandbox) -> None:
    # A dotted key defines the accounts table implicitly; a second [accounts]
    # header would be a TOML error, so the user is asked to add the line.
    sandbox.write_config(f'accounts.work = "{WORK}"\n')
    with pytest.raises(GsumeError, match="add this line"):
        config.register_account(PERSONAL_ALIAS, PERSONAL)
    assert config.load_config().accounts == {"work": WORK}


def test_config_file_is_private(sandbox: Sandbox) -> None:
    config.register_account(WORK_ALIAS, WORK)
    path: Path = sandbox.gsume_home / "config.toml"
    assert path.stat().st_mode & 0o777 == 0o600


def test_exclude_projects_default_hides_generated_projects(sandbox: Sandbox) -> None:
    cfg = config.load_config()
    assert cfg.is_excluded(project_id("sys-12345678901234567890"))
    assert not cfg.is_excluded(project_id("my-project"))
    assert not cfg.is_excluded(project_id("my-sys-project"))  # anchored at the start
    projects = [model.Project(project_id(p), "") for p in ("my-project", "sys-1", "other")]
    assert [p.id for p in cfg.visible(projects)] == ["my-project", "other"]


def test_exclude_projects_can_be_replaced_or_emptied(sandbox: Sandbox) -> None:
    sandbox.write_config('[settings]\nexclude_projects = ["tmp-*", "*-sandbox", "exact-id"]\n')
    cfg = config.load_config()
    ids = ("tmp-1", "my-sandbox", "exact-id", "sys-1", "Tmp-1")
    assert [cfg.is_excluded(project_id(p)) for p in ids] == [
        True,
        True,
        True,
        False,  # the default is replaced, not extended
        False,  # matching is case-sensitive, like project IDs
    ]

    sandbox.write_config("[settings]\nexclude_projects = []\n")
    assert not config.load_config().is_excluded(project_id("sys-1"))


def test_profile_with_a_service_account(sandbox: Sandbox) -> None:
    sandbox.write_config(
        f'[accounts]\nwork = "{WORK}"\n\n'
        '[profiles.deploy]\naccount = "work"\nproject = "my-project"\n'
        f'service_account = "{DEPLOYER}"\n\n'
        '[profiles.dev]\naccount = "work"\nproject = "my-project"\n'
    )
    profiles = config.load_config().profiles
    assert profiles[model.parse_profile_name("deploy")].service_account == DEPLOYER
    assert profiles[model.parse_profile_name("dev")].service_account is None


@pytest.mark.parametrize(
    "address",
    [
        "deployer@my-project.iam.gserviceaccount.com",
        "deployer@my-project.example.com.iam.gserviceaccount.com",  # domain-scoped project
        "123456789012-compute@developer.gserviceaccount.com",
        "my-project@appspot.gserviceaccount.com",
        "service-123456789012@gcp-sa-pubsub.iam.gserviceaccount.com",
    ],
)
def test_valid_service_accounts(address: str) -> None:
    assert model.parse_service_account(address) == address


@pytest.mark.parametrize(
    "address",
    [
        "",
        "deployer",
        "you@example.com",
        "-deployer@my-project.iam.gserviceaccount.com",
        ".deployer@my-project.iam.gserviceaccount.com",
        "dep loyer@my-project.iam.gserviceaccount.com",
        "deployer@my-project.iam.gserviceaccount.com\n",
        "deployer@my-project.iam.gserviceaccount.com:generateAccessToken",
        "x/deployer@my-project.iam.gserviceaccount.com",
        "deployer@my-project.iam.gserviceaccount.com.example.com",
        "deployer@evil.example.com/gserviceaccount.com",
        "a@b@my-project.iam.gserviceaccount.com",
    ],
)
def test_invalid_service_accounts(address: str) -> None:
    with pytest.raises(GsumeError, match="is not a service account address"):
        model.parse_service_account(address)
