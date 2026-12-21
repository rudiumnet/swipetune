"""Deletion Queue page: review, then safely process songs marked for deletion."""

from __future__ import annotations

import os
import time

from PySide6.QtCore import QModelIndex, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
                               QStackedWidget, QTableView, QTableWidget, QTableWidgetItem, QTabBar, QVBoxLayout,
                               QWidget)

from ...core.context import AppContext
from ...core.settings import DELETE_METHODS
from ...core.utils import format_size, plural
from ...files.deletion_queue import DeletionProgress, DeletionReport
from ...files.file_operations import FileSafetyError
from ...music.library_manager import open_in_file_manager
from ...music.models import Track
from .. import icons, theme
from ..components.widgets import EmptyState, StatCard, button, label, theme_bus
from ..dialogs.common import confirm, inform
from ..dialogs.deletion_dialogs import ConfirmDeletionDialog, DeletionReportDialog
from .library_page import LibraryDelegate, LibraryModel

GRACE_SECONDS = 5
METHOD_HELP = {
    "recycle": "Recoverable from the Windows Recycle Bin (local drives only).",
    "quarantine": "Moved to SwipeTune's quarantine folder; restore any time.",
    "permanent": "Erased from disk. Cannot be undone.",
}


class DeletionQueuePage(QWidget):
    toast = Signal(str, str)
    toastAction = Signal(str, str, str, object)
    busyChanged = Signal(bool)

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._task = None
        self._pending_run: tuple[list[int], str] | None = None
        self._grace_left = 0
        self._dirty = True
        self._build()
        self._wire()

    # -- UI -----------------------------------------------------------------------------
    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 18)
        root.setSpacing(12)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("Deletion Queue", "PageTitle"))
        titles.addWidget(label("Songs you marked for deletion wait here. Nothing is deleted until you confirm.",
                               "PageSubtitle"))
        header.addLayout(titles)
        header.addStretch(1)
        root.addLayout(header)

        self.tabs = QTabBar()
        self.tabs.setDrawBase(False)
        self.tabs.setExpanding(False)
        self.tabs.addTab("Queue")
        self.tabs.addTab("Quarantine")
        self.tabs.addTab("History")
        self.tabs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        root.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # Queue tab -----------------------------------------------------------------
        q = QWidget()
        ql = QVBoxLayout(q)
        ql.setContentsMargins(0, 6, 0, 0)
        ql.setSpacing(12)
        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.card_count = StatCard("Files queued", "trash", "danger")
        self.card_size = StatCard("Space to recover", "disk", "accent")
        self.card_after = StatCard("Library after cleanup", "library", "success")
        for c in (self.card_count, self.card_size, self.card_after):
            cards.addWidget(c, 1)
        ql.addLayout(cards)

        method_row = QHBoxLayout()
        method_row.setSpacing(10)
        method_row.addWidget(label("Delete method", "Muted"))
        self.method = QComboBox()
        for key, text in DELETE_METHODS.items():
            self.method.addItem(text, key)
        self.method.setMinimumWidth(230)
        method_row.addWidget(self.method)
        self.method_help = label("", "Faint")
        method_row.addWidget(self.method_help, 1)
        ql.addLayout(method_row)

        self.qstack = QStackedWidget()
        self.model = LibraryModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setItemDelegate(LibraryDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSortingEnabled(True)
        self.table.setShowGrid(False)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(42)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        for col in (4, 5, 7):
            self.table.setColumnHidden(col, True)
        for i, w in enumerate([52, 260, 180, 180, 70, 110, 90, 130, 300]):
            self.table.setColumnWidth(i, w)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.qstack.addWidget(self.table)
        self.empty = EmptyState("check_circle", "The deletion queue is empty",
                                "Songs you swipe left (or mark for deletion in the Library) appear here. "
                                "You can still change your mind before anything is deleted.")
        self.qstack.addWidget(self.empty)
        ql.addWidget(self.qstack, 1)

        # grace / progress banner
        self.banner = QFrame()
        self.banner.setObjectName("Banner")
        bl = QHBoxLayout(self.banner)
        bl.setContentsMargins(14, 10, 10, 10)
        bl.setSpacing(12)
        self.banner_text = QLabel()
        self.banner_text.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        bl.addWidget(self.banner_text, 1)
        self.banner_bar = QProgressBar()
        self.banner_bar.setFixedWidth(220)
        bl.addWidget(self.banner_bar)
        self.banner_btn = button("Undo", None, "undo", self._banner_action)
        bl.addWidget(self.banner_btn)
        self.banner.hide()
        ql.addWidget(self.banner)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.b_keep = button("Keep instead", None, "heart", self._keep_instead)
        self.b_back = button("Return to review", None, "review", self._return_to_review)
        self.b_play = button("Play", None, "play", self._play)
        self.b_folder = button("Show in folder", None, "folder", self._show)
        for b in (self.b_keep, self.b_back, self.b_play, self.b_folder):
            actions.addWidget(b)
        actions.addStretch(1)
        self.b_apply_sel = button("Apply to selected", None, None, lambda: self._apply(selected_only=True))
        self.b_apply_all = button("Apply to all", "Primary", "trash", lambda: self._apply(selected_only=False))
        actions.addWidget(self.b_apply_sel)
        actions.addWidget(self.b_apply_all)
        ql.addLayout(actions)
        self.stack.addWidget(q)

        # Quarantine tab ---------------------------------------------------------------
        qt = QWidget()
        qtl = QVBoxLayout(qt)
        qtl.setContentsMargins(0, 6, 0, 0)
        qtl.setSpacing(12)
        qhead = QHBoxLayout()
        self.q_info = label("", "Muted", wrap=True)
        qhead.addWidget(self.q_info, 1)
        qhead.addWidget(button("Open quarantine folder", None, "open",
                               lambda: open_in_file_manager(str(self.ctx.quarantine.folder()))))
        qtl.addLayout(qhead)
        self.q_table = QTableWidget(0, 5)
        self.q_table.setHorizontalHeaderLabels(["Title", "Artist", "Original location", "Size", "Quarantined"])
        self.q_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.q_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.q_table.verticalHeader().hide()
        self.q_table.verticalHeader().setDefaultSectionSize(38)
        self.q_table.setShowGrid(False)
        self.q_table.horizontalHeader().setStretchLastSection(True)
        self.q_table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i, w in enumerate([240, 170, 360, 90, 150]):
            self.q_table.setColumnWidth(i, w)
        qtl.addWidget(self.q_table, 1)
        qa = QHBoxLayout()
        qa.addWidget(button("Restore selected", "Primary", "restore", self._restore))
        qa.addStretch(1)
        qa.addWidget(button("Delete selected permanently…", None, "trash", lambda: self._purge(False)))
        qa.addWidget(button("Empty quarantine…", "Danger", None, lambda: self._purge(True)))
        qtl.addLayout(qa)
        self.stack.addWidget(qt)

        # History tab --------------------------------------------------------------------
        ht = QWidget()
        htl = QVBoxLayout(ht)
        htl.setContentsMargins(0, 6, 0, 0)
        htl.setSpacing(10)
        self.h_info = label("", "Muted")
        htl.addWidget(self.h_info)
        self.h_table = QTableWidget(0, 6)
        self.h_table.setHorizontalHeaderLabels(["When", "Song", "Method", "Result", "Size", "Path"])
        self.h_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.h_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.h_table.verticalHeader().hide()
        self.h_table.verticalHeader().setDefaultSectionSize(34)
        self.h_table.setShowGrid(False)
        self.h_table.horizontalHeader().setStretchLastSection(True)
        self.h_table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for i, w in enumerate([140, 260, 130, 200, 80, 300]):
            self.h_table.setColumnWidth(i, w)
        htl.addWidget(self.h_table, 1)
        self.stack.addWidget(ht)

    def _wire(self) -> None:
        self.tabs.currentChanged.connect(self._on_tab)
        self.method.currentIndexChanged.connect(self._on_method)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_buttons())
        self.table.doubleClicked.connect(lambda _i: self._play())
        self.ctx.statusesChanged.connect(self._on_changed)
        self.ctx.libraryChanged.connect(self._on_changed)
        self.ctx.settings.changed.connect(self._on_setting)
        self._grace = QTimer(self)
        self._grace.setInterval(100)
        self._grace.timeout.connect(self._grace_tick)
        self._set_method(self.ctx.settings.get("files.delete_method"))
        theme_bus().changed.connect(self._on_theme)

    def _on_theme(self) -> None:
        self.table.viewport().update()

    def _on_setting(self, key, value) -> None:
        if key == "files.delete_method":
            self._set_method(value)

    def _set_method(self, method: str) -> None:
        idx = self.method.findData(method)
        self.method.blockSignals(True)
        self.method.setCurrentIndex(max(0, idx))
        self.method.blockSignals(False)
        self._update_method_ui()

    def _on_method(self, _i) -> None:
        self._update_method_ui()

    def _update_method_ui(self) -> None:
        m = self.method.currentData()
        self.method_help.setText(METHOD_HELP.get(m, ""))
        self.b_apply_all.setObjectName("Danger" if m == "permanent" else "Primary")
        self.b_apply_all.style().unpolish(self.b_apply_all)
        self.b_apply_all.style().polish(self.b_apply_all)
        self._update_buttons()

    # -- data -------------------------------------------------------------------------
    def _on_changed(self, *_):
        if self.isVisible() and self._task is None:
            self.reload()
        else:
            self._dirty = True

    def on_shown(self) -> None:
        if self._dirty:
            self.reload()

    def reload(self) -> None:
        self._dirty = False
        items = self.ctx.deletion.items()
        self.model.set_rows(items)
        count, size = self.ctx.deletion.summary()
        total = self.ctx.library.total_size()
        missing = sum(1 for t in items if t.missing)
        self.card_count.set(f"{count:,}", f"{missing} missing on disk" if missing else "ready to process")
        self.card_size.set(format_size(size), f"{size / total * 100:.1f}% of your library" if total else "")
        self.card_after.set(format_size(max(0, total - size)), f"from {format_size(total)}")
        self.qstack.setCurrentIndex(0 if items else 1)
        self.tabs.setTabText(0, f"Queue  {count:,}" if count else "Queue")
        qitems = self.ctx.quarantine.items()
        self.tabs.setTabText(1, f"Quarantine  {len(qitems):,}" if qitems else "Quarantine")
        self._update_buttons()
        if self.stack.currentIndex() == 1:
            self._fill_quarantine(qitems)
        elif self.stack.currentIndex() == 2:
            self._fill_history()

    def _on_tab(self, i: int) -> None:
        self.stack.setCurrentIndex(i)
        if i == 1:
            self._fill_quarantine()
        elif i == 2:
            self._fill_history()

    def selected(self) -> list[Track]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [t for t in (self.model.track_at(r) for r in rows) if t is not None]

    def _update_buttons(self) -> None:
        sel = self.selected()
        busy = self._task is not None or self._grace.isActive()
        n_all = sum(1 for t in self.model.rows if not t.missing)
        for b in (self.b_keep, self.b_back):
            b.setEnabled(bool(sel) and not busy)
        self.b_play.setEnabled(len(sel) == 1 and not sel[0].missing and not busy)
        self.b_folder.setEnabled(len(sel) == 1)
        self.b_apply_sel.setEnabled(bool(sel) and not busy)
        self.b_apply_sel.setText(f"Apply to selected ({len(sel)})" if sel else "Apply to selected")
        self.b_apply_all.setEnabled(n_all > 0 and not busy)
        verb = {"recycle": "Move {n} to Recycle Bin", "quarantine": "Quarantine {n}",
                "permanent": "Delete {n} permanently"}[self.method.currentData()]
        self.b_apply_all.setText(verb.format(n=plural(n_all, "file")))
        self.method.setEnabled(not busy)

    # -- queue actions -------------------------------------------------------------------
    def _keep_instead(self) -> None:
        sel = self.selected()
        if sel:
            ch = self.ctx.set_status([t.id for t in sel], "keep", "queue")
            self.toastAction.emit(f"Kept {plural(len(ch.changed), 'song')}", "success", "Undo", None)

    def _return_to_review(self) -> None:
        sel = self.selected()
        if sel:
            ch = self.ctx.set_status([t.id for t in sel], "pending", "queue")
            self.toastAction.emit(f"{plural(len(ch.changed), 'song')} returned to review", "success", "Undo", None)

    def _play(self) -> None:
        sel = self.selected()
        if len(sel) == 1 and not sel[0].missing:
            # Reuse the library page's mini player through the main window.
            win = self.window()
            if hasattr(win, "play_in_library_player"):
                win.play_in_library_player(sel[0])

    def _show(self) -> None:
        sel = self.selected()
        if sel:
            open_in_file_manager(sel[0].path)

    # -- applying ---------------------------------------------------------------------------
    def _apply(self, selected_only: bool) -> None:
        tracks = self.selected() if selected_only else list(self.model.rows)
        missing = [t for t in tracks if t.missing]
        tracks = [t for t in tracks if not t.missing]
        if not tracks:
            if missing:
                inform(self, "Files not found", "The selected files are missing on disk. Rescan your library "
                       "or reconnect the drive they are on.", "warning")
            return
        method = self.method.currentData()
        if method == "recycle":
            blocked = [t for t in tracks if self.ctx.fileops.recycle_problem(t.path)]
            if blocked:
                note = (f"{plural(len(blocked), 'file')} are on a network or removable drive, which has no Recycle "
                        "Bin. Use the quarantine method for those.")
                if len(blocked) == len(tracks):
                    inform(self, "No Recycle Bin on this drive", note, "warning")
                    return
                if not confirm(self, "Some files can't go to the Recycle Bin",
                               note + f"\n\nContinue with the other {plural(len(tracks) - len(blocked), 'file')}? "
                               "The skipped ones stay in the queue.", "Continue"):
                    return
                blocked_ids = {t.id for t in blocked}
                tracks = [t for t in tracks if t.id not in blocked_ids]
        if method == "quarantine":
            try:
                self.ctx.quarantine.check_folder_location()
            except FileSafetyError as exc:
                inform(self, "Quarantine folder problem", f"{exc}\n\nChoose another folder in Settings.", "warning")
                return
        must_confirm = method == "permanent" or bool(self.ctx.settings.get("files.confirm_delete"))
        if must_confirm:
            dlg = ConfirmDeletionDialog(self, tracks, method, str(self.ctx.quarantine.folder()))
            if dlg.exec() != ConfirmDeletionDialog.DialogCode.Accepted:
                return
        self._pending_run = ([t.id for t in tracks], method)
        self._grace_left = GRACE_SECONDS * 10
        verb = {"recycle": "Moving {n} to the Recycle Bin", "quarantine": "Moving {n} to quarantine",
                "permanent": "Permanently deleting {n}"}[method].format(n=plural(len(tracks), "file"))
        self._grace_verb = verb
        self.banner.setObjectName("DangerBanner" if method == "permanent" else "Banner")
        self.banner.style().unpolish(self.banner)
        self.banner.style().polish(self.banner)
        self.banner_btn.setText("Undo")
        self.banner_bar.setRange(0, self._grace_left)
        self.banner.show()
        self._grace.start()
        self._grace_tick()
        self._update_buttons()
        self.busyChanged.emit(True)

    def _grace_tick(self) -> None:
        if self._grace_left <= 0:
            self._grace.stop()
            self._run()
            return
        secs = (self._grace_left + 9) // 10
        self.banner_text.setText(f"{self._grace_verb} in {secs}…")
        self.banner_bar.setValue(self._grace_left)
        self._grace_left -= 1

    def _banner_action(self) -> None:
        if self._grace.isActive():
            self._grace.stop()
            self._pending_run = None
            self.banner.hide()
            self._update_buttons()
            self.busyChanged.emit(False)
            self.toast.emit("Cancelled. No files were touched.", "info")
        elif self._task is not None:
            self._task.cancel()
            self.banner_btn.setEnabled(False)
            self.banner_text.setText("Stopping after the current file…")

    def _run(self) -> None:
        if not self._pending_run:
            return
        ids, method = self._pending_run
        self._pending_run = None
        self.banner_btn.setText("Stop")
        self.banner_btn.setEnabled(True)
        self.banner_bar.setRange(0, len(ids))
        self.banner_bar.setValue(0)
        self.banner_text.setText("Starting…")
        self._task = self.ctx.execute_deletion(ids, method, self._on_progress, self._on_finished, self._on_failed)
        self._update_buttons()

    def _on_progress(self, prog: DeletionProgress) -> None:
        self.banner_bar.setValue(prog.done)
        if prog.current:
            self.banner_text.setText(f"Processing {prog.done + 1:,} of {prog.total:,}: {prog.current}")

    def _on_finished(self, report: DeletionReport) -> None:
        self._task = None
        self.banner.hide()
        self.busyChanged.emit(False)
        self.reload()
        DeletionReportDialog(self, report).exec()

    def _on_failed(self, message: str) -> None:
        self._task = None
        self.banner.hide()
        self.busyChanged.emit(False)
        self.reload()
        inform(self, "Deletion stopped", f"Something went wrong: {message}\nNo further files were touched.", "warning")

    def is_busy(self) -> bool:
        return self._task is not None or self._grace.isActive()

    # -- quarantine ----------------------------------------------------------------------------
    def _fill_quarantine(self, items=None) -> None:
        items = items if items is not None else self.ctx.quarantine.items()
        self._q_items = items
        self.q_info.setText(f"{plural(len(items), 'file')} · {format_size(sum(i.size for i in items))} in "
                            f"{self.ctx.quarantine.folder()}")
        self.q_table.setRowCount(len(items))
        p = theme.current()
        for r, it in enumerate(items):
            cells = [it.display_title, it.artist or "Unknown artist", it.original_path, format_size(it.size),
                     time.strftime("%d %b %Y %H:%M", time.localtime(it.moved_at))]
            for c, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip(it.quarantine_path if c == 2 else text)
                if not it.exists:
                    cell.setForeground(p.c("danger"))
                self.q_table.setItem(r, c, cell)

    def _selected_q(self):
        rows = sorted({i.row() for i in self.q_table.selectionModel().selectedRows()})
        return [self._q_items[r] for r in rows if r < len(self._q_items)]

    def _restore(self) -> None:
        items = self._selected_q()
        if not items:
            self.toast.emit("Select files to restore first", "info")
            return
        ok, errors = 0, []
        for it in items:
            try:
                self.ctx.quarantine.restore(it)
                ok += 1
            except (FileSafetyError, OSError) as exc:
                errors.append(f"{it.display_title}: {exc}")
        if ok:
            self.ctx.start_scan()  # re-adds restored files to the library
        self._fill_quarantine()
        self.reload()
        if errors:
            inform(self, "Some files were not restored", "\n".join(errors[:12]), "warning")
        else:
            self.toast.emit(f"Restored {plural(ok, 'file')} to their original folders", "success")

    def _purge(self, everything: bool) -> None:
        items = list(self._q_items) if everything else self._selected_q()
        if not items:
            self.toast.emit("Nothing selected", "info")
            return
        size = sum(i.size for i in items)
        if not confirm(self, "Delete permanently?",
                       f"{plural(len(items), 'file')} ({format_size(size)}) will be erased from the quarantine "
                       "folder. This can't be undone.", "Delete permanently", danger=True):
            return
        errors = []
        for it in items:
            try:
                self.ctx.quarantine.purge(it)
            except (FileSafetyError, OSError) as exc:
                errors.append(f"{it.display_title}: {exc}")
        self._fill_quarantine()
        self.reload()
        if errors:
            inform(self, "Some files were not deleted", "\n".join(errors[:12]), "warning")
        else:
            self.toast.emit(f"Deleted {plural(len(items), 'file')} · freed {format_size(size)}", "success")

    # -- history ---------------------------------------------------------------------------------
    def _fill_history(self) -> None:
        rows = self.ctx.deletion.history()
        freed = self.ctx.deletion.freed_total()
        self.h_info.setText(f"{plural(len(rows), 'entry', 'entries')} · {format_size(freed)} freed in total "
                            "(quarantined files count once they are deleted from quarantine)")
        self.h_table.setRowCount(len(rows))
        p = theme.current()
        for r, row in enumerate(rows):
            ok = bool(row["success"])
            cells = [time.strftime("%d %b %Y %H:%M", time.localtime(row["created_at"])),
                     f"{row['title']} — {row['artist']}",
                     {"purge": "Deleted from quarantine"}.get(row["method"], DELETE_METHODS.get(row["method"], row["method"])),
                     "Done" if ok else (row["error"] or "Failed"), format_size(row["size"]), row["path"]]
            for c, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text if c != 5 else (row["destination"] or text))
                if c == 3:
                    cell.setForeground(p.c("success" if ok else "danger"))
                self.h_table.setItem(r, c, cell)
