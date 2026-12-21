"""Manage music folders: add, remove, include subfolders, rescan."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QScrollArea,
                               QVBoxLayout, QWidget)

from ...core.context import AppContext
from ...core.utils import format_size, plural
from .. import icons, theme
from ..components.widgets import IconButton, button, label
from .common import confirm


def pick_folders(parent: QWidget, ctx: AppContext) -> list[str]:
    start = ctx.settings.get("general.last_dir") if ctx.settings.get("general.remember_last_dir") else ""
    folder = QFileDialog.getExistingDirectory(parent, "Choose a music folder", start or "")
    if not folder:
        return []
    if ctx.settings.get("general.remember_last_dir"):
        ctx.settings.set("general.last_dir", folder)
    return [folder]


class FoldersDialog(QDialog):
    def __init__(self, ctx: AppContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Music folders")
        self.setMinimumSize(640, 440)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)
        t = QLabel("Music folders")
        t.setFont(theme.ui_font(15, QFont.Weight.Bold, display=True))
        lay.addWidget(t)
        lay.addWidget(label("SwipeTune only reads and plays files inside these folders, and will never delete "
                            "anything outside them. Removing a folder here does not touch your files.", "Muted",
                            wrap=True))
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.inner = QWidget()
        self.rows = QVBoxLayout(self.inner)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(8)
        self.rows.addStretch(1)
        self.scroll.setWidget(self.inner)
        lay.addWidget(self.scroll, 1)
        row = QHBoxLayout()
        row.addWidget(button("Add folder", "Primary", "folder_plus", self._add))
        row.addWidget(button("Rescan all", None, "refresh", self._rescan))
        row.addStretch(1)
        row.addWidget(button("Close", None, None, self.accept))
        lay.addLayout(row)
        self._fill()

    def _fill(self) -> None:
        while self.rows.count() > 1:
            item = self.rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        dirs = self.ctx.library.directories()
        if not dirs:
            self.rows.insertWidget(0, label("No folders yet. Add the folder where your music lives.", "Muted"))
        p = theme.current()
        for i, d in enumerate(dirs):
            card = QFrame()
            card.setObjectName("Panel")
            cl = QHBoxLayout(card)
            cl.setContentsMargins(14, 10, 8, 10)
            cl.setSpacing(12)
            ic = QLabel()
            ic.setPixmap(icons.pixmap("folder", p.accent, 22, self.devicePixelRatioF()))
            cl.addWidget(ic)
            info = QVBoxLayout()
            info.setSpacing(2)
            pl = QLabel(d.path)
            pl.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
            pl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            info.addWidget(pl)
            when = time.strftime("%d %b %Y %H:%M", time.localtime(d.last_scanned_at)) if d.last_scanned_at else "never"
            info.addWidget(label(f"{plural(d.track_count, 'song')} · {format_size(d.total_size)} · last scanned {when}",
                                 "Faint"))
            cl.addLayout(info, 1)
            sub = QCheckBox("Include subfolders")
            sub.setChecked(d.include_subdirs)
            sub.toggled.connect(lambda on, did=d.id: self._toggle_sub(did, on))
            cl.addWidget(sub)
            rm = IconButton("trash", 18, "Remove from library", role="danger")
            rm.clicked.connect(lambda _=False, dd=d: self._remove(dd))
            cl.addWidget(rm)
            self.rows.insertWidget(i, card)

    def _add(self) -> None:
        folders = pick_folders(self, self.ctx)
        if folders:
            msgs = self.ctx.add_directories(folders)
            if msgs:
                from .common import inform

                inform(self, "Music folders", "\n".join(msgs))
            self._fill()

    def _toggle_sub(self, directory_id: int, on: bool) -> None:
        self.ctx.library.set_include_subdirs(directory_id, on)
        self.ctx.start_scan()

    def _remove(self, d) -> None:
        if confirm(self, "Remove this folder?",
                   f"{d.path}\n\n{plural(d.track_count, 'song')} and their review decisions will be removed from "
                   "SwipeTune. Your files stay on disk.", "Remove folder", danger=True):
            self.ctx.remove_directory(d.id)
            self._fill()

    def _rescan(self) -> None:
        self.ctx.start_scan()
        self.accept()
