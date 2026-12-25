"""The sign-in screens as drawn: one centred column on a plain near-black page, nothing cut off or squeezed in any
window, every page with its one thing to do, errors under their field, and Need help?."""
import os
import unittest

from PySide6.QtWidgets import QLabel, QPushButton

from sharever_connect import signin_flow as flows
from sharever_connect.account_calls import AccountPC
from sharever_connect.signin_errors import error_for
from tests.signin_fakes import EMAIL, FlowFixture, refused
from tests.test_signin_gate import GateWindow


def every_state():
    """Each screen with the longest words it can show."""
    pcs = tuple(AccountPC(str(n) * 36, "DESKTOP-WITH-A-LONG-NAME-%d" % n, last_seen="2026-01-02T03:04:05Z")
                for n in range(10))
    shown = {"code": "K7QM-3XWP"}
    return (
        (flows.WELCOME, {}), (flows.WELCOME, {"reachable": False}),
        (flows.WELCOME, {"error": error_for("name_taken"), "suggestion": "W" * 20}),
        (flows.WELCOME, {"error": error_for("too_many_accounts")}),
        (flows.EXISTING, {}), (flows.EXISTING, {"names": False}), (flows.EXISTING, {"banner": flows.BANNERS["expired"]}),
        (flows.EXISTING, {"error": error_for("start_rate_limited", "pairing", minutes=10)}),
        (flows.OTHER_PC, shown), (flows.OTHER_PC, {"error": error_for("network")}),
        (flows.EMAIL, {}), (flows.EMAIL, {"error": error_for("rate_limited", "send_code")}),
        (flows.CODE, {"email": "somebody.with.a.very.long.name@mail.example.test", "resend_at": 50}),
        (flows.CODE, {"error": error_for("code_expired"), "note": "A new code is on its way."}),
        (flows.SETTING_UP, {"busy": True, "slow": True}),
        (flows.SETTING_UP, {"error": error_for("save_failed", "pairing")}),
        (flows.TEN_PCS, {"pcs": pcs}), (flows.USERNAME, {}),
        (flows.BROWSER, shown), (flows.BROWSER, shown | {"open_failed": True}),
        (flows.STOPPED, {"error": error_for("pairing_expired", "pairing")}))


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class SignInScreenTests(FlowFixture, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def screen(self, reason=None):
        from sharever_connect.components import apply_theme
        from sharever_connect.views.signin import SignInScreen
        apply_theme(self.app)
        self.make_flow(reason)
        screen = SignInScreen(self.flow, "0.5.6", "Test PC")
        self.flow.on_change = screen.refresh
        self.addCleanup(screen.deleteLater)
        self.addCleanup(screen.hide)
        return screen

    def settle(self, turns=3):
        for _ in range(turns):
            self.app.processEvents()

    def wait(self, ms):
        from PySide6.QtTest import QTest
        QTest.qWait(ms)

    def show(self, screen, state, values):
        fresh = {"error": None, "suggestion": "", "banner": None, "reachable": True, "busy": False, "slow": False,
                 "pcs": (), "code": None, "open_failed": False, "note": "", "email": EMAIL, "resend_at": None, "names": True}
        for name, value in (fresh | values).items():
            setattr(self.flow, name, value)
        self.flow.screen = state
        screen.refresh(animate=False)

    def test_the_first_screen_asks_one_thing(self):
        screen = self.screen()
        page = screen.pages["welcome"]
        words = [label.text() for label in page.findChildren(QLabel) if label.text()]
        self.assertIn("Share your worlds!", words)
        self.assertIn("Pick a name. Friends find you by it.", words)
        shown = [b.text() for b in page.findChildren(QPushButton) if b.isVisibleTo(page)]
        self.assertEqual(sorted(shown), ["Already have an account?", "Start"])
        self.assertEqual((screen.version.text(), screen.help.text()), ("Early test · v0.5.6 ·", "Need help?"))
        self.assertIn("Terms", screen.legal.text())
        opened = []
        self.flow.open_url = opened.append
        screen.legal.linkActivated.emit("terms")
        screen.legal.linkActivated.emit("privacy")
        self.assertEqual(opened, ["https://sharever.app/terms", "https://sharever.app/privacy"])

    def test_the_google_screen_names_the_terms_too(self):
        screen = self.screen()
        page = screen.pages["existing"]
        self.show(screen, flows.EXISTING, {"names": False})
        self.assertTrue(screen.google_legal.isVisibleTo(page))
        opened = []
        self.flow.open_url = opened.append
        screen.google_legal.linkActivated.emit("privacy")
        self.assertEqual(opened, ["https://sharever.app/privacy"])
        self.show(screen, flows.EXISTING, {})
        self.assertFalse(screen.google_legal.isVisibleTo(page))

    def test_a_failed_set_up_has_a_way_back(self):
        screen = self.screen()
        self.show(screen, flows.SETTING_UP, {"busy": True, "slow": True})
        self.assertFalse(screen.back.isVisibleTo(screen))
        self.flow.created = True
        self.show(screen, flows.SETTING_UP, {"error": error_for("save_failed", "pairing")})
        self.assertTrue(screen.back.isVisibleTo(screen) and screen.back.isEnabled())
        screen.back.click()
        self.assertEqual((self.flow.screen, self.flow.created), (flows.WELCOME, False))

    def test_the_card_is_centred_in_every_window(self):
        screen = self.screen()
        for size in ((800, 600), (900, 640), (1360, 900), (1920, 1080), (2560, 1440), (3440, 1440)):
            screen.resize(*size)
            screen.show()
            self.settle(1)
            centre = screen.forms.mapTo(screen, screen.forms.rect().center()).x()
            self.assertLessEqual(abs(centre - screen.width() / 2), 1, size)
            foot = screen.help.mapTo(screen, screen.help.rect().bottomRight())
            self.assertLessEqual(foot.y(), screen.height(), size)

    def test_no_page_is_squeezed_or_cut(self):
        """A form taller than the room scrolls; one that fits doesn't."""
        from tests.layout_fit import every_problem, small_windows
        screen, top_bar = self.screen(), 76
        screen.show()
        for state, values in every_state():
            self.show(screen, state, values)
            for (width, height), _area in small_windows():
                screen.resize(width, height - top_bar)
                self.settle(8)
                found = [problem for problem in every_problem(screen) if "FocusRing" not in problem]   # 3 px outside
                self.assertEqual(found, [], (state, values, width, height))
                form = screen.forms.currentWidget()
                self.assertGreaterEqual(form.height(), form.layout().totalHeightForWidth(form.width()) - 1, state)
                if (width, height) == (1360, 900) and state != flows.TEN_PCS:
                    self.assertEqual(screen.scroll.verticalScrollBar().maximum(), 0, f"{state} fits the usual window")

    def test_the_page_is_plain_near_black(self):
        from PySide6.QtGui import QColor
        from sharever_connect.views.signin import PAGE_COLOUR
        screen = self.screen()
        screen.resize(1360, 900)
        screen.show()
        self.settle(1)
        image = screen.grab().toImage()
        for x, y in ((20, 20), (1340, 450), (200, 880), (1100, 120)):
            self.assertEqual(image.pixelColor(x, y).name(), QColor(PAGE_COLOUR).name(), (x, y))

    def test_typing_a_name_and_a_taken_one(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        screen = self.screen()
        screen.show()
        screen.activateWindow()
        self.settle()
        self.service.errors["create"] = [refused("name_taken", suggestion="Bela_7")]
        QTest.keyClicks(screen.name, "Be la!")
        self.assertEqual(screen.name.text(), "Be_la")
        QTest.keyClick(screen.name, Qt.Key.Key_Return)
        self.assertEqual((screen.start.text(), screen.start.isEnabled()), ("Starting…", False))
        self.started()
        self.wait(600)
        self.assertEqual(screen.name.text(), "Be_la", "what was typed stays")
        self.assertIn("That name is taken.", screen.name_error.words.text())
        self.assertLess(screen.name.geometry().bottom(), screen.name_error.geometry().top() + 1)
        self.assertEqual(screen.free_name.text(), "Use Bela_7")
        screen.free_name.click()
        self.run_work.finish_all()
        self.assertEqual(self.service.named("create")[-1][2], "Bela_7")
        self.assertEqual(screen.page_name, "setting_up")

    def test_until_names_are_switched_on_google_is_the_one_way_in(self):
        screen = self.screen()
        screen.show()
        self.service.ready = False
        self.flow.start()
        self.run_work.finish_all()
        self.wait(300)
        page = screen.pages["existing"]
        self.assertEqual((screen.page_name, screen.existing_title.text()), ("existing", "Sign in with Google"))
        self.assertEqual([b.text() for b in page.findChildren(QPushButton) if b.isVisible()], ["Continue with Google"])
        self.assertFalse(screen.back.isVisible() or self.flow.back())
        screen.google_only.click()
        self.started()
        self.assertEqual(self.flow.screen, flows.BROWSER)

    def test_a_long_or_foreign_name_never_goes_over(self):
        from PySide6.QtTest import QTest
        screen = self.screen()
        screen.show()
        QTest.keyClicks(screen.name, "a" * 30)
        self.assertEqual(screen.name.text(), "a" * 20)
        screen.name.setText("")
        self.app.clipboard().setText("日本")
        screen.name.paste()
        self.assertEqual(screen.name.text(), "")

    def test_the_last_digit_sends_the_code_and_a_wrong_one_empties_the_boxes(self):
        screen = self.screen()
        screen.show()
        self.flow.open_existing()
        self.flow.open_email()
        screen.email.setText(EMAIL)
        screen.submit_email()
        self.started()
        self.wait(300)
        self.assertEqual(screen.page_name, "code")
        self.assertIn(EMAIL, screen.code_words.text())
        self.service.errors["enter_code"] = [refused("wrong_code", 400)]
        screen.code_boxes.paste("1234 5678")
        self.wait(300)
        self.run_work.finish_all()
        self.assertEqual(self.service.named("enter_code")[-1][2], "12345678")
        self.wait(400)
        self.assertEqual(screen.code_boxes.code(), "")
        self.assertIn("SV‑AUTH‑013", screen.code_error.words.text())

    def test_removing_a_pc_takes_two_presses(self):
        screen = self.screen()
        screen.show()
        self.show(screen, flows.TEN_PCS, {"pcs": (AccountPC("a" * 36, "Old laptop"),)})
        asked = []
        self.flow.remove_and_enter = asked.append
        remove = [b for b in screen.pages["ten_pcs"].findChildren(QPushButton) if b.text() == "Remove"][0]
        remove.click()
        self.assertEqual((asked, remove.text()), ([], "Yes, remove"))
        remove.click()
        self.assertEqual(asked, ["a" * 36])

    def test_offline_says_when_it_looks_again_and_start_stays(self):
        screen = self.screen()
        screen.show()
        self.service.errors["reach"] = [refused("network", None)]
        self.flow.start()
        self.run_work.finish_all()
        self.assertTrue(screen.offline.isVisible())
        self.assertIn("in 10 seconds", screen.offline_line.text())
        self.assertTrue(screen.start.isVisible())

    def test_a_focused_field_has_its_ring(self):
        from sharever_connect.views.signin import FocusRing
        screen = self.screen()
        screen.show()
        self.app.setActiveWindow(screen)
        self.wait(50)
        screen.name.clearFocus()
        screen.name.setFocus()
        self.wait(50)
        ring = [r for r in screen.findChildren(FocusRing) if r.field is screen.name][0]
        self.assertTrue(ring.isVisible())
        self.assertEqual(ring.geometry(), screen.name.geometry().adjusted(-3, -3, 3, 3))


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class NeedHelpTests(GateWindow, unittest.TestCase):
    def test_help_opens_at_the_error_that_shows(self):
        from sharever_connect.views.common import HELP
        window = self.window(linked=False)
        self.wait(150)
        screen = window.signin
        screen.flow.error = error_for("name_taken")
        screen.refresh(animate=False)
        screen.help.click()
        self.wait(200)
        self.assertEqual(window.stack.currentIndex(), HELP)
        self.assertEqual(window.views[HELP].search.text(), "SV-AUTH-040")
        window.help_back.click()
        self.wait(100)
        self.assertIs(window.shell.currentWidget(), screen)


if __name__ == "__main__":
    unittest.main()
