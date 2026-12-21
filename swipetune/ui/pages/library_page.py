"""Library page: searchable, sortable table of every scanned song."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFont, QGuiApplication, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMenu, QPushButton, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableView,
                               QVBoxLayout, QWidget)

from ...audio.format_support import format_label
from ...core.context import AppContext
from ...core.utils import format_duration, format_ms, format_size, plural
from ...music.library_manager import LibraryFilter, open_in_file_manager
from ...music.models import DELETE, KEEP, PENDING, SKIP, STATUS_SHORT, Track
from .. import icons, theme
from ..components.artwork import provider
from ..components.widgets import IconButton, SeekBar, button, draw_pill, label, theme_bus
from ..dialogs.folders_dialog import FoldersDialog

COLUMNS = [("", "art"), ("Title", "title"), ("Artist", "artist"), ("Album", "album"), ("Time", "duration"),
           ("Format", "format"), ("Size", "size"), ("Status", "status"), ("Location", "folder")]
STATUS_ORDER = {PENDING: 0, KEEP: 1, SKIP: 2, DELETE: 3}

SORT_KEYS: dict[str, Callable[[Track], object]] = {
    "title": lambda t: t.display_title.casefold(),
    "artist": lambda t: (t.display_artist.casefold(), (t.album or "").casefold(), t.disc_no or 0, t.track_no or 0),
    "album": lambda t: ((t.album or "\uffff").casefold(), t.disc_no or 0, t.track_no or 0),
    "duration": lambda t: t.duration or 0,
    "format": lambda t: (t.ext, -(t.bitrate or 0)),
    "size": lambda t: t.size,
    "status": lambda t: (STATUS_ORDER.get(t.status, 9), t.display_title.casefold()),
    "folder": lambda t: t.folder.casefold(),
    "art": lambda t: (0 if t.artwork_key else 1),
}


class LibraryModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[Track] = []
        self._sort: tuple[int, Qt.SortOrder] | None = None

    def set_rows(self, rows: list[Track]) -> None:
        self.beginResetModel()
        self.rows = rows
        if self._sort:
            self._apply_sort(*self._sort)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section][0]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole:
            if COLUMNS[section][1] in ("duration", "size"):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        t = self.rows[index.row()]
        key = COLUMNS[index.column()][1]
        if role == Qt.ItemDataRole.DisplayRole:
            if key == "title":
                return t.display_title
            if key == "artist":
                return t.display_artist
            if key == "album":
                return t.display_album
            if key == "duration":
                return format_duration(t.duration)
            if key == "format":
                return t.format_label + (f" · {t.bitrate}k" if t.bitrate and not t.lossless else "")
            if key == "size":
                return format_size(t.size)
            if key == "status":
                return "Missing" if t.missing else STATUS_SHORT.get(t.status, t.status)
            if key == "folder":
                return t.folder
        elif role == Qt.ItemDataRole.ToolTipRole:
            tip = t.path
            if t.play_error:
                tip += f"\nPlayback problem: {t.play_error}"
            if t.metadata_error:
                tip += f"\nTag problem: {t.metadata_error}"
            return tip
        elif role == Qt.ItemDataRole.TextAlignmentRole:
            if key in ("duration", "size"):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        elif role == Qt.ItemDataRole.UserRole:
            return t
        elif role == Qt.ItemDataRole.FontRole and key == "title":
            return theme.ui_font(9.5, QFont.Weight.DemiBold)
        elif role == Qt.ItemDataRole.ForegroundRole and key in ("artist", "album", "folder", "duration", "size", "format"):
            return theme.current().c("muted")
        return None

    def sort(self, column, order=Qt.SortOrder.AscendingOrder):
        self.layoutAboutToBeChanged.emit()
        self._sort = (column, order)
        self._apply_sort(column, order)
        self.layoutChanged.emit()

    def _apply_sort(self, column, order):
        key = SORT_KEYS[COLUMNS[column][1]]
        self.rows.sort(key=key, reverse=(order == Qt.SortOrder.DescendingOrder))

    def track_at(self, row: int) -> Track | None:
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def row_of(self, track_id: int) -> int:
        for i, t in enumerate(self.rows):
            if t.id == track_id:
                return i
        return -1


class LibraryDelegate(QStyledItemDelegate):
    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex):
        key = COLUMNS[index.column()][1]
        t: Track = index.data(Qt.ItemDataRole.UserRole)
        if key not in ("art", "status") or t is None:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else None
        if style:
            style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        r = option.rect
        if key == "art":
            size = min(r.height() - 8, 32)
            pm = provider().thumb(t, size, painter.device().devicePixelRatioF() if painter.device() else 1.0, 5)
            painter.drawPixmap(int(r.center().x() - size / 2), int(r.center().y() - size / 2), pm)
        else:
            status = "missing" if t.missing else t.status
            text = "Missing" if t.missing else STATUS_SHORT.get(t.status, t.status)
            col = theme.current().status_color(status)
            pill = QRectF(r.left() + 6, r.center().y() - 11, min(r.width() - 12, 104), 22)
            draw_pill(painter, pill, text, col)

    def sizeHint(self, option, index):
        s = super().sizeHint(option, index)
        return QSize(s.width(), max(s.height(), 36))


class MiniPlayer(QFrame):
    """Bottom bar for full-song playback started from the library."""

    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("Panel")
        self.track: Track | None = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(12)
        self.art = QLabel()
        self.art.setFixedSize(40, 40)
        lay.addWidget(self.art)
        info = QVBoxLayout()
        info.setSpacing(0)
        self.title = QLabel()
        self.title.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        self.artist = label("", "Muted")
        info.addWidget(self.title)
        info.addWidget(self.artist)
        w = QWidget()
        w.setLayout(info)
        w.setFixedWidth(240)
        lay.addWidget(w)
        self.play = IconButton("pause", 20, "Play / pause", role="text")
        self.play.setFixedSize(38, 38)
        self.play.clicked.connect(self._toggle)
        lay.addWidget(self.play)
        self.pos = label("0:00", "Muted")
        self.pos.setFixedWidth(44)
        self.pos.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.pos)
        self.seek = SeekBar()
        self.seek.seekRequested.connect(lambda ms: self.ctx.engine.seek(ms))
        lay.addWidget(self.seek, 1)
        self.total = label("0:00", "Muted")
        self.total.setFixedWidth(44)
        lay.addWidget(self.total)
        close = IconButton("x", 16, "Stop", role="muted")
        close.clicked.connect(self.stop)
        lay.addWidget(close)
        e = ctx.engine
        e.positionChanged.connect(self._on_pos)
        e.durationChanged.connect(self._on_dur)
        e.playingChanged.connect(self._on_playing)
        e.sourceChanged.connect(self._on_source)
        e.errorOccurred.connect(self._on_error)
        self.hide()

    def play_track(self, t: Track) -> None:
        self.track = t
        self.title.setText(t.display_title)
        self.artist.setText(t.display_artist)
        self.art.setPixmap(provider().thumb(t, 40, self.devicePixelRatioF(), 6))
        self.seek.set_window(0, -1)
        self.seek.set_duration(int(t.duration * 1000))
        self.total.setText(format_duration(t.duration, "0:00"))
        self.ctx.engine.load(t.path, 0, autoplay=True, owner="library")
        self.show()

    def stop(self) -> None:
        if self.ctx.engine.owner == "library":
            self.ctx.engine.stop()
        self.hide()

    def _mine(self) -> bool:
        return self.ctx.engine.owner == "library"

    def _toggle(self):
        if self._mine():
            self.ctx.engine.toggle()
        elif self.track:
            self.play_track(self.track)

    def _on_pos(self, ms):
        if self._mine():
            self.seek.set_position(ms)
            self.pos.setText(format_ms(ms))

    def _on_dur(self, ms):
        if self._mine() and ms > 0:
            self.seek.set_duration(ms)
            self.total.setText(format_ms(ms))

    def _on_playing(self, playing):
        self.play.set_icon_name("pause" if (playing and self._mine()) else "play")

    def _on_source(self, path, owner):
        if owner != "library":
            self.play.set_icon_name("play")

    def _on_error(self, path, message):
        if self._mine() and self.track and path == self.track.path:
            self.artist.setText(f"Can't play: {message}")


class LibraryPage(QWidget):
    toast = Signal(str, str)
    toastAction = Signal(str, str, str, object)  # message, kind, action text, callback
    requestReview = Signal()

    def __init__(self, ctx: AppContext, player: MiniPlayer | None = None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._status = "all"
        self._dirty = True
        self._external_player = player
        self._build()
        self._wire()

    def _build(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 22, 28, 18)
        root.setSpacing(12)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("Library", "PageTitle"))
        self.subtitle = label("", "PageSubtitle")
        titles.addWidget(self.subtitle)
        header.addLayout(titles)
        header.addStretch(1)
        header.addWidget(button("Music folders", None, "folder", self._manage_folders))
        self.rescan_btn = button("Rescan", None, "refresh", lambda: self.ctx.start_scan())
        header.addWidget(self.rescan_btn)
        header.addWidget(button("Add folder", "Primary", "folder_plus", self._add_folder))
        root.addLayout(header)

        filters = QHBoxLayout()
        filters.setSpacing(10)
        self.search = QLineEdit()
        self.search.setObjectName("Search")
        self.search.setPlaceholderText("Search title, artist or album   (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumWidth(320)
        self._search_icon = QLabel(self.search)
        self._search_icon.setFixedSize(18, 18)
        self._search_icon.move(11, 10)
        filters.addWidget(self.search, 2)
        self.field = QComboBox()
        for text, key in (("All fields", "all"), ("Title", "title"), ("Artist", "artist"), ("Album", "album")):
            self.field.addItem(text, key)
        filters.addWidget(self.field)
        self.fmt = QComboBox()
        self.fmt.setMinimumWidth(130)
        filters.addWidget(self.fmt)
        filters.addStretch(1)
        self.missing_btn = button("Remove missing entries", None, "trash", self._remove_missing)
        self.missing_btn.hide()
        filters.addWidget(self.missing_btn)
        root.addLayout(filters)

        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.chips: dict[str, QPushButton] = {}
        for key, text in (("all", "All"), ("pending", "Pending"), ("keep", "Kept"), ("skip", "Skipped"),
                          ("delete", "Marked for deletion"), ("missing", "Missing")):
            b = QPushButton(text)
            b.setObjectName("Chip")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(lambda _=False, k=key: self._set_status_filter(k))
            chips.addWidget(b)
            self.chips[key] = b
        self.chips["all"].setChecked(True)
        chips.addStretch(1)
        self.count_label = label("", "Faint")
        chips.addWidget(self.count_label)
        root.addLayout(chips)

        self.model = LibraryModel(self)
        self.table = QTableView()
        self.table.setObjectName("Library")
        self.table.setModel(self.model)
        self.table.setItemDelegate(LibraryDelegate(self.table))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSortingEnabled(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(32 if theme.current().compact else 42)
        self.table.horizontalHeader().setHighlightSections(False)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        hh.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        widths = [52, 240, 170, 170, 64, 110, 80, 124, 200]
        for i, w in enumerate(widths):
            self.table.setColumnWidth(i, w)
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setStretchLastSection(False)
        self.table.sortByColumn(2, Qt.SortOrder.AscendingOrder)
        root.addWidget(self.table, 1)

        self.selection_bar = QFrame()
        self.selection_bar.setObjectName("Banner")
        sb = QHBoxLayout(self.selection_bar)
        sb.setContentsMargins(14, 8, 10, 8)
        sb.setSpacing(8)
        self.sel_label = QLabel()
        self.sel_label.setFont(theme.ui_font(10, QFont.Weight.DemiBold))
        sb.addWidget(self.sel_label)
        sb.addStretch(1)
        self.b_play = button("Play", None, "play", self._play_selected)
        self.b_review = button("Review now", None, "review", self._review_selected)
        self.b_keep = button("Keep", None, "heart", lambda: self._bulk(KEEP))
        self.b_skip = button("Skip", None, "skip", lambda: self._bulk(SKIP))
        self.b_delete = button("Mark for deletion", None, "x", lambda: self._bulk(DELETE))
        self.b_pending = button("Reset to pending", None, "restore", lambda: self._bulk(PENDING))
        self.b_folder = button("Show in folder", None, "folder", self._show_selected)
        for b in (self.b_play, self.b_review, self.b_keep, self.b_skip, self.b_delete, self.b_pending, self.b_folder):
            sb.addWidget(b)
        self.selection_bar.hide()
        root.addWidget(self.selection_bar)

        if self._external_player is not None:
            self.player = self._external_player  # shared, window-wide player
        else:
            self.player = MiniPlayer(self.ctx)
            root.addWidget(self.player)
        self._apply_theme()
        theme_bus().changed.connect(self._apply_theme)

    def _wire(self) -> None:
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(220)
        self._search_timer.timeout.connect(self.reload)
        self.search.textChanged.connect(lambda _: self._search_timer.start())
        self.field.currentIndexChanged.connect(lambda _: self.reload())
        self.fmt.currentIndexChanged.connect(lambda _: self.reload())
        self.table.selectionModel().selectionChanged.connect(self._on_selection)
        self.table.doubleClicked.connect(lambda idx: self._play_row(idx.row()))
        self.table.customContextMenuRequested.connect(self._context_menu)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(150)
        self._refresh_timer.timeout.connect(self.reload)
        self.ctx.statusesChanged.connect(self._on_changed)
        self.ctx.libraryChanged.connect(self._on_changed)
        self.ctx.scanStarted.connect(lambda: self.rescan_btn.setEnabled(False))
        self.ctx.scanFinished.connect(lambda _r: self.rescan_btn.setEnabled(True))
        self.ctx.scanFailed.connect(lambda _m: self.rescan_btn.setEnabled(True))

    def _apply_theme(self) -> None:
        p = theme.current()
        self._search_icon.setPixmap(icons.pixmap("search", p.faint, 18, self.devicePixelRatioF()))
        self.table.verticalHeader().setDefaultSectionSize(32 if p.compact else 42)
        self.table.viewport().update()

    # -- data ------------------------------------------------------------------------
    def _on_changed(self, *_):
        if self.isVisible():
            self._refresh_timer.start()
        else:
            self._dirty = True

    def on_shown(self) -> None:
        if self._dirty:
            self.reload()

    def reload(self) -> None:
        self._dirty = False
        selected = {t.id for t in self.selected_tracks()}
        scroll = self.table.verticalScrollBar().value()
        self._fill_formats()
        flt = LibraryFilter(self.search.text(), self.field.currentData() or "all", self._status,
                            self.fmt.currentData() or "all")
        rows = self.ctx.library.query(flt)
        self.model.set_rows(rows)
        if selected:
            sm = self.table.selectionModel()
            for i, t in enumerate(self.model.rows):
                if t.id in selected:
                    sm.select(self.model.index(i, 0), sm.SelectionFlag.Select | sm.SelectionFlag.Rows)
        self.table.verticalScrollBar().setValue(scroll)
        counts = self.ctx.library.counts()
        total_size = self.ctx.library.total_size()
        dirs = len(self.ctx.library.directory_roots())
        self.subtitle.setText(f"{plural(counts['total'], 'song')} · {format_size(total_size)} · "
                              f"{plural(dirs, 'folder')}")
        for key, b in self.chips.items():
            n = counts["total"] if key == "all" else counts.get(key, 0)
            base = {"all": "All", "pending": "Pending", "keep": "Kept", "skip": "Skipped",
                    "delete": "Marked for deletion", "missing": "Missing"}[key]
            b.setText(f"{base}  {n:,}")
            if key == "missing":
                b.setVisible(n > 0 or self._status == "missing")
        self.missing_btn.setVisible(self._status == "missing" and counts["missing"] > 0)
        self.count_label.setText(f"Showing {len(rows):,}")
        self._on_selection()

    def _fill_formats(self) -> None:
        current = self.fmt.currentData()
        self.fmt.blockSignals(True)
        self.fmt.clear()
        self.fmt.addItem("All formats", "all")
        groups: dict[str, list[str]] = {}
        for ext, n in self.ctx.library.formats_in_library():
            groups.setdefault(format_label(ext), []).append(ext)
        for name in sorted(groups):
            self.fmt.addItem(name, ",".join(groups[name]))
        idx = self.fmt.findData(current) if current else 0
        self.fmt.setCurrentIndex(max(0, idx))
        self.fmt.blockSignals(False)

    def _set_status_filter(self, key: str) -> None:
        self._status = key
        for k, b in self.chips.items():
            b.setChecked(k == key)
        self.reload()

    def focus_search(self) -> None:
        self.search.setFocus()
        self.search.selectAll()

    def selected_tracks(self) -> list[Track]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [t for t in (self.model.track_at(r) for r in rows) if t is not None]

    def _on_selection(self, *_):
        tracks = self.selected_tracks()
        if not tracks:
            self.selection_bar.hide()
            return
        size = sum(t.size for t in tracks)
        self.sel_label.setText(f"{plural(len(tracks), 'song')} selected · {format_size(size)}")
        single = len(tracks) == 1
        self.b_play.setVisible(single)
        self.b_review.setVisible(single and not tracks[0].missing)
        self.b_folder.setVisible(single)
        self.selection_bar.show()

    # -- actions -----------------------------------------------------------------------
    def _bulk(self, status: str) -> None:
        tracks = self.selected_tracks()
        if not tracks:
            return
        change = self.ctx.set_status([t.id for t in tracks], status, "library")
        n = len(change.changed)
        if n == 0:
            self.toast.emit("Nothing changed", "info")
            return
        verb = {KEEP: "Kept", SKIP: "Skipped", DELETE: "Marked for deletion", PENDING: "Reset to pending"}[status]
        self.toastAction.emit(f"{verb}: {plural(n, 'song')}", "success", "Undo", None)

    def _play_row(self, row: int) -> None:
        t = self.model.track_at(row)
        if t is not None and not t.missing:
            self.player.play_track(t)

    def _play_selected(self) -> None:
        tracks = self.selected_tracks()
        if tracks:
            self.player.play_track(tracks[0])

    def _review_selected(self) -> None:
        tracks = self.selected_tracks()
        if tracks:
            self.player.stop()
            self.ctx.request_review(tracks[0].id)
            self.requestReview.emit()

    def _show_selected(self) -> None:
        tracks = self.selected_tracks()
        if tracks:
            open_in_file_manager(tracks[0].path)

    def _context_menu(self, pos) -> None:
        idx = self.table.indexAt(pos)
        if not idx.isValid():
            return
        if not self.table.selectionModel().isRowSelected(idx.row(), QModelIndex()):
            self.table.selectRow(idx.row())
        tracks = self.selected_tracks()
        p = theme.current()
        m = QMenu(self)
        if len(tracks) == 1:
            t = tracks[0]
            a = m.addAction(icons.icon("play", p.text), "Play full song")
            a.setEnabled(not t.missing)
            a.triggered.connect(self._play_selected)
            a = m.addAction(icons.icon("review", p.text), "Review now")
            a.setEnabled(not t.missing)
            a.triggered.connect(self._review_selected)
            m.addSeparator()
        for status, text, ic, role in ((KEEP, "Keep", "heart", "success"), (SKIP, "Skip", "skip", "warning"),
                                       (DELETE, "Mark for deletion", "x", "danger"),
                                       (PENDING, "Reset to pending", "restore", "muted")):
            a = m.addAction(icons.icon(ic, getattr(p, role)), text)
            a.triggered.connect(lambda _=False, s=status: self._bulk(s))
        m.addSeparator()
        if len(tracks) == 1:
            m.addAction(icons.icon("folder", p.text), "Show in folder").triggered.connect(self._show_selected)
            m.addAction(icons.icon("list", p.text), "Copy path").triggered.connect(
                lambda: QGuiApplication.clipboard().setText(tracks[0].path))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def _add_folder(self) -> None:
        from ..dialogs.folders_dialog import pick_folders

        folders = pick_folders(self, self.ctx)
        if folders:
            msgs = self.ctx.add_directories(folders)
            for msg in msgs:
                self.toast.emit(msg, "info")

    def _manage_folders(self) -> None:
        FoldersDialog(self.ctx, self).exec()
        self.reload()

    def _remove_missing(self) -> None:
        from ..dialogs.common import confirm

        n = self.ctx.library.counts()["missing"]
        if confirm(self, "Remove missing entries?",
                   f"{plural(n, 'song')} could not be found on disk during the last scan. Remove them and their "
                   "review history from SwipeTune? (If a drive is just disconnected, reconnect it and rescan "
                   "instead.)", "Remove entries", danger=True):
            removed = self.ctx.library.remove_missing()
            self.ctx.libraryChanged.emit()
            self.toast.emit(f"Removed {plural(removed, 'missing entry', 'missing entries')}", "success")
