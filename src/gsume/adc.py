"""Application Default Credentials files kept under GSUME_HOME/adc.

Layout::

    adc/<alias>.json             one per account, taken from `gcloud auth login --update-adc`
    adc/<alias>/<project>.json   derived copy whose only difference is quota_project_id
    adc/<alias>/<project>.as/<service account>.json
                                 derived file that makes client libraries act as
                                 the service account, with the account's
                                 credentials as the source

Nothing in this module prints or logs file contents: the files hold a refresh
token. Error messages name the path and the problem, never the values.

The path builders take an Alias and a ProjectId, never a plain string, so a
name that has not been validated cannot become part of a path.
"""

from __future__ import annotations

import re
from pathlib import Path

from gsume import config, parsed
from gsume.errors import GsumeError
from gsume.fsutil import ensure_private_dir, make_private, write_private
from gsume.model import Alias, ProjectId, ServiceAccount
from gsume.parsed import Table

QUOTA_PROJECT_KEY = "quota_project_id"
_REQUIRED_KEYS = ("client_id", "client_secret", "refresh_token")

DEFAULT_UNIVERSE_DOMAIN = "googleapis.com"
# The host of the token endpoint is built from this, so it must be a plain
# domain name and nothing that could redirect the request.
_UNIVERSE_DOMAIN_RE = re.compile(
    r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+"
)


def account_adc_path(alias: Alias) -> Path:
    return config.adc_dir() / f"{alias}.json"


def project_adc_path(alias: Alias, project: ProjectId) -> Path:
    return config.adc_dir() / alias / f"{project}.json"


def impersonated_adc_path(
    alias: Alias, project: ProjectId, service_account: ServiceAccount
) -> Path:
    # ".as" cannot collide with a project's own file: those end in ".json".
    return config.adc_dir() / alias / f"{project}.as" / f"{service_account}.json"


def has_account_adc(alias: Alias) -> bool:
    return account_adc_path(alias).is_file()


def parse_user_adc(text: str, source: Path) -> Table:
    """Parse an ADC file and check that it is a user (authorized_user) credential."""
    data = parsed.json_object(text)
    if data is None:
        raise GsumeError(f"{source} is not a JSON credentials file")
    kind = data.get("type")
    if kind != "authorized_user":
        shown = kind if isinstance(kind, str) else "unknown"
        raise GsumeError(
            f"{source} holds credentials of type '{shown}'; gsume only supports "
            "user accounts ('authorized_user')"
        )
    missing = [key for key in _REQUIRED_KEYS if not data.get(key)]
    if missing:
        raise GsumeError(f"{source} is missing required field(s): {', '.join(missing)}")
    return data


def store_account_adc(alias: Alias, data: Table) -> Path:
    """Save the account-level ADC (without a quota project), owner-only."""
    neutral = {key: value for key, value in data.items() if key != QUOTA_PROJECT_KEY}
    ensure_private_dir(config.home())
    ensure_private_dir(config.adc_dir())
    path = account_adc_path(alias)
    write_private(path, parsed.json_dump(neutral))
    return path


def load_account_adc(alias: Alias) -> Table:
    path = account_adc_path(alias)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise GsumeError(
            f"account '{alias}' has no stored credentials. Run: gsume login {alias}"
        ) from None
    return parse_user_adc(text, path)


def _ensure_file(path: Path, expected: str) -> Path:
    """Make ``path`` hold ``expected``, rewriting it only when it differs."""
    ensure_private_dir(config.adc_dir())
    for directory in reversed([d for d in path.parents if d.is_relative_to(config.adc_dir())]):
        ensure_private_dir(directory)
    try:
        current = path.read_text(encoding="utf-8")
    except (FileNotFoundError, UnicodeDecodeError):
        current = None
    if current != expected:
        write_private(path, expected)
    else:
        make_private(path)
    return path


def ensure_project_adc(alias: Alias, project: ProjectId) -> Path:
    """Return the ADC file for (alias, project), creating or refreshing it.

    The file is the account ADC plus ``quota_project_id``. It is rewritten
    only when it differs from what the current account ADC would produce, so
    a re-login propagates to the derived files on their next use.
    """
    data = dict(load_account_adc(alias))
    data[QUOTA_PROJECT_KEY] = project
    return _ensure_file(project_adc_path(alias, project), parsed.json_dump(data))


def _universe_domain(source: Table, alias: Alias) -> str:
    domain = source.get("universe_domain", DEFAULT_UNIVERSE_DOMAIN)
    if not isinstance(domain, str) or not _UNIVERSE_DOMAIN_RE.fullmatch(domain):
        raise GsumeError(
            f"{account_adc_path(alias)} has an unusable universe_domain. "
            f"Log in again with: gsume login {alias}"
        )
    return domain


def impersonation_url(universe_domain: str, service_account: ServiceAccount) -> str:
    """Where a client library asks for a token of ``service_account``."""
    return (
        f"https://iamcredentials.{universe_domain}/v1/projects/-/serviceAccounts/"
        f"{service_account}:generateAccessToken"
    )


def ensure_impersonated_adc(
    alias: Alias, project: ProjectId, service_account: ServiceAccount
) -> Path:
    """Return the ADC file that makes client libraries act as ``service_account``.

    It has the shape `gcloud auth application-default login
    --impersonate-service-account` writes, with the account's ADC as the
    source credentials: the library signs in as the user and asks the IAM
    Credentials API for a short-lived token of the service account. Like
    gcloud, it names no quota project. No key of the service account is
    involved, and nothing is checked here: whether the user may act as the
    service account is decided by Google when the token is requested.

    Rewritten only when it differs from what the current account ADC would
    produce, so a re-login propagates on the next use.
    """
    source = load_account_adc(alias)
    data: Table = {
        "type": "impersonated_service_account",
        "service_account_impersonation_url": impersonation_url(
            _universe_domain(source, alias), service_account
        ),
        "source_credentials": source,
        "delegates": [],
    }
    return _ensure_file(
        impersonated_adc_path(alias, project, service_account), parsed.json_dump(data)
    )
