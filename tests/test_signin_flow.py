"""The first screens' state: a name makes the account, this PC is its key, and the ways back into an account that
exists. Fakes only."""
import unittest

from sharever_connect import signin_flow
from sharever_connect.account_calls import AccountPC
from sharever_connect.device_session import ConnectionState
from sharever_connect.device_store import Credential
from sharever_connect.signin_flow import (BROWSER, CODE, EMAIL, EXISTING, OTHER_PC, SETTING_UP, STOPPED, TEN_PCS,
                                          USERNAME, WELCOME, tidy_name)
from tests import signin_fakes as fakes
from tests.signin_fakes import DEVICE_ID, FlowFixture, refused

ADDRESS = fakes.EMAIL


class NameTests(FlowFixture, unittest.TestCase):
    def setUp(self):
        self.make_flow()

    def start(self, name="Andris"):
        self.assertTrue(self.flow.submit_name(name))
        self.started()

    def test_a_typed_name_is_tidied_as_it_is_typed(self):
        for typed, kept in (("Kovács Béla", "Kovacs_Bela"), ("a.b-c d", "a_b_c_d"), ("x!@#ő", "xo"), ("日本", ""),
                            ("a" * 30, "a" * 20)):
            self.assertEqual(tidy_name(typed), kept)

    def test_nothing_is_sent_before_start(self):
        self.flow.start()
        self.run_work.finish_all()
        self.assertEqual(self.service.calls, [("reach",)])
        self.assertEqual(self.side.requests, [])

    def test_a_name_makes_the_account_and_this_pc_gets_the_key(self):
        self.start()
        self.assertEqual(self.service.named("create"), [("create", fakes.PAIR_ID, "Andris")])
        self.assertEqual(self.flow.screen, SETTING_UP)
        self.assertEqual(self.side.requests[-1][0], "pair/redeem", "the key is fetched at once")
        self.redeemed()
        self.assertTrue(self.device.has_key)
        self.assertEqual(self.device.account_display_name, "Andris")
        self.assertFalse(self.flow.ready, "the mark turns a moment, whatever the speed")
        self.clock.advance(0.7)
        self.assertTrue(self.flow.ready)
        self.assertEqual(self.done, [])
        self.clock.advance(0.6)
        self.assertEqual(self.done, [True])

    def test_a_second_press_does_nothing(self):
        self.flow.submit_name("Andris")
        self.assertFalse(self.flow.submit_name("Andris"))
        self.started()
        self.assertEqual(len(self.service.named("create")), 1)

    def test_a_short_name_never_leaves_this_pc(self):
        self.assertFalse(self.flow.submit_name("ab"))
        self.assertEqual((self.flow.error.code, self.flow.error.field), ("SV-AUTH-041", "name"))
        self.assertEqual(self.side.requests, [])

    def test_a_taken_name_offers_a_free_one_and_keeps_the_pairing(self):
        self.service.errors["create"] = [refused("name_taken", suggestion="Andris_7")]
        self.start()
        self.assertEqual((self.flow.screen, self.flow.error.code), (WELCOME, "SV-AUTH-040"))
        self.assertEqual(self.flow.suggestion, "Andris_7")
        self.flow.edited()
        self.assertEqual((self.flow.error, self.flow.suggestion), (None, ""))
        self.flow.submit_name("Andris_7")
        self.run_work.finish_all()
        self.assertEqual(len(self.asked("pair/start")), 1)
        self.assertEqual(self.flow.screen, SETTING_UP)

    def test_a_lost_answer_goes_on_with_the_same_pairing(self):
        self.service.errors["create"] = [refused("network", None)]
        self.start()
        self.assertEqual(self.flow.error.code, "SV-AUTH-030")
        self.assertFalse(self.flow.reachable)
        self.flow.submit_name("Andris")
        self.run_work.finish_all()
        self.assertEqual({call[1] for call in self.service.named("create")}, {fakes.PAIR_ID})
        self.assertEqual(len(self.asked("pair/start")), 1)

    def test_a_key_that_comes_after_a_lost_answer_still_opens_connect(self):
        self.service.errors["create"] = [refused("network", None)]
        self.start()
        self.clock.advance(5)       # the pairing's own look
        self.redeemed()
        self.assertEqual(self.flow.screen, SETTING_UP)
        self.clock.advance(2)
        self.assertEqual(self.done, [True])

    def test_a_pairing_that_ran_out_is_replaced_once(self):
        self.service.errors["create"] = [refused("invalid_grant", 400), refused("invalid_grant", 400)]
        self.start()
        self.assertEqual(len(self.asked("pair/start")), 2)
        self.started()
        self.assertEqual(self.flow.error.code, "SV-AUTH-020")
        self.assertFalse(self.flow.busy)
        self.assertEqual(len(self.asked("pair/start")), 2)

    def test_no_account_is_made_when_windows_cant_keep_the_key(self):
        self.side.fail_writes = True
        self.assertFalse(self.flow.submit_name("Andris"))
        self.assertEqual(self.flow.error.code, "SV-AUTH-026")
        self.assertEqual((self.side.requests, self.service.calls), ([], []))

    def held_key(self, reads):
        """A PC whose key can't be opened at start: Connect waits a little, then shows the ways in."""
        self.make_flow(reason="unreadable")
        self.side.credential = saved = Credential(fakes.DEVICE_ID, fakes.DEVICE_KEY,
                                                  fakes.stamp(fakes.TIME + 90 * 86400), ("heartbeat",), "0.5.6")
        self.side.fail_reads = reads
        self.device.start(waits=())
        self.assertEqual((self.flow.screen, self.flow.locked), (EXISTING, True))
        return saved

    def test_a_key_that_opens_again_signs_this_pc_in_by_itself(self):
        saved = self.held_key(reads=3)
        self.flow.start()
        self.run_work.finish_all()
        self.clock.advance(11)
        self.assertEqual((self.flow.screen, self.device.has_key), (EXISTING, False))
        self.clock.advance(5)
        self.assertTrue(self.device.has_key)
        self.clock.advance(2)
        self.assertEqual((self.done, self.side.credential), ([True], saved))
        self.assertEqual([entry[0] for entry in self.side.requests], ["heartbeat"])   # no pairing, no account

    def test_a_new_name_never_replaces_a_key_that_opens_again(self):
        saved = self.held_key(reads=1)
        self.flow.back()
        self.assertTrue(self.flow.submit_name("Andris"))
        self.clock.advance(2)
        self.assertEqual((self.done, self.side.credential, self.service.named("create")), ([True], saved, []))

    def test_the_other_ways_in_use_a_key_that_opens_again_too(self):
        self.held_key(reads=1)
        self.flow.use_other_pc()
        self.assertTrue(self.device.has_key)
        self.assertEqual(self.asked("pair/start"), [])

    def test_the_server_can_refuse(self):
        for word, code in (("too_many_accounts", "SV-AUTH-011"), ("busy", "SV-AUTH-009"),
                           ("rate_limited", "SV-AUTH-003"), ("invalid_request", "SV-AUTH-033")):
            self.make_flow()
            self.service.errors["create"] = refused(word)
            self.start()
            self.assertEqual((self.flow.screen, self.flow.error.code, self.flow.busy), (WELCOME, code, False), word)

    def test_too_many_pairings_says_how_long(self):
        self.flow.submit_name("Andris")
        self.reply("pair/start", 429, {"error": "rate_limited"}, {"retry-after": "240"})
        self.assertEqual(self.flow.error.code, "SV-AUTH-024")
        self.assertIn("4", self.flow.error.text)
        self.assertFalse(self.flow.busy)
        self.flow.submit_name("Andris")   # still waiting it out: said again, nothing sent
        self.assertEqual(self.flow.error.code, "SV-AUTH-024")
        self.assertFalse(self.flow.busy)

    def test_a_hanging_call_ends_after_fifteen_seconds(self):
        self.flow.submit_name("Andris")
        entry = self.side.requests[-1]
        self.assertEqual(entry[0], "pair/start")
        self.reply("pair/start", 200, {"pairingId": fakes.PAIR_ID, "userCode": fakes.CODE,
                                       "expiresAt": fakes.stamp(fakes.TIME + 600), "pollIntervalSec": 5})
        self.assertTrue(self.flow.busy)
        self.clock.advance(signin_flow.WAIT_AT_MOST)
        self.assertEqual((self.flow.busy, self.flow.error.code), (False, "SV-AUTH-030"))

    def test_offline_looks_again_by_itself_and_clears_its_line(self):
        self.service.errors["reach"] = [refused("network", None)]
        self.flow.start()
        self.run_work.finish_all()
        self.assertFalse(self.flow.reachable)
        self.assertEqual(self.flow.seconds_to_retry(), 10)
        self.assertEqual(self.flow.current_code(), "SV-AUTH-030")
        self.clock.advance(10)
        self.run_work.finish_all()
        self.assertTrue(self.flow.reachable)
        self.assertEqual(self.flow.current_code(), "")

    def test_closing_mid_way_leaves_nothing(self):
        self.flow.submit_name("Andris")
        self.flow.close()
        self.assertEqual(self.device.connection.state, ConnectionState.NOT_CONNECTED)
        self.assertEqual(self.clock.timers, [])


class BeforeTheServerTests(FlowFixture, unittest.TestCase):
    """The app is installed before sharever.app has accounts by name: Google still works, nothing just fails."""

    def test_the_first_look_opens_the_google_way(self):
        self.make_flow()
        self.service.ready = False
        self.flow.start()
        self.run_work.finish_all()
        self.assertEqual((self.flow.screen, self.flow.names), (EXISTING, False))
        self.assertFalse(self.flow.back(), "there is no name to pick yet")

    def test_start_pressed_before_the_first_look_answered(self):
        self.make_flow()
        for word, status in (("unauthorized", 401), ("not_found", 404)):
            self.make_flow()
            self.service.errors["create"] = refused(word, status)
            self.flow.submit_name("Uborka")
            self.started()
            self.run_work.finish_all()
            self.assertEqual((self.flow.screen, self.flow.names, self.flow.error, self.flow.busy),
                             (EXISTING, False, None, False))

    def test_a_later_look_finds_them_switched_on(self):
        self.make_flow()
        self.service.ready = False
        self.flow.start()
        self.run_work.finish_all()
        self.service.ready = True
        self.flow.check()
        self.run_work.finish_all()
        self.assertTrue(self.flow.names)
        self.assertTrue(self.flow.back())
        self.assertEqual(self.flow.screen, WELCOME)


class ExistingTests(FlowFixture, unittest.TestCase):
    def setUp(self):
        self.make_flow()
        self.flow.open_existing()

    def test_a_removed_pc_starts_here_with_the_reason(self):
        for reason in signin_flow.BANNERS:
            flow = self.make_flow(reason=reason)
            self.assertEqual((flow.screen, flow.banner), (EXISTING, signin_flow.BANNERS[reason]))
            flow.back()
            self.assertEqual((flow.screen, flow.banner), (WELCOME, None))

    def test_another_pc_lets_this_one_in(self):
        self.flow.use_other_pc()
        self.assertEqual((self.flow.screen, self.flow.code), (OTHER_PC, None))
        self.started()
        self.assertEqual(self.flow.code, fakes.CODE)
        self.clock.advance(5)
        self.redeemed()
        self.clock.advance(2)
        self.assertEqual(self.done, [True])

    def test_an_unused_code_is_renewed_three_times_then_it_stops(self):
        self.flow.use_other_pc()
        self.started(expires=60)
        for turn in range(signin_flow.RENEW_CODES):
            self.clock.advance(61)
            self.assertEqual(self.flow.screen, OTHER_PC, turn)
            self.started(expires=60, code=f"AAAA-BBB{turn + 2}")
            self.assertEqual(self.flow.code, f"AAAA-BBB{turn + 2}")
        self.clock.advance(61)
        self.assertEqual((self.flow.screen, self.flow.error.code), (STOPPED, "SV-AUTH-022"))
        self.assertTrue(self.flow.try_again())
        self.assertEqual(self.flow.screen, OTHER_PC)

    def test_back_ends_the_pairing(self):
        self.flow.use_other_pc()
        self.started()
        self.flow.back()
        self.assertEqual(self.flow.screen, EXISTING)
        self.assertIsNone(self.device.pairing)
        self.assertIsNone(self.flow.code)

    def to_code(self):
        self.flow.open_email()
        self.assertTrue(self.flow.submit_email(f" {ADDRESS} "))
        self.started()
        self.assertEqual(self.flow.screen, CODE)

    def test_the_backup_email_and_its_code(self):
        self.to_code()
        self.assertEqual(self.service.named("enter"), [("enter", fakes.PAIR_ID, ADDRESS)])
        self.assertFalse(self.flow.submit_code("12345"))
        self.assertTrue(self.flow.submit_code("12345678"))
        self.run_work.finish_all()
        self.assertEqual(self.service.named("enter_code"), [("enter_code", fakes.PAIR_ID, "12345678", None)])
        self.assertEqual(self.flow.screen, SETTING_UP)
        self.redeemed()
        self.clock.advance(2)
        self.assertEqual(self.done, [True])

    def test_something_that_isnt_an_address_isnt_sent(self):
        self.flow.open_email()
        self.assertFalse(self.flow.submit_email("me at home"))
        self.assertEqual(self.flow.error.code, "SV-AUTH-007")
        self.assertEqual(self.side.requests, [])

    def test_a_wrong_code_stays_and_a_dead_one_asks_for_a_new_one(self):
        self.to_code()
        self.service.errors["enter_code"] = [refused("wrong_code", 400), refused("code_expired", 400)]
        self.flow.submit_code("11111111")
        self.run_work.finish_all()
        self.assertEqual((self.flow.screen, self.flow.error.code), (CODE, "SV-AUTH-013"))
        self.flow.submit_code("22222222")
        self.run_work.finish_all()
        self.assertEqual(self.flow.error.code, "SV-AUTH-014")
        self.assertEqual(self.flow.seconds_to_resend(), 0, "a new one can be asked for at once")

    def test_a_new_code_waits_a_minute_and_comes_with_a_new_pairing(self):
        self.to_code()
        self.assertFalse(self.flow.resend())
        self.clock.advance(60)
        self.assertTrue(self.flow.resend())
        self.started()
        self.assertEqual(self.flow.note, "A new code is on its way.")
        self.assertEqual(len(self.asked("pair/start")), 2)
        self.assertEqual(len(self.service.named("enter")), 2)

    def test_a_code_left_too_long_says_so(self):
        self.to_code()
        self.clock.advance(601)
        self.assertEqual((self.flow.screen, self.flow.error.code), (CODE, "SV-AUTH-014"))
        self.assertTrue(self.flow.resend())

    def test_a_full_account_lets_one_pc_go(self):
        self.to_code()
        old = AccountPC("a" * 36, "Old laptop")
        self.service.errors["enter_code"] = [refused("limit_reached", devices=(old,))]
        self.flow.submit_code("12345678")
        self.run_work.finish_all()
        self.assertEqual((self.flow.screen, self.flow.pcs), (TEN_PCS, (old,)))
        self.assertTrue(self.flow.remove_and_enter(old.device_id))
        self.run_work.finish_all()
        self.assertEqual(self.service.named("enter_code")[-1], ("enter_code", fakes.PAIR_ID, "12345678", "a" * 36))
        self.assertEqual(self.flow.screen, SETTING_UP)

    def test_google_in_the_browser(self):
        self.assertTrue(self.flow.google_route())
        self.started()
        self.assertEqual(self.flow.screen, BROWSER)
        self.assertEqual(self.opened, [self.flow.approve_url()])
        self.assertTrue(self.opened[0].endswith(f"/link?code={fakes.CODE}"))
        self.clock.advance(5)
        self.reply("pair/redeem", 400, {"error": "invalid_grant"})
        self.assertEqual((self.flow.screen, self.flow.error.code), (STOPPED, "SV-AUTH-023"))
        self.flow.try_again()
        self.started()
        self.assertEqual(len(self.opened), 2)

    def test_a_key_that_doesnt_come_can_be_cancelled(self):
        self.to_code()
        self.flow.submit_code("12345678")
        self.run_work.finish_all()
        self.clock.advance(signin_flow.SLOW_AFTER)
        self.assertTrue(self.flow.slow)
        self.assertTrue(self.flow.back())
        self.assertEqual(self.flow.screen, EXISTING)
        self.assertFalse(self.flow.busy)


class NamelessTests(FlowFixture, unittest.TestCase):
    """An older (Google) account that never chose a name."""

    class Account:
        def __init__(self, handle):
            self.handle, self.saved, self.error = handle, [], None

        def profile(self):
            return {"displayName": "Béla K", "handle": self.handle}

        def set_profile(self, handle=None, display_name=None):
            self.saved.append((handle, display_name))
            if self.error:
                raise self.error

    def enter(self, handle):
        self.account = self.Account(handle)
        self.make_flow(account=self.account)
        self.flow.open_existing()
        self.flow.use_other_pc()
        self.started()
        self.clock.advance(5)
        self.redeemed()
        self.clock.advance(1)
        self.run_work.finish_all()

    def test_an_account_with_a_name_goes_home(self):
        self.enter("bela")
        self.clock.advance(1)
        self.assertEqual(self.done, [True])

    def test_one_without_picks_one_name_for_everything(self):
        self.enter(None)
        self.assertEqual(self.flow.screen, USERNAME)
        self.assertFalse(self.flow.back(), "this PC is signed in already")
        self.account.error = refused("conflict")
        self.flow.submit_username("Béla")
        self.run_work.finish_all()
        self.assertEqual(self.flow.error.code, "SV-AUTH-040")
        self.account.error = None
        self.flow.submit_username("Béla_2")
        self.run_work.finish_all()
        self.assertEqual(self.account.saved[-1], ("bela_2", "Bela_2"))
        self.clock.advance(2)
        self.assertEqual(self.done, [True])
        self.assertEqual(DEVICE_ID, self.device.device_id)


if __name__ == "__main__":
    unittest.main()
