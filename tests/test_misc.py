import random
import shutil

from conftest import scan, write_wav
from swipetune.audio.preview_manager import PreviewManager
from swipetune.music.duplicate_detector import DuplicateDetector, normalize_artist, normalize_title


def test_normalize_titles():
    assert normalize_title("Satellite Coastline (Remastered 2011)") == "satellite coastline"
    assert normalize_title("Song - 2009 Remaster") == "song"
    assert normalize_title("01. Hello (feat. Someone)") == "hello"
    assert normalize_title("Café del Mar [Official Video]") == "cafe del mar"
    assert normalize_title("Song (Live)") == "song live"  # live versions are not merged
    assert normalize_artist("The Beatles") == "beatles"


def test_duplicates(ctx_parts, music, data_dir):
    p = ctx_parts
    # same song as Sunrise, different encoding/size, similar length
    write_wav(music / "Other" / "sunrise again.wav", 2.4, 300, "Sunrise (Remastered)", "Alpha", "Best Of")
    p.library.add_directory(str(music))
    scan(p)
    res = DuplicateDetector(p.db).find(duration_tolerance=3)
    assert len(res.exact) == 1
    assert {t.filename for t in res.exact[0].tracks} == {"01 Sunrise.wav", "copy of sunrise.wav"}
    names = [{t.filename for t in g.tracks} for g in res.similar]
    assert any("sunrise again.wav" in n for n in names)
    # hashes are cached for the next run
    assert p.db.scalar("SELECT COUNT(*) FROM tracks WHERE file_hash IS NOT NULL") >= 2
    # nothing was changed on disk or in statuses
    assert p.db.scalar("SELECT COUNT(*) FROM tracks WHERE status != 'pending'") == 0


def test_preview_windows():
    rng = random.Random(1)
    assert PreviewManager.compute_window(200_000, 30, "beginning") == (0, 30_000)
    assert PreviewManager.compute_window(200_000, 0, "random") == (0, None)
    s, e = PreviewManager.compute_window(200_000, 30, "random", rng)
    assert 0 <= s <= 170_000 and e - s == 30_000
    s, e = PreviewManager.compute_window(200_000, 30, "highlight")
    assert s == 66_000 and e == 96_000
    # short songs play in full
    assert PreviewManager.compute_window(20_000, 30, "random") == (0, None)
    # unknown length: preview from the start
    assert PreviewManager.compute_window(0, 15, "random") == (0, 15_000)


def test_settings_persist(db, qapp):
    from swipetune.core.settings import SettingsManager

    s = SettingsManager(db)
    assert s.get("playback.preview_duration") == 30
    s.set("playback.preview_duration", 45)
    s.set_shortcut("keep", "K")
    s2 = SettingsManager(db)
    assert s2.get("playback.preview_duration") == 45
    assert s2.shortcut("keep") == "K" and s2.shortcut("delete") == "Left"
    s2.set_shortcut("keep", "Right")
    assert "keep" not in s2.get("shortcuts")


def test_remove_directory_keeps_files(ctx_parts, music):
    p = ctx_parts
    p.library.add_directory(str(music))
    scan(p)
    d = p.library.directories()[0]
    n = p.library.remove_directory(d.id)
    assert n == 6 and p.library.counts()["total"] == 0
    assert (music / "Alpha" / "First" / "01 Sunrise.wav").exists()


def test_paths_is_within(tmp_path):
    from swipetune.core.paths import is_within

    root = tmp_path / "Music"
    (root / "a").mkdir(parents=True)
    assert is_within(root / "a" / "x.mp3", root)
    assert not is_within(tmp_path / "Musicians" / "x.mp3", root)  # prefix trick
    assert not is_within(root / ".." / "x.mp3", root)
    assert not is_within(root, root)
    assert is_within(root, root, allow_equal=True)
