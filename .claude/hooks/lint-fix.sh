#!/bin/sh
# PostToolUse hook: fix lint and formatting on the Python file just edited. Never blocks.
# It uses the ruff version pinned in pyproject.toml, the same one the lint gate runs.

input="$(cat)"
file_path="$(printf '%s' "$input" | jq -r '.tool_input.file_path // empty' 2>/dev/null)"

[ -n "$file_path" ] || exit 0
[ -f "$file_path" ] || exit 0
case "$file_path" in *.py) ;; *) exit 0 ;; esac

# Only files of this repository: a session opened here may also edit files elsewhere.
repo_root="$(cd "$(dirname "$0")/../.." && pwd)"
case "$file_path" in "$repo_root"/*) ;; *) exit 0 ;; esac

cd "$repo_root" || exit 0
uv run --quiet ruff check --fix --quiet "$file_path"
uv run --quiet ruff format --quiet "$file_path"
exit 0
