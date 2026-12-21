"""Generate a small test music library in every supported format.

Requires ffmpeg on PATH. Usage:

    python tools/make_test_library.py <output-folder> [--songs N]

Creates tagged files (title/artist/album/year/genre/track number + cover art)
in MP3, FLAC, WAV, M4A (AAC and ALAC), AAC (ADTS), OGG, OPUS, WMA and AIFF,
plus an exact duplicate, a re-encoded duplicate, an untagged file named
"Artist - Title" and a corrupted file. Useful for trying SwipeTune without
touching a real collection.
"""

from __future__ import annotations

import argparse
import base64
import os
import random
import shutil
import struct
import subprocess
import sys
import zlib

ARTISTS = ["Neon Harbor", "Velvet Static", "The Midnight Orchard", "Luma Drift", "Kite Theory",
           "Paper Satellites", "Cobalt Avenue", "Silver Fern", "Moth & Lantern", "Echo Parade"]
WORDS = ["Golden", "Hours", "Static", "Bloom", "Glass", "Rivers", "Signal", "Northern", "Lights",
         "Paper", "Hearts", "Satellite", "Summer", "Ghost", "Motel", "Velvet", "Thunder", "Afterglow",
         "Coastline", "Wildfire", "Echoes", "Dreamer", "Starlight", "Runaway", "Polaroid", "Midnight"]

FORMATS = [  # (ext, ffmpeg codec args)
    ("mp3", ["-c:a", "libmp3lame", "-b:a", "192k"]),
    ("flac", ["-c:a", "flac"]),
    ("wav", ["-c:a", "pcm_s16le"]),
    ("m4a", ["-c:a", "aac", "-b:a", "160k"]),
    ("aac", ["-c:a", "aac", "-b:a", "128k", "-f", "adts"]),
    ("ogg", ["-c:a", "libvorbis", "-q:a", "4"]),
    ("opus", ["-c:a", "libopus", "-b:a", "96k"]),
    ("wma", ["-c:a", "wmav2", "-b:a", "128k"]),
    ("aiff", ["-c:a", "pcm_s16be"]),
]


def png_bytes(w: int, h: int, seed: int) -> bytes:
    """A gradient PNG made without any imaging library."""
    rnd = random.Random(seed)
    c1 = [rnd.randint(40, 255) for _ in range(3)]
    c2 = [rnd.randint(0, 120) for _ in range(3)]
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            t = (x + y) / (w + h)
            row += bytes(int(c1[i] * (1 - t) + c2[i] * t) for i in range(3))
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows), 9)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


def encode(path: str, seconds: float, freq: int, args: list[str]) -> None:
    cmd = ["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           f"sine=frequency={freq}:duration={seconds}:sample_rate=44100", "-ac", "2", *args, path]
    subprocess.run(cmd, check=True)


def tag(path: str, title: str, artist: str, album: str, year: int, track: int, genre: str,
        art: bytes | None) -> None:
    from mutagen.aiff import AIFF
    from mutagen.asf import ASF, ASFByteArrayAttribute
    from mutagen.flac import FLAC, Picture
    from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4, MP4Cover
    from mutagen.oggopus import OggOpus
    from mutagen.oggvorbis import OggVorbis
    from mutagen.wave import WAVE

    ext = os.path.splitext(path)[1].lower()

    def id3_frames(tags):
        tags.add(TIT2(encoding=3, text=title))
        tags.add(TPE1(encoding=3, text=artist))
        tags.add(TPE2(encoding=3, text=artist))
        tags.add(TALB(encoding=3, text=album))
        tags.add(TDRC(encoding=3, text=str(year)))
        tags.add(TRCK(encoding=3, text=f"{track}/12"))
        tags.add(TCON(encoding=3, text=genre))
        if art:
            tags.add(APIC(encoding=3, mime="image/png", type=3, desc="Cover", data=art))

    if ext == ".mp3":
        f = MP3(path)
        if f.tags is None:
            f.add_tags()
        id3_frames(f.tags)
        f.save()
    elif ext in (".wav", ".aiff"):
        f = WAVE(path) if ext == ".wav" else AIFF(path)
        if f.tags is None:
            f.add_tags()
        id3_frames(f.tags)
        f.save()
    elif ext == ".flac":
        f = FLAC(path)
        f.update({"title": title, "artist": artist, "albumartist": artist, "album": album,
                  "date": str(year), "tracknumber": str(track), "genre": genre})
        if art:
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, "image/png", art
            f.add_picture(pic)
        f.save()
    elif ext == ".m4a":
        f = MP4(path)
        f["\xa9nam"], f["\xa9ART"], f["aART"], f["\xa9alb"] = title, artist, artist, album
        f["\xa9day"], f["\xa9gen"], f["trkn"] = str(year), genre, [(track, 12)]
        if art:
            f["covr"] = [MP4Cover(art, imageformat=MP4Cover.FORMAT_PNG)]
        f.save()
    elif ext in (".ogg", ".opus"):
        f = OggVorbis(path) if ext == ".ogg" else OggOpus(path)
        f.update({"title": title, "artist": artist, "album": album, "date": str(year),
                  "tracknumber": str(track), "genre": genre})
        if art:
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, "image/png", art
            f["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]
        f.save()
    elif ext == ".wma":
        f = ASF(path)
        f["Title"], f["Author"], f["WM/AlbumTitle"], f["WM/AlbumArtist"] = title, artist, album, artist
        f["WM/Year"], f["WM/Genre"], f["WM/TrackNumber"] = str(year), genre, str(track)
        if art:
            mime = "image/png".encode("utf-16-le") + b"\x00\x00"
            desc = b"\x00\x00"
            blob = struct.pack("<bI", 3, len(art)) + mime + desc + art
            f["WM/Picture"] = [ASFByteArrayAttribute(blob)]
        f.save()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("output")
    ap.add_argument("--songs", type=int, default=18)
    ap.add_argument("--seconds", type=float, default=40)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    if not shutil.which("ffmpeg"):
        print("ffmpeg is required", file=sys.stderr)
        return 1
    rnd = random.Random(args.seed)
    out = os.path.abspath(args.output)
    os.makedirs(out, exist_ok=True)
    made = []
    for i in range(args.songs):
        ext, codec = FORMATS[i % len(FORMATS)]
        artist = ARTISTS[i % len(ARTISTS)]
        album = f"{rnd.choice(WORDS)} {rnd.choice(WORDS)}"
        title = f"{rnd.choice(WORDS)} {rnd.choice(WORDS)}"
        folder = os.path.join(out, artist, album)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{i % 12 + 1:02d} {title}.{ext}")
        seconds = args.seconds + rnd.randint(-10, 60)
        encode(path, seconds, 220 + 40 * i, codec)
        art = png_bytes(300, 300, i) if i % 5 != 4 else None  # some songs without artwork
        if ext != "aac":
            tag(path, title, artist, album, 1990 + i, i % 12 + 1, rnd.choice(["Pop", "Indie", "Electronic"]), art)
        else:
            os.replace(path, os.path.join(folder, f"{artist} - {title}.aac"))
        made.append(path)

    # Exact duplicate (same bytes, different name / folder)
    src = made[0]
    dup_dir = os.path.join(out, "Downloads")
    os.makedirs(dup_dir, exist_ok=True)
    shutil.copy2(src, os.path.join(dup_dir, "copy of " + os.path.basename(src)))
    # Same song, different encoding (potential duplicate)
    flac_src = made[1]
    from mutagen.flac import FLAC

    f = FLAC(flac_src)
    encode(os.path.join(dup_dir, "reencode.mp3"), round(f.info.length, 2), 260,
           ["-c:a", "libmp3lame", "-b:a", "128k"])
    tag(os.path.join(dup_dir, "reencode.mp3"), f["title"][0] + " (Remastered 2011)", f["artist"][0],
        f["album"][0], 2011, 1, "Pop", None)
    # Corrupted file with a valid extension
    with open(os.path.join(dup_dir, "broken download.mp3"), "wb") as fh:
        fh.write(os.urandom(4096))
    print(f"Created {len(made) + 3} files in {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
