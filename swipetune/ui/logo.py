"""The SwipeTune logo, drawn in code so it is crisp at every size.

Also used by ``tools/make_icon.py`` to produce the Windows .ico file.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPixmap

from . import icons


def logo_image(size: int, accent: str = "#8B5CF6", accent2: str = "#D946EF") -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    s = float(size)
    bg = QPainterPath()
    bg.addRoundedRect(QRectF(0, 0, s, s), s * 0.24, s * 0.24)
    g = QLinearGradient(0, 0, s, s)
    g.setColorAt(0, QColor(accent))
    g.setColorAt(1, QColor(accent2))
    p.fillPath(bg, g)
    # subtle top highlight
    hl = QLinearGradient(0, 0, 0, s)
    hl.setColorAt(0, QColor(255, 255, 255, 60))
    hl.setColorAt(0.5, QColor(255, 255, 255, 0))
    p.fillPath(bg, hl)

    cw, ch = s * 0.42, s * 0.56
    card = QRectF(-cw / 2, -ch / 2, cw, ch)
    # back card
    p.save()
    p.translate(QPointF(s * 0.45, s * 0.52))
    p.rotate(-14)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 95))
    p.drawRoundedRect(card, s * 0.07, s * 0.07)
    p.restore()
    # front card
    p.save()
    p.translate(QPointF(s * 0.55, s * 0.5))
    p.rotate(10)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(0, 0, 0, 40))
    p.drawRoundedRect(card.translated(s * 0.012, s * 0.02), s * 0.07, s * 0.07)
    p.setBrush(QColor("white"))
    p.drawRoundedRect(card, s * 0.07, s * 0.07)
    glyph = int(cw * 0.66)
    pm = icons.pixmap("note", QColor(accent), glyph, 1.0, stroke=2.4 if size >= 48 else 2.8)
    p.drawPixmap(QRectF(-glyph / 2, -glyph / 2, glyph, glyph), pm, QRectF(pm.rect()))
    p.restore()
    p.end()
    return img


def logo_pixmap(size: int, dpr: float = 1.0, accent: str = "#8B5CF6", accent2: str = "#D946EF") -> QPixmap:
    pm = QPixmap.fromImage(logo_image(int(size * dpr), accent, accent2))
    pm.setDevicePixelRatio(dpr)
    return pm
