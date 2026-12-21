"""Settings page: playback, scanning, appearance, files, general, shortcuts."""

from __future__ import annotations

import os

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence
from PySide6.QtMultimedia import QMediaDevices
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QKeySequenceEdit, QLabel, QLineEdit, QListWidget, QPushButton, QScrollArea, QSlider,
                               QSpinBox, QVBoxLayout, QWidget)

from ... import __version__
from ...audio.format_support import FORMAT_GROUPS
from ...core import paths
from ...core.context import AppContext
from ...core.settings import (ACCENT_COLORS, DELETE_METHODS, PREVIEW_DURATIONS, PREVIEW_START_MODES,
                              SHORTCUT_ACTIONS)
from ...core.utils import format_size
from ...files.file_operations import FileSafetyError
from ...music import artwork as artwork_cache
from ...music.library_manager import open_in_file_manager
from .. import icons, theme
from ..components.widgets import IconButton, button, label, theme_bus
from ..dialogs.common import confirm, inform
from ..dialogs.folders_dialog import FoldersDialog


class _Section(QFrame):
    def __init__(self, title: str, icon_name: str, subtitle: str = ""):
        super().__init__()
        self.setObjectName("Panel")
        self._icon_name = icon_name
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(22, 18, 22, 18)
        self.lay.setSpacing(14)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.icon = QLabel()
        self.icon.setFixedSize(30, 30)
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        head.addWidget(self.icon)
        t = QVBoxLayout()
        t.setSpacing(0)
        t.addWidget(label(title, "SectionTitle"))
        if subtitle:
            t.addWidget(label(subtitle, "Faint"))
        head.addLayout(t, 1)
        self.lay.addLayout(head)
        self._apply()
        theme_bus().changed.connect(self._apply)

    def _apply(self):
        p = theme.current()
        self.icon.setPixmap(icons.pixmap(self._icon_name, p.accent, 18, self.devicePixelRatioF()))
        self.icon.setStyleSheet(f"background: {p.accent_soft}; border-radius: 9px;")

    def row(self, title: str, desc: str, widget: QWidget | None, stretch_widget: bool = False) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(16)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        tl = QLabel(title)
        tl.setFont(theme.ui_font(10, QFont.Weight.Medium))
        texts.addWidget(tl)
        if desc:
            texts.addWidget(label(desc, "Faint", wrap=True))
        row.addLayout(texts, 1)
        if widget is not None:
            row.addWidget(widget, 1 if stretch_widget else 0, Qt.AlignmentFlag.AlignVCenter)
        self.lay.addLayout(row)
        return row


class SettingsPage(QWidget):
    toast = Signal(str, str)
    themeChanged = Signal()

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.s = ctx.settings
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll)
        body = QWidget()
        self.scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(28, 22, 28, 28)
        root.setSpacing(16)
        root.addWidget(label("Settings", "PageTitle"))
        root.addWidget(label("Changes are saved automatically.", "PageSubtitle"))

        jump = QHBoxLayout()
        jump.setSpacing(8)
        self._sections: dict[str, _Section] = {}
        root.addLayout(jump)

        for key, builder in (("Playback", self._playback), ("Scanning", self._scanning),
                             ("Appearance", self._appearance), ("Files", self._files),
                             ("General", self._general), ("Shortcuts", self._shortcuts), ("About", self._about)):
            sec = builder()
            self._sections[key] = sec
            root.addWidget(sec)
            b = QPushButton(key)
            b.setObjectName("Chip")
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, s=sec: self.scroll.verticalScrollBar().setValue(s.y() - 10))
            jump.addWidget(b)
        jump.addStretch(1)
        root.addStretch(1)

    # -- helpers ------------------------------------------------------------------------
    def _check(self, key: str, text: str = "") -> QCheckBox:
        cb = QCheckBox(text)
        cb.setChecked(bool(self.s.get(key)))
        cb.toggled.connect(lambda v: self.s.set(key, bool(v)))
        return cb

    def _combo(self, key: str, items: list[tuple[str, object]], width: int = 240) -> QComboBox:
        cb = QComboBox()
        cb.setMinimumWidth(width)
        for text, value in items:
            cb.addItem(text, value)
        idx = cb.findData(self.s.get(key))
        cb.setCurrentIndex(max(0, idx))
        cb.currentIndexChanged.connect(lambda _i: self.s.set(key, cb.currentData()))
        return cb

    # -- sections -------------------------------------------------------------------------
    def _playback(self) -> _Section:
        sec = _Section("Playback", "headphones", "How previews are played while you review")
        sec.row("Preview length", "How much of each song plays before it pauses and waits for you.",
                self._combo("playback.preview_duration",
                            [("Full song" if d == 0 else f"{d} seconds", d) for d in PREVIEW_DURATIONS]))
        sec.row("Preview starts at", "Random and highlight starts help you hear more than the intro.",
                self._combo("playback.preview_start", [(v, k) for k, v in PREVIEW_START_MODES.items()]))
        vol = QSlider(Qt.Orientation.Horizontal)
        vol.setRange(0, 100)
        vol.setFixedWidth(240)
        vol.setValue(int(self.s.get("playback.volume")))
        vol.valueChanged.connect(lambda v: self.ctx.set_volume(v))
        self.s.changed.connect(lambda k, v: vol.setValue(int(v)) if k == "playback.volume" and vol.value() != v else None)
        sec.row("Volume", "", vol)
        sec.row("Play previews automatically", "Start playing as soon as a song's card appears.",
                self._check("playback.autoplay"))
        sec.row("Continue after a decision", "After Keep, Delete or Skip, the next song starts playing right away.",
                self._check("playback.auto_continue"))
        sec.row("Shuffle review order", "Review songs in random order instead of by artist and album.",
                self._check("playback.shuffle"))
        self.device = QComboBox()
        self.device.setMinimumWidth(240)
        self._fill_devices()
        self._media_devices = QMediaDevices(self)
        self._media_devices.audioOutputsChanged.connect(self._fill_devices)
        self.device.currentIndexChanged.connect(self._on_device)
        sec.row("Audio output", "Follows the Windows default device unless you pick one.", self.device)
        return sec

    def _fill_devices(self) -> None:
        current = self.s.get("playback.output_device") or ""
        self.device.blockSignals(True)
        self.device.clear()
        self.device.addItem("System default", "")
        for dev_id, desc in self.ctx.engine.output_devices():
            self.device.addItem(desc, dev_id)
        idx = self.device.findData(current)
        self.device.setCurrentIndex(max(0, idx))
        self.device.blockSignals(False)

    def _on_device(self, _i) -> None:
        dev = self.device.currentData() or ""
        self.s.set("playback.output_device", dev)
        self.ctx.engine.set_output_device(dev)

    def _scanning(self) -> _Section:
        sec = _Section("Scanning", "search", "Which files SwipeTune looks at")
        row = sec.row("Music folders", "Folders SwipeTune scans. Files outside them are never touched.", None)
        row.addWidget(button("Manage folders", None, "folder", lambda: FoldersDialog(self.ctx, self).exec()))
        sec.row("Include subfolders", "Applies to folders you add from now on.", self._check("scan.include_subdirs"))
        sec.row("Ignore hidden files and folders", "", self._check("scan.ignore_hidden"))
        sec.row("Use cover images from album folders", "cover.jpg / folder.jpg when a song has no embedded artwork.",
                self._check("scan.folder_artwork"))
        sec.row("Check folders for changes on startup", "Finds new, changed, moved and deleted files.",
                self._check("scan.rescan_on_startup"))
        fmt_box = QWidget()
        grid = QGridLayout(fmt_box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        enabled = set(self.s.get("scan.formats") or [])
        self._fmt_checks: dict[str, QCheckBox] = {}
        for i, name in enumerate(FORMAT_GROUPS):
            cb = QCheckBox(name)
            cb.setChecked(name in enabled)
            cb.toggled.connect(self._on_formats)
            grid.addWidget(cb, i // 6, i % 6)
            self._fmt_checks[name] = cb
        sec.row("Formats", "", fmt_box)
        self.excluded = QListWidget()
        self.excluded.setMaximumHeight(110)
        for p in self.s.get("scan.excluded_folders") or []:
            self.excluded.addItem(p)
        ex = QWidget()
        exl = QVBoxLayout(ex)
        exl.setContentsMargins(0, 0, 0, 0)
        exl.addWidget(self.excluded)
        exb = QHBoxLayout()
        exb.addWidget(button("Add excluded folder", None, "plus", self._add_excluded))
        exb.addWidget(button("Remove", None, None, self._remove_excluded))
        exb.addStretch(1)
        exl.addLayout(exb)
        sec.row("Excluded folders", "Skipped while scanning (e.g. podcasts or audiobooks).", ex, stretch_widget=True)
        sec.row("Find duplicates after each scan", "Runs in the background and updates the Duplicates page.",
                self._check("scan.duplicate_detection"))
        tol = QSpinBox()
        tol.setRange(0, 30)
        tol.setSuffix(" s")
        tol.setValue(int(self.s.get("scan.duplicate_tolerance")))
        tol.valueChanged.connect(lambda v: self.s.set("scan.duplicate_tolerance", int(v)))
        sec.row("Length tolerance for possible duplicates", "Songs whose lengths differ by more are not grouped.", tol)
        row = sec.row("Rescan", "Quick rescan only reads new or changed files. A full rescan re-reads every tag.", None)
        row.addWidget(button("Quick rescan", None, "refresh", lambda: self.ctx.start_scan()))
        row.addWidget(button("Full rescan", None, None, self._full_rescan))
        return sec

    def _on_formats(self, _v) -> None:
        enabled = [n for n, cb in self._fmt_checks.items() if cb.isChecked()]
        if not enabled:
            self.toast.emit("Keep at least one format enabled", "warning")
            self._fmt_checks["MP3"].setChecked(True)
            return
        self.s.set("scan.formats", enabled)

    def _add_excluded(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Exclude a folder from scanning")
        if folder:
            items = list(self.s.get("scan.excluded_folders") or [])
            norm = paths.normalize_path(folder)
            if norm not in items:
                items.append(norm)
                self.s.set("scan.excluded_folders", items)
                self.excluded.addItem(norm)

    def _remove_excluded(self) -> None:
        row = self.excluded.currentRow()
        if row < 0:
            return
        items = list(self.s.get("scan.excluded_folders") or [])
        text = self.excluded.item(row).text()
        if text in items:
            items.remove(text)
        self.s.set("scan.excluded_folders", items)
        self.excluded.takeItem(row)

    def _full_rescan(self) -> None:
        self.ctx.library.force_metadata_refresh()
        self.ctx.start_scan()
        self.toast.emit("Full rescan started", "info")

    def _appearance(self) -> _Section:
        sec = _Section("Appearance", "palette", "Make SwipeTune yours")
        th = QWidget()
        tl = QHBoxLayout(th)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(8)
        self._theme_btns = {}
        for key, text in (("dark", "Dark"), ("light", "Light")):
            b = QPushButton(text)
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setChecked(self.s.get("appearance.theme") == key)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._set_theme(k))
            tl.addWidget(b)
            self._theme_btns[key] = b
        sec.row("Theme", "", th)
        sw = QWidget()
        swl = QHBoxLayout(sw)
        swl.setContentsMargins(0, 0, 0, 0)
        swl.setSpacing(8)
        self._swatches = []
        for name, col in ACCENT_COLORS.items():
            b = QPushButton()
            b.setFixedSize(28, 28)
            b.setToolTip(name)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, c=col: self._set_accent(c))
            swl.addWidget(b)
            self._swatches.append((b, col))
        custom = button("Custom…", None, None, self._custom_accent)
        swl.addWidget(custom)
        self._style_swatches()
        sec.row("Accent color", "", sw)
        sec.row("Card animation speed", "", self._combo("appearance.animation_speed",
                [("Off", "off"), ("Fast", "fast"), ("Normal", "normal"), ("Slow", "slow")]))
        sec.row("Album artwork on cards", "", self._combo("appearance.artwork",
                [("Artwork with blurred background", "blur"), ("Artwork only", "plain"), ("Hide artwork", "hidden")]))
        dens = self._combo("appearance.density", [("Spacious", "spacious"), ("Compact", "compact")])
        dens.currentIndexChanged.connect(lambda _i: self.themeChanged.emit())
        sec.row("Interface density", "", dens)
        return sec

    def _style_swatches(self) -> None:
        cur = (self.s.get("appearance.accent") or "").lower()
        p = theme.current()
        for b, col in self._swatches:
            ring = p.text if col.lower() == cur else "transparent"
            b.setStyleSheet(f"QPushButton {{ background: {col}; border-radius: 14px; border: 2px solid {ring}; "
                            f"padding: 0; min-height: 0; }}")

    def _set_theme(self, key: str) -> None:
        for k, b in self._theme_btns.items():
            b.setChecked(k == key)
        self.s.set("appearance.theme", key)
        self.themeChanged.emit()

    def _set_accent(self, color: str) -> None:
        self.s.set("appearance.accent", color)
        self.themeChanged.emit()
        self._style_swatches()

    def _custom_accent(self) -> None:
        c = QColorDialog.getColor(QColor(self.s.get("appearance.accent")), self, "Accent color")
        if c.isValid():
            self._set_accent(c.name())

    def _files(self) -> _Section:
        sec = _Section("File management", "shield", "How songs in the deletion queue are removed")
        sec.row("Default deletion method", "Permanent deletion always asks for an extra confirmation.",
                self._combo("files.delete_method", [(v, k) for k, v in DELETE_METHODS.items()]))
        qw = QWidget()
        ql = QHBoxLayout(qw)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.setSpacing(8)
        self.qpath = QLineEdit()
        self.qpath.setReadOnly(True)
        self.qpath.setMinimumWidth(300)
        self._show_qpath()
        ql.addWidget(self.qpath, 1)
        ql.addWidget(button("Change…", None, "folder", self._choose_quarantine))
        reset = IconButton("restore", 16, "Use the default location")
        reset.clicked.connect(self._reset_quarantine)
        ql.addWidget(reset)
        sec.row("Quarantine folder", "Must not be inside one of your music folders.", qw, stretch_widget=True)
        sec.row("Confirm before moving files", "Show the summary screen before using the Recycle Bin or quarantine.",
                self._check("files.confirm_delete"))
        sec.row("Keep folder structure in quarantine", "Mirror Artist/Album folders inside the quarantine folder.",
                self._check("files.preserve_structure"))
        return sec

    def _show_qpath(self) -> None:
        self.qpath.setText(self.s.get("files.quarantine_dir") or str(paths.default_quarantine_dir()))

    def _choose_quarantine(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Quarantine folder", self.qpath.text())
        if not folder:
            return
        try:
            self.ctx.quarantine.check_folder_location(folder)
        except FileSafetyError as exc:
            inform(self, "Choose another folder", str(exc), "warning")
            return
        self.s.set("files.quarantine_dir", paths.normalize_path(folder))
        self._show_qpath()
        n = len(self.ctx.quarantine.items())
        if n:
            self.toast.emit(f"{n} file(s) already in quarantine stay in the previous folder; you can still "
                            "restore or delete them from the Quarantine tab.", "info")

    def _reset_quarantine(self) -> None:
        try:
            self.ctx.quarantine.check_folder_location(str(paths.default_quarantine_dir()))
        except FileSafetyError as exc:
            inform(self, "Can't use the default folder", str(exc), "warning")
            return
        self.s.set("files.quarantine_dir", "")
        self._show_qpath()

    def _general(self) -> _Section:
        sec = _Section("General", "settings")
        sec.row("Remember the last folder you picked", "", self._check("general.remember_last_dir"))
        sec.row("Restore the previous review session", "Continue where you left off when SwipeTune starts.",
                self._check("general.restore_session"))
        sec.row("Open on startup", "", self._combo("general.startup_page",
                [("Review", "review"), ("Library", "library"), ("Statistics", "statistics"),
                 ("Last used page", "last")]))
        sec.row("Start maximized", "", self._check("general.start_maximized"))
        row = sec.row("Data folder", str(paths.data_dir()), None)
        row.addWidget(button("Open", None, "open", lambda: open_in_file_manager(str(paths.data_dir()))))
        return sec

    def _shortcuts(self) -> _Section:
        sec = _Section("Keyboard shortcuts", "keyboard", "Click a shortcut and press new keys. Escape closes dialogs.")
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        self._key_edits: dict[str, QKeySequenceEdit] = {}
        for i, (action, (desc, default)) in enumerate(SHORTCUT_ACTIONS.items()):
            grid.addWidget(label(desc, None), i // 2, (i % 2) * 3)
            ed = QKeySequenceEdit(QKeySequence(self.s.shortcut(action)))
            ed.setMaximumSequenceLength(1)
            ed.setFixedWidth(150)
            ed.editingFinished.connect(lambda a=action, e=ed: self._set_shortcut(a, e))
            grid.addWidget(ed, i // 2, (i % 2) * 3 + 1)
            r = IconButton("restore", 14, f"Reset to {default}")
            r.clicked.connect(lambda _=False, a=action, e=ed: self._reset_shortcut(a, e))
            grid.addWidget(r, i // 2, (i % 2) * 3 + 2)
            self._key_edits[action] = ed
        sec.lay.addLayout(grid)
        self.shortcut_msg = label("", "Error")
        sec.lay.addWidget(self.shortcut_msg)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Reset all shortcuts", None, "restore", self._reset_all_shortcuts))
        sec.lay.addLayout(row)
        return sec

    def _set_shortcut(self, action: str, ed: QKeySequenceEdit) -> None:
        seq = ed.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        if not seq:
            ed.setKeySequence(QKeySequence(self.s.shortcut(action)))
            return
        for other in SHORTCUT_ACTIONS:
            if other != action and self.s.shortcut(other).lower() == seq.lower():
                self.shortcut_msg.setText(f"{seq} is already used for “{SHORTCUT_ACTIONS[other][0]}”.")
                ed.setKeySequence(QKeySequence(self.s.shortcut(action)))
                return
        self.shortcut_msg.setText("")
        self.s.set_shortcut(action, seq)

    def _reset_shortcut(self, action: str, ed: QKeySequenceEdit) -> None:
        self.s.set_shortcut(action, SHORTCUT_ACTIONS[action][1])
        ed.setKeySequence(QKeySequence(SHORTCUT_ACTIONS[action][1]))
        self.shortcut_msg.setText("")

    def _reset_all_shortcuts(self) -> None:
        self.s.set("shortcuts", {})
        for action, ed in self._key_edits.items():
            ed.setKeySequence(QKeySequence(SHORTCUT_ACTIONS[action][1]))
        self.shortcut_msg.setText("")

    def _about(self) -> _Section:
        sec = _Section("About SwipeTune", "info", f"Version {__version__}")
        sec.lay.addWidget(label(
            "SwipeTune is free and open source (MIT license). No accounts, subscriptions, ads or tracking. "
            "Everything happens on this computer: your music is never uploaded and nothing is streamed.",
            "Muted", wrap=True))
        row = sec.row("Artwork cache", "Resized album covers. Rebuilt automatically by a full rescan.", None)
        self.art_size = label("", "Faint")
        row.addWidget(self.art_size)
        row.addWidget(button("Clear cache", None, "trash", self._clear_artwork))
        row = sec.row("Log files", "Useful when reporting a problem.", None)
        row.addWidget(button("Open logs folder", None, "open", lambda: open_in_file_manager(str(paths.logs_dir()))))
        row = sec.row("Reset review decisions", "Sets every song back to Pending. Files are not touched.", None)
        b = button("Reset…", None, "restore", self._reset_decisions)
        row.addWidget(b)
        return sec

    def on_shown(self) -> None:
        self.art_size.setText(format_size(artwork_cache.cache_size()))
        self._fill_devices()
        self._style_swatches()

    def _clear_artwork(self) -> None:
        if confirm(self, "Clear the artwork cache?", "Cached covers are deleted and re-created by a full rescan, "
                   "which starts right away.", "Clear and rescan"):
            freed = artwork_cache.clear_cache()
            from ..components.artwork import provider

            provider().clear()
            self.ctx.library.force_metadata_refresh()
            self.ctx.start_scan()
            self.art_size.setText(format_size(artwork_cache.cache_size()))
            self.toast.emit(f"Cleared {format_size(freed)} of cached artwork; rebuilding…", "success")

    def _reset_decisions(self) -> None:
        win = self.window()
        if hasattr(win, "review_page"):
            win.review_page.confirm_reset()
