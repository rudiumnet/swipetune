"""Album artwork cache.

Embedded artwork (or a cover image from the album folder) is decoded once,
resized, and stored as JPEG in the artwork cache, keyed by a hash of the
original image bytes. Albums share one cached file. ``QImage`` is used for
decoding because it is safe to use outside the GUI thread.
"""

from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QImage

from ..core import paths

log = logging.getLogger(__name__)

LARGE_SIZE = 640
THUMB_SIZE = 96
FOLDER_IMAGE_NAMES = (
    "cover", "folder", "front", "album", "albumart", "albumartsmall", "artwork",
)
FOLDER_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def artwork_path(key: str, thumb: bool = False) -> Path:
    suffix = "_t.jpg" if thumb else ".jpg"
    return paths.artwork_dir() / key[:2] / f"{key}{suffix}"


def store_artwork(data: bytes | None) -> str | None:
    """Cache *data* (any image format Qt can read). Returns the cache key."""
    if not data or len(data) < 64:
        return None
    key = hashlib.sha1(data).hexdigest()[:24]
    large = artwork_path(key)
    thumb = artwork_path(key, thumb=True)
    if large.exists() and thumb.exists():
        return key
    img = QImage()
    if not img.loadFromData(QByteArray(data)) or img.isNull():
        return None
    try:
        large.parent.mkdir(parents=True, exist_ok=True)
        img = img.convertToFormat(QImage.Format.Format_RGB32)
        big = img
        if max(img.width(), img.height()) > LARGE_SIZE:
            big = img.scaled(LARGE_SIZE, LARGE_SIZE, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        small = img.scaled(THUMB_SIZE, THUMB_SIZE, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
        tmp_large = large.with_suffix(".tmp")
        tmp_thumb = thumb.with_suffix(".tmp")
        if not big.save(str(tmp_large), "JPG", 90) or not small.save(str(tmp_thumb), "JPG", 85):
            return None
        os.replace(tmp_large, large)
        os.replace(tmp_thumb, thumb)
        return key
    except OSError as exc:
        log.warning("Could not write artwork cache: %s", exc)
        return None


class FolderArtworkFinder:
    """Finds cover.jpg / folder.jpg style images next to tracks (cached per folder)."""

    def __init__(self):
        self._cache: dict[str, str | None] = {}

    def key_for_folder(self, folder: str) -> str | None:
        if folder in self._cache:
            return self._cache[folder]
        key = None
        try:
            candidates = []
            with os.scandir(folder) as it:
                for entry in it:
                    if not entry.is_file():
                        continue
                    stem, ext = os.path.splitext(entry.name)
                    if ext.lower() in FOLDER_IMAGE_EXTS and stem.lower() in FOLDER_IMAGE_NAMES:
                        candidates.append((FOLDER_IMAGE_NAMES.index(stem.lower()), entry.path))
            for _, path in sorted(candidates):
                if os.path.getsize(path) > 20 * 1024 * 1024:
                    continue
                with open(path, "rb") as fh:
                    key = store_artwork(fh.read())
                if key:
                    break
        except OSError:
            key = None
        self._cache[folder] = key
        return key


def clear_cache() -> int:
    """Delete all cached artwork files. Returns bytes freed."""
    freed = 0
    root = paths.artwork_dir()
    for p in root.rglob("*.jpg"):
        try:
            freed += p.stat().st_size
            p.unlink()
        except OSError:
            pass
    return freed


def cache_size() -> int:
    total = 0
    for p in paths.artwork_dir().rglob("*.jpg"):
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total
