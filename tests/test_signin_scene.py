"""Sign-in art v2: the picture fills everything right of the form (x = 430 at 1360 wide), with no frame, fades
into the form side, and follows the quality rules: never scaled up, made off the UI thread at exactly the drawn
device size, drawn on whole device pixels, nothing outside the area."""
import os
import unittest

from PySide6.QtCore import QRect

from sharever_connect.views import signin_scene
from sharever_connect.views.signin_scene import LEFT_FADE, OVERLAP, left_alpha, make, pick


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SceneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_the_smallest_file_that_covers_is_picked_never_one_too_small(self):
        self.assertTrue(pick(930, 823).name.endswith("1920.jpg"))
        self.assertTrue(pick(1395, 1235).name.endswith("2880.jpg"))     # 1360 x 900 at 150 %
        self.assertTrue(pick(3200, 2050).name.endswith("3840.jpg"))     # maximized 4K
        for width, height in ((930, 823), (1395, 1235), (1860, 1646), (2600, 1950)):
            path = pick(width, height)
            source = int(path.stem.rsplit("-", 1)[1])
            scale = max(width / 3840, height / 2143)
            self.assertGreaterEqual(source, 3840 * scale - 0.5, (width, height, path.name))

    def test_the_picture_is_made_at_exactly_the_drawn_device_size(self):
        for width, height, ratio in ((930, 823, 1.0), (930, 823, 1.5), (930, 823, 2.0), (1820, 1303, 1.5)):
            image = make(width, height, ratio)
            self.assertEqual((image.width(), image.height()), (round(width * ratio), round(height * ratio)))
            self.assertEqual(image.devicePixelRatio(), ratio)

    def test_the_left_fade_and_the_bottom_scrim(self):
        self.assertEqual([left_alpha(x) for x, _ in LEFT_FADE], [a for _, a in LEFT_FADE])
        self.assertAlmostEqual(left_alpha(195), (0.28 + 0.72) / 2)
        image = make(930, 823, 1.0)
        self.assertLessEqual(image.pixelColor(0, 400).alpha(), 2)
        self.assertAlmostEqual(image.pixelColor(150, 400).alpha() / 255, 0.28, delta=0.03)
        self.assertEqual(image.pixelColor(500, 400).alpha(), 255)
        top = image.pixelColor(700, 400)
        foot = image.pixelColor(700, 818)
        self.assertLess(foot.lightness(), max(top.lightness(), 40), "the scrim darkens the foot")

    def test_the_screen_places_it_right_of_the_form_with_no_frame(self):
        from sharever_connect.components import apply_theme
        from sharever_connect.views.signin import SignInScreen
        from tests.test_signin_flow import FakeAuth
        from tests.test_account_auth import Clock, FakeDeviceSide, Runner
        from sharever_connect.device_session import DeviceSession
        from sharever_connect.signin_flow import SignInFlow
        apply_theme(self.app)
        clock, side = Clock(), FakeDeviceSide()
        device = DeviceSession(side, side, clock.after, monotonic=lambda: clock.tick, device_name="Test PC")
        flow = SignInFlow(FakeAuth(), device, Runner(clock), clock.after, now=lambda: clock.tick)
        screen = SignInScreen(flow, "0.5.0", "Test PC")
        screen.resize(1360, 823)
        screen.show()
        self.addCleanup(screen.hide)
        self.app.processEvents()
        self.assertEqual(screen.art.geometry(), QRect(430, 0, 930, 823))
        self.assertEqual(screen.art.x() + screen.art.title.x(), 560 + 60, "caption: form column edge + 60")
        self.assertEqual(screen.art.height() - (screen.art.sub.y() + screen.art.sub.height()), 44)
        screen.art.wait()
        self.app.processEvents()
        self.assertIsNotNone(screen.art.shown)
        self.assertIs(screen.art.images[screen.art.key()], screen.art.shown, "the sharp one for this size")
        # A resize drag shows the last picture stretched; the sharp one comes 120 ms after the size settles.
        screen.resize(1500, 900)
        self.app.processEvents()
        self.assertTrue(screen.art.settle.isActive())
        self.assertEqual(screen.art.settle.interval(), signin_scene.SETTLE_MS)
        self.assertNotIn(screen.art.key(), screen.art.images)


if __name__ == "__main__":
    unittest.main()
