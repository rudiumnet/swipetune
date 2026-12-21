# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build recipe for SwipeTune.

    pyinstaller --noconfirm --clean SwipeTune.spec

Produces dist/SwipeTune.exe (one file). Set SWIPETUNE_ONEDIR=1 for a folder
build (dist/SwipeTune/SwipeTune.exe), which starts faster.
"""

import os
import sys
from pathlib import Path

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT))
from swipetune import (__app_name__, __copyright__, __description__, __version__,  # noqa: E402
                       __version_info__)

ONEDIR = os.environ.get("SWIPETUNE_ONEDIR") == "1"
ICON = str(ROOT / "assets" / "icons" / "swipetune.ico")

# Windows version resource (shown in Explorer > Properties > Details).
VERSION_FILE = ROOT / "build" / "version_info.txt"
VERSION_FILE.parent.mkdir(parents=True, exist_ok=True)
VERSION_FILE.write_text(f"""
VSVersionInfo(
  ffi=FixedFileInfo(filevers={__version_info__}, prodvers={__version_info__}, mask=0x3f, flags=0x0,
                    OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{__app_name__}'),
      StringStruct('FileDescription', '{__app_name__} - {__description__}'),
      StringStruct('FileVersion', '{__version__}'),
      StringStruct('InternalName', '{__app_name__}'),
      StringStruct('LegalCopyright', '{__copyright__}'),
      StringStruct('OriginalFilename', '{__app_name__}.exe'),
      StringStruct('ProductName', '{__app_name__}'),
      StringStruct('ProductVersion', '{__version__}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
""", encoding="utf-8")

# Qt Multimedia plays audio through FFmpeg. PyInstaller's PySide6 hooks collect the
# multimedia plugin; the FFmpeg DLLs that ship next to PySide6 are added explicitly
# so playback of FLAC/OGG/OPUS/WMA/... always works in the packaged app.
binaries = []
try:
    import PySide6

    pyside_dir = Path(PySide6.__file__).parent
    for pattern in ("avcodec*.dll", "avformat*.dll", "avutil*.dll", "swresample*.dll", "swscale*.dll"):
        for f in pyside_dir.glob(pattern):
            binaries.append((str(f), "PySide6"))
except ImportError:
    pass

excludes = [
    "tkinter", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtQuick", "PySide6.QtQuick3D", "PySide6.QtQml", "PySide6.Qt3DCore", "PySide6.Qt3DRender",
    "PySide6.QtCharts", "PySide6.QtDataVisualization", "PySide6.QtGraphs", "PySide6.QtPdf",
    "PySide6.QtPdfWidgets", "PySide6.QtDesigner", "PySide6.QtBluetooth", "PySide6.QtLocation",
    "PySide6.QtPositioning", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtSerialPort",
    "PySide6.QtRemoteObjects", "PySide6.QtSensors", "PySide6.QtWebSockets", "PySide6.QtHttpServer",
    "PIL", "pytest",
]

a = Analysis(
    ["main.py"],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=[(str(ROOT / "assets" / "icons"), "assets/icons")],
    # send2trash picks its Windows backend at import time; make sure the ctypes fallback is bundled.
    hiddenimports=["PySide6.QtSvg", "send2trash"] + (["send2trash.win.legacy"] if sys.platform == "win32" else []),
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

if ONEDIR:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=__app_name__, console=False, icon=ICON,
              version=str(VERSION_FILE), upx=False, disable_windowed_traceback=False)
    coll = COLLECT(exe, a.binaries, a.datas, upx=False, name=__app_name__)
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name=__app_name__, console=False, icon=ICON,
              version=str(VERSION_FILE), upx=False, runtime_tmpdir=None, disable_windowed_traceback=False)
