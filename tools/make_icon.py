"""Regenerate assets/icons/swipetune.ico and swipetune.png from the logo code.

    python tools/make_icon.py

Requires Pillow (listed in requirements-dev.txt). The generated files are
committed, so building the app does not need this step.
"""

from __future__ import annotations

import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def main() -> int:
    from PIL import Image
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    from swipetune.ui.logo import logo_image

    out = ROOT / "assets" / "icons"
    out.mkdir(parents=True, exist_ok=True)

    def to_pil(size: int) -> Image.Image:
        img = logo_image(size)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        return Image.open(io.BytesIO(bytes(buf.data()))).convert("RGBA")

    sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
    images = [to_pil(s) for s in sizes]
    images[-1].save(out / "swipetune.ico", format="ICO", sizes=[(s, s) for s in sizes],
                    append_images=images[:-1])
    to_pil(512).save(out / "swipetune.png")
    print(f"Wrote {out / 'swipetune.ico'} and swipetune.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
