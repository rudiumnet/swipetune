"""Data models for tracks, directories and review statuses."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from ..audio.format_support import format_label

PENDING = "pending"
KEEP = "keep"
DELETE = "delete"
SKIP = "skip"
STATUSES = (PENDING, KEEP, DELETE, SKIP)

STATUS_LABELS = {
    PENDING: "Pending",
    KEEP: "Kept",
    DELETE: "Marked for deletion",
    SKIP: "Skipped",
}
STATUS_SHORT = {PENDING: "Pending", KEEP: "Kept", DELETE: "To delete", SKIP: "Skipped"}

# Review actions map 1:1 onto statuses.
ACTION_TO_STATUS = {"keep": KEEP, "delete": DELETE, "skip": SKIP}

UNKNOWN_ARTIST = "Unknown artist"
UNKNOWN_ALBUM = "Unknown album"


@dataclass(slots=True)
class Track:
    id: int
    path: str
    filename: str
    folder: str
    ext: str
    size: int = 0
    mtime: float = 0.0
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    genre: str | None = None
    year: int | None = None
    track_no: int | None = None
    disc_no: int | None = None
    duration: float = 0.0
    bitrate: int = 0
    sample_rate: int = 0
    channels: int = 0
    bits_per_sample: int = 0
    codec: str | None = None
    lossless: bool = False
    artwork_key: str | None = None
    metadata_error: str | None = None
    file_hash: str | None = None
    status: str = PENDING
    status_changed_at: float | None = None
    missing: bool = False
    play_error: str | None = None
    directory_id: int | None = None

    _COLUMNS = (
        "id", "path", "filename", "folder", "ext", "size", "mtime", "title", "artist", "album",
        "album_artist", "genre", "year", "track_no", "disc_no", "duration", "bitrate",
        "sample_rate", "channels", "bits_per_sample", "codec", "lossless", "artwork_key",
        "metadata_error", "file_hash", "status", "status_changed_at", "missing", "play_error",
        "directory_id",
    )

    @classmethod
    def select_columns(cls, alias: str = "") -> str:
        prefix = f"{alias}." if alias else ""
        return ", ".join(prefix + c for c in cls._COLUMNS)

    @classmethod
    def from_row(cls, row) -> "Track":
        t = cls(*[row[c] for c in cls._COLUMNS])
        t.lossless = bool(t.lossless)
        t.missing = bool(t.missing)
        return t

    # -- display helpers -----------------------------------------------
    @property
    def display_title(self) -> str:
        if self.title and self.title.strip():
            return self.title.strip()
        return os.path.splitext(self.filename)[0]

    @property
    def display_artist(self) -> str:
        return (self.artist or self.album_artist or "").strip() or UNKNOWN_ARTIST

    @property
    def display_album(self) -> str:
        return (self.album or "").strip() or UNKNOWN_ALBUM

    @property
    def has_artist(self) -> bool:
        return bool((self.artist or self.album_artist or "").strip())

    @property
    def format_label(self) -> str:
        return format_label(self.ext)

    @property
    def quality_label(self) -> str:
        """e.g. 'FLAC · 24-bit · 96 kHz' or 'MP3 · 320 kbps'."""
        parts = [self.format_label]
        if self.codec and self.codec.upper() not in parts[0].upper():
            parts[0] = f"{parts[0]} ({self.codec})"
        if self.lossless:
            if self.bits_per_sample:
                parts.append(f"{self.bits_per_sample}-bit")
            if self.sample_rate:
                parts.append(f"{self.sample_rate / 1000:g} kHz")
        elif self.bitrate:
            parts.append(f"{self.bitrate} kbps")
        return " · ".join(parts)

    @property
    def quality_score(self) -> tuple:
        """Higher is better; used to suggest which duplicate to keep."""
        return (
            1 if self.lossless else 0,
            self.bits_per_sample or 0,
            self.sample_rate if self.lossless else 0,
            self.bitrate or 0,
            self.size or 0,
        )


@dataclass(slots=True)
class LibraryDirectory:
    id: int
    path: str
    include_subdirs: bool = True
    added_at: float = 0.0
    last_scanned_at: float | None = None
    track_count: int = 0
    total_size: int = 0


@dataclass(slots=True)
class TrackMetadata:
    """Result of reading a file's tags and stream info."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    genre: str | None = None
    year: int | None = None
    track_no: int | None = None
    disc_no: int | None = None
    duration: float = 0.0
    bitrate: int = 0
    sample_rate: int = 0
    channels: int = 0
    bits_per_sample: int = 0
    codec: str | None = None
    lossless: bool = False
    artwork: bytes | None = field(default=None, repr=False)
    error: str | None = None
