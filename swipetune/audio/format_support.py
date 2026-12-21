"""Audio formats SwipeTune can scan and play.

Playback goes through Qt Multimedia's FFmpeg backend, which decodes every
format listed here on Windows 10/11 without extra codec packs.
"""

from __future__ import annotations

import os

# extension -> display label
SUPPORTED_FORMATS: dict[str, str] = {
    ".mp3": "MP3",
    ".flac": "FLAC",
    ".wav": "WAV",
    ".m4a": "M4A",
    ".aac": "AAC",
    ".ogg": "OGG",
    ".oga": "OGG",
    ".opus": "OPUS",
    ".wma": "WMA",
    ".aiff": "AIFF",
    ".aif": "AIFF",
    ".aifc": "AIFF",
    ".ape": "APE",
    ".wv": "WavPack",
    ".mpc": "Musepack",
}

# Grouped for the settings UI: label -> extensions
FORMAT_GROUPS: dict[str, tuple[str, ...]] = {
    "MP3": (".mp3",),
    "FLAC": (".flac",),
    "WAV": (".wav",),
    "M4A": (".m4a",),
    "AAC": (".aac",),
    "OGG": (".ogg", ".oga"),
    "OPUS": (".opus",),
    "WMA": (".wma",),
    "AIFF": (".aiff", ".aif", ".aifc"),
    "APE": (".ape",),
    "WavPack": (".wv",),
    "Musepack": (".mpc",),
}

DEFAULT_ENABLED_FORMATS = set(FORMAT_GROUPS)

LOSSLESS_EXTENSIONS = {".flac", ".wav", ".aiff", ".aif", ".aifc", ".ape", ".wv"}


def extensions_for_groups(groups) -> set[str]:
    exts: set[str] = set()
    for g in groups:
        exts.update(FORMAT_GROUPS.get(g, ()))
    return exts


def format_label(path_or_ext: str) -> str:
    ext = path_or_ext if path_or_ext.startswith(".") else os.path.splitext(path_or_ext)[1]
    return SUPPORTED_FORMATS.get(ext.lower(), ext.lstrip(".").upper() or "?")


def is_supported(path: str, enabled_exts: set[str] | None = None) -> bool:
    ext = os.path.splitext(path)[1].lower()
    if enabled_exts is not None:
        return ext in enabled_exts
    return ext in SUPPORTED_FORMATS
