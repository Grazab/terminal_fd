"""Friendly names for the user's personal folders.

Non-technical users think in terms of "my desktop", "my documents", etc.
This module maps those words to real paths and makes sure the common
folders exist, so requests like "make a folder on my desktop" just work.

The real location is looked up once (via ``xdg-user-dir`` when available) and
cached, so ``locations()``, ``resolve_friendly()`` and
``ensure_common_folders()`` always agree (review 1.0, B2).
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

_CACHE: dict[str, str] | None = None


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


def _resolved() -> dict[str, str]:
    """The real path for each friendly folder, computed once and cached."""
    global _CACHE
    if _CACHE is None:
        _CACHE = {
            label: (_xdg(xdg_name) or str(home() / default))
            for label, xdg_name, default in COMMON
        }
    return _CACHE


def locations() -> dict[str, str]:
    """Return {friendly label: real path} for the user's personal folders."""
    return dict(_resolved())


def ensure_common_folders() -> list[str]:
    """Create the common personal folders if missing. Returns created paths."""
    resolved = _resolved()
    created: list[str] = []
    for label, _xdg_name, _default in COMMON:
        if label not in _AUTO_CREATE:
            continue
        folder = Path(resolved[label])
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
    resolved = _resolved()
    for label, _xdg_name, _default in COMMON:
        if key == label.lower():
            return resolved[label]
    return None
