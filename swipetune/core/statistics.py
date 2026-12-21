"""Library and session statistics."""

from __future__ import annotations

from dataclasses import dataclass, field

from .database import Database


@dataclass
class OverallStats:
    total: int = 0
    total_size: int = 0
    counts: dict[str, int] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)
    missing: int = 0
    freed: int = 0
    quarantined_size: int = 0
    formats: list[tuple[str, int, int]] = field(default_factory=list)  # (ext, count, size)

    @property
    def reviewed(self) -> int:
        return self.counts.get("keep", 0) + self.counts.get("delete", 0) + self.counts.get("skip", 0)

    @property
    def remaining(self) -> int:
        return self.counts.get("pending", 0)

    @property
    def progress(self) -> float:
        return self.reviewed / self.total if self.total else 0.0

    @property
    def potential_savings(self) -> int:
        return self.sizes.get("delete", 0)


@dataclass
class SessionStats:
    session_id: int | None = None
    mode_label: str = ""
    keep: int = 0
    delete: int = 0
    skip: int = 0
    delete_size: int = 0
    started_at: float | None = None
    first_decision: float | None = None
    last_decision: float | None = None
    remaining: int = 0

    @property
    def reviewed(self) -> int:
        return self.keep + self.delete + self.skip

    @property
    def minutes(self) -> float:
        if self.first_decision is None or self.last_decision is None:
            return 0.0
        return max(0.0, (self.last_decision - self.first_decision) / 60.0)

    @property
    def pace(self) -> float:
        """Songs per minute."""
        m = self.minutes
        return self.reviewed / m if m >= 0.5 else 0.0

    @property
    def progress(self) -> float:
        total = self.reviewed + self.remaining
        return self.reviewed / total if total else 0.0


class StatisticsManager:
    def __init__(self, db: Database):
        self.db = db

    def overall(self) -> OverallStats:
        s = OverallStats()
        s.counts = {"pending": 0, "keep": 0, "delete": 0, "skip": 0}
        s.sizes = dict(s.counts)
        for r in self.db.query(
            "SELECT status, COUNT(*) AS n, COALESCE(SUM(size),0) AS sz FROM tracks WHERE missing=0 GROUP BY status"
        ):
            s.counts[r["status"]] = r["n"]
            s.sizes[r["status"]] = r["sz"]
        s.total = sum(s.counts.values())
        s.total_size = sum(s.sizes.values())
        s.missing = self.db.scalar("SELECT COUNT(*) FROM tracks WHERE missing=1", default=0)
        s.freed = self.db.scalar(
            "SELECT COALESCE(SUM(size),0) FROM deletion_log WHERE success=1 AND method != 'quarantine'",
            default=0)
        s.quarantined_size = self.db.scalar(
            "SELECT COALESCE(SUM(size),0) FROM quarantine WHERE restored_at IS NULL AND purged_at IS NULL",
            default=0)
        s.formats = [(r["ext"], r["n"], r["sz"]) for r in self.db.query(
            "SELECT ext, COUNT(*) AS n, COALESCE(SUM(size),0) AS sz FROM tracks WHERE missing=0 "
            "GROUP BY ext ORDER BY sz DESC")]
        return s

    def session(self, session_id: int | None, remaining: int = 0, mode_label: str = "") -> SessionStats:
        st = SessionStats(session_id=session_id, remaining=remaining, mode_label=mode_label)
        if session_id is None:
            return st
        row = self.db.query_one("SELECT started_at FROM sessions WHERE id=?", (session_id,))
        st.started_at = row["started_at"] if row else None
        for r in self.db.query(
            "SELECT h.new_status, COUNT(*) AS n, MIN(h.created_at) AS a, MAX(h.created_at) AS b, "
            "COALESCE(SUM(t.size),0) AS sz FROM review_history h LEFT JOIN tracks t ON t.id = h.track_id "
            "WHERE h.session_id=? AND h.source='review' AND h.undone=0 GROUP BY h.new_status",
            (session_id,),
        ):
            status = r["new_status"]
            if status in ("keep", "delete", "skip"):
                setattr(st, status, r["n"])
            if status == "delete":
                st.delete_size = r["sz"]
            st.first_decision = r["a"] if st.first_decision is None else min(st.first_decision, r["a"])
            st.last_decision = r["b"] if st.last_decision is None else max(st.last_decision, r["b"])
        return st

    def daily_activity(self, days: int = 14) -> list[tuple[str, int]]:
        rows = self.db.query(
            "SELECT date(created_at, 'unixepoch', 'localtime') AS d, COUNT(*) AS n FROM review_history "
            "WHERE source='review' AND undone=0 AND created_at >= strftime('%s','now', ?) "
            "GROUP BY d ORDER BY d", (f"-{days} days",))
        return [(r["d"], r["n"]) for r in rows]
