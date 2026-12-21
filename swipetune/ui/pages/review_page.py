"""Review page: one card at a time, auto-playing previews, Keep / Delete / Skip."""

from __future__ import annotations

import os
from collections import OrderedDict

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QFont, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu,
                               QProgressBar, QPushButton, QSizePolicy, QSlider, QStackedWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ...audio.format_support import FORMAT_GROUPS
from ...core.context import AppContext
from ...core.session import SESSION_MODE_LABELS
from ...core.settings import SHORTCUT_ACTIONS
from ...core.utils import format_duration, format_ms, format_size, plural
from ...music.library_manager import open_in_file_manager
from ...music.models import Track
from .. import icons, theme
from ..components.artwork import provider
from ..components.card_stage import CardData, CardStage
from ..components.widgets import (EmptyState, IconButton, RoundActionButton, SeekBar, button, label, theme_bus)

ACTION_ROLE = {"keep": "success", "delete": "danger", "skip": "warning"}
ACTION_ICON = {"keep": "heart", "delete": "x", "skip": "skip"}
ACTION_TEXT = {"keep": "Kept", "delete": "Marked for deletion", "skip": "Skipped"}


class PlayButton(QAbstractButton):
    def __init__(self, diameter: int = 56, parent: QWidget | None = None):
        super().__init__(parent)
        self._d = diameter
        self._playing = False
        self.setFixedSize(diameter + 8, diameter + 8)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_playing(self, playing: bool) -> None:
        self._playing = playing
        self.update()

    def paintEvent(self, e):
        p = theme.current()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        d = self._d * (0.94 if self.isDown() else (1.04 if self.underMouse() else 1.0))
        r = QRectF((self.width() - d) / 2, (self.height() - d) / 2, d, d)
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, QColor(p.accent))
        g.setColorAt(1, QColor(p.accent2))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(g if self.isEnabled() else p.c("surface3"))
        painter.drawEllipse(r)
        size = int(d * 0.42)
        pm = icons.pixmap("pause" if self._playing else "play", "#ffffff", size, self.devicePixelRatioF())
        dx = 0 if self._playing else d * 0.035
        painter.drawPixmap(QRectF(r.center().x() - size / 2 + dx, r.center().y() - size / 2, size, size), pm,
                           QRectF(pm.rect()))


class _SidePanel(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("Panel")
        self.setFixedWidth(260)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 16, 16, 16)
        self.lay.setSpacing(10)
        self.lay.addWidget(label(title, "SectionTitle"))


class _StatRow(QWidget):
    def __init__(self, role: str, text: str):
        super().__init__()
        self._role = role
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        lay.addWidget(self.dot)
        lay.addWidget(label(text, "Muted"), 1)
        self.value = QLabel("0")
        self.value.setFont(theme.ui_font(10.5, QFont.Weight.DemiBold))
        lay.addWidget(self.value)
        self._apply()
        theme_bus().changed.connect(self._apply)

    def _apply(self):
        col = getattr(theme.current(), self._role)
        self.dot.setStyleSheet(f"background: {col}; border-radius: 5px;")


class ReviewPage(QWidget):
    requestAddFolder = Signal()
    requestPage = Signal(str)
    toast = Signal(str, str)

    def __init__(self, ctx: AppContext, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.settings = ctx.settings
        self._card_cache: OrderedDict[int, CardData] = OrderedDict()
        self._current_track: Track | None = None
        self._recent: list[tuple[str, Track]] = []
        self._busy = False  # ignore our own status-change broadcasts
        self._build()
        self._wire()
        self._apply_settings()
        theme_bus().changed.connect(self._on_theme)

    # -- construction ------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(14)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("Review", "PageTitle"))
        self.subtitle = label("", "PageSubtitle")
        titles.addWidget(self.subtitle)
        header.addLayout(titles)
        header.addStretch(1)

        prog = QVBoxLayout()
        prog.setSpacing(6)
        self.progress_label = label("", "Muted")
        self.progress_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        prog.addWidget(self.progress_label)
        self.progress = QProgressBar()
        self.progress.setObjectName("Thin")
        self.progress.setFixedWidth(260)
        self.progress.setTextVisible(False)
        prog.addWidget(self.progress, 0, Qt.AlignmentFlag.AlignRight)
        header.addLayout(prog)

        self.shuffle_btn = IconButton("shuffle", 18, "Shuffle review order", checkable=True)
        self.shuffle_btn.setFixedSize(38, 38)
        header.addWidget(self.shuffle_btn)
        self.session_btn = QToolButton()
        self.session_btn.setText("Session")
        self.session_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.session_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.session_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.session_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.session_btn.setIconSize(QSize(18, 18))
        self.session_menu = QMenu(self)
        self.session_menu.aboutToShow.connect(self._fill_session_menu)
        self.session_btn.setMenu(self.session_menu)
        header.addWidget(self.session_btn)
        root.addLayout(header)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # --- main review view -------------------------------------------------
        view = QWidget()
        body = QHBoxLayout(view)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(18)

        self.left = _SidePanel("This session")
        self.row_keep = _StatRow("success", "Kept")
        self.row_delete = _StatRow("danger", "Marked for deletion")
        self.row_skip = _StatRow("warning", "Skipped")
        for r in (self.row_keep, self.row_delete, self.row_skip):
            self.left.lay.addWidget(r)
        self.queue_hint = label("", "Hint", wrap=True)
        self.left.lay.addWidget(self.queue_hint)
        self.left.lay.addSpacing(6)
        self.left.lay.addWidget(label("Recent decisions", "SectionTitle"))
        self.recent_list = QListWidget()
        self.recent_list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.recent_list.setStyleSheet("QListWidget { border: none; padding: 0; background: transparent; }")
        self.recent_list.setIconSize(QSize(16, 16))
        self.recent_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.left.lay.addWidget(self.recent_list, 1)
        self.undo_btn = button("Undo", None, "undo", tooltip="Undo the last decision (Ctrl+Z)")
        self.undo_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.left.lay.addWidget(self.undo_btn)
        body.addWidget(self.left)

        center = QVBoxLayout()
        center.setSpacing(8)
        self.stage = CardStage()
        center.addWidget(self.stage, 1)

        self.preview_label = label("", "Muted")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center.addWidget(self.preview_label)

        seek_row = QHBoxLayout()
        seek_row.setSpacing(10)
        self.time_pos = label("0:00", "Muted")
        self.time_pos.setFixedWidth(48)
        self.time_pos.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.seek = SeekBar()
        self.time_total = label("0:00", "Muted")
        self.time_total.setFixedWidth(48)
        seek_row.addStretch(1)
        seek_row.addWidget(self.time_pos)
        seek_row.addWidget(self.seek, 8)
        seek_row.addWidget(self.time_total)
        seek_row.addStretch(1)
        center.addLayout(seek_row)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.replay_btn = IconButton("replay", 20, "Replay preview (R)", role="text")
        self.back_btn = IconButton("back", 18, "Back 10 seconds (Shift+Left)", role="text")
        self.play_btn = PlayButton(54)
        self.fwd_btn = IconButton("forward", 18, "Forward 10 seconds (Shift+Right)", role="text")
        self.full_btn = IconButton("headphones", 20, "Listen to the full song (F)", role="text", checkable=True)
        for b in (self.replay_btn, self.back_btn, self.fwd_btn, self.full_btn):
            b.setFixedSize(40, 40)
        self.mute_btn = IconButton("volume", 18, "Mute (M)", role="muted")
        self.mute_btn.setFixedSize(34, 34)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(110)
        self.volume.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        controls.addStretch(1)
        controls.addSpacing(150)
        for wdg in (self.replay_btn, self.back_btn, self.play_btn, self.fwd_btn, self.full_btn):
            controls.addWidget(wdg)
        controls.addSpacing(36)
        controls.addWidget(self.mute_btn)
        controls.addWidget(self.volume)
        controls.addStretch(1)
        center.addLayout(controls)

        decisions = QHBoxLayout()
        decisions.setSpacing(26)
        decisions.addStretch(1)
        self.delete_btn = RoundActionButton("delete", 70, "Mark for deletion (Left arrow)")
        self.skip_btn = RoundActionButton("skip", 54, "Skip for now (Down arrow)")
        self.keep_btn = RoundActionButton("keep", 70, "Keep (Right arrow)")
        for b in (self.delete_btn, self.skip_btn, self.keep_btn):
            decisions.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        decisions.addStretch(1)
        center.addLayout(decisions)
        self.hint = label("", "Hint")
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        center.addWidget(self.hint)
        body.addLayout(center, 1)

        self.right = _SidePanel("Details")
        self.details = QLabel()
        self.details.setObjectName("Muted")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.RichText)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.right.lay.addWidget(self.details)
        self.folder_btn = button("Show in folder", None, "folder")
        self.folder_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.right.lay.addWidget(self.folder_btn)
        self.right.lay.addSpacing(6)
        self.right.lay.addWidget(label("Up next", "SectionTitle"))
        self.up_next = QListWidget()
        self.up_next.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.up_next.setIconSize(QSize(34, 34))
        self.up_next.setStyleSheet("QListWidget { border: none; padding: 0; background: transparent; }")
        self.up_next.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.up_next.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.right.lay.addWidget(self.up_next, 1)
        body.addWidget(self.right)
        self.stack.addWidget(view)

        # --- empty states ------------------------------------------------------
        self.empty_library = EmptyState(
            "note", "Let's tidy up your music",
            "Add a folder with your music. SwipeTune scans it, then plays each song so you can keep it, "
            "delete it or skip it. Nothing is deleted until you confirm in the Deletion Queue.")
        add = button("Add music folder", "Primary", "folder_plus", lambda: self.requestAddFolder.emit())
        self.empty_library.add_button(add)
        fmts = label("Supports " + ", ".join(list(FORMAT_GROUPS)[:9]) + " and more", "Hint")
        fmts.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_library.layout().addWidget(fmts)
        self.stack.addWidget(self.empty_library)

        self.empty_done = EmptyState("sparkle", "All caught up!", "")
        self.done_skipped = button("Review skipped songs", None, "skip", self._review_skipped)
        self.done_queue = button("Open deletion queue", "Primary", "trash", lambda: self.requestPage.emit("queue"))
        self.done_all = button("Review entire library again", None, "refresh",
                               lambda: self._start_session("all"))
        for b in (self.done_skipped, self.done_queue, self.done_all):
            self.empty_done.add_button(b)
        self.stack.addWidget(self.empty_done)

        self.empty_scanning = EmptyState("refresh", "Scanning your music…", "Songs appear here as soon as the scan finishes.")
        self.scan_bar = QProgressBar()
        self.scan_bar.setFixedWidth(320)
        self.empty_scanning.layout().addWidget(self.scan_bar)
        self.empty_scanning.layout().setAlignment(self.scan_bar, Qt.AlignmentFlag.AlignHCenter)
        self.stack.addWidget(self.empty_scanning)

    def _wire(self) -> None:
        c = self.ctx
        self.keep_btn.clicked.connect(lambda: self.decide("keep"))
        self.delete_btn.clicked.connect(lambda: self.decide("delete"))
        self.skip_btn.clicked.connect(lambda: self.decide("skip"))
        self.undo_btn.clicked.connect(self.undo)
        self.stage.decisionRequested.connect(self.decide)
        self.stage.clicked.connect(self.toggle_play)
        self.play_btn.clicked.connect(self.toggle_play)
        self.replay_btn.clicked.connect(self.replay)
        self.back_btn.clicked.connect(lambda: self.seek_relative(-10000))
        self.fwd_btn.clicked.connect(lambda: self.seek_relative(10000))
        self.full_btn.clicked.connect(self.listen_full)
        self.seek.seekRequested.connect(self._on_user_seek)
        self.volume.valueChanged.connect(self._on_volume)
        self.mute_btn.clicked.connect(self.toggle_mute)
        self.shuffle_btn.toggled.connect(self._on_shuffle)
        self.folder_btn.clicked.connect(self._show_in_folder)

        c.engine.positionChanged.connect(self._on_position)
        c.engine.durationChanged.connect(self._on_duration)
        c.engine.playingChanged.connect(self._on_playing)
        c.engine.errorOccurred.connect(self._on_play_error)
        c.engine.loaded.connect(self._on_loaded)
        c.preview.windowChanged.connect(self._on_window)
        c.preview.previewEnded.connect(self._on_preview_ended)
        c.preview.modeChanged.connect(lambda full: self.full_btn.setChecked(full))
        c.statusesChanged.connect(self._on_statuses_changed)
        c.reviewSessionChanged.connect(lambda: self.load_current(rise=True))
        c.scanStarted.connect(self._update_state)
        c.scanProgress.connect(self._on_scan_progress)
        c.scanFinished.connect(lambda _r: self._after_library_change())
        c.libraryChanged.connect(self._after_library_change)
        self.settings.changed.connect(self._on_setting)

    # -- settings / theme ------------------------------------------------------------
    def _apply_settings(self) -> None:
        s = self.settings
        self.stage.animation_factor = s.animation_factor()
        self.stage.artwork_mode = s.get("appearance.artwork")
        self.volume.blockSignals(True)
        self.volume.setValue(int(s.get("playback.volume")))
        self.volume.blockSignals(False)
        self._update_mute_icon()
        self.shuffle_btn.blockSignals(True)
        self.shuffle_btn.setChecked(bool(s.get("playback.shuffle")))
        self.shuffle_btn.blockSignals(False)
        sc = s.shortcut
        self.hint.setText(
            f"{sc('delete')}  Delete    ·    {sc('skip')}  Skip    ·    {sc('keep')}  Keep    ·    "
            f"{sc('play_pause')}  Play/Pause    ·    {sc('replay')}  Replay    ·    {sc('undo')}  Undo")
        self.delete_btn.setToolTip(f"Mark for deletion ({sc('delete')})")
        self.keep_btn.setToolTip(f"Keep ({sc('keep')})")
        self.skip_btn.setToolTip(f"Skip for now ({sc('skip')})")
        self.undo_btn.setToolTip(f"Undo the last decision ({sc('undo')})")
        self.replay_btn.setToolTip(f"Replay preview ({sc('replay')})")
        self.full_btn.setToolTip(f"Listen to the full song ({sc('full_song')})")
        self.session_btn.setIcon(icons.icon("review", theme.current().muted))

    def _on_setting(self, key: str, value) -> None:
        if key in ("appearance.animation_speed", "appearance.artwork", "shortcuts", "playback.volume"):
            self._apply_settings()
            self.stage.update()
        if key == "playback.shuffle":
            self.shuffle_btn.setChecked(bool(value))

    def _on_theme(self) -> None:
        self._apply_settings()
        self._card_cache.clear()
        if self._current_track is not None:
            self._refresh_side_panels()
        self.stage.update()
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        wide = self.width() >= 1180
        self.left.setVisible(wide)
        self.right.setVisible(self.width() >= 980)

    # -- card data ---------------------------------------------------------------------
    def _card(self, track: Track | None) -> CardData | None:
        if track is None:
            return None
        cached = self._card_cache.get(track.id)
        if cached is not None and cached.track.artwork_key == track.artwork_key:
            cached.track = track
            cached.error = track.play_error
            self._card_cache.move_to_end(track.id)
            return cached
        data = CardData.from_track(track)
        self._card_cache[track.id] = data
        while len(self._card_cache) > 8:
            self._card_cache.popitem(last=False)
        return data

    # -- state ---------------------------------------------------------------------------
    def _update_state(self) -> None:
        has_dirs = bool(self.ctx.library.directory_roots())
        counts = self.ctx.library.counts()
        if self._current_track is not None:
            self.stack.setCurrentIndex(0)
        elif not has_dirs:
            self.stack.setCurrentIndex(1)
        elif counts["total"] == 0 and self.ctx.is_scanning():
            self.stack.setCurrentIndex(3)
        elif counts["total"] == 0:
            self.empty_done.title.setText("No songs found")
            self.empty_done.text.setText("Your music folders don't contain supported audio files yet. "
                                         "Add another folder from the Library page or check Settings > Scanning.")
            self.empty_done.set_icon("search")
            for b in (self.done_skipped, self.done_queue, self.done_all):
                b.hide()
            self.stack.setCurrentIndex(2)
        else:
            self._fill_done_state(counts)
            self.stack.setCurrentIndex(2)
        self._update_header()

    def _fill_done_state(self, counts: dict) -> None:
        s = self.ctx.review.session_counts()
        reviewed = sum(s.values())
        self.empty_done.set_icon("sparkle")
        mode = self.ctx.review.session.mode if self.ctx.review.session else "pending"
        if mode == "pending" and counts.get("pending", 0) == 0:
            self.empty_done.title.setText("All caught up!")
        else:
            self.empty_done.title.setText("Session complete")
        if reviewed:
            text = (f"This session you kept {s['keep']:,}, marked {s['delete']:,} for deletion and skipped "
                    f"{s['skip']:,} songs.")
        else:
            text = "There are no songs left to review in this session."
        q_count, q_size = self.ctx.deletion.summary()
        if q_count:
            verb = "is" if q_count == 1 else "are"
            text += f" {plural(q_count, 'song')} ({format_size(q_size)}) {verb} waiting in the deletion queue."
        self.empty_done.text.setText(text)
        skipped = counts.get("skip", 0)
        self.done_skipped.setText(f"Review {plural(skipped, 'skipped song')}")
        self.done_skipped.setVisible(skipped > 0 and mode != "skipped")
        self.done_queue.setText(f"Open deletion queue ({q_count:,})")
        self.done_queue.setVisible(q_count > 0)
        self.done_all.setVisible(True)
        if counts.get("pending", 0) and mode != "pending":
            self.done_all.setText(f"Review {plural(counts['pending'], 'new song')}")
            try:
                self.done_all.clicked.disconnect()
            except (RuntimeError, TypeError):
                pass
            self.done_all.clicked.connect(lambda: self._start_session("pending"))
        else:
            self.done_all.setText("Review entire library again")
            try:
                self.done_all.clicked.disconnect()
            except (RuntimeError, TypeError):
                pass
            self.done_all.clicked.connect(lambda: self._start_session("all"))

    def _update_header(self) -> None:
        r = self.ctx.review
        sess = r.session
        if sess is None:
            self.subtitle.setText("Swipe through your music, one song at a time.")
            self.progress_label.setText("")
            self.progress.setValue(0)
            return
        mode = SESSION_MODE_LABELS.get(sess.mode, sess.mode)
        self.subtitle.setText(f"{mode}{' · shuffled' if sess.shuffle else ''}")
        done = r.handled_count()
        left = r.remaining()
        total = done + left
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(done)
        self.progress_label.setText(f"{done:,} of {total:,} reviewed · {left:,} left" if total else "")
        counts = r.session_counts()
        self.row_keep.value.setText(f"{counts['keep']:,}")
        self.row_delete.value.setText(f"{counts['delete']:,}")
        self.row_skip.value.setText(f"{counts['skip']:,}")
        qn, qs = self.ctx.deletion.summary()
        self.queue_hint.setText(f"Deletion queue: {plural(qn, 'song')} · {format_size(qs)}" if qn else
                                "Nothing is deleted until you confirm it in the Deletion Queue.")
        info = self.ctx.undo_manager.peek()
        self.undo_btn.setEnabled(info is not None)

    # -- loading ----------------------------------------------------------------------------
    def ensure_started(self) -> None:
        r = self.ctx.review
        if r.session is None:
            if not self.settings.get("general.restore_session") or r.resume_session() is None:
                r.start_session("pending", bool(self.settings.get("playback.shuffle")))
        self.load_current(rise=False)

    def load_current(self, rise: bool = True, autoplay: bool | None = None, enter_from: str | None = None) -> None:
        r = self.ctx.review
        if r.session is None:
            r.ensure_session(bool(self.settings.get("playback.shuffle")))
        track = r.current()
        self._current_track = track
        if track is None:
            self.stage.set_cards(None, None)
            if self.ctx.engine.owner == "review":
                self.ctx.engine.unload()
            self._update_state()
            return
        nxt = r.upcoming(1)
        self.stage.set_cards(self._card(track), self._card(nxt[0]) if nxt else None, rise=rise, enter_from=enter_from)
        self.stack.setCurrentIndex(0)
        if autoplay is None:
            autoplay = bool(self.settings.get("playback.autoplay")) and self.isVisible()
        self._start_playback(track, autoplay)
        self._refresh_side_panels()
        self._update_header()

    def _start_playback(self, track: Track, autoplay: bool) -> None:
        self.seek.set_duration(int(track.duration * 1000))
        self.seek.set_position(0)
        self.time_pos.setText("0:00")
        self.time_total.setText(format_duration(track.duration, "0:00"))
        self.ctx.preview.start(track.path, track.duration, int(self.settings.get("playback.preview_duration")),
                               self.settings.get("playback.preview_start"), autoplay, owner="review")
        self._set_preview_label()

    def _set_preview_label(self, ended: bool = False) -> None:
        pv = self.ctx.preview
        start, end = pv.window
        t = self._current_track
        if t is not None and t.play_error:
            self.preview_label.setText("This file can't be played. You can still keep, delete or skip it.")
            self.preview_label.setStyleSheet(f"color: {theme.current().danger};")
            return
        if ended:
            self.preview_label.setText("Preview finished. Keep, delete or skip?")
            self.preview_label.setStyleSheet(f"color: {theme.current().accent}; font-weight: 600;")
            return
        self.preview_label.setStyleSheet("")
        if pv.full_song or end is None:
            self.preview_label.setText("Full song")
        else:
            self.preview_label.setText(f"Preview  {format_ms(start)} – {format_ms(end)}")

    def _refresh_side_panels(self) -> None:
        t = self._current_track
        if t is None:
            return
        p = theme.current()
        rows = [
            ("File", t.filename),
            ("Folder", t.folder),
            ("Format", t.quality_label),
            ("Genre", t.genre or "–"),
            ("Year", str(t.year) if t.year else "–"),
            ("Track", str(t.track_no) if t.track_no else "–"),
            ("Channels", {1: "Mono", 2: "Stereo"}.get(t.channels, str(t.channels) if t.channels else "–")),
        ]
        html = "".join(
            f"<div style='margin-bottom:7px'><span style='color:{p.faint};font-size:8.5pt'>{k.upper()}</span><br>"
            f"<span style='color:{p.text}'>{_esc(v)}</span></div>" for k, v in rows)
        if t.metadata_error:
            html += f"<div style='color:{p.warning}'>Tag problem: {_esc(t.metadata_error)}</div>"
        self.details.setText(html)
        self.up_next.clear()
        dpr = self.devicePixelRatioF()
        for nt in self.ctx.review.upcoming(6):
            item = QListWidgetItem(provider().thumb(nt, 34, dpr, 6), f"{nt.display_title}\n{nt.display_artist}")
            item.setSizeHint(QSize(200, 46))
            item.setToolTip(nt.path)
            self.up_next.addItem(item)

    def _add_recent(self, action: str, track: Track) -> None:
        self._recent.insert(0, (action, track))
        self._recent = self._recent[:30]
        self._render_recent()

    def _render_recent(self) -> None:
        self.recent_list.clear()
        p = theme.current()
        for action, t in self._recent[:12]:
            item = QListWidgetItem(icons.icon(ACTION_ICON[action], getattr(p, ACTION_ROLE[action])),
                                   f"{t.display_title} · {t.display_artist}")
            item.setToolTip(f"{ACTION_TEXT[action]}: {t.path}")
            self.recent_list.addItem(item)

    # -- actions ---------------------------------------------------------------------------
    def decide(self, action: str) -> None:
        if self._current_track is None or self.stack.currentIndex() != 0:
            return
        self._busy = True
        try:
            outcome = self.ctx.decide(action)
        finally:
            self._busy = False
        if outcome is None:
            self.load_current()
            return
        {"keep": self.keep_btn, "delete": self.delete_btn, "skip": self.skip_btn}[action].flash()
        self.stage.fly_out(action)
        self._add_recent(action, outcome.track)
        autoplay = bool(self.settings.get("playback.auto_continue")) and bool(self.settings.get("playback.autoplay"))
        self.load_current(rise=True, autoplay=autoplay)

    def undo(self) -> None:
        self._busy = True
        try:
            outcome = self.ctx.undo()
        finally:
            self._busy = False
        if outcome is None:
            self.toast.emit("Nothing to undo", "info")
            return
        if self._recent and outcome.returned_track_id is not None and self._recent[0][1].id == outcome.returned_track_id:
            self._recent.pop(0)
            self._render_recent()
        if outcome.returned_track_id is not None:
            self.stage.finish_animations()
            self.load_current(rise=False, autoplay=bool(self.settings.get("playback.autoplay")),
                              enter_from=outcome.action or "keep")
            t = self._current_track
            if t is not None:
                self.toast.emit(f"Undone: {t.display_title} is back", "info")
        else:
            n = len(outcome.result.reverted)
            what = {"reset": "Reset of review statuses", "queue": "Deletion queue change",
                    "library": "Library change", "duplicates": "Duplicate decision"}.get(outcome.result.source,
                                                                                         "Change")
            self.toast.emit(f"{what} undone ({plural(n, 'song')})", "info")
            self.load_current(rise=False, autoplay=False)

    def toggle_play(self) -> None:
        if self._current_track is None:
            return
        if self.ctx.engine.owner != "review" or self.ctx.engine.path != self._current_track.path:
            self._start_playback(self._current_track, True)
            return
        self.ctx.preview.toggle()
        self._set_preview_label()

    def replay(self) -> None:
        if self._current_track is None:
            return
        if self.ctx.engine.owner != "review":
            self._start_playback(self._current_track, True)
            return
        self.ctx.preview.replay()
        self._set_preview_label()

    def listen_full(self) -> None:
        if self._current_track is None:
            return
        if self.ctx.engine.owner != "review":
            self._start_playback(self._current_track, True)
        self.ctx.preview.listen_full()
        self._set_preview_label()

    def seek_relative(self, delta_ms: int) -> None:
        if self._current_track is None or self.ctx.engine.owner != "review":
            return
        pos = max(0, self.ctx.engine.position() + delta_ms)
        self.ctx.preview.user_seek(pos)
        self._set_preview_label()

    def change_volume(self, delta: int) -> None:
        self.volume.setValue(max(0, min(100, self.volume.value() + delta)))

    def toggle_mute(self) -> None:
        self.ctx.set_muted(not self.ctx.engine.is_muted())
        self._update_mute_icon()

    def _update_mute_icon(self) -> None:
        muted = self.ctx.engine.is_muted() or self.volume.value() == 0
        self.mute_btn.set_icon_name("mute" if muted else "volume")

    def _on_volume(self, v: int) -> None:
        self.ctx.set_volume(v)
        if v > 0 and self.ctx.engine.is_muted():
            self.ctx.set_muted(False)
        self._update_mute_icon()

    def _on_shuffle(self, on: bool) -> None:
        self.settings.set("playback.shuffle", on)
        self.ctx.review.set_shuffle(on)
        nxt = self.ctx.review.upcoming(1)
        if self._current_track is not None:
            self.stage.set_cards(self.stage.current or self._card(self._current_track),
                                 self._card(nxt[0]) if nxt else None)
            self._refresh_side_panels()
        self._update_header()

    def _on_user_seek(self, ms: int) -> None:
        if self._current_track is None:
            return
        if self.ctx.engine.owner != "review":
            self._start_playback(self._current_track, True)
        self.ctx.preview.user_seek(ms)
        self._set_preview_label()

    def _show_in_folder(self) -> None:
        if self._current_track:
            open_in_file_manager(self._current_track.path)

    def _start_session(self, mode: str) -> None:
        self.ctx.start_review_session(mode, bool(self.settings.get("playback.shuffle")))

    def _review_skipped(self) -> None:
        self._start_session("skipped")

    def _fill_session_menu(self) -> None:
        m = self.session_menu
        m.clear()
        p = theme.current()
        sess = self.ctx.review.session
        counts = self.ctx.library.counts()
        if sess:
            head = QAction(f"Current: {SESSION_MODE_LABELS.get(sess.mode, sess.mode)}", m)
            head.setEnabled(False)
            m.addAction(head)
            m.addSeparator()
        for mode, text, n in (("pending", "Review new songs", counts["pending"]),
                              ("pending_skipped", "Review new + skipped songs", counts["pending"] + counts["skip"]),
                              ("skipped", "Revisit skipped songs", counts["skip"]),
                              ("all", "Review the entire library", counts["total"])):
            a = QAction(icons.icon({"pending": "review", "pending_skipped": "list", "skipped": "skip",
                                    "all": "refresh"}[mode], p.muted), f"{text}  ({n:,})", m)
            a.setEnabled(n > 0)
            a.triggered.connect(lambda _=False, md=mode: self._start_session(md))
            m.addAction(a)
        m.addSeparator()
        reset = QAction(icons.icon("restore", p.danger), "Reset all review decisions…", m)
        reset.triggered.connect(self.confirm_reset)
        m.addAction(reset)

    def confirm_reset(self) -> None:
        from ..dialogs.common import confirm

        n = self.ctx.db.scalar("SELECT COUNT(*) FROM tracks WHERE status != 'pending'", default=0)
        if not n:
            self.toast.emit("There are no review decisions to reset.", "info")
            return
        if confirm(self, "Reset all review decisions?",
                   f"{plural(n, 'song')} will go back to Pending, including songs in the deletion queue. "
                   "No files are touched. You can undo this with Ctrl+Z.", "Reset decisions", danger=True):
            changed = self.ctx.reset_all_statuses()
            self._recent.clear()
            self._render_recent()
            self.toast.emit(f"Reset {plural(changed, 'song')} to Pending", "success")

    # -- engine callbacks -----------------------------------------------------------------
    def _mine(self) -> bool:
        return self.ctx.engine.owner == "review" and self._current_track is not None

    def _on_position(self, ms: int) -> None:
        if self._mine():
            self.seek.set_position(ms)
            self.time_pos.setText(format_ms(ms))

    def _on_duration(self, ms: int) -> None:
        if self._mine() and ms > 0:
            self.seek.set_duration(ms)
            self.time_total.setText(format_ms(ms))

    def _on_playing(self, playing: bool) -> None:
        self.play_btn.set_playing(playing and self._mine())

    def _on_window(self, start: int, end: int) -> None:
        if self._mine():
            self.seek.set_window(start, end)
            self._set_preview_label()

    def _on_preview_ended(self) -> None:
        if self._mine():
            self._set_preview_label(ended=True)

    def _on_loaded(self, path: str) -> None:
        t = self._current_track
        if t is not None and t.path == path and t.play_error:
            self.ctx.library.set_play_error(t.id, None)
            t.play_error = None
            data = self._card(t)
            if data:
                data.error = None
                self.stage.update_current(data)
            self._set_preview_label()

    def _on_play_error(self, path: str, message: str) -> None:
        t = self._current_track
        if t is None or t.path != path or self.ctx.engine.owner != "review":
            return
        if not os.path.isfile(path):
            message = "File not found"
        self.ctx.library.set_play_error(t.id, message)
        t.play_error = message
        data = self._card(t)
        if data:
            data.error = message
            self.stage.update_current(data)
        self._set_preview_label()
        self.play_btn.set_playing(False)

    # -- external changes --------------------------------------------------------------------
    def _on_statuses_changed(self, ids: list) -> None:
        if self._busy:
            return
        r = self.ctx.review
        cur = r.current()
        if (cur is None) != (self._current_track is None) or (
                cur is not None and self._current_track is not None and cur.id != self._current_track.id):
            self.load_current(rise=True, autoplay=False)
        else:
            if self._current_track is not None:
                self._refresh_side_panels()
            self._update_header()
            if self._current_track is None:
                self._update_state()

    def _after_library_change(self) -> None:
        self._card_cache.clear()
        if self._current_track is None:
            self.load_current(rise=True, autoplay=False)
        else:
            self._update_header()
            self._refresh_side_panels()

    def _on_scan_progress(self, prog) -> None:
        if self.stack.currentIndex() == 3:
            if prog.phase == "read" and prog.total:
                self.scan_bar.setRange(0, prog.total)
                self.scan_bar.setValue(prog.processed)
            else:
                self.scan_bar.setRange(0, 0)

    def on_shown(self) -> None:
        """Called by the main window when this page becomes visible."""
        if self._current_track is None:
            self.load_current(rise=True)
            return
        if self.ctx.engine.owner != "review" or self.ctx.engine.path != self._current_track.path:
            self._start_playback(self._current_track, False)
        self._update_header()


def _esc(text: str) -> str:
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
