"""The installer's own windows (packaging/installer_ui.py), read from the WiX source make-msi.py writes."""

import struct
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from tests.test_license_bundle import make_payload

ROOT = Path(__file__).resolve().parents[1]
W = "{http://schemas.microsoft.com/wix/2006/wi}"
FONTS = (16, 20, 25, 29, 32)          # the system font's height at 100, 125, 150, 175 and 200 %, measured on Windows 11


def jpeg_size(path):
    data, at = path.read_bytes(), 2
    while True:
        marker, length = struct.unpack(">HH", data[at:at + 4])
        if 0xFFC0 <= marker <= 0xFFC2:
            height, width = struct.unpack(">HH", data[at + 5:at + 9])
            return width, height
        at += 2 + length


def place(control):
    left, top, width, height = (int(control.get(key)) for key in ("X", "Y", "Width", "Height"))
    return left, top, left + width, top + height


def meet(one, two):
    return one[0] < two[2] and two[0] < one[2] and one[1] < two[3] and two[1] < one[3]


class InstallerWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            payload, out = Path(folder) / "payload", Path(folder) / "connect.wxs"
            make_payload(payload)
            subprocess.run([sys.executable, "-I", str(ROOT / "packaging" / "make-msi.py"), str(payload), str(out),
                            str(ROOT / "sharever_connect" / "assets" / "sharever.ico")], check=True,
                           capture_output=True)
            cls.root = ET.parse(out).getroot()
        cls.windows = {item.get("Id"): item for item in cls.root.iter(W + "Dialog")}

    def test_every_moment_has_its_window(self):
        shown = {item.get("Dialog"): item for item in self.root.iter(W + "Show")}
        self.assertEqual({item.get("OnExit") for item in shown.values()} - {None}, {"success", "error", "cancel"})
        self.assertLessEqual(set(shown), set(self.windows))
        # Windows Installer opens these two by name when Connect is open.
        self.assertEqual(set(self.windows) - set(shown), {"MsiRMFilesInUse", "FilesInUse"})
        for name in ("MsiRMFilesInUse", "FilesInUse"):
            lists = [item for item in self.windows[name] if item.get("Type") == "ListBox"]
            self.assertEqual([item.get("Property") for item in lists], ["FileInUseProcess"])
        for name, window in self.windows.items():
            controls = list(window)
            self.assertEqual(len([item for item in controls if item.get("Default") == "yes"]), 1, name)
            self.assertEqual(len([item for item in controls if item.get("Cancel") == "yes"]), 1, f"{name}: its X")

    def test_the_picture_ends_where_the_row_of_buttons_begins(self):
        """Windows paints a light edge around every button: on the dark picture it showed as a frame."""
        for name, window in self.windows.items():
            width, height = int(window.get("Width")), int(window.get("Height"))
            pictures = [place(item) for item in window if item.get("Type") == "Bitmap"]
            self.assertEqual(len(pictures), 1, name)
            self.assertEqual((pictures[0][:3], pictures[0][3] % 12), ((0, 0, width), 0), name)
            live = [place(item) for item in window if item.get("Type") in ("PushButton", "ProgressBar")]
            self.assertTrue(live, name)
            for box in live:
                self.assertFalse(meet(box, pictures[0]), (name, box))
                self.assertFalse([two for two in live if two is not box and meet(box, two)], name)
                self.assertTrue(0 <= box[0] and box[2] <= width and box[3] <= height, (name, box))
            for item in window:
                if item.get("Type") == "Text":
                    self.assertLessEqual(place(item)[3], pictures[0][3], (name, item.get("Id")))

    def test_the_titles_are_plain_white(self):
        """Windows 11 drew 245, 245, 247 as black, on a dark picture."""
        title = next(item for item in self.root.iter(W + "TextStyle") if item.get("Id") == "ConnectTitle")
        self.assertEqual([title.get(key) for key in ("Red", "Green", "Blue")], ["255"] * 3)

    def test_the_progress_and_every_picture_are_in_the_tab_order(self):
        """With the progress bar outside it, Windows 11 drew no title at all on the picture."""
        for name, window in self.windows.items():
            for item in window:
                if item.get("Type") in ("ProgressBar", "Bitmap"):
                    self.assertEqual(item.get("TabSkip"), "no", (name, item.get("Id")))

    def test_the_windows_that_windows_installer_asks_for_are_whole(self):
        """Its own check of the finished file (ICE20) stops the build without these."""
        ends = {event.get("Value") for item in self.windows["FilesInUse"] for event in item.findall(W + "Publish")
                if event.get("Event") == "EndDialog"}
        self.assertEqual(ends, {"Retry", "Ignore", "Exit"})
        for sequence in ("InstallUISequence", "AdminUISequence"):
            ends = {item.get("OnExit") for item in self.root.iter(W + "Show") if item.get("OnExit")
                    and item in list(next(self.root.iter(W + sequence)))}
            self.assertEqual(ends, {"success", "error", "cancel"}, sequence)

    def test_each_display_scale_has_its_picture(self):
        files = {item.get("Id"): Path(item.get("SourceFile")) for item in self.root.iter(W + "Binary")}
        sizes = {(item.get("Width"), item.get("Height")) for window in self.windows.values() for item in window
                 if item.get("Id") == "Picture"}
        self.assertEqual(len(sizes), 1)
        width, height = map(int, sizes.pop())
        for picture in ("welcome", "done"):
            for font in FONTS:
                self.assertEqual(jpeg_size(files[f"{picture}{font}"]), (width * font // 12, height * font // 12),
                                 (picture, font))
        when = {item.get("Value"): item.text.replace("AND", "and").replace("TextHeight", "it")
                for item in self.root.iter(W + "SetProperty") if item.get("Id") == "ConnectFont"}
        for it, picks in {12: [], 16: [], 18: [], 20: ["20"], 24: ["25"], 25: ["25"], 29: ["29"], 32: ["32"], 48: ["32"]}.items():
            self.assertEqual([font for font, rule in when.items() if eval(rule, {"it": it})], picks, it)

    def test_an_older_connect_makes_it_an_update(self):
        update = {item.get("Id"): (item.get("Value"), item.text, item.get("After"))
                  for item in self.root.iter(W + "SetProperty") if item.get("Id") != "ConnectFont"}
        self.assertEqual(update["ConnectGo"], ("Update", "WIX_UPGRADE_DETECTED", "FindRelatedProducts"))
        self.assertIn("stay as they are", update["ConnectSays"][0])

    def test_connect_opens_only_when_asked(self):
        opens = [(window, button.get("Id")) for window in self.windows for button in self.windows[window]
                 for event in button.findall(W + "Publish") if event.get("Value") == "LaunchConnect"]
        self.assertEqual(opens, [("ConnectDone", "Open")])


if __name__ == "__main__":
    unittest.main()
