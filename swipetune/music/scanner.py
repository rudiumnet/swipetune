"""Incremental music folder scanner.

The scan runs in three phases:

1. **Discover** - walk the selected folders and list supported audio files
   (size + modification time only; no file contents are read).
2. **Read** - for new or changed files, read tags/artwork with Mutagen.
   Files whose size and mtime are unchanged since the last scan are skipped.
3. **Reconcile** - files that disappeared are matched against new files to
   detect moves/renames (keeping their review status). Anything still
   unaccounted for is flagged as *missing* (never deleted from the database
   automatically, so its review status survives e.g. an unplugged drive).

This module has no Qt UI dependencies so it can be tested directly.
"""

from __future__ import annotations

import logging
import os
import stat
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Iterator

from ..core.database import Database
from ..core.paths import is_within, normalize_path, path_key
from ..core.utils import fold
from .artwork import FolderArtworkFinder, store_artwork
from .metadata import extract_metadata
from .models import LibraryDirectory, TrackMetadata

log = logging.getLogger(__name__)

SYSTEM_DIR_NAMES = {
    "$recycle.bin", "system volume information", "recycler", "$windows.~bt", "$windows.~ws",
    ".trash", ".trashes", ".spotlight-v100", ".fseventsd", "__macosx",
}
BATCH_SIZE = 100
RESET_DELETE_SQL = "CASE WHEN status='delete' THEN 'pending' ELSE status END"
FILE_ATTRIBUTE_HIDDEN = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 2)
FILE_ATTRIBUTE_SYSTEM = getattr(stat, "FILE_ATTRIBUTE_SYSTEM", 4)


@dataclass
class ScanOptions:
    extensions: set[str]
    ignore_hidden: bool = True
    excluded: list[str] = field(default_factory=list)
    folder_artwork: bool = True
    force: bool = False
    skip_dirs: list[str] = field(default_factory=list)  # e.g. the quarantine folder


@dataclass
class ScanProgress:
    phase: str
    current_dir: str = ""
    discovered: int = 0
    processed: int = 0
    total: int = 0


@dataclass
class ScanResult:
    discovered: int = 0
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    moved: int = 0
    missing: int = 0
    reappeared: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)
    unreadable_roots: list[str] = field(default_factory=list)
    cancelled: bool = False
    seconds: float = 0.0

    @property
    def changed(self) -> bool:
        return bool(self.added or self.updated or self.moved or self.missing or self.reappeared)


@dataclass(slots=True)
class _Existing:
    id: int
    path_key: str
    size: int
    mtime: float
    missing: bool
    directory_id: int | None
    filename: str
    duration: float
    title_key: str
    artist_key: str


ProgressFn = Callable[[ScanProgress], None]


def _is_hidden(entry: os.DirEntry) -> bool:
    if entry.name.startswith("."):
        return True
    if sys.platform == "win32":
        try:
            attrs = entry.stat(follow_symlinks=False).st_file_attributes
            return bool(attrs & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))
        except (OSError, AttributeError):
            return False
    return False


class LibraryScanner:
    def __init__(self, db: Database):
        self.db = db

    # -- discovery -----------------------------------------------------
    def _walk(self, root: str, recursive: bool, opts: ScanOptions, cancel: threading.Event,
              on_dir: Callable[[str], None], seen: set[str] | None = None) -> Iterator[tuple[str, int, float]]:
        # Internal folders (quarantine, app data) are skipped unless they contain the root itself.
        internal = [p for p in opts.skip_dirs if p and not is_within(root, p, allow_equal=True)]
        excluded = [path_key(p) for p in list(opts.excluded) + internal if p]
        stack = [root]
        seen = seen if seen is not None else set()
        while stack:
            if cancel.is_set():
                return
            current = stack.pop()
            try:
                real = os.path.normcase(os.path.realpath(current))
            except OSError:
                continue
            if real in seen:
                continue
            seen.add(real)
            on_dir(current)
            try:
                with os.scandir(current) as it:
                    entries = list(it)
            except OSError as exc:
                log.info("Cannot read folder %s: %s", current, exc)
                continue
            subdirs: list[str] = []
            for e in entries:
                try:
                    if e.is_dir(follow_symlinks=False):
                        if not recursive:
                            continue
                        if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
                            continue
                        if e.name.lower() in SYSTEM_DIR_NAMES:
                            continue
                        if opts.ignore_hidden and _is_hidden(e):
                            continue
                        k = path_key(e.path)
                        if any(k == x or k.startswith(x.rstrip(os.sep) + os.sep) for x in excluded):
                            continue
                        subdirs.append(e.path)
                    elif e.is_file(follow_symlinks=False):
                        ext = os.path.splitext(e.name)[1].lower()
                        if ext not in opts.extensions:
                            continue
                        if opts.ignore_hidden and _is_hidden(e):
                            continue
                        st = e.stat(follow_symlinks=False)
                        if st.st_size <= 0:
                            continue
                        yield e.path, st.st_size, st.st_mtime
                except OSError:
                    continue
            stack.extend(sorted(subdirs, key=str.lower, reverse=True))

    # -- main entry point ----------------------------------------------
    def scan(self, directories: list[LibraryDirectory], opts: ScanOptions,
             progress: ProgressFn | None = None, cancel: threading.Event | None = None) -> ScanResult:
        cancel = cancel or threading.Event()
        started = time.time()
        result = ScanResult()
        prog = ScanProgress(phase="discover")
        last_emit = [0.0]

        def emit(force: bool = False):
            if progress is None:
                return
            now = time.monotonic()
            if force or now - last_emit[0] > 0.05:
                last_emit[0] = now
                progress(ScanProgress(**prog.__dict__))

        # Phase 1: discovery ------------------------------------------------
        found: list[tuple[str, int, float, int]] = []
        discovery_complete = True
        visited_dirs: set[str] = set()  # shared: the same physical folder is never walked twice
        for d in directories:
            if cancel.is_set():
                discovery_complete = False
                break
            if not os.path.isdir(d.path):
                result.unreadable_roots.append(d.path)
                log.warning("Library folder not available: %s", d.path)
                continue

            def on_dir(path: str):
                prog.current_dir = path
                emit()

            for path, size, mtime in self._walk(d.path, d.include_subdirs, opts, cancel, on_dir, visited_dirs):
                found.append((normalize_path(path), size, mtime, d.id))
                prog.discovered = len(found)
                emit()
            if cancel.is_set():
                discovery_complete = False
        result.discovered = len(found)
        emit(force=True)

        # Phase 2: compare with the database --------------------------------
        existing: dict[str, _Existing] = {}
        for r in self.db.query(
            "SELECT id, path_key, size, mtime, missing, directory_id, filename, duration, "
            "COALESCE(title,'') AS title, COALESCE(artist,'') AS artist FROM tracks"
        ):
            existing[r["path_key"]] = _Existing(
                r["id"], r["path_key"], r["size"], r["mtime"], bool(r["missing"]), r["directory_id"],
                r["filename"], r["duration"] or 0.0, fold(r["title"]), fold(r["artist"]),
            )

        scanned_dir_ids = {d.id for d in directories if d.path not in result.unreadable_roots}
        found_keys: set[str] = set()
        to_read: list[tuple[str, int, float, int, _Existing | None]] = []
        reappeared_ids: list[int] = []
        redirect: list[tuple[int, int]] = []  # (track id, new directory id)

        for path, size, mtime, dir_id in found:
            key = path_key(path)
            if key in found_keys:
                continue
            found_keys.add(key)
            ex = existing.get(key)
            if ex is None:
                to_read.append((path, size, mtime, dir_id, None))
                continue
            if ex.directory_id != dir_id:
                redirect.append((ex.id, dir_id))
            if not opts.force and ex.size == size and abs(ex.mtime - mtime) < 0.001:
                result.unchanged += 1
                if ex.missing:
                    reappeared_ids.append(ex.id)
            else:
                to_read.append((path, size, mtime, dir_id, ex))

        # Tracks that used to be in the scanned folders but were not found.
        vanished = [
            ex for k, ex in existing.items()
            if ex.directory_id in scanned_dir_ids and k not in found_keys
        ] if discovery_complete else []
        by_name: dict[tuple[int, str], list[_Existing]] = {}
        by_size: dict[int, list[_Existing]] = {}
        for ex in vanished:
            by_name.setdefault((ex.size, ex.filename.lower()), []).append(ex)
            by_size.setdefault(ex.size, []).append(ex)

        claimed: set[int] = set()

        def claim(ex: _Existing):
            claimed.add(ex.id)
            for lst in (by_name.get((ex.size, ex.filename.lower())), by_size.get(ex.size)):
                if lst:
                    for i, item in enumerate(lst):
                        if item is ex:
                            del lst[i]
                            break

        with self.db.transaction() as c:
            now = time.time()
            if reappeared_ids:
                c.executemany("UPDATE tracks SET missing=0, updated_at=? WHERE id=?",
                              [(now, i) for i in reappeared_ids])
                result.reappeared += len(reappeared_ids)
            if redirect:
                c.executemany("UPDATE tracks SET directory_id=? WHERE id=?",
                              [(d, i) for i, d in redirect])

        # Phase 3: read metadata (moves by same size + filename are cheap) --
        prog.phase = "read"
        prog.total = len(to_read)
        prog.processed = 0
        emit(force=True)
        art_finder = FolderArtworkFinder() if opts.folder_artwork else None

        batch: list[tuple] = []
        for path, size, mtime, dir_id, ex in to_read:
            if cancel.is_set():
                break
            prog.current_dir = os.path.dirname(path)
            filename = os.path.basename(path)
            if ex is None:
                cands = by_name.get((size, filename.lower()))
                if cands:
                    moved = cands[0]
                    claim(moved)
                    batch.append(("move", moved.id, path, size, mtime, dir_id, None))
                    result.moved += 1
                    prog.processed += 1
                    emit()
                    if len(batch) >= BATCH_SIZE:
                        self._flush(batch)
                    continue
            md = extract_metadata(path, want_art=True)
            art_key = store_artwork(md.artwork) if md.artwork else None
            if art_key is None and art_finder is not None:
                art_key = art_finder.key_for_folder(os.path.dirname(path))
            md.artwork = None
            if md.error:
                result.errors.append((path, md.error))
            if ex is not None:
                batch.append(("update", ex.id, path, size, mtime, dir_id, (md, art_key)))
                result.updated += 1
            else:
                moved = self._match_renamed(by_size.get(size, []), md)
                if moved is not None:
                    claim(moved)
                    batch.append(("move_update", moved.id, path, size, mtime, dir_id, (md, art_key)))
                    result.moved += 1
                else:
                    batch.append(("insert", None, path, size, mtime, dir_id, (md, art_key)))
                    result.added += 1
            prog.processed += 1
            emit()
            if len(batch) >= BATCH_SIZE:
                self._flush(batch)
        self._flush(batch)
        result.cancelled = cancel.is_set()

        # Phase 4: flag vanished files as missing ---------------------------
        prog.phase = "finalize"
        emit(force=True)
        newly_missing = [ex.id for ex in vanished if not ex.missing and ex.id not in claimed]
        with self.db.transaction() as c:
            now = time.time()
            if newly_missing and not result.cancelled:
                c.executemany("UPDATE tracks SET missing=1, updated_at=? WHERE id=?",
                              [(now, i) for i in newly_missing])
                result.missing = len(newly_missing)
            if discovery_complete and not result.cancelled:
                c.executemany("UPDATE directories SET last_scanned_at=? WHERE id=?",
                              [(now, i) for i in scanned_dir_ids])
        result.seconds = time.time() - started
        log.info(
            "Scan finished in %.1fs: %d found, %d added, %d updated, %d moved, %d missing, %d errors%s",
            result.seconds, result.discovered, result.added, result.updated, result.moved,
            result.missing, len(result.errors), " (cancelled)" if result.cancelled else "",
        )
        return result

    @staticmethod
    def _match_renamed(candidates: list[_Existing], md: TrackMetadata) -> _Existing | None:
        title, artist = fold(md.title), fold(md.artist)
        if not title:
            return None
        for ex in candidates:
            if ex.title_key == title and ex.artist_key == artist and abs(ex.duration - md.duration) < 1.0:
                return ex
        return None

    def _flush(self, batch: list[tuple]) -> None:
        if not batch:
            return
        now = time.time()
        with self.db.transaction() as c:
            for kind, track_id, path, size, mtime, dir_id, payload in batch:
                filename = os.path.basename(path)
                folder = os.path.dirname(path)
                ext = os.path.splitext(filename)[1].lower()
                key = path_key(path)
                if kind in ("move", "move_update"):
                    # A song marked for deletion that the user moved elsewhere goes back to
                    # Pending: moving it may have been a deliberate rescue.
                    c.execute(f"UPDATE tracks SET status={RESET_DELETE_SQL} WHERE id=?", (track_id,))
                if kind == "move":
                    c.execute(
                        "UPDATE tracks SET path=?, path_key=?, filename=?, folder=?, ext=?, size=?, mtime=?, "
                        "directory_id=?, missing=0, updated_at=? WHERE id=?",
                        (path, key, filename, folder, ext, size, mtime, dir_id, now, track_id),
                    )
                    continue
                md, art_key = payload
                search = fold(" ".join(filter(None, [md.title, md.artist, md.album, md.album_artist, filename])))
                values = (
                    path, key, filename, folder, ext, size, mtime, md.title, md.artist, md.album,
                    md.album_artist, md.genre, md.year, md.track_no, md.disc_no, md.duration, md.bitrate,
                    md.sample_rate, md.channels, md.bits_per_sample, md.codec, int(md.lossless), art_key,
                    md.error, search, dir_id,
                )
                if kind in ("update", "move_update"):
                    c.execute(
                        "UPDATE tracks SET path=?, path_key=?, filename=?, folder=?, ext=?, size=?, mtime=?, "
                        "title=?, artist=?, album=?, album_artist=?, genre=?, year=?, track_no=?, disc_no=?, "
                        "duration=?, bitrate=?, sample_rate=?, channels=?, bits_per_sample=?, codec=?, "
                        "lossless=?, artwork_key=?, metadata_error=?, search_text=?, directory_id=?, "
                        "missing=0, play_error=NULL, file_hash=NULL, updated_at=? WHERE id=?",
                        values + (now, track_id),
                    )
                else:
                    c.execute(
                        "INSERT INTO tracks(path, path_key, filename, folder, ext, size, mtime, title, artist, "
                        "album, album_artist, genre, year, track_no, disc_no, duration, bitrate, sample_rate, "
                        "channels, bits_per_sample, codec, lossless, artwork_key, metadata_error, search_text, "
                        "directory_id, status, added_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'pending',?,?) "
                        "ON CONFLICT(path_key) DO UPDATE SET size=excluded.size, mtime=excluded.mtime, "
                        "missing=0, updated_at=excluded.updated_at",
                        values + (now, now),
                    )
        batch.clear()
