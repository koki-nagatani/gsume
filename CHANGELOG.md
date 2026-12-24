# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-24

### Added

- `gsume <account> <project>`: switch the account and project for the current shell only, through environment variables (`CLOUDSDK_CORE_ACCOUNT`, `CLOUDSDK_CORE_PROJECT`, `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_QUOTA_PROJECT`, `GSUME_PROFILE`).
- `gsume login <account> [email]`: obtain gcloud credentials and ADC in a single browser flow with `gcloud auth login --update-adc --no-activate`, and store the ADC per account. An ADC file already at the default location is restored afterwards.
- Per-project ADC files (with `quota_project_id`) are created on the first switch, without a browser.
- `gsume` and `gsume <account>`: choose from the projects visible to the account, with fzf or a numbered menu. Lists are cached with an expiry and re-fetched with `gsume refresh`.
- Profiles in `config.toml` that name an account and project pair, used as `gsume <profile>`.
- `gsume -l` to show accounts, cached projects and the current state, and `gsume -u` to undo a switch.
- `gsume -l <word>`: show only the projects whose ID or display name contains the word (case-insensitive).
- `exclude_projects` setting: a list of glob patterns for project IDs to hide from `gsume -l`, the picker and tab completion. It defaults to `["sys-*"]`, which hides the projects Google Apps Script creates automatically. `gsume -l` reports the number of hidden projects per account, and hidden projects can still be switched to by ID.
- Shell wrapper and tab completion for zsh and bash (`eval "$(gsume-core shell-init zsh)"`).
- `gsume <account> <project> --as <service-account>`: act as a service account by impersonation, for gcloud (`CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT`) and for client libraries (an `impersonated_service_account` ADC file derived from the account's stored login, with no browser and no key file). Requires the Service Account Token Creator role on the service account. `--as` works with every way of switching, and a profile can set `service_account`.
- Service account key files are deliberately not supported: they are long-lived secrets, and impersonation needs none.
- Releases are published on PyPI. Install with `uv tool install gsume` or `pipx install gsume`, and update with `uv tool upgrade gsume` or `pipx upgrade gsume`.

### Changed

- Every switch now decides every variable gsume manages: a variable that does not apply to the new target is unset. Switching without `--as`, and `gsume -u`, therefore always drop a service account, including a `CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT` set by hand.
- `GSUME_PROFILE` is `<account>/<project> as <service account>` while acting as a service account, and `gsume -l` shows it.

### Security

- An account's email address must start with a letter or digit, so it can never be read as an option by gcloud.
