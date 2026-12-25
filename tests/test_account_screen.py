"""Settings > Account and PCs on screen: the rows and their dialogs, from the keyboard, with screen-reader names; the
new-PC toast and the one offer of a backup e-mail. Fakes only."""

import os
import unittest
from types import SimpleNamespace

from sharever_connect.account_settings import AccountSettings
from sharever_connect.social import SocialError
from tests.test_account_settings import LAPTOP, OLD, THIS, Account, Device, Now
from tests.signin_fakes import EMAIL, FakeService, refused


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
        self.account, self.service, self.device = Account([THIS, LAPTOP, OLD]), FakeService(), Device()
        self.world_here, self.moving, self.saves, self.there = None, False, False, {}
        self.settings = AccountSettings(self.service, self.account, self.device, Now(),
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
        self.assertEqual(rows.name.detail.text(), "Mazsolka")
        self.assertEqual(rows.backup.detail.text(), "None. Lose this PC and the account is gone.")
        self.assertEqual(rows.pcs.detail.text(), "This PC and 2 more")
        names = [row.controls.itemAt(row.controls.count() - 1).widget().accessibleName() for row in rows.rows]
        self.assertEqual(names, ["Change your name", "Backup e-mail", "Manage PCs on this account",
                                 "Sign out on this PC", "Delete account"])
        self.account.profile_doc["displayName"] = "Mazsolka Nagy"   # an account from before 0.5.6
        self.service.backup_answer = {"kind": "google", "hint": "m•••@example.test", "pcs": 3}
        self.settings.load()
        self.assertEqual(rows.name.detail.text(), "Mazsolka Nagy · Friends type mazsolka")
        self.assertEqual(rows.backup.detail.text(), "Google · m•••@example.test")
        self.assertTrue(rows.backup_button.isHidden(), "Google's address isn't changed here")

    def test_change_name_from_the_keyboard(self):
        from PySide6.QtTest import QTest
        dialog = self.rows.change_name()
        self.wait(60)
        widget = dialog.fields["name"][0]
        widget.setFocus()
        widget.clear()
        QTest.keyClicks(widget, "Maz sol")
        self.assertEqual(widget.text(), "Maz_sol", "a space becomes an underscore as it is typed")
        self.account.errors["set_profile"] = SocialError("conflict", 409)
        self.enter(widget)
        self.assertIn("That name is taken.", dialog.fields["name"][1].error.text())
        self.assertIs(self.app.focusWidget(), widget)
        self.account.errors = {}
        self.enter(widget)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.rows.name.detail.text(), "Maz_sol")

    def test_adding_a_backup_email(self):
        dialog = self.rows.change_backup()
        self.wait(60)
        self.assertTrue(dialog.fields["old"][1].isHidden() and dialog.fields["code"][1].isHidden())
        email, code = dialog.fields["email"][0], dialog.fields["code"][0]
        email.setText(EMAIL)
        self.enter(email)
        self.assertTrue(email.isHidden() or dialog.fields["email"][1].isHidden())
        self.assertIn(EMAIL, dialog.detail.text())
        code.setText("1234 5678")
        self.enter(code)
        self.assertFalse(dialog.isVisible())
        self.assertEqual(self.service.named("backup_confirm"), [("backup_confirm", "12345678")])
        self.assertEqual(self.rows.backup.detail.text(), "p•••@example.test")
        self.assertEqual(self.toasts[-1][0], "Backup e-mail saved")

    def test_changing_it_asks_the_old_address_first(self):
        self.service.backup_answer = {"kind": "email", "hint": "p•••@example.test", "pcs": 3}
        self.settings.load()
        dialog = self.rows.change_backup()
        self.wait(60)
        self.assertTrue(all(box.isHidden() for _, box in dialog.fields.values()))
        dialog.confirm_button.click()
        self.assertEqual(self.service.calls[-1], ("send_code", "change"))
        dialog.fields["old"][0].setText("11111111")
        dialog.fields["email"][0].setText("new@example.test")
        self.service.errors["backup_start"] = [refused("wrong_code", 400)]
        dialog.confirm_button.click()
        self.assertFalse(dialog.fields["old"][1].error.isHidden(), "the error stands under the old address's code")
        dialog.confirm_button.click()
        self.assertEqual(self.service.calls[-1], ("backup_start", "new@example.test", "11111111"))
        self.assertFalse(dialog.fields["code"][1].isHidden())
        dialog.reject()

    def test_adding_a_pc_names_it_and_asks_once_more(self):
        pcs = self.rows.manage_pcs()
        self.wait(60)
        dialog = pcs.add_pc()
        self.wait(30)
        code = dialog.fields["code"][0]
        self.service.errors["preview"] = [refused("wrong_code", 400)]
        code.setText("AAAA-BBBB")
        self.enter(code)
        self.assertIn("SV‑AUTH‑016", dialog.fields["code"][1].error.text())
        code.setText("K7QM-3XWP")
        self.enter(code)
        self.assertEqual(dialog.heading.text(), "Add Laptop?")
        self.assertIn("whole account", dialog.detail.text())
        self.assertEqual(self.service.named("approve"), [], "nothing is let in before the second yes")
        dialog.confirm_button.click()
        self.assertEqual(self.service.named("approve"), [("approve", "K7QM-3XWP")])
        self.assertFalse(dialog.isVisible())
        self.assertIn("Laptop is in.", pcs.used.text())
        pcs.accept()

    def test_deleting_types_the_name_then_a_code(self):
        self.service.backup_answer = {"kind": "email", "hint": "p•••@example.test", "pcs": 1}
        self.settings.load()
        dialog = self.rows.ask_delete()
        self.wait(60)
        name = dialog.fields["name"][0]
        name.setText("mazso")
        dialog.confirm_button.click()
        self.assertFalse(dialog.fields["name"][1].error.isHidden())
        self.assertEqual(self.service.named("send_code"), [])
        name.setText("Mazsolka")
        dialog.confirm_button.click()
        self.assertEqual(self.service.named("send_code"), [("send_code", "delete")])
        self.assertEqual((self.service.named("delete"), dialog.confirm_button.text()), ([], "Delete account"))
        dialog.fields["code"][0].setText("12345678")
        dialog.confirm_button.click()
        self.assertEqual(self.service.named("delete"), [("delete", "mazsolka", "12345678")])
        self.assertEqual(self.device.signed_out, 1)
        self.assertFalse(dialog.isVisible())

    def test_the_backup_offer_shows_once(self):
        shown, ui = [], SimpleNamespace(backup_offered=False)
        ui.set = lambda **what: vars(ui).update(what)
        self.host.ui, self.ctx.notifier = ui, SimpleNamespace(emit=shown.append)
        self.saves = True
        self.settings.load()
        self.settings.load()
        self.assertEqual([note.title for note in shown], ["Add a backup e-mail?"])
        self.assertTrue(ui.backup_offered)

    def test_sign_out_cases(self):
        cases = ((None, False, "none", "Sign out and lose this account?", "Lose the account"),
                 (None, False, "email", "Sign out on this PC?", "Sign out"),
                 (None, True, "none", "A save is still moving", "Go to the world"),
                 ("The Island", True, "none", "A world is running on this PC", "Go to the world"))
        for world, moving, kind, title, action in cases:
            with self.subTest(title=title):
                self.world_here, self.moving = world, moving
                self.service.backup_answer["kind"] = kind
                self.settings.load()
                dialog = self.rows.ask_sign_out()
                self.assertEqual((dialog.heading.text(), dialog.confirm_button.text()), (title, action))
                if action == "Lose the account":
                    self.assertTrue(dialog.cancel_button.isDefault(), "Enter never loses the account")
                    dialog.keep.click()
                    self.assertEqual(self.rows.dialog.heading.text(), "Add a backup e-mail")
                    self.rows.dialog.reject()
                dialog.reject()

    def test_sign_out_warns_when_the_only_key_is_not_known(self):
        self.settings.backup = None
        dialog = self.rows.ask_sign_out()
        self.assertEqual(dialog.confirm_button.text(), "Sign out anyway")
        self.assertIn("the account is lost for good", dialog.detail.text())
        self.assertTrue(dialog.cancel_button.isDefault(), "Enter never loses the account")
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
