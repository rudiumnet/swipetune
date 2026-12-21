"""Quarantine: a holding folder for files you might want back.

Quarantined files are moved (not copied) into the quarantine folder, either
mirroring their original folder structure or flat. Each move is recorded so
the file can be restored to exactly where it came from.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..core import paths
from ..core.database import Database
from ..core.paths import is_within, normalize_path
from ..music.models import Track
from .file_operations import FileOperations, FileSafetyError, remove_file, safe_move

log = logging.getLogger(__name__)


@dataclass
class QuarantineItem:
    id: int
    original_path: str
    quarantine_path: str
    size: int
    title: str | None
    artist: str | None
    album: str | None
    artwork_key: str | None
    snapshot: dict
    moved_at: float
    root: str = ""  # quarantine folder this item was moved into

    @property
    def display_title(self) -> str:
        return self.title or os.path.splitext(os.path.basename(self.original_path))[0]

    @property
    def exists(self) -> bool:
        return os.path.isfile(self.quarantine_path)


class QuarantineManager:
    def __init__(self, db: Database, fileops: FileOperations, quarantine_dir: Callable[[], str]):
        self.db = db
        self.fileops = fileops
        self._dir = quarantine_dir

    def folder(self) -> Path:
        configured = self._dir()
        p = Path(configured) if configured else paths.default_quarantine_dir()
        p.mkdir(parents=True, exist_ok=True)
        return p

    def check_folder_location(self, folder: str | None = None) -> None:
        """The quarantine folder and the music folders must not contain each other."""
        q = folder or str(self.folder())
        for root in self.fileops.roots():
            if is_within(q, root, allow_equal=True):
                raise FileSafetyError(f"The quarantine folder can't be inside a music folder ({root})")
            if is_within(root, q, allow_equal=True):
                raise FileSafetyError(f"The quarantine folder can't contain a music folder ({root})")

    def destination_for(self, track: Track, root: str | None, preserve_structure: bool) -> str:
        qdir = normalize_path(str(self.folder()))
        dest = os.path.join(qdir, track.filename)
        if preserve_structure and root:
            rel = os.path.normpath(os.path.relpath(track.path, root)) if is_within(track.path, root) else ""
            if rel and not os.path.isabs(rel) and not rel.startswith(os.pardir):
                root_name = os.path.basename(os.path.normpath(root)) or "Music"
                root_name = root_name.replace(":", "") or "Music"  # drive roots like "D:\\"
                dest = os.path.join(qdir, root_name, rel)
        dest = normalize_path(dest)
        if not is_within(dest, qdir):
            raise FileSafetyError("Could not compute a safe location inside the quarantine folder")
        return dest

    def quarantine(self, track: Track, root: str | None, preserve_structure: bool) -> QuarantineItem:
        self.check_folder_location()
        qroot = normalize_path(str(self.folder()))
        dest = self.destination_for(track, root, preserve_structure)
        final = self.fileops.move_to(track.path, dest, expected_size=track.size)
        if not is_within(final, qroot):  # pragma: no cover - defensive, destination_for guarantees this
            raise FileSafetyError("File ended up outside the quarantine folder")
        snapshot = {k: getattr(track, k) for k in (
            "title", "artist", "album", "album_artist", "genre", "year", "track_no", "disc_no",
            "duration", "bitrate", "sample_rate", "channels", "bits_per_sample", "codec", "lossless",
            "artwork_key", "ext", "size",
        )}
        now = time.time()
        cur = self.db.execute(
            "INSERT INTO quarantine(original_path, quarantine_path, quarantine_root, size, title, artist, album, "
            "artwork_key, snapshot, moved_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (track.path, final, qroot, track.size, track.title, track.artist, track.album, track.artwork_key,
             json.dumps(snapshot), now),
        )
        return QuarantineItem(cur.lastrowid, track.path, final, track.size, track.title, track.artist,
                              track.album, track.artwork_key, snapshot, now, qroot)

    def items(self) -> list[QuarantineItem]:
        out = []
        for r in self.db.query(
            "SELECT * FROM quarantine WHERE restored_at IS NULL AND purged_at IS NULL ORDER BY moved_at DESC"
        ):
            try:
                snap = json.loads(r["snapshot"] or "{}")
            except ValueError:
                snap = {}
            out.append(QuarantineItem(r["id"], r["original_path"], r["quarantine_path"], r["size"], r["title"],
                                      r["artist"], r["album"], r["artwork_key"], snap, r["moved_at"],
                                      r["quarantine_root"] or ""))
        return out

    def total_size(self) -> int:
        return self.db.scalar(
            "SELECT COALESCE(SUM(size),0) FROM quarantine WHERE restored_at IS NULL AND purged_at IS NULL",
            default=0,
        )

    def restore(self, item: QuarantineItem) -> str:
        """Move a file back to its original location. Returns the restored path."""
        if not os.path.isfile(item.quarantine_path):
            raise FileSafetyError("The quarantined file is no longer in the quarantine folder")
        if not is_within(item.quarantine_path, self._root_of(item)):
            raise FileSafetyError("File is not inside the quarantine folder")
        if os.path.exists(item.original_path):
            raise FileSafetyError("A file already exists at the original location")
        restored = safe_move(item.quarantine_path, item.original_path)
        self.db.execute("UPDATE quarantine SET restored_at=? WHERE id=?", (time.time(), item.id))
        self._prune_empty_dirs(os.path.dirname(item.quarantine_path), self._root_of(item))
        return restored

    def _root_of(self, item: QuarantineItem) -> str:
        """The quarantine folder the item was moved into (it may differ from today's setting)."""
        return item.root or str(self.folder())

    def purge(self, item: QuarantineItem) -> None:
        """Permanently delete a quarantined file (caller must have confirmed)."""
        if os.path.exists(item.quarantine_path):
            if not is_within(item.quarantine_path, self._root_of(item)):
                raise FileSafetyError("File is not inside the quarantine folder")
            if os.path.islink(item.quarantine_path) or not os.path.isfile(item.quarantine_path):
                raise FileSafetyError("Not a regular file")
            remove_file(item.quarantine_path)  # clears the read-only flag if needed
            self._prune_empty_dirs(os.path.dirname(item.quarantine_path), self._root_of(item))
            self.db.execute(
                "INSERT INTO deletion_log(created_at, path, title, artist, size, method, success, destination) "
                "VALUES (?,?,?,?,?,'purge',1,?)",
                (time.time(), item.original_path, item.display_title, item.artist or "", item.size,
                 item.quarantine_path),
            )
        self.db.execute("UPDATE quarantine SET purged_at=? WHERE id=?", (time.time(), item.id))

    def _prune_empty_dirs(self, folder: str, root: str | None = None) -> None:
        root = normalize_path(root or str(self.folder()))
        folder = normalize_path(folder)
        while is_within(folder, root):
            try:
                os.rmdir(folder)  # only succeeds when empty
            except OSError:
                break
            folder = os.path.dirname(folder)
