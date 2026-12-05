"""Capture the native Windows window (including its system caption) for visual review."""

import ctypes
import struct
import sys
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtTest import QTest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from sharever_connect.components import apply_theme
from sharever_connect.local import Diagnostics, Paths, PreferencesStore
from sharever_connect.window import NAVIGATION, MainWindow


def screenshot(window, output):
    hwnd = ctypes.c_void_p(int(window.winId()))
    outer = wintypes.RECT()
    bounds = wintypes.RECT()
    user = ctypes.windll.user32
    if not user.GetWindowRect(hwnd, ctypes.byref(outer)):
        raise OSError("Could not read the Windows capture dimensions")
    frame_bounds = 9  # DWMWA_EXTENDED_FRAME_BOUNDS, in physical pixels
    result = ctypes.windll.dwmapi.DwmGetWindowAttribute(
        hwnd, frame_bounds, ctypes.byref(bounds), ctypes.sizeof(bounds))
    if result:
        raise OSError("Could not read the native Windows window bounds")
    width, height = outer.right - outer.left, outer.bottom - outer.top
    captured = print_window(hwnd, width, height)
    image = captured.copy(bounds.left - outer.left, bounds.top - outer.top,
                          bounds.right - bounds.left, bounds.bottom - bounds.top)
    if image.isNull() or not image.save(str(output)):
        raise OSError(f"Could not capture {output.name}")
    print(f"{output.name}: {window.width()} × {window.height()} logical, "
          f"{image.width()} × {image.height()} capture, {window.devicePixelRatioF():g} DPR")


def print_window(hwnd, width, height):
    """Render only the owned HWND, even when another window overlays the app."""
    gdi = ctypes.windll.gdi32
    gdi.CreateCompatibleDC.restype = ctypes.c_void_p
    gdi.CreateDIBSection.restype = ctypes.c_void_p
    gdi.SelectObject.restype = ctypes.c_void_p
    dc = ctypes.c_void_p(gdi.CreateCompatibleDC(None))
    if not dc.value:
        raise OSError("Could not create an image capture context")
    pixels = ctypes.c_void_p()
    header = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    bitmap = ctypes.c_void_p(gdi.CreateDIBSection(dc, header, 0, ctypes.byref(pixels), None, 0))
    original = None
    try:
        if not bitmap.value:
            raise OSError("Could not allocate the image capture buffer")
        original = ctypes.c_void_p(gdi.SelectObject(dc, bitmap))
        if not original.value or not ctypes.windll.user32.PrintWindow(hwnd, dc, 2):
            raise OSError("Windows could not render the application window")
        data = ctypes.string_at(pixels, width * height * 4)
        return QImage(data, width, height, width * 4, QImage.Format.Format_RGB32).copy()
    finally:
        if original and original.value:
            gdi.SelectObject(dc, original)
        if bitmap.value:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def main(output):
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    apply_theme(app)
    with TemporaryDirectory() as temporary:
        paths = Paths(Path(temporary))
        paths.create()
        log = Diagnostics(paths.logs / "review.jsonl")
        window = MainWindow(PreferencesStore(paths.state / "preferences.json"), log)
        try:
            window.move(app.primaryScreen().availableGeometry().center() - window.rect().center())
            window.show()
            window.activateWindow()
            if not QTest.qWaitForWindowActive(window):
                raise RuntimeError("The Windows desktop did not activate the capture window")
            for index, (page, name) in enumerate(NAVIGATION):
                window.open_view(page)
                focused = window.focusWidget()
                if focused:
                    focused.clearFocus()
                QTest.qWait(170)
                screenshot(window, output / f"{index + 1:02d}-{name.lower()}.png")
            window.resize(window.minimumSize())
            window.open_view(0)
            QTest.qWait(150)
            screenshot(window, output / "06-home-minimum.png")
        finally:
            window.tray.hide()
            window.hide()
            log.close()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
