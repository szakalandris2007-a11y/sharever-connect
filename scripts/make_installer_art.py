"""Render the pictures in the installer's windows (packaging/installer_ui.py uses them).

Run from the repository root:  .venv\\Scripts\\python.exe scripts\\make_installer_art.py

Each window is one picture with Windows Installer's own words on it, so nothing here draws any; the buttons stand below
it. There's one for each of the usual display scales, in exactly the pixels it gets there: a window is 35 times as wide
as the system font is high, its picture 20 times as high.
"""

import sys
from pathlib import Path

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sharever_connect import brand  # noqa: E402
OUT = ROOT / "packaging/installer-art"
SCENES = ROOT / "sharever_connect/assets/scenes"
OBSIDIAN = "#101012"
WIDTH, HEIGHT = 560, 320           # at 100 %: 420 by 240 of Windows Installer's own units
FONTS = (16, 20, 25, 29, 32)       # the system font's height at 100, 125, 150, 175 and 200 %
PICTURE = 222                      # how far down the scene goes before it's all dark
LOGO = (28, 178, 56)               # left, top, size
WINDOWS = {"welcome": ("guide-welcome.jpg", 0.66), "done": ("tour-done.jpg", 0.5)}   # scene, where its middle is


def window(scene, middle, font):
    ratio = font / FONTS[0]
    image = QImage(round(WIDTH * ratio), round(HEIGHT * ratio), QImage.Format.Format_RGB32)
    image.fill(QColor(OBSIDIAN))
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    source = QImage(str(SCENES / scene))
    height = round(PICTURE * ratio)
    source = source.scaledToHeight(height, Qt.TransformationMode.SmoothTransformation)
    left = min(max(round(source.width() * middle - image.width() / 2), 0), source.width() - image.width())
    painter.drawImage(0, 0, source, left, 0, image.width(), height)
    fade = QLinearGradient(0, 0, 0, height)
    dark = QColor(OBSIDIAN)
    for at, alpha in ((0, 0), (0.45, 0.05), (0.7, 0.55), (0.9, 0.95), (1, 1)):
        dark.setAlphaF(alpha)
        fade.setColorAt(at, dark)
    painter.fillRect(QRectF(0, 0, image.width(), height + 1), fade)
    x, y, size = (round(value * ratio) for value in LOGO)
    painter.drawImage(x, y, brand.render(size))
    painter.end()
    return image


def banner():
    """493x58 top of the few windows that stay Windows Installer's own: white for its text, the mark at the right."""
    image = QImage(493, 58, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    painter = QPainter(image)
    painter.drawImage(446, 11, brand.render(36))
    painter.end()
    return image


def main():
    QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    OUT.mkdir(parents=True, exist_ok=True)
    pictures = {"banner.bmp": banner()}
    for name, (scene, middle) in WINDOWS.items():
        for font in FONTS:
            pictures[f"{name}-{font}.jpg"] = window(scene, middle, font)
    for name, image in pictures.items():
        if not image.save(str(OUT / name), quality=94):
            raise SystemExit(f"Could not write {name}")
        print(name, image.width(), image.height(), (OUT / name).stat().st_size)


if __name__ == "__main__":
    main()
