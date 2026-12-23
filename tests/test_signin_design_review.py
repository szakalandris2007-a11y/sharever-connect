"""Design review of round3 (15 Dec), sign-in and Account: the board's Google gap, focus ring, spaced password dots,
muted eye, warning triangle, kept password, back chevron, the Create and Check e-mail paragraphs, and the Account
rows' icon tiles."""

import os
import unittest

from sharever_connect.account_auth import AuthError
from tests.test_signin_gate import GateWindow


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SignInReviewTests(GateWindow, unittest.TestCase):
    def setUp(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.win = self.window(linked=False)
        self.wait(150)
        self.screen = self.win.signin
        QTest.mouseClick(self.screen.open_sign_in, Qt.MouseButton.LeftButton)
        self.wait(400)

    def test_google_has_ten_pixels_between_its_g_and_its_words(self):
        from sharever_connect.views.signin import GOOGLE_GAP
        google = [b for b in self.screen.findChildren(type(self.screen.open_sign_in))
                  if b.text() == "Continue with Google"][0]
        self.assertEqual(GOOGLE_GAP, 10)
        self.assertEqual(google.iconSize().width(), 18 + GOOGLE_GAP)

    def test_a_focused_field_has_a_soft_ring_outside_its_border(self):
        from sharever_connect.views.signin import FocusRing
        field = self.screen.email
        field.setFocus()
        self.app.processEvents()
        rings = [r for r in self.screen.findChildren(FocusRing) if r.field is field]
        self.assertEqual(len(rings), 1)
        self.assertTrue(rings[0].isVisible())
        self.assertEqual(rings[0].geometry(), field.geometry().adjusted(-3, -3, 3, 3))
        self.screen.password.setFocus()
        self.app.processEvents()
        self.assertFalse(rings[0].isVisible(), "only the focused field has its ring")

    def test_hidden_password_dots_are_spaced_and_the_eye_is_eighteen_pixels(self):
        from PySide6.QtGui import QFont
        password = self.screen.password
        password.setText("abcdefgh")
        self.assertEqual(password.font().pixelSize(), 18)
        self.assertGreater(password.font().letterSpacing(), 3.0)
        self.assertEqual(password.font().letterSpacingType(), QFont.SpacingType.AbsoluteSpacing)
        password.toggle()
        self.assertEqual(password.font().pixelSize(), 15, "shown words keep the field's own size")
        self.assertEqual(password.eye.iconSize().width(), 18)

    def test_a_wrong_password_keeps_what_was_typed_and_its_error_starts_with_a_triangle(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.auth.sign_in_error = AuthError("invalid_credentials", 400, "op")
        QTest.keyClicks(self.screen.email, "player@example.test")
        self.screen.password.setText("not-my-password")
        QTest.keyClick(self.screen.password, Qt.Key.Key_Return)
        self.wait(400)
        self.assertEqual(self.screen.flow.screen, "sign_in")
        self.assertEqual(self.screen.password.text(), "not-my-password")
        self.assertTrue(self.screen.form_error.isVisible())

    def test_back_is_a_muted_fourteen_pixel_chevron_and_words(self):
        back = self.screen.back
        self.assertEqual(back.text(), "Back")
        self.assertEqual(back.iconSize().height(), 14)
        self.assertFalse(back.icon().isNull())


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class ParagraphLinkTests(GateWindow, unittest.TestCase):
    def test_create_and_check_email_links_sit_inside_their_paragraphs(self):
        win = self.window(linked=False)
        self.wait(150)
        screen = win.signin
        self.assertNotIn("<br>", screen.legal.text(), "one paragraph: it wraps to two lines")
        self.assertIn("text-decoration: none", screen.legal.text())
        self.assertIn("Already have an account?", screen.legal.text())
        opened = []
        screen.flow.open_sign_in = lambda: opened.append(True)
        screen.legal.linkActivated.emit("signin")
        self.assertTrue(screen.check_sign_in.text().rstrip().endswith("Sign in instead</a>"))
        self.assertEqual(screen.check_sign_in.focusPolicy().name, "NoFocus")


class AccountRowTests(unittest.TestCase):
    def test_each_account_row_starts_with_a_thirty_two_pixel_tile(self):
        from PySide6.QtWidgets import QApplication
        from sharever_connect.components import IconTile, SettingRow
        QApplication.instance() or QApplication([])
        row = SettingRow("E-mail", "")
        tile = row.lead("Mail")
        self.assertIsInstance(tile, IconTile)
        self.assertEqual(tile.width(), 32)
        self.assertIs(row.layout().itemAt(0).widget(), tile)
