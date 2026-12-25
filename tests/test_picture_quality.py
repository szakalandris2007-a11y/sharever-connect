"""Picture quality for every map picture (round 3 quality rules): at 100, 150 and 200 % screen scale, at
1360 x 900 and maximized, a Worlds card's picture is never scaled up (the file has at least as many pixels as
are drawn), is made at exactly the drawn device size (so painting doesn't scale it again), starts on a whole
device pixel, and nothing is drawn outside its frame. Each scale runs in its own process (Qt reads the scale
at start). The probe also saves 400 % crops of a card's corner in the scratch folder when asked to."""
import json
import os
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def probe(size, scale, crops=None):
    """Run in a child process: build the Worlds page and report every card picture's numbers."""
    import time
    from unittest.mock import patch
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QImage, QImageReader, QRegion
    from PySide6.QtWidgets import QWidget
    from sharever_connect import theme
    from sharever_connect import map_art
    from sharever_connect.components import Emblem, repaint_now
    from sharever_connect.views.common import WORLDS
    from tests import test_ui
    from tests.test_map_art_frames import TWELVE

    class Probe(test_ui.ScreenTests):
        locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

        def runTest(self):
            window = self.make(test_ui.IDLE, worlds=TWELVE)
            window.guide.close_guide()
            window.resize(*size)
            window.show()
            window.open_view(WORLDS)
            window.page_enter.tween.finish()
            for _ in range(3):
                map_art.store().wait()
                end = time.perf_counter() + 0.3
                while time.perf_counter() < end:
                    self.app.processEvents()
            rows = []
            for row in window.views[WORLDS].rows_by_key().values():
                band = row.line.findChild(Emblem)
                if band is None or not band.band:
                    continue
                ratio = band.devicePixelRatioF()
                art = band.band_art()
                kind, key, width, height, _ = band.band_request()
                file = map_art.path("card", key, max(width * ratio / 400, height * ratio / 223))
                source = QImageReader(str(file)).size()
                landed = []
                real_snap = theme.snap

                def spy(painter, point):
                    snapped = real_snap(painter, point)
                    device = painter.deviceTransform().map(snapped)
                    landed.append([device.x(), device.y()])
                    return snapped

                window.stack.currentWidget().ensureWidgetVisible(band, 0, 0)
                self.app.processEvents()
                with patch.object(theme, "snap", spy):
                    repaint_now(band)
                grab = band.grab().toImage()
                own = QImage(grab.size(), QImage.Format.Format_ARGB32_Premultiplied)
                own.setDevicePixelRatio(ratio)
                own.fill(Qt.GlobalColor.transparent)
                band.render(own, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
                outside = own.pixelColor(0, 0).alpha()   # the card's rounded corner: nothing drawn there
                rows.append({"map": band.map_name, "ratio": ratio, "logical": [width, height],
                             "image": [art.width(), art.height()] if art is not None else None,
                             "source": [source.width(), source.height()],
                             "origin": landed[-1] if landed else None,
                             "corner_alpha": outside, "grab": [grab.width(), grab.height()]})
                if crops and len(rows) == 1:
                    crop = grab.copy(0, 0, round(48 * ratio), round(48 * ratio))
                    crop.scaled(crop.width() * 4, crop.height() * 4).save(
                        os.path.join(crops, f"crop-{size[0]}-{int(ratio * 100)}.png"))
            print("PROBE" + json.dumps(rows), flush=True)
            window.hide()

    import unittest as _unittest
    result = _unittest.TextTestRunner(stream=sys.stderr, verbosity=0).run(_unittest.TestSuite([Probe()]))
    if not result.wasSuccessful():
        raise SystemExit(1)


def run_probe(size, scale, crops=None):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=str(scale), PYTHONPATH=str(ROOT),
               QT_SCALE_FACTOR_ROUNDING_POLICY="PassThrough", PYTHONIOENCODING="utf-8")
    code = f"from tests.test_picture_quality import probe; probe({tuple(size)!r}, {scale!r}, {crops!r})"
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=240, stdin=subprocess.DEVNULL)
    line = next((l for l in done.stdout.splitlines() if l.startswith("PROBE")), None)
    if line is None:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(line[5:])


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class PictureQualityTests(unittest.TestCase):
    def test_card_pictures_at_every_scale_and_size(self):
        crops = os.environ.get("SHAREVER_PICTURE_CROPS")
        # Three of the six windows' processes at a time: nothing in them is timed.
        with ThreadPoolExecutor(3) as pool:
            runs = {(scale, size): pool.submit(
                run_probe, (round(size[0] / scale), round(size[1] / scale)) if scale != 1 else size, scale, crops)
                for scale in (1, 1.5, 2) for size in ((1360, 900), (2560, 1380))}
        for scale in (1, 1.5, 2):
            for size in ((1360, 900), (2560, 1380)):
                with self.subTest(scale=scale, size=size):
                    rows = runs[scale, size].result()
                    self.assertEqual(len(rows), 12)
                    for row in rows:
                        ratio = row["ratio"]
                        self.assertAlmostEqual(ratio, scale, places=3)
                        drawn = [round(row["logical"][0] * ratio), round(row["logical"][1] * ratio)]
                        self.assertIsNotNone(row["image"], row["map"])
                        self.assertEqual(row["image"], drawn, f"{row['map']}: made at the drawn device size")
                        self.assertGreaterEqual(row["source"][0], drawn[0], f"{row['map']}: no upscaling")
                        self.assertGreaterEqual(row["source"][1], drawn[1], f"{row['map']}: no upscaling")
                        self.assertIsNotNone(row["origin"], f"{row['map']}: painted")
                        for value in row["origin"]:
                            self.assertAlmostEqual(value, round(value), places=3,
                                                   msg=f"{row['map']}: starts on a whole device pixel")
                        self.assertEqual(row["corner_alpha"], 0, f"{row['map']}: nothing outside the frame")


if __name__ == "__main__":
    unittest.main()
