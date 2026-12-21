"""SQLite persistence layer.

One :class:`Database` object is shared by the whole application. Every thread
gets its own ``sqlite3`` connection (SQLite connections must not be shared
between threads); WAL journaling lets background workers write while the UI
thread reads.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from .utils import fold

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS directories (
    id              INTEGER PRIMARY KEY,
    path            TEXT NOT NULL,
    path_key        TEXT NOT NULL UNIQUE,
    include_subdirs INTEGER NOT NULL DEFAULT 1,
    added_at        REAL NOT NULL,
    last_scanned_at REAL
);

CREATE TABLE IF NOT EXISTS tracks (
    id               INTEGER PRIMARY KEY,
    directory_id     INTEGER REFERENCES directories(id) ON DELETE CASCADE,
    path             TEXT NOT NULL,
    path_key         TEXT NOT NULL UNIQUE,
    filename         TEXT NOT NULL,
    folder           TEXT NOT NULL,
    ext              TEXT NOT NULL,
    size             INTEGER NOT NULL DEFAULT 0,
    mtime            REAL NOT NULL DEFAULT 0,
    title            TEXT,
    artist           TEXT,
    album            TEXT,
    album_artist     TEXT,
    genre            TEXT,
    year             INTEGER,
    track_no         INTEGER,
    disc_no          INTEGER,
    duration         REAL NOT NULL DEFAULT 0,
    bitrate          INTEGER NOT NULL DEFAULT 0,
    sample_rate      INTEGER NOT NULL DEFAULT 0,
    channels         INTEGER NOT NULL DEFAULT 0,
    bits_per_sample  INTEGER NOT NULL DEFAULT 0,
    codec            TEXT,
    lossless         INTEGER NOT NULL DEFAULT 0,
    artwork_key      TEXT,
    metadata_error   TEXT,
    search_text      TEXT NOT NULL DEFAULT '',
    file_hash        TEXT,
    hash_size        INTEGER,
    hash_mtime       REAL,
    status           TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'keep', 'delete', 'skip')),
    status_changed_at REAL,
    missing          INTEGER NOT NULL DEFAULT 0,
    play_error       TEXT,
    added_at         REAL NOT NULL,
    updated_at       REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tracks_status ON tracks(status, missing);
CREATE INDEX IF NOT EXISTS idx_tracks_dir ON tracks(directory_id);
CREATE INDEX IF NOT EXISTS idx_tracks_size ON tracks(size);
CREATE INDEX IF NOT EXISTS idx_tracks_hash ON tracks(file_hash);

CREATE TABLE IF NOT EXISTS sessions (
    id               INTEGER PRIMARY KEY,
    mode             TEXT NOT NULL,
    shuffle          INTEGER NOT NULL DEFAULT 0,
    seed             INTEGER NOT NULL DEFAULT 0,
    started_at       REAL NOT NULL,
    last_active_at   REAL NOT NULL,
    ended_at         REAL,
    current_track_id INTEGER
);

CREATE TABLE IF NOT EXISTS history_batches (
    id          INTEGER PRIMARY KEY,
    created_at  REAL NOT NULL,
    source      TEXT NOT NULL,
    label       TEXT,
    session_id  INTEGER,
    undone      INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS review_history (
    id          INTEGER PRIMARY KEY,
    batch_id    INTEGER NOT NULL REFERENCES history_batches(id) ON DELETE CASCADE,
    track_id    INTEGER NOT NULL,  -- kept after a file is deleted, for session statistics
    session_id  INTEGER,
    source      TEXT NOT NULL,
    old_status  TEXT NOT NULL,
    new_status  TEXT NOT NULL,
    created_at  REAL NOT NULL,
    undone      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_history_batch ON review_history(batch_id);
CREATE INDEX IF NOT EXISTS idx_history_session ON review_history(session_id, undone);
CREATE INDEX IF NOT EXISTS idx_history_track ON review_history(track_id);

CREATE TABLE IF NOT EXISTS quarantine (
    id              INTEGER PRIMARY KEY,
    original_path   TEXT NOT NULL,
    quarantine_path TEXT NOT NULL,
    quarantine_root TEXT,
    size            INTEGER NOT NULL DEFAULT 0,
    title           TEXT,
    artist          TEXT,
    album           TEXT,
    artwork_key     TEXT,
    snapshot        TEXT,
    moved_at        REAL NOT NULL,
    restored_at     REAL,
    purged_at       REAL
);

CREATE TABLE IF NOT EXISTS deletion_log (
    id          INTEGER PRIMARY KEY,
    created_at  REAL NOT NULL,
    path        TEXT NOT NULL,
    title       TEXT,
    artist      TEXT,
    size        INTEGER NOT NULL DEFAULT 0,
    method      TEXT NOT NULL,
    success     INTEGER NOT NULL,
    error       TEXT,
    destination TEXT
);
"""


def _sql_fold(value):
    return fold(value) if value is not None else ""


class Database:
    """Thread-aware SQLite wrapper."""

    def __init__(self, path: str | Path):
        self.path = str(path)
        self._local = threading.local()
        self._all_conns: list[sqlite3.Connection] = []
        self._lock = threading.Lock()
        self._migrate()

    # -- connections ---------------------------------------------------
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA busy_timeout=30000")
            c.create_function("st_fold", 1, _sql_fold, deterministic=True)
            self._local.conn = c
            with self._lock:
                self._all_conns.append(c)
        return c

    def close_thread_connection(self) -> None:
        c = getattr(self._local, "conn", None)
        if c is not None:
            try:
                c.close()
            finally:
                self._local.conn = None
                with self._lock:
                    if c in self._all_conns:
                        self._all_conns.remove(c)

    def close_all(self) -> None:
        with self._lock:
            conns = list(self._all_conns)
            self._all_conns.clear()
        for c in conns:
            try:
                c.close()
            except Exception:  # pragma: no cover - best effort
                pass
        self._local = threading.local()

    # -- helpers -------------------------------------------------------
    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """``BEGIN IMMEDIATE`` ... ``COMMIT`` (rolled back on error).

        Nested use re-uses the outer transaction.
        """
        c = self.conn()
        if c.in_transaction:
            yield c
            return
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        return self.conn().execute(sql, tuple(params))

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.conn().execute(sql, tuple(params)).fetchall()

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        return self.conn().execute(sql, tuple(params)).fetchone()

    def scalar(self, sql: str, params: Iterable[Any] = (), default: Any = None) -> Any:
        row = self.conn().execute(sql, tuple(params)).fetchone()
        if row is None or row[0] is None:
            return default
        return row[0]

    # -- schema --------------------------------------------------------
    def _migrate(self) -> None:
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        c = self.conn()
        c.executescript(SCHEMA)
        current = self.scalar("SELECT value FROM meta WHERE key='schema_version'")
        if current is None:
            c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))
            c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('created_at', ?)", (str(time.time()),))
        # Lightweight column additions for databases created by earlier builds.
        cols = {r[1] for r in c.execute("PRAGMA table_info(quarantine)")}
        if "quarantine_root" not in cols:
            c.execute("ALTER TABLE quarantine ADD COLUMN quarantine_root TEXT")
        # Future migrations go here: `if int(current) < 2: ...`
        log.debug("Database ready at %s (schema %s)", self.path, SCHEMA_VERSION)

    def integrity_ok(self) -> bool:
        try:
            return self.scalar("PRAGMA quick_check") == "ok"
        except sqlite3.DatabaseError:
            return False
