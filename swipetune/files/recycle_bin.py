"""Moving files to the Windows Recycle Bin, safely.

Send2Trash calls ``SHFileOperationW`` with ``FOF_NOCONFIRMATION``. On drives
without a Recycle Bin (network shares, mapped drives, USB sticks) or for files
too large for the Bin, Windows then *permanently deletes* the file without
asking. SwipeTune therefore:

1. refuses the Recycle Bin method up front for drive types that have no Bin
   (the user is told to use quarantine instead), and
2. calls ``SHFileOperationW`` itself with ``FOF_WANTNUKEWARNING`` so that in
   any remaining case Windows asks before destroying a file instead of
   silently doing it.

On other platforms (development, tests) Send2Trash is used.
"""

from __future__ import annotations

import os
import sys

DRIVE_UNKNOWN = 0
DRIVE_NO_ROOT_DIR = 1
DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
DRIVE_REMOTE = 4
DRIVE_CDROM = 5
DRIVE_RAMDISK = 6

_DRIVE_NAMES = {
    DRIVE_REMOVABLE: "a removable drive",
    DRIVE_REMOTE: "a network drive",
    DRIVE_CDROM: "a CD/DVD drive",
    DRIVE_RAMDISK: "a RAM disk",
    DRIVE_NO_ROOT_DIR: "an unavailable drive",
    DRIVE_UNKNOWN: "an unknown drive type",
}


def _get_drive_type(root: str) -> int:
    import ctypes

    return int(ctypes.windll.kernel32.GetDriveTypeW(root))


def recycle_bin_problem(path: str, platform: str | None = None, drive_type=None) -> str | None:
    """Return why *path* can't safely go to the Recycle Bin, or None if it can."""
    platform = platform or sys.platform
    if platform != "win32":
        return None
    p = os.path.abspath(path) if platform == sys.platform else path
    if p.startswith("\\\\"):
        return "The file is on a network location, which has no Recycle Bin"
    drive = p[:2] if len(p) >= 2 and p[1] == ":" else ""
    if not drive:
        return "The file's drive could not be determined"
    kind = (drive_type or _get_drive_type)(drive + "\\")
    if kind == DRIVE_FIXED:
        return None
    return f"The file is on {_DRIVE_NAMES.get(kind, 'a drive')} without a Recycle Bin"


def recycle(path: str) -> None:
    """Move one file to the Recycle Bin (never permanently deletes silently)."""
    if sys.platform == "win32":
        _recycle_windows(path)
    else:
        from send2trash import send2trash

        send2trash(path)


# -- Windows implementation ----------------------------------------------------------

def _recycle_windows(path: str) -> None:
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_ushort),  # FILEOP_FLAGS (WORD)
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400
    FOF_WANTNUKEWARNING = 0x4000

    full = os.path.abspath(path)
    target = _short_path(full) or full
    # pFrom must be a double-null-terminated list.
    buf = ctypes.create_unicode_buffer(target + "\0", len(target) + 2)
    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(buf, wintypes.LPCWSTR)
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT | FOF_WANTNUKEWARNING
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None
    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if op.fAnyOperationsAborted:
        raise OSError("Moving to the Recycle Bin was cancelled")
    if result:
        raise OSError(f"Windows could not move the file to the Recycle Bin (code 0x{result:X})")


def _short_path(path: str) -> str | None:
    """8.3 short path for long paths (SHFileOperation is limited to MAX_PATH)."""
    if len(path) < 240:
        return None
    import ctypes

    long_path = "\\\\?\\UNC" + path[1:] if path.startswith("\\\\") else "\\\\?\\" + path
    GetShortPathNameW = ctypes.windll.kernel32.GetShortPathNameW
    size = GetShortPathNameW(long_path, None, 0)
    if not size:
        return None
    out = ctypes.create_unicode_buffer(size)
    GetShortPathNameW(long_path, out, size)
    value = out.value
    if value.startswith("\\\\?\\UNC\\"):
        return "\\" + value[7:]
    if value.startswith("\\\\?\\"):
        return value[4:]
    return value
