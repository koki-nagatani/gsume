"""Per-account cache of `gcloud projects list`."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from gsume import config, console, gcloud, model, parsed
from gsume.errors import GsumeError
from gsume.fsutil import ensure_private_dir, write_private
from gsume.model import Alias, Email, Project, ProjectId


@dataclass(frozen=True)
class ProjectCache:
    email: Email
    fetched_at: float
    projects: list[Project]

    def age(self) -> float:
        return max(0.0, time.time() - self.fetched_at)

    def ids(self) -> list[ProjectId]:
        return [project.id for project in self.projects]


def cache_path(alias: Alias) -> Path:
    return config.cache_dir() / f"{alias}.json"


def _cached_project(item: object) -> Project | None:
    entry = parsed.as_table(item)
    if entry is None:
        return None
    project_id, name = entry.get("projectId"), entry.get("name", "")
    if not isinstance(project_id, str) or not isinstance(name, str):
        return None
    try:
        return Project(id=model.parse_project_id(project_id), name=name)
    except GsumeError:
        return None


def read_cache(alias: Alias, email: Email) -> ProjectCache | None:
    """The cached list for ``alias``, or None if absent, unreadable or for another email."""
    try:
        data = parsed.json_object(cache_path(alias).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    if data is None or data.get("email") != email:
        return None
    fetched_at, items = data.get("fetched_at"), parsed.as_list(data.get("projects"))
    if isinstance(fetched_at, bool) or not isinstance(fetched_at, int | float) or items is None:
        return None
    projects = [project for project in map(_cached_project, items) if project is not None]
    return ProjectCache(email=email, fetched_at=float(fetched_at), projects=projects)


def fetch(alias: Alias, email: Email) -> ProjectCache:
    """Ask gcloud for the project list and cache it."""
    cache = ProjectCache(email=email, fetched_at=time.time(), projects=gcloud.list_projects(email))
    ensure_private_dir(config.home())
    config.cache_dir().mkdir(parents=True, exist_ok=True)
    payload: parsed.Table = {
        "email": email,
        "fetched_at": cache.fetched_at,
        "projects": [{"projectId": p.id, "name": p.name} for p in cache.projects],
    }
    write_private(cache_path(alias), parsed.json_dump(payload))
    return cache


def get(alias: Alias, email: Email, ttl_seconds: float) -> ProjectCache:
    """The project list for ``alias``: from cache while fresh, otherwise re-fetched.

    If the fetch fails and an expired cache exists, the expired list is used
    (with a warning) so the picker still works offline.
    """
    cached = read_cache(alias, email)
    if cached is not None and cached.age() <= ttl_seconds:
        return cached
    console.info(f"fetching projects for {alias} ({email})...")
    try:
        return fetch(alias, email)
    except GsumeError as e:
        if cached is None:
            raise
        console.info(f"warning: {e}; using the cached list")
        return cached
