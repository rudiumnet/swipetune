"""Small styled dialogs: confirm and inform."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import icons, theme
from ..components.widgets import button, label


class MessageDialog(QDialog):
    def __init__(self, parent: QWidget | None, title: str, text: str, ok_text: str = "OK",
                 cancel_text: str | None = "Cancel", danger: bool = False, icon_name: str | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(440)
        p = theme.current()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 22, 24, 18)
        lay.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(12)
        ic = QLabel()
        ic.setFixedSize(40, 40)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        role = "danger" if danger else "accent"
        ic.setPixmap(icons.pixmap(icon_name or ("warning" if danger else "info"), getattr(p, role), 22,
                                  self.devicePixelRatioF()))
        col = getattr(p, role)
        from PySide6.QtGui import QColor

        c = QColor(col)
        ic.setStyleSheet(f"background: rgba({c.red()},{c.green()},{c.blue()},0.15); border-radius: 20px;")
        head.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        tl = QLabel(title)
        tl.setFont(theme.ui_font(13, QFont.Weight.Bold, display=True))
        tl.setWordWrap(True)
        head.addWidget(tl, 1)
        lay.addLayout(head)
        body = label(text, "Muted", wrap=True)
        body.setTextFormat(Qt.TextFormat.PlainText)
        lay.addWidget(body)
        lay.addSpacing(6)
        row = QHBoxLayout()
        row.addStretch(1)
        if cancel_text:
            cancel = button(cancel_text, None, None, self.reject)
            row.addWidget(cancel)
        ok = button(ok_text, "Danger" if danger else "Primary", None, self.accept)
        ok.setDefault(not danger)
        row.addWidget(ok)
        lay.addLayout(row)
        if danger and cancel_text:
            cancel.setDefault(True)
            cancel.setFocus()


def confirm(parent: QWidget | None, title: str, text: str, ok_text: str = "OK", danger: bool = False) -> bool:
    return MessageDialog(parent, title, text, ok_text, "Cancel", danger).exec() == QDialog.DialogCode.Accepted


def inform(parent: QWidget | None, title: str, text: str, icon_name: str = "info") -> None:
    MessageDialog(parent, title, text, "OK", None, False, icon_name).exec()
