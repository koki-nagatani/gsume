# Security Policy

gsume handles Google Cloud credentials: ADC files that contain a refresh token. This document explains how to report a vulnerability and how gsume treats those credentials.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's **private vulnerability reporting** instead:

1. Open the repository's [Security tab](https://github.com/koki-nagatani/gsume/security).
2. Choose "Report a vulnerability" and fill in the form.

Include the affected version, steps to reproduce and the impact you expect. Use fake credentials in your reproduction, and never paste real tokens or account names.

Only the latest release is supported. This is a personal project, so response times are not guaranteed, but anything that could leak credentials takes priority.

## How gsume handles credentials

### Where they are stored

Everything lives under `~/.config/gsume/` (or the directory named by `GSUME_HOME`).

| Path | Contents | Mode |
| --- | --- | --- |
| `adc/<account>.json` | The account's ADC (`authorized_user` format, including a refresh token) | 0600 |
| `adc/<account>/<project>.json` | A copy of the above with `quota_project_id` added (including the refresh token) | 0600 |
| `adc/<account>/<project>.as/<service account>.json` | For `--as`: the account's ADC wrapped as the source of an `impersonated_service_account` file (including the refresh token, and no key of the service account) | 0600 |
| `config.toml` | Aliases, email addresses, profiles and settings | 0600 |
| `cache/projects/<account>.json` | Project IDs and display names | 0600 |

The gsume directory and everything under `adc/` are created with mode 0700. Files are created with mode 0600 from the start and then renamed into place, so they are never readable by other users, not even briefly.

### How they are obtained and used

- Only `gsume login` obtains credentials. gsume does not implement any OAuth flow itself. It runs `gcloud auth login <email> --update-adc --no-activate` and moves the ADC file that gcloud writes to `adc/<account>.json`.
- If an ADC file already exists at gcloud's default location (`~/.config/gcloud/application_default_credentials.json`), gsume moves it to `application_default_credentials.json.gsume-backup` in the same directory for the duration of the login and puts it back afterwards, whether the login succeeds, fails or is interrupted. During those seconds, other programs that rely on the default ADC cannot see the file.
- Switching (`gsume <account> <project>`) only copies a file and sets environment variables. It does not use the network and does not run gcloud.
- gsume reaches the network only through gcloud (`gcloud auth login` and `gcloud projects list`). gsume makes no connections of its own and collects no telemetry.
- The contents of ADC files (refresh token, client secret) are never written to standard output, standard error or logs. Error messages contain only paths and the names of missing fields.
- gsume does not touch gcloud's own credential store (`~/.config/gcloud/credentials.db` and related files) and does not change gcloud's settings (active account, configurations).

### What you should know

- The files under `adc/` are **long-lived credentials in plain text**, just like the ADC file gcloud creates. Anyone who can read them can act on Google Cloud as that account. Keep them out of backups and file sync, and never put them in a repository or container image.
- Per-project files are copies of the same refresh token. You get one more file for every project you switch to.
- Processes started from a switched shell can read the file through `GOOGLE_APPLICATION_CREDENTIALS`.
- The `gsume` function evaluates the standard output of `gsume-core`. This assumes that the `gsume-core` on your `PATH` is the genuine one, as is the case for awsume and similar tools. Only output whose first line is `# gsume:eval` is evaluated, every value is quoted for the shell, and aliases, profile names and project IDs are validated against a restricted character set.

### Removing and revoking credentials

To remove what gsume stored, delete the directories:

```sh
rm -rf ~/.config/gsume/adc      # only the stored ADC files
rm -rf ~/.config/gsume          # everything, including configuration and caches
```

Deleting the files does not invalidate the tokens. If you suspect a leak, revoke them:

- Run `gcloud auth revoke <email>` (this also revokes gcloud's own credentials for the account, which share the token), or
- Remove the access of "Google Cloud SDK" under [Third-party apps & services](https://myaccount.google.com/connections) in your Google Account.
