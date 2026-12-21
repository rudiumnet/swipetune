"""Audio playback on top of Qt Multimedia (FFmpeg backend).

* Files are streamed from disk by FFmpeg; nothing is loaded fully into memory.
* Seeking is applied once the media reports it is loaded, so preview start
  positions are accurate.
* The output follows the Windows default device (or a chosen device) and
  recovers when devices are plugged in or removed.
* Errors are reported via ``errorOccurred`` and never raise, so a broken
  file cannot interrupt a review session.
"""

from __future__ import annotations

import logging
import os

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtMultimedia import QAudioDevice, QAudioOutput, QMediaDevices, QMediaPlayer

log = logging.getLogger(__name__)

LOAD_TIMEOUT_MS = 10000


class PlaybackEngine(QObject):
    positionChanged = Signal(int)  # ms
    durationChanged = Signal(int)  # ms
    playingChanged = Signal(bool)
    loaded = Signal(str)  # path
    errorOccurred = Signal(str, str)  # path, message
    endOfMedia = Signal()
    sourceChanged = Signal(str, str)  # path, owner

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._path = ""
        self._owner = ""
        self._pending_seek: int | None = None
        self._play_when_loaded = False
        self._ready = False
        self._error_sent = False
        self._volume = 0.8
        self._muted = False
        self._device_id = ""
        self.available = True

        self._player: QMediaPlayer | None = None
        self._audio: QAudioOutput | None = None
        self._devices = QMediaDevices(self)
        self._devices.audioOutputsChanged.connect(self._on_devices_changed)
        self._create_player()

        self._watchdog = QTimer(self)
        self._watchdog.setSingleShot(True)
        self._watchdog.timeout.connect(self._on_load_timeout)

    def _create_player(self) -> None:
        """Each file gets a fresh player so late signals from the previous file can't interfere."""
        old_player, old_audio = self._player, self._audio
        if old_player is not None:
            old_player.blockSignals(True)
            old_player.stop()
            old_player.deleteLater()
        if old_audio is not None:
            old_audio.deleteLater()
        player = QMediaPlayer(self)
        audio = QAudioOutput(self)
        player.setAudioOutput(audio)
        player.positionChanged.connect(lambda pos, pl=player: self._on_position(pl, pos))
        player.durationChanged.connect(lambda d, pl=player: pl is self._player and self.durationChanged.emit(int(d)))
        player.mediaStatusChanged.connect(lambda st, pl=player: self._on_status(pl, st))
        player.errorOccurred.connect(lambda err, msg, pl=player: self._on_error(pl, err, msg))
        player.playbackStateChanged.connect(lambda st, pl=player: self._on_state(pl, st))
        self._player, self._audio = player, audio
        self._apply_volume()
        audio.setDevice(self._resolve_device())

    # -- loading -------------------------------------------------------------
    @property
    def path(self) -> str:
        return self._path

    @property
    def owner(self) -> str:
        return self._owner

    def load(self, path: str, start_ms: int = 0, autoplay: bool = True, owner: str = "") -> None:
        self._path = path
        self._owner = owner
        self._ready = False
        self._error_sent = False
        self._pending_seek = max(0, int(start_ms))
        self._play_when_loaded = autoplay
        self._create_player()
        if not path or not os.path.isfile(path):
            self.sourceChanged.emit(path, owner)
            QTimer.singleShot(0, lambda: self._report_error("File not found"))
            return
        self._player.setSource(QUrl.fromLocalFile(path))
        self.sourceChanged.emit(path, owner)
        # Playback starts in _on_status once the media is loaded, after the
        # start position has been applied (avoids an audible blip from 0:00).
        self._watchdog.start(LOAD_TIMEOUT_MS)

    def unload(self) -> None:
        self._watchdog.stop()
        self._create_player()  # releases the file handle of the previous track
        self._path = ""
        self._owner = ""
        self._ready = False

    # -- transport -----------------------------------------------------------
    def play(self) -> None:
        if not self._path:
            return
        if not self._ready:
            self._play_when_loaded = True
        self._player.play()

    def pause(self) -> None:
        self._play_when_loaded = False
        self._player.pause()

    def toggle(self) -> None:
        if self.is_playing():
            self.pause()
        else:
            self.play()

    def stop(self) -> None:
        self._play_when_loaded = False
        self._player.stop()

    def seek(self, ms: int) -> None:
        ms = max(0, int(ms))
        if not self._ready:
            self._pending_seek = ms
            return
        dur = self.duration()
        if dur > 0:
            ms = min(ms, max(0, dur - 50))
        self._player.setPosition(ms)

    def position(self) -> int:
        return int(self._player.position())

    def duration(self) -> int:
        return int(self._player.duration())

    def is_playing(self) -> bool:
        return self._player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def is_ready(self) -> bool:
        return self._ready

    # -- volume & devices ------------------------------------------------------
    def set_volume(self, percent: int) -> None:
        self._volume = max(0.0, min(1.0, percent / 100.0))
        self._apply_volume()

    def volume(self) -> int:
        return int(round(self._volume * 100))

    def set_muted(self, muted: bool) -> None:
        self._muted = muted
        self._audio.setMuted(muted)

    def is_muted(self) -> bool:
        return self._muted

    def _apply_volume(self) -> None:
        # Perceptual curve: a slider at 50% sounds about half as loud.
        self._audio.setVolume(self._volume ** 2)
        self._audio.setMuted(self._muted)

    @staticmethod
    def output_devices() -> list[tuple[str, str]]:
        out = []
        for d in QMediaDevices.audioOutputs():
            out.append((bytes(d.id().data()).hex(), d.description()))
        return out

    def set_output_device(self, device_id: str) -> None:
        self._device_id = device_id or ""
        self._audio.setDevice(self._resolve_device())

    def _resolve_device(self) -> QAudioDevice:
        if self._device_id:
            for d in QMediaDevices.audioOutputs():
                if bytes(d.id().data()).hex() == self._device_id:
                    return d
        return QMediaDevices.defaultAudioOutput()

    def _on_devices_changed(self) -> None:
        dev = self._resolve_device()
        if dev.id() != self._audio.device().id():
            log.info("Audio output switched to %s", dev.description() or "default")
            self._audio.setDevice(dev)

    # -- Qt callbacks ----------------------------------------------------------
    def _on_status(self, player: QMediaPlayer, status) -> None:
        if player is not self._player:
            return
        S = QMediaPlayer.MediaStatus
        if status in (S.LoadedMedia, S.BufferedMedia, S.BufferingMedia) and not self._ready:
            self._ready = True
            self._watchdog.stop()
            log.debug("Loaded %s (start %s ms, autoplay %s)", self._path, self._pending_seek, self._play_when_loaded)
            if self._pending_seek:
                self._player.setPosition(self._pending_seek)
            self._pending_seek = None
            if self._play_when_loaded and not self.is_playing():
                self._player.play()
            elif not self._play_when_loaded and self.is_playing():
                self._player.pause()
            self.loaded.emit(self._path)
        elif status == S.EndOfMedia:
            self.endOfMedia.emit()
        elif status == S.InvalidMedia:
            self._report_error(self._player.errorString() or "This file can't be played")

    def _on_error(self, player: QMediaPlayer, error, message: str) -> None:
        if player is not self._player or error == QMediaPlayer.Error.NoError:
            return
        self._report_error(message or "Playback error")

    def _report_error(self, message: str) -> None:
        self._watchdog.stop()
        if self._error_sent:
            return
        self._error_sent = True
        log.info("Playback error for %s: %s", self._path, message)
        self.errorOccurred.emit(self._path, message)

    def _on_load_timeout(self) -> None:
        if not self._ready and self._path:
            self._player.stop()
            self._report_error("Timed out while opening this file")

    def _on_position(self, player: QMediaPlayer, pos) -> None:
        if player is self._player and self._ready:
            self.positionChanged.emit(int(pos))

    def _on_state(self, player: QMediaPlayer, _state) -> None:
        if player is self._player:
            self.playingChanged.emit(self.is_playing())
