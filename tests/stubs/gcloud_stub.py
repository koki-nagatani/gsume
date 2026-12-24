"""A fake `gcloud` for tests and demos. It never talks to Google.

It implements only what gsume calls:

    gcloud auth login EMAIL --update-adc --no-activate [--force]
    gcloud projects list --account=EMAIL --format=json

Controlled by environment variables:

    CLOUDSDK_CONFIG          required; the fake gcloud config directory
    GCLOUD_STUB_DIR          required; holds projects/<email>.json and calls.jsonl
    GCLOUD_STUB_LOGIN_EXIT   exit code for `auth login` (default 0)
    GCLOUD_STUB_SKIP_ADC     if set, `auth login` succeeds without writing the ADC file

Every call is appended to $GCLOUD_STUB_DIR/calls.jsonl with the arguments and
the gsume-managed environment variables the stub was started with.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

WATCHED_ENV = (
    "CLOUDSDK_CORE_ACCOUNT",
    "CLOUDSDK_CORE_PROJECT",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_QUOTA_PROJECT",
    "CLOUDSDK_AUTH_IMPERSONATE_SERVICE_ACCOUNT",
    "GSUME_PROFILE",
)


def fake_adc(email: str) -> dict[str, str]:
    return {
        "account": "",
        "client_id": "fake-client-id.apps.googleusercontent.com",
        "client_secret": "fake-client-secret",
        "refresh_token": f"fake-refresh-token-for-{email}",
        "type": "authorized_user",
        "universe_domain": "googleapis.com",
    }


def complain(message: str, status: int) -> int:
    print(f"gcloud stub: {message}", file=sys.stderr)
    return status


def auth_login(rest: list[str], config_dir: Path) -> int:
    emails = [a for a in rest if not a.startswith("-")]
    if len(emails) != 1 or "--update-adc" not in rest or "--no-activate" not in rest:
        return complain("unexpected `auth login` arguments", 2)
    if "GOOGLE_APPLICATION_CREDENTIALS" in os.environ:
        # The real gcloud stops here to ask for confirmation.
        return complain("GOOGLE_APPLICATION_CREDENTIALS is set", 1)
    exit_code = int(os.environ.get("GCLOUD_STUB_LOGIN_EXIT", "0"))
    if exit_code != 0:
        return complain("simulated login failure", exit_code)
    if not os.environ.get("GCLOUD_STUB_SKIP_ADC"):
        adc_path = config_dir / "application_default_credentials.json"
        adc_path.parent.mkdir(parents=True, exist_ok=True)
        adc_path.write_text(json.dumps(fake_adc(emails[0]), indent=2), encoding="utf-8")
        adc_path.chmod(0o600)
    print(f"You are now logged in as [{emails[0]}].")  # stdout, like the real thing
    return 0


def projects_list(rest: list[str], stub: Path) -> int:
    accounts = [a.split("=", 1)[1] for a in rest if a.startswith("--account=")]
    if len(accounts) != 1 or "--format=json" not in rest:
        return complain("unexpected `projects list` arguments", 2)
    data = stub / "projects" / f"{accounts[0]}.json"
    if not data.is_file():
        return complain(f"no credentials for {accounts[0]}", 1)
    sys.stdout.write(data.read_text(encoding="utf-8"))
    return 0


def main(argv: list[str]) -> int:
    config_dir = os.environ.get("CLOUDSDK_CONFIG")
    stub_dir = os.environ.get("GCLOUD_STUB_DIR")
    if not config_dir or not stub_dir:
        return complain("CLOUDSDK_CONFIG and GCLOUD_STUB_DIR must be set", 2)
    stub = Path(stub_dir)
    stub.mkdir(parents=True, exist_ok=True)
    record = {"argv": argv, "env": {k: os.environ[k] for k in WATCHED_ENV if k in os.environ}}
    with (stub / "calls.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")

    if argv[:2] == ["auth", "login"]:
        return auth_login(argv[2:], Path(config_dir))
    if argv[:2] == ["projects", "list"]:
        return projects_list(argv[2:], stub)
    return complain(f"unsupported command: {' '.join(argv)}", 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
