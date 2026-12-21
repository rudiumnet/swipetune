"""Shared fixtures. Tests run headless (QT_QPA_PLATFORM=offscreen)."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")

from tools.make_test_library import png_bytes  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def data_dir(tmp_path, qapp):
    from swipetune.core import paths

    d = tmp_path / "appdata"
    paths.set_data_dir(d)
    yield d
    paths.set_data_dir(None)


@pytest.fixture()
def db(data_dir):
    from swipetune.core import paths
    from swipetune.core.database import Database

    database = Database(paths.database_path())
    yield database
    database.close_all()


def write_wav(path: Path, seconds: float = 2.0, freq: int = 440, title: str | None = None,
              artist: str | None = None, album: str | None = None, art: bytes | None = None) -> Path:
    """A small tagged WAV file, made without ffmpeg."""
    import math

    path.parent.mkdir(parents=True, exist_ok=True)
    rate = 8000
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / rate)))
                               for i in range(frames)))
    if title or artist or album or art:
        from mutagen.id3 import APIC, TALB, TIT2, TPE1
        from mutagen.wave import WAVE

        f = WAVE(str(path))
        f.add_tags()
        if title:
            f.tags.add(TIT2(encoding=3, text=title))
        if artist:
            f.tags.add(TPE1(encoding=3, text=artist))
        if album:
            f.tags.add(TALB(encoding=3, text=album))
        if art:
            f.tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Cover", data=art))
        f.save()
    return path


@pytest.fixture()
def music(tmp_path) -> Path:
    """A tiny WAV library with tags, artwork, a duplicate and a broken file."""
    root = tmp_path / "Music"
    art = png_bytes(64, 64, 1)
    write_wav(root / "Alpha" / "First" / "01 Sunrise.wav", 2.0, 440, "Sunrise", "Alpha", "First", art)
    write_wav(root / "Alpha" / "First" / "02 Sunset.wav", 3.0, 550, "Sunset", "Alpha", "First", art)
    write_wav(root / "Beta" / "Second" / "01 Rain.wav", 2.5, 660, "Rain", "Beta", "Second")
    write_wav(root / "Gamma - Untagged Song.wav", 1.5, 770)
    shutil.copy2(root / "Alpha" / "First" / "01 Sunrise.wav", root / "copy of sunrise.wav")
    (root / "broken.mp3").write_bytes(os.urandom(2048))
    (root / "notes.txt").write_text("not music")
    return root


@pytest.fixture(scope="session")
def all_formats(tmp_path_factory):
    """One file per supported format (needs ffmpeg; skipped otherwise)."""
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg not available")
    out = tmp_path_factory.mktemp("formats")
    subprocess.run([sys.executable, str(ROOT / "tools" / "make_test_library.py"), str(out), "--songs", "9",
                    "--seconds", "12"], check=True, capture_output=True)
    return out


@pytest.fixture()
def ctx_parts(db):
    """Plain-Python managers wired together like AppContext does."""
    from swipetune.core.session import SessionManager
    from swipetune.files.deletion_queue import DeletionQueueManager
    from swipetune.files.file_operations import FileOperations
    from swipetune.files.quarantine import QuarantineManager
    from swipetune.music.library_manager import LibraryManager
    from swipetune.music.scanner import LibraryScanner
    from swipetune.review.decision_manager import DecisionManager
    from swipetune.review.review_manager import ReviewManager
    from swipetune.review.undo_manager import UndoManager

    class Parts:
        pass

    p = Parts()
    p.db = db
    p.library = LibraryManager(db)
    p.scanner = LibraryScanner(db)
    p.decisions = DecisionManager(db)
    p.undo = UndoManager(db)
    p.sessions = SessionManager(db)
    p.review = ReviewManager(db, p.decisions, p.undo, p.sessions, p.library)
    p.fileops = FileOperations(p.library.directory_roots)
    p.qdir = {"path": ""}
    p.quarantine = QuarantineManager(db, p.fileops, lambda: p.qdir["path"])
    p.deletion = DeletionQueueManager(db, p.decisions, p.fileops, p.quarantine, p.library)
    return p


def scan(parts, **kw):
    from swipetune.audio.format_support import SUPPORTED_FORMATS
    from swipetune.music.scanner import ScanOptions

    opts = ScanOptions(set(SUPPORTED_FORMATS), **kw)
    return parts.scanner.scan(parts.library.directories(), opts)
