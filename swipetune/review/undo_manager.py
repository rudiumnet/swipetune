"""Undo for review decisions and other status changes.

The undo stack is the ``history_batches`` table itself, so undo keeps working
after the application restarts. Undoing a batch restores each track's
previous status. Batches whose tracks no longer exist (their files were
already deleted) are skipped.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.database import Database


@dataclass
class UndoResult:
    batch_id: int
    source: str
    label: str | None
    session_id: int | None
    reverted: list[tuple[int, str, str]]  # (track_id, restored_status, undone_status)

    @property
    def track_ids(self) -> list[int]:
        return [r[0] for r in self.reverted]


@dataclass
class UndoInfo:
    batch_id: int
    source: str
    label: str | None
    count: int


class UndoManager:
    def __init__(self, db: Database):
        self.db = db

    def peek(self) -> UndoInfo | None:
        row = self.db.query_one(
            "SELECT b.id, b.source, b.label, COUNT(h.id) AS n FROM history_batches b "
            "JOIN review_history h ON h.batch_id = b.id AND h.undone = 0 "
            "WHERE b.undone = 0 GROUP BY b.id ORDER BY b.id DESC LIMIT 1"
        )
        if row is None:
            return None
        return UndoInfo(row["id"], row["source"], row["label"], row["n"])

    def can_undo(self) -> bool:
        return self.peek() is not None

    def undo(self) -> UndoResult | None:
        with self.db.transaction() as c:
            while True:
                batch = c.execute(
                    "SELECT id, source, label, session_id FROM history_batches "
                    "WHERE undone = 0 ORDER BY id DESC LIMIT 1"
                ).fetchone()
                if batch is None:
                    return None
                entries = c.execute(
                    "SELECT h.id, h.track_id, h.old_status, h.new_status FROM review_history h "
                    "JOIN tracks t ON t.id = h.track_id WHERE h.batch_id = ? AND h.undone = 0 "
                    "ORDER BY h.id DESC",
                    (batch["id"],),
                ).fetchall()
                c.execute("UPDATE history_batches SET undone = 1 WHERE id = ?", (batch["id"],))
                c.execute("UPDATE review_history SET undone = 1 WHERE batch_id = ?", (batch["id"],))
                if not entries:
                    continue  # nothing left to restore (files already processed)
                c.executemany(
                    "UPDATE tracks SET status = ? WHERE id = ?",
                    [(e["old_status"], e["track_id"]) for e in entries],
                )
                return UndoResult(
                    batch["id"], batch["source"], batch["label"], batch["session_id"],
                    [(e["track_id"], e["old_status"], e["new_status"]) for e in entries],
                )
