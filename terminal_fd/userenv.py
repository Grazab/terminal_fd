"""Friendly names for the user's personal folders.

Non-technical users think in terms of "my desktop", "my documents", etc.
This module maps those words to real paths and makes sure the common
folders exist, so requests like "make a folder on my desktop" just work.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

# (friendly label, xdg name, default folder under home)
COMMON = (
    ("Desktop", "DESKTOP", "Desktop"),
    ("Documents", "DOCUMENTS", "Documents"),
    ("Downloads", "DOWNLOAD", "Downloads"),
    ("Pictures", "PICTURES", "Pictures"),
    ("Music", "MUSIC", "Music"),
    ("Videos", "VIDEOS", "Videos"),
    ("Templates", "TEMPLATES", "Templates"),
    ("Public", "PUBLICSHARE", "Public"),
)

# Only these are auto-created on first run (the ones beginners reach for).
_AUTO_CREATE = {"Desktop", "Documents", "Downloads", "Pictures"}


def home() -> Path:
    return Path.home()


def _xdg(xdg_name: str) -> str | None:
    """Ask the desktop's xdg-user-dir tool for the real location, if present."""
    if not shutil.which("xdg-user-dir"):
        return None
    try:
        out = subprocess.run(
            ["xdg-user-dir", xdg_name], capture_output=True, text=True, timeout=3
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    # xdg prints $HOME when a folder is unset; treat that as "not configured".
    if not out or out == str(home()):
        return None
    return out


def locations() -> dict[str, str]:
    """Return {friendly label: real path} for the user's personal folders."""
    result: dict[str, str] = {}
    for label, xdg_name, default in COMMON:
        result[label] = _xdg(xdg_name) or str(home() / default)
    return result


def ensure_common_folders() -> list[str]:
    """Create the common personal folders if missing. Returns created paths."""
    created: list[str] = []
    for label, _xdg_name, default in COMMON:
        if label not in _AUTO_CREATE:
            continue
        folder = home() / default
        if not folder.exists():
            try:
                folder.mkdir(parents=True, exist_ok=True)
                created.append(str(folder))
            except OSError:
                pass
    return created


def resolve_friendly(name: str) -> str | None:
    """Turn 'desktop' or 'my documents' into a real path, else None."""
    key = name.strip().strip("'\"").lower()
    for prefix in ("my ", "the "):
        if key.startswith(prefix):
            key = key[len(prefix):]
    if key in ("home", "home folder", "my files", "personal folder", "~"):
        return str(home())
    for label, _xdg_name, default in COMMON:
        if key == label.lower():
            return str(home() / default)
    return None
