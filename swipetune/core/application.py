"""Application controller: start-up, error handling, shutdown."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import threading
import traceback

from .. import __app_name__, __version__
from . import paths

log = logging.getLogger(__name__)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog=__app_name__, description="Swipe-style music library cleaner")
    ap.add_argument("--data-dir", help="Store the database, cache and quarantine in this folder")
    ap.add_argument("--debug", action="store_true", help="Verbose logging")
    ap.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    ap.add_argument("--smoke-test", action="store_true", help=argparse.SUPPRESS)
    args, _unknown = ap.parse_known_args(argv)
    return args


def _install_exception_hooks() -> None:
    def show(exc_type, exc, tb):
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        log.error("Unhandled exception:\n%s", text)
        try:
            from PySide6.QtWidgets import QApplication

            from ..ui.dialogs.common import inform

            if QApplication.instance() is not None:
                inform(None, "Something went wrong",
                       f"{exc_type.__name__}: {exc}\n\nSwipeTune will keep running. Details were written to the log "
                       f"file in {paths.logs_dir()}.", "warning")
        except Exception:
            pass

    sys.excepthook = show
    threading.excepthook = lambda a: log.error("Unhandled exception in thread %s:\n%s", a.thread.name if a.thread else "?",
                                               "".join(traceback.format_exception(a.exc_type, a.exc_value,
                                                                                  a.exc_traceback)))


def run(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    args = _parse_args(argv[1:])
    if args.data_dir:
        paths.set_data_dir(args.data_dir)

    # Qt Multimedia must use the FFmpeg backend for FLAC/OGG/OPUS support on Windows.
    os.environ.setdefault("QT_MEDIA_BACKEND", "ffmpeg")
    os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia.ffmpeg=false")

    from .logging_setup import setup_logging

    log_file = setup_logging(args.debug)
    log.info("%s %s starting (Python %s, data folder %s)", __app_name__, __version__,
             sys.version.split()[0], paths.data_dir())

    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(argv)
    app.setApplicationName(__app_name__)
    app.setApplicationDisplayName(__app_name__)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(__app_name__)
    app.setStyle("Fusion")
    if sys.platform == "win32":
        try:  # separate taskbar identity instead of python.exe's
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"SwipeTune.SwipeTune.{__version__}")
        except Exception:
            pass

    _install_exception_hooks()

    from .context import AppContext
    from .database import Database

    try:
        db = Database(paths.database_path())
    except Exception as exc:
        log.exception("Could not open the database")
        from ..ui.dialogs.common import inform

        inform(None, "SwipeTune can't start",
               f"The library database could not be opened:\n{exc}\n\nLocation: {paths.database_path()}", "warning")
        return 1

    ctx = AppContext(db)
    from ..ui import theme
    from ..ui.logo import logo_pixmap
    from ..ui.main_window import MainWindow

    s = ctx.settings
    theme.apply(app, s.get("appearance.theme"), s.get("appearance.accent"), s.get("appearance.density"))
    p = theme.current()
    app.setWindowIcon(QIcon(logo_pixmap(256, 1.0, p.accent, p.accent2)))

    window = MainWindow(ctx)
    if s.get("general.start_maximized"):
        window.showMaximized()
    else:
        window.show()
    QTimer.singleShot(0, window.start)

    if args.smoke_test:  # used by build.bat to check the packaged app starts
        QTimer.singleShot(2500, window.close)
        QTimer.singleShot(3000, app.quit)

    code = app.exec()
    db.close_all()
    log.info("%s exited with code %s (log: %s)", __app_name__, code, log_file)
    return code
