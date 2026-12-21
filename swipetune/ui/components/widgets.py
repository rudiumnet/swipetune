"""Reusable widgets: themed icon buttons, round action buttons, seek bar,
stat cards, charts, empty states and toast notifications."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import (Property, QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer,
                            Signal, Slot)
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ...core.utils import format_ms
from .. import icons, theme


class _ThemeBus(QObject):
    changed = Signal()


_bus: _ThemeBus | None = None


def theme_bus() -> _ThemeBus:
    global _bus
    if _bus is None:
        _bus = _ThemeBus()
    return _bus


def label(text: str = "", name: str | None = None, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    return lb


def divider() -> QFrame:
    f = QFrame()
    f.setObjectName("Divider")
    f.setFrameShape(QFrame.Shape.NoFrame)
    return f


def button(text: str, kind: str | None = None, icon_name: str | None = None,
           on_click: Callable | None = None, tooltip: str = "") -> QPushButton:
    b = QPushButton(text)
    if kind:
        b.setObjectName(kind)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    if tooltip:
        b.setToolTip(tooltip)
    if icon_name:
        _IconBinder(b, icon_name, kind)
        b.setIconSize(QSize(16, 16))
    if on_click:
        b.clicked.connect(on_click)
    return b


class _IconBinder(QObject):
    """Re-tints a push button's icon on theme changes; dies with the button."""

    def __init__(self, btn: QPushButton, icon_name: str, kind: str | None):
        super().__init__(btn)
        self._btn = btn
        self._name = icon_name
        self._kind = kind
        self.apply()
        theme_bus().changed.connect(self.apply)

    @Slot()
    def apply(self) -> None:
        p = theme.current()
        col = "#ffffff" if self._kind in ("Primary", "Danger") else p.text
        self._btn.setIcon(icons.icon(self._name, col))


class IconButton(QToolButton):
    """Flat tool button with a theme-tinted vector icon."""

    def __init__(self, name: str, size: int = 20, tooltip: str = "", role: str = "muted",
                 checkable: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self._name = name
        self._size = size
        self._role = role
        self.setCheckable(checkable)
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setIconSize(QSize(size, size))
        self._apply()
        theme_bus().changed.connect(self._apply)

    def set_icon_name(self, name: str) -> None:
        if name != self._name:
            self._name = name
            self._apply()

    def set_role(self, role: str) -> None:
        self._role = role
        self._apply()

    def _apply(self) -> None:
        p = theme.current()
        base = getattr(p, self._role, p.muted)
        self.setIcon(icons.icon(self._name, base, active=p.text))


class NavButton(QPushButton):
    """Sidebar navigation entry with an icon and an optional count badge."""

    def __init__(self, text: str, icon_name: str, parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setObjectName("NavButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._icon_name = icon_name
        self._badge = ""
        self._badge_color: str | None = None
        self.setIconSize(QSize(19, 19))
        self.toggled.connect(lambda _: self._apply())
        self._apply()
        theme_bus().changed.connect(self._apply)

    def _apply(self) -> None:
        p = theme.current()
        self.setIcon(icons.icon(self._icon_name, p.accent if self.isChecked() else p.muted, active=p.text))

    def set_badge(self, text: str, color: str | None = None) -> None:
        self._badge = text
        self._badge_color = color
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._badge:
            return
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = theme.ui_font(8.5, QFont.Weight.DemiBold)
        painter.setFont(f)
        fm = QFontMetrics(f)
        w = max(22, fm.horizontalAdvance(self._badge) + 14)
        h = 20
        r = QRectF(self.width() - w - 10, (self.height() - h) / 2, w, h)
        col = QColor(self._badge_color or p.danger)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(col)
        painter.drawRoundedRect(r, h / 2, h / 2)
        painter.setPen(QColor("white"))
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, self._badge)


class RoundActionButton(QAbstractButton):
    """Large circular decision button (Delete / Skip / Keep / Undo)."""

    KIND = {
        "delete": ("x", "danger", 3.0),
        "keep": ("heart", "success", 2.0),
        "skip": ("skip", "neutral", 2.6),
        "undo": ("undo", "muted", 2.2),
    }

    def __init__(self, kind: str, diameter: int = 72, tooltip: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.kind = kind
        self._d = diameter
        self._hover = 0.0
        self._flash = 0.0
        self.setToolTip(tooltip)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(diameter + 16, diameter + 16)
        self._hover_anim = QPropertyAnimation(self, b"hoverLevel", self)
        self._hover_anim.setDuration(140)
        self._flash_anim = QPropertyAnimation(self, b"flashLevel", self)
        self._flash_anim.setDuration(420)
        self._flash_anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def _get_hover(self):
        return self._hover

    def _set_hover(self, v):
        self._hover = v
        self.update()

    hoverLevel = Property(float, _get_hover, _set_hover)

    def _get_flash(self):
        return self._flash

    def _set_flash(self, v):
        self._flash = v
        self.update()

    flashLevel = Property(float, _get_flash, _set_flash)

    def flash(self) -> None:
        self._flash_anim.stop()
        self._flash_anim.setStartValue(1.0)
        self._flash_anim.setEndValue(0.0)
        self._flash_anim.start()

    def enterEvent(self, e):
        self._hover_anim.stop()
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.start()

    def leaveEvent(self, e):
        self._hover_anim.stop()
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()

    def sizeHint(self):
        return QSize(self._d + 16, self._d + 16)

    def paintEvent(self, event):
        p = theme.current()
        icon_name, role, stroke = self.KIND[self.kind]
        color = QColor(getattr(p, role))
        enabled = self.isEnabled()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = 0.93 if self.isDown() else 1.0 + 0.04 * self._hover + 0.06 * self._flash
        d = self._d * scale
        c = QPointF(self.width() / 2, self.height() / 2)
        rect = QRectF(c.x() - d / 2, c.y() - d / 2, d, d)
        # glow
        if enabled and (self._hover > 0 or self._flash > 0):
            glow = QColor(color)
            glow.setAlphaF(0.18 * max(self._hover, self._flash))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            g = 6 * max(self._hover, self._flash)
            painter.drawEllipse(rect.adjusted(-g, -g, g, g))
        fill = QColor(p.surface2)
        if enabled:
            mix = 0.12 * self._hover + 0.35 * self._flash
            fill = QColor(
                int(fill.red() * (1 - mix) + color.red() * mix),
                int(fill.green() * (1 - mix) + color.green() * mix),
                int(fill.blue() * (1 - mix) + color.blue() * mix),
            )
        painter.setBrush(fill)
        ring = QColor(color if enabled else QColor(p.faint))
        ring.setAlphaF(0.45 + 0.55 * max(self._hover, self._flash) if enabled else 0.4)
        pen = QPen(ring)
        pen.setWidthF(2.0)
        painter.setPen(pen)
        painter.drawEllipse(rect.adjusted(1, 1, -1, -1))
        icon_col = color if enabled else QColor(p.faint)
        isz = int(d * (0.42 if self.kind in ("delete", "keep") else 0.4))
        pm = icons.pixmap(icon_name, icon_col, isz, self.devicePixelRatioF(), stroke)
        painter.drawPixmap(QRectF(c.x() - isz / 2, c.y() - isz / 2 + (1 if self.kind == "keep" else 0), isz, isz),
                           pm, QRectF(pm.rect()))


class SeekBar(QWidget):
    """Seek bar that highlights the preview window."""

    seekRequested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._duration = 0
        self._position = 0
        self._window: tuple[int, int] | None = None
        self._dragging = False
        self._drag_pos = 0
        self._hover = False
        self._hover_x = 0.0
        self.setMouseTracking(True)
        self.setMinimumHeight(22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_duration(self, ms: int) -> None:
        self._duration = max(0, int(ms))
        self.update()

    def set_position(self, ms: int) -> None:
        if not self._dragging:
            self._position = max(0, int(ms))
            self.update()

    def set_window(self, start: int, end: int) -> None:
        self._window = None if end is None or end < 0 else (start, end)
        self.update()

    def _x_to_ms(self, x: float) -> int:
        w = max(1, self.width() - 12)
        return int(max(0.0, min(1.0, (x - 6) / w)) * self._duration)

    def _ms_to_x(self, ms: int) -> float:
        if self._duration <= 0:
            return 6
        return 6 + (self.width() - 12) * max(0.0, min(1.0, ms / self._duration))

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._duration > 0:
            self._dragging = True
            self._drag_pos = self._x_to_ms(e.position().x())
            self._position = self._drag_pos
            self.update()

    def mouseMoveEvent(self, e):
        self._hover_x = e.position().x()
        if self._dragging:
            self._drag_pos = self._x_to_ms(e.position().x())
            self._position = self._drag_pos
        if self._duration > 0:
            self.setToolTip(format_ms(self._x_to_ms(e.position().x())))
        self.update()

    def mouseReleaseEvent(self, e):
        if self._dragging:
            self._dragging = False
            self.seekRequested.emit(self._drag_pos)

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = 6 if (self._hover or self._dragging) else 4
        y = self.height() / 2 - h / 2
        groove = QRectF(6, y, self.width() - 12, h)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(p.c("surface3"))
        painter.drawRoundedRect(groove, h / 2, h / 2)
        if self._duration > 0 and self._window:
            x1, x2 = self._ms_to_x(self._window[0]), self._ms_to_x(self._window[1])
            painter.setBrush(p.c("accent", 0.28))
            painter.drawRoundedRect(QRectF(x1, y, max(h, x2 - x1), h), h / 2, h / 2)
        x = self._ms_to_x(self._position)
        painter.setBrush(p.c("accent"))
        painter.drawRoundedRect(QRectF(6, y, max(h, x - 6), h), h / 2, h / 2)
        if self._duration > 0:
            r = 7 if (self._hover or self._dragging) else 5.5
            painter.setBrush(QColor("white"))
            painter.setPen(QPen(p.c("accent"), 2))
            painter.drawEllipse(QPointF(x, self.height() / 2), r, r)


class StatCard(QFrame):
    def __init__(self, title: str, icon_name: str = "", color_role: str = "accent", parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("Panel")
        self._icon_name = icon_name
        self._role = color_role
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        self._icon = QLabel()
        self._icon.setFixedSize(26, 26)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self._icon)
        self._title = label(title, "Muted")
        top.addWidget(self._title, 1)
        lay.addLayout(top)
        self._value = QLabel("–")
        self._value.setFont(theme.ui_font(19, QFont.Weight.Bold, display=True))
        lay.addWidget(self._value)
        self._sub = label("", "Faint")
        lay.addWidget(self._sub)
        self._apply()
        theme_bus().changed.connect(self._apply)

    def _apply(self):
        p = theme.current()
        col = getattr(p, self._role, p.accent)
        if self._icon_name:
            self._icon.setPixmap(icons.pixmap(self._icon_name, col, 18, self.devicePixelRatioF()))
        c = QColor(col)
        self._icon.setStyleSheet(f"background: rgba({c.red()},{c.green()},{c.blue()},0.16); border-radius: 8px;")

    def set(self, value: str, sub: str = "") -> None:
        self._value.setText(value)
        self._sub.setText(sub)
        self._sub.setVisible(bool(sub))


class Donut(QWidget):
    """Ring chart: segments are (value, color, label)."""

    def __init__(self, parent: QWidget | None = None, thickness: int = 18):
        super().__init__(parent)
        self._segments: list[tuple[float, QColor, str]] = []
        self._center = ""
        self._sub = ""
        self._thickness = thickness
        self.setMinimumSize(180, 180)

    def set_data(self, segments, center: str, sub: str = "") -> None:
        self._segments = list(segments)
        self._center = center
        self._sub = sub
        self.update()

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height()) - 8
        rect = QRectF((self.width() - side) / 2, (self.height() - side) / 2, side, side)
        t = self._thickness
        inner = rect.adjusted(t / 2, t / 2, -t / 2, -t / 2)
        pen = QPen(p.c("surface3"), t)
        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
        painter.setPen(pen)
        painter.drawArc(inner, 0, 360 * 16)
        total = sum(v for v, _, _ in self._segments)
        if total > 0:
            angle = 90 * 16
            gap = 2 * 16 if len([s for s in self._segments if s[0] > 0]) > 1 else 0
            for value, color, _ in self._segments:
                if value <= 0:
                    continue
                span = int(round(-360 * 16 * value / total))
                pen = QPen(color, t)
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                painter.setPen(pen)
                painter.drawArc(inner, angle - gap // 2 if gap else angle, span + (gap if span < -gap else 0))
                angle += span
        painter.setPen(p.c("text"))
        painter.setFont(theme.ui_font(20, QFont.Weight.Bold, display=True))
        r1 = QRectF(rect.left(), rect.center().y() - 26, rect.width(), 34)
        painter.drawText(r1, Qt.AlignmentFlag.AlignCenter, self._center)
        painter.setPen(p.c("muted"))
        painter.setFont(theme.ui_font(9))
        r2 = QRectF(rect.left(), rect.center().y() + 8, rect.width(), 20)
        painter.drawText(r2, Qt.AlignmentFlag.AlignCenter, self._sub)


class BarList(QWidget):
    """Horizontal bars: rows of (label, value, value_text, color)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._rows: list[tuple[str, float, str, QColor]] = []
        self.setMinimumHeight(40)

    def set_rows(self, rows) -> None:
        self._rows = list(rows)
        self.setMinimumHeight(max(40, len(self._rows) * 30))
        self.updateGeometry()
        self.update()

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._rows:
            return
        maxv = max((v for _, v, _, _ in self._rows), default=1) or 1
        label_w = 70
        value_w = 120
        row_h = 30
        font = theme.ui_font(9)
        for i, (name, value, text, color) in enumerate(self._rows):
            y = i * row_h
            painter.setFont(font)
            painter.setPen(p.c("muted"))
            painter.drawText(QRectF(0, y, label_w, row_h), Qt.AlignmentFlag.AlignVCenter, name)
            bar_w = self.width() - label_w - value_w - 12
            track = QRectF(label_w, y + row_h / 2 - 5, bar_w, 10)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(p.c("surface3"))
            painter.drawRoundedRect(track, 5, 5)
            fill = QRectF(track.left(), track.top(), max(10.0, bar_w * value / maxv), 10)
            painter.setBrush(color)
            painter.drawRoundedRect(fill, 5, 5)
            painter.setPen(p.c("text"))
            painter.drawText(QRectF(self.width() - value_w, y, value_w, row_h),
                             Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)


class StackedBar(QWidget):
    """One horizontal bar split into colored parts: (value, color)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._parts: list[tuple[float, QColor]] = []
        self.setFixedHeight(14)

    def set_parts(self, parts) -> None:
        self._parts = list(parts)
        self.update()

    def paintEvent(self, event):
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        path = QPainterPath()
        path.addRoundedRect(r, 7, 7)
        painter.setClipPath(path)
        painter.fillRect(r, p.c("surface3"))
        total = sum(v for v, _ in self._parts)
        if total <= 0:
            return
        x = 0.0
        for v, c in self._parts:
            w = self.width() * v / total
            painter.fillRect(QRectF(x, 0, w, self.height()), c)
            x += w


class EmptyState(QWidget):
    def __init__(self, icon_name: str, title: str, text: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._icon_name = icon_name
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(10)
        self._icon = QLabel()
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._icon.setFixedSize(84, 84)
        lay.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self.title = QLabel(title)
        self.title.setFont(theme.ui_font(17, QFont.Weight.Bold, display=True))
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self.title)
        self.text = label(text, "Muted", wrap=True)
        self.text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text.setFixedWidth(480)  # fixed width lets word-wrap compute the right height
        self.text.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Minimum)
        lay.addWidget(self.text, 0, Qt.AlignmentFlag.AlignHCenter)
        self.buttons = QHBoxLayout()
        self.buttons.setSpacing(10)
        self.buttons.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addSpacing(6)
        lay.addLayout(self.buttons)
        self._apply()
        theme_bus().changed.connect(self._apply)

    def _apply(self):
        p = theme.current()
        self._icon.setPixmap(icons.pixmap(self._icon_name, p.accent, 38, self.devicePixelRatioF(), 1.8))
        self._icon.setStyleSheet(f"background: {p.accent_soft}; border-radius: 42px;")

    def set_icon(self, name: str) -> None:
        self._icon_name = name
        self._apply()

    def add_button(self, b: QPushButton) -> QPushButton:
        self.buttons.addWidget(b)
        return b


class Toast(QFrame):
    """Transient notification shown at the bottom of the window."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 10, 10)
        lay.setSpacing(12)
        self._icon = QLabel()
        self._icon.setFixedSize(18, 18)
        lay.addWidget(self._icon)
        self._text = QLabel()
        self._text.setWordWrap(True)
        self._text.setMaximumWidth(420)
        lay.addWidget(self._text, 1)
        self._action = QPushButton()
        self._action.setObjectName("Ghost")
        self._action.setCursor(Qt.CursorShape.PointingHandCursor)
        self._action.hide()
        lay.addWidget(self._action)
        self._effect = QGraphicsOpacityEffect(self)
        self._effect.setOpacity(0)
        self.setGraphicsEffect(self._effect)
        self._anim = QPropertyAnimation(self._effect, b"opacity", self)
        self._anim.setDuration(180)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._callback: Callable | None = None
        self._action.clicked.connect(self._on_action)
        self.hide()

    def show_message(self, text: str, kind: str = "info", action: str | None = None,
                     callback: Callable | None = None, ms: int = 3800) -> None:
        p = theme.current()
        icon_name, role = {"success": ("check_circle", "success"), "warning": ("warning", "warning"),
                           "error": ("warning", "danger")}.get(kind, ("info", "accent"))
        self._icon.setPixmap(icons.pixmap(icon_name, getattr(p, role), 18, self.devicePixelRatioF()))
        self.setStyleSheet(f"#Toast {{ background: {p.surface3}; border: 1px solid {p.border}; border-radius: 12px; }}"
                           f"#Toast QPushButton#Ghost {{ color: {p.accent}; font-weight: 600; }}")
        self._text.setText(text)
        self._callback = callback
        self._action.setVisible(bool(action))
        if action:
            self._action.setText(action)
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        self._anim.stop()
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(1.0)
        self._anim.start()
        self._timer.start(ms)

    def _place(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self.adjustSize()
        w = min(self.sizeHint().width(), parent.width() - 40)
        self.resize(w, self.sizeHint().height())
        self.move(parent.width() - w - 28, parent.height() - self.height() - 24)

    def _on_action(self) -> None:
        cb = self._callback
        self.dismiss()
        if cb:
            cb()

    def dismiss(self) -> None:
        self._timer.stop()
        self._anim.stop()
        self._anim.setStartValue(self._effect.opacity())
        self._anim.setEndValue(0.0)
        try:
            self._anim.finished.disconnect()
        except (RuntimeError, TypeError):
            pass
        self._anim.finished.connect(lambda: self.hide() if self._effect.opacity() < 0.05 else None)
        self._anim.start()


def draw_pill(painter: QPainter, rect: QRectF, text: str, color: QColor, font: QFont | None = None) -> None:
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    bg = QColor(color)
    bg.setAlphaF(0.16)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(bg)
    painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
    painter.setBrush(color)
    dot = rect.height() * 0.28
    painter.drawEllipse(QPointF(rect.left() + 10, rect.center().y()), dot / 2 + 0.5, dot / 2 + 0.5)
    painter.setPen(color)
    painter.setFont(font or theme.ui_font(8.5, QFont.Weight.DemiBold))
    painter.drawText(rect.adjusted(18, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)
    painter.restore()
