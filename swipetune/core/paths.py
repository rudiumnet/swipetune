"""Filesystem locations used by SwipeTune.

All application data (database, artwork cache, quarantine, logs) lives in a
per-user local application data folder:

* Windows: ``%LOCALAPPDATA%\\SwipeTune``
* Other platforms (development/testing): ``$XDG_DATA_HOME/SwipeTune`` or
  ``~/.local/share/SwipeTune``

Set the ``SWIPETUNE_DATA_DIR`` environment variable (or pass ``--data-dir``)
to use a different folder, e.g. for a portable install or for tests.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "SwipeTune"
_override: Path | None = None


def set_data_dir(path: str | os.PathLike | None) -> None:
    """Override the data directory for this process."""
    global _override
    _override = Path(path).expanduser().resolve() if path else None


def data_dir() -> Path:
    if _override is not None:
        base = _override
    elif os.environ.get("SWIPETUNE_DATA_DIR"):
        base = Path(os.environ["SWIPETUNE_DATA_DIR"]).expanduser()
    elif sys.platform == "win32":
        root = os.environ.get("LOCALAPPDATA") or os.path.join(Path.home(), "AppData", "Local")
        base = Path(root) / APP_DIR_NAME
    else:
        root = os.environ.get("XDG_DATA_HOME") or os.path.join(Path.home(), ".local", "share")
        base = Path(root) / APP_DIR_NAME
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sub(name: str) -> Path:
    p = data_dir() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def database_path() -> Path:
    return data_dir() / "swipetune.db"


def artwork_dir() -> Path:
    return _sub("artwork")


def default_quarantine_dir() -> Path:
    return _sub("Quarantine")


def logs_dir() -> Path:
    return _sub("logs")


def resource_path(*parts: str) -> Path:
    """Locate a bundled resource (works from source and from a PyInstaller build)."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base).joinpath(*parts)
    return Path(__file__).resolve().parent.parent.parent.joinpath(*parts)


def normalize_path(path: str | os.PathLike) -> str:
    """Absolute, normalized path (keeps original case)."""
    return os.path.normpath(os.path.abspath(os.fspath(path)))


def path_key(path: str | os.PathLike) -> str:
    """Comparison key for a path (case-insensitive on Windows)."""
    return os.path.normcase(normalize_path(path))


def is_within(path: str | os.PathLike, root: str | os.PathLike, allow_equal: bool = False) -> bool:
    """True if *path* is inside *root* (after resolving links and case)."""
    try:
        p = os.path.normcase(os.path.realpath(os.fspath(path)))
        r = os.path.normcase(os.path.realpath(os.fspath(root)))
        common = os.path.commonpath([p, r])
    except (ValueError, OSError):
        # Different drives on Windows, or invalid paths.
        return False
    if common != r:
        return False
    return allow_equal or p != r
