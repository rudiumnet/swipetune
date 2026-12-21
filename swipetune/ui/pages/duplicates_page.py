"""Duplicates page: exact copies and likely duplicates, side by side."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea, QStackedWidget,
                               QTabBar, QVBoxLayout, QWidget)

from ...core.context import AppContext
from ...core.utils import format_duration, format_size, plural
from ...music.duplicate_detector import DuplicateGroup, DuplicateProgress, DuplicateResult
from ...music.library_manager import open_in_file_manager
from ...music.models import DELETE, KEEP, STATUS_SHORT, Track
from .. import icons, theme
from ..components.artwork import provider
from ..components.widgets import EmptyState, IconButton, button, label, theme_bus

PAGE_SIZE = 60


class _TrackRow(QWidget):
    def __init__(self, page: "DuplicatesPage", t: Track, best: bool):
        super().__init__()
        self.t = t
        p = theme.current()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 2)
        lay.setSpacing(10)
        art = QLabel()
        art.setPixmap(provider().thumb(t, 38, self.devicePixelRatioF(), 6))
        art.setFixedSize(38, 38)
        lay.addWidget(art)
        info = QVBoxLayout()
        info.setSpacing(1)
        top = QHBoxLayout()
        top.setSpacing(8)
        title = QLabel(f"{t.display_title} — {t.display_artist}")
        title.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        top.addWidget(title)
        if best:
            badge = QLabel("Best quality")
            badge.setStyleSheet(f"color: {p.success}; background: rgba(34,197,94,0.14); border-radius: 8px; "
                                "padding: 1px 8px; font-size: 8pt; font-weight: 600;")
            top.addWidget(badge)
        st = QLabel(STATUS_SHORT.get(t.status, t.status))
        col = p.status_color(t.status)
        st.setStyleSheet(f"color: {col.name()}; font-size: 8.5pt; font-weight: 600;")
        top.addWidget(st)
        top.addStretch(1)
        info.addLayout(top)
        meta = label(f"{t.quality_label} · {format_duration(t.duration)} · {format_size(t.size)}   {t.path}", "Faint")
        meta.setToolTip(t.path)
        meta.setMinimumWidth(100)
        info.addWidget(meta)
        lay.addLayout(info, 1)
        play = IconButton("play", 16, "Play", role="text")
        play.clicked.connect(lambda: page.play(t))
        folder = IconButton("folder", 16, "Show in folder", role="muted")
        folder.clicked.connect(lambda: open_in_file_manager(t.path))
        keep = button("Keep", None, "heart", lambda: page.set_status([t], KEEP))
        delete = button("Mark for deletion", None, "x", lambda: page.set_status([t], DELETE))
        keep.setEnabled(t.status != KEEP)
        delete.setEnabled(t.status != DELETE)
        for w in (play, folder, keep, delete):
            lay.addWidget(w)


class _GroupCard(QFrame):
    def __init__(self, page: "DuplicatesPage", g: DuplicateGroup):
        super().__init__()
        self.setObjectName("Panel")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 14, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        t0 = g.tracks[0]
        kind = "Identical files" if g.kind == "exact" else "Same song, different files"
        h = QLabel(f"{t0.display_title} — {t0.display_artist}")
        h.setFont(theme.ui_font(11, QFont.Weight.Bold))
        head.addWidget(h)
        head.addWidget(label(f"{kind} · {plural(len(g.tracks), 'copy', 'copies')} · "
                             f"{format_size(g.reclaimable)} reclaimable", "Faint"), 1)
        best = g.best
        others = [t for t in g.tracks if t.id != best.id]
        b = button("Keep best, mark others", None, "sparkle",
                   lambda: page.keep_best(best, others))
        b.setToolTip("Keeps the highest quality copy and adds the others to the deletion queue "
                     "(nothing is deleted yet).")
        head.addWidget(b)
        lay.addLayout(head)
        for t in g.tracks:
            lay.addWidget(_TrackRow(page, t, t.id == best.id and len({x.quality_score for x in g.tracks}) > 1))


class DuplicatesPage(QWidget):
    toast = Signal(str, str)
    toastAction = Signal(str, str, str, object)

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._task = None
        self._result: DuplicateResult | None = None
        self._shown = {0: PAGE_SIZE, 1: PAGE_SIZE}
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 18)
        root.setSpacing(12)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("Duplicates", "PageTitle"))
        titles.addWidget(label("Find identical files and the same song saved more than once. "
                               "Nothing is removed automatically.", "PageSubtitle"))
        header.addLayout(titles)
        header.addStretch(1)
        self.scan_btn = button("Find duplicates", "Primary", "search", self.start)
        header.addWidget(self.scan_btn)
        root.addLayout(header)

        self.progress_row = QFrame()
        self.progress_row.setObjectName("Banner")
        pr = QHBoxLayout(self.progress_row)
        pr.setContentsMargins(14, 10, 10, 10)
        self.progress_text = label("", None)
        pr.addWidget(self.progress_text, 1)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(240)
        pr.addWidget(self.progress)
        pr.addWidget(button("Cancel", None, None, self.cancel))
        self.progress_row.hide()
        root.addWidget(self.progress_row)

        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.addTab("Identical files")
        self.tabs.addTab("Possible duplicates")
        self.tabs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.tabs.currentChanged.connect(lambda _i: self._render())
        root.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self.summary = label("", "Muted")
        root.addWidget(self.summary)

        self.stack = QStackedWidget()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.list_host = QWidget()
        self.list_lay = QVBoxLayout(self.list_host)
        self.list_lay.setContentsMargins(0, 0, 6, 0)
        self.list_lay.setSpacing(10)
        self.scroll.setWidget(self.list_host)
        self.stack.addWidget(self.scroll)
        self.empty = EmptyState("duplicates", "Look for duplicates",
                                "SwipeTune compares file contents to find identical copies, and artist, title and "
                                "length to find the same song in different formats or with different names.")
        self.stack.addWidget(self.empty)
        self.stack.setCurrentIndex(1)
        root.addWidget(self.stack, 1)
        self.tabs.hide()
        self.summary.hide()
        ctx.statusesChanged.connect(self._on_statuses)
        ctx.libraryChanged.connect(self._on_library)

    def on_shown(self) -> None:
        if self._result is None and self.ctx.last_duplicates is not None:
            self._result = self.ctx.last_duplicates
            self._render()

    # -- scanning ------------------------------------------------------------------------
    def start(self) -> None:
        if self._task is not None:
            return
        if not self.ctx.library.counts()["total"]:
            self.toast.emit("Add a music folder first", "info")
            return
        self.scan_btn.setEnabled(False)
        self.progress_row.show()
        self.progress_text.setText("Comparing files…")
        self.progress.setRange(0, 0)
        self._task = self.ctx.find_duplicates(self._on_progress, self._on_done, self._on_failed)

    def cancel(self) -> None:
        if self._task:
            self._task.cancel()

    def _on_progress(self, prog: DuplicateProgress) -> None:
        if prog.total:
            self.progress.setRange(0, prog.total)
            self.progress.setValue(prog.done)
            self.progress_text.setText(f"Checking file contents… {prog.done:,} of {prog.total:,} candidates")

    def _on_done(self, result: DuplicateResult) -> None:
        self._task = None
        self.scan_btn.setEnabled(True)
        self.scan_btn.setText("Search again")
        self.progress_row.hide()
        self._result = result
        self._shown = {0: PAGE_SIZE, 1: PAGE_SIZE}
        self._render()
        if result.cancelled:
            self.toast.emit("Duplicate search cancelled; showing partial results", "warning")

    def _on_failed(self, message: str) -> None:
        self._task = None
        self.scan_btn.setEnabled(True)
        self.progress_row.hide()
        self.toast.emit(f"Duplicate search failed: {message}", "error")

    # -- rendering -------------------------------------------------------------------------
    def _render(self) -> None:
        r = self._result
        while self.list_lay.count():
            it = self.list_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if r is None:
            self.stack.setCurrentIndex(1)
            return
        self.tabs.show()
        self.summary.show()
        self.tabs.setTabText(0, f"Identical files  {len(r.exact):,}")
        self.tabs.setTabText(1, f"Possible duplicates  {len(r.similar):,}")
        idx = self.tabs.currentIndex()
        groups = r.exact if idx == 0 else r.similar
        rec = sum(g.reclaimable for g in groups)
        if idx == 0:
            self.summary.setText(f"{plural(len(groups), 'group')} of byte-identical files · "
                                 f"{format_size(rec)} could be freed by keeping one copy of each.")
        else:
            tol = self.ctx.settings.get("scan.duplicate_tolerance")
            self.summary.setText(f"{plural(len(groups), 'group')} with the same artist and title and lengths within "
                                 f"{tol} s. Compare quality before deciding.")
        if not groups:
            self.empty.set_icon("check_circle")
            self.empty.title.setText("No duplicates found" if idx == 0 else "No likely duplicates found")
            self.empty.text.setText("Nice and tidy.")
            self.stack.setCurrentIndex(1)
            return
        self.stack.setCurrentIndex(0)
        limit = self._shown.get(idx, PAGE_SIZE)
        for g in groups[:limit]:
            g.tracks = self._fresh(g.tracks)
            if len(g.tracks) >= 2:
                self.list_lay.addWidget(_GroupCard(self, g))
        if len(groups) > limit:
            more = QPushButton(f"Show {min(PAGE_SIZE, len(groups) - limit)} more")
            more.clicked.connect(lambda: self._more(idx))
            self.list_lay.addWidget(more, 0, Qt.AlignmentFlag.AlignHCenter)
        self.list_lay.addStretch(1)

    def _fresh(self, tracks: list[Track]) -> list[Track]:
        """Re-read statuses (they may have changed since the search) and drop removed tracks."""
        fresh = {t.id: t for t in self.ctx.library.tracks_by_ids([t.id for t in tracks])}
        return [fresh[t.id] for t in tracks if t.id in fresh and not fresh[t.id].missing]

    def _more(self, idx: int) -> None:
        self._shown[idx] = self._shown.get(idx, PAGE_SIZE) + PAGE_SIZE
        self._render()

    def _on_statuses(self, _ids) -> None:
        if self._result is not None and self.isVisible():
            pos = self.scroll.verticalScrollBar().value()
            self._render()
            self.scroll.verticalScrollBar().setValue(pos)

    def _on_library(self) -> None:
        if self._result is not None and self.isVisible():
            self._render()

    # -- actions -------------------------------------------------------------------------------
    def set_status(self, tracks: list[Track], status: str) -> None:
        ch = self.ctx.set_status([t.id for t in tracks], status, "duplicates")
        if ch.changed:
            verb = "Kept" if status == KEEP else "Marked for deletion"
            self.toastAction.emit(f"{verb}: {plural(len(ch.changed), 'song')}", "success", "Undo", None)

    def keep_best(self, best: Track, others: list[Track]) -> None:
        self.ctx.set_status([best.id], KEEP, "duplicates")
        ch = self.ctx.set_status([t.id for t in others], DELETE, "duplicates")
        self.toastAction.emit(f"Kept the best copy, {plural(len(ch.changed), 'other')} added to the deletion queue",
                              "success", "Undo", None)

    def play(self, t: Track) -> None:
        win = self.window()
        if hasattr(win, "play_in_library_player"):
            win.play_in_library_player(t)
