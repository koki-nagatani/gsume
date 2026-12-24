"""The built distributions: the files a release uploads to PyPI.

`scripts/gates.sh package` builds the sdist and the wheel and points
GSUME_DIST at them; these tests inspect them, then install the wheel into a
new virtual environment and run the command it provides. A wheel that lacks
the shell files or the entry point fails here, before a release, instead of on
a user's machine after one.
"""

from __future__ import annotations

import email
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest
from conftest import REPO, SHELL_ARGS, WORK, Sandbox, require_shell

from gsume import __version__

pytestmark = pytest.mark.package

# The version is written once, in src/gsume/__init__.py. These names fail to
# match if the build takes it from anywhere else.
SDIST = f"gsume-{__version__}.tar.gz"
WHEEL = f"gsume-{__version__}-py3-none-any.whl"
DIST_INFO = f"gsume-{__version__}.dist-info"

GIT = shutil.which("git")  # found before the sandbox replaces PATH


@pytest.fixture(scope="session")
def dist() -> Path:
    directory = os.environ.get("GSUME_DIST")
    if not directory:
        pytest.skip("nothing was built: run `scripts/gates.sh package`, which builds and checks")
    return Path(directory)


def repository_files(*paths: str) -> set[str]:
    """Files under ``paths`` that git does not ignore (.gitignore lists credential files)."""
    assert GIT, "git is needed to tell the files of the repository from ignored ones"
    not_ignored = ["ls-files", "-z", "--cached", "--others", "--exclude-standard"]
    listed = subprocess.run(
        [GIT, "-C", str(REPO), *not_ignored, "--", *paths],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return {path for path in listed.split("\0") if path and (REPO / path).is_file()}


def wheel_files(dist: Path) -> set[str]:
    with zipfile.ZipFile(dist / WHEEL) as wheel:
        return set(wheel.namelist())


def test_the_build_is_one_sdist_and_one_wheel_of_the_package_version(dist: Path) -> None:
    # uv adds a .gitignore of its own, which no upload picks up.
    built = sorted(path.name for path in dist.iterdir() if not path.name.startswith("."))
    assert built == sorted([SDIST, WHEEL]), (
        "The release uploads everything in this directory. It must hold exactly the "
        "sdist and the pure-Python wheel of the version in src/gsume/__init__.py."
    )


def test_the_wheel_holds_the_whole_package_and_nothing_else(dist: Path) -> None:
    files = wheel_files(dist)
    package = {name for name in files if not name.startswith(f"{DIST_INFO}/")}
    assert package == {path.removeprefix("src/") for path in repository_files("src/gsume")}, (
        "The wheel must hold every file of src/gsume (the shell wrapper and the "
        "completion scripts are data files, not modules) and no file git ignores."
    )
    assert f"{DIST_INFO}/licenses/LICENSE" in files


def test_the_wheel_installs_the_command(dist: Path) -> None:
    with zipfile.ZipFile(dist / WHEEL) as wheel:
        entry_points = wheel.read(f"{DIST_INFO}/entry_points.txt").decode("utf-8")
    assert entry_points.split() == ["[console_scripts]", "gsume-core", "=", "gsume.cli:main"]


def test_the_sdist_holds_only_what_builds_the_wheel_and_its_documents(dist: Path) -> None:
    with tarfile.open(dist / SDIST) as archive:
        names = {
            member.name.removeprefix(f"gsume-{__version__}/")
            for member in archive.getmembers()
            if member.isfile()
        }
    expected = repository_files(
        "src", "pyproject.toml", "README.md", "LICENSE", "CHANGELOG.md", "SECURITY.md", ".gitignore"
    )
    assert names == expected | {"PKG-INFO"}, (
        "Whatever is in the sdist is published. It holds the sources, the files the "
        "build needs and the documents, and never a file git ignores "
        "([tool.hatch.build.targets.sdist] in pyproject.toml)."
    )


def test_the_pypi_page_is_the_readme_and_nothing_needs_installing_with_it(dist: Path) -> None:
    with zipfile.ZipFile(dist / WHEEL) as wheel:
        metadata = email.message_from_string(wheel.read(f"{DIST_INFO}/METADATA").decode("utf-8"))
    assert metadata["Name"] == "gsume"
    assert metadata["Version"] == __version__
    assert metadata["Description-Content-Type"] == "text/markdown"
    assert metadata.get_payload() == (REPO / "README.md").read_text(encoding="utf-8")
    assert metadata["License-Expression"] == "MIT"
    assert metadata.get_all("Requires-Dist") is None, "gsume has no runtime dependencies"


# --- the wheel, installed -----------------------------------------------------


@pytest.fixture(scope="session")
def installed(dist: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The `bin` directory of a new virtual environment that holds only the wheel.

    `--no-index` keeps pip off the network, so the installation also fails if
    the wheel ever needs another package.
    """
    root = tmp_path_factory.mktemp("installed")
    venv = root / "venv"
    quiet = {"PATH": os.defpath, "HOME": str(root)}
    pip = [str(venv / "bin" / "python"), "-m", "pip", "--isolated", "--disable-pip-version-check"]
    for command in (
        [sys.executable, "-m", "venv", str(venv)],
        [*pip, "install", "--quiet", "--no-index", "--no-cache-dir", str(dist / WHEEL)],
    ):
        done = subprocess.run(
            command, env=quiet, cwd=root, capture_output=True, text=True, check=False, timeout=300
        )
        assert done.returncode == 0, done.stdout + done.stderr
    return venv / "bin"


def run_installed(installed: Path, *args: str) -> str:
    done = subprocess.run(
        [str(installed / args[0]), *args[1:]],
        cwd=installed,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def test_the_installed_command_is_the_wheel_not_this_checkout(installed: Path) -> None:
    location = run_installed(installed, "python", "-c", "import gsume; print(gsume.__file__)")
    assert Path(location.strip()).is_relative_to(installed.parent)
    assert run_installed(installed, "gsume-core", "--version") == f"gsume {__version__}\n"


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_the_installed_command_prints_the_wrapper_and_the_completion(
    installed: Path, shell: str
) -> None:
    shell_files = REPO / "src" / "gsume" / "shell"
    wrapper = (shell_files / "wrapper.sh").read_text(encoding="utf-8")
    completion = (shell_files / f"completion.{shell}").read_text(encoding="utf-8")
    assert run_installed(installed, "gsume-core", "shell-init", shell) == f"{wrapper}\n{completion}"


@pytest.mark.parametrize("shell", ["zsh", "bash"])
def test_a_shell_switches_with_the_installed_command(
    two_accounts: Sandbox, installed: Path, shell: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    require_shell(shell)
    monkeypatch.setenv("PATH", os.pathsep.join([str(installed), os.environ["PATH"]]))
    script = (
        f'eval "$(gsume-core shell-init {shell})"\n'
        "gsume work my-project\n"
        'echo "$(command -v gsume-core) $CLOUDSDK_CORE_ACCOUNT $GSUME_PROFILE"\n'
    )
    done = subprocess.run(
        [*SHELL_ARGS[shell], "-c", script], capture_output=True, text=True, check=False, timeout=60
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"{installed / 'gsume-core'} {WORK} work/my-project\n"
