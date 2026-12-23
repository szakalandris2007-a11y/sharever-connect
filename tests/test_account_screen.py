"""Sign-in step 7 on screen: the Account and PCs rows (main-7) and their dialogs (C2-C6), keyboard only, with
screen-reader names; the new-PC toast (C7). Fakes only."""

import os
import unittest
from types import SimpleNamespace

from sharever_connect.account_auth import AuthError
from sharever_connect.account_settings import AccountSettings
from sharever_connect.social import SocialError
from tests.test_account_settings import LAPTOP, OLD, THIS, Account, Auth, Device, Now
from tests.test_signin_flow import EMAIL, PASSWORD


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class AccountScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from sharever_connect.components import apply_theme
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from sharever_connect.views.account import AccountRows
        self.host = QWidget()
        self.host.resize(1360, 900)
        self.addCleanup(self.host.deleteLater)
        self.addCleanup(self.host.hide)
        self.opened, self.toasts, self.webs = [], [], []
        self.ctx = SimpleNamespace(window=self.host, toast=lambda *args, **kwargs: self.toasts.append(args),
                                   open_view=self.opened.append, open_web=self.webs.append)
        self.account, self.auth, self.device = Account([THIS, LAPTOP, OLD]), Auth(), Device()
        self.world_here, self.moving, self.saves, self.there = None, False, False, {}
        self.settings = AccountSettings(self.auth, self.account, self.device, Now(),
                                        running_here=lambda: self.world_here, moving=lambda: self.moving,
                                        has_saves=lambda: self.saves, running_on=lambda pc: self.there.get(pc))
        self.settings.load()
        self.rows = AccountRows(self.ctx, self.settings)
        column = QVBoxLayout(self.host)
        for row in self.rows.rows:
            column.addWidget(row)
        self.host.show()
        self.wait(30)

    def wait(self, ms):
        from PySide6.QtTest import QTest
        QTest.qWait(ms)

    def enter(self, widget):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        QTest.keyClick(widget, Qt.Key.Key_Return)
        self.wait(20)

    def test_the_rows_say_what_the_account_is(self):
        rows = self.rows
        self.assertEqual(rows.name.detail.text(), "Mazsolka · What your friends see")
        self.assertEqual(rows.username.detail.text(), "mazsolka · Friends can find you by this name")
        self.assertEqual(rows.pcs.detail.text(), "This PC and 2 more")
        self.assertEqual(self.settings.summary(), "Signed in as Mazsolka · This PC and 2 more")
        names = [row.controls.itemAt(row.controls.count() - 1).widget().accessibleName() for row in rows.rows]
        self.assertEqual(names, ["Change display name", "Change username", "Change e-mail", "Change password",
                                 "Manage PCs on this account", "Sign out of Sharever on this PC", "Delete account"])
        rows.delete.controls.itemAt(0).widget().click()
        self.assertEqual(self.webs, ["/link?account=1"], "deleting the account is on the website's /link for now")

    def test_change_display_name_from_the_keyboard(self):
        from PySide6.QtTest import QTest
        dialog = self.rows.change_name()
        self.wait(60)
        widget = dialog.fields["name"][0]
        widget.setFocus()
        widget.selectAll()
        QTest.keyClicks(widget, "x" * 40)
        self.assertEqual(len(widget.text()), 40, "40 at most")
        widget.clear()
        self.enter(widget)
        self.assertEqual(dialog.fields["name"][1].error.text(), "Type a display name.")
        self.assertTrue(dialog.isVisible())
        QTest.keyClicks(widget, "Mazsol")
        self.assertTrue(dialog.fields["name"][1].error.isHidden(), "typing again clears it")
        self.enter(widget)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.rows.name.detail.text(), "Mazsol · What your friends see")

    def test_change_username_turns_lowercase_and_shows_a_taken_name(self):
        from PySide6.QtTest import QTest
        dialog = self.rows.open_username()
        self.wait(60)
        widget = dialog.fields["username"][0]
        widget.setFocus()
        widget.clear()
        QTest.keyClicks(widget, "Taken_One")
        self.assertEqual(widget.text(), "taken_one")
        self.account.errors["set_profile"] = SocialError("conflict", 409)
        self.enter(widget)
        self.assertIn("That username is taken. Try another one.", dialog.fields["username"][1].error.text())
        self.assertIn("SV‑AUTH‑040", dialog.fields["username"][1].error.text())
        self.assertIs(self.app.focusWidget(), widget)
        dialog.reject()

    def test_change_password_c2(self):
        from PySide6.QtTest import QTest
        dialog = self.rows.change_password()
        self.wait(60)
        self.assertEqual([dialog.fields[key][0].accessibleName() for key in ("email", "current", "new")],
                         ["E-mail", "Current password", "New password"])
        email, current, new = (dialog.fields[key][0] for key in ("email", "current", "new"))
        QTest.keyClicks(email, EMAIL)
        QTest.keyClicks(current, PASSWORD)
        QTest.keyClicks(new, "short")
        self.enter(new)
        self.assertEqual(dialog.fields["new"][1].error.text(), "Use at least 8 characters.")
        self.assertIs(self.app.focusWidget(), new)
        self.auth.errors = {"sign_in": AuthError("invalid_credentials", 400, "op")}
        new.setText("a much newer one")
        self.enter(new)
        self.assertIn("Your current password isn't right.", dialog.fields["current"][1].error.text())
        self.assertIs(self.app.focusWidget(), current)
        self.auth.errors = {}
        self.enter(current)
        self.assertEqual(dialog.line.text(), "Password changed. Your PCs stay signed in.")
        self.assertEqual((current.text(), new.text()), ("", ""), "the passwords go at once")
        self.assertEqual(dialog.confirm_button.text(), "Done")
        self.assertEqual(self.auth.calls[-3:], ["sign_in", "change_password", "sign_out"])
        dialog.forgot.click()
        self.assertEqual(dialog.line.text(), "If that e-mail has an account, a reset link is on its way.")
        dialog.confirm_button.click()
        self.assertFalse(dialog.isVisible())

    def test_change_email_c3(self):
        dialog = self.rows.change_email()
        self.wait(60)
        dialog.fields["email"][0].setText(EMAIL)
        dialog.fields["password"][0].setText(PASSWORD)
        dialog.fields["new_email"][0].setText("new@example.test")
        self.auth.errors = {"change_email": AuthError("user_exists", 422, "op")}
        self.enter(dialog.fields["new_email"][0])
        self.assertIn("Another account already uses that e-mail.", dialog.fields["email"][1].error.text())
        self.auth.errors = {}
        self.enter(dialog.fields["new_email"][0])
        self.assertEqual(dialog.line.text(), "Check new@example.test for a link. Your e-mail changes when you open it.")
        self.assertEqual(dialog.fields["password"][0].text(), "")
        dialog.reject()

    def test_last_online_reads_the_sites_time(self):
        from sharever_connect.account_calls import AccountPC
        from sharever_connect.views.account import seen_text
        self.assertEqual(seen_text(THIS), "Online now")
        self.assertTrue(seen_text(AccountPC("x", "X", False, "2026-01-02T03:04:05Z", False, "")).startswith(
            "Last online "))
        self.assertEqual(seen_text(AccountPC("x", "X", False, "not a time", False, "")), "Offline")
        self.assertEqual(seen_text(AccountPC("x", "X", False, "", False, "")), "Not online yet")

    def test_pcs_on_this_account_c4_and_remove_c5(self):
        dialog = self.rows.manage_pcs()
        self.wait(60)
        self.assertTrue(dialog.used.text().startswith("3 of 10 PCs used."))
        self.assertEqual(sorted(dialog.removes), ["laptop", "old"], "no Remove on this PC")
        self.assertEqual(dialog.removes["laptop"].accessibleName(), "Remove Laptop")
        self.there["laptop"] = "test5"
        dialog.removes["laptop"].click()
        ask = dialog.asking
        self.wait(30)
        self.assertEqual(ask.heading.text(), "Remove Laptop from your account?")
        self.assertEqual(ask.confirm_button.text(), "Remove anyway")
        self.assertTrue(ask.cancel_button.isDefault(), "Keep it is the safe default")
        ask.confirm_button.click()
        self.wait(30)
        self.assertIn(("remove", "laptop"), self.account.calls)
        self.assertEqual(sorted(dialog.removes), ["old"])
        self.assertTrue(dialog.used.text().startswith("2 of 10 PCs used."))
        dialog.accept()

    def test_sign_out_four_cases_c6(self):
        cases = ((None, False, False, "Sign out of Sharever on this PC?", "You can sign in again any time.",
                  "Sign out"),
                 (None, False, True, "Sign out of Sharever on this PC?", "Your worlds' saves stay on this PC. Sign in "
                                                                         "again to keep playing them.", "Sign out"),
                 (None, True, True, "A save is still moving", "Wait for it or cancel it first, then sign out.",
                  "Go to the world"),
                 ("The Island", True, True, "A world is running on this PC",
                  "Stop it first, then sign out. (SV‑AUTH‑050)", "Go to the world"))
        for world, moving, saves, title, words, action in cases:
            with self.subTest(title=title, saves=saves):
                self.world_here, self.moving, self.saves = world, moving, saves
                dialog = self.rows.ask_sign_out()
                self.assertEqual((dialog.heading.text(), dialog.detail.text(), dialog.confirm_button.text()),
                                 (title, words, action))
                dialog.reject()

    def test_a_running_world_goes_to_the_world_and_keeps_the_key(self):
        from sharever_connect.views.common import HOSTING
        self.world_here = "The Island"
        dialog = self.rows.ask_sign_out()
        dialog.confirm_button.click()
        self.assertEqual(self.opened, [HOSTING])
        self.assertEqual(self.device.signed_out, 0)

    def test_signing_out_and_sv_auth_051(self):
        self.account.errors[("remove", "this-pc")] = SocialError("network")
        dialog = self.rows.ask_sign_out()
        self.wait(60)
        dialog.confirm_button.click()
        self.assertEqual(dialog.heading.text(), "Couldn’t sign this PC out")
        self.assertIn("SV‑AUTH‑051", dialog.detail.text())
        self.assertEqual(dialog.confirm_button.text(), "Sign out on this PC only")
        self.assertEqual(self.device.signed_out, 0)
        dialog.confirm_button.click()
        self.assertEqual(self.device.signed_out, 1)
        self.assertFalse(dialog.isVisible())

    def test_a_save_refused_without_an_answer_leaves_the_dialog_usable(self):
        from sharever_connect.views.account import NOT_SENT
        dialog = self.rows.change_name()
        self.wait(60)
        self.settings.busy.add("name")   # the same change still on its way from a dialog closed meanwhile
        dialog.fields["name"][0].setText("Mazsol")
        dialog.confirm_button.click()
        self.assertTrue(dialog.confirm_button.isEnabled(), "never greyed out for good")
        self.assertFalse(dialog.fields["name"][0].isReadOnly())
        self.assertEqual(dialog.line.text(), NOT_SENT)

    def test_sign_out_after_a_world_started_says_why(self):
        dialog = self.rows.ask_sign_out()
        self.wait(60)
        self.world_here = "Crew Island"   # a world started after the dialog opened
        dialog.confirm_button.click()
        self.assertTrue(dialog.confirm_button.isEnabled(), "the button isn't left dead")
        self.assertFalse(dialog.error.isHidden(), "it says why")
        self.assertEqual(self.device.signed_out, 0)

    def test_the_new_pc_toast_c7(self):
        from sharever_connect.views.account import new_pc_toast
        reviewed = []
        new_pc_toast(self.ctx, "A new PC was added to your account: Laptop. Not you? Remove it.", LAPTOP,
                     lambda: reviewed.append(True))
        title, body, tone, actions = self.toasts[-1]
        self.assertEqual(title, "A new PC was added to your account: Laptop. Not you? Remove it.")
        self.assertEqual([label for label, _ in actions], ["Review PCs", "Yes, that’s my PC"])
        actions[0][1]()
        self.assertEqual(reviewed, [True])


if __name__ == "__main__":
    unittest.main()
