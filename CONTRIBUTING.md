# Contributing

Issues and pull requests are welcome. For larger changes, please open an issue first to discuss the approach.

To report a vulnerability, follow [SECURITY.md](SECURITY.md) instead of opening an issue.

## Development setup

You need:

- Python 3.11 or later
- [uv](https://docs.astral.sh/uv/)
- zsh and bash (the end-to-end tests run real shells)
- optionally [gitleaks](https://github.com/gitleaks/gitleaks), for the `secrets` gate

You do not need a Google Cloud account or the gcloud CLI.

```sh
git clone https://github.com/koki-nagatani/gsume.git
cd gsume
uv sync
```

## The gates

One script runs every check a change must pass:

```sh
scripts/gates.sh                # all gates, in order
scripts/gates.sh lint types     # only the named gates
```

| Gate | What it runs | What it holds |
| --- | --- | --- |
| `lint` | `ruff check`, `ruff format --check` | Style, and the banned APIs in `pyproject.toml` (each message names what to use instead) |
| `types` | `basedpyright` (strict) | Zero type errors, with no baseline file and no ignore comments |
| `imports` | `lint-imports` | The layer order of the modules, and which module may import `subprocess`, `json` and the like |
| `test` | `pytest -m "not e2e and not package"` | Behavior, the structure tests and the property tests |
| `e2e` | `pytest -m e2e` | The `gsume` function in real zsh and bash; generated values eval'd by real zsh, bash and sh |
| `package` | `uv build`, `pytest -m package` | The sdist and the wheel hold what they should and nothing else; the wheel, installed into a new virtual environment, provides a working `gsume-core` |
| `secrets` | `gitleaks git` | No credential in the git history |

CI (GitHub Actions) calls the same script, one job per gate: `lint`, `types`, `imports`, `package` and `secrets` on Linux, `test` and `e2e` on Linux and macOS with Python 3.11 through 3.14. The checks are defined in `scripts/gates.sh` and `pyproject.toml` only; the workflow just says where they run.

Notes:

- `uv run ruff format .` applies the formatting that `lint` checks.
- If gitleaks is not installed, the `secrets` gate fails and tells you so. `GSUME_ALLOW_NO_GITLEAKS=1 scripts/gates.sh` skips it and reports it as not run; CI always runs it.
- Under the gates, the property tests use the same generated examples on every run, so a failure reproduces. A plain `uv run pytest` runs everything with new random examples, and skips the tests of a shell that is not installed (the `e2e` gate fails instead) and the tests of the built package (only the `package` gate builds it).
- The `package` gate leaves the files it built in `dist/`, which git ignores.

### When a gate fails

The message says what to do instead. Fix the code rather than silencing the check: `# noqa`, `# type: ignore` and similar comments are themselves rejected by a test. If a rule really does not apply to a whole file, exempt the file in `pyproject.toml` with the reason next to it.

When a review finds a mistake that a tool could have caught, add the check (or change the design so the mistake cannot be written) instead of writing the rule down in prose.

### Tests never touch real accounts

Every test runs inside temporary directories and neither reads nor writes the real `~/.config/gcloud` or `~/.config/gsume`. This does not depend on how a test is written: the `sandbox` fixture in [tests/conftest.py](tests/conftest.py) is applied to every test automatically.

- `HOME`, `GSUME_HOME` and `CLOUDSDK_CONFIG` point at temporary directories.
- `PATH` is replaced by a directory that links to a short allow-list of system tools (the shells, `grep`, and so on). The machine's own `PATH` is never searched, so a real `gcloud` or `fzf` cannot be picked up, even where one is installed (as on GitHub's Linux runners).
- A fake `gcloud` ([tests/stubs/gcloud_stub.py](tests/stubs/gcloud_stub.py)) is put on that `PATH`. It never contacts Google: `auth login` writes a fake ADC file and `projects list` returns prepared JSON.
- A `gsume-core` shim that runs the code in your checkout is also on `PATH`, so zsh and bash can call it through the wrapper function.

Please keep to these rules when you add tests:

- Do not use real account or project names. Use `you@example.com`, `my-project` and the like.
- Use fake values in ADC files (`fake-refresh-token-...`).
- Do not add anything that opens a browser or calls the real gcloud. If a test needs another system tool, add it to `SYSTEM_TOOLS` in `tests/conftest.py`.

### Trying it by hand

To try gsume without installing it, build the same fake environment yourself:

```sh
export GSUME_HOME="$(mktemp -d)" CLOUDSDK_CONFIG="$(mktemp -d)" GCLOUD_STUB_DIR="$(mktemp -d)"
mkdir -p "$GCLOUD_STUB_DIR/bin" "$GCLOUD_STUB_DIR/projects"
printf '#!/bin/sh\nexec python3 "%s/tests/stubs/gcloud_stub.py" "$@"\n' "$PWD" > "$GCLOUD_STUB_DIR/bin/gcloud"
chmod +x "$GCLOUD_STUB_DIR/bin/gcloud"
echo '[{"projectId": "my-project", "name": "My Project"}]' > "$GCLOUD_STUB_DIR/projects/you@example.com.json"
export PATH="$GCLOUD_STUB_DIR/bin:$PWD/.venv/bin:$PATH"

eval "$(gsume-core shell-init zsh)"
gsume login work you@example.com
gsume work my-project
gsume -l
```

To try it against a real account without touching your usual setup, point only `GSUME_HOME` at a temporary directory.

## Code layout

The modules form layers. A module imports only from the layers below its own (the `imports` gate checks this):

| Layer | Modules in `src/gsume/` | Responsibility |
| --- | --- | --- |
| 1 | `cli.py` | Command-line parsing and the commands. Each command returns an `Outcome` |
| 2 | `login.py`, `projects.py`, `picker.py` | `gsume login`; the project list cache; choosing with fzf or a numbered menu |
| 3 | `adc.py`, `gcloud.py`, `shellenv.py`, `outcome.py` | ADC files; running gcloud; the shell code to eval; writing standard output |
| 4 | `config.py` | Paths under `GSUME_HOME`; reading and editing `config.toml` |
| 5 | `model.py`, `environment.py`, `console.py`, `fsutil.py`, `parsed.py` | Validated names; environment variables; standard error and input; writing files; JSON and TOML |
| 6 | `errors.py` | The error type shown to the user |

`src/gsume/shell/` holds the wrapper function and the completion scripts (zsh and bash).

### Promises, and what holds them

Each thing that would be dangerous to get wrong has one owner in the code and a check that fails when anything else tries:

| Promise | Held by |
| --- | --- |
| Standard output is eval'd by the shell, so it is written once, by one function, and only on success | Commands return an `Outcome`, which cannot carry both a failure and output; `sys.stdout` and `print` are banned outside `outcome.py` (`lint`); only `cli.py` may import `outcome` (`imports`) |
| Shell code quotes every value | Only `shellenv.py` can produce the `ShellCode` type (`test`); generated values are eval'd in real shells and must read back unchanged (`e2e`) |
| A switch leaves nothing of the previous one behind (a service account, a quota project) | `shellenv.render_environment` refuses code that does not export or unset every managed variable (`test`); two generated switches eval'd in a row in real shells must end in exactly the second state (`e2e`) |
| A derived credential file is what client libraries expect | google-auth loads Application Default Credentials in a switched shell, with and without `--as` (`e2e`) |
| Files are owner-only and written atomically | `fsutil.write_private` is the only way to write a file (`test`); `os.open` is banned elsewhere (`lint`) |
| An alias, email, project ID or service account is validated before it becomes a file name, an argument or part of a URL | They are distinct types that only the parsers in `model.py` can produce (`types`, `test`); every parsed name is checked to be a safe file name and shell word, and two targets never share a credential file (`test`) |
| Only gcloud and fzf are ever run, and only from their modules | `subprocess` may be imported by `gcloud.py` and `picker.py` only (`imports`); `os.system` and `shell=True` are banned (`lint`) |
| gsume reads the environment in one place and makes no network connection | `os.environ` is banned outside `environment.py` (`lint`); network modules may not be imported (`imports`) |
| Parsed JSON and TOML are narrowed before use | Only `parsed.py` may import `json` and `tomllib` (`imports`); `Any` and `cast` are banned (`lint`, `types`) |
| No command line can break the output promises or print a credential | Generated command lines are run against a sandbox (`test`) |
| Tests cannot reach a real account | The sandbox fixture applies to every test, and a test checks that it does (`test`) |
| No runtime dependencies beyond the standard library | `test`; the wheel installs with no package index to fetch from (`package`) |
| A release holds the whole package, and no file that git ignores | The wheel and the sdist are compared with the files of the repository; the installed wheel is run through real shells (`package`) |
| The version number is written once | The build reads `__version__`; the file names, the metadata and `gsume-core --version` of the installed wheel must all show it (`package`); the newest release in `CHANGELOG.md` must be that version (`test`) |
| Only a version tag on `main` publishes, and only one job can obtain the PyPI token | `tests/test_release.py` reads the workflows: the trigger, the permissions of each job, the order of the steps, every action pinned to a commit (`test`) |
| The project page on PyPI is readable | The package metadata carries `README.md` as Markdown (`package`); every link in it is a full URL or a heading of the README (`test`) |

## Releasing

A release is a version tag. Pushing the tag `v1.2.3` starts `.github/workflows/release.yml`, which:

1. runs every gate (the same jobs as CI),
2. checks that the tag is on `main`, that it names the package version, and that `CHANGELOG.md` has notes for that version,
3. builds the sdist and the wheel and checks them (the `package` gate),
4. publishes those files to PyPI,
5. creates the GitHub Release, with that version's section of `CHANGELOG.md` as its notes and the files attached.

Nothing is published unless steps 1 to 3 all pass.

The version number is written in one place: `__version__` in `src/gsume/__init__.py`. Between releases it stays at the version released last.

### Steps

1. Open a pull request that prepares the release, and merge it:

   - Set `__version__` in `src/gsume/__init__.py` to the new version, following [Semantic Versioning](https://semver.org/spec/v2.0.0.html). (For the first release it already says `0.1.0`.)
   - In `CHANGELOG.md`, add the heading `## [1.2.3] - 2026-01-31` (the version and today's date) directly below `## [Unreleased]`. What was pending is now the section of that version, and `Unreleased` is empty.
   - Run `scripts/gates.sh`. The `test` gate fails if the two disagree.
   - To read the notes the release will carry: `uv run python scripts/release_notes.py v1.2.3 notes.md`.

2. Tag the merged commit on `main` and push the tag:

   ```sh
   git switch main
   git pull
   git tag v1.2.3
   git push origin v1.2.3
   ```

3. Watch the run (`gh run watch`, or the Actions tab). If the `pypi` environment requires approval, approve the `publish to PyPI` job when it asks.

4. Check the result: the [project page on PyPI](https://pypi.org/project/gsume/), the release on GitHub, and `uv tool upgrade gsume` on your own machine.

### When the run fails

- **Before `publish to PyPI`** (a gate, the tag check, the package check): nothing was published. Fix the cause in a pull request, then move the tag to the fixed commit: `git tag -d v1.2.3`, `git push origin :refs/tags/v1.2.3`, and tag again as in step 2.
- **After files reached PyPI**: never move the tag. PyPI does not accept the same version twice. Re-run the failed job from the Actions tab; if the published files themselves are wrong, yank the version on PyPI and release the next patch version.

### One-time setup

Publishing uses PyPI's [Trusted Publishing](https://docs.pypi.org/trusted-publishers/): PyPI accepts an upload from one named workflow of this repository, and no API token is stored anywhere. Before the first release, the maintainer registers that publisher on PyPI (for a project that does not exist yet, as a "pending publisher") with exactly these values:

| Field | Value |
| --- | --- |
| PyPI project name | `gsume` |
| Owner | `koki-nagatani` |
| Repository name | `gsume` |
| Workflow name | `release.yml` |
| Environment name | `pypi` |

The workflow file name and the environment name are part of what PyPI checks, so neither may be renamed. GitHub creates the `pypi` environment the first time the workflow runs; adding required reviewers to it (repository settings, Environments) makes every publication wait for a person's approval.

## Pull requests

- Create a branch from `main`.
- Add tests when behavior changes.
- Record user-visible changes under `Unreleased` in [CHANGELOG.md](CHANGELOG.md).
- Make sure `scripts/gates.sh` passes.
