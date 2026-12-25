"""The sign-in page's polish (21 Dec, the owner): "Share your worlds!" on a centred card, the first form's rows coming
up one after another (~300 ms, nothing moves), and a soft red light that trails the cursor under the card, faint,
fading out when the cursor leaves; every step within the frame budget, also at 4K and 150 %."""
import os
import time
import unittest

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect
from PySide6.QtGui import QImage

from tests.test_feel import FRAME_BUDGET_S
from tests import test_signin_frames   # by its module: a test class imported by name runs again here
from tests.test_signin_gate import GateWindow


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SignInGlowTests(GateWindow, unittest.TestCase):
    run_frames = test_signin_frames.SignInFrameTests.run_frames
    check = test_signin_frames.SignInFrameTests.check
    rows = []

    def screen(self, size=(1360, 900)):
        window = self.window(linked=False)
        window.resize(*size)
        self.wait(400)
        return window, window.signin

    def test_headline_and_card(self):
        from sharever_connect.views.signin import WELCOME_TEXT, WELCOME_TITLE
        window, screen = self.screen()
        self.assertEqual(WELCOME_TITLE, "Share your worlds!")
        self.assertEqual(WELCOME_TEXT, "Pick a name. Friends find you by it.")
        frame = screen.frame
        self.assertTrue(frame.isVisible())
        self.assertTrue(frame.isAncestorOf(screen.forms))
        left = frame.mapTo(screen, QPoint(0, 0)).x()
        self.assertLessEqual(abs(left * 2 + frame.width() - screen.width()), 2, "the card sits in the middle")

    def test_first_rows_come_up_one_after_another_without_moving(self):
        window, screen = self.screen()
        self.assertEqual(screen.stagger, [], "all rows up after ~300 ms")
        page = screen.forms.currentWidget()
        before = [w.geometry() for w in page.findChildren(type(page))]
        screen.staggered = False
        screen.come_up()
        self.assertGreater(len(screen.stagger), 2)
        took, slowest, frames = self.run_frames(window, lambda: not screen.stagger, limit_s=1.5)
        self.check("Sign-in rows come up", 300, took, slowest, frames)
        self.assertEqual([w.geometry() for w in page.findChildren(type(page))], before, "no layout jump")

    def move(self, screen, point):
        screen.glow.point_at(QPointF(point))

    def test_light_trails_the_cursor_and_fades_out(self):
        window, screen = self.screen()
        glow = screen.glow
        self.assertTrue(glow.watching)
        self.move(screen, QPoint(200, 200))
        self.move(screen, QPoint(400, 300))
        self.wait(30)
        self.assertNotEqual(glow.at, QPointF(400, 300), "it trails a little")
        took, slowest, frames = self.run_frames(window, lambda: glow.follow.state() != glow.follow.State.Running
                                                and glow.fade.state() != glow.fade.State.Running)
        self.check("Glow follows", 260, took, slowest, frames)
        self.assertEqual(glow.at, QPointF(400, 300))
        self.assertEqual(glow.level, 1.0)
        picture = glow.picture
        self.move(screen, QPoint(420, 320))
        self.run_frames(window, lambda: glow.follow.state() != glow.follow.State.Running)
        self.assertIs(glow.picture, picture, "the light is drawn once, then reused")
        window_handle = window.windowHandle()
        glow.eventFilter(window_handle, QEvent(QEvent.Type.Leave))
        took, slowest, frames = self.run_frames(window, lambda: glow.level == 0.0)
        self.check("Glow fades out", 300, took, slowest, frames)

    def test_light_is_under_the_card_and_faint(self):
        window, screen = self.screen()
        glow = screen.glow
        frame = screen.frame
        middle = frame.mapTo(screen, frame.rect().center())
        off = screen.grab().toImage()
        glow.point_at(QPointF(middle))
        glow.follow.stop()
        glow.fade.stop()
        glow._move(QPointF(middle))
        glow.level = 1.0
        screen.repaint()
        on = screen.grab().toImage()
        inside = QPoint(middle.x(), frame.mapTo(screen, QPoint(0, 0)).y() + 40)
        self.assertEqual(on.pixel(inside), off.pixel(inside), "the card covers the light: never over the words")
        outside = QPoint(frame.mapTo(screen, QPoint(0, 0)).x() - 30, middle.y())
        a, b = off.pixelColor(outside), on.pixelColor(outside)
        self.assertGreater(b.red(), a.red(), "the light shows beside the card")
        self.assertLess(b.red() - a.red(), 40, "faint")

    def test_each_step_fits_the_budget_at_4k_150(self):
        window, screen = self.screen((2560, 1440))
        glow = screen.glow
        glow.point_at(QPointF(300, 300))
        glow.follow.stop()
        glow.fade.stop()
        glow.level = 1.0
        image = QImage(round(screen.width() * 1.5), round(screen.height() * 1.5), QImage.Format.Format_ARGB32)
        image.setDevicePixelRatio(1.5)
        from PySide6.QtGui import QRegion
        screen.render(image)   # the page once, as on screen before the cursor moves (and the light's picture)
        glow.light(1.5)
        costs = []
        x = 300.0
        for _ in range(40):
            before = glow.area(glow.at)
            x += 24
            glow._move(QPointF(x, 300 + x / 8))
            dirty = QRegion(before).united(QRegion(glow.area(glow.at)))
            began = time.perf_counter()
            screen.render(image, QPoint(0, 0), dirty)
            costs.append(time.perf_counter() - began)
        slowest = max(costs)
        self.rows.append(("Glow step 4K 150 %", 0, "", f"{slowest * 1000:.1f}", 40))
        self.assertLess(slowest, FRAME_BUDGET_S, f"a step took {slowest * 1000:.1f} ms")
        sharp = glow.light(1.5)
        self.assertEqual(sharp.devicePixelRatio(), 1.5)
        self.assertIs(glow.light(1.5), sharp, "drawn once per pixel ratio")


if __name__ == "__main__":
    unittest.main()
