# SwipeTune

**Swipe through your music library. Keep it, delete it, or skip it.**

SwipeTune is a free Windows desktop app for cleaning up downloaded music collections. Pick a folder, and it plays a short preview of each song on a Tinder-style card. Swipe right (or press →) to keep it, left (←) to mark it for deletion, down (↓) to skip it for now. Nothing is deleted until you review the Deletion Queue and confirm.

No accounts, ads, subscriptions or tracking. Everything runs locally: your music is never uploaded and nothing is streamed.

![Review screen](docs/screenshots/review.png)

## Features

- **Swipe review**: one large card per song with artwork, title, artist, album, length, format and size. Drag the card, click the buttons, or use the keyboard. Cards animate off-screen and the next song plays automatically.
- **Previews**: 10 / 15 / 30 / 45 / 60 seconds or the full song, starting from the beginning, a random point or the "highlight" (about a third in). When a preview ends, playback pauses and waits for your decision; it never skips ahead on its own.
- **Undo** (Ctrl+Z) for every decision, bulk change and queue edit. The undo history survives restarts.
- **Library**: searchable, sortable table with status and format filters, multi-select bulk actions, a full-song player, "Show in folder" and "Review now".
- **Deletion Queue**: see exactly what will go and how much space you'll recover. Choose the **Recycle Bin** (default), a **quarantine** folder you can restore from, or **permanent deletion** (with an extra confirmation). Includes a 5-second undo window, a progress bar with Stop, a Quarantine tab and a history log.
- **Duplicates**: byte-identical copies (content hashes) and the same song in different files (matching artist and title within a length tolerance). It suggests the best-quality copy but never deletes anything automatically.
- **Statistics**: review progress, kept / queued / skipped counts, storage that can be recovered, a format breakdown, and current-session stats including pace.
- **Sessions**: close the app any time and continue later. Start a new session, revisit skipped songs, review new songs only, or re-review everything.
- **Fast incremental scanning**: unchanged files are skipped. Moved and renamed files keep their review status, and missing files are flagged rather than forgotten. Scanning runs in the background with progress and a Cancel button.
- **Polished UI**: dark and light themes, six accent colors (or a custom one), adjustable animation speed, compact or spacious layout, and fully remappable keyboard shortcuts.

Supported formats: **MP3, FLAC, WAV, M4A (AAC and ALAC), AAC, OGG, OPUS, WMA, AIFF**, plus APE, WavPack and Musepack.

## Getting started

### Option A: the standalone app

Run `SwipeTune.exe`. Python is not required. Windows 10 and 11 (64-bit) are supported.

> The executable is not code-signed, so Windows SmartScreen may show "Windows protected your PC" the first time. Click **More info → Run anyway**.

### Option B: run from source

1. Install **Python 3.11 or newer** from [python.org](https://www.python.org/downloads/) (tick "Add python.exe to PATH").
2. Double-click **`run.bat`**. The first run creates a virtual environment in `.venv` and installs the dependencies.

Or run it manually:

```bat
py -3 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

Command-line options: `--data-dir PATH` keeps all app data in a different folder (useful for a portable setup), `--debug` turns on verbose logging, and `--version` prints the version.

## Building the executable

```bat
build.bat            :: one-file build      -> dist\SwipeTune.exe
build.bat onedir     :: folder build        -> dist\SwipeTune\SwipeTune.exe (starts faster)
build.bat notest     :: skip the test suite
```

`build.bat` creates `.venv`, installs `requirements.txt` and `requirements-dev.txt`, and runs the tests. It then builds with PyInstaller (`SwipeTune.spec`) and launches the result once in smoke-test mode to confirm it starts. The build includes the app icon, Windows version information, and the FFmpeg libraries Qt Multimedia uses for playback.

The one-file build unpacks itself to a temporary folder on each start, so it takes a few seconds to open. The `onedir` build opens almost instantly.

## Using SwipeTune

1. **Add a music folder**, either from the sidebar or the Library page. Subfolders are included by default, and you can add several folders.
2. Wait for the scan. You can keep using the app while it runs.
3. On the **Review** page, each song starts playing. Decide:

| Action | Keyboard | Mouse |
|---|---|---|
| Keep | → (Right) | Green ♥ button, or drag the card right |
| Mark for deletion | ← (Left) | Red ✕ button, or drag the card left |
| Skip for now | ↓ (Down) | Middle button, or drag the card down |
| Play / pause | Space | Play button, or click the card |
| Replay preview | R | ⟲ |
| Back / forward 10 s | Shift+← / Shift+→ | ⏪ ⏩ |
| Listen to the full song | F | 🎧 |
| Volume up / down, mute | Ctrl+↑ / Ctrl+↓, M | Volume slider |
| Undo | Ctrl+Z | Undo button |
| Search the library | Ctrl+F | |
| Close dialogs | Esc | |

You can change every shortcut under **Settings → Keyboard shortcuts**.

4. Open the **Deletion Queue** and check the list. Remove anything you changed your mind about ("Keep instead" or "Return to review"), choose a method, and apply. Use **Undo** during the 5-second countdown to cancel.

## File safety

SwipeTune treats deleting your files as the most serious thing it does:

- Pressing Delete **never touches the file**. It only adds the song to the Deletion Queue.
- Files are processed only after you confirm on a summary screen that lists the number of files, total size, method and every file. Permanent deletion always needs an extra "I understand" tick, even if you turn the other confirmations off.
- The default method is the **Windows Recycle Bin**. Files on drives without a Recycle Bin (network shares, mapped network drives, USB sticks) are refused with a clear message instead of being silently erased. If Windows still can't recycle a file (for example, it's too large for the Bin), Windows asks you before deleting it.
- The **quarantine** method moves files to a folder of your choice (optionally keeping the Artist/Album structure) and records where each one came from, so it can be restored exactly, even after you change the quarantine folder. A move that can't finish (for example, the file is locked by another program) is rolled back, so no stray copies are left behind.
- Right before each file is touched, SwipeTune checks that it:
  - is still marked for deletion,
  - is **inside one of your music folders** (paths are fully resolved, so tricks like `..`, links and junctions are caught),
  - is a regular file, not a link,
  - hasn't changed size since it was scanned,
  - is not the same physical file as another library entry (the same folder added through a junction, mapped drive or hard link).
  If any check fails, the file is skipped and reported.
- The same folder can't be added twice under different paths, and a song marked for deletion that you move to another folder returns to Pending.
- The quarantine folder and your music folders can't contain each other, and SwipeTune never deletes anything outside your music folders or its own quarantine folder.
- Every operation is logged (Deletion Queue → History).
- A file that is currently playing is released before it is moved.

## Where data is stored

Everything lives in `%LOCALAPPDATA%\SwipeTune`:

| Item | Location |
|---|---|
| Library database (SQLite: tracks, statuses, history, sessions, settings) | `swipetune.db` |
| Resized album-art cache | `artwork\` |
| Default quarantine folder | `Quarantine\` |
| Log files | `logs\swipetune.log` |

Music files are never copied into the database. To start completely fresh, close SwipeTune and delete this folder (empty or restore the quarantine first).

## Project structure

```
SwipeTune/
├── main.py                    entry point
├── SwipeTune.spec             PyInstaller recipe (one-file / onedir, icon, version info)
├── build.bat / run.bat        build the .exe / run from source
├── requirements*.txt          runtime / development dependencies
├── assets/icons/              swipetune.ico, swipetune.png
├── swipetune/
│   ├── core/                  application controller, context (wiring + signals), SQLite database,
│   │                          settings, sessions, statistics, background workers, paths, logging
│   ├── music/                 models, scanner, metadata (Mutagen), artwork cache,
│   │                          library manager, duplicate detector
│   ├── audio/                 playback engine (Qt Multimedia/FFmpeg), preview manager, formats
│   ├── review/                review manager (queue/order), decision manager, undo manager
│   ├── files/                 deletion queue, safety-checked file operations, quarantine
│   └── ui/                    main window, theme, icons, logo
│       ├── pages/             Review, Library, Duplicates, Deletion Queue, Statistics, Settings
│       ├── components/        swipe card stage, artwork provider, reusable widgets
│       └── dialogs/           confirmations, deletion report, music folders
├── tests/                     pytest suite (scanner, review, undo, file safety, duplicates…)
└── tools/                     make_test_library.py (sample library), make_icon.py
```

The business logic in `core`, `music`, `review` and `files` is plain Python with no UI code, so it is tested directly. The UI talks to it through `core/context.py`, which runs scans, hashing and deletions in background threads (`core/workers.py`), so the window never freezes.

## Dependencies

| Package | Purpose |
|---|---|
| [PySide6](https://pypi.org/project/PySide6/) | User interface, and audio playback through Qt Multimedia's bundled FFmpeg backend (plays FLAC, OGG, OPUS and the rest without codec packs) |
| [Mutagen](https://pypi.org/project/mutagen/) | Reads tags, durations, bitrates and embedded artwork for every format |
| [Send2Trash](https://pypi.org/project/Send2Trash/) | Sends files to the Windows Recycle Bin |
| SQLite (built into Python) | Persistent library, review history and settings |
| PyInstaller, pytest, Pillow | Build and development only |

## Development

```bat
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

To try the app without touching your real collection, generate a sample library (requires `ffmpeg` on PATH):

```bat
.venv\Scripts\python tools\make_test_library.py C:\Temp\SampleMusic --songs 30
```

It creates tagged songs in every format, some without artwork, an exact duplicate, a re-encoded duplicate, an untagged "Artist - Title" file and a corrupted file.

## Troubleshooting

- **No sound**: check the output device in Settings → Playback → Audio output ("System default" follows Windows). The volume slider in SwipeTune is independent of the Windows mixer.
- **"Can't play this file"**: the file is damaged or isn't really audio. You can still keep, skip or delete it.
- **Songs are missing after moving folders**: run Library → Rescan. Moved files keep their review status. If a drive was disconnected, reconnect it and rescan; the songs come back with their decisions intact.
- **Antivirus warning on the .exe**: one-file PyInstaller apps are sometimes flagged by mistake. Use the `onedir` build, or run from source.
- **Logs**: Settings → About → Open logs folder.

## License

MIT. See [LICENSE](LICENSE), which also lists the licenses of the bundled third-party components.
