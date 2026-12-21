"""Review queue: which song comes next, decisions, undo, progress.

Independent of the UI; the Qt layer (``AppContext``) wraps it and emits
signals so pages refresh.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from ..core.database import Database
from ..core.session import SESSION_MODES, ReviewSession, SessionManager
from ..music.library_manager import LibraryManager
from ..music.models import ACTION_TO_STATUS, Track
from .decision_manager import DecisionManager, StatusChange
from .undo_manager import UndoManager, UndoResult

log = logging.getLogger(__name__)


@dataclass
class DecisionOutcome:
    track: Track
    action: str
    change: StatusChange


@dataclass
class UndoOutcome:
    result: UndoResult
    returned_track_id: int | None  # the card that came back to the top, if any
    action: str | None  # the action that was undone (keep/delete/skip) for review undos


class ReviewManager:
    def __init__(self, db: Database, decisions: DecisionManager, undo: UndoManager,
                 sessions: SessionManager, library: LibraryManager):
        self.db = db
        self.decisions = decisions
        self.undo_manager = undo
        self.sessions = sessions
        self.library = library
        self.session: ReviewSession | None = None
        self._queue: list[int] = []
        self._handled: set[int] = set()

    # -- sessions ------------------------------------------------------
    def start_session(self, mode: str = "pending", shuffle: bool = False) -> ReviewSession:
        self.session = self.sessions.create(mode, shuffle)
        self._handled = set()
        self._rebuild(keep_current=False)
        self._touch()
        return self.session

    def resume_session(self) -> ReviewSession | None:
        s = self.sessions.last_open()
        if s is None:
            return None
        self.session = s
        self._handled = self.sessions.handled_track_ids(s.id)
        self._rebuild(keep_current=False, prefer=s.current_track_id)
        return s

    def ensure_session(self, shuffle: bool = False) -> ReviewSession:
        if self.session is None and self.resume_session() is None:
            self.start_session("pending", shuffle)
        assert self.session is not None
        return self.session

    def set_shuffle(self, shuffle: bool) -> None:
        if self.session is None or self.session.shuffle == shuffle:
            return
        self.sessions.set_shuffle(self.session.id, shuffle)
        self.session.shuffle = shuffle
        self._rebuild(keep_current=True)

    def end_session(self) -> None:
        if self.session:
            self.sessions.end(self.session.id)
        self.session = None
        self._queue = []
        self._handled = set()

    # -- queue -----------------------------------------------------------
    def _rebuild(self, keep_current: bool = True, prefer: int | None = None) -> None:
        if self.session is None:
            self._queue = []
            return
        current = self.current_id() if keep_current else None
        statuses = SESSION_MODES[self.session.mode]
        marks = ",".join("?" * len(statuses))
        rows = self.db.query(
            f"SELECT id FROM tracks WHERE missing=0 AND status IN ({marks}) "
            "ORDER BY lower(COALESCE(album_artist, artist, '')), lower(COALESCE(album, '')), "
            "disc_no, track_no, lower(filename)",
            statuses,
        )
        ids = [r[0] for r in rows if r[0] not in self._handled]
        if self.session.shuffle:
            seed = str(self.session.seed).encode()
            ids.sort(key=lambda i: hashlib.blake2b(seed + b":" + str(i).encode(), digest_size=8).digest())
        front = current if current is not None else prefer
        if front is not None and front in ids:
            ids.remove(front)
            ids.insert(0, front)
        self._queue = ids

    def refresh(self) -> None:
        """Re-read eligible tracks (after a scan or library edits), keeping the current card."""
        self._rebuild(keep_current=True)

    def current_id(self) -> int | None:
        return self._queue[0] if self._queue else None

    def current(self) -> Track | None:
        """Current track; silently drops entries whose files vanished."""
        while self._queue:
            t = self.library.track(self._queue[0])
            if t is not None and not t.missing and self.library.refresh_file_state(t):
                return t
            self._queue.pop(0)
        return None

    def upcoming(self, n: int = 5) -> list[Track]:
        return self.library.tracks_by_ids(self._queue[1:1 + n])

    def remaining(self) -> int:
        return len(self._queue)

    def handled_count(self) -> int:
        return len(self._handled)

    def enqueue_front(self, track_id: int) -> None:
        """Put a specific song on top of the stack (e.g. "Review now" from the library)."""
        if self.session is None:
            self.ensure_session()
        if track_id in self._queue:
            self._queue.remove(track_id)
        self._handled.discard(track_id)
        self._queue.insert(0, track_id)
        self._touch()

    def _touch(self) -> None:
        if self.session:
            self.sessions.touch(self.session.id, self.current_id())

    # -- decisions ---------------------------------------------------------
    def decide(self, action: str) -> DecisionOutcome | None:
        if action not in ACTION_TO_STATUS:
            raise ValueError(action)
        track = self.current()
        if track is None or self.session is None:
            return None
        change = self.decisions.decide(track.id, action, self.session.id)
        self._queue.pop(0)
        self._handled.add(track.id)
        self._touch()
        return DecisionOutcome(track, action, change)

    def undo(self) -> UndoOutcome | None:
        result = self.undo_manager.undo()
        if result is None:
            return None
        returned = None
        action = None
        if result.source == "review" and self.session is not None and len(result.reverted) == 1:
            tid, restored, undone_status = result.reverted[0]
            action = next((a for a, s in ACTION_TO_STATUS.items() if s == undone_status), None)
            if restored in SESSION_MODES[self.session.mode]:
                self._handled.discard(tid)
                if tid in self._queue:
                    self._queue.remove(tid)
                self._queue.insert(0, tid)
                returned = tid
            else:
                self._rebuild(keep_current=True)
        else:
            for tid in result.track_ids:
                self._handled.discard(tid)
            self._rebuild(keep_current=True)
        self._touch()
        return UndoOutcome(result, returned, action)

    def session_counts(self) -> dict[str, int]:
        if self.session is None:
            return {"keep": 0, "delete": 0, "skip": 0}
        return self.sessions.session_counts(self.session.id)
