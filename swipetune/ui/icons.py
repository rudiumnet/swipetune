"""Built-in vector icon set (drawn as SVG, tinted at runtime).

All icons use a 24x24 grid and ``currentColor`` so they can be rendered in
any theme color. Rendering is cached per (name, color, size, scale).
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

_STROKE = ('fill="none" stroke="currentColor" stroke-width="{w}" stroke-linecap="round" '
           'stroke-linejoin="round"')

ICONS: dict[str, str] = {
    "review": '<rect x="7" y="3" width="13" height="17" rx="2.5"/><path d="M4 6.5v12A2.5 2.5 0 0 0 6.5 21H15"/>'
              '<path d="M11 9.5l2.2 2.2L17 8"/>',
    "library": '<path d="M4 5h10M4 10h10M4 15h6"/><path d="M15.5 19.5V9l5-1.5"/><circle cx="13" cy="19.5" r="2.5"/>',
    "duplicates": '<rect x="8.5" y="8.5" width="12" height="12" rx="2.5"/>'
                  '<path d="M15.5 8.5V6A2.5 2.5 0 0 0 13 3.5H6A2.5 2.5 0 0 0 3.5 6v7A2.5 2.5 0 0 0 6 15.5h2.5"/>',
    "trash": '<path d="M4 6.5h16M9.5 6.5V4.8c0-.7.5-1.3 1.2-1.3h2.6c.7 0 1.2.6 1.2 1.3v1.7"/>'
             '<path d="M18.5 6.5l-.8 12.3a2 2 0 0 1-2 1.9H8.3a2 2 0 0 1-2-1.9L5.5 6.5"/><path d="M10 11v5.5M14 11v5.5"/>',
    "stats": '<path d="M4 20V11M9.5 20V5M15 20v-6M20.5 20V9"/>',
    "settings": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.3"/><circle cx="9" cy="17" r="2.3"/>',
    "play": '<path d="M7.5 4.8v14.4a1 1 0 0 0 1.5.86l11.6-7.2a1 1 0 0 0 0-1.72L9 3.94a1 1 0 0 0-1.5.86z" '
            'fill="currentColor" stroke="none"/>',
    "pause": '<rect x="6" y="4.5" width="4.2" height="15" rx="1.3" fill="currentColor" stroke="none"/>'
             '<rect x="13.8" y="4.5" width="4.2" height="15" rx="1.3" fill="currentColor" stroke="none"/>',
    "replay": '<path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1L3.5 8.4"/><path d="M3.5 3.5v4.9h4.9"/>',
    "forward": '<path d="M4 6.5l7 5.5-7 5.5zM12.5 6.5l7 5.5-7 5.5z" fill="currentColor" stroke="none"/>',
    "back": '<path d="M20 6.5L13 12l7 5.5zM11.5 6.5L4.5 12l7 5.5z" fill="currentColor" stroke="none"/>',
    "volume": '<path d="M11 5.5L6.5 9H3.5v6h3l4.5 3.5z" fill="currentColor"/><path d="M15.5 9a4.2 4.2 0 0 1 0 6M18.5 6a8.5 8.5 0 0 1 0 12"/>',
    "mute": '<path d="M11 5.5L6.5 9H3.5v6h3l4.5 3.5z" fill="currentColor"/><path d="M16 9.5l5 5M21 9.5l-5 5"/>',
    "x": '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    "heart": '<path d="M12 20.3s-7.8-4.6-7.8-10.6A4.4 4.4 0 0 1 12 7a4.4 4.4 0 0 1 7.8 2.7c0 6-7.8 10.6-7.8 10.6z" '
             'fill="currentColor" stroke="none"/>',
    "skip": '<path d="M7 6.5l5 5 5-5M7 12.5l5 5 5-5"/>',
    "undo": '<path d="M9 14.5l-5-5 5-5"/><path d="M4 9.5h10.5a5.5 5.5 0 0 1 0 11H11"/>',
    "folder": '<path d="M3.5 7A2 2 0 0 1 5.5 5h3.8l2 2.2h7.2a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>',
    "folder_plus": '<path d="M3.5 7A2 2 0 0 1 5.5 5h3.8l2 2.2h7.2a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z"/>'
                   '<path d="M12 10.5v5M9.5 13h5"/>',
    "search": '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M20 20l-4.6-4.6"/>',
    "refresh": '<path d="M20 12a8 8 0 0 1-14.3 4.9L4 15M4 12a8 8 0 0 1 14.3-4.9L20 9"/><path d="M20 4.5V9h-4.5M4 19.5V15h4.5"/>',
    "shuffle": '<path d="M16 4h4v4M4 19.5l16-15.5M20 16v4h-4M14.5 14.5L20 20M4 4.5l5 5"/>',
    "note": '<path d="M9 18V5.5l11-2v12.5"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>',
    "headphones": '<path d="M3.5 17.5v-5a8.5 8.5 0 0 1 17 0v5"/>'
                  '<rect x="3.5" y="14" width="4.5" height="6.5" rx="1.6"/><rect x="16" y="14" width="4.5" height="6.5" rx="1.6"/>',
    "warning": '<path d="M10.3 4.2L2.6 17.6A2 2 0 0 0 4.3 20.5h15.4a2 2 0 0 0 1.7-2.9L13.7 4.2a2 2 0 0 0-3.4 0z"/>'
               '<path d="M12 9.5v4M12 17.2v.1"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "check_circle": '<circle cx="12" cy="12" r="8.5"/><path d="M8.3 12.2l2.6 2.6 5-5.2"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "minus": '<path d="M5 12h14"/>',
    "more": '<circle cx="5.5" cy="12" r="1.4" fill="currentColor"/><circle cx="12" cy="12" r="1.4" fill="currentColor"/>'
            '<circle cx="18.5" cy="12" r="1.4" fill="currentColor"/>',
    "shield": '<path d="M12 21s7.5-3.6 7.5-9.6V5.6L12 3 4.5 5.6v5.8C4.5 17.4 12 21 12 21z"/>',
    "restore": '<path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1L3.5 8.4"/><path d="M3.5 3.5v4.9h4.9"/><path d="M12 8v4.5l3 2"/>',
    "disk": '<path d="M21 12.5H3M5.8 5.5h12.4L21 12.5v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-5z"/><path d="M7 16h.01M10.5 16h.01"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    "open": '<path d="M14 4.5h5.5V10M19.5 4.5L11 13"/><path d="M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10"/>',
    "list": '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M4.5 6h.01M4.5 12h.01M4.5 18h.01"/>',
    "keyboard": '<rect x="2.5" y="6" width="19" height="12" rx="2.5"/><path d="M6.5 10h.01M10 10h.01M14 10h.01M17.5 10h.01M8 14h8"/>',
    "palette": '<circle cx="12" cy="12" r="8.5"/><circle cx="8.5" cy="10" r="1.2" fill="currentColor"/>'
               '<circle cx="12" cy="7.5" r="1.2" fill="currentColor"/><circle cx="15.5" cy="10" r="1.2" fill="currentColor"/>'
               '<path d="M12 20.5c-1.5 0-2-1-2-2s1-2 2.5-2h2.2a3.3 3.3 0 0 0 3.3-3.3"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5M12 7.8v.1"/>',
    "sparkle": '<path d="M12 3.5l1.9 5.1 5.1 1.9-5.1 1.9L12 17.5l-1.9-5.1L5 10.5l5.1-1.9z"/><path d="M19 16l.7 1.8 1.8.7-1.8.7L19 21l-.7-1.8-1.8-.7 1.8-.7z"/>',
}


def svg_for(name: str, color: str, stroke: float = 2.0) -> bytes:
    body = ICONS.get(name, ICONS["note"]).replace("currentColor", color)
    attrs = _STROKE.format(w=stroke).replace("currentColor", color)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" {attrs}>{body}</svg>').encode()


_cache: dict[tuple, QPixmap] = {}


def pixmap(name: str, color: QColor | str, size: int = 20, scale: float = 2.0, stroke: float = 2.0) -> QPixmap:
    col = QColor(color).name(QColor.NameFormat.HexArgb) if not isinstance(color, str) else QColor(color).name(
        QColor.NameFormat.HexArgb)
    key = (name, col, size, scale, stroke)
    pm = _cache.get(key)
    if pm is not None:
        return pm
    qc = QColor(col)
    hexcol = qc.name()
    px = max(1, int(round(size * scale)))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    renderer = QSvgRenderer(QByteArray(svg_for(name, hexcol, stroke)))
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setOpacity(qc.alphaF())
    renderer.render(painter, QRectF(0, 0, px, px))
    painter.end()
    pm.setDevicePixelRatio(scale)
    if len(_cache) > 600:
        _cache.clear()
    _cache[key] = pm
    return pm


class _TintedEngine(QIconEngine):
    def __init__(self, name: str, color: str, active: str | None, stroke: float):
        super().__init__()
        self._name, self._color, self._active, self._stroke = name, color, active, stroke

    def paint(self, painter: QPainter, rect, mode, state):
        color = self._color
        if mode == QIcon.Mode.Disabled:
            c = QColor(color)
            c.setAlphaF(0.35)
            color = c.name(QColor.NameFormat.HexArgb)
        elif mode in (QIcon.Mode.Active, QIcon.Mode.Selected) and self._active:
            color = self._active
        scale = painter.device().devicePixelRatioF() if painter.device() else 1.0
        pm = pixmap(self._name, color, max(rect.width(), rect.height()), max(scale, 1.0) * 1.0, self._stroke)
        painter.drawPixmap(rect, pm)

    def pixmap(self, size: QSize, mode, state):
        pm = QPixmap(size)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        self.paint(p, pm.rect(), mode, state)
        p.end()
        return pm

    def clone(self):
        return _TintedEngine(self._name, self._color, self._active, self._stroke)


def icon(name: str, color: QColor | str, active: QColor | str | None = None, stroke: float = 2.0) -> QIcon:
    c = QColor(color).name(QColor.NameFormat.HexArgb)
    a = QColor(active).name(QColor.NameFormat.HexArgb) if active is not None else None
    return QIcon(_TintedEngine(name, c, a, stroke))
