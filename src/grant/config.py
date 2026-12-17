"""Resolve a checkout's layout without importing anything from the target repository."""

import subprocess
import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, field_validator


class Layout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    records: Path = Path("docs/project")
    roadmap: Path = Path("docs/research/roadmap.md")
    specs: Path = Path("docs/specs")

    @field_validator("records", "roadmap", "specs")
    @classmethod
    def relative(cls, path: Path) -> Path:
        if path.is_absolute() or ".." in path.parts or not path.parts or ".git" in path.parts:
            raise ValueError("use a path inside the repository")
        return path


def layout(root: Path, commit: str | None = None) -> Layout:
    # Each endpoint owns its paths. Moving the records must not hide their history.
    if commit is not None:
        entry = subprocess.check_output(["git", "ls-tree", commit, "--", "grant.toml"], cwd=root)
        if not entry:
            return Layout()
        if not entry.startswith((b"100644 ", b"100755 ")):
            raise ValueError("grant.toml must be a regular file")
        text = subprocess.check_output(["git", "show", f"{commit}:grant.toml"], cwd=root, text=True)
    else:
        path = root / "grant.toml"
        if path.is_symlink():
            raise ValueError("grant.toml must be a regular file")
        if not path.exists():
            return Layout()
        text = path.read_text(encoding="utf-8")
    config = Layout.model_validate(tomllib.loads(text))
    return config
