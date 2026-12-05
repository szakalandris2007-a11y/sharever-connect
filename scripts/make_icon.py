"""Regenerate sharever_connect/assets/sharever.ico from the official Sharever mark.

Run from the repository root:  .venv\\Scripts\\python.exe scripts\\make_icon.py

Source: assets/sharever-mark.svg (the website's brand mark: obsidian rounded tile,
crimson stacked layers). At 24 px and below the stroke is thickened so the three
layers stay distinct.
"""

import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "sharever_connect/assets/sharever-mark.svg"
TARGET = ROOT / "sharever_connect/assets/sharever.ico"
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
SMALL_STROKE = "2.6"


def mark_svg(size):
    svg = SOURCE.read_text(encoding="utf-8")
    if size <= 24:
        svg = svg.replace('stroke-width="2.2"', f'stroke-width="{SMALL_STROKE}"')
    return svg.encode("utf-8")


def render(size):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(mark_svg(size))).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return image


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
    print(f"Wrote {TARGET.relative_to(ROOT)} with sizes {', '.join(map(str, SIZES))}")


if __name__ == "__main__":
    main()
