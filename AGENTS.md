# Working on gsume

gsume switches the Google Cloud account and project for one shell. `gsume-core` (Python, `src/gsume/`) prints shell code, and the `gsume` shell function (`src/gsume/shell/`) evals it.

## Commands

```sh
uv sync                                    # once
scripts/gates.sh                           # every check; CI runs this same script
scripts/gates.sh lint types imports test   # the fast gates, while editing
```

A change is done when `scripts/gates.sh` passes. When a gate fails, its message says what to do instead. Fix the code; do not silence the check.

## What the gates cannot see

The rules of this code base live in the gates, not in this file. Only the following need your judgment:

- Never print, log or quote the contents of an ADC file. It holds a refresh token. Name the path and the problem instead.
- While working, do not run the real `gcloud`, open a browser, or read or write the real `~/.config/gcloud` and `~/.config/gsume`. Tests are sandboxed for you; to try something by hand, build the fake environment described in [CONTRIBUTING.md](CONTRIBUTING.md).
- Use made-up names in code, tests and documentation: `you@example.com`, `my-project`.
- Record user-visible changes under `Unreleased` in [CHANGELOG.md](CHANGELOG.md).

## When you are corrected

If a review finds a mistake that a tool could have caught, do not add a sentence here. Change the design so the mistake cannot be written, or add the check: a ruff rule or banned API with a message that names the fix (`pyproject.toml`), a type, an import contract, a test in `tests/test_structure.py`, or a property in `tests/test_properties.py`. Add to this file only what no check can express.
