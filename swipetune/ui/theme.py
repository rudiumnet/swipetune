"""Colors, fonts and the application style sheet (dark and light themes)."""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtGui import QColor, QFont, QFontDatabase
from PySide6.QtWidgets import QApplication

FONT_FAMILIES = ["Segoe UI Variable Text", "Segoe UI", "Inter", "Noto Sans", "DejaVu Sans"]
DISPLAY_FAMILIES = ["Segoe UI Variable Display", "Segoe UI Semibold", "Segoe UI", "Inter Display", "Inter",
                    "Noto Sans"]


@dataclass(frozen=True)
class Palette:
    name: str
    bg: str
    sidebar: str
    surface: str
    surface2: str
    surface3: str
    border: str
    text: str
    muted: str
    faint: str
    accent: str = "#8B5CF6"
    danger: str = "#F43F5E"
    success: str = "#22C55E"
    warning: str = "#F59E0B"
    neutral: str = "#94A3B8"
    compact: bool = False

    @property
    def dark(self) -> bool:
        return self.name == "dark"

    # derived colors ------------------------------------------------------------
    def c(self, name: str, alpha: float | None = None) -> QColor:
        col = QColor(getattr(self, name))
        if alpha is not None:
            col.setAlphaF(alpha)
        return col

    @property
    def accent_hover(self) -> str:
        return QColor(self.accent).lighter(115).name()

    @property
    def accent_pressed(self) -> str:
        return QColor(self.accent).darker(115).name()

    @property
    def accent_soft(self) -> str:
        c = QColor(self.accent)
        return f"rgba({c.red()},{c.green()},{c.blue()},{0.16 if self.dark else 0.12})"

    @property
    def accent_strong_soft(self) -> str:
        c = QColor(self.accent)
        return f"rgba({c.red()},{c.green()},{c.blue()},{0.28 if self.dark else 0.22})"

    @property
    def accent2(self) -> str:
        """Second gradient stop: hue-shifted towards pink."""
        c = QColor(self.accent)
        h, s, v, a = c.getHsv()
        return QColor.fromHsv((h + 32) % 360, max(0, s - 20), min(255, v + 10), a).name()

    def status_color(self, status: str) -> QColor:
        return QColor({
            "pending": self.faint if self.dark else self.muted,
            "keep": self.success,
            "delete": self.danger,
            "skip": self.warning,
            "missing": self.neutral,
        }.get(status, self.muted))


DARK = Palette(
    name="dark", bg="#0E0C14", sidebar="#120F1A", surface="#1A1624", surface2="#221D2F",
    surface3="#2C263C", border="#2B2540", text="#EEEBF5", muted="#A7A2B9", faint="#6E6984",
)
LIGHT = Palette(
    name="light", bg="#F5F3FA", sidebar="#FFFFFF", surface="#FFFFFF", surface2="#F1EEF8",
    surface3="#E6E1F1", border="#E3DDEF", text="#1B1626", muted="#5E5872", faint="#9993AC",
    success="#16A34A", danger="#E11D48", warning="#D97706",
)

_current: Palette = DARK


def current() -> Palette:
    return _current


def set_palette(theme: str, accent: str, density: str = "spacious") -> Palette:
    global _current
    base = LIGHT if theme == "light" else DARK
    _current = replace(base, accent=accent or base.accent, compact=(density == "compact"))
    return _current


def ui_font(size: float = 10.0, weight: QFont.Weight = QFont.Weight.Normal, display: bool = False) -> QFont:
    f = QFont()
    f.setFamilies(DISPLAY_FAMILIES if display else FONT_FAMILIES)
    f.setPointSizeF(size)
    f.setWeight(weight)
    f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return f


_CHECK_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="white" '
    'stroke-width="3.2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg>'
)


def _style_asset(name: str, content: str) -> str:
    """Write a small SVG used by the style sheet and return a QSS-friendly path."""
    from ..core import paths

    folder = paths.data_dir() / "ui"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    try:
        if not target.exists() or target.read_text(encoding="utf-8") != content:
            target.write_text(content, encoding="utf-8")
    except OSError:
        return ""
    return str(target).replace("\\", "/")


def _chevron_svg(color: str) -> str:
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="' + color + '" '
            'stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9.5l6 6 6-6"/></svg>')


def apply(app: QApplication, theme: str, accent: str, density: str) -> Palette:
    p = set_palette(theme, accent, density)
    app.setFont(ui_font(10))
    app.setStyleSheet(build_stylesheet(
        p, check_icon=_style_asset("check.svg", _CHECK_SVG),
        chevron=_style_asset(f"chevron_{p.name}.svg", _chevron_svg(p.muted))))
    return p


def build_stylesheet(p: Palette, check_icon: str = "", chevron: str = "") -> str:
    pad = 6 if p.compact else 9
    radius = 10
    nav_pad = 7 if p.compact else 10
    row_h = 30 if p.compact else 38
    return f"""
* {{ outline: none; }}
QWidget {{ color: {p.text}; background: transparent; selection-background-color: {p.accent_strong_soft}; selection-color: {p.text}; }}
QMainWindow, QDialog, #Root {{ background: {p.bg}; }}
QToolTip {{ background: {p.surface3}; color: {p.text}; border: 1px solid {p.border}; border-radius: 6px; padding: 5px 8px; }}

#Sidebar {{ background: {p.sidebar}; border-right: 1px solid {p.border}; }}
#Brand {{ font-size: 15pt; font-weight: 700; }}
#BrandSub {{ color: {p.faint}; font-size: 8.5pt; }}
#NavButton {{ text-align: left; padding: {nav_pad}px 12px; border-radius: {radius}px; color: {p.muted};
    font-size: 10.5pt; font-weight: 500; border: none; background: transparent; }}
#NavButton:hover {{ background: {p.surface2}; color: {p.text}; }}
#NavButton:checked {{ background: {p.accent_soft}; color: {p.text}; font-weight: 600; }}
#SidebarFooter {{ color: {p.faint}; font-size: 8.5pt; }}

#PageTitle {{ font-size: 20pt; font-weight: 700; }}
#PageSubtitle {{ color: {p.muted}; font-size: 10pt; }}
#SectionTitle {{ font-size: 12pt; font-weight: 650; }}
#Muted {{ color: {p.muted}; }}
#Faint {{ color: {p.faint}; }}
#Hint {{ color: {p.faint}; font-size: 9pt; }}
#Error {{ color: {p.danger}; }}

#Card {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 16px; }}
#Panel {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 14px; }}
#Banner {{ background: {p.accent_soft}; border: 1px solid {p.accent_strong_soft}; border-radius: 12px; }}
#DangerBanner {{ background: rgba(244,63,94,0.10); border: 1px solid rgba(244,63,94,0.35); border-radius: 12px; }}
#Divider {{ background: {p.border}; max-height: 1px; min-height: 1px; }}

QPushButton {{ background: {p.surface2}; border: 1px solid {p.border}; border-radius: {radius}px;
    padding: {pad - 2}px 14px; font-weight: 500; min-height: 18px; }}
QPushButton:hover {{ background: {p.surface3}; }}
QPushButton:pressed {{ background: {p.border}; }}
QPushButton:disabled {{ color: {p.faint}; background: {p.surface}; border-color: {p.border}; }}
QPushButton:checked {{ background: {p.accent_soft}; border-color: {p.accent}; }}
QPushButton#Primary {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {p.accent}, stop:1 {p.accent2});
    border: none; color: white; font-weight: 600; padding: {pad - 1}px 18px; }}
QPushButton#Primary:hover {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {p.accent_hover}, stop:1 {p.accent2}); }}
QPushButton#Primary:pressed {{ background: {p.accent_pressed}; }}
QPushButton#Primary:disabled {{ background: {p.surface3}; color: {p.faint}; }}
QPushButton#Danger {{ background: {p.danger}; border: none; color: white; font-weight: 600; padding: {pad - 1}px 18px; }}
QPushButton#Danger:hover {{ background: {QColor(p.danger).lighter(112).name()}; }}
QPushButton#Danger:disabled {{ background: {p.surface3}; color: {p.faint}; }}
QPushButton#Ghost {{ background: transparent; border: none; color: {p.muted}; padding: 4px 8px; }}
QPushButton#Ghost:hover {{ color: {p.text}; background: {p.surface2}; }}
QPushButton#Chip {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 14px; padding: 4px 12px;
    color: {p.muted}; font-weight: 500; }}
QPushButton#Chip:hover {{ color: {p.text}; border-color: {p.surface3}; }}
QPushButton#Chip:checked {{ background: {p.accent_soft}; border-color: {p.accent}; color: {p.text}; }}

QToolButton {{ background: transparent; border: none; border-radius: 8px; padding: 5px; }}
QToolButton:hover {{ background: {p.surface2}; }}
QToolButton:pressed {{ background: {p.surface3}; }}
QToolButton:checked {{ background: {p.accent_soft}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QKeySequenceEdit, QPlainTextEdit {{ background: {p.surface}; border: 1px solid {p.border};
    border-radius: {radius}px; padding: {pad - 2}px 10px; selection-background-color: {p.accent}; selection-color: white; }}
QLineEdit:focus, QSpinBox:focus, QKeySequenceEdit:focus, QPlainTextEdit:focus {{ border: 1px solid {p.accent}; }}
QLineEdit#Search {{ padding-left: 34px; border-radius: 12px; min-height: 22px; }}

QComboBox {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: {radius}px; padding: {pad - 3}px 10px;
    min-height: 20px; }}
QComboBox:hover {{ border-color: {p.surface3}; }}
QComboBox:focus {{ border-color: {p.accent}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 14px; height: 14px; margin-right: 8px; }}
QComboBox QAbstractItemView {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 8px; padding: 4px;
    selection-background-color: {p.accent_soft}; selection-color: {p.text}; outline: none; }}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 18px; height: 18px; border-radius: 5px; border: 1.5px solid {p.faint}; background: {p.surface}; }}
QCheckBox::indicator:hover {{ border-color: {p.accent}; }}
QCheckBox::indicator:checked {{ background: {p.accent}; border-color: {p.accent}; image: url(\"{check_icon}\"); }}
QRadioButton {{ spacing: 8px; }}
QRadioButton::indicator {{ width: 16px; height: 16px; border-radius: 9px; border: 1.5px solid {p.faint}; background: {p.surface}; }}
QRadioButton::indicator:checked {{ border: 5px solid {p.accent}; background: white; }}

QSlider::groove:horizontal {{ height: 4px; background: {p.surface3}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {p.accent}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
    border: 2px solid {p.accent}; }}
QSlider::handle:horizontal:hover {{ background: {p.accent}; }}

QProgressBar {{ background: {p.surface3}; border: none; border-radius: 4px; max-height: 8px; min-height: 8px; text-align: center;
    color: transparent; }}
QProgressBar::chunk {{ border-radius: 4px; background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {p.accent}, stop:1 {p.accent2}); }}
QProgressBar#Thin {{ max-height: 4px; min-height: 4px; border-radius: 2px; }}
QProgressBar#Thin::chunk {{ border-radius: 2px; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {p.surface3}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {p.faint}; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {p.surface3}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QTableView, QListView, QTreeView {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 14px;
    alternate-background-color: {p.surface}; gridline-color: transparent; padding: 4px; }}
QTableView::item, QListView::item {{ padding: 0 6px; border: none; }}
QTableView::item:hover, QListView::item:hover {{ background: {p.surface2}; }}
QTableView::item:selected, QListView::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: {p.surface}; color: {p.faint}; border: none; border-bottom: 1px solid {p.border};
    padding: 8px 6px; font-size: 8.5pt; font-weight: 600; text-transform: uppercase; }}
QHeaderView::up-arrow, QHeaderView::down-arrow {{ width: 0; height: 0; image: none; }}
QHeaderView::section:hover {{ color: {p.text}; }}
QTableCornerButton::section {{ background: {p.surface}; border: none; }}

QTabWidget::pane {{ border: none; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {p.muted}; padding: 8px 14px; margin-right: 4px; border-radius: 9px;
    font-weight: 500; }}
QTabBar::tab:hover {{ color: {p.text}; background: {p.surface2}; }}
QTabBar::tab:selected {{ color: {p.text}; background: {p.accent_soft}; }}

QMenu {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 7px 26px 7px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {p.accent_soft}; }}
QMenu::item:disabled {{ color: {p.faint}; }}
QMenu::separator {{ height: 1px; background: {p.border}; margin: 5px 8px; }}
QMenu::icon {{ padding-left: 8px; }}

QMessageBox {{ background: {p.surface}; }}
QMessageBox QLabel {{ color: {p.text}; }}
QListWidget {{ background: {p.surface}; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}

QTableView {{ font-size: 9.5pt; }}
QTableView#Library::item {{ min-height: {row_h}px; }}
"""
