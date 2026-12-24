"""The only place that runs the gcloud CLI."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from gsume import console, environment, model, parsed
from gsume.errors import GsumeError
from gsume.model import Email, Project

ADC_FILENAME = "application_default_credentials.json"


def find_gcloud() -> str:
    path = shutil.which("gcloud")
    if not path:
        raise GsumeError(
            "gcloud was not found on PATH. Install the Google Cloud CLI: "
            "https://cloud.google.com/sdk/docs/install"
        )
    return path


def config_dir() -> Path:
    """gcloud's configuration directory (same rule as gcloud itself, POSIX only)."""
    return environment.gcloud_config_override() or Path.home() / ".config" / "gcloud"


def well_known_adc_path() -> Path:
    return config_dir() / ADC_FILENAME


def auth_login(email: Email, *, force: bool = False) -> int:
    """Run the browser login for ``email`` and have gcloud write the ADC file.

    --no-activate keeps gcloud's global active account untouched.
    gcloud's stdout is sent to stderr because our stdout may be eval'd.
    """
    command = [find_gcloud(), "auth", "login", email, "--update-adc", "--no-activate"]
    if force:
        command.append("--force")
    result = subprocess.run(
        command, env=environment.for_gcloud(), stdout=console.STDERR_FD, check=False
    )
    return result.returncode


def _project(item: object) -> Project | None:
    """One entry of `gcloud projects list`, or None if it is not a usable project."""
    entry = parsed.as_table(item)
    if entry is None or entry.get("lifecycleState", "ACTIVE") != "ACTIVE":
        return None
    project_id, name = entry.get("projectId"), entry.get("name")
    if not isinstance(project_id, str):
        return None
    try:
        return Project(
            id=model.parse_project_id(project_id), name=name if isinstance(name, str) else ""
        )
    except GsumeError:
        return None


def list_projects(email: Email) -> list[Project]:
    """Projects visible to ``email``, sorted by ID."""
    command = [find_gcloud(), "projects", "list", f"--account={email}", "--format=json"]
    result = subprocess.run(
        command, env=environment.for_gcloud(), stdout=subprocess.PIPE, text=True, check=False
    )
    if result.returncode != 0:
        raise GsumeError(
            f"`gcloud projects list` failed for {email} (exit {result.returncode}). "
            "If the login has expired, log in again with: gsume login <account>"
        )
    items = parsed.json_array(result.stdout or "[]")
    if items is None:
        raise GsumeError(f"`gcloud projects list` returned unexpected output for {email}")
    projects = [project for project in map(_project, items) if project is not None]
    return sorted(projects, key=lambda project: project.id)
