"""Deletion queue, quarantine and the file-safety guarantees."""

import os
import shutil
import sys

import pytest

from conftest import scan, write_wav
from swipetune.core.statistics import StatisticsManager
from swipetune.files.file_operations import FileSafetyError
from swipetune.music.library_manager import LibraryFilter


@pytest.fixture()
def fake_trash(tmp_path, monkeypatch):
    """Replace the recycle call so tests never touch the real Recycle Bin."""
    from swipetune.files import recycle_bin

    bin_dir = tmp_path / "RecycleBin"
    bin_dir.mkdir()

    def fake(path):
        shutil.move(path, bin_dir / os.path.basename(path))

    monkeypatch.setattr(recycle_bin, "recycle", fake)
    return bin_dir


def _queued(p, music, n=2):
    p.library.add_directory(str(music))
    scan(p)
    tracks = [t for t in p.library.query(LibraryFilter()) if not t.metadata_error][:n]
    p.deletion.add([t.id for t in tracks])
    return tracks


def test_delete_decision_never_touches_files(ctx_parts, music):
    p = ctx_parts
    tracks = _queued(p, music, 3)
    assert all(os.path.exists(t.path) for t in tracks)
    assert p.deletion.summary() == (3, sum(t.size for t in tracks))


def test_recycle_bin(ctx_parts, music, fake_trash):
    p = ctx_parts
    tracks = _queued(p, music)
    rep = p.deletion.execute([t.id for t in tracks], "recycle")
    assert len(rep.succeeded) == 2 and not rep.failed
    assert rep.bytes_freed == sum(t.size for t in tracks)
    assert sorted(os.listdir(fake_trash)) == sorted(t.filename for t in tracks)
    assert p.deletion.summary() == (0, 0)
    assert all(p.library.track(t.id) is None for t in tracks)
    assert len(p.deletion.history()) == 2


def test_quarantine_and_restore(ctx_parts, music, tmp_path):
    p = ctx_parts
    p.qdir["path"] = str(tmp_path / "Q")
    tracks = _queued(p, music)
    rep = p.deletion.execute([t.id for t in tracks], "quarantine", preserve_structure=True)
    assert len(rep.succeeded) == 2
    items = p.quarantine.items()
    assert len(items) == 2
    for it in items:
        assert os.path.isfile(it.quarantine_path) and not os.path.exists(it.original_path)
        rel = os.path.relpath(it.quarantine_path, tmp_path / "Q")
        assert rel.startswith("Music" + os.sep)  # mirrors the library structure
    restored = p.quarantine.restore(items[0])
    assert os.path.isfile(restored) and restored == items[0].original_path
    p.quarantine.purge(items[1])
    assert not os.path.exists(items[1].quarantine_path)
    assert p.quarantine.items() == []


def test_quarantine_folder_inside_music_is_refused(ctx_parts, music):
    p = ctx_parts
    p.qdir["path"] = str(music / "Quarantine")
    tracks = _queued(p, music, 1)
    with pytest.raises(FileSafetyError):
        p.deletion.execute([t.id for t in tracks], "quarantine")
    assert os.path.exists(tracks[0].path)


def test_permanent_delete(ctx_parts, music):
    p = ctx_parts
    tracks = _queued(p, music)
    rep = p.deletion.execute([t.id for t in tracks], "permanent")
    assert len(rep.succeeded) == 2
    assert not any(os.path.exists(t.path) for t in tracks)
    assert StatisticsManager(p.db).overall().freed == rep.bytes_freed


def test_only_queued_tracks_are_processed(ctx_parts, music):
    p = ctx_parts
    tracks = _queued(p, music)
    p.deletion.keep_instead([tracks[0].id])
    rep = p.deletion.execute([t.id for t in tracks], "permanent")
    assert [t.id for t in rep.succeeded] == [tracks[1].id]
    assert rep.failed[0][1] == "No longer marked for deletion"
    assert os.path.exists(tracks[0].path)


def test_files_outside_music_folders_are_refused(ctx_parts, music, tmp_path):
    p = ctx_parts
    tracks = _queued(p, music, 1)
    outside = write_wav(tmp_path / "elsewhere" / "important.wav", 1.0)
    # Point a queued track at a file outside the library (e.g. a tampered database).
    p.db.execute("UPDATE tracks SET path=?, size=? WHERE id=?", (str(outside), outside.stat().st_size, tracks[0].id))
    rep = p.deletion.execute([tracks[0].id], "permanent")
    assert not rep.succeeded and "outside" in rep.failed[0][1]
    assert outside.exists()


def test_changed_file_is_refused(ctx_parts, music):
    p = ctx_parts
    tracks = _queued(p, music, 1)
    with open(tracks[0].path, "ab") as fh:
        fh.write(b"\0" * 100)
    rep = p.deletion.execute([tracks[0].id], "permanent")
    assert not rep.succeeded and "changed" in rep.failed[0][1]
    assert os.path.exists(tracks[0].path)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need admin rights on Windows")
def test_links_are_refused(ctx_parts, music, tmp_path):
    p = ctx_parts
    target = write_wav(tmp_path / "outside.wav", 1.0)
    os.symlink(target, music / "link.wav")
    p.library.add_directory(str(music))
    scan(p)
    # The scanner doesn't follow links, so the link is not even in the library...
    assert "link.wav" not in {t.filename for t in p.library.query(LibraryFilter())}
    # ...and the low-level check refuses it anyway.
    with pytest.raises(FileSafetyError):
        p.fileops.check_target(str(music / "link.wav"))
    assert target.exists()


def test_missing_file_stays_in_queue(ctx_parts, music):
    p = ctx_parts
    tracks = _queued(p, music, 1)
    os.remove(tracks[0].path)
    rep = p.deletion.execute([tracks[0].id], "recycle")
    assert not rep.succeeded and "no longer exists" in rep.failed[0][1]
    assert p.library.track(tracks[0].id).status == "delete"


def test_cancel_stops_processing(ctx_parts, music):
    import threading

    p = ctx_parts
    tracks = _queued(p, music, 3)
    cancel = threading.Event()
    calls = []

    def progress(pr):
        calls.append(pr)
        if pr.done == 1:
            cancel.set()

    rep = p.deletion.execute([t.id for t in tracks], "permanent", progress=progress, cancel=cancel)
    assert rep.cancelled and len(rep.succeeded) == 1 and rep.not_processed == 2
    assert sum(os.path.exists(t.path) for t in tracks) == 2


def test_session_counts_survive_deletion(ctx_parts, music):
    p = ctx_parts
    p.library.add_directory(str(music))
    scan(p)
    p.review.start_session("pending")
    d = p.review.decide("delete")
    p.deletion.execute([d.track.id], "permanent")
    assert p.review.session_counts()["delete"] == 1


# -- regression tests for the file-safety audit ---------------------------------------

@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need admin rights on Windows")
def test_same_folder_through_an_alias_is_not_added_twice(ctx_parts, music, tmp_path):
    p = ctx_parts
    alias = tmp_path / "MusicAlias"
    os.symlink(music, alias, target_is_directory=True)
    assert p.library.add_directory(str(music)).message == ""
    res = p.library.add_directory(str(alias))
    assert "already in your library" in res.message
    assert len(p.library.directories()) == 1


def test_same_physical_file_is_never_deleted_as_a_duplicate(ctx_parts, music, tmp_path):
    p = ctx_parts
    other = tmp_path / "Other"
    other.mkdir()
    src = music / "Alpha" / "First" / "01 Sunrise.wav"
    os.link(src, other / "01 Sunrise.wav")  # hard link: one file, two names
    p.library.add_directory(str(music))
    p.library.add_directory(str(other))
    scan(p)
    twin = next(t for t in p.library.query(LibraryFilter()) if t.path == str(other / "01 Sunrise.wav"))
    p.deletion.add([twin.id])
    rep = p.deletion.execute([twin.id], "permanent")
    assert not rep.succeeded and "also in your library" in rep.failed[0][1]
    assert src.exists() and (other / "01 Sunrise.wav").exists()


def test_quarantine_folder_containing_a_music_folder_is_refused(ctx_parts, music):
    p = ctx_parts
    p.qdir["path"] = str(music.parent)  # parent of the music folder
    tracks = _queued(p, music, 1)
    with pytest.raises(FileSafetyError):
        p.deletion.execute([t.id for t in tracks], "quarantine")
    assert os.path.exists(tracks[0].path)


def test_quarantine_destination_never_escapes(ctx_parts, music, tmp_path):
    p = ctx_parts
    p.qdir["path"] = str(tmp_path / "Q")
    tracks = _queued(p, music, 1)
    # A root the track is not under (e.g. after folders were merged) must fall back to a flat layout.
    dest = p.quarantine.destination_for(tracks[0], str(tmp_path / "Unrelated" / "Root"), True)
    assert os.path.dirname(dest) == os.path.normpath(str(tmp_path / "Q"))


def test_quarantine_items_survive_changing_the_folder(ctx_parts, music, tmp_path):
    p = ctx_parts
    p.qdir["path"] = str(tmp_path / "Q1")
    tracks = _queued(p, music, 2)
    p.deletion.execute([t.id for t in tracks], "quarantine")
    p.qdir["path"] = str(tmp_path / "Q2")
    items = p.quarantine.items()
    restored = p.quarantine.restore(items[0])
    assert os.path.isfile(restored)
    p.quarantine.purge(items[1])
    assert not os.path.exists(items[1].quarantine_path)


def test_failed_cross_drive_move_leaves_no_orphan_copy(ctx_parts, music, tmp_path, monkeypatch):
    import errno
    import stat as stat_mod

    from swipetune.files import file_operations

    p = ctx_parts
    qdir = tmp_path / "Q"
    p.qdir["path"] = str(qdir)
    tracks = _queued(p, music, 1)
    src = tracks[0].path
    mode_before = stat_mod.S_IMODE(os.stat(src).st_mode)
    real_remove = os.remove

    def fake_rename(a, b):
        raise OSError(errno.EXDEV, "cross-device link")

    def locked_remove(path):
        if os.path.abspath(path) == os.path.abspath(src):
            raise PermissionError(errno.EACCES, "locked by another program")
        return real_remove(path)

    monkeypatch.setattr(file_operations.os, "rename", fake_rename)
    monkeypatch.setattr(file_operations.os, "remove", locked_remove)
    rep = p.deletion.execute([tracks[0].id], "quarantine")
    assert not rep.succeeded and rep.failed
    assert os.path.exists(src)
    assert stat_mod.S_IMODE(os.stat(src).st_mode) == mode_before
    leftovers = [f for _d, _s, files in os.walk(qdir) for f in files]
    assert leftovers == []
    assert p.quarantine.items() == []
    assert p.library.track(tracks[0].id).status == "delete"


def test_moved_file_marked_for_deletion_returns_to_pending(ctx_parts, music):
    p = ctx_parts
    tracks = _queued(p, music, 1)
    t = tracks[0]
    rescued = music / "Rescued"
    rescued.mkdir()
    shutil.move(t.path, rescued / t.filename)
    r = scan(p)
    assert r.moved == 1
    assert p.library.track(t.id).status == "pending"
    assert p.deletion.summary()[0] == 0


def test_recycle_bin_problem_detection():
    from swipetune.files.recycle_bin import (DRIVE_FIXED, DRIVE_REMOTE, DRIVE_REMOVABLE,
                                             recycle_bin_problem)

    assert "network" in recycle_bin_problem(r"\\server\share\song.mp3", platform="win32")
    assert recycle_bin_problem(r"C:\Music\a.mp3", platform="win32", drive_type=lambda r: DRIVE_FIXED) is None
    assert "network" in recycle_bin_problem(r"Z:\a.mp3", platform="win32", drive_type=lambda r: DRIVE_REMOTE)
    assert "removable" in recycle_bin_problem(r"E:\a.mp3", platform="win32", drive_type=lambda r: DRIVE_REMOVABLE)
    assert recycle_bin_problem("/home/me/a.mp3", platform="linux") is None


def test_recycle_refuses_drives_without_a_bin(ctx_parts, music, monkeypatch):
    from swipetune.files import file_operations

    p = ctx_parts
    tracks = _queued(p, music, 1)
    monkeypatch.setattr(file_operations.FileOperations, "recycle_problem",
                        staticmethod(lambda path: "The file is on a network drive without a Recycle Bin"))
    rep = p.deletion.execute([tracks[0].id], "recycle")
    assert not rep.succeeded and "quarantine" in rep.failed[0][1]
    assert os.path.exists(tracks[0].path)
