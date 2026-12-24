"""The validated values gsume passes around.

A plain ``str`` from the command line, a config file or gcloud becomes one of
these types only through its parser below, and the functions that build file
paths or shell code accept only these types. So "was this validated?" and "is
this the alias or the project?" are questions for the type checker, not for
the reader. Nothing outside this module constructs the types directly (see
tests/test_structure.py).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import NewType

from gsume.errors import GsumeError

Alias = NewType("Alias", str)
"""The user's name for an account. Used as a file and directory name."""

ProfileName = NewType("ProfileName", str)
"""The name of an (account, project) pair in config.toml."""

Email = NewType("Email", str)
"""The Google account behind an alias."""

ProjectId = NewType("ProjectId", str)
"""A Google Cloud project ID. Used as a file name."""

ServiceAccount = NewType("ServiceAccount", str)
"""The address of a service account to act as. Used as a file name and inside a URL."""

ShellCode = NewType("ShellCode", str)
"""Text the calling shell will ``eval``. Only gsume.shellenv produces it."""

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
# Deliberately looser than today's project ID rules: legacy IDs can be
# domain-scoped ("example.com:my-project"). It only has to be safe as a file
# name and unambiguous on the command line.
_PROJECT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:_-]{0,99}")
# Starts with a letter or digit: the address is passed to gcloud as an
# argument, where a leading "-" would make it an option.
_EMAIL_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._%+-]*@[A-Za-z0-9][A-Za-z0-9.-]*")

# Every address Google gives a service account ends in ".gserviceaccount.com":
# the ones you create (under PROJECT.iam), the default ones (under developer
# and appspot) and the service agents. Requiring the suffix catches a user
# address passed by mistake; a user cannot be impersonated.
_SERVICE_ACCOUNT_RE = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}@[A-Za-z0-9][A-Za-z0-9.-]{0,99}\.gserviceaccount\.com"
)

# Words the command line gives another meaning to.
RESERVED_NAMES = frozenset({"login", "refresh", "list", "unset", "help", "shell-init", "complete"})


@dataclass(frozen=True)
class Project:
    id: ProjectId
    name: str


def _check_name(kind: str, text: str) -> None:
    if not _NAME_RE.fullmatch(text):
        raise GsumeError(
            f"invalid {kind} name '{text}': use letters, digits, '-' and '_' "
            "(must start with a letter or digit)"
        )
    if text in RESERVED_NAMES:
        raise GsumeError(f"'{text}' is a gsume command and cannot be used as a {kind} name")


def parse_alias(text: str) -> Alias:
    _check_name("account", text)
    return Alias(text)


def parse_profile_name(text: str) -> ProfileName:
    _check_name("profile", text)
    return ProfileName(text)


def parse_email(text: str) -> Email:
    if not _EMAIL_RE.fullmatch(text):
        raise GsumeError(f"invalid email address '{text}'")
    return Email(text)


def parse_project_id(text: str) -> ProjectId:
    if not _PROJECT_RE.fullmatch(text):
        raise GsumeError(f"invalid project ID '{text}'")
    return ProjectId(text)


def parse_service_account(text: str) -> ServiceAccount:
    if not _SERVICE_ACCOUNT_RE.fullmatch(text):
        raise GsumeError(
            f"'{text}' is not a service account address "
            "(expected something like NAME@PROJECT.iam.gserviceaccount.com)"
        )
    return ServiceAccount(text)


def shell_code(text: str) -> ShellCode:
    """Mark ``text`` as code for the shell to eval. For gsume.shellenv only."""
    return ShellCode(text)
