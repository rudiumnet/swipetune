"""Typed application settings stored in the SQLite ``settings`` table."""

from __future__ import annotations

import json
import logging
from typing import Any

from PySide6.QtCore import QObject, Signal

from ..audio.format_support import DEFAULT_ENABLED_FORMATS
from .database import Database

log = logging.getLogger(__name__)

# Preview duration of 0 means "full song".
PREVIEW_DURATIONS = [10, 15, 30, 45, 60, 0]
PREVIEW_START_MODES = {
    "beginning": "From the beginning",
    "random": "Random position",
    "highlight": "Highlight (about a third in)",
}
ACCENT_COLORS = {
    "Violet": "#8B5CF6",
    "Purple": "#A855F7",
    "Indigo": "#6366F1",
    "Fuchsia": "#D946EF",
    "Blue": "#3B82F6",
    "Teal": "#14B8A6",
}
DELETE_METHODS = {
    "recycle": "Move to Recycle Bin",
    "quarantine": "Move to quarantine folder",
    "permanent": "Delete permanently",
}

# Shortcut action id -> (description, default key sequence)
SHORTCUT_ACTIONS: dict[str, tuple[str, str]] = {
    "delete": ("Mark for deletion", "Left"),
    "keep": ("Keep", "Right"),
    "skip": ("Skip", "Down"),
    "play_pause": ("Play / pause", "Space"),
    "replay": ("Replay preview", "R"),
    "undo": ("Undo last decision", "Ctrl+Z"),
    "search": ("Search library", "Ctrl+F"),
    "seek_forward": ("Forward 10 seconds", "Shift+Right"),
    "seek_back": ("Back 10 seconds", "Shift+Left"),
    "full_song": ("Listen to the full song", "F"),
    "volume_up": ("Volume up", "Ctrl+Up"),
    "volume_down": ("Volume down", "Ctrl+Down"),
    "mute": ("Mute / unmute", "M"),
}

DEFAULTS: dict[str, Any] = {
    # Playback
    "playback.preview_duration": 30,
    "playback.preview_start": "beginning",
    "playback.volume": 80,
    "playback.muted": False,
    "playback.autoplay": True,
    "playback.auto_continue": True,
    "playback.shuffle": False,
    "playback.output_device": "",
    # Scanning
    "scan.include_subdirs": True,
    "scan.formats": sorted(DEFAULT_ENABLED_FORMATS),
    "scan.ignore_hidden": True,
    "scan.excluded_folders": [],
    "scan.duplicate_detection": True,
    "scan.duplicate_tolerance": 3,
    "scan.folder_artwork": True,
    "scan.rescan_on_startup": True,
    # Appearance
    "appearance.theme": "dark",
    "appearance.accent": "#8B5CF6",
    "appearance.animation_speed": "normal",  # off | fast | normal | slow
    "appearance.artwork": "blur",  # blur | plain | hidden
    "appearance.density": "spacious",  # spacious | compact
    # File management
    "files.delete_method": "recycle",
    "files.quarantine_dir": "",
    "files.confirm_delete": True,
    "files.preserve_structure": True,
    # General
    "general.remember_last_dir": True,
    "general.last_dir": "",
    "general.restore_session": True,
    "general.startup_page": "review",  # review | library | statistics | last
    "general.last_page": "review",
    "general.start_maximized": False,
    "general.window_geometry": "",
    "shortcuts": {},
}


class SettingsManager(QObject):
    """Cached key/value settings with change notifications."""

    changed = Signal(str, object)

    def __init__(self, db: Database, parent: QObject | None = None):
        super().__init__(parent)
        self._db = db
        self._values: dict[str, Any] = dict(DEFAULTS)
        self._load()

    def _load(self) -> None:
        for row in self._db.query("SELECT key, value FROM settings"):
            try:
                self._values[row["key"]] = json.loads(row["value"])
            except (TypeError, ValueError):
                log.warning("Ignoring unreadable setting %s", row["key"])

    def get(self, key: str, default: Any = None) -> Any:
        if key in self._values:
            return self._values[key]
        return DEFAULTS.get(key, default)

    def set(self, key: str, value: Any) -> None:
        if self._values.get(key) == value and key in self._values:
            return
        self._values[key] = value
        self._db.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )
        self.changed.emit(key, value)

    def reset(self, key: str) -> None:
        self.set(key, DEFAULTS.get(key))

    # -- convenience ---------------------------------------------------
    def shortcut(self, action: str) -> str:
        overrides = self.get("shortcuts") or {}
        if action in overrides:
            return overrides[action]
        return SHORTCUT_ACTIONS[action][1]

    def set_shortcut(self, action: str, sequence: str) -> None:
        overrides = dict(self.get("shortcuts") or {})
        if sequence == SHORTCUT_ACTIONS[action][1]:
            overrides.pop(action, None)
        else:
            overrides[action] = sequence
        self.set("shortcuts", overrides)

    def animation_factor(self) -> float:
        return {"off": 0.0, "fast": 0.6, "normal": 1.0, "slow": 1.6}.get(
            self.get("appearance.animation_speed"), 1.0
        )
