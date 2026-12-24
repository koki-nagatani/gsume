"""Promises about the shape of the code, checked by reading it.

Each of these was once a sentence in a guide ("write files only through
fsutil"). As a test it cannot be forgotten, and its failure message says what
to do instead.
"""

from __future__ import annotations

import ast
import io
import re
import shutil
import tokenize
import tomllib
from collections.abc import Iterator
from pathlib import Path

import pytest
from conftest import REPO, Sandbox

from gsume import config, gcloud

SRC = REPO / "src" / "gsume"
SOURCES = sorted(SRC.rglob("*.py"))
TESTS = sorted((REPO / "tests").rglob("*.py"))
PYPROJECT = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


def relative(path: Path) -> str:
    return path.relative_to(REPO).as_posix()


def tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def dotted(node: ast.expr) -> str | None:
    """``"os.environ"`` for the expression ``os.environ``; None if it is not a plain dotted name."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = dotted(node.value)
        return f"{prefix}.{node.attr}" if prefix else None
    return None


def calls(path: Path) -> Iterator[tuple[str, str, str]]:
    """Every call in ``path`` as (where, dotted name or "", last name)."""
    for node in ast.walk(tree(path)):
        if isinstance(node, ast.Call):
            name = dotted(node.func) or ""
            last = node.func.attr if isinstance(node.func, ast.Attribute) else name
            yield f"{relative(path)}:{node.lineno}", name, last


def report(problems: list[str], instead: str) -> None:
    if problems:
        pytest.fail("\n".join([*problems, "", instead]), pytrace=False)


# --- packages and imports -----------------------------------------------------


def test_every_source_directory_is_a_package() -> None:
    missing = sorted(
        relative(directory)
        for directory in {path.parent for path in SOURCES}
        if not (directory / "__init__.py").is_file()
    )
    report(
        missing,
        "Add an __init__.py to each directory above. Without it the import "
        "contracts and the type checker do not see the modules inside.",
    )


DYNAMIC_CALLS = {"__import__", "import_module", "spec_from_file_location", "exec_module"}
CODE_FROM_TEXT = {"exec", "eval", "compile"}
STATIC_IMPORTLIB = {"resources", "metadata"}


def dynamic_imports(path: Path) -> Iterator[str]:
    for where, name, last in calls(path):
        if last in DYNAMIC_CALLS or name in CODE_FROM_TEXT:
            yield f"{where}: {name}()"
    for node in ast.walk(tree(path)):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
            modules = [f"importlib.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module or ""]
        else:
            continue
        for module in modules:
            parts = module.split(".")
            if parts[0] == "importlib" and parts[1:2] not in ([name] for name in STATIC_IMPORTLIB):
                yield f"{relative(path)}:{node.lineno}: import of {module}"


def test_nothing_is_imported_or_run_from_text() -> None:
    problems = [problem for path in SOURCES + TESTS for problem in dynamic_imports(path)]
    report(
        problems,
        "Use a normal import statement. A module loaded by name at run time, or "
        "code built from text, is invisible to the type checker and to the "
        "import contracts.",
    )


# --- one owner per dangerous operation ----------------------------------------

WRITE_METHODS = {"write_text", "write_bytes", "touch", "open", "fdopen"}
WRITE_FUNCTIONS = {"open", "shutil.copy", "shutil.copy2", "shutil.copyfile", "shutil.move"}


def test_only_fsutil_writes_files() -> None:
    problems = [
        f"{where}: {name or last}()"
        for path in SOURCES
        if path.name != "fsutil.py"
        for where, name, last in calls(path)
        if name in WRITE_FUNCTIONS
        or (last in WRITE_METHODS and name != last)
        or name.startswith("tempfile.")
    ]
    report(
        problems,
        "Call gsume.fsutil.write_private(path, content). It is the only way to "
        "write a file: owner-only (0600) from the first byte, and atomic. "
        "gsume's files hold refresh tokens or sit next to them.",
    )


# Which single module may touch each restricted API. The same names are banned
# for every other module by ruff (see banned-api in pyproject.toml), whose
# message is reused here.
OWNERS = {
    "sys.stdout": "outcome.py",
    "sys.stderr": "console.py",
    "sys.stdin": "console.py",
    "os.environ": "environment.py",
    "os.getenv": "environment.py",
    "os.open": "fsutil.py",
    "os.fdopen": "fsutil.py",
}
BANNED_API: dict[str, dict[str, str]] = PYPROJECT["tool"]["ruff"]["lint"]["flake8-tidy-imports"][
    "banned-api"
]


def restricted_uses(path: Path) -> Iterator[tuple[int, str]]:
    for node in ast.walk(tree(path)):
        if isinstance(node, ast.Attribute):
            name = dotted(node)
            if name in OWNERS:
                yield node.lineno, name
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                name = f"{node.module}.{alias.name}"
                if name in OWNERS:
                    yield node.lineno, name


def test_each_restricted_api_is_used_only_by_its_owner() -> None:
    problems = [
        f"{relative(path)}:{line}: {name} belongs to {OWNERS[name]}. {BANNED_API[name]['msg']}"
        for path in SOURCES
        for line, name in restricted_uses(path)
        if path.name != OWNERS[name]
    ]
    report(problems, "Move the code to the owner module, or call the owner's function.")


def test_only_the_owners_are_exempt_from_the_banned_api_rule() -> None:
    ignores: dict[str, list[str]] = PYPROJECT["tool"]["ruff"]["lint"]["per-file-ignores"]
    exempt = {pattern for pattern, rules in ignores.items() if "TID251" in rules}
    exempt_sources = {pattern for pattern in exempt if pattern.startswith("src/")}
    assert exempt_sources == {f"src/gsume/{owner}" for owner in OWNERS.values()}, (
        "A source file may be exempt from ruff's banned-api rule only if it is "
        "the owner of a restricted API in OWNERS above. Do not exempt other "
        "files: call the owner module instead."
    )
    assert set(OWNERS) <= set(BANNED_API)


def new_types() -> set[str]:
    """The names model.py defines with NewType."""
    return {
        target.id
        for node in tree(SRC / "model.py").body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call)
        if dotted(node.value.func) == "NewType"
        for target in node.targets
        if isinstance(target, ast.Name)
    }


def test_validated_names_are_built_only_by_their_parsers() -> None:
    types = new_types()
    assert {"Alias", "Email", "ProjectId", "ShellCode"} <= types
    problems = [
        f"{where}: {name}()"
        for path in SOURCES + TESTS
        if path != SRC / "model.py"
        for where, name, last in calls(path)
        if last in types
    ]
    report(
        problems,
        "Call the parser in gsume.model (parse_alias, parse_email, "
        "parse_project_id, parse_profile_name) instead of the type. The type "
        "means 'this text was validated'; building it directly skips the check "
        "that keeps it safe as a file name and a command argument.",
    )


def test_only_shellenv_produces_shell_code() -> None:
    problems = [
        f"{where}: {name}()"
        for path in SOURCES
        if path.name not in ("model.py", "shellenv.py")
        for where, name, last in calls(path)
        if last == "shell_code"
    ]
    report(
        problems,
        "Return code built by gsume.shellenv (render_switch, render_unset, "
        "render_environment). It quotes every value; text marked as shell code "
        "anywhere else would be eval'd by the user's shell unquoted.",
    )


# --- no silenced checks -------------------------------------------------------

SILENCER = re.compile(
    r"#\s*(noqa|type:\s*ignore|pyright:|ruff:\s*noqa|fmt:\s*(off|skip)|nosec|pragma:\s*no cover)"
)
# The parsers' `Any` enters in gsume.parsed and is declared `object` there.
ALLOWED_SILENCERS = {("src/gsume/parsed.py", "# pyright: reportAny=false")}


def comments(path: Path) -> Iterator[tuple[int, str]]:
    source = io.StringIO(path.read_text(encoding="utf-8"))
    for token in tokenize.generate_tokens(source.readline):
        if token.type == tokenize.COMMENT:
            yield token.start[0], token.string


def test_no_check_is_silenced_by_a_comment() -> None:
    problems = [
        f"{relative(path)}:{line}: {comment}"
        for path in SOURCES + TESTS
        for line, comment in comments(path)
        if SILENCER.search(comment) and (relative(path), comment) not in ALLOWED_SILENCERS
    ]
    report(
        problems,
        "Fix what the check reports instead of silencing it. If a rule really "
        "does not apply to a whole file, say so with a reason in pyproject.toml "
        "(per-file-ignores), where it is reviewed.",
    )


def test_there_are_no_runtime_dependencies() -> None:
    assert PYPROJECT["project"]["dependencies"] == [], (
        "gsume runs on the standard library alone, so installing it can never "
        "conflict with the tools it sits next to. Implement what you need, or "
        "make the dependency a development one ([dependency-groups] dev)."
    )


# --- the test environment itself ----------------------------------------------


def test_a_test_cannot_reach_the_real_machine(tmp_path: Path, sandbox: Sandbox) -> None:
    """Holds for every test, because the sandbox fixture is autouse."""
    assert Path.home() == tmp_path / "home"
    assert config.home().is_relative_to(tmp_path)
    assert gcloud.config_dir().is_relative_to(tmp_path)
    assert shutil.which("gcloud") == str(sandbox.bin / "gcloud")
    assert shutil.which("fzf") is None
    stub = (sandbox.bin / "gcloud").read_text(encoding="utf-8")
    assert "gcloud_stub.py" in stub


def test_the_sandbox_applies_to_tests_that_do_not_ask_for_it() -> None:
    fixture = next(
        node
        for node in tree(REPO / "tests" / "conftest.py").body
        if isinstance(node, ast.FunctionDef) and node.name == "sandbox"
    )
    decorators = [ast.unparse(decorator) for decorator in fixture.decorator_list]
    assert decorators == ["pytest.fixture(autouse=True)"], (
        "Keep the sandbox fixture autouse. It is what points HOME, GSUME_HOME, "
        "CLOUDSDK_CONFIG and PATH away from the real machine for every test."
    )


# --- language -----------------------------------------------------------------

JAPANESE = re.compile(r"[\u3000-\u30ff\u3400-\u9fff\uff00-\uffef]")
TEXT_ROOTS = ("src", "tests", "scripts", ".github")


def text_files() -> Iterator[Path]:
    yield from (path for path in REPO.iterdir() if path.is_file())
    for root in TEXT_ROOTS:
        yield from (
            path
            for path in (REPO / root).rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        )


def test_the_repository_is_written_in_english() -> None:
    problems: list[str] = []
    for path in text_files():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        problems += [
            f"{relative(path)}:{number}"
            for number, line in enumerate(lines, 1)
            if JAPANESE.search(line)
        ]
    report(
        problems,
        "Write code, comments and documentation in English. In test data, "
        r"spell non-ASCII characters as escapes (\u65e5).",
    )
