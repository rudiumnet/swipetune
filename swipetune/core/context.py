"""Application context: owns every manager and broadcasts changes to the UI.

Business logic lives in the plain-Python managers; this object wires them
together, runs expensive work in background threads and emits Qt signals so
pages can refresh themselves.
"""

from __future__ import annotations

import logging
from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal

from ..audio.format_support import extensions_for_groups
from ..audio.playback_engine import PlaybackEngine
from ..audio.preview_manager import PreviewManager
from ..files.deletion_queue import DeletionQueueManager, DeletionReport
from ..files.file_operations import FileOperations
from ..files.quarantine import QuarantineManager
from ..music.duplicate_detector import DuplicateDetector, DuplicateResult
from ..music.library_manager import LibraryManager
from ..music.models import PENDING
from ..music.scanner import LibraryScanner, ScanOptions, ScanResult
from ..review.decision_manager import DecisionManager, StatusChange
from ..review.review_manager import DecisionOutcome, ReviewManager, UndoOutcome
from ..review.undo_manager import UndoManager
from . import paths
from .database import Database
from .session import SessionManager
from .settings import SettingsManager
from .statistics import StatisticsManager
from .workers import TaskHandle, run_in_background

log = logging.getLogger(__name__)


class AppContext(QObject):
    statusesChanged = Signal(list)  # track ids whose status changed ([] = many)
    libraryChanged = Signal()  # tracks added/removed/moved
    scanStarted = Signal()
    scanProgress = Signal(object)
    scanFinished = Signal(object)
    scanFailed = Signal(str)
    reviewSessionChanged = Signal()
    notify = Signal(str, str)  # message, kind (info|success|warning|error)
    reviewTrackRequested = Signal(int)

    def __init__(self, db: Database, parent: QObject | None = None):
        super().__init__(parent)
        self.db = db
        self.settings = SettingsManager(db, self)
        self.library = LibraryManager(db)
        self.sessions = SessionManager(db)
        self.decisions = DecisionManager(db)
        self.undo_manager = UndoManager(db)
        self.review = ReviewManager(db, self.decisions, self.undo_manager, self.sessions, self.library)
        self.fileops = FileOperations(self.library.directory_roots)
        self.quarantine = QuarantineManager(db, self.fileops, lambda: self.settings.get("files.quarantine_dir"))
        self.deletion = DeletionQueueManager(db, self.decisions, self.fileops, self.quarantine, self.library)
        self.duplicates = DuplicateDetector(db)
        self.stats = StatisticsManager(db)
        self.scanner = LibraryScanner(db)

        self.engine = PlaybackEngine(self)
        self.engine.set_volume(int(self.settings.get("playback.volume")))
        self.engine.set_muted(bool(self.settings.get("playback.muted")))
        self.engine.set_output_device(self.settings.get("playback.output_device") or "")
        self.preview = PreviewManager(self.engine, self)

        self._scan_task: TaskHandle | None = None
        self._scan_queued = False
        self.last_duplicates: DuplicateResult | None = None

        self._volume_save = QTimer(self)
        self._volume_save.setSingleShot(True)
        self._volume_save.setInterval(600)
        self._volume_save.timeout.connect(
            lambda: self.settings.set("playback.volume", self.engine.volume()))

    # -- volume ------------------------------------------------------------------
    def set_volume(self, percent: int) -> None:
        self.engine.set_volume(percent)
        self._volume_save.start()

    def set_muted(self, muted: bool) -> None:
        self.engine.set_muted(muted)
        self.settings.set("playback.muted", muted)

    # -- scanning ----------------------------------------------------------------
    def scan_options(self, force: bool = False) -> ScanOptions:
        q = self.settings.get("files.quarantine_dir") or str(paths.default_quarantine_dir())
        return ScanOptions(
            extensions=extensions_for_groups(self.settings.get("scan.formats") or []),
            ignore_hidden=bool(self.settings.get("scan.ignore_hidden")),
            excluded=list(self.settings.get("scan.excluded_folders") or []),
            folder_artwork=bool(self.settings.get("scan.folder_artwork")),
            force=force,
            skip_dirs=[q, str(paths.data_dir())],
        )

    def is_scanning(self) -> bool:
        return self._scan_task is not None and self._scan_task.is_running()

    def add_directories(self, folder_paths: list[str], include_subdirs: bool | None = None) -> list[str]:
        if include_subdirs is None:
            include_subdirs = bool(self.settings.get("scan.include_subdirs"))
        messages = []
        added = False
        from .paths import is_within

        qdir = self.settings.get("files.quarantine_dir") or str(paths.default_quarantine_dir())
        for p in folder_paths:
            if is_within(p, qdir, allow_equal=True):
                messages.append("That folder is inside SwipeTune's quarantine folder and can't be a music folder.")
                continue
            if is_within(p, paths.data_dir(), allow_equal=True):
                messages.append("That folder belongs to SwipeTune's own data.")
                continue
            res = self.library.add_directory(p, include_subdirs)
            if res.message:
                messages.append(res.message)
            if res.directory is not None and not res.message.startswith(("This folder is already", "Folder not")):
                added = True
        if added:
            self.libraryChanged.emit()
            self.start_scan()
        return messages

    def remove_directory(self, directory_id: int) -> int:
        n = self.library.remove_directory(directory_id)
        self.review.refresh()
        self.libraryChanged.emit()
        self.statusesChanged.emit([])
        return n

    def start_scan(self, force: bool = False) -> bool:
        if self.is_scanning():
            self._scan_queued = True
            return False
        dirs = self.library.directories()
        if not dirs:
            return False
        opts = self.scan_options(force)

        def job(progress, cancel):
            return self.scanner.scan(dirs, opts, progress=progress, cancel=cancel)

        self.scanStarted.emit()
        self._scan_task = run_in_background(
            job,
            on_progress=self.scanProgress.emit,
            on_finished=self._on_scan_finished,
            on_failed=self._on_scan_failed,
            on_exit=self.db.close_thread_connection,
        )
        return True

    def cancel_scan(self) -> None:
        if self._scan_task:
            self._scan_queued = False
            self._scan_task.cancel()

    def _on_scan_finished(self, result: ScanResult) -> None:
        self._scan_task = None
        self.review.refresh()
        self.libraryChanged.emit()
        self.statusesChanged.emit([])
        self.scanFinished.emit(result)
        if self._scan_queued:
            self._scan_queued = False
            QTimer.singleShot(0, self.start_scan)

    def _on_scan_failed(self, message: str) -> None:
        self._scan_task = None
        self.scanFailed.emit(message)
        self.notify.emit(f"Scan failed: {message}", "error")

    # -- statuses ----------------------------------------------------------------
    def set_status(self, track_ids, status: str, source: str = "library", label: str | None = None) -> StatusChange:
        change = self.decisions.set_status(track_ids, status, source, label=label or status)
        if change.changed:
            self.review.refresh()
            self.statusesChanged.emit(change.track_ids)
        return change

    def decide(self, action: str) -> DecisionOutcome | None:
        outcome = self.review.decide(action)
        if outcome is not None:
            self.statusesChanged.emit([outcome.track.id])
        return outcome

    def undo(self) -> UndoOutcome | None:
        outcome = self.review.undo()
        if outcome is not None:
            self.statusesChanged.emit(outcome.result.track_ids)
        return outcome

    def reset_all_statuses(self) -> int:
        ids = [r[0] for r in self.db.query("SELECT id FROM tracks WHERE status != 'pending'")]
        change = self.decisions.set_status(ids, PENDING, "reset", label="reset")
        self.start_review_session("pending", bool(self.settings.get("playback.shuffle")))
        self.statusesChanged.emit([])
        return len(change.changed)

    def start_review_session(self, mode: str, shuffle: bool) -> None:
        self.review.start_session(mode, shuffle)
        self.reviewSessionChanged.emit()

    def request_review(self, track_id: int) -> None:
        self.review.enqueue_front(track_id)
        self.reviewSessionChanged.emit()
        self.reviewTrackRequested.emit(track_id)

    # -- deletion ----------------------------------------------------------------
    def execute_deletion(self, track_ids: list[int], method: str,
                         on_progress: Callable, on_finished: Callable[[DeletionReport], None],
                         on_failed: Callable[[str], None]) -> TaskHandle:
        # Release the file if it is currently loaded in the player.
        if self.engine.path:
            loaded = self.engine.path
            if any(t.path == loaded for t in self.library.tracks_by_ids(track_ids)):
                self.engine.unload()
        preserve = bool(self.settings.get("files.preserve_structure"))

        def job(progress, cancel):
            return self.deletion.execute(track_ids, method, preserve, progress, cancel)

        def finished(report: DeletionReport):
            self.review.refresh()
            self.libraryChanged.emit()
            self.statusesChanged.emit([])
            on_finished(report)

        return run_in_background(job, on_progress=on_progress, on_finished=finished,
                                 on_failed=on_failed, on_exit=self.db.close_thread_connection)

    # -- duplicates ----------------------------------------------------------------
    def find_duplicates(self, on_progress: Callable, on_finished: Callable[[DuplicateResult], None],
                        on_failed: Callable[[str], None]) -> TaskHandle:
        tol = float(self.settings.get("scan.duplicate_tolerance") or 3)

        def job(progress, cancel):
            return self.duplicates.find(progress, cancel, duration_tolerance=tol)

        def finished(result: DuplicateResult):
            self.last_duplicates = result
            on_finished(result)

        return run_in_background(job, on_progress=on_progress, on_finished=finished,
                                 on_failed=on_failed, on_exit=self.db.close_thread_connection)

    # -- shutdown ------------------------------------------------------------------
    def shutdown(self) -> None:
        try:
            if self.review.session and self.review.current_id() is not None:
                self.sessions.touch(self.review.session.id, self.review.current_id())
        except Exception:
            log.exception("Could not save session state")
        self._volume_save.stop()
        try:
            self.settings.set("playback.volume", self.engine.volume())
        except Exception:
            pass
        self.engine.unload()
        TaskHandle.cancel_all(wait_ms=4000)
