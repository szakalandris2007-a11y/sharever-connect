"""Regenerate sharever_connect/assets/sharever.ico from the Sharever icon drawings (Mossort step 6).

Run from the repository root:  .venv\\Scripts\\python.exe scripts\\make_icon.py

Every size is rendered from the drawing made for it, never by scaling one drawing (sharever_connect.brand):
16, 20 and 24 px from sharever-icon-tiny.svg; 32 and 40 px from sharever-icon-small.svg; 48, 64, 128 and
256 px from sharever-icon.svg. The window, taskbar, tray, installer, Start menu and desktop shortcut all use
this .ico.
"""

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QGuiApplication, QImage

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sharever_connect.brand import ICO_SIZES as SIZES, drawing_for, render as render_icon  # noqa: E402

TARGET = ROOT / "sharever_connect/assets/sharever.ico"


def render(size):
    return render_icon(size).convertToFormat(QImage.Format.Format_ARGB32)


def png_bytes(image):
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def dib_bytes(image):
    """32-bit BGRA DIB with an empty AND mask, the most compatible ICO entry format."""
    size = image.width()
    header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, 0, 0, 0, 0, 0)
    pixels = bytearray()
    for y in range(size - 1, -1, -1):  # bottom-up rows
        for x in range(size):
            pixels += struct.pack("<I", image.pixel(x, y))  # little-endian ARGB32 == B, G, R, A
    mask_row = ((size + 31) // 32) * 4
    return header + bytes(pixels) + bytes(mask_row * size)


def build_icon():
    entries = [(size, png_bytes(render(size)) if size >= 256 else dib_bytes(render(size))) for size in SIZES]
    directory = struct.pack("<HHH", 0, 1, len(entries))
    offset = 6 + 16 * len(entries)
    blobs = b""
    for size, blob in entries:
        edge = 0 if size >= 256 else size
        directory += struct.pack("<BBBBHHII", edge, edge, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
        blobs += blob
    return directory + blobs


def main():
    QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    TARGET.write_bytes(build_icon())
    print(f"Wrote {TARGET.relative_to(ROOT)}: " + ", ".join(f"{size} ({drawing_for(size)})" for size in SIZES))


if __name__ == "__main__":
    main()
