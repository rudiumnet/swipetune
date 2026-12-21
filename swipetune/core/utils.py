"""Small formatting and text helpers shared across the application."""

from __future__ import annotations

import re
import unicodedata


def format_size(num_bytes: int | float | None) -> str:
    if not num_bytes:
        return "0 B"
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(size) < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}" if size < 100 else f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def format_duration(seconds: float | None, empty: str = "--:--") -> str:
    if seconds is None or seconds <= 0:
        return empty
    total = int(round(seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_ms(ms: int | float | None) -> str:
    if not ms or ms < 0:
        return "0:00"
    return format_duration(ms / 1000.0, empty="0:00")


def format_count(n: int) -> str:
    return f"{n:,}"


def plural(n: int, word: str, plural_word: str | None = None) -> str:
    return f"{n:,} {word if n == 1 else (plural_word or word + 's')}"


def fold(text: str | None) -> str:
    """Case-fold and strip accents, for searching and duplicate matching."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text.casefold()


_YEAR_RE = re.compile(r"(1[89]\d{2}|20\d{2}|21\d{2})")


def parse_year(value) -> int | None:
    if value is None:
        return None
    m = _YEAR_RE.search(str(value))
    return int(m.group(1)) if m else None


def parse_number(value) -> int | None:
    """Parse '3', '3/12', (3, 12) or ['03'] into 3."""
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        value = value[0]
    if isinstance(value, (list, tuple)):
        value = value[0] if value else None
    if isinstance(value, int):
        return value if value > 0 else None
    m = re.match(r"\s*(\d+)", str(value))
    if not m:
        return None
    n = int(m.group(1))
    return n if n > 0 else None
