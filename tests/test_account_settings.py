"""Sign-in step 7: Settings > Account and PCs, apart from the screen. Display name and username, the PCs with
Remove and its guards, signing out with SV-AUTH-050/051, changing the password and the e-mail with a fresh sign-in
that is signed out right after, and the new-PC toast. Fakes only: no sign-in service, no sharever.app call.

Gate 4 ahead: after signing out and signing in again, the saves and the world list on this PC are the same."""

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect.account_auth import AccountSession, AuthError
from sharever_connect.account_calls import AccountPC
from sharever_connect.account_settings import (MOVING, PASSWORD_CHANGED, PLAIN, RESET_SENT, RUNNING, SAVES,
                                               AccountSettings)
from sharever_connect.social import SocialError
from tests import test_signin_create as create
from tests.test_signin_flow import EMAIL, PASSWORD

THIS = AccountPC("this-pc", "Gaming-PC", True, None, True, "0.5.0")
LAPTOP = AccountPC("laptop", "Laptop", False, None, False, "0.5.0")
OLD = AccountPC("old", "Old laptop", False, None, False, "0.4.9")


class Now:
    """``run`` that finishes the work at once (on the calling thread), as tests want."""

    def __init__(self):
        self.calls = 0

    def __call__(self, work, done):
        self.calls += 1
        try:
            result, error = work(), None
        except Exception as caught:   # noqa: BLE001
            result, error = None, caught
        done(result, error)


class Held(Now):
    """``run`` that holds the work until ``finish``."""

    def __init__(self):
        super().__init__()
        self.pending = []

    def __call__(self, work, done):
        self.calls += 1
        self.pending.append((work, done))

    def finish(self):
        while self.pending:
            Now.__call__(self, *self.pending.pop(0))


class Account:
    def __init__(self, pcs=(THIS, LAPTOP)):
        self.profile_doc = {"displayName": "Mazsolka", "handle": "mazsolka"}
        self.list = list(pcs)
        self.errors = {}
        self.calls = []

    def _maybe(self, name):
        self.calls.append(name)
        if name in self.errors:
            raise self.errors[name]

    def profile(self):
        self._maybe("profile")
        return dict(self.profile_doc)

    def set_profile(self, handle=None, display_name=None):
        self._maybe("set_profile")
        if handle:
            self.profile_doc["handle"] = handle
        if display_name:
            self.profile_doc["displayName"] = display_name

    def pcs(self):
        self._maybe("pcs")
        return list(self.list)

    def remove_pc(self, device_id):
        self._maybe(("remove", device_id))
        self.list = [pc for pc in self.list if pc.device_id != device_id]


class Auth:
    def __init__(self):
        self.calls = []
        self.errors = {}
        self.sessions = []

    def _maybe(self, name):
        if name in self.errors:
            raise self.errors[name]

    def sign_in(self, email, password):
        self.calls.append("sign_in")
        self._maybe("sign_in")
        session = AccountSession("access", "refresh", "user", 3600)
        self.sessions.append(session)
        return session

    def change_password(self, session, current, password):
        self.calls.append("change_password")
        self._maybe("change_password")

    def change_email(self, session, email):
        self.calls.append(("change_email", email))
        self._maybe("change_email")

    def sign_out(self, session):
        self.calls.append("sign_out")

    def request_reset(self, email, redirect_to=None):
        self.calls.append(("reset", email))
        self._maybe("reset")


class Device:
    def __init__(self):
        self.signed_out = 0

    def sign_out(self):
        self.signed_out += 1


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.account, self.auth, self.device, self.run = Account(), Auth(), Device(), Now()
        self.world_here, self.save_moving, self.saves = None, False, False
        self.running_there = {}
        self.known, self.toasts = None, []
        self.settings = AccountSettings(
            self.auth, self.account, self.device, self.run, running_here=lambda: self.world_here,
            moving=lambda: self.save_moving, has_saves=lambda: self.saves,
            running_on=lambda device_id: self.running_there.get(device_id),
            known_pcs=lambda: self.known, remember_pcs=self.remember,
            toast=lambda words, pc: self.toasts.append(words))
        self.results = []

    def remember(self, ids):
        self.known = set(ids)

    def got(self, *result):
        self.results.append(result[0] if len(result) == 1 else result)

    # Reading --------------------------------------------------------------------------------------
    def test_the_group_header_sums_up_the_account(self):
        self.assertEqual(self.settings.summary(), "Your name, username, e-mail, password and PCs")
        self.settings.load()
        self.assertEqual(self.settings.summary(), "Signed in as Mazsolka · This PC and Laptop")
        self.assertEqual(self.settings.used_line()[:17], "2 of 10 PCs used.")
        self.account.list = [THIS, LAPTOP, OLD]
        self.settings.load()
        self.assertEqual(self.settings.pcs_line(), "This PC and 2 more")

    def test_an_unreadable_profile_shows_its_error_and_keeps_the_pcs(self):
        self.account.errors["profile"] = SocialError("network")
        self.settings.load()
        self.assertEqual(self.settings.profile_error.code, "SV-AUTH-030")
        self.assertEqual(len(self.settings.pcs), 2)

    # Name and username ------------------------------------------------------------------------------
    def test_display_name_one_to_forty_characters(self):
        self.settings.load()
        for bad in ("", "   ", "x" * 41):
            self.assertFalse(self.settings.save_display_name(bad, self.got))
            self.assertEqual((self.results[-1].code, self.results[-1].field), ("", "name"))
        self.assertTrue(self.settings.save_display_name("  New   Name ", self.got))
        self.assertIsNone(self.results[-1])
        self.assertEqual(self.account.profile_doc["displayName"], "New Name")
        self.assertEqual(self.settings.display_name(), "New Name")

    def test_a_saved_name_reaches_the_sidebar_at_once_and_a_failed_one_does_not(self):
        told = []
        self.device.name_saved = told.append
        self.settings.save_display_name("New Name", self.got)
        self.assertEqual(told, ["New Name"])
        self.account.errors["set_profile"] = SocialError("network")
        self.settings.save_display_name("Lost Name", self.got)
        self.settings.save_username("other_name", self.got)
        self.assertEqual(told, ["New Name"])

    def test_username_rule_and_a_taken_name(self):
        self.settings.load()
        self.assertFalse(self.settings.save_username("ab", self.got))
        self.assertEqual((self.results[-1].code, self.results[-1].field), ("", "username"))
        self.account.errors["set_profile"] = SocialError("conflict", 409)
        self.settings.save_username("Taken", self.got)
        self.assertEqual(self.results[-1].code, "SV-AUTH-040")
        self.assertEqual(self.settings.handle(), "mazsolka", "unchanged")
        del self.account.errors["set_profile"]
        self.settings.save_username("free_one", self.got)
        self.assertIsNone(self.results[-1])
        self.assertEqual(self.settings.handle(), "free_one")
        self.assertFalse(self.settings.save_username("free_one", self.got), "the same name sends nothing")

    def test_a_double_press_sends_once(self):
        self.settings.run = Held()
        self.assertTrue(self.settings.save_display_name("One", self.got))
        self.assertFalse(self.settings.save_display_name("One", self.got))
        self.settings.run.finish()
        self.assertEqual(self.account.calls.count("set_profile"), 1)

    # Password and e-mail ----------------------------------------------------------------------------
    def test_change_password_signs_in_changes_and_signs_out(self):
        self.assertTrue(self.settings.change_password(EMAIL, PASSWORD, "a much newer one", self.got))
        self.assertEqual(self.results[-1], (None, PASSWORD_CHANGED))
        self.assertEqual(self.auth.calls, ["sign_in", "change_password", "sign_out"])
        self.assertEqual(self.device.signed_out, 0, "the PCs stay signed in")
        self.assertNotIn(PASSWORD, repr(vars(self.settings)))

    def test_change_password_errors(self):
        checks = ((("not mail", PASSWORD, "new password"), "email"), ((EMAIL, "", "new password"), "current_password"),
                  ((EMAIL, PASSWORD, "short"), "new_password"), ((EMAIL, PASSWORD, PASSWORD), "new_password"))
        for args, field in checks:
            self.assertFalse(self.settings.change_password(*args, self.got))
            self.assertEqual((self.results[-1][0].code, self.results[-1][0].field), ("", field))
        self.assertEqual(self.auth.calls, [], "Connect's own checks send nothing")
        rows = (("sign_in", "invalid_credentials", "SV-AUTH-042"), ("change_password", "same_password", "SV-AUTH-043"),
                ("change_password", "weak_password", "SV-AUTH-005"), ("change_password", "leaked_password",
                                                                      "SV-AUTH-006"),
                ("sign_in", "network", "SV-AUTH-030"), ("sign_in", "rate_limited", "SV-AUTH-003"))
        for step, kind, code in rows:
            with self.subTest(kind=kind):
                self.auth.errors = {step: AuthError(kind, 400, "op12abcd")}
                self.auth.calls.clear()
                self.settings.change_password(EMAIL, PASSWORD, "a much newer one", self.got)
                self.assertEqual(self.results[-1][0].code, code)
                if step == "change_password":
                    self.assertEqual(self.auth.calls[-1], "sign_out", "the fresh session never stays")

    def test_forgot_password_in_the_dialog_sends_the_reset_link(self):
        self.assertFalse(self.settings.send_reset("", self.got))
        self.assertTrue(self.settings.send_reset(EMAIL, self.got))
        self.assertEqual(self.results[-1], (None, RESET_SENT))
        self.assertIn(("reset", EMAIL), self.auth.calls)

    def test_change_email_sends_a_link_to_the_new_address(self):
        self.settings.change_email(EMAIL, PASSWORD, "new@example.test", self.got)
        self.assertIsNone(self.results[-1][0])
        self.assertIn("new@example.test", self.results[-1][1])
        self.assertEqual(self.auth.calls, ["sign_in", ("change_email", "new@example.test"), "sign_out"])
        self.auth.errors = {"change_email": AuthError("user_exists", 422, "op")}
        self.settings.change_email(EMAIL, PASSWORD, "taken@example.test", self.got)
        self.assertEqual((self.results[-1][0].code, self.results[-1][0].field), ("SV-AUTH-044", "email"))
        self.assertFalse(self.settings.change_email(EMAIL, PASSWORD, EMAIL.upper(), self.got))
        self.assertEqual(self.results[-1][0].field, "new_email")

    # PCs ------------------------------------------------------------------------------------------
    def test_removing_another_pc_and_its_guard(self):
        self.settings.load()
        title, words, warning, button = self.settings.remove_question(LAPTOP)
        self.assertEqual(title, "Remove Laptop from your account?")
        self.assertEqual((warning, button), ("", "Remove"))
        self.running_there["laptop"] = "test5"
        _, _, warning, button = self.settings.remove_question(LAPTOP)
        self.assertEqual(warning, "test5 is running on that PC. Removing the PC stops Sharever from controlling it. "
                                  "Stop the world first if you can.")
        self.assertEqual(button, "Remove anyway")
        self.assertFalse(self.settings.remove_pc(THIS, self.got), "this PC: Sign out instead")
        self.assertTrue(self.settings.remove_pc(LAPTOP, self.got))
        self.assertIsNone(self.results[-1])
        self.assertEqual([pc.device_id for pc in self.settings.pcs], ["this-pc"])

    def test_a_failed_remove_keeps_the_pc(self):
        self.settings.load()
        self.account.errors[("remove", "laptop")] = SocialError("network")
        self.settings.remove_pc(LAPTOP, self.got)
        self.assertEqual(self.results[-1].code, "SV-AUTH-030")
        self.assertEqual(len(self.settings.pcs), 2)

    def test_a_new_pc_on_the_account_toasts_once(self):
        from datetime import datetime
        self.settings.clock = lambda: datetime(2026, 12, 22, 14, 32)
        self.settings.load()
        self.assertEqual(self.toasts, [], "the first look only remembers")
        self.account.list.append(OLD)
        self.settings.load()
        self.assertEqual(self.toasts, ["New PC linked: Old laptop, 22\u00a0Dec 14:32. Not you? Remove it"])
        self.settings.load()
        self.assertEqual(len(self.toasts), 1)

    # Sign out -------------------------------------------------------------------------------------
    def test_the_four_sign_out_cases(self):
        self.assertEqual(self.settings.sign_out_case(), (PLAIN, None))
        self.saves = True
        self.assertEqual(self.settings.sign_out_case(), (SAVES, None))
        self.save_moving = True
        self.assertEqual(self.settings.sign_out_case(), (MOVING, None))
        self.world_here = "The Island"
        self.assertEqual(self.settings.sign_out_case(), (RUNNING, "The Island"))
        self.assertEqual(self.settings.running_error().code, "SV-AUTH-050")
        self.assertEqual(self.settings.running_error().action, "Go to the world")

    def test_a_running_world_or_a_moving_save_blocks_signing_out(self):
        self.world_here = "The Island"
        self.assertFalse(self.settings.sign_out(self.got))
        self.assertFalse(self.settings.sign_out_here())
        self.world_here, self.save_moving = None, True
        self.assertFalse(self.settings.sign_out(self.got))
        self.assertEqual((self.device.signed_out, self.account.calls), (0, []))

    def test_sign_out_tells_sharever_then_forgets_only_the_key(self):
        self.settings.load()
        self.assertTrue(self.settings.sign_out(self.got))
        self.assertIsNone(self.results[-1])
        self.assertIn(("remove", "this-pc"), self.account.calls)
        self.assertEqual(self.device.signed_out, 1)

    def test_sign_out_finds_this_pc_when_the_list_wasnt_read(self):
        self.settings.sign_out(self.got)
        self.assertEqual(self.account.calls, ["pcs", ("remove", "this-pc")])
        self.assertEqual(self.device.signed_out, 1)

    def test_sharever_unreachable_offers_this_pc_only(self):
        self.account.errors["pcs"] = SocialError("network")
        self.settings.sign_out(self.got)
        self.assertEqual(self.results[-1].code, "SV-AUTH-051")
        self.assertEqual(self.results[-1].action, "Sign out on this PC only")
        self.assertEqual(self.device.signed_out, 0, "nothing goes until the player chooses")
        self.assertTrue(self.settings.sign_out_here())
        self.assertEqual(self.device.signed_out, 1)

    def test_a_busy_sharever_offers_this_pc_only_too(self):
        """devices/revoke counts in this PC's 30-a-minute bucket: a 429 offers 051, it never leaves the player
        signed in with no way out, and nothing goes until they choose."""
        self.settings.load()
        self.account.errors[("remove", "this-pc")] = SocialError("rate_limited", 429)
        self.settings.sign_out(self.got)
        self.assertEqual(self.results[-1].code, "SV-AUTH-051")
        self.assertEqual(self.results[-1].action, "Sign out on this PC only")
        self.assertEqual(self.device.signed_out, 0)
        self.assertTrue(self.settings.sign_out_here())
        self.assertEqual(self.device.signed_out, 1)

    def test_a_revoke_that_answers_401_counts_as_signed_out(self):
        """A retry after the 200 already went: the token is revoked, so the call answers 401. That is done."""
        self.settings.load()
        self.account.errors[("remove", "this-pc")] = SocialError("unauthorized", 401)
        self.settings.sign_out(self.got)
        self.assertIsNone(self.results[-1])
        self.assertEqual(self.device.signed_out, 1)

    def test_a_key_already_gone_just_signs_out_here(self):
        self.account.errors["pcs"] = SocialError("unauthorized", 401)
        self.settings.sign_out(self.got)
        self.assertIsNone(self.results[-1])
        self.assertEqual(self.device.signed_out, 1)


def tree(root):
    """Every file under ``root``: its path and the SHA-256 of its bytes."""
    return {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path(root).rglob("*")) if path.is_file()}


class SignOutKeepsSavesTests(create.CreateFlowTests):
    """Gate 4 ahead, on fakes: a real DeviceSession signs out through Settings and signs in again; the local world
    list and every save file are byte for byte the same, and the world list reads back the same worlds."""
    locals().update({n: None for n in dir(create.CreateFlowTests) if n.startswith("test_")})

    def test_saves_and_the_world_list_are_untouched_by_signing_out_and_in_again(self):
        from dataclasses import asdict
        from sharever_connect.ark_hosting import ArkHosting, World
        root = Path(self.enterContext(TemporaryDirectory()))
        state = root / "state"
        saves = root / "server" / "ShooterGame" / "Saved" / "SavedArks"
        saves.mkdir(parents=True)
        (saves / "TheIsland.ark").write_bytes(b"ARK save " * 4096)
        (saves / "1234567.arkprofile").write_bytes(b"profile")
        state.mkdir()
        host = ArkHosting(state / "ark-local-worlds.json", lambda _: None)
        world = World("a" * 32, "TheIsland", "The Island", str(root / "server"))
        host.worlds[world.key] = world
        host._write(run=None)

        def worlds():
            again = ArkHosting(state / "ark-local-worlds.json", lambda _: None)
            again.restore()
            return {key: asdict(item) for key, item in again.worlds.items()}

        before, listed = tree(root), worlds()
        self.assertEqual((len(before), len(listed)), (3, 1))   # two save files and the world list
        # Signed in and linked, as after step 3
        self.flow.open_sign_in()
        self.flow.submit(EMAIL, PASSWORD)
        self.run.finish_all()
        self.link()
        self.assertTrue(self.device.has_key)
        # Settings > Sign out: the account has worlds' saves here, so the SAVES confirmation; then the key goes
        account = Account([THIS])
        settings = AccountSettings(self.auth, account, self.device, Now(), has_saves=lambda: bool(worlds()))
        self.assertEqual(settings.sign_out_case(), (SAVES, None))
        results = []
        settings.sign_out(results.append)
        self.assertEqual(results, [None])
        self.assertFalse(self.device.has_key)
        self.assertIsNone(self.device.signed_out_reason, "Welcome, no banner")
        self.assertEqual(tree(root), before)
        self.assertEqual(worlds(), listed)
        # A new sign-in on this PC (the same device session and key store)
        from sharever_connect.signin_flow import SignInFlow
        self.flow = SignInFlow(self.auth, self.device, self.run, self.clock.after, now=lambda: self.clock.tick,
                               account=self.account)
        self.flow.open_sign_in()
        self.flow.submit(EMAIL, PASSWORD)
        self.run.finish_all()
        self.link()
        self.assertTrue(self.device.has_key)
        self.assertEqual(tree(root), before, "the save files are byte for byte the same")
        self.assertEqual(worlds(), listed, "the world list reads back the same worlds")


if __name__ == "__main__":
    unittest.main()
