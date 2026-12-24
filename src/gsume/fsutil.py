"""The only code that writes files.

Everything gsume stores is either a credential or sits next to one, so there
is a single way to write: owner-only, and atomically. No other module opens a
file for writing or calls ``Path.write_text`` (see tests/test_structure.py).
"""

from __future__ import annotations

import contextlib
import os
import secrets
from pathlib import Path

PRIVATE_FILE = 0o600
PRIVATE_DIR = 0o700


def ensure_private_dir(path: Path) -> None:
    """Create ``path`` (and parents) and make ``path`` itself owner-only."""
    path.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        path.chmod(PRIVATE_DIR)


def make_private(path: Path) -> None:
    """Repair the permissions of a file that should be owner-only."""
    with contextlib.suppress(OSError):
        path.chmod(PRIVATE_FILE)


def write_private(path: Path, content: str) -> None:
    """Write ``content`` to ``path`` so that only the owner can ever read it.

    The content goes to a temp file created with O_EXCL and mode 0600, which
    then replaces ``path``. Other users cannot read it at any moment, and a
    reader sees either the old file or the new one, never half of it.
    """
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, PRIVATE_FILE)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        tmp.chmod(PRIVATE_FILE)
        tmp.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise
