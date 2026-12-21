"""The swipe card stage on the Review page.

Everything on the stage is painted by hand so cards can be rotated, scaled,
stacked and thrown off-screen smoothly:

* drag right = Keep, left = Delete, down = Skip (with KEEP/DELETE/SKIP stamps)
* the next song's card waits behind the current one and grows as you drag
* keyboard/button decisions use the same fly-out animation
* undo flies the card back in from the side it left
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QRadialGradient)
from PySide6.QtWidgets import QSizePolicy, QWidget

from ...core.utils import format_duration, format_size
from ...music.models import Track
from .. import icons, theme
from .artwork import blur_backdrop, provider

ASPECT = 0.75  # card width / height


@dataclass
class CardData:
    track: Track
    art: QImage
    has_art: bool
    backdrop: QImage
    glow: QColor
    error: str | None = None

    @classmethod
    def from_track(cls, track: Track) -> "CardData":
        art, has_art = provider().image_or_placeholder(track, 640)
        backdrop = blur_backdrop(art, 48)
        avg = art.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)
        h, s, v, _ = avg.getHsv()
        glow = QColor.fromHsv(max(0, h), min(255, int(s * 1.2) + 30), max(140, v))
        return cls(track, art, has_art, backdrop, glow, track.play_error)


@dataclass
class _Flyer:
    data: CardData
    start: QPointF
    end: QPointF
    angle0: float
    angle1: float
    action: str
    t: float = 0.0
    anim: QVariantAnimation | None = None


class CardStage(QWidget):
    decisionRequested = Signal(str)
    clicked = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(300, 380)
        self.setMouseTracking(True)
        self._current: CardData | None = None
        self._next: CardData | None = None
        self._offset = QPointF(0, 0)
        self._angle_extra = 0.0
        self._rise = 1.0
        self._flyers: list[_Flyer] = []
        self._dragging = False
        self._press = QPointF()
        self._press_time = 0.0
        self._samples: list[tuple[float, QPointF]] = []
        self.animation_factor = 1.0
        self.artwork_mode = "blur"  # blur | plain | hidden
        self.enabled_gestures = True

        self._snap = QVariantAnimation(self)
        self._snap.valueChanged.connect(self._on_snap)
        self._rise_anim = QVariantAnimation(self)
        self._rise_anim.valueChanged.connect(self._on_rise)

    # -- public API ----------------------------------------------------------------
    @property
    def current(self) -> CardData | None:
        return self._current

    def set_cards(self, current: CardData | None, nxt: CardData | None, rise: bool = False,
                  enter_from: str | None = None) -> None:
        self._snap.stop()
        self._current = current
        self._next = nxt
        self._offset = QPointF(0, 0)
        self._angle_extra = 0.0
        if enter_from and current is not None and self.animation_factor > 0:
            start = self._off_screen(enter_from)
            self._animate_offset(start, QPointF(0, 0), 380, QEasingCurve.Type.OutCubic)
        if rise and self.animation_factor > 0:
            self._rise_anim.stop()
            self._rise_anim.setStartValue(0.0)
            self._rise_anim.setEndValue(1.0)
            self._rise_anim.setDuration(int(280 * self.animation_factor))
            self._rise_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._rise_anim.start()
        else:
            self._rise = 1.0
        self.update()

    def update_current(self, data: CardData) -> None:
        """Refresh the current card's content without animation (e.g. error badge)."""
        self._current = data
        self.update()

    def fly_out(self, action: str) -> None:
        """Throw the current card off the stage in the direction of *action*."""
        if self._current is None:
            return
        data = self._current
        self._current = None
        self._snap.stop()
        if self.animation_factor <= 0:
            self._offset = QPointF(0, 0)
            self.update()
            return
        start = QPointF(self._offset)
        end = self._off_screen(action, from_offset=start)
        angle0 = self._angle_for(start)
        angle1 = {"keep": 24.0, "delete": -24.0}.get(action, angle0 * 0.5)
        fl = _Flyer(data, start, end, angle0, angle1, action)
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(int(340 * self.animation_factor))
        anim.setEasingCurve(QEasingCurve.Type.InOutQuad if start.manhattanLength() < 5 else QEasingCurve.Type.OutQuad)

        def step(v, f=fl):
            f.t = float(v)
            self.update()

        def done(f=fl):
            if f in self._flyers:
                self._flyers.remove(f)
            self.update()

        anim.valueChanged.connect(step)
        anim.finished.connect(done)
        fl.anim = anim
        self._flyers.append(fl)
        self._offset = QPointF(0, 0)
        anim.start()

    def finish_animations(self) -> None:
        for f in list(self._flyers):
            if f.anim:
                f.anim.stop()
        self._flyers.clear()
        self._rise_anim.stop()
        self._rise = 1.0
        self.update()

    # -- geometry ------------------------------------------------------------------
    def card_size(self) -> tuple[float, float]:
        p = theme.current()
        max_h = 520 if p.compact else 600
        avail_h = self.height() - 40
        avail_w = self.width() - 40
        if self.artwork_mode == "hidden":
            w = min(avail_w, 440)
            return w, min(avail_h, max(165.0, w * 0.37))
        h = max(200.0, min(avail_h, max_h))
        w = h * ASPECT
        if w > avail_w:
            w = avail_w
            h = w / ASPECT
        return w, h

    def card_rect(self) -> QRectF:
        w, h = self.card_size()
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2 - 6, w, h)

    def _off_screen(self, action: str, from_offset: QPointF | None = None) -> QPointF:
        w, h = self.card_size()
        base = from_offset or QPointF(0, 0)
        if action == "keep":
            return QPointF(self.width() / 2 + w, base.y() + 30)
        if action == "delete":
            return QPointF(-(self.width() / 2 + w), base.y() + 30)
        return QPointF(base.x() * 0.5, self.height() / 2 + h)

    def _angle_for(self, offset: QPointF) -> float:
        w, _ = self.card_size()
        return max(-18.0, min(18.0, offset.x() / max(1.0, w) * 22.0))

    # -- animations -------------------------------------------------------------------
    def _animate_offset(self, start: QPointF, end: QPointF, ms: int, curve) -> None:
        self._snap.stop()
        self._snap.setStartValue(start)
        self._snap.setEndValue(end)
        self._snap.setDuration(max(1, int(ms * self.animation_factor)))
        self._snap.setEasingCurve(curve)
        self._offset = start
        self._snap.start()

    def _on_snap(self, v) -> None:
        self._offset = QPointF(v)
        self.update()

    def _on_rise(self, v) -> None:
        self._rise = float(v)
        self.update()

    # -- mouse ---------------------------------------------------------------------------
    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or self._current is None:
            return
        if not self.card_rect().contains(e.position()):
            return
        self._snap.stop()
        self._dragging = True
        self._press = e.position() - self._offset
        self._press_time = time.monotonic()
        self._samples = [(self._press_time, e.position())]
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._dragging:
            if not self.enabled_gestures:
                return
            d = e.position() - self._press
            if d.y() < 0:
                d.setY(d.y() * 0.35)  # resist upward drags
            self._offset = d
            now = time.monotonic()
            self._samples.append((now, e.position()))
            self._samples = [s for s in self._samples if now - s[0] < 0.12]
            self.update()
        else:
            inside = self._current is not None and self.card_rect().contains(e.position())
            self.setCursor(Qt.CursorShape.OpenHandCursor if inside else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, e):
        if not self._dragging:
            return
        self._dragging = False
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        moved = self._offset.manhattanLength()
        if moved < 6 and time.monotonic() - self._press_time < 0.35:
            self._offset = QPointF(0, 0)
            self.update()
            self.clicked.emit()
            return
        w, h = self.card_size()
        dx, dy = self._offset.x(), self._offset.y()
        vx = 0.0
        if len(self._samples) >= 2:
            (t0, p0), (t1, p1) = self._samples[0], self._samples[-1]
            if t1 > t0:
                vx = (p1.x() - p0.x()) / ((t1 - t0) * 1000)
        action = None
        thr = w * 0.32
        if dx > thr or (vx > 0.9 and dx > 40):
            action = "keep"
        elif dx < -thr or (vx < -0.9 and dx < -40):
            action = "delete"
        elif dy > h * 0.22 and dy > abs(dx):
            action = "skip"
        if action and self.enabled_gestures:
            self.decisionRequested.emit(action)
        else:
            self._animate_offset(QPointF(self._offset), QPointF(0, 0), 320, QEasingCurve.Type.OutBack)

    # -- painting ------------------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
                               | QPainter.RenderHint.TextAntialiasing)
        rect = self.card_rect()
        center = rect.center()
        w, h = rect.width(), rect.height()

        # Ambient glow in the current artwork's color.
        if self._current is not None:
            glow = QColor(self._current.glow)
            glow.setAlphaF(0.30 if theme.current().dark else 0.22)
            radius = min(self.width(), self.height()) * 0.5
            g = QRadialGradient(center, radius)
            g.setColorAt(0.0, glow)
            mid = QColor(glow)
            mid.setAlphaF(glow.alphaF() * 0.35)
            g.setColorAt(0.6, mid)
            glow.setAlphaF(0.0)
            g.setColorAt(1.0, glow)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(g)
            painter.drawEllipse(center, radius, radius)

        drag = min(1.0, math.hypot(self._offset.x(), self._offset.y()) / max(1.0, w * 0.55))
        if self._next is not None:
            if self._rise < 1:
                k, opacity = 0.0, self._rise  # a fresh card fades in at the back
            else:
                k, opacity = (drag if self._current is not None else 1.0), 1.0
            scale = 0.93 + 0.05 * k
            self._paint_card(painter, self._next, center + QPointF(0, 22 * (1 - k)), 0.0, scale,
                             opacity=opacity, dim=0.45 * (1 - k))

        if self._current is not None:
            r = self._rise
            scale = 0.93 + 0.07 * r
            pos = center + QPointF(0, 22 * (1 - r)) + self._offset
            angle = self._angle_for(self._offset)
            stamp, strength = self._stamp_for(self._offset, w, h)
            self._paint_card(painter, self._current, pos, angle, scale, opacity=1.0, dim=0.45 * (1 - r),
                             stamp=stamp, strength=strength)

        for f in self._flyers:
            t = f.t
            pos = center + f.start + (f.end - f.start) * t
            angle = f.angle0 + (f.angle1 - f.angle0) * t
            self._paint_card(painter, f.data, pos, angle, 1.0, opacity=max(0.0, 1.0 - t * 0.7),
                             stamp=f.action, strength=1.0)

    @staticmethod
    def _stamp_for(off: QPointF, w: float, h: float) -> tuple[str | None, float]:
        dx, dy = off.x(), off.y()
        if dy > abs(dx) and dy > 8:
            return "skip", min(1.0, dy / (h * 0.22))
        if dx > 8:
            return "keep", min(1.0, dx / (w * 0.32))
        if dx < -8:
            return "delete", min(1.0, -dx / (w * 0.32))
        return None, 0.0

    def _paint_card(self, p: QPainter, data: CardData, pos: QPointF, angle: float, scale: float,
                    opacity: float = 1.0, dim: float = 0.0, stamp: str | None = None, strength: float = 0.0):
        pal = theme.current()
        w, h = self.card_size()
        radius = 24.0
        p.save()
        p.setOpacity(opacity)
        p.translate(pos)
        p.rotate(angle)
        p.scale(scale, scale)
        r = QRectF(-w / 2, -h / 2, w, h)

        # Soft shadow
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(7):
            a = 0.055 if pal.dark else 0.03
            p.setBrush(QColor(0, 0, 0, int(255 * a)))
            spread = 2 + i * 3
            p.drawRoundedRect(r.adjusted(-spread, -spread + 10, spread, spread + 12), radius + spread, radius + spread)

        clip = QPainterPath()
        clip.addRoundedRect(r, radius, radius)
        p.setClipPath(clip)

        hidden = self.artwork_mode == "hidden"
        if self.artwork_mode == "blur" and not hidden:
            p.drawImage(r, data.backdrop)
            ov = QLinearGradient(r.topLeft(), r.bottomLeft())
            if pal.dark:
                ov.setColorAt(0, QColor(12, 10, 18, 110))
                ov.setColorAt(0.55, QColor(12, 10, 18, 170))
                ov.setColorAt(1, QColor(12, 10, 18, 235))
            else:
                ov.setColorAt(0, QColor(255, 255, 255, 120))
                ov.setColorAt(0.6, QColor(255, 255, 255, 190))
                ov.setColorAt(1, QColor(255, 255, 255, 235))
            p.fillRect(r, ov)
        else:
            bg = QLinearGradient(r.topLeft(), r.bottomRight())
            bg.setColorAt(0, pal.c("surface2"))
            bg.setColorAt(1, pal.c("surface"))
            p.fillRect(r, bg)
            if hidden:
                accent = QLinearGradient(r.topLeft(), r.topRight())
                accent.setColorAt(0, pal.c("accent", 0.35))
                accent.setColorAt(1, QColor(pal.accent2))
                p.fillRect(QRectF(r.left(), r.top(), r.width(), 6), accent)

        if pal.dark or self.artwork_mode != "blur":
            title_col = QColor("white") if pal.dark else pal.c("text")
            sub_col = QColor(255, 255, 255, 190) if pal.dark else pal.c("muted")
            faint_col = QColor(255, 255, 255, 130) if pal.dark else pal.c("faint")
            chip_bg = QColor(255, 255, 255, 24) if pal.dark else QColor(0, 0, 0, 14)
        else:
            title_col, sub_col, faint_col = pal.c("text"), pal.c("muted"), pal.c("faint")
            chip_bg = QColor(0, 0, 0, 16)

        m = 14.0
        if hidden:
            text_top = r.top() + 30
        else:
            side = w - 2 * m
            art_rect = QRectF(r.left() + m, r.top() + m, side, side)
            p.save()
            ap = QPainterPath()
            ap.addRoundedRect(art_rect, 16, 16)
            p.setClipPath(ap, Qt.ClipOperation.IntersectClip)
            img = data.art
            s = min(img.width(), img.height())
            src = QRectF((img.width() - s) / 2, (img.height() - s) / 2, s, s)
            p.drawImage(art_rect, img, src)
            p.restore()
            p.setPen(QPen(QColor(255, 255, 255, 20), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(art_rect.adjusted(0.5, 0.5, -0.5, -0.5), 16, 16)
            if data.error:
                self._error_badge(p, art_rect, data.error)
            text_top = art_rect.bottom() + max(10.0, h * 0.028)

        # Text block
        base = max(0.75, min(1.1, h / 560))
        pad = 22.0
        tw = w - 2 * pad
        title_font = theme.ui_font(17 * base, QFont.Weight.Bold, display=True)
        artist_font = theme.ui_font(11.5 * base, QFont.Weight.Medium)
        album_font = theme.ui_font(9.5 * base)
        t = data.track
        y = text_top
        for text, font, col in ((t.display_title, title_font, title_col),
                                (t.display_artist, artist_font, sub_col),
                                (t.display_album + (f"  ·  {t.year}" if t.year else ""), album_font, faint_col)):
            fm = QFontMetrics(font)
            p.setFont(font)
            p.setPen(col)
            line_h = fm.height()
            p.drawText(QRectF(r.left() + pad, y, tw, line_h), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       fm.elidedText(text, Qt.TextElideMode.ElideRight, int(tw)))
            y += line_h + (2 if font is title_font else 1)

        # Chips
        chips = [format_duration(t.duration), t.quality_label, format_size(t.size)]
        chip_font = theme.ui_font(8.5 * base, QFont.Weight.DemiBold)
        fm = QFontMetrics(chip_font)
        p.setFont(chip_font)
        x = r.left() + pad
        cy = y + 8
        ch = fm.height() + 8
        for i, c in enumerate(chips):
            if not c:
                continue
            cw = fm.horizontalAdvance(c) + 18
            if x + cw > r.right() - pad:
                c = fm.elidedText(c, Qt.TextElideMode.ElideRight, int(r.right() - pad - x - 18))
                cw = fm.horizontalAdvance(c) + 18
                if cw < 40:
                    break
            cr = QRectF(x, cy, cw, ch)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(chip_bg if i else pal.c("accent", 0.30))
            p.drawRoundedRect(cr, ch / 2, ch / 2)
            p.setPen(title_col if i == 0 else sub_col)
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, c)
            x += cw + 6

        if dim > 0:
            p.fillRect(r, QColor(0, 0, 0, int(255 * dim)) if pal.dark else QColor(255, 255, 255, int(255 * dim)))

        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 18) if pal.dark else QColor(0, 0, 0, 22), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        if stamp and strength > 0.02:
            self._stamp(p, r, stamp, strength)
        p.restore()

    def _error_badge(self, p: QPainter, art_rect: QRectF, error: str) -> None:
        pal = theme.current()
        font = theme.ui_font(9, QFont.Weight.DemiBold)
        fm = QFontMetrics(font)
        text = "Can't play this file - you can still decide"
        bw = min(art_rect.width() - 24, fm.horizontalAdvance(text) + 46)
        br = QRectF(art_rect.left() + 12, art_rect.bottom() - 44, bw, 32)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 10, 16, 220))
        p.drawRoundedRect(br, 10, 10)
        pm = icons.pixmap("warning", pal.danger, 16, self.devicePixelRatioF())
        p.drawPixmap(QRectF(br.left() + 10, br.center().y() - 8, 16, 16), pm, QRectF(pm.rect()))
        p.setFont(font)
        p.setPen(QColor("white"))
        p.drawText(br.adjusted(34, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(text, Qt.TextElideMode.ElideRight, int(bw - 44)))

    def _stamp(self, p: QPainter, r: QRectF, action: str, strength: float) -> None:
        pal = theme.current()
        text, color, angle, anchor = {
            "keep": ("KEEP", pal.c("success"), -14, "left"),
            "delete": ("DELETE", pal.c("danger"), 14, "right"),
            "skip": ("SKIP", pal.c("warning"), 0, "center"),
        }[action]
        font = theme.ui_font(max(20.0, r.width() / 13), QFont.Weight.Black, display=True)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text) + 34
        th = fm.height() + 12
        if anchor == "left":
            c = QPointF(r.left() + tw / 2 + 26, r.top() + th / 2 + 34)
        elif anchor == "right":
            c = QPointF(r.right() - tw / 2 - 26, r.top() + th / 2 + 34)
        else:
            c = QPointF(r.center().x(), r.top() + r.height() * 0.32)
        p.save()
        p.setOpacity(min(1.0, strength) * p.opacity())
        p.translate(c)
        p.rotate(angle)
        box = QRectF(-tw / 2, -th / 2, tw, th)
        bg = QColor(color)
        bg.setAlphaF(0.18)
        p.setBrush(bg)
        pen = QPen(color, 4)
        p.setPen(pen)
        p.drawRoundedRect(box, 12, 12)
        p.setFont(font)
        p.setPen(color)
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, text)
        p.restore()
