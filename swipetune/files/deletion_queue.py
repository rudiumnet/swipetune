"""Deletion queue: songs marked Delete wait here until you apply them.

Nothing is removed from disk when you press Delete during review. Files are
only touched by :meth:`DeletionQueueManager.execute`, which the UI calls after
an explicit confirmation, and every file is re-validated right before it is
processed.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..core.database import Database
from ..music.library_manager import LibraryManager
from ..music.models import DELETE, KEEP, PENDING, Track
from ..review.decision_manager import DecisionManager, StatusChange
from .file_operations import FileOperations, FileSafetyError
from .quarantine import QuarantineManager

log = logging.getLogger(__name__)

METHODS = ("recycle", "quarantine", "permanent")


@dataclass
class DeletionProgress:
    done: int
    total: int
    current: str


@dataclass
class DeletionReport:
    method: str
    succeeded: list[Track] = field(default_factory=list)
    failed: list[tuple[Track, str]] = field(default_factory=list)
    not_processed: int = 0
    bytes_freed: int = 0
    cancelled: bool = False


class DeletionQueueManager:
    def __init__(self, db: Database, decisions: DecisionManager, fileops: FileOperations,
                 quarantine: QuarantineManager, library: LibraryManager):
        self.db = db
        self.decisions = decisions
        self.fileops = fileops
        self.quarantine = quarantine
        self.library = library

    def items(self) -> list[Track]:
        rows = self.db.query(
            f"SELECT {Track.select_columns()} FROM tracks WHERE status='delete' "
            "ORDER BY missing, status_changed_at DESC, id DESC"
        )
        return [Track.from_row(r) for r in rows]

    def summary(self) -> tuple[int, int]:
        row = self.db.query_one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(size),0) AS sz FROM tracks WHERE status='delete' AND missing=0"
        )
        return (row["n"], row["sz"]) if row else (0, 0)

    def keep_instead(self, track_ids) -> StatusChange:
        return self.decisions.set_status(track_ids, KEEP, "queue", label="keep")

    def return_to_review(self, track_ids) -> StatusChange:
        return self.decisions.set_status(track_ids, PENDING, "queue", label="pending")

    def add(self, track_ids, source: str = "library") -> StatusChange:
        return self.decisions.set_status(track_ids, DELETE, source, label="delete")

    # -- execution -------------------------------------------------------
    def execute(self, track_ids: list[int], method: str, preserve_structure: bool = True,
                progress: Callable[[DeletionProgress], None] | None = None,
                cancel: threading.Event | None = None) -> DeletionReport:
        if method not in METHODS:
            raise ValueError(f"Unknown deletion method {method!r}")
        cancel = cancel or threading.Event()
        report = DeletionReport(method)
        dirs = {d.id: d.path for d in self.library.directories()}
        if method == "quarantine":
            self.quarantine.check_folder_location()
        total = len(track_ids)
        for index, tid in enumerate(track_ids):
            track = self.library.track(tid)
            if progress:
                progress(DeletionProgress(index, total, track.display_title if track else ""))
            if cancel.is_set():
                report.cancelled = True
                report.not_processed = total - index
                break
            if track is None:
                continue
            if track.status != DELETE:
                report.failed.append((track, "No longer marked for deletion"))
                continue
            destination = None
            try:
                twin = self._same_file_elsewhere(track)
                if twin is not None:
                    raise FileSafetyError(f"This file is also in your library as {twin}; skipped for safety")
                if method == "recycle":
                    self.fileops.move_to_recycle_bin(track.path, track.size)
                elif method == "quarantine":
                    root = dirs.get(track.directory_id) if track.directory_id else None
                    item = self.quarantine.quarantine(track, root, preserve_structure)
                    destination = item.quarantine_path
                else:
                    self.fileops.delete_permanently(track.path, track.size)
            except FileSafetyError as exc:
                report.failed.append((track, str(exc)))
                self._log(track, method, False, str(exc))
                continue
            except Exception as exc:  # OS errors, permission problems, ...
                msg = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
                log.warning("Could not %s %s: %s", method, track.path, msg)
                report.failed.append((track, msg))
                self._log(track, method, False, msg)
                continue
            with self.db.transaction() as c:
                c.execute("DELETE FROM tracks WHERE id=?", (track.id,))
                self._log(track, method, True, None, destination, conn=c)
            report.succeeded.append(track)
            report.bytes_freed += track.size
        if progress:
            progress(DeletionProgress(len(report.succeeded) + len(report.failed), total, ""))
        log.info("Deletion (%s): %d done, %d failed, %d not processed", method,
                 len(report.succeeded), len(report.failed), report.not_processed)
        return report

    def _same_file_elsewhere(self, track: Track) -> str | None:
        """Another library entry that is the very same file on disk (alias path, hard link)."""
        import os

        for row in self.db.query("SELECT path FROM tracks WHERE size=? AND id != ? AND missing=0",
                                 (track.size, track.id)):
            try:
                if os.path.samefile(track.path, row["path"]):
                    return row["path"]
            except OSError:
                continue
        return None

    def _log(self, track: Track, method: str, ok: bool, error: str | None,
             destination: str | None = None, conn=None) -> None:
        (conn or self.db.conn()).execute(
            "INSERT INTO deletion_log(created_at, path, title, artist, size, method, success, error, destination) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (time.time(), track.path, track.display_title, track.display_artist, track.size, method,
             int(ok), error, destination),
        )

    def history(self, limit: int = 500) -> list[dict]:
        return [dict(r) for r in self.db.query(
            "SELECT * FROM deletion_log ORDER BY id DESC LIMIT ?", (limit,))]

    def freed_total(self) -> int:
        return self.db.scalar(
            "SELECT COALESCE(SUM(size),0) FROM deletion_log WHERE success=1 AND method != 'quarantine'", default=0)
