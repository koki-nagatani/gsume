# gsume

Switch your Google Cloud account and project **for the current shell only**. gsume is to Google Cloud what [awsume](https://github.com/trek10inc/awsume) is to AWS.

```sh
gsume login work you@example.com   # once per account (opens a browser)
gsume work my-project              # switch this shell to work / my-project
gsume                              # pick from every project of every account
gsume work my-project --as deployer@my-project.iam.gserviceaccount.com
                                   # ... and act as a service account
gsume -u                           # switch back
```

- **One browser login per account.** A single login yields both the gcloud CLI credentials and the Application Default Credentials (ADC) that client libraries use.
- **No project registration.** Pick from the projects the account can see, or pass any project ID.
- **Environment variables only.** gsume never changes gcloud's active account or configurations, so other terminals are unaffected.
- **gcloud and ADC stay in sync.** The gcloud CLI and everything that reads ADC (client libraries, Terraform, ...) point at the same account and project.
- **Service accounts without keys.** `--as` makes both gcloud and client libraries act as a service account by impersonation, with no key file and no extra login.

> **Status: alpha.** gsume is covered by automated tests against a fake gcloud and has been used with real accounts on macOS with zsh. Commands and file layout may still change.

## Requirements

- macOS or Linux, with zsh or bash
- The [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) (`gcloud`) on your `PATH`, recent enough to support `gcloud auth login --update-adc`
- Python 3.11 or later
- [uv](https://docs.astral.sh/uv/) or [pipx](https://pipx.pypa.io/), to install gsume
- [fzf](https://github.com/junegunn/fzf) (optional; without it you choose from a numbered menu)

### Check that your shell finds gcloud

gsume runs `gcloud` for you, so check this before installing:

```sh
gcloud --version
```

If it prints version numbers, go on to [Installation](#installation).

If it prints `command not found` although the Google Cloud CLI is installed, the CLI is not on your `PATH`. This happens when its installer was not allowed to change your shell's startup file. The CLI ships a file that adds it; load that file from `~/.zshrc`:

```sh
source "$HOME/google-cloud-sdk/path.zsh.inc"
```

- For bash, put the line in `~/.bashrc` and use `path.bash.inc`.
- `$HOME/google-cloud-sdk` is where Google's installer puts the CLI unless told otherwise. If yours is elsewhere, use that directory: the file is at its top level, next to `bin/`.
- Open a new terminal afterwards, and run `gcloud --version` again.

## Installation

1. Install gsume from [PyPI](https://pypi.org/project/gsume/):

   ```sh
   uv tool install gsume    # or: pipx install gsume
   ```

   This installs a command named `gsume-core`. If your shell cannot find it afterwards, run `uv tool update-shell` (or `pipx ensurepath`) and open a new terminal.

2. Add one line to `~/.zshrc` (for bash, add it to `~/.bashrc` with `shell-init bash`):

   ```sh
   eval "$(gsume-core shell-init zsh)"
   ```

   For tab completion, put the line after `compinit`. Open a new shell and the `gsume` command is available.

3. Log in once per account:

   ```sh
   gsume login work you@example.com
   gsume login personal me@example.org
   ```

   `work` and `personal` are aliases of your choosing.

### Updating

```sh
uv tool upgrade gsume    # or: pipx upgrade gsume
```

Open a new shell afterwards, so that it loads the new `gsume` function. [CHANGELOG.md](https://github.com/koki-nagatani/gsume/blob/main/CHANGELOG.md) lists what changed in each version.

### Installing from source

To run the code on `main`, which may be ahead of the latest release, install from a clone instead:

```sh
git clone https://github.com/koki-nagatani/gsume.git
cd gsume
uv tool install .        # or: pipx install .
```

To update, pull and run `uv tool install --force --reinstall .` (or `pipx install --force .`).

## Usage

| Command | What it does |
| --- | --- |
| `gsume <account> <project>` | Switch this shell to the account and project |
| `gsume <profile>` | Switch to a pair saved in `config.toml` |
| `gsume <account>` | Choose one of the account's projects |
| `gsume` | Choose from all accounts' projects (and profiles) |
| `gsume ... --as <service-account>` | Any of the above, and also act as that service account |
| `gsume -u` | Undo the switch (unset every variable gsume exported) |
| `gsume -l` | Show accounts, cached projects and the state of this shell |
| `gsume -l <word>` | Show only the projects whose ID or name contains `<word>` |
| `gsume login <account> [email] [--force]` | Log in and store the credentials; the email can be omitted after the first time |
| `gsume refresh [account ...]` | Re-fetch the project lists |

Account aliases, profile names and (cached) project IDs complete with Tab.

Right after a switch:

```console
$ gsume work my-project
gsume: work / my-project  (you@example.com)
$ echo $CLOUDSDK_CORE_ACCOUNT $CLOUDSDK_CORE_PROJECT
you@example.com my-project
$ echo $GOOGLE_APPLICATION_CREDENTIALS
/Users/you/.config/gsume/adc/work/my-project.json
```

From here, `gcloud` acts as `you@example.com` on `my-project`, and client libraries authenticate with the file in `GOOGLE_APPLICATION_CREDENTIALS`.

### Project lists

The lists come from `gcloud projects list` and are cached per account for 24 hours. An expired list is re-fetched the next time you open the picker. If a project you just created is missing, run `gsume refresh`.

You can always switch to a project by ID, whether or not it is in the list.

### Finding a project

`gsume -l <word>` narrows the listing to projects whose ID or display name contains the word (case-insensitive):

```console
$ gsume -l billing
Projects of work matching 'billing' (2 of 14):
  billing-export  Billing Export
  my-project      Billing Reports
```

It exits with status 1 when nothing matches.

### Hidden projects

Accounts that can see a whole organization often see hundreds of `sys-<digits>` projects, which Google Apps Script creates automatically. By default gsume hides project IDs matching `sys-*` from `gsume -l`, the picker and tab completion, and `gsume -l` reports how many are hidden per account.

Change the patterns with `exclude_projects` in `config.toml` (a list of globs matched against the project ID; an empty list shows everything):

```toml
[settings]
exclude_projects = ["sys-*", "tmp-*"]
```

Hiding is display-only. The cache keeps every project, and `gsume <account> <project>` works for hidden projects too.

### Acting as a service account

Add `--as` to any switch to act as a service account in this shell. This is impersonation: you stay logged in as yourself, and Google issues short-lived tokens for the service account on your behalf. It is the Google Cloud counterpart of assuming a role.

```console
$ gsume work my-project --as deployer@my-project.iam.gserviceaccount.com
gsume: work / my-project as deployer@my-project.iam.gserviceaccount.com  (through you@example.com)
```

From here:

- `gcloud` makes every request as the service account, as if you passed `--impersonate-service-account` each time. gcloud prints a warning saying so on every command.
- Client libraries and Terraform act as the service account too. `GOOGLE_APPLICATION_CREDENTIALS` points at an ADC file of the kind `gcloud auth application-default login --impersonate-service-account` writes, which gsume derives from your stored login. No browser is involved.
- Switching without `--as`, or `gsume -u`, drops the service account again. Nothing of it is left in the shell.

A profile can name the service account (see [Configuration](#configuration)), and `--as` on the command line overrides it.

**The permission you need.** Your own account must be allowed to create tokens for the service account: the Service Account Token Creator role (`roles/iam.serviceAccountTokenCreator`), which carries the permission `iam.serviceAccounts.getAccessToken`. The IAM Service Account Credentials API must also be enabled. gsume does not grant or check any of this.

Being Owner of the project is not enough. The basic Owner role does not include `iam.serviceAccounts.getAccessToken`, so the role has to be granted explicitly, even to an account that can do everything else in the project.

**A switch cannot tell whether it will work.** Switching only writes a file and exports variables, so it succeeds even for a service account you may not use, or one that does not exist. The failure shows on the first request. To find out right after switching, ask gcloud for a token and discard it:

```sh
gcloud auth print-access-token > /dev/null && echo "impersonation works"
```

**When the permission is missing.** gcloud fails like this (the address and the surrounding lines vary):

```console
$ gcloud projects describe my-project
ERROR: (gcloud.projects.describe) PERMISSION_DENIED: Failed to impersonate [deployer@my-project.iam.gserviceaccount.com]. Make sure the account that's trying to impersonate it has access to the service account itself and the "roles/iam.serviceAccountTokenCreator" role. Permission 'iam.serviceAccounts.getAccessToken' denied on resource (or it may not exist).
...
reason: IAM_PERMISSION_DENIED
```

How to recognize it:

- `Failed to impersonate [...]` names the service account, not the resource you asked for. The request never got as far as your project; Google refused to issue the token.
- `iam.serviceAccounts.getAccessToken` and the reason `IAM_PERMISSION_DENIED` say which permission is missing, and that it is missing for you, not for the service account.
- "or it may not exist" is literal: a mistyped address gives the same error.

Client libraries report the same refusal in their own words. In Python it is `google.auth.exceptions.RefreshError: ('Unable to acquire impersonated credentials', ...)`, with Google's reason in the details.

An error that names your project or another permission instead (for example `storage.buckets.list`) is a different case: impersonation worked, and the service account itself lacks that permission.

**Granting it.** Someone who may change the service account's IAM policy grants the role to your account. Run this as yourself, not while acting as the service account (`gsume work my-project` first):

```sh
gcloud iam service-accounts add-iam-policy-binding \
  deployer@my-project.iam.gserviceaccount.com \
  --member="user:you@example.com" \
  --role="roles/iam.serviceAccountTokenCreator"
```

The change can take a few minutes to take effect. If the error persists right after granting, wait and try again before looking for another cause.

**No quota project while acting as a service account.** For your own account, gsume sets a quota project because user credentials need one. A service account does not, and sending one would require yet another permission of it, so `GOOGLE_CLOUD_QUOTA_PROJECT` is unset and the derived ADC file names none. This is also what gcloud does, and what the service account experiences when it runs as a real workload.

**Why not key files?** A service account key is a long-lived secret that works for anyone who obtains a copy, and Google recommends against creating them. Impersonation needs no key: access depends on your own login and can be revoked by removing a role. gsume therefore does not support `gcloud auth activate-service-account` or key files.

### Showing the current target in your prompt

While switched, `GSUME_PROFILE` holds `<account>/<project>`, or `<account>/<project> as <service account>` when acting as a service account. For example, in the right-hand prompt of zsh:

```sh
setopt prompt_subst
RPROMPT='${GSUME_PROFILE:+[gcp:${GSUME_PROFILE}]}'
```

## Configuration

gsume reads `~/.config/gsume/config.toml` (set `GSUME_HOME` to use another directory). `gsume login` adds accounts for you, so you only edit the file to define profiles or change settings.

```toml
[accounts]
work = "you@example.com"
personal = "me@example.org"

# Optional: name a pair you use often, then run `gsume dev`
[profiles.dev]
account = "work"
project = "my-project"

# Optional: a profile can also act as a service account (`gsume deploy`)
[profiles.deploy]
account = "work"
project = "my-project"
service_account = "deployer@my-project.iam.gserviceaccount.com"

[settings]
project_cache_ttl_hours = 24   # how long project lists are cached (default: 24)
exclude_projects = ["sys-*"]   # project IDs to hide, as globs (default: ["sys-*"])
```

Aliases and profile names may contain letters, digits, `-` and `_`.

## How it works

### gcloud credentials and ADC are separate

A machine holds two independent sets of Google Cloud credentials:

| | Used by | Usually obtained with | Stored in |
| --- | --- | --- | --- |
| gcloud credentials | `gcloud`, `bq`, `gsutil` | `gcloud auth login` | `~/.config/gcloud/credentials.db` (one entry per account) |
| ADC | Client libraries, Terraform, ... | `gcloud auth application-default login` | `~/.config/gcloud/application_default_credentials.json` (a single file) |

`gcloud config set account` only switches the first. Because there is a single ADC file, changing accounts normally means another browser login, and it is easy to end up with gcloud acting as one account while your code runs as another.

### What gsume does

**Login (once per account).** gsume runs `gcloud auth login <email> --update-adc --no-activate`. `--update-adc` makes gcloud write an ADC file with the same credentials in the same browser flow, and `--no-activate` leaves gcloud's active account alone. gsume moves that ADC file to `~/.config/gsume/adc/<account>.json` and restores whatever ADC file was at the default location before.

**Switching.** gsume exports these variables into the current shell. It does not contact the network or run gcloud, so it is instant.

| Variable | Value | Read by |
| --- | --- | --- |
| `CLOUDSDK_CORE_ACCOUNT` | Email address | gcloud CLI |
| `CLOUDSDK_CORE_PROJECT` | Project ID | gcloud CLI |
| `GOOGLE_APPLICATION_CREDENTIALS` | Path to the project's ADC file | Client libraries, Terraform, ... |
| `GOOGLE_CLOUD_PROJECT` | Project ID | Client libraries |
| `GOOGLE_CLOUD_QUOTA_PROJECT` | Project ID (unset with `--as`) | Client libraries |
| `CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT` | Service account address (only with `--as`) | gcloud CLI |
| `GSUME_PROFILE` | `<account>/<project>`, plus ` as <service account>` with `--as` | Your prompt |

Every switch decides all of these: a variable that does not apply to the new target is unset, so nothing is left over from the previous switch.

gcloud gives the environment variables `CLOUDSDK_<SECTION>_<PROPERTY>` precedence over its configuration files. gsume relies on that and neither creates nor modifies gcloud configurations.

**Per-project ADC files.** `GOOGLE_APPLICATION_CREDENTIALS` points at `~/.config/gsume/adc/<account>/<project>.json`: a copy of the account's ADC file with `quota_project_id` (the project that API quota and billing are attributed to) set to the target project. It is created the first time you switch to a project, with no browser involved. Tools that ignore `GOOGLE_CLOUD_QUOTA_PROJECT` still bill the right project.

**Service account ADC files.** With `--as`, `GOOGLE_APPLICATION_CREDENTIALS` points at `~/.config/gsume/adc/<account>/<project>.as/<service account>.json` instead. Its type is `impersonated_service_account`: it holds your account's ADC as the source credentials and the address of the IAM Credentials API to ask for a token of the service account. A client library signs in as you and exchanges that for a token of the service account that lasts an hour. The file contains no key of the service account.

**Shell integration.** A program cannot change the environment of the shell that started it. Like awsume, gsume therefore has two parts: `gsume-core` (Python) prints `export` / `unset` statements, and the `gsume` shell function evaluates them.

[SECURITY.md](https://github.com/koki-nagatani/gsume/blob/main/SECURITY.md) describes where credentials are stored and how they are handled.

## Limitations

- **The first login needs a browser.** Each account goes through the browser flow once, in `gsume login`.
- **Reauthentication policies still apply.** If your Google Workspace or Cloud Identity organization limits session length, gcloud and client libraries start failing when the session expires. Run `gsume login <account>` again (once per account, not per project).
- **Service account key files and delegation chains are not supported.** `--as` impersonates one service account directly from your own account.
- **With `--as`, code that requests no scopes gets none.** Client libraries ask for the scopes they need, so they work. A script that calls `google.auth.default()` itself and makes raw requests must pass scopes, for example `google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])`. The same holds for the ADC file gcloud writes for impersonation.
- **Client libraries need `serviceusage.services.use` on the target project** when you switch as yourself (included in roles such as Owner, Editor and Service Usage Consumer). Google Cloud requires this whenever ADC carries a quota project.
- **ADC has the same scopes as the gcloud login.** Extra scopes that you would request with `gcloud auth application-default login --scopes=...` (Google Drive, for example) are not included.
- **In a switched shell, the environment variables win over gcloud's configuration.** `gcloud config set project ...` has no effect there. Use `gsume` to switch, or `gsume -u` first.
- **`gsume -u` unsets every variable in the table above.** A `GOOGLE_CLOUD_PROJECT` (or similar) that you had set yourself before switching is not restored. Likewise, a switch unsets a `CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT` you had set yourself.
- **The default ADC file is moved aside for the duration of a login.** Programs that use the default ADC during those seconds may fail.
- Windows and fish are not supported.

## Development

See [CONTRIBUTING.md](https://github.com/koki-nagatani/gsume/blob/main/CONTRIBUTING.md) for the development setup and for how a release is made. One script runs every check a change must pass (lint, type checking, import contracts, tests, end-to-end tests in real shells, a test of the built package, and a secret scan), and CI runs the same script:

```sh
uv sync
scripts/gates.sh
```

The tests use a fake gcloud, so no Google Cloud account is needed.

Changes are recorded in [CHANGELOG.md](https://github.com/koki-nagatani/gsume/blob/main/CHANGELOG.md).

## License

[MIT](https://github.com/koki-nagatani/gsume/blob/main/LICENSE)
