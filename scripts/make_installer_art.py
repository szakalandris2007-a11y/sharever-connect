"""Render the Sharever installer bitmaps used by packaging/make-msi.py.

Run from the repository root:  .venv\\Scripts\\python.exe scripts\\make_installer_art.py

WiX draws its own black text on the right side of these images, so only the
left panel (dialog) and the right edge (banner) carry the obsidian/crimson brand.
"""

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QLinearGradient, QPainter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sharever_connect import brand  # noqa: E402
OUT = ROOT / "packaging/installer-art"
OBSIDIAN, SURFACE, CRIMSON, TEXT, MUTED = "#080809", "#151518", "#E63946", "#F5F5F7", "#A1A1AA"


def mark(painter, rect):
    """The Sharever icon at this size, from the drawing made for it (sharever_connect.brand, Mossort step 6)."""
    painter.drawImage(rect, brand.render(round(rect.width())))


def dialog():
    """493x312 Welcome/Finish background: brand panel on the left 164 px, white page on the right."""
    image = QImage(493, 312, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    gradient = QLinearGradient(0, 0, 0, 312)
    gradient.setColorAt(0, QColor(SURFACE))
    gradient.setColorAt(1, QColor(OBSIDIAN))
    painter.fillRect(0, 0, 164, 312, gradient)
    painter.fillRect(163, 0, 1, 312, QColor(CRIMSON))
    mark(painter, QRectF(50, 86, 64, 64))
    painter.setPen(QColor(TEXT))
    painter.setFont(QFont("Segoe UI", 13, QFont.Weight.DemiBold))
    painter.drawText(QRectF(0, 166, 164, 26), Qt.AlignmentFlag.AlignCenter, "Sharever")
    painter.setPen(QColor(MUTED))
    painter.setFont(QFont("Segoe UI", 8))
    painter.drawText(QRectF(0, 192, 164, 20), Qt.AlignmentFlag.AlignCenter, "Connect for Windows")
    painter.drawText(QRectF(0, 280, 164, 20), Qt.AlignmentFlag.AlignCenter, "Play together. Host together.")
    painter.end()
    return image


def banner():
    """493x58 top banner of inner pages: white for WiX's title text, brand mark at the right."""
    image = QImage(493, 58, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillRect(435, 0, 58, 58, QColor(OBSIDIAN))
    painter.fillRect(434, 0, 1, 58, QColor(CRIMSON))
    mark(painter, QRectF(448, 13, 32, 32))
    painter.end()
    return image


def main():
    QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    OUT.mkdir(parents=True, exist_ok=True)
    for name, image in (("dialog.bmp", dialog()), ("banner.bmp", banner())):
        if not image.save(str(OUT / name), "BMP"):
            raise SystemExit(f"Could not write {name}")
    print(f"Wrote {OUT.relative_to(ROOT)}/dialog.bmp and banner.bmp")


if __name__ == "__main__":
    main()
