"""`gsume login`: one browser login per account, yielding gcloud auth and ADC."""

from __future__ import annotations

import contextlib
import signal
from collections.abc import Generator
from pathlib import Path
from types import FrameType

from gsume import adc, config, console, gcloud
from gsume.errors import GsumeError
from gsume.model import Alias, Email
from gsume.parsed import Table

BACKUP_SUFFIX = ".gsume-backup"


def _raise_exit(signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(128 + signum)


@contextlib.contextmanager
def _terminate_as_exception() -> Generator[None]:
    """Turn SIGTERM/SIGHUP into SystemExit so `finally` blocks still run."""
    signals = (signal.SIGTERM, signal.SIGHUP)
    previous = [signal.signal(sig, _raise_exit) for sig in signals]
    try:
        yield
    finally:
        for sig, old in zip(signals, previous, strict=True):
            signal.signal(sig, old)


def _recover_stale_backup(adc_path: Path, backup: Path) -> None:
    """Deal with a backup left behind by a login that was killed mid-way."""
    if not backup.exists():
        return
    if adc_path.exists():
        raise GsumeError(
            "a previous `gsume login` was interrupted and left a backup of your "
            f"ADC file:\n  {backup}\nA file also exists at:\n  {adc_path}\n"
            "Keep the one you want at the second path, delete the other, and retry."
        )
    backup.replace(adc_path)
    console.info(f"restored {adc_path} from a backup left by an interrupted login")


def _email_for(alias: Alias, given: Email | None) -> Email:
    """The email to log in with, checked against what config.toml already says."""
    cfg = config.load_config()
    registered = cfg.accounts.get(alias)
    if given is None:
        if registered is None:
            raise GsumeError(
                f"account '{alias}' is not registered yet; give its email address: "
                f"gsume login {alias} <email>"
            )
        return registered
    if registered is not None and registered != given:
        raise GsumeError(
            f"account '{alias}' is already registered as {registered} in {cfg.path}; "
            "use another alias or edit that file"
        )
    if alias in cfg.profiles:
        raise GsumeError(f"'{alias}' is already used as a profile name in {cfg.path}")
    return given


def _login_and_take_adc(email: Email, *, force: bool) -> Table:
    """Run the gcloud login and return the ADC it wrote, leaving no trace of it.

    gcloud writes the ADC to its well-known path, which may already hold the
    user's own ADC. That file is moved aside first and put back afterwards,
    whether the login succeeds, fails or is interrupted.
    """
    adc_path = gcloud.well_known_adc_path()
    backup = adc_path.with_name(adc_path.name + BACKUP_SUFFIX)
    _recover_stale_backup(adc_path, backup)

    new_adc: Table | None = None
    with _terminate_as_exception():
        had_original = adc_path.exists()
        if had_original:
            adc_path.replace(backup)
        try:
            returncode = gcloud.auth_login(email, force=force)
            if returncode == 0 and adc_path.is_file():
                new_adc = adc.parse_user_adc(adc_path.read_text(encoding="utf-8"), adc_path)
        finally:
            # Put the machine-wide ADC back exactly as it was.
            adc_path.unlink(missing_ok=True)
            if had_original:
                backup.replace(adc_path)

    if returncode != 0:
        raise GsumeError(f"`gcloud auth login` failed (exit {returncode}); nothing was changed")
    if new_adc is None:
        raise GsumeError(
            "gcloud finished without writing an ADC file. gsume needs a gcloud "
            "version that supports `gcloud auth login --update-adc`."
        )
    return new_adc


def run_login(alias: Alias, email: Email | None, *, force: bool = False) -> Email:
    """Log ``alias`` in and store its ADC. Returns the account's email."""
    email = _email_for(alias, email)
    gcloud.find_gcloud()
    console.info(f"logging in as {email} (a browser window will open)")
    new_adc = _login_and_take_adc(email, force=force)
    adc.store_account_adc(alias, new_adc)
    config.register_account(alias, email)
    console.info(f"account '{alias}' ({email}) is ready")
    return email
