"""Library queries and music folder management."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass

from ..core.database import Database
from ..core.paths import is_within, normalize_path, path_key
from ..core.utils import fold
from .models import STATUSES, LibraryDirectory, Track

log = logging.getLogger(__name__)


@dataclass
class LibraryFilter:
    search: str = ""
    field: str = "all"  # all | title | artist | album
    status: str = "all"  # all | pending | keep | delete | skip | missing
    fmt: str = "all"  # all | file extension like ".mp3"


class AddDirectoryResult:
    def __init__(self, directory: LibraryDirectory | None, message: str = "", merged: int = 0):
        self.directory = directory
        self.message = message
        self.merged = merged


class LibraryManager:
    def __init__(self, db: Database):
        self.db = db

    # -- directories ---------------------------------------------------
    def directories(self) -> list[LibraryDirectory]:
        rows = self.db.query(
            "SELECT d.id, d.path, d.include_subdirs, d.added_at, d.last_scanned_at, "
            "COUNT(t.id) AS n, COALESCE(SUM(t.size),0) AS sz "
            "FROM directories d LEFT JOIN tracks t ON t.directory_id = d.id AND t.missing = 0 "
            "GROUP BY d.id ORDER BY lower(d.path)"
        )
        return [
            LibraryDirectory(r["id"], r["path"], bool(r["include_subdirs"]), r["added_at"],
                             r["last_scanned_at"], r["n"], r["sz"])
            for r in rows
        ]

    def directory_roots(self) -> list[str]:
        return [r["path"] for r in self.db.query("SELECT path FROM directories")]

    def add_directory(self, path: str, include_subdirs: bool = True) -> AddDirectoryResult:
        path = normalize_path(path)
        if not os.path.isdir(path):
            return AddDirectoryResult(None, f"Folder not found: {path}")
        key = path_key(path)
        real = _real_key(path)
        existing = self.directories()
        for d in existing:
            if path_key(d.path) == key:
                return AddDirectoryResult(d, "This folder is already in your library.")
            if _real_key(d.path) == real:
                # Same folder reached through a junction, mapped drive, subst or link.
                return AddDirectoryResult(d, f"This folder is already in your library as {d.path}.")
            if d.include_subdirs and is_within(path, d.path):
                return AddDirectoryResult(d, f"This folder is already included through {d.path}.")
        now = time.time()
        with self.db.transaction() as c:
            cur = c.execute(
                "INSERT INTO directories(path, path_key, include_subdirs, added_at) VALUES(?,?,?,?)",
                (path, key, int(include_subdirs), now),
            )
            new_id = cur.lastrowid
            merged = 0
            if include_subdirs:
                # Fold folders that live inside the new one into it.
                for d in existing:
                    if is_within(d.path, path):
                        c.execute("UPDATE tracks SET directory_id=? WHERE directory_id=?", (new_id, d.id))
                        c.execute("DELETE FROM directories WHERE id=?", (d.id,))
                        merged += 1
        d = LibraryDirectory(new_id, path, include_subdirs, now)
        msg = f"Merged {merged} folder(s) already inside it." if merged else ""
        return AddDirectoryResult(d, msg, merged)

    def remove_directory(self, directory_id: int) -> int:
        """Forget a folder and its tracks. Files on disk are not touched."""
        with self.db.transaction() as c:
            n = c.execute("SELECT COUNT(*) FROM tracks WHERE directory_id=?", (directory_id,)).fetchone()[0]
            c.execute("DELETE FROM tracks WHERE directory_id=?", (directory_id,))
            c.execute("DELETE FROM directories WHERE id=?", (directory_id,))
        return n

    def set_include_subdirs(self, directory_id: int, include: bool) -> None:
        self.db.execute("UPDATE directories SET include_subdirs=? WHERE id=?", (int(include), directory_id))

    def directory_for_path(self, path: str) -> LibraryDirectory | None:
        for d in self.directories():
            if is_within(path, d.path):
                return d
        return None

    # -- tracks ----------------------------------------------------------
    def track(self, track_id: int) -> Track | None:
        row = self.db.query_one(f"SELECT {Track.select_columns()} FROM tracks WHERE id=?", (track_id,))
        return Track.from_row(row) if row else None

    def tracks_by_ids(self, ids) -> list[Track]:
        ids = list(ids)
        out: dict[int, Track] = {}
        for i in range(0, len(ids), 500):
            chunk = ids[i:i + 500]
            marks = ",".join("?" * len(chunk))
            for row in self.db.query(f"SELECT {Track.select_columns()} FROM tracks WHERE id IN ({marks})", chunk):
                t = Track.from_row(row)
                out[t.id] = t
        return [out[i] for i in ids if i in out]

    def query(self, flt: LibraryFilter) -> list[Track]:
        where: list[str] = []
        params: list = []
        if flt.status == "missing":
            where.append("missing = 1")
        else:
            where.append("missing = 0")
            if flt.status in STATUSES:
                where.append("status = ?")
                params.append(flt.status)
        if flt.fmt and flt.fmt != "all":
            exts = [e.strip() for e in flt.fmt.split(",") if e.strip()]
            where.append(f"ext IN ({','.join('?' * len(exts))})")
            params.extend(exts)
        term = fold(flt.search.strip())
        if term:
            column = {
                "title": "st_fold(COALESCE(title, filename))",
                "artist": "st_fold(COALESCE(artist, '') || ' ' || COALESCE(album_artist, ''))",
                "album": "st_fold(COALESCE(album, ''))",
            }.get(flt.field, "search_text")
            for word in term.split():
                where.append(f"{column} LIKE ? ESCAPE '\\'")
                params.append("%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        sql = (f"SELECT {Track.select_columns()} FROM tracks WHERE {' AND '.join(where)} "
               "ORDER BY lower(COALESCE(album_artist, artist, '')), lower(COALESCE(album, '')), "
               "disc_no, track_no, lower(filename)")
        return [Track.from_row(r) for r in self.db.query(sql, params)]

    def formats_in_library(self) -> list[tuple[str, int]]:
        return [(r["ext"], r["n"]) for r in self.db.query(
            "SELECT ext, COUNT(*) AS n FROM tracks WHERE missing=0 GROUP BY ext ORDER BY n DESC")]

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in STATUSES}
        for r in self.db.query("SELECT status, COUNT(*) AS n FROM tracks WHERE missing=0 GROUP BY status"):
            out[r["status"]] = r["n"]
        out["missing"] = self.db.scalar("SELECT COUNT(*) FROM tracks WHERE missing=1", default=0)
        out["total"] = sum(out[s] for s in STATUSES)
        return out

    def total_size(self) -> int:
        return self.db.scalar("SELECT COALESCE(SUM(size),0) FROM tracks WHERE missing=0", default=0)

    def remove_missing(self) -> int:
        with self.db.transaction() as c:
            n = c.execute("SELECT COUNT(*) FROM tracks WHERE missing=1").fetchone()[0]
            c.execute("DELETE FROM tracks WHERE missing=1")
        return n

    def set_play_error(self, track_id: int, message: str | None) -> None:
        self.db.execute("UPDATE tracks SET play_error=? WHERE id=?", (message, track_id))

    def refresh_file_state(self, track: Track) -> bool:
        """Re-check one file on disk; flags it missing if it disappeared."""
        exists = os.path.isfile(track.path)
        if exists == (not track.missing):
            return exists
        self.db.execute("UPDATE tracks SET missing=?, updated_at=? WHERE id=?",
                        (0 if exists else 1, time.time(), track.id))
        return exists

    def force_metadata_refresh(self) -> None:
        """Make the next scan re-read tags and artwork for every file."""
        self.db.execute("UPDATE tracks SET mtime = -1")


def _real_key(path: str) -> str:
    try:
        return os.path.normcase(os.path.realpath(path))
    except OSError:
        return path_key(path)


def open_in_file_manager(path: str) -> bool:
    """Open Explorer with *path* selected (or its folder on other platforms)."""
    try:
        if sys.platform == "win32":
            if os.path.isfile(path):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                folder = path if os.path.isdir(path) else os.path.dirname(path)
                os.startfile(folder)  # type: ignore[attr-defined]
            return True
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        folder = path if os.path.isdir(path) else os.path.dirname(path)
        return QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
    except Exception as exc:
        log.warning("Could not open file manager for %s: %s", path, exc)
        return False
