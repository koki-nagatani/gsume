"""What a command hands back, and the one place that writes standard output.

The `gsume` shell function evals what gsume-core prints, so standard output is
not a stream commands write to as they go. A command returns an Outcome, and
`deliver` writes its text once, at the very end. Two guarantees follow from
the shape rather than from care:

- a command that fails (raises, or returns a non-zero status) prints nothing
  to standard output, so the calling shell's environment is left as it was;
- shell code can only come from gsume.shellenv, because `Outcome.shell` takes
  a ShellCode and nothing else produces one.

Only gsume.cli imports this module (an import contract), and no other module
may touch ``sys.stdout`` (a ruff rule).
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from gsume import console
from gsume.model import ShellCode


@dataclass(frozen=True)
class Outcome:
    status: int = 0
    stdout: str = ""
    is_shell_code: bool = False

    def __post_init__(self) -> None:
        if self.status != 0 and self.stdout:
            raise ValueError("a failed command must not write to standard output")

    @classmethod
    def shell(cls, code: ShellCode) -> Outcome:
        """Success, with code for the calling shell to eval."""
        return cls(stdout=code, is_shell_code=True)

    @classmethod
    def text(cls, text: str) -> Outcome:
        """Success, with text for the user (help, listings)."""
        return cls(stdout=text)

    @classmethod
    def failed(cls, status: int) -> Outcome:
        """Failure. Its explanation has already gone to standard error."""
        return cls(status=status)


def deliver(outcome: Outcome) -> int:
    """Write the outcome's text to standard output and return its exit status."""
    if outcome.stdout:
        sys.stdout.write(outcome.stdout)
        if outcome.is_shell_code and sys.stdout.isatty():
            console.info(
                "hint: this is shell code for the `gsume` function to eval. "
                'Set it up with: eval "$(gsume-core shell-init zsh)"'
            )
    return outcome.status
