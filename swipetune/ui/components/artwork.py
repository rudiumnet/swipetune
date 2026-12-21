"""Artwork loading (from the cache) and generated placeholder covers."""

from __future__ import annotations

import hashlib
import math
from collections import OrderedDict

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
                           QRadialGradient)

from ...music.artwork import artwork_path
from ...music.models import Track
from .. import icons


def _hue_for(text: str) -> int:
    h = int(hashlib.md5(text.encode("utf-8", "ignore")).hexdigest()[:6], 16)
    # Stay inside the violet / indigo / magenta family of the visual identity.
    return 250 + h % 75


def placeholder_image(seed: str, size: int) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    hue = _hue_for(seed or "?")
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor.fromHsv(hue % 360, 150, 210))
    grad.setColorAt(0.55, QColor.fromHsv((hue + 25) % 360, 175, 120))
    grad.setColorAt(1.0, QColor.fromHsv((hue + 45) % 360, 190, 55))
    p.fillRect(QRectF(0, 0, size, size), grad)
    # soft light
    glow = QRadialGradient(QPointF(size * 0.25, size * 0.2), size * 0.7)
    glow.setColorAt(0, QColor(255, 255, 255, 70))
    glow.setColorAt(1, QColor(255, 255, 255, 0))
    p.fillRect(QRectF(0, 0, size, size), glow)
    # vinyl rings
    c = QPointF(size * 0.78, size * 0.82)
    for i in range(9):
        r = size * (0.18 + i * 0.07)
        pen = QPen(QColor(255, 255, 255, 26 if i % 2 else 16))
        pen.setWidthF(max(1.0, size / 160))
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, r, r)
    # note glyph
    glyph = icons.pixmap("note", QColor(255, 255, 255, 225), int(size * 0.34), 1.0, stroke=1.6)
    p.drawPixmap(int(size * 0.33), int(size * 0.3), glyph)
    p.end()
    return img


def blur_backdrop(src: QPixmap | QImage, size: int = 64) -> QImage:
    """A cheap, smooth blur: downscale a lot, then let the painter upscale smoothly."""
    img = src.toImage() if isinstance(src, QPixmap) else src
    small = img.scaled(16, 16, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return small.scaled(size, size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)


def rounded(pm: QPixmap, radius: float) -> QPixmap:
    out = QPixmap(pm.size())
    out.setDevicePixelRatio(pm.devicePixelRatio())
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    w = pm.width() / pm.devicePixelRatio()
    h = pm.height() / pm.devicePixelRatio()
    path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(path)
    p.drawPixmap(0, 0, pm)
    p.end()
    return out


class ArtworkProvider:
    """Caches decoded artwork for the UI thread."""

    def __init__(self, max_large: int = 24, max_thumbs: int = 800):
        self._large: OrderedDict[str, QImage | None] = OrderedDict()
        self._thumbs: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._placeholders: dict[tuple, QImage] = {}
        self._max_large = max_large
        self._max_thumbs = max_thumbs

    @staticmethod
    def seed(track: Track) -> str:
        return f"{track.album or ''}|{track.display_artist}" if track.album else track.display_title

    def large(self, track: Track) -> QImage | None:
        key = track.artwork_key
        if not key:
            return None
        if key in self._large:
            self._large.move_to_end(key)
            return self._large[key]
        img = QImage(str(artwork_path(key)))
        result = None if img.isNull() else img
        self._large[key] = result
        while len(self._large) > self._max_large:
            self._large.popitem(last=False)
        return result

    def image_or_placeholder(self, track: Track, size: int = 640) -> tuple[QImage, bool]:
        img = self.large(track)
        if img is not None:
            return img, True
        return self.placeholder(self.seed(track), size), False

    def placeholder(self, seed: str, size: int) -> QImage:
        k = (seed, size)
        img = self._placeholders.get(k)
        if img is None:
            img = placeholder_image(seed, size)
            if len(self._placeholders) > 200:
                self._placeholders.clear()
            self._placeholders[k] = img
        return img

    def thumb(self, track: Track, size: int, dpr: float = 1.0, radius: float = 6.0) -> QPixmap:
        k = (track.artwork_key or "ph:" + self.seed(track), size, dpr, radius)
        pm = self._thumbs.get(k)
        if pm is not None:
            self._thumbs.move_to_end(k)
            return pm
        px = int(math.ceil(size * dpr))
        img = None
        if track.artwork_key:
            p = artwork_path(track.artwork_key, thumb=True)
            img = QImage(str(p))
            if img.isNull():
                img = QImage(str(artwork_path(track.artwork_key)))
            if img.isNull():
                img = None
        if img is None:
            img = self.placeholder(self.seed(track), 96)
        img = img.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                         Qt.TransformationMode.SmoothTransformation)
        if img.width() != px or img.height() != px:
            img = img.copy((img.width() - px) // 2, (img.height() - px) // 2, px, px)
        pm = QPixmap.fromImage(img)
        pm.setDevicePixelRatio(dpr)
        if radius:
            pm = rounded(pm, radius)
        self._thumbs[k] = pm
        while len(self._thumbs) > self._max_thumbs:
            self._thumbs.popitem(last=False)
        return pm

    def clear(self) -> None:
        self._large.clear()
        self._thumbs.clear()
        self._placeholders.clear()


_provider: ArtworkProvider | None = None


def provider() -> ArtworkProvider:
    global _provider
    if _provider is None:
        _provider = ArtworkProvider()
    return _provider
