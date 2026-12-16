"""build13 sign-in (András: "centered, simple black background, professional"): one column in the middle of a
plain near-black page; Welcome says "Play together." over three buttons; the foot reads "Early test · v… · Need
help?"; nothing is cut off from 800 x 600 to 2560 x 1440."""
import os
import unittest

from PySide6.QtWidgets import QLabel, QPushButton


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class CenteredSignInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def screen(self):
        from sharever_connect.components import apply_theme
        from sharever_connect.views.signin import SignInScreen
        from sharever_connect.device_session import DeviceSession
        from sharever_connect.signin_flow import SignInFlow
        from tests.test_signin_flow import FakeAuth
        from tests.test_account_auth import Clock, FakeDeviceSide, Runner
        apply_theme(self.app)
        clock, side = Clock(), FakeDeviceSide()
        device = DeviceSession(side, side, clock.after, monotonic=lambda: clock.tick, device_name="Test PC")
        flow = SignInFlow(FakeAuth(), device, Runner(clock), clock.after, now=lambda: clock.tick)
        screen = SignInScreen(flow, "0.5.0", "Test PC")
        self.addCleanup(screen.deleteLater)
        self.addCleanup(screen.hide)
        return screen

    def test_welcome_is_one_centred_column_with_three_buttons(self):
        from sharever_connect.views.signin import WELCOME_TEXT, WELCOME_TITLE
        screen = self.screen()
        page = screen.pages["welcome"]
        words = [label.text() for label in page.findChildren(QLabel) if label.text()]
        self.assertIn("Play together.", words)
        self.assertEqual(WELCOME_TITLE, "Play together.")
        self.assertEqual(WELCOME_TEXT, "Your worlds, your PCs, your friends. No rented servers.")
        self.assertFalse([w for w in words if "free" in w.lower() or w.upper() == "EARLY TEST"])
        buttons = [b.text() for b in (screen.create, screen.open_sign_in, screen.welcome_google)]
        self.assertEqual(buttons, ["Create account", "Sign in", "Continue with Google"])
        self.assertEqual(screen.version.text(), "Early test · v0.5.0 ·")
        self.assertEqual(screen.help.text(), "Need help?")
        for size in ((800, 600), (1360, 900), (1920, 1080), (2560, 1440)):
            screen.resize(*size)
            screen.show()
            self.app.processEvents()
            centre = screen.forms.mapTo(screen, screen.forms.rect().center()).x()
            self.assertLessEqual(abs(centre - screen.width() / 2), 1, size)
            for button in page.findChildren(QPushButton):
                if button.isVisibleTo(page):
                    self.assertGreaterEqual(button.width(), button.sizeHint().width() - 1, (size, button.text()))
            foot = screen.help.mapTo(screen, screen.help.rect().bottomRight())
            self.assertLessEqual(foot.y(), screen.height(), size)

    def test_the_page_is_plain_near_black(self):
        from PySide6.QtGui import QColor
        from sharever_connect.views.signin import PAGE_COLOUR
        screen = self.screen()
        screen.resize(1360, 900)
        screen.show()
        self.app.processEvents()
        image = screen.grab().toImage()
        for x, y in ((20, 20), (1340, 450), (200, 880), (1100, 120)):
            self.assertEqual(image.pixelColor(x, y).name(), QColor(PAGE_COLOUR).name(), (x, y))
        self.assertFalse(hasattr(screen, "art"), "no picture beside the form")


if __name__ == "__main__":
    unittest.main()
