"""Narrowing what the JSON and TOML parsers return.

``json.loads`` and ``tomllib.loads`` hand back ``Any``, which switches the
type checker off wherever it flows. These helpers return ``object`` values
instead, which have to be narrowed with ``isinstance`` before use. This is
the only module that imports ``json`` or ``tomllib`` (an import contract).
"""

# pyright: reportAny=false
# The parsers' ``Any`` enters the program in this file and is declared
# ``object`` on the same line. tests/test_structure.py allows the setting
# above in this file only.

from __future__ import annotations

import json
import tomllib
from typing import TypeGuard

Table = dict[str, object]


def _is_table(value: object) -> TypeGuard[Table]:
    # JSON objects and TOML tables only have string keys, so this is the whole check.
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def as_table(value: object) -> Table | None:
    """``value`` if it is a JSON object or TOML table, else None."""
    return value if _is_table(value) else None


def as_list(value: object) -> list[object] | None:
    """``value`` if it is a JSON or TOML array, else None."""
    return value if _is_list(value) else None


def _load_json(text: str) -> object:
    try:
        value: object = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value


def json_object(text: str) -> Table | None:
    """``text`` as a JSON object, or None if it is not one."""
    return as_table(_load_json(text))


def json_array(text: str) -> list[object] | None:
    """``text`` as a JSON array, or None if it is not one."""
    return as_list(_load_json(text))


def json_dump(value: Table) -> str:
    """Stable, human-readable JSON text ending in a newline."""
    return json.dumps(value, sort_keys=True, indent=2) + "\n"


def toml_table(text: str) -> Table:
    """``text`` as a TOML document.

    Raises ValueError, carrying the parser's message, if it is not valid TOML.
    """
    data: object = tomllib.loads(text)
    return as_table(data) or {}


def toml_string(value: str) -> str:
    """``value`` as a quoted TOML string (JSON string syntax is valid TOML)."""
    return json.dumps(value)
