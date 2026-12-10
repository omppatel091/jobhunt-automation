"""Configuration loading for profile, keywords, sources, and workspace paths."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


def resolve_project_root(root: Path | str | None = None) -> Path:
    """Resolve workspace root from explicit argument, JOBHUNT_ROOT env, or package parent."""
    if root is not None:
        return Path(root).resolve()
    env_root = os.getenv("JOBHUNT_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parents[2]


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data if isinstance(data, dict) else {}


@dataclass(slots=True)
class AppConfig:
    root: Path
    profile: dict[str, Any]
    keywords: dict[str, Any]
    sources: dict[str, Any]

    @property
    def db_path(self) -> Path:
        return self.root / "data" / "jobhunt.db"

    @property
    def browser_profile_dir(self) -> Path:
        return self.root / "data" / "browser_profile"

    @property
    def digests_dir(self) -> Path:
        return self.root / "output" / "digests"

    @property
    def tailored_dir(self) -> Path:
        return self.root / "output" / "tailored"

    @property
    def master_resume_path(self) -> Path:
        return self.root / "profile" / "master_resume.md"

    @property
    def cover_letter_base_path(self) -> Path:
        return self.root / "profile" / "cover_letter_base.md"


def load_config(root: Path | str | None = None) -> AppConfig:
    """Load .env and all YAML config files under config/."""
    project_root = resolve_project_root(root)
    load_dotenv(project_root / ".env", override=False)
    cfg_dir = project_root / "config"
    return AppConfig(
        root=project_root,
        profile=_load_yaml(cfg_dir / "profile.yaml"),
        keywords=_load_yaml(cfg_dir / "keywords.yaml"),
        sources=_load_yaml(cfg_dir / "sources.yaml"),
    )
