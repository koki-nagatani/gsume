"""The shell code gsume-core prints for the `gsume` wrapper function to eval.

This is the only module that produces ShellCode. Two things hold by the shape
of `render_environment` rather than by care:

- Every value is passed through ``shlex.quote``, so whatever a value contains
  (spaces, quotes, ``$``, backticks, newlines) the shell reads it back as that
  exact text and runs nothing.
- The code decides every managed variable: each is exported or unset. So the
  environment after a switch depends on that switch alone, and nothing (a
  service account, a quota project) is left over from the one before.

tests/test_properties.py checks both against real shells.
"""

from __future__ import annotations

import shlex
from collections.abc import Mapping
from pathlib import Path

from gsume import environment, model
from gsume.model import Alias, Email, ProjectId, ServiceAccount, ShellCode

# The wrapper evals stdout only when it starts with this line, so help text or
# any other accidental output is never executed.
EVAL_MARKER = "# gsume:eval"


def profile_label(
    alias: Alias, project: ProjectId, service_account: ServiceAccount | None = None
) -> str:
    target = f"{alias}/{project}"
    return target if service_account is None else f"{target}{environment.LABEL_AS}{service_account}"


def render_environment(variables: Mapping[str, str | None]) -> ShellCode:
    """Code that leaves each managed variable exported with its value, or unset (None).

    ``variables`` must name every managed variable, and nothing else.
    """
    if set(variables) != set(environment.MANAGED_VARS):
        raise ValueError("a switch must decide every managed variable, and only those")
    lines = [EVAL_MARKER]
    unset: list[str] = []
    for name in environment.MANAGED_VARS:
        value = variables[name]
        if value is None:
            unset.append(name)
        else:
            lines.append(f"export {name}={shlex.quote(value)}")
    if unset:
        lines.append(f"unset {' '.join(unset)}")
    return model.shell_code("\n".join(lines) + "\n")


def render_switch(
    alias: Alias,
    email: Email,
    project: ProjectId,
    adc_file: Path,
    service_account: ServiceAccount | None = None,
) -> ShellCode:
    variables: dict[str, str | None] = dict.fromkeys(environment.MANAGED_VARS)
    variables[environment.ACCOUNT] = email
    variables[environment.PROJECT] = project
    variables[environment.CREDENTIALS] = str(adc_file)
    variables[environment.SDK_PROJECT] = project
    variables[environment.LABEL] = profile_label(alias, project, service_account)
    if service_account is None:
        # User credentials need a quota project for many APIs.
        variables[environment.QUOTA_PROJECT] = project
    else:
        # A service account needs none, and sending one would demand an extra
        # permission of it. gcloud does the same when it impersonates.
        variables[environment.IMPERSONATE] = service_account
    return render_environment(variables)


def render_unset() -> ShellCode:
    return render_environment(dict.fromkeys(environment.MANAGED_VARS))
