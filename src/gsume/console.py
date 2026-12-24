"""Talking to the person at the terminal: standard error and standard input.

Standard output is not here on purpose. The calling shell evals it, so it is
written exactly once per run, by gsume.outcome. Everything a command wants to
tell the user while it works (progress, warnings, errors, menus) goes through
this module to standard error.
"""

from __future__ import annotations

import sys

STDERR_FD = 2
"""Where a child process's stdout is sent, so it cannot reach ours."""


def info(message: str) -> None:
    """One line for the user, prefixed with the program name."""
    sys.stderr.write(f"gsume: {message}\n")


def write(text: str) -> None:
    """Raw text for the user (menus, usage), flushed so a prompt shows before input."""
    sys.stderr.write(text)
    sys.stderr.flush()


def read_line() -> str:
    """One line of the user's input; the empty string at end of input."""
    return sys.stdin.readline()
