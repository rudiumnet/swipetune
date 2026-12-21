import os
import shutil
import time

import pytest

from conftest import scan, write_wav
from swipetune.music.library_manager import LibraryFilter
from swipetune.music.metadata import extract_metadata


def test_metadata_from_tags_and_artwork(music, data_dir):
    md = extract_metadata(str(music / "Alpha" / "First" / "01 Sunrise.wav"))
    assert (md.title, md.artist, md.album) == ("Sunrise", "Alpha", "First")
    assert md.duration == pytest.approx(2.0, abs=0.05)
    assert md.artwork and md.lossless and md.error is None


def test_metadata_filename_fallback(music):
    md = extract_metadata(str(music / "Gamma - Untagged Song.wav"))
    assert md.artist == "Gamma" and md.title == "Untagged Song"


def test_metadata_corrupted_file_never_raises(music):
    md = extract_metadata(str(music / "broken.mp3"))
    assert md.error


def test_every_supported_format(all_formats, data_dir):
    exts = set()
    for dirpath, _dirs, files in os.walk(all_formats):
        for name in files:
            path = os.path.join(dirpath, name)
            ext = os.path.splitext(name)[1]
            if "Downloads" in dirpath:
                continue
            md = extract_metadata(path)
            exts.add(ext)
            assert md.duration > 5, path
            assert md.title and md.artist, path
            if ext != ".aac":
                assert md.album, path
    assert {".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff"} <= exts


def test_scan_finds_audio_only_and_reads_tags(ctx_parts, music):
    p = ctx_parts
    p.library.add_directory(str(music))
    r = scan(p)
    assert r.discovered == 6 and r.added == 6
    assert len(r.errors) == 1  # broken.mp3 is listed with an error, not dropped
    tracks = {t.filename: t for t in p.library.query(LibraryFilter())}
    assert "notes.txt" not in tracks
    t = tracks["01 Sunrise.wav"]
    assert t.title == "Sunrise" and t.artwork_key and t.status == "pending"


def test_rescan_skips_unchanged_and_detects_changes(ctx_parts, music):
    p = ctx_parts
    p.library.add_directory(str(music))
    scan(p)
    r = scan(p)
    assert r.unchanged == 6 and not r.changed

    # changed file -> re-read
    target = music / "Beta" / "Second" / "01 Rain.wav"
    write_wav(target, 4.0, 300, "Rain (new)", "Beta", "Second")
    os.utime(target, (time.time() + 5, time.time() + 5))
    r = scan(p)
    assert r.updated == 1
    assert any(t.title == "Rain (new)" for t in p.library.query(LibraryFilter()))

    # deleted file -> missing (status kept), comes back -> reappeared
    rain = next(t for t in p.library.query(LibraryFilter()) if t.filename == "01 Rain.wav")
    p.decisions.set_status([rain.id], "keep", "library")
    backup = music.parent / "rain.bak"
    shutil.move(target, backup)
    r = scan(p)
    assert r.missing == 1
    assert p.library.track(rain.id).missing
    shutil.move(backup, target)
    r = scan(p)
    assert r.reappeared == 1
    t = p.library.track(rain.id)
    assert not t.missing and t.status == "keep"


def test_moved_and_renamed_files_keep_their_status(ctx_parts, music):
    p = ctx_parts
    p.library.add_directory(str(music))
    scan(p)
    tracks = {t.filename: t for t in p.library.query(LibraryFilter())}
    sunset = tracks["02 Sunset.wav"]
    rain = tracks["01 Rain.wav"]
    p.decisions.set_status([sunset.id], "keep", "library")
    p.decisions.set_status([rain.id], "skip", "library")
    # pure move (same name, other folder)
    (music / "Moved").mkdir()
    shutil.move(music / "Alpha" / "First" / "02 Sunset.wav", music / "Moved" / "02 Sunset.wav")
    # move + rename (matched by tags, size and duration)
    shutil.move(music / "Beta" / "Second" / "01 Rain.wav", music / "Moved" / "renamed rain.wav")
    r = scan(p)
    assert r.moved == 2 and r.missing == 0 and r.added == 0
    assert p.library.track(sunset.id).path.endswith(os.path.join("Moved", "02 Sunset.wav"))
    assert p.library.track(sunset.id).status == "keep"
    assert p.library.track(rain.id).filename == "renamed rain.wav"
    assert p.library.track(rain.id).status == "skip"


def test_cancelled_scan_does_not_mark_files_missing(ctx_parts, music):
    import threading

    p = ctx_parts
    p.library.add_directory(str(music))
    scan(p)
    from swipetune.audio.format_support import SUPPORTED_FORMATS
    from swipetune.music.scanner import ScanOptions

    cancel = threading.Event()
    cancel.set()
    r = p.scanner.scan(p.library.directories(), ScanOptions(set(SUPPORTED_FORMATS)), cancel=cancel)
    assert r.cancelled and r.missing == 0
    assert p.library.counts()["missing"] == 0


def test_hidden_and_excluded_folders(ctx_parts, music):
    p = ctx_parts
    write_wav(music / ".hidden" / "secret.wav", 1.0)
    write_wav(music / "Podcasts" / "episode.wav", 1.0)
    p.library.add_directory(str(music))
    r = scan(p, excluded=[str(music / "Podcasts")])
    names = {t.filename for t in p.library.query(LibraryFilter())}
    assert "secret.wav" not in names and "episode.wav" not in names
    assert r.discovered == 6


def test_overlapping_folders(ctx_parts, music):
    p = ctx_parts
    child = p.library.add_directory(str(music / "Alpha"))
    assert child.directory and not child.message
    scan(p)
    parent = p.library.add_directory(str(music))
    assert parent.merged == 1
    assert len(p.library.directories()) == 1
    again = p.library.add_directory(str(music / "Beta"))
    assert "already included" in again.message
    r = scan(p)
    assert r.added == 4 and r.missing == 0  # Alpha's two songs were kept, not re-added


def test_search_filters(ctx_parts, music):
    p = ctx_parts
    p.library.add_directory(str(music))
    scan(p)
    assert {t.title for t in p.library.query(LibraryFilter(search="sun"))} == {"Sunrise", "Sunset"}
    assert {t.title for t in p.library.query(LibraryFilter(search="beta", field="artist"))} == {"Rain"}
    assert p.library.query(LibraryFilter(search="beta", field="title")) == []
    assert len(p.library.query(LibraryFilter(fmt=".mp3"))) == 1
