"""Interactive choice from a list: fzf when available, a numbered menu otherwise.

Both paths keep stdout untouched (it is reserved for shell code): fzf draws on
the terminal device, the menu goes through gsume.console to standard error.
"""

from __future__ import annotations

import shutil
import subprocess

from gsume import console, environment
from gsume.errors import GsumeError

_MAX_ATTEMPTS = 3


def choose(lines: list[str], *, prompt: str = "gsume> ") -> int | None:
    """Let the user pick one of ``lines``. Returns its index, or None if cancelled."""
    if not lines:
        return None
    fzf = None if environment.fzf_disabled() else shutil.which("fzf")
    if fzf:
        return _choose_fzf(fzf, lines, prompt)
    return _choose_numbered(lines)


def _choose_fzf(fzf: str, lines: list[str], prompt: str) -> int | None:
    result = subprocess.run(
        [fzf, "--prompt", prompt, "--height", "40%", "--reverse", "--no-multi"],
        input="\n".join(lines) + "\n",
        stdout=subprocess.PIPE,
        text=True,
        check=False,
    )
    if result.returncode != 0:  # 1: no match, 130: cancelled
        return None
    selected = result.stdout.rstrip("\n")
    return lines.index(selected) if selected in lines else None


def _choose_numbered(lines: list[str]) -> int | None:
    width = len(str(len(lines)))
    console.write("".join(f"{number:>{width}}) {line}\n" for number, line in enumerate(lines, 1)))
    for _ in range(_MAX_ATTEMPTS):
        console.write(f"Select [1-{len(lines)}] (empty to cancel): ")
        answer = console.read_line()
        if not answer:  # end of input
            console.write("\n")
            return None
        answer = answer.strip()
        if answer in ("", "q", "Q"):
            return None
        if answer.isdecimal() and 1 <= int(answer) <= len(lines):
            return int(answer) - 1
        console.info(f"'{answer}' is not a number between 1 and {len(lines)}")
    raise GsumeError("no valid selection")
