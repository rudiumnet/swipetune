"""Duplicate detection.

* **Exact duplicates** - byte-identical files. Candidates are grouped by
  size, then by a quick hash of the first/last 256 KB, and only then fully
  hashed (BLAKE2b, streamed in 1 MB chunks). Full hashes are cached in the
  database and reused while size and mtime are unchanged.
* **Potential duplicates** - same artist + title after normalisation, with
  durations within a tolerance (default 3 s). Catches the same song in
  different encodings (e.g. FLAC and MP3) or with different file names.

Nothing is ever deleted here; results are only shown to the user.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
from dataclasses import dataclass, field
from typing import Callable

from ..core.database import Database
from ..core.utils import fold
from .models import Track

log = logging.getLogger(__name__)

QUICK_CHUNK = 256 * 1024
READ_CHUNK = 1024 * 1024

_NOISE = re.compile(
    r"[\(\[]\s*(?:\d{4}\s*)?(?:digital(?:ly)?\s+)?(?:remaster(?:ed)?|official(?:\s+(?:music|lyric|audio))?\s*"
    r"(?:video|audio)?|lyrics?(?:\s+video)?|audio|hq|hd|explicit|clean|bonus\s+track|"
    r"(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?)[^\)\]]*[\)\]]",
    re.IGNORECASE,
)
_FEAT = re.compile(r"[\(\[]?\s*\b(?:feat\.?|ft\.?|featuring)\b[^\)\]]*[\)\]]?", re.IGNORECASE)
_TRAILING_REMASTER = re.compile(r"\s+-\s+(?:\d{4}\s+)?remaster(?:ed)?(?:\s+\d{4})?(?:\s+version)?\s*$", re.IGNORECASE)
_LEADING_NUMBER = re.compile(r"^\s*\d{1,3}\s*[\.\-_)]\s*")
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_SPACES = re.compile(r"\s+")


def normalize_title(text: str | None) -> str:
    if not text:
        return ""
    t = _TRAILING_REMASTER.sub("", text)
    t = _NOISE.sub(" ", t)
    t = _FEAT.sub(" ", t)
    t = _LEADING_NUMBER.sub("", t)
    t = fold(t).replace("&", " and ")
    t = _PUNCT.sub(" ", t)
    return _SPACES.sub(" ", t).strip()


def normalize_artist(text: str | None) -> str:
    if not text:
        return ""
    t = _FEAT.sub(" ", text)
    t = fold(t).replace("&", " and ")
    t = re.sub(r"^the\s+", "", t)
    t = _PUNCT.sub(" ", t)
    return _SPACES.sub(" ", t).strip()


@dataclass
class DuplicateGroup:
    kind: str  # "exact" | "similar"
    key: str
    tracks: list[Track] = field(default_factory=list)

    @property
    def best(self) -> Track:
        return max(self.tracks, key=lambda t: t.quality_score)

    @property
    def reclaimable(self) -> int:
        best = self.best
        return sum(t.size for t in self.tracks if t.id != best.id)


@dataclass
class DuplicateProgress:
    phase: str
    done: int
    total: int


@dataclass
class DuplicateResult:
    exact: list[DuplicateGroup]
    similar: list[DuplicateGroup]
    cancelled: bool = False
    hashed_files: int = 0


def _quick_hash(path: str, size: int) -> bytes:
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as fh:
        h.update(fh.read(QUICK_CHUNK))
        if size > 2 * QUICK_CHUNK:
            fh.seek(-QUICK_CHUNK, os.SEEK_END)
            h.update(fh.read(QUICK_CHUNK))
    h.update(str(size).encode())
    return h.digest()


def _full_hash(path: str, cancel: threading.Event) -> str | None:
    h = hashlib.blake2b(digest_size=20)
    with open(path, "rb") as fh:
        while True:
            if cancel.is_set():
                return None
            chunk = fh.read(READ_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class DuplicateDetector:
    def __init__(self, db: Database):
        self.db = db

    def _tracks(self) -> list[Track]:
        return [Track.from_row(r) for r in self.db.query(
            f"SELECT {Track.select_columns()} FROM tracks WHERE missing=0")]

    def find(self, progress: Callable[[DuplicateProgress], None] | None = None,
             cancel: threading.Event | None = None, duration_tolerance: float = 3.0,
             exact: bool = True, similar: bool = True) -> DuplicateResult:
        cancel = cancel or threading.Event()
        tracks = self._tracks()
        result = DuplicateResult([], [])
        if exact:
            result.exact, result.hashed_files = self.find_exact(tracks, progress, cancel)
        if similar and not cancel.is_set():
            exact_ids = {t.id for g in result.exact for t in g.tracks}
            result.similar = self.find_similar(tracks, duration_tolerance, exclude_ids=exact_ids)
        result.cancelled = cancel.is_set()
        return result

    def find_exact(self, tracks: list[Track], progress=None, cancel: threading.Event | None = None
                   ) -> tuple[list[DuplicateGroup], int]:
        cancel = cancel or threading.Event()
        by_size: dict[int, list[Track]] = {}
        for t in tracks:
            if t.size > 0:
                by_size.setdefault(t.size, []).append(t)
        candidates = [g for g in by_size.values() if len(g) > 1]
        flat = [t for g in candidates for t in g]
        total = len(flat)
        done = 0
        hashed = 0
        groups: dict[str, list[Track]] = {}
        updates: list[tuple[str, int, float, int]] = []

        def tick():
            if progress:
                progress(DuplicateProgress("hash", done, total))

        cached: dict[int, tuple[str, int, float]] = {
            r["id"]: (r["file_hash"], r["hash_size"], r["hash_mtime"])
            for r in self.db.query("SELECT id, file_hash, hash_size, hash_mtime FROM tracks WHERE file_hash IS NOT NULL")
        }
        tick()
        for same_size in candidates:
            if cancel.is_set():
                break
            # Re-use cached full hashes where the file is unchanged.
            known: dict[int, str] = {}
            need: list[Track] = []
            for t in same_size:
                c = cached.get(t.id)
                if c and c[1] == t.size and c[2] == t.mtime:
                    known[t.id] = c[0]
                else:
                    need.append(t)
            done += len(same_size) - len(need)
            if need:
                if known:
                    # Something to compare against already: hash everything new.
                    must_full = need
                else:
                    # Cheap pre-filter: only files whose first/last 256 KB match another file.
                    quick: dict[bytes, list[Track]] = {}
                    for t in need:
                        try:
                            quick.setdefault(_quick_hash(t.path, t.size), []).append(t)
                        except OSError:
                            pass
                    must_full = [t for g in quick.values() if len(g) > 1 for t in g]
                    done += len(need) - len(must_full)
                for t in must_full:
                    if cancel.is_set():
                        break
                    try:
                        digest = _full_hash(t.path, cancel)
                    except OSError:
                        digest = None
                    if digest:
                        known[t.id] = digest
                        updates.append((digest, t.size, t.mtime, t.id))
                        hashed += 1
                    done += 1
                    tick()
            tick()
            for t in same_size:
                if t.id in known:
                    t.file_hash = known[t.id]
                    groups.setdefault(known[t.id], []).append(t)
        if updates:
            with self.db.transaction() as c:
                c.executemany("UPDATE tracks SET file_hash=?, hash_size=?, hash_mtime=? WHERE id=?", updates)
        out = [DuplicateGroup("exact", k, sorted(v, key=lambda t: t.path.lower()))
               for k, v in groups.items() if len(v) > 1]
        out.sort(key=lambda g: (-g.reclaimable, g.tracks[0].display_title.lower()))
        return out, hashed

    def find_similar(self, tracks: list[Track], tolerance: float = 3.0,
                     exclude_ids: set[int] | None = None) -> list[DuplicateGroup]:
        exclude_ids = exclude_ids or set()
        buckets: dict[tuple[str, str], list[Track]] = {}
        for t in tracks:
            artist = normalize_artist(t.artist or t.album_artist)
            title = normalize_title(t.title)
            if not artist or not title:
                continue
            buckets.setdefault((artist, title), []).append(t)
        groups: list[DuplicateGroup] = []
        for (artist, title), items in buckets.items():
            if len(items) < 2:
                continue
            items.sort(key=lambda t: t.duration or 0)
            cluster = [items[0]]
            for t in items[1:]:
                prev = cluster[-1]
                if (t.duration or 0) > 0 and (prev.duration or 0) > 0 and t.duration - prev.duration > tolerance:
                    self._emit_cluster(groups, cluster, artist, title, exclude_ids)
                    cluster = [t]
                else:
                    cluster.append(t)
            self._emit_cluster(groups, cluster, artist, title, exclude_ids)
        groups.sort(key=lambda g: (g.tracks[0].display_artist.lower(), g.tracks[0].display_title.lower()))
        return groups

    @staticmethod
    def _emit_cluster(groups, cluster, artist, title, exclude_ids) -> None:
        if len(cluster) < 2:
            return
        # Skip clusters that are entirely byte-identical copies (already in "exact").
        hashes = {t.file_hash for t in cluster}
        if all(t.id in exclude_ids for t in cluster) and len(hashes) == 1:
            return
        groups.append(DuplicateGroup("similar", f"{artist} - {title}",
                                     sorted(cluster, key=lambda t: t.quality_score, reverse=True)))
