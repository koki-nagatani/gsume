"""Write the notes of a release: that version's section of CHANGELOG.md.

    uv run python scripts/release_notes.py v1.2.3 notes.md [CHANGELOG.md]

The release workflow runs this before it builds anything, so a tag that does
not name the package version, or a version without notes, stops the release
there. On success the notes are written to the given file.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from gsume import __version__

REPO = Path(__file__).resolve().parent.parent
HEADING = re.compile(r"## \[(?P<name>[^\]]+)\](?: - (?P<date>\d{4}-\d{2}-\d{2}))?")
UNRELEASED = "Unreleased"


def sections(changelog: str) -> list[tuple[str, str]]:
    """The second-level sections of the changelog, in order, as (name, body)."""
    found: list[tuple[str, list[str]]] = []
    for line in changelog.split("\n"):
        if line.startswith("## "):
            heading = HEADING.fullmatch(line.rstrip())
            if heading is None or (heading["name"] != UNRELEASED) != bool(heading["date"]):
                raise SystemExit(
                    f"CHANGELOG.md: cannot read the heading '{line}'. Write a release "
                    f"as '## [1.2.3] - 2026-01-31', and pending changes under "
                    f"'## [{UNRELEASED}]'."
                )
            found.append((heading["name"], []))
        elif found:
            found[-1][1].append(line)
    return [(name, "\n".join(body).strip()) for name, body in found]


def release_notes(changelog: str, tag: str, version: str) -> str:
    if tag != f"v{version}":
        raise SystemExit(
            f"The tag {tag} does not name the package version, {version}. To release "
            f"{version}, tag v{version}. To release another version, change "
            "__version__ in src/gsume/__init__.py first."
        )
    released = [(name, body) for name, body in sections(changelog) if name != UNRELEASED]
    if not released or released[0][0] != version:
        newest = released[0][0] if released else "none"
        raise SystemExit(
            f"CHANGELOG.md: the newest release it describes is {newest}, not {version}. "
            f"Move what is under '## [{UNRELEASED}]' to a new section "
            f"'## [{version}] - <today>' below it."
        )
    notes = released[0][1]
    if not notes:
        raise SystemExit(f"CHANGELOG.md: the section of {version} is empty.")
    return notes + "\n"


def main(arguments: list[str]) -> None:
    if len(arguments) not in (2, 3):
        raise SystemExit("usage: release_notes.py <tag> <output file> [<changelog>]")
    tag, output = arguments[0], Path(arguments[1])
    changelog = Path(arguments[2]) if len(arguments) == 3 else REPO / "CHANGELOG.md"
    notes = release_notes(changelog.read_text(encoding="utf-8"), tag, __version__)
    _ = output.write_text(notes, encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
