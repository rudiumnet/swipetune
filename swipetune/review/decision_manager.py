"""Applies status changes (Keep / Delete / Skip / Pending) and records history.

Every change - a single swipe or a bulk action in the library - is written as
one *history batch* inside a single SQLite transaction, so it can be undone
as a unit and is never half-applied.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..core.database import Database
from ..music.models import ACTION_TO_STATUS, STATUSES


@dataclass
class StatusChange:
    batch_id: int | None
    changed: list[tuple[int, str, str]]  # (track_id, old_status, new_status)

    @property
    def track_ids(self) -> list[int]:
        return [c[0] for c in self.changed]


class DecisionManager:
    def __init__(self, db: Database):
        self.db = db

    def set_status(self, track_ids, new_status: str, source: str,
                   session_id: int | None = None, label: str | None = None) -> StatusChange:
        if new_status not in STATUSES:
            raise ValueError(f"Unknown status {new_status!r}")
        track_ids = list(dict.fromkeys(track_ids))
        if not track_ids:
            return StatusChange(None, [])
        now = time.time()
        changed: list[tuple[int, str, str]] = []
        with self.db.transaction() as c:
            olds: dict[int, str] = {}
            for i in range(0, len(track_ids), 500):
                chunk = track_ids[i:i + 500]
                marks = ",".join("?" * len(chunk))
                for row in c.execute(f"SELECT id, status FROM tracks WHERE id IN ({marks})", chunk):
                    olds[row["id"]] = row["status"]
            # A repeated decision (e.g. Skip on an already skipped song during a
            # "revisit skipped" session) is still recorded so the session knows
            # the song was handled, but nothing changes on disk.
            todo = [(tid, olds[tid]) for tid in track_ids if tid in olds
                    and (olds[tid] != new_status or source == "review")]
            if not todo:
                return StatusChange(None, [])
            cur = c.execute(
                "INSERT INTO history_batches(created_at, source, label, session_id) VALUES(?,?,?,?)",
                (now, source, label, session_id),
            )
            batch_id = cur.lastrowid
            c.executemany(
                "UPDATE tracks SET status=?, status_changed_at=? WHERE id=?",
                [(new_status, now, tid) for tid, _ in todo],
            )
            c.executemany(
                "INSERT INTO review_history(batch_id, track_id, session_id, source, old_status, new_status, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                [(batch_id, tid, session_id, source, old, new_status, now) for tid, old in todo],
            )
            changed = [(tid, old, new_status) for tid, old in todo]
        return StatusChange(batch_id, changed)

    def decide(self, track_id: int, action: str, session_id: int | None) -> StatusChange:
        status = ACTION_TO_STATUS[action]
        return self.set_status([track_id], status, "review", session_id=session_id, label=action)
