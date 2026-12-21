"""Confirmation and result dialogs for processing the deletion queue."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QVBoxLayout, QWidget)

from ...core.settings import DELETE_METHODS
from ...core.utils import format_size, plural
from ...files.deletion_queue import DeletionReport
from ...music.models import Track
from .. import icons, theme
from ..components.artwork import provider
from ..components.widgets import button, label

METHOD_INFO = {
    "recycle": ("trash", "accent", "Files go to the Windows Recycle Bin. You can restore them from there. "
                                    "If Windows can't recycle a file, it asks you before deleting it."),
    "quarantine": ("shield", "accent", "Files are moved to SwipeTune's quarantine folder. You can restore them "
                                       "from the Quarantine tab at any time."),
    "permanent": ("warning", "danger", "Files are erased from disk. They do not go to the Recycle Bin and "
                                       "cannot be restored by SwipeTune."),
}


class ConfirmDeletionDialog(QDialog):
    def __init__(self, parent: QWidget | None, tracks: list[Track], method: str, quarantine_folder: str = ""):
        super().__init__(parent)
        self.setModal(True)
        self.setMinimumSize(620, 560)
        p = theme.current()
        total = sum(t.size for t in tracks)
        verb = {"recycle": "Move {n} to the Recycle Bin?", "quarantine": "Move {n} to quarantine?",
                "permanent": "Permanently delete {n}?"}[method].format(n=plural(len(tracks), "file"))
        self.setWindowTitle(verb)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)
        title = QLabel(verb)
        title.setFont(theme.ui_font(15, QFont.Weight.Bold, display=True))
        lay.addWidget(title)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        for caption, value in (("Files", f"{len(tracks):,}"), ("Space", format_size(total)),
                               ("Method", DELETE_METHODS[method])):
            box = QFrame()
            box.setObjectName("Panel")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(14, 10, 14, 10)
            bl.setSpacing(2)
            bl.addWidget(label(caption.upper(), "Faint"))
            v = QLabel(value)
            v.setFont(theme.ui_font(12, QFont.Weight.DemiBold))
            bl.addWidget(v)
            stats.addWidget(box, 1 if caption != "Method" else 2)
        lay.addLayout(stats)

        icon_name, role, text = METHOD_INFO[method]
        note = QFrame()
        note.setObjectName("DangerBanner" if method == "permanent" else "Banner")
        nl = QHBoxLayout(note)
        nl.setContentsMargins(12, 10, 12, 10)
        nl.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon_name, getattr(p, role), 20, self.devicePixelRatioF()))
        nl.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        if method == "quarantine" and quarantine_folder:
            text += f"\nQuarantine folder: {quarantine_folder}"
        nl.addWidget(label(text, None, wrap=True), 1)
        lay.addWidget(note)

        lay.addWidget(label("Files", "SectionTitle"))
        lst = QListWidget()
        lst.setIconSize(QSize(32, 32))
        lst.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        dpr = self.devicePixelRatioF()
        for t in tracks:
            it = QListWidgetItem(provider().thumb(t, 32, dpr, 5),
                                 f"{t.display_title} — {t.display_artist}   ·   {format_size(t.size)}\n{t.path}")
            it.setToolTip(t.path)
            lst.addItem(it)
        lay.addWidget(lst, 1)

        self.ack = None
        if method == "permanent":
            self.ack = QCheckBox("I understand these files will be permanently deleted and can't be undone")
            lay.addWidget(self.ack)

        row = QHBoxLayout()
        row.addWidget(label("Only files inside your music folders are ever touched.", "Hint"))
        row.addStretch(1)
        cancel = button("Cancel", None, None, self.reject)
        row.addWidget(cancel)
        ok_text = {"recycle": "Move to Recycle Bin", "quarantine": "Move to quarantine",
                   "permanent": "Delete permanently"}[method]
        self.ok = button(ok_text, "Danger" if method == "permanent" else "Primary", None, self.accept)
        row.addWidget(self.ok)
        lay.addLayout(row)
        cancel.setDefault(True)
        cancel.setFocus()
        if self.ack is not None:
            self.ok.setEnabled(False)
            self.ack.toggled.connect(self.ok.setEnabled)


class DeletionReportDialog(QDialog):
    def __init__(self, parent: QWidget | None, report: DeletionReport):
        super().__init__(parent)
        self.setModal(True)
        self.setMinimumWidth(560)
        p = theme.current()
        done = len(report.succeeded)
        failed = len(report.failed)
        verb = {"recycle": "moved to the Recycle Bin", "quarantine": "moved to quarantine",
                "permanent": "deleted permanently"}[report.method]
        self.setWindowTitle("Deletion finished")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)
        head = QHBoxLayout()
        ic = QLabel()
        ok = failed == 0 and not report.cancelled
        ic.setPixmap(icons.pixmap("check_circle" if ok else "warning", p.success if ok else p.warning, 28,
                                  self.devicePixelRatioF()))
        head.addWidget(ic)
        t = QLabel(f"{plural(done, 'file')} {verb}")
        t.setFont(theme.ui_font(14, QFont.Weight.Bold, display=True))
        head.addWidget(t, 1)
        lay.addLayout(head)
        lines = []
        if report.method != "quarantine":
            lines.append(f"Freed {format_size(report.bytes_freed)} of disk space.")
        else:
            lines.append(f"{format_size(report.bytes_freed)} moved to quarantine. Restore files from the "
                         "Quarantine tab, or delete them there to free the space.")
        if report.cancelled:
            lines.append(f"Stopped early: {plural(report.not_processed, 'file')} were not processed and remain "
                         "in the queue.")
        if failed:
            lines.append(f"{plural(failed, 'file')} could not be processed and remain in the queue:")
        lay.addWidget(label("\n".join(lines), "Muted", wrap=True))
        if failed:
            lst = QListWidget()
            lst.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            for tr, err in report.failed:
                it = QListWidgetItem(f"{tr.display_title} — {err}\n{tr.path}")
                it.setForeground(QColor(p.text))
                lst.addItem(it)
            lst.setMinimumHeight(160)
            lay.addWidget(lst)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(button("Done", "Primary", None, self.accept))
        lay.addLayout(row)
