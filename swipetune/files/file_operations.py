"""Low-level, safety-checked file operations.

Every destructive operation goes through :meth:`FileOperations.check_target`,
which refuses to touch anything that is:

* outside the music folders registered in SwipeTune,
* a folder, a link/junction, or not a regular file,
* different from what was scanned (size changed -> rescan first).
"""

from __future__ import annotations

import errno
import logging
import os
import shutil
import stat
from typing import Callable, Iterable

from ..core.paths import is_within
from . import recycle_bin

log = logging.getLogger(__name__)


class FileSafetyError(Exception):
    """Raised when an operation is refused for safety reasons."""


class FileOperations:
    def __init__(self, allowed_roots: Callable[[], Iterable[str]]):
        self._allowed_roots = allowed_roots

    # -- checks ------------------------------------------------------------
    def roots(self) -> list[str]:
        return list(self._allowed_roots())

    def is_allowed(self, path: str) -> bool:
        return any(is_within(path, root) for root in self.roots())

    def check_target(self, path: str, expected_size: int | None = None) -> None:
        if not path:
            raise FileSafetyError("Empty path")
        if not self.is_allowed(path):
            raise FileSafetyError("File is outside your SwipeTune music folders")
        if os.path.islink(path):
            raise FileSafetyError("File is a link; skipped for safety")
        try:
            st = os.stat(path, follow_symlinks=False)
        except FileNotFoundError:
            raise FileSafetyError("File no longer exists") from None
        except OSError as exc:
            raise FileSafetyError(f"Cannot access file: {exc.strerror or exc}") from None
        if not stat.S_ISREG(st.st_mode):
            raise FileSafetyError("Not a regular file")
        if expected_size is not None and expected_size > 0 and st.st_size != expected_size:
            raise FileSafetyError("File changed since it was scanned; rescan your library first")

    # -- operations ----------------------------------------------------------
    @staticmethod
    def recycle_problem(path: str) -> str | None:
        """Why *path* can't go to the Recycle Bin (network/removable drive), or None."""
        return recycle_bin.recycle_bin_problem(path)

    def move_to_recycle_bin(self, path: str, expected_size: int | None = None) -> None:
        self.check_target(path, expected_size)
        problem = self.recycle_problem(path)
        if problem:
            raise FileSafetyError(f"{problem}. Use the quarantine method for this file.")
        recycle_bin.recycle(path)
        if os.path.exists(path):
            raise OSError("The file is still present after moving it to the Recycle Bin")

    def delete_permanently(self, path: str, expected_size: int | None = None) -> None:
        self.check_target(path, expected_size)
        remove_file(path)  # clears the read-only flag on Windows if needed

    def move_to(self, path: str, destination: str, expected_size: int | None = None) -> str:
        """Move a library file to *destination* (never overwrites). Returns final path."""
        self.check_target(path, expected_size)
        return safe_move(path, destination)


def unique_destination(destination: str) -> str:
    if not os.path.exists(destination):
        return destination
    base, ext = os.path.splitext(destination)
    n = 2
    while os.path.exists(f"{base} ({n}){ext}"):
        n += 1
    return f"{base} ({n}){ext}"


def safe_move(src: str, destination: str) -> str:
    """Move *src* to *destination*, verifying the copy before removing the source."""
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    destination = unique_destination(destination)
    src_size = os.path.getsize(src)
    try:
        os.rename(src, destination)  # same volume: atomic
        return destination
    except OSError as exc:
        cross_device = exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17
        if not cross_device:
            raise
    # Cross-volume: copy, verify, then delete the original. If the original
    # can't be removed (locked by another program...), undo the copy so no
    # untracked duplicate is left behind, and restore the original's attributes.
    try:
        shutil.copy2(src, destination)
    except BaseException:
        _remove_quietly(destination)
        raise
    if os.path.getsize(destination) != src_size:
        _remove_quietly(destination)
        raise OSError("Copy verification failed; original left untouched")
    original_mode = os.stat(src).st_mode
    try:
        try:
            os.remove(src)
        except PermissionError:
            os.chmod(src, stat.S_IWRITE | stat.S_IREAD)
            os.remove(src)
    except BaseException:
        if os.path.exists(src):
            try:
                os.chmod(src, stat.S_IMODE(original_mode))
            except OSError:
                pass
            _remove_quietly(destination)
        raise
    return destination


def remove_file(path: str) -> None:
    """Delete a file, clearing the Windows read-only flag if needed."""
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        os.remove(path)


def _remove_quietly(path: str) -> None:
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        log.warning("Could not clean up %s", path)
