"""Every environment variable gsume reads or exports, in one place.

No other module touches ``os.environ`` (ruff bans it elsewhere), so this file
is the complete list of what the environment can change about gsume.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ACCOUNT = "CLOUDSDK_CORE_ACCOUNT"
PROJECT = "CLOUDSDK_CORE_PROJECT"
CREDENTIALS = "GOOGLE_APPLICATION_CREDENTIALS"
SDK_PROJECT = "GOOGLE_CLOUD_PROJECT"
QUOTA_PROJECT = "GOOGLE_CLOUD_QUOTA_PROJECT"
# gcloud's auth/impersonate_service_account property: while set, gcloud makes
# every request as that service account.
IMPERSONATE = "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT"
LABEL = "GSUME_PROFILE"

# Every variable a switch decides. Each switch exports or unsets every one of
# them, so nothing is left over from the switch before; `gsume -u` unsets all.
MANAGED_VARS = (ACCOUNT, PROJECT, CREDENTIALS, SDK_PROJECT, QUOTA_PROJECT, IMPERSONATE, LABEL)

# In the label, what separates "<account>/<project>" from a service account.
LABEL_AS = " as "


@dataclass(frozen=True)
class ActiveSwitch:
    """What this shell is switched to, as far as its environment says."""

    label: str
    account: str | None
    project: str | None
    service_account: str | None

    @property
    def target(self) -> str:
        """The "<account>/<project>" part of the label."""
        return self.label.partition(LABEL_AS)[0]


def _directory(name: str) -> Path | None:
    value = os.environ.get(name)
    return Path(value).expanduser() if value else None


def gsume_home_override() -> Path | None:
    """GSUME_HOME: where gsume keeps its files instead of ~/.config/gsume."""
    return _directory("GSUME_HOME")


def gcloud_config_override() -> Path | None:
    """CLOUDSDK_CONFIG: gcloud's own variable for its configuration directory."""
    return _directory("CLOUDSDK_CONFIG")


def fzf_disabled() -> bool:
    """GSUME_NO_FZF: use the numbered menu even when fzf is installed."""
    return bool(os.environ.get("GSUME_NO_FZF"))


def active_switch() -> ActiveSwitch | None:
    label = os.environ.get(LABEL)
    if not label:
        return None
    return ActiveSwitch(
        label=label,
        account=os.environ.get(ACCOUNT),
        project=os.environ.get(PROJECT),
        service_account=os.environ.get(IMPERSONATE) or None,
    )


def for_gcloud() -> dict[str, str]:
    """The environment for a gcloud child process: ours without MANAGED_VARS.

    gcloud must see the machine's plain state. With GOOGLE_APPLICATION_CREDENTIALS
    set, `gcloud auth login --update-adc` stops to ask for confirmation, and the
    other variables would make gcloud act as the currently assumed account,
    project or service account instead of the one named on its command line.
    """
    return {key: value for key, value in os.environ.items() if key not in MANAGED_VARS}
