"""Review session persistence.

A session remembers *what* is being reviewed (mode + shuffle seed) and where
the user was. Progress itself is implicit: tracks change status as they are
reviewed, and the session's history entries tell which songs were already
handled, so resuming never shows an already reviewed song again.
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass

from .database import Database

# mode -> statuses eligible for review in that mode
SESSION_MODES: dict[str, tuple[str, ...]] = {
    "pending": ("pending",),
    "skipped": ("skip",),
    "pending_skipped": ("pending", "skip"),
    "all": ("pending", "keep", "delete", "skip"),
}
SESSION_MODE_LABELS = {
    "pending": "New songs",
    "skipped": "Skipped songs",
    "pending_skipped": "New + skipped songs",
    "all": "Entire library",
}


@dataclass
class ReviewSession:
    id: int
    mode: str
    shuffle: bool
    seed: int
    started_at: float
    last_active_at: float
    ended_at: float | None
    current_track_id: int | None

    @property
    def statuses(self) -> tuple[str, ...]:
        return SESSION_MODES.get(self.mode, ("pending",))

    @property
    def label(self) -> str:
        return SESSION_MODE_LABELS.get(self.mode, self.mode)


class SessionManager:
    def __init__(self, db: Database):
        self.db = db

    @staticmethod
    def _from_row(r) -> ReviewSession:
        return ReviewSession(r["id"], r["mode"], bool(r["shuffle"]), r["seed"], r["started_at"],
                             r["last_active_at"], r["ended_at"], r["current_track_id"])

    def create(self, mode: str, shuffle: bool) -> ReviewSession:
        if mode not in SESSION_MODES:
            raise ValueError(mode)
        now = time.time()
        seed = random.randrange(1, 2**31)
        with self.db.transaction() as c:
            c.execute("UPDATE sessions SET ended_at=? WHERE ended_at IS NULL", (now,))
            cur = c.execute(
                "INSERT INTO sessions(mode, shuffle, seed, started_at, last_active_at) VALUES(?,?,?,?,?)",
                (mode, int(shuffle), seed, now, now),
            )
            sid = cur.lastrowid
        return self.get(sid)

    def get(self, session_id: int) -> ReviewSession | None:
        r = self.db.query_one("SELECT * FROM sessions WHERE id=?", (session_id,))
        return self._from_row(r) if r else None

    def last_open(self) -> ReviewSession | None:
        r = self.db.query_one("SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY id DESC LIMIT 1")
        return self._from_row(r) if r else None

    def touch(self, session_id: int, current_track_id: int | None) -> None:
        self.db.execute("UPDATE sessions SET last_active_at=?, current_track_id=? WHERE id=?",
                        (time.time(), current_track_id, session_id))

    def set_shuffle(self, session_id: int, shuffle: bool) -> None:
        self.db.execute("UPDATE sessions SET shuffle=? WHERE id=?", (int(shuffle), session_id))

    def end(self, session_id: int) -> None:
        self.db.execute("UPDATE sessions SET ended_at=? WHERE id=? AND ended_at IS NULL",
                        (time.time(), session_id))

    def handled_track_ids(self, session_id: int) -> set[int]:
        return {r[0] for r in self.db.query(
            "SELECT DISTINCT track_id FROM review_history WHERE session_id=? AND source='review' AND undone=0",
            (session_id,),
        )}

    def session_counts(self, session_id: int) -> dict[str, int]:
        counts = {"keep": 0, "delete": 0, "skip": 0}
        for r in self.db.query(
            "SELECT new_status, COUNT(*) AS n FROM review_history "
            "WHERE session_id=? AND source='review' AND undone=0 GROUP BY new_status",
            (session_id,),
        ):
            if r["new_status"] in counts:
                counts[r["new_status"]] = r["n"]
        return counts
