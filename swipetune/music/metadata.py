"""Tag and stream-info extraction with Mutagen.

Handles ID3 (MP3, WAV, AIFF), MP4 atoms (M4A/AAC/ALAC), Vorbis comments
(FLAC, OGG, OPUS), ASF (WMA) and APEv2 (APE, WavPack, Musepack). Missing
values fall back to ``None``; the UI then shows the filename and "Unknown".
"""

from __future__ import annotations

import base64
import logging
import os
import re

import mutagen
from mutagen.apev2 import APEv2
from mutagen.asf import ASFTags
from mutagen.id3 import ID3
from mutagen.mp4 import MP4Tags

from ..audio.format_support import LOSSLESS_EXTENSIONS
from ..core.utils import parse_number, parse_year
from .models import TrackMetadata

log = logging.getLogger(__name__)

_FILENAME_SPLIT = re.compile(r"^\s*(?:\d{1,3}[\s._-]+)?(?P<artist>.+?)\s+[-\u2013\u2014]\s+(?P<title>.+?)\s*$")


def _clean(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = next((v for v in value if v not in (None, "")), None)
        if value is None:
            return None
    text = str(value).replace("\x00", " ").strip()
    return text or None


# -- per tag-format readers --------------------------------------------------

def _read_id3(tags: ID3, md: TrackMetadata, want_art: bool) -> None:
    def text(frame_id):
        frame = tags.get(frame_id)
        if frame is None:
            return None
        return _clean(getattr(frame, "text", None))

    md.title = text("TIT2")
    md.artist = text("TPE1")
    md.album = text("TALB")
    md.album_artist = text("TPE2")
    md.genre = text("TCON")
    md.year = parse_year(text("TDRC") or text("TYER") or text("TDOR"))
    md.track_no = parse_number(text("TRCK"))
    md.disc_no = parse_number(text("TPOS"))
    if want_art:
        pics = tags.getall("APIC")
        if pics:
            front = next((p for p in pics if getattr(p, "type", None) == 3), pics[0])
            md.artwork = bytes(front.data) if front.data else None


def _read_mp4(tags: MP4Tags, md: TrackMetadata, want_art: bool) -> None:
    md.title = _clean(tags.get("\xa9nam"))
    md.artist = _clean(tags.get("\xa9ART"))
    md.album = _clean(tags.get("\xa9alb"))
    md.album_artist = _clean(tags.get("aART"))
    md.genre = _clean(tags.get("\xa9gen"))
    md.year = parse_year(_clean(tags.get("\xa9day")))
    trkn = tags.get("trkn")
    md.track_no = parse_number(trkn[0] if trkn else None)
    disk = tags.get("disk")
    md.disc_no = parse_number(disk[0] if disk else None)
    if want_art:
        covers = tags.get("covr")
        if covers:
            md.artwork = bytes(covers[0])


def _read_asf(tags: ASFTags, md: TrackMetadata, want_art: bool) -> None:
    def val(key):
        items = tags.get(key)
        if not items:
            return None
        return _clean([getattr(i, "value", i) for i in items])

    md.title = val("Title")
    md.artist = val("Author") or val("WM/AlbumArtist")
    md.album = val("WM/AlbumTitle")
    md.album_artist = val("WM/AlbumArtist")
    md.genre = val("WM/Genre")
    md.year = parse_year(val("WM/Year"))
    md.track_no = parse_number(val("WM/TrackNumber") or val("WM/Track"))
    md.disc_no = parse_number(val("WM/PartOfSet"))
    if want_art:
        pics = tags.get("WM/Picture")
        if pics:
            md.artwork = _parse_wm_picture(bytes(pics[0].value))


def _parse_wm_picture(data: bytes) -> bytes | None:
    """WM/Picture: type(1) size(4) mime(utf16z) description(utf16z) data."""
    try:
        pos = 5
        for _ in range(2):  # MIME type, then description
            end = pos
            while end + 1 < len(data) and data[end:end + 2] != b"\x00\x00":
                end += 2
            pos = end + 2
        return data[pos:] or None
    except Exception:  # pragma: no cover - malformed tag
        return None


def _vorbis_get(tags, key):
    try:
        return _clean(tags.get(key))
    except Exception:
        return None


def _read_vorbis(mf, tags, md: TrackMetadata, want_art: bool) -> None:
    md.title = _vorbis_get(tags, "title")
    md.artist = _vorbis_get(tags, "artist")
    md.album = _vorbis_get(tags, "album")
    md.album_artist = _vorbis_get(tags, "albumartist") or _vorbis_get(tags, "album artist")
    md.genre = _vorbis_get(tags, "genre")
    md.year = parse_year(_vorbis_get(tags, "date") or _vorbis_get(tags, "year"))
    md.track_no = parse_number(_vorbis_get(tags, "tracknumber"))
    md.disc_no = parse_number(_vorbis_get(tags, "discnumber"))
    if not want_art:
        return
    pictures = getattr(mf, "pictures", None)  # FLAC
    if pictures:
        front = next((p for p in pictures if p.type == 3), pictures[0])
        md.artwork = bytes(front.data)
        return
    try:
        block = tags.get("metadata_block_picture")
    except Exception:
        block = None
    if block:
        try:
            from mutagen.flac import Picture

            pic = Picture(base64.b64decode(block[0]))
            md.artwork = bytes(pic.data)
            return
        except Exception:
            log.debug("Unreadable METADATA_BLOCK_PICTURE")
    legacy = None
    try:
        legacy = tags.get("coverart")
    except Exception:
        pass
    if legacy:
        try:
            md.artwork = base64.b64decode(legacy[0])
        except Exception:
            pass


def _read_ape(tags: APEv2, md: TrackMetadata, want_art: bool) -> None:
    def val(*keys):
        for k in keys:
            if k in tags:
                return _clean(str(tags[k]))
        return None

    md.title = val("Title")
    md.artist = val("Artist")
    md.album = val("Album")
    md.album_artist = val("Album Artist", "AlbumArtist")
    md.genre = val("Genre")
    md.year = parse_year(val("Year", "Date"))
    md.track_no = parse_number(val("Track"))
    md.disc_no = parse_number(val("Disc"))
    if want_art and "Cover Art (Front)" in tags:
        raw = tags["Cover Art (Front)"].value
        # Format: "filename\0<image bytes>"
        idx = raw.find(b"\x00")
        md.artwork = raw[idx + 1:] if idx >= 0 else raw


# -- public API --------------------------------------------------------------

def extract_metadata(path: str, want_art: bool = True) -> TrackMetadata:
    """Read tags and stream properties. Never raises; errors go to ``.error``."""
    md = TrackMetadata()
    ext = os.path.splitext(path)[1].lower()
    md.lossless = ext in LOSSLESS_EXTENSIONS
    try:
        mf = mutagen.File(path)
    except Exception as exc:  # corrupted or truncated file
        md.error = f"{type(exc).__name__}: {exc}"[:300]
        _fallback_from_filename(path, md)
        return md
    if mf is None:
        md.error = "Unrecognized audio file"
        _fallback_from_filename(path, md)
        return md

    info = getattr(mf, "info", None)
    if info is not None:
        md.duration = float(getattr(info, "length", 0) or 0)
        bitrate = int(getattr(info, "bitrate", 0) or 0)
        md.sample_rate = int(getattr(info, "sample_rate", 0) or 0)
        md.channels = int(getattr(info, "channels", 0) or 0)
        md.bits_per_sample = int(getattr(info, "bits_per_sample", 0) or 0)
        codec = getattr(info, "codec", None)
        if isinstance(codec, str) and codec:
            if codec.startswith("alac"):
                md.codec, md.lossless = "ALAC", True
            elif codec.startswith("mp4a"):
                md.codec = "AAC"
            else:
                md.codec = codec.upper()[:12]
        if not bitrate and md.duration > 0:
            try:
                bitrate = int(os.path.getsize(path) * 8 / md.duration)
            except OSError:
                bitrate = 0
        md.bitrate = int(round(bitrate / 1000)) if bitrate else 0

    tags = getattr(mf, "tags", None)
    try:
        if tags is None:
            pass
        elif isinstance(tags, ID3):
            _read_id3(tags, md, want_art)
        elif isinstance(tags, MP4Tags):
            _read_mp4(tags, md, want_art)
        elif isinstance(tags, ASFTags):
            _read_asf(tags, md, want_art)
        elif isinstance(tags, APEv2):
            _read_ape(tags, md, want_art)
        elif hasattr(tags, "get"):
            _read_vorbis(mf, tags, md, want_art)
    except Exception as exc:  # tag parsing problems must not abort the scan
        log.debug("Tag parse problem in %s: %s", path, exc)
        md.error = f"Tag error: {exc}"[:300]

    # FLAC files can carry pictures even without a Vorbis comment block.
    if want_art and md.artwork is None and getattr(mf, "pictures", None):
        md.artwork = bytes(mf.pictures[0].data)

    _fallback_from_filename(path, md)
    return md


def _fallback_from_filename(path: str, md: TrackMetadata) -> None:
    """Fill artist/title from 'Artist - Title.ext' style names when tags are missing."""
    if md.title and md.artist:
        return
    stem = os.path.splitext(os.path.basename(path))[0]
    m = _FILENAME_SPLIT.match(stem)
    if m:
        if not md.artist:
            md.artist = m.group("artist").strip() or None
        if not md.title:
            md.title = m.group("title").strip() or None
