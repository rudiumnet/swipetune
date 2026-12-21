"""Preview windows: play N seconds of each song, then pause.

The preview never advances to the next song by itself; it only pauses and
emits ``previewEnded`` so the UI can prompt for a decision.
"""

from __future__ import annotations

import random

from PySide6.QtCore import QObject, Signal

from .playback_engine import PlaybackEngine

MIN_PREVIEW_MARGIN_MS = 1000


class PreviewManager(QObject):
    windowChanged = Signal(int, int)  # start_ms, end_ms (-1 = until the end)
    previewEnded = Signal()
    modeChanged = Signal(bool)  # True when listening to the full song

    def __init__(self, engine: PlaybackEngine, parent: QObject | None = None):
        super().__init__(parent)
        self.engine = engine
        self._start = 0
        self._end: int | None = None
        self._length = 30000
        self._ended = False
        self._full = False
        self._active = False
        self._rng = random.Random()
        engine.positionChanged.connect(self._on_position)
        engine.endOfMedia.connect(self._on_end_of_media)

    # -- window computation --------------------------------------------------
    @staticmethod
    def compute_window(duration_ms: int, preview_s: int, mode: str,
                       rng: random.Random | None = None) -> tuple[int, int | None]:
        """Return (start_ms, end_ms or None for full song)."""
        if preview_s <= 0:
            return 0, None
        length = preview_s * 1000
        if duration_ms <= 0 or duration_ms <= length + MIN_PREVIEW_MARGIN_MS:
            return 0, (length if duration_ms <= 0 else None)
        latest = duration_ms - length
        if mode == "random":
            start = (rng or random).randint(0, latest)
        elif mode == "highlight":
            start = min(int(duration_ms * 0.33), latest)
        else:
            start = 0
        start = max(0, start - start % 1000)  # whole seconds feel nicer
        return start, start + length

    # -- control -------------------------------------------------------------
    def start(self, path: str, duration_s: float, preview_s: int, mode: str,
              autoplay: bool, owner: str = "review") -> None:
        duration_ms = int((duration_s or 0) * 1000)
        self._length = preview_s * 1000 if preview_s > 0 else 0
        self._start, self._end = self.compute_window(duration_ms, preview_s, mode, self._rng)
        self._full = preview_s <= 0
        self._ended = False
        self._active = True
        self.engine.load(path, self._start, autoplay=autoplay, owner=owner)
        self.windowChanged.emit(self._start, -1 if self._end is None else self._end)
        self.modeChanged.emit(self._full)

    def deactivate(self) -> None:
        """Stop enforcing the preview (e.g. the library player took over)."""
        self._active = False

    def replay(self) -> None:
        self._ended = False
        self.engine.seek(self._start)
        self.engine.play()

    def listen_full(self) -> None:
        self._full = True
        self._end = None
        self._ended = False
        self.windowChanged.emit(self._start, -1)
        self.modeChanged.emit(True)
        self.engine.play()

    def play(self) -> None:
        """Play/resume. After a preview ended, keep listening for another preview length."""
        if self._ended and self._end is not None and self._length:
            self._end = min(self.engine.position() + self._length,
                            self.engine.duration() or self.engine.position() + self._length)
            self.windowChanged.emit(self._start, self._end)
        self._ended = False
        self.engine.play()

    def toggle(self) -> None:
        if self.engine.is_playing():
            self.engine.pause()
        else:
            self.play()

    def user_seek(self, ms: int) -> None:
        """A manual seek outside the window starts a fresh preview from there."""
        if self._end is not None and self._length and not (self._start <= ms < self._end):
            self._start = ms
            self._end = ms + self._length
            self.windowChanged.emit(self._start, self._end)
        self._ended = False
        self.engine.seek(ms)

    @property
    def window(self) -> tuple[int, int | None]:
        return self._start, self._end

    @property
    def ended(self) -> bool:
        return self._ended

    @property
    def full_song(self) -> bool:
        return self._full

    def _on_position(self, pos: int) -> None:
        if not self._active or self._full or self._end is None or self._ended:
            return
        if self.engine.owner != "review":
            return
        if pos >= self._end:
            self._ended = True
            self.engine.pause()
            self.previewEnded.emit()

    def _on_end_of_media(self) -> None:
        if self._active and self.engine.owner == "review" and not self._ended:
            self._ended = True
            self.previewEnded.emit()
