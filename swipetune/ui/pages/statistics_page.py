"""Statistics dashboard: overall library stats and the current session."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ...audio.format_support import format_label
from ...core.context import AppContext
from ...core.utils import format_size, plural
from .. import theme
from ..components.widgets import BarList, Donut, StackedBar, StatCard, label, theme_bus


class _Legend(QWidget):
    def __init__(self):
        super().__init__()
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(0, 0, 0, 0)
        self.lay.setSpacing(10)

    def set_items(self, items):
        while self.lay.count():
            it = self.lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for color, name, value, sub in items:
            row = QHBoxLayout()
            row.setSpacing(10)
            dot = QLabel()
            dot.setFixedSize(12, 12)
            dot.setStyleSheet(f"background: {QColor(color).name()}; border-radius: 6px;")
            row.addWidget(dot)
            n = label(name, "Muted")
            row.addWidget(n, 1)
            v = QLabel(value)
            v.setFont(theme.ui_font(10.5, QFont.Weight.DemiBold))
            row.addWidget(v)
            s = label(sub, "Faint")
            s.setFixedWidth(80)
            s.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(s)
            w = QWidget()
            w.setLayout(row)
            self.lay.addWidget(w)


def _panel(title: str) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("Panel")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(18, 16, 18, 16)
    lay.setSpacing(12)
    lay.addWidget(label(title, "SectionTitle"))
    return f, lay


class StatisticsPage(QWidget):
    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._dirty = True
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        root = QVBoxLayout(body)
        root.setContentsMargins(28, 22, 28, 22)
        root.setSpacing(16)
        root.addWidget(label("Statistics", "PageTitle"))
        self.subtitle = label("", "PageSubtitle")
        root.addWidget(self.subtitle)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.c_total = StatCard("Songs in library", "library", "accent")
        self.c_size = StatCard("Library size", "disk", "accent")
        self.c_reviewed = StatCard("Reviewed", "review", "accent")
        self.c_remaining = StatCard("Remaining", "clock", "muted")
        self.c_keep = StatCard("Kept", "heart", "success")
        self.c_delete = StatCard("Marked for deletion", "x", "danger")
        self.c_skip = StatCard("Skipped", "skip", "warning")
        self.c_savings = StatCard("Potential savings", "sparkle", "success")
        cards = [self.c_total, self.c_size, self.c_reviewed, self.c_remaining,
                 self.c_keep, self.c_delete, self.c_skip, self.c_savings]
        for i, c in enumerate(cards):
            grid.addWidget(c, i // 4, i % 4)
        root.addLayout(grid)

        row = QHBoxLayout()
        row.setSpacing(12)
        p1, l1 = _panel("Review progress")
        inner = QHBoxLayout()
        inner.setSpacing(24)
        self.donut = Donut(thickness=20)
        self.donut.setFixedSize(220, 220)
        inner.addWidget(self.donut)
        self.legend = _Legend()
        inner.addWidget(self.legend, 1)
        l1.addLayout(inner)
        row.addWidget(p1, 3)

        p2, l2 = _panel("This session")
        self.session_title = label("", "Muted")
        l2.addWidget(self.session_title)
        self.session_bar = StackedBar()
        l2.addWidget(self.session_bar)
        self.session_grid = QGridLayout()
        self.session_grid.setHorizontalSpacing(18)
        self.session_grid.setVerticalSpacing(8)
        self.s_values: dict[str, QLabel] = {}
        for i, (key, text) in enumerate((("reviewed", "Reviewed"), ("keep", "Kept"), ("delete", "Marked for deletion"),
                                         ("skip", "Skipped"), ("remaining", "Left in session"),
                                         ("pace", "Pace"), ("time", "Active time"), ("delsize", "Queued this session"))):
            self.session_grid.addWidget(label(text, "Muted"), i, 0)
            v = QLabel("–")
            v.setFont(theme.ui_font(10.5, QFont.Weight.DemiBold))
            v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.session_grid.addWidget(v, i, 1)
            self.s_values[key] = v
        l2.addLayout(self.session_grid)
        l2.addStretch(1)
        row.addWidget(p2, 2)
        root.addLayout(row)

        row2 = QHBoxLayout()
        row2.setSpacing(12)
        p3, l3 = _panel("Storage")
        self.storage_text = label("", "Muted", wrap=True)
        l3.addWidget(self.storage_text)
        self.storage_bar = StackedBar()
        l3.addWidget(self.storage_bar)
        self.storage_legend = _Legend()
        l3.addWidget(self.storage_legend)
        l3.addStretch(1)
        row2.addWidget(p3, 1)
        p4, l4 = _panel("Formats by size")
        self.formats = BarList()
        l4.addWidget(self.formats)
        l4.addStretch(1)
        row2.addWidget(p4, 1)
        root.addLayout(row2)
        root.addStretch(1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self.reload)
        ctx.statusesChanged.connect(self._on_changed)
        ctx.libraryChanged.connect(self._on_changed)
        ctx.reviewSessionChanged.connect(self._on_changed)
        theme_bus().changed.connect(self.reload)

    def _on_changed(self, *_):
        if self.isVisible():
            self._timer.start()
        else:
            self._dirty = True

    def on_shown(self):
        self.reload()

    def reload(self) -> None:
        self._dirty = False
        p = theme.current()
        s = self.ctx.stats.overall()
        pct = s.progress * 100
        self.subtitle.setText(f"{plural(s.total, 'song')} across your music folders"
                              + (f" · {s.missing:,} missing on disk" if s.missing else ""))
        self.c_total.set(f"{s.total:,}", f"{len(s.formats)} formats")
        self.c_size.set(format_size(s.total_size),
                        plural(len(self.ctx.library.directory_roots()), "music folder"))
        self.c_reviewed.set(f"{s.reviewed:,}", f"{pct:.0f}% of the library")
        self.c_remaining.set(f"{s.remaining:,}", "waiting for a decision")
        self.c_keep.set(f"{s.counts['keep']:,}", format_size(s.sizes["keep"]))
        self.c_delete.set(f"{s.counts['delete']:,}", format_size(s.sizes["delete"]))
        self.c_skip.set(f"{s.counts['skip']:,}", "revisit any time")
        freed = s.freed
        self.c_savings.set(format_size(s.potential_savings),
                           f"{format_size(freed)} freed so far" if freed else "in the deletion queue")

        segs = [(s.counts["keep"], p.status_color("keep"), "Kept"),
                (s.counts["delete"], p.status_color("delete"), "Marked for deletion"),
                (s.counts["skip"], p.status_color("skip"), "Skipped"),
                (s.counts["pending"], p.c("surface3"), "Pending")]
        self.donut.set_data(segs, f"{pct:.0f}%", "reviewed")
        self.legend.set_items([(c, n, f"{v:,}", f"{(v / s.total * 100 if s.total else 0):.0f}%") for v, c, n in segs])

        sess = self.ctx.review.session
        ss = self.ctx.stats.session(sess.id if sess else None, self.ctx.review.remaining(),
                                    sess.label if sess else "")
        self.session_title.setText(f"{ss.mode_label} · {ss.progress * 100:.0f}% done" if sess else
                                   "No active session")
        self.session_bar.set_parts([(ss.keep, p.status_color("keep")), (ss.delete, p.status_color("delete")),
                                    (ss.skip, p.status_color("skip")), (ss.remaining, p.c("surface3"))])
        mins = ss.minutes
        vals = {
            "reviewed": f"{ss.reviewed:,}", "keep": f"{ss.keep:,}", "delete": f"{ss.delete:,}",
            "skip": f"{ss.skip:,}", "remaining": f"{ss.remaining:,}",
            "pace": f"{ss.pace:.1f} songs/min" if ss.pace else "–",
            "time": (f"{int(mins // 60)} h {int(mins % 60)} min" if mins >= 60 else f"{mins:.0f} min") if mins else "–",
            "delsize": format_size(ss.delete_size) if ss.delete_size else "–",
        }
        for k, v in vals.items():
            self.s_values[k].setText(v)

        other = s.total_size - s.sizes["delete"] - s.sizes["keep"]
        if s.sizes["delete"]:
            text = (f"Applying the deletion queue would shrink your library from {format_size(s.total_size)} to "
                    f"{format_size(s.total_size - s.sizes['delete'])}.")
        else:
            text = f"Your library uses {format_size(s.total_size)}. Nothing is waiting in the deletion queue."
        if s.quarantined_size:
            text += f" {format_size(s.quarantined_size)} is held in quarantine."
        self.storage_text.setText(text)
        self.storage_bar.set_parts([(s.sizes["keep"], p.status_color("keep")), (other, p.c("faint")),
                                    (s.sizes["delete"], p.status_color("delete"))])
        self.storage_legend.set_items([
            (p.status_color("keep"), "Kept", format_size(s.sizes["keep"]), ""),
            (p.c("faint"), "Pending / skipped", format_size(other), ""),
            (p.status_color("delete"), "Marked for deletion", format_size(s.sizes["delete"]), ""),
        ])
        rows = []
        palette = [p.accent, p.accent2, "#60A5FA", "#34D399", "#FBBF24", "#F472B6", "#A3E635", "#22D3EE"]
        merged: dict[str, list[int]] = {}
        for ext, n, size in s.formats:
            m = merged.setdefault(format_label(ext), [0, 0])
            m[0] += n
            m[1] += size
        for i, (name, (n, size)) in enumerate(sorted(merged.items(), key=lambda kv: -kv[1][1])):
            rows.append((name, size, f"{format_size(size)} · {n:,}", QColor(palette[i % len(palette)])))
        self.formats.set_rows(rows)
