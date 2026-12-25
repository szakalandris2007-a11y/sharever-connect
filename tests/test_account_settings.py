"""Settings > Account and PCs, apart from the screen: the one name, the backup e-mail, letting a PC in and removing one
with its guard, signing out with SV-AUTH-050/051 and the last-key warning, deleting the account, and the new-PC notice.
Fakes only: no sharever.app call.

After signing out and signing in again, the saves and the world list on this PC are the same."""

import hashlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect.account_calls import AccountPC
from sharever_connect.account_settings import GOOGLE, LAST, MOVING, PLAIN, RUNNING, UNKNOWN, AccountSettings, pc_code
from sharever_connect.social import SocialError
from tests.signin_fakes import EMAIL, FakeService, FlowFixture, refused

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


class Device:
    def __init__(self):
        self.signed_out = 0

    def sign_out(self):
        self.signed_out += 1


class AccountTests(unittest.TestCase):
    def setUp(self):
        self.account, self.service, self.device, self.run = Account(), FakeService(), Device(), Now()
        self.world_here, self.save_moving, self.saves = None, False, False
        self.running_there = {}
        self.known, self.toasts = None, []
        self.settings = AccountSettings(
            self.service, self.account, self.device, self.run, running_here=lambda: self.world_here,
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
        self.assertEqual(self.settings.summary(), "Your name, backup and PCs")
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

    # Name and backup --------------------------------------------------------------------------------
    def test_one_name_for_what_friends_see_and_type(self):
        self.settings.load()
        self.assertFalse(self.settings.save_name("ab", self.got))
        self.assertEqual((self.results[-1].code, self.results[-1].field), ("", "name"))
        self.assertFalse(self.settings.save_name("Mazsolka", self.got), "the same name: nothing to send")
        self.assertTrue(self.settings.save_name("Új Név", self.got))
        self.assertEqual((self.account.profile_doc["handle"], self.account.profile_doc["displayName"]),
                         ("uj_nev", "Uj_Nev"))
        self.account.errors["set_profile"] = SocialError("conflict", 409)
        self.settings.save_name("Taken", self.got)
        self.assertEqual((self.results[-1].code, self.results[-1].field), ("SV-AUTH-040", "name"))

    def test_the_only_key_is_known_only_when_the_server_said_so(self):
        self.assertIsNone(self.settings.only_key())
        self.assertEqual(self.settings.sign_out_case(), (UNKNOWN, None))
        self.settings.load()
        self.assertTrue(self.settings.only_key())
        self.assertEqual(self.settings.sign_out_case(), (LAST, None))
        for kind, pcs in (("none", 2), ("email", 1), ("google", 1)):
            self.service.backup_answer = {"kind": kind, "hint": "", "pcs": pcs}
            self.settings.load()
            self.assertFalse(self.settings.only_key(), kind)
            self.assertEqual(self.settings.sign_out_case(), (PLAIN, None))

    def test_before_sharever_has_accounts_by_name(self):
        self.service.errors["backup"], self.service.ready = refused("not_found", 404), False
        opened = []
        self.settings.open_url = lambda url: opened.append(url) or True
        self.settings.load()
        self.assertIs(self.settings.names, False)
        self.assertIsNone(self.settings.only_key())
        self.assertIsNotNone(self.settings.profile)
        self.assertEqual(self.settings.sign_out_case(), (GOOGLE, None))
        self.settings.delete_on_site()
        self.assertEqual(opened, ["https://sharever.app/link?account=1"])
        self.service.errors["reach"] = refused("network", None)   # no answer: what was known stays
        self.settings.load()
        self.assertIs(self.settings.names, False)
        self.service.errors.clear()
        self.settings.load()
        self.assertIs(self.settings.names, True)

    def test_removing_the_other_pc_leaves_this_one_as_the_only_key(self):
        self.service.backup_answer = {"kind": "none", "hint": "", "pcs": 2}
        self.settings.load()
        self.settings.remove_pc(LAPTOP, self.got)
        self.assertTrue(self.settings.only_key())

    def test_the_backup_is_offered_when_there_is_a_world_to_lose(self):
        offers = []
        self.settings.offer_backup = lambda: offers.append(1)
        self.settings.load()
        self.assertEqual(offers, [])
        self.saves = True
        self.settings.load()
        self.assertEqual(offers, [1])
        self.service.backup_answer["kind"] = "email"
        self.settings.load()
        self.assertEqual(offers, [1])

    def test_adding_and_changing_the_backup_email(self):
        self.settings.load()
        self.assertFalse(self.settings.backup_start("nope", None, self.got))
        self.assertEqual(self.results[-1].field, "email")
        self.settings.backup_start(f" {EMAIL} ", None, self.got)
        self.assertEqual(self.service.calls[-1], ("backup_start", EMAIL, None))
        self.service.errors["backup_confirm"] = [refused("wrong_code", 400)]
        self.settings.backup_confirm("11111111", self.got)
        self.assertEqual(self.results[-1].code, "SV-AUTH-013")
        self.settings.backup_confirm("12345678", self.got)
        self.assertIsNone(self.results[-1])
        self.assertEqual((self.settings.backup["kind"], self.settings.backup["hint"]), ("email", "p•••@example.test"))

    def test_another_pc_is_named_before_it_is_let_in(self):
        self.assertEqual([pc_code(words) for words in ("k7qm 3xwp", "K7QM-3XWP", "K7QM", "K7QM-3XW0", "")],
                         ["K7QM-3XWP", "K7QM-3XWP", "", "", ""])
        self.assertFalse(self.settings.find_pc("K7QM", self.got))
        self.assertEqual(self.service.calls, [])
        self.settings.find_pc("k7qm3xwp", self.got)
        self.assertEqual(self.results[-1], ("Laptop", None))
        self.assertEqual(self.service.named("approve"), [], "looking never lets it in")
        self.settings.add_pc("k7qm3xwp", self.got)
        self.assertEqual(self.service.named("approve"), [("approve", "K7QM-3XWP")])
        self.service.errors["preview"] = refused("wrong_code", 400)
        self.settings.find_pc("AAAA-BBBB", self.got)
        self.assertEqual(self.results[-1][1].code, "SV-AUTH-016")

    def test_deleting_the_account(self):
        self.settings.load()
        self.assertFalse(self.settings.needs_code())
        self.assertFalse(self.settings.delete_account("someone_else", "", self.got))
        self.world_here = "The Island"
        self.assertFalse(self.settings.delete_account("mazsolka", "", self.got))
        self.assertEqual(self.results[-1].code, "SV-AUTH-052")
        self.world_here = None
        self.service.errors["delete"] = [refused("world_running")]
        self.settings.delete_account("Mazsolka", "", self.got)
        self.assertEqual((self.results[-1].code, self.device.signed_out), ("SV-AUTH-052", 0))
        self.settings.delete_account("Mazsolka", "", self.got)
        self.assertEqual(self.service.calls[-1], ("delete", "mazsolka", None))
        self.assertEqual((self.results[-1], self.device.signed_out), (None, 1))

    def test_a_saved_name_reaches_the_sidebar_at_once_and_a_failed_one_does_not(self):
        told = []
        self.device.name_saved = told.append
        self.settings.save_name("New Name", self.got)
        self.assertEqual(told, ["New_Name"])
        self.account.errors["set_profile"] = SocialError("network")
        self.settings.save_name("Lost Name", self.got)
        self.assertEqual(told, ["New_Name"])

    def test_a_double_press_sends_once(self):
        self.settings.run = Held()
        self.assertTrue(self.settings.save_name("One", self.got))
        self.assertFalse(self.settings.save_name("One", self.got))
        self.settings.run.finish()
        self.assertEqual(self.account.calls.count("set_profile"), 1)

    def test_removing_another_pc_and_its_guard(self):
        self.settings.load()
        title, words, warning, button = self.settings.remove_question(LAPTOP)
        self.assertEqual(title, "Remove Laptop from your account?")
        self.assertEqual((warning, button), ("", "Remove"))
        self.running_there["laptop"] = "test5"
        _, _, warning, button = self.settings.remove_question(LAPTOP)
        self.assertEqual(warning, "test5 is running on that PC. Stop it first if you can: once the PC is removed, "
                                  "Sharever can’t control the world.")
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


class SignOutKeepsSavesTests(FlowFixture, unittest.TestCase):
    """Gate 4 ahead, on fakes: a real DeviceSession signs out through Settings and signs in again; the local world
    list and every save file are byte for byte the same, and the world list reads back the same worlds."""

    def sign_in(self):
        self.flow.open_existing()
        self.flow.use_other_pc()
        self.started()
        self.clock.advance(5)
        self.redeemed()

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
        self.make_flow()
        self.sign_in()
        self.assertTrue(self.device.has_key)
        # Settings > Sign out
        account = Account([THIS])
        settings = AccountSettings(self.service, account, self.device, Now(), has_saves=lambda: bool(worlds()))
        self.assertEqual(settings.sign_out_case(), (UNKNOWN, None))
        results = []
        settings.sign_out(results.append)
        self.assertEqual(results, [None])
        self.assertFalse(self.device.has_key)
        self.assertIsNone(self.device.signed_out_reason, "Welcome, no banner")
        self.assertEqual(tree(root), before)
        self.assertEqual(worlds(), listed)
        # A new sign-in on this PC (the same device session and key store)
        from sharever_connect.signin_flow import SignInFlow
        self.flow = SignInFlow(self.service, self.device, self.run_work, self.clock.after, now=lambda: self.clock.tick)
        self.sign_in()
        self.assertTrue(self.device.has_key)
        self.assertEqual(tree(root), before, "the save files are byte for byte the same")
        self.assertEqual(worlds(), listed, "the world list reads back the same worlds")


if __name__ == "__main__":
    unittest.main()
