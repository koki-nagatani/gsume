"""The release: version, changelog, release notes and the workflows that publish.

A release cannot be rehearsed (it needs a tag and PyPI), so what it relies on
is checked here on every change instead.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO
from hypothesis import given
from hypothesis import strategies as st
from release_notes import UNRELEASED, release_notes, sections

from gsume import __version__

CHANGELOG = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
README = (REPO / "README.md").read_text(encoding="utf-8")
WORKFLOWS = REPO / ".github" / "workflows"
TAG = f"v{__version__}"

EXAMPLE = f"""# Changelog

Introduction.

## [{UNRELEASED}]

### Added

- Not released yet.

## [{__version__}] - 2026-01-31

### Added

- The newest release.

### Fixed

- A bug.

## [0.0.1] - 2026-01-01

- The first release.
"""


# --- release notes ------------------------------------------------------------


def test_the_notes_are_the_section_of_the_released_version() -> None:
    assert release_notes(EXAMPLE, TAG, __version__) == (
        "### Added\n\n- The newest release.\n\n### Fixed\n\n- A bug.\n"
    )


@pytest.mark.parametrize("tag", [__version__, "v9.9.9", f"v{__version__}rc1", f"V{__version__}"])
def test_a_tag_that_does_not_name_the_package_version_is_refused(tag: str) -> None:
    with pytest.raises(SystemExit, match="does not name the package version"):
        _ = release_notes(EXAMPLE, tag, __version__)


@pytest.mark.parametrize(
    "changelog",
    [
        f"## [{UNRELEASED}]\n\n- Only pending changes.\n",
        f"## [{UNRELEASED}]\n\n## [9.9.9] - 2026-02-01\n\n- Newer.\n\n"
        f"## [{__version__}] - 2026-01-31\n\n- This one.\n",
        "## [0.0.1] - 2026-01-01\n\n- An older release.\n",
    ],
)
def test_a_version_that_is_not_the_newest_in_the_changelog_is_refused(changelog: str) -> None:
    with pytest.raises(SystemExit, match="the newest release it describes is"):
        _ = release_notes(changelog, TAG, __version__)


def test_a_release_without_notes_is_refused() -> None:
    changelog = f"## [{__version__}] - 2026-01-31\n\n## [0.0.1] - 2026-01-01\n\n- First.\n"
    with pytest.raises(SystemExit, match="is empty"):
        _ = release_notes(changelog, TAG, __version__)


@pytest.mark.parametrize(
    "heading",
    [
        f"## {__version__}",
        f"## [{__version__}]",
        f"## [{__version__}] - January 31",
        f"## [{UNRELEASED}] - 2026-01-31",
        "## Releases",
    ],
)
def test_a_heading_that_cannot_be_read_is_refused(heading: str) -> None:
    with pytest.raises(SystemExit, match="cannot read the heading"):
        _ = sections(f"# Changelog\n\n{heading}\n\n- Something.\n")


LINES = st.lists(
    st.text(st.characters(codec="utf-8", exclude_characters="\n\r#"), min_size=1).map(
        lambda text: "- " + text
    ),
    min_size=1,
    max_size=4,
)


@given(pending=LINES, released=LINES, older=LINES)
def test_the_notes_never_take_a_line_from_another_section(
    pending: list[str], released: list[str], older: list[str]
) -> None:
    newest, oldest = f"## [{__version__}] - 2026-01-31", "## [0.0.1] - 2026-01-01"
    changelog = "\n".join([f"## [{UNRELEASED}]", *pending, newest, *released, oldest, *older])
    assert release_notes(changelog, TAG, __version__) == "\n".join(released).strip() + "\n"


def test_the_script_writes_the_notes_or_nothing(tmp_path: Path) -> None:
    script = str(REPO / "scripts" / "release_notes.py")
    changelog = tmp_path / "CHANGELOG.md"
    _ = changelog.write_text(EXAMPLE, encoding="utf-8")

    def run(tag: str, output: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, script, tag, str(output), str(changelog)],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )

    good = run(TAG, tmp_path / "good.md")
    assert (good.returncode, good.stdout, good.stderr) == (0, "", "")
    assert (tmp_path / "good.md").read_text(encoding="utf-8").startswith("### Added\n")

    bad = run("v9.9.9", tmp_path / "bad.md")
    assert bad.returncode == 1
    assert "does not name the package version" in bad.stderr
    assert not (tmp_path / "bad.md").exists()


# --- this repository's changelog ----------------------------------------------


def test_the_changelog_and_the_package_version_agree() -> None:
    """Between releases, and in the pull request that prepares one."""
    names = [name for name, _ in sections(CHANGELOG)]
    assert names[0] == UNRELEASED, "Keep '## [Unreleased]' as the first section of CHANGELOG.md."
    released = names[1:]
    assert len(set(released)) == len(released), "CHANGELOG.md describes a version twice."
    # Before the first release there is no released section yet.
    assert released[:1] in ([], [__version__]), (
        f"The newest release in CHANGELOG.md is {released[0]}, but __version__ in "
        f"src/gsume/__init__.py is {__version__}. A release changes both in one "
        "pull request (see Releasing in CONTRIBUTING.md)."
    )


def test_what_is_pending_can_become_release_notes() -> None:
    pending = dict(sections(CHANGELOG))[UNRELEASED]
    if not pending:
        return
    prepared = CHANGELOG.replace(
        f"## [{UNRELEASED}]", f"## [{UNRELEASED}]\n\n## [9.9.9] - 2026-01-31", 1
    )
    assert release_notes(prepared, "v9.9.9", "9.9.9") == pending + "\n"


# --- the page on PyPI -----------------------------------------------------------

LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")


def anchor(heading: str) -> str:
    """The anchor GitHub and PyPI give a heading."""
    text = re.sub(r"[^\w\- ]", "", heading.strip().lower())
    return "#" + text.replace(" ", "-")


def test_readme_links_work_outside_the_repository() -> None:
    """PyPI shows README.md as the project page, where a relative link leads nowhere."""
    headings = {anchor(line.lstrip("#")) for line in README.splitlines() if line.startswith("#")}
    broken = [
        target
        for target in LINK.findall(README)
        if not (target.startswith("https://") or target in headings)
    ]
    assert not broken, (
        f"README.md links to {broken}. Link to a heading of the README (#name) or use a "
        "full URL (https://github.com/koki-nagatani/gsume/blob/main/<file>)."
    )


# --- the workflows --------------------------------------------------------------


def workflow(name: str) -> str:
    return (WORKFLOWS / name).read_text(encoding="utf-8")


def jobs(text: str) -> dict[str, str]:
    """The jobs of a workflow, as text. Enough for these checks; not a YAML parser."""
    body = text.partition("\njobs:\n")[2]
    parts = re.split(r"^  ([\w-]+):\n", body, flags=re.MULTILINE)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def actions(text: str) -> list[str]:
    return re.findall(r"^\s*(?:- )?uses: (\S+)", text, flags=re.MULTILINE)


def test_every_action_is_pinned_to_a_commit() -> None:
    """A tag can be moved to other code; a commit hash cannot."""
    floating = [
        f"{path.name}: {used}"
        for path in sorted(WORKFLOWS.glob("*.yml"))
        for used in actions(path.read_text(encoding="utf-8"))
        if not (used.startswith("./") or re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", used))
    ]
    assert not floating, (
        f"{floating}: write the full commit hash after the @, and the version in a comment."
    )


def test_ci_runs_every_gate() -> None:
    script = (REPO / "scripts" / "gates.sh").read_text(encoding="utf-8")
    listed = re.search(r'^ALL="([^"]+)"$', script, flags=re.MULTILINE)
    assert listed is not None
    ci = workflow("ci.yml")
    run = set(re.findall(r"scripts/gates\.sh ([a-z0-9]+)$", ci, flags=re.MULTILINE))
    for matrix in re.findall(r"^\s*gate: \[([^\]]+)\]$", ci, flags=re.MULTILINE):
        run |= set(matrix.replace(",", " ").split())
    assert run == set(listed[1].split()), (
        "Every gate of scripts/gates.sh has a job in .github/workflows/ci.yml, and CI "
        "runs nothing that is not a gate."
    )


def test_a_release_starts_from_a_version_tag_and_nothing_else() -> None:
    text = workflow("release.yml")
    triggers = text.partition("\non:\n")[2].partition("\n\n")[0]
    assert triggers == '  push:\n    tags: ["v*"]'
    assert "\npermissions:\n  contents: read\n" in text, "by default a job can only read"


def test_only_the_publishing_job_can_obtain_a_pypi_token() -> None:
    text = workflow("release.yml")
    release = jobs(text)
    assert set(release) == {"gates", "build", "publish", "github-release"}

    assert [name for name, job in release.items() if "id-token: write" in job] == ["publish"]
    assert "id-token" not in text.partition("\njobs:\n")[0]
    publish = release["publish"]
    assert "    environment:\n      name: pypi\n" in publish, (
        "PyPI trusts the environment named pypi of the file release.yml; keep both names."
    )
    assert "    needs: [gates, build]\n" in publish, "nothing is published before the gates pass"
    # A job that can obtain the token runs no code from the repository.
    assert [used.split("@")[0] for used in actions(publish)] == [
        "actions/download-artifact",
        "pypa/gh-action-pypi-publish",
    ]
    assert "run:" not in publish

    assert [name for name, job in release.items() if "contents: write" in job] == ["github-release"]
    assert "    needs: publish\n" in release["github-release"]


def test_a_release_checks_the_tag_and_publishes_what_the_package_gate_checked() -> None:
    build = jobs(workflow("release.yml"))["build"]
    steps = [
        'scripts/release_notes.py "$GITHUB_REF_NAME" release-notes.md',
        "scripts/gates.sh package",
        "actions/upload-artifact@",
    ]
    positions = [build.find(step) for step in steps]
    assert -1 not in positions
    assert positions == sorted(positions), "check the tag, then build and check, then hand over"
    assert "gates:\n    name: gates\n    uses: ./.github/workflows/ci.yml\n" in workflow(
        "release.yml"
    )
    assert "\n  workflow_call:" in workflow("ci.yml")
