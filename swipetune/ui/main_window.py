"""Main window: sidebar navigation, pages, scan banner, toasts and shortcuts."""

from __future__ import annotations

import base64
import logging

from PySide6.QtCore import QByteArray, QSize, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QProgressBar, QStackedWidget,
                               QVBoxLayout, QWidget)

from .. import __app_name__, __version__
from ..core.context import AppContext
from ..core.settings import SHORTCUT_ACTIONS
from ..core.utils import format_size, plural
from ..music.models import Track
from ..music.scanner import ScanProgress, ScanResult
from . import icons, theme
from .components.widgets import NavButton, Toast, button, label, theme_bus
from .dialogs.common import confirm
from .dialogs.folders_dialog import pick_folders
from .logo import logo_pixmap
from .pages.deletion_queue_page import DeletionQueuePage
from .pages.duplicates_page import DuplicatesPage
from .pages.library_page import LibraryPage, MiniPlayer
from .pages.review_page import ReviewPage
from .pages.settings_page import SettingsPage
from .pages.statistics_page import StatisticsPage

log = logging.getLogger(__name__)

PAGES = [
    ("review", "Review", "review"),
    ("library", "Library", "library"),
    ("duplicates", "Duplicates", "duplicates"),
    ("queue", "Deletion Queue", "trash"),
    ("statistics", "Statistics", "stats"),
    ("settings", "Settings", "settings"),
]
REVIEW_ACTIONS = ("delete", "keep", "skip", "play_pause", "replay", "seek_forward", "seek_back", "full_song",
                  "volume_up", "volume_down", "mute")


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(__app_name__)
        self.setMinimumSize(1000, 680)
        self.resize(1360, 860)
        self._shortcuts: dict[str, QShortcut] = {}
        self._build()
        self._wire()
        self._install_shortcuts()
        self._restore_geometry()

    # -- construction -------------------------------------------------------------------
    def _build(self) -> None:
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        side = QFrame()
        side.setObjectName("Sidebar")
        side.setFixedWidth(232)
        sl = QVBoxLayout(side)
        sl.setContentsMargins(14, 18, 14, 14)
        sl.setSpacing(4)
        brand = QHBoxLayout()
        brand.setSpacing(10)
        self.logo = QLabel()
        self.logo.setFixedSize(36, 36)
        brand.addWidget(self.logo)
        bt = QVBoxLayout()
        bt.setSpacing(0)
        name = label(__app_name__, "Brand")
        bt.addWidget(name)
        bt.addWidget(label("Music library cleaner", "BrandSub"))
        brand.addLayout(bt, 1)
        sl.addLayout(brand)
        sl.addSpacing(18)
        self.nav: dict[str, NavButton] = {}
        for key, text, icon_name in PAGES:
            b = NavButton(text, icon_name)
            b.clicked.connect(lambda _=False, k=key: self.show_page(k))
            sl.addWidget(b)
            self.nav[key] = b
        sl.addStretch(1)

        self.side_summary = label("", "SidebarFooter", wrap=True)
        sl.addWidget(self.side_summary)
        sl.addSpacing(8)
        self.add_btn = button("Add music folder", None, "folder_plus", self.add_folder)
        self.add_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        sl.addWidget(self.add_btn)
        sl.addSpacing(6)
        sl.addWidget(label(f"Version {__version__} · Free & open source", "SidebarFooter"))
        lay.addWidget(side)

        content = QVBoxLayout()
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        self.scan_banner = QFrame()
        self.scan_banner.setObjectName("Banner")
        sb = QHBoxLayout(self.scan_banner)
        sb.setContentsMargins(14, 8, 10, 8)
        sb.setSpacing(12)
        self.scan_icon = QLabel()
        self.scan_icon.setFixedSize(18, 18)
        sb.addWidget(self.scan_icon)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.scan_title = QLabel("Scanning…")
        self.scan_title.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        self.scan_detail = label("", "Faint")
        self.scan_detail.setMinimumWidth(100)
        texts.addWidget(self.scan_title)
        texts.addWidget(self.scan_detail)
        sb.addLayout(texts, 1)
        self.scan_bar = QProgressBar()
        self.scan_bar.setFixedWidth(220)
        sb.addWidget(self.scan_bar)
        self.scan_cancel = button("Cancel", None, None, self.ctx.cancel_scan)
        sb.addWidget(self.scan_cancel)
        self.scan_banner.hide()
        banner_wrap = QVBoxLayout()
        banner_wrap.setContentsMargins(28, 14, 28, 0)
        banner_wrap.addWidget(self.scan_banner)
        content.addLayout(banner_wrap)

        self.player = MiniPlayer(self.ctx)
        self.stack = QStackedWidget()
        self.review_page = ReviewPage(self.ctx)
        self.library_page = LibraryPage(self.ctx, self.player)
        self.duplicates_page = DuplicatesPage(self.ctx)
        self.queue_page = DeletionQueuePage(self.ctx)
        self.statistics_page = StatisticsPage(self.ctx)
        self.settings_page = SettingsPage(self.ctx)
        self.pages = {
            "review": self.review_page, "library": self.library_page, "duplicates": self.duplicates_page,
            "queue": self.queue_page, "statistics": self.statistics_page, "settings": self.settings_page,
        }
        for key, _t, _i in PAGES:
            self.stack.addWidget(self.pages[key])
        content.addWidget(self.stack, 1)
        pw = QVBoxLayout()
        pw.setContentsMargins(28, 0, 28, 14)
        pw.addWidget(self.player)
        content.addLayout(pw)
        lay.addLayout(content, 1)

        self.toast = Toast(root)
        self._apply_theme_assets()

    def _wire(self) -> None:
        c = self.ctx
        c.scanStarted.connect(self._on_scan_started)
        c.scanProgress.connect(self._on_scan_progress)
        c.scanFinished.connect(self._on_scan_finished)
        c.scanFailed.connect(lambda _m: self.scan_banner.hide())
        c.statusesChanged.connect(lambda _ids: self._update_badges())
        c.libraryChanged.connect(self._update_badges)
        c.notify.connect(lambda msg, kind: self.notify(msg, kind))
        for page in self.pages.values():
            if hasattr(page, "toast"):
                page.toast.connect(self.notify)
            if hasattr(page, "toastAction"):
                page.toastAction.connect(self._toast_action)
        self.review_page.requestAddFolder.connect(self.add_folder)
        self.review_page.requestPage.connect(self.show_page)
        self.library_page.requestReview.connect(lambda: self.show_page("review"))
        self.settings_page.themeChanged.connect(self.apply_theme)
        self.ctx.settings.changed.connect(self._on_setting)
        self.ctx.engine.sourceChanged.connect(self._on_engine_source)

    def _apply_theme_assets(self) -> None:
        p = theme.current()
        self.logo.setPixmap(logo_pixmap(36, self.devicePixelRatioF(), p.accent, p.accent2))
        self.setWindowIcon(QIcon(logo_pixmap(256, 1.0, p.accent, p.accent2)))
        self.scan_icon.setPixmap(icons.pixmap("refresh", p.accent, 18, self.devicePixelRatioF()))

    def apply_theme(self) -> None:
        s = self.ctx.settings
        theme.apply(QApplication.instance(), s.get("appearance.theme"), s.get("appearance.accent"),
                    s.get("appearance.density"))
        icons._cache.clear()
        theme_bus().changed.emit()
        self._apply_theme_assets()
        self._update_badges()
        for w in self.findChildren(QWidget):
            w.update()

    # -- navigation ----------------------------------------------------------------------
    def show_page(self, key: str) -> None:
        if key not in self.pages:
            key = "review"
        for k, b in self.nav.items():
            b.setChecked(k == key)
        page = self.pages[key]
        self.stack.setCurrentWidget(page)
        if hasattr(page, "on_shown"):
            page.on_shown()
        is_review = key == "review"
        for action in REVIEW_ACTIONS:
            sc = self._shortcuts.get(action)
            if sc:
                sc.setEnabled(is_review)
        if is_review:
            self.player.hide()
            self.setFocus()
        self.ctx.settings.set("general.last_page", key)

    def current_page_key(self) -> str:
        w = self.stack.currentWidget()
        for k, p in self.pages.items():
            if p is w:
                return k
        return "review"

    # -- shortcuts ---------------------------------------------------------------------------
    def _install_shortcuts(self) -> None:
        handlers = {
            "delete": lambda: self.review_page.decide("delete"),
            "keep": lambda: self.review_page.decide("keep"),
            "skip": lambda: self.review_page.decide("skip"),
            "play_pause": self.review_page.toggle_play,
            "replay": self.review_page.replay,
            "seek_forward": lambda: self.review_page.seek_relative(10000),
            "seek_back": lambda: self.review_page.seek_relative(-10000),
            "full_song": self.review_page.listen_full,
            "volume_up": lambda: self.review_page.change_volume(5),
            "volume_down": lambda: self.review_page.change_volume(-5),
            "mute": self.review_page.toggle_mute,
            "undo": self.undo,
            "search": self._focus_search,
        }
        for action in SHORTCUT_ACTIONS:
            sc = QShortcut(QKeySequence(self.ctx.settings.shortcut(action)), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.setAutoRepeat(action in ("volume_up", "volume_down", "seek_forward", "seek_back"))
            sc.activated.connect(handlers[action])
            self._shortcuts[action] = sc

    def _refresh_shortcuts(self) -> None:
        for action, sc in self._shortcuts.items():
            sc.setKey(QKeySequence(self.ctx.settings.shortcut(action)))

    def _focus_search(self) -> None:
        self.show_page("library")
        self.library_page.focus_search()

    def undo(self) -> None:
        self.review_page.undo()

    # -- notifications -----------------------------------------------------------------------
    def notify(self, message: str, kind: str = "info") -> None:
        self.toast.show_message(message, kind)

    def _toast_action(self, message: str, kind: str, action: str, callback) -> None:
        self.toast.show_message(message, kind, action, callback or self.undo, ms=5000)

    def _update_badges(self) -> None:
        n, size = self.ctx.deletion.summary()
        self.nav["queue"].set_badge(f"{n:,}" if n else "", theme.current().danger)
        dup = self.ctx.last_duplicates
        groups = (len(dup.exact) + len(dup.similar)) if dup else 0
        self.nav["duplicates"].set_badge(f"{groups:,}" if groups else "", theme.current().accent)
        counts = self.ctx.library.counts()
        if counts["total"]:
            self.side_summary.setText(f"{plural(counts['total'], 'song')} · {format_size(self.ctx.library.total_size())}"
                                      f"\n{counts['pending']:,} waiting for review")
        else:
            self.side_summary.setText("")

    # -- folders & scanning ----------------------------------------------------------------------
    def add_folder(self) -> None:
        folders = pick_folders(self, self.ctx)
        if not folders:
            return
        for msg in self.ctx.add_directories(folders):
            self.notify(msg, "info")
        self.review_page.load_current(rise=False, autoplay=False)

    def _on_scan_started(self) -> None:
        self.scan_title.setText("Scanning your music…")
        self.scan_detail.setText("Looking for audio files")
        self.scan_bar.setRange(0, 0)
        self.scan_cancel.setEnabled(True)
        self.scan_banner.show()

    def _on_scan_progress(self, prog: ScanProgress) -> None:
        if prog.phase == "discover":
            self.scan_title.setText(f"Scanning your music… {plural(prog.discovered, 'file')} found")
            self.scan_bar.setRange(0, 0)
        elif prog.phase == "read":
            self.scan_title.setText(f"Reading tags and artwork… {prog.processed:,} of {prog.total:,} "
                                    f"({plural(prog.discovered, 'file')} found)")
            self.scan_bar.setRange(0, max(1, prog.total))
            self.scan_bar.setValue(prog.processed)
        else:
            self.scan_title.setText("Finishing up…")
        fm = self.scan_detail.fontMetrics()
        self.scan_detail.setText(fm.elidedText(prog.current_dir, Qt.TextElideMode.ElideMiddle,
                                               max(200, self.scan_detail.width())))

    def _on_scan_finished(self, r: ScanResult) -> None:
        self.scan_banner.hide()
        self._update_badges()
        parts = []
        if r.added:
            parts.append(f"{r.added:,} new")
        if r.updated:
            parts.append(f"{r.updated:,} updated")
        if r.moved:
            parts.append(f"{r.moved:,} moved")
        if r.missing:
            parts.append(f"{r.missing:,} missing")
        if r.reappeared:
            parts.append(f"{r.reappeared:,} back")
        if r.cancelled:
            self.notify("Scan cancelled. Songs found so far were added.", "warning")
        elif r.unreadable_roots:
            self.notify(f"Couldn't open {plural(len(r.unreadable_roots), 'folder')}: "
                        f"{r.unreadable_roots[0]}", "warning")
        elif parts:
            self.notify("Scan complete: " + ", ".join(parts), "success")
        if self.ctx.settings.get("scan.duplicate_detection") and (r.changed or self.ctx.last_duplicates is None) \
                and not r.cancelled:
            self.ctx.find_duplicates(lambda _p: None, lambda _res: self._on_duplicates_done(),
                                     lambda msg: log.warning("Background duplicate search failed: %s", msg))

    def _on_duplicates_done(self) -> None:
        self._update_badges()
        if self.current_page_key() == "duplicates":
            self.duplicates_page.on_shown()

    def play_in_library_player(self, track: Track) -> None:
        self.player.play_track(track)

    def _on_engine_source(self, path: str, owner: str) -> None:
        if owner != "library":
            self.player.hide()

    def _on_setting(self, key: str, value) -> None:
        if key == "shortcuts":
            self._refresh_shortcuts()
        if key == "appearance.density":
            self.apply_theme()

    # -- startup / shutdown ----------------------------------------------------------------------
    def start(self) -> None:
        s = self.ctx.settings
        start = s.get("general.startup_page")
        if start == "last":
            start = s.get("general.last_page") or "review"
        self.show_page(start if start in self.pages else "review")
        self._update_badges()
        resumed = self.ctx.review.session is None and s.get("general.restore_session") and \
            self.ctx.sessions.last_open() is not None
        self.review_page.ensure_started()
        if resumed and self.ctx.review.remaining():
            self.notify(f"Welcome back! {plural(self.ctx.review.remaining(), 'song')} left in your session.", "info")
        if s.get("scan.rescan_on_startup") and self.ctx.library.directory_roots():
            QTimer.singleShot(800, self.ctx.start_scan)

    def _restore_geometry(self) -> None:
        geo = self.ctx.settings.get("general.window_geometry")
        if geo:
            try:
                self.restoreGeometry(QByteArray(base64.b64decode(geo)))
            except Exception:
                pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.toast.isVisible():
            self.toast._place()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.queue_page.is_busy():
            if not confirm(self, "Files are being processed",
                           "SwipeTune is still processing the deletion queue. Quit anyway? Files that were not "
                           "processed yet stay in the queue.", "Quit", danger=True):
                event.ignore()
                return
        try:
            self.ctx.settings.set("general.window_geometry",
                                  base64.b64encode(bytes(self.saveGeometry().data())).decode("ascii"))
        except Exception:
            pass
        self.ctx.shutdown()
        event.accept()
