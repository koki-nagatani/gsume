#!/bin/sh
# The checks every change must pass. CI runs this same script, one job per gate.
#
#   scripts/gates.sh             run every gate, in order
#   scripts/gates.sh lint test   run only the named gates
set -eu
cd "$(dirname "$0")/.."

ALL="lint types imports test e2e package secrets"
passed=""
not_run=""

gate_lint() { uv run ruff check . && uv run ruff format --check .; }

gate_types() {
  # A baseline hides errors. Zero errors is the only passing state.
  if [ -e .basedpyright/baseline.json ]; then
    echo "types: delete .basedpyright/baseline.json and fix the errors it hides" >&2
    return 1
  fi
  uv run basedpyright
}

gate_imports() { uv run lint-imports; }

# Generated examples are the same on every run, so a red gate reproduces.
gate_test() { HYPOTHESIS_PROFILE=gates uv run pytest -m "not e2e and not package"; }

# Through real zsh, bash and sh. A missing shell fails instead of skipping.
gate_e2e() { HYPOTHESIS_PROFILE=gates GSUME_REQUIRE_SHELLS=1 uv run pytest -m e2e; }

# Builds the sdist and the wheel into dist/, as a release does, then inspects
# them and runs the wheel installed in a clean environment. The release
# workflow uploads this same dist/.
gate_package() {
  rm -rf dist
  uv build --out-dir dist
  GSUME_DIST="$PWD/dist" GSUME_REQUIRE_SHELLS=1 uv run pytest -m package
}

gate_secrets() {
  if ! command -v gitleaks >/dev/null 2>&1; then
    if [ "${GSUME_ALLOW_NO_GITLEAKS:-}" = 1 ]; then
      not_run=" secrets"
      return 0
    fi
    echo "secrets: gitleaks is not installed (https://github.com/gitleaks/gitleaks)." >&2
    echo "secrets: install it, or set GSUME_ALLOW_NO_GITLEAKS=1 to skip this gate knowingly." >&2
    return 1
  fi
  log="$(gitleaks git --no-banner --no-color --redact . 2>&1)" || { echo "$log" >&2; return 1; }
  echo "$log"
  case "$log" in *" 0 commits scanned"*)
    echo "secrets: gitleaks scanned no commits (is this a full clone?)" >&2
    return 1 ;;
  esac
}

[ $# -gt 0 ] || set -- $ALL
for gate in "$@"; do
  case " $ALL " in
    *" $gate "*) echo "==> $gate"; "gate_$gate" ;;
    *) echo "unknown gate: $gate (gates: $ALL)" >&2; exit 2 ;;
  esac
  [ "$not_run" = " $gate" ] || passed="$passed $gate"
done
echo "gates passed:$passed"
[ -z "$not_run" ] || echo "gates NOT RUN:$not_run (gitleaks is not installed; CI runs it)"
