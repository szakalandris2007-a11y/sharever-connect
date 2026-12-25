"""0.5.0 security: "New PC linked" (the main defence against a pairing code handed to someone else) and "<name>
joined <crew>" for crews you own. What this PC has seen is kept per account in Connect's state folder; the first
look on an account only remembers, and this PC itself is never news. Local fakes only."""

import json
import shutil
import tempfile
import time
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from sharever_connect import seen_store
from sharever_connect.account_calls import AccountPC
from sharever_connect.account_settings import AccountSettings
from sharever_connect.seen_store import SeenStore, account_key, crew_joins, new_pcs
from sharever_connect.social import Crew, Person
from sharever_connect.social_qt import SocialModel
from sharever_connect.views.common import FRIENDS, SETTINGS
from tests import test_friends as friends
from tests.test_account_settings import Account, Device, Now
from tests.signin_fakes import FakeService

APP = QApplication.instance() or QApplication([])
THIS = AccountPC("this-pc", "Gaming-PC", True, None, True, "0.5.0")
LAPTOP = AccountPC("laptop", "Laptop", False, None, False, "0.5.0")
STRANGER = AccountPC("stranger", "DESKTOP-X1", False, "2026-12-22T13:32:00+00:00", True, "0.5.0")
ME, ALEX, BEA, CARL = (str(uuid.UUID(int=n)) for n in range(1, 5))
CREW, OTHER = str(uuid.UUID(int=60)), str(uuid.UUID(int=61))


def crew(members, crew_id=CREW, role="owner", name="Friday crew"):
    return Crew(crew_id, name, role, (Person(ME, "Me", "me", "owner"),) + tuple(
        Person(user, label, label.lower(), "member") for user, label in members))


class Temp(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)


class Store(Temp):
    def test_kept_per_account_and_never_the_raw_device_id(self):
        store = SeenStore(self.root / "seen-pcs.json")
        one, two = account_key("device-one"), account_key("device-two")
        self.assertIsNone(store.load(one), "never stored: the first look")
        store.save(one, ["a", "b"])
        store.save(two, ["c"])
        self.assertEqual((store.load(one), store.load(two)), (["a", "b"], ["c"]))
        text = (self.root / "seen-pcs.json").read_text(encoding="utf-8")
        self.assertNotIn("device-one", text)
        self.assertIsNone(account_key(None))
        self.assertIsNone(account_key(""))

    def test_only_the_newest_accounts_are_kept_and_a_broken_file_is_a_first_look(self):
        store = SeenStore(self.root / "seen.json")
        for n in range(seen_store.ACCOUNTS_KEPT + 2):
            store.save(account_key(f"d{n}"), [str(n)])
        self.assertIsNone(store.load(account_key("d0")))
        self.assertEqual(store.load(account_key(f"d{seen_store.ACCOUNTS_KEPT + 1}")),
                         [str(seen_store.ACCOUNTS_KEPT + 1)])
        (self.root / "seen.json").write_text("{not json", encoding="utf-8")
        self.assertIsNone(store.load(account_key("d9")))
        self.assertIsNone(SeenStore(None).load(account_key("x")))


class Rules(unittest.TestCase):
    def test_pcs_the_first_look_this_pc_and_a_new_one(self):
        self.assertEqual(new_pcs(None, (THIS, LAPTOP))[0], [], "the first look only remembers")
        fresh, ids = new_pcs(["this-pc", "laptop"], (THIS, LAPTOP, STRANGER))
        self.assertEqual(fresh, [STRANGER])
        self.assertEqual(ids, ["laptop", "stranger", "this-pc"])
        other_this = AccountPC("new-this", "Gaming-PC", True)
        self.assertEqual(new_pcs(["laptop"], (other_this, LAPTOP))[0], [], "this PC is never news")
        self.assertEqual(new_pcs(["laptop"], (AccountPC("me2", "X"), LAPTOP), this_device="ME2")[0], [])
        self.assertEqual(new_pcs("garbage", (STRANGER,))[0], [], "an odd store is a first look")

    def test_crews_only_owned_the_owner_never_and_a_new_crew_is_a_baseline(self):
        self.assertEqual(crew_joins(None, [crew([(ALEX, "Alex")])])[0], [])
        _, state = crew_joins(None, [crew([(ALEX, "Alex")])])
        joins, state = crew_joins(state, [crew([(ALEX, "Alex"), (BEA, "Bea")]), crew([(CARL, "Carl")], OTHER)])
        self.assertEqual([(c.name, m.label) for c, m in joins], [("Friday crew", "Bea")], "a new crew: a baseline")
        joins, _ = crew_joins(state, [crew([(ALEX, "Alex"), (BEA, "Bea"), (CARL, "Carl")], role="member")])
        self.assertEqual(joins, [], "only crews you own")
        self.assertNotIn(CREW, crew_joins(None, [crew([], role="member")])[1])

    def test_leaving_and_coming_back_counts_only_when_a_read_saw_them_gone(self):
        _, state = crew_joins(None, [crew([(ALEX, "Alex")])])
        joins, state = crew_joins(state, [crew([(ALEX, "Alex")])])
        self.assertEqual(joins, [])
        joins, state = crew_joins(state, [crew([])])              # gone in this read
        self.assertEqual(joins, [])
        joins, state = crew_joins(state, [crew([(ALEX, "Alex")])])
        self.assertEqual([m.label for _c, m in joins], ["Alex"], "back: news again")
        joins, state = crew_joins(state, [crew([(ALEX, "Alex")])])
        self.assertEqual(joins, [])


class NewPcNotice(Temp):
    def settings(self, device_id, account, toasts):
        store = SeenStore(self.root / "seen-pcs.json")
        key = account_key(device_id)
        settings = AccountSettings(FakeService(), account, Device(), Now(),
                                   known_pcs=lambda: (set(store.load(key)) if store.load(key) is not None else None),
                                   remember_pcs=lambda ids: store.save(key, sorted(ids)),
                                   toast=lambda words, pc: toasts.append((words, pc)))
        settings.clock = lambda: datetime(2026, 12, 22, 9, 5)
        return settings

    def test_a_new_pc_says_so_once_per_account_and_survives_a_restart(self):
        account, toasts = Account(pcs=(THIS, LAPTOP)), []
        self.settings("this-pc", account, toasts).load()
        self.assertEqual(toasts, [], "the first run is a baseline")
        account.list.append(STRANGER)
        restarted = self.settings("this-pc", account, toasts)   # a new run reads the same file
        restarted.load()
        self.assertEqual(len(toasts), 1)
        words, pc = toasts[0]
        self.assertTrue(words.startswith("New PC linked: DESKTOP-X1, 22\u00a0Dec "))
        self.assertTrue(words.endswith(". Not you? Remove it"))
        self.assertIs(pc, STRANGER)
        restarted.load()
        self.settings("this-pc", account, toasts).load()
        self.assertEqual(len(toasts), 1, "said once")
        other_account = Account(pcs=(AccountPC("other-this", "Gaming-PC", True), STRANGER))
        self.settings("other-this", other_account, toasts).load()
        self.assertEqual(len(toasts), 1, "another account starts with its own baseline")

    def test_a_pc_without_a_time_uses_this_pcs_clock(self):
        account, toasts = Account(pcs=(THIS,)), []
        self.settings("this-pc", account, toasts).load()
        account.list.append(LAPTOP)
        self.settings("this-pc", account, toasts).load()
        # 22 Dec (shot 17): "22 / Dec" broke at a wrap: the day and month are held together
        self.assertEqual(toasts[0][0], "New PC linked: Laptop, 22\u00a0Dec 09:05. Not you? Remove it")

    def test_the_link_time_wins_over_last_seen_and_a_bad_one_falls_back(self):
        from datetime import datetime as real
        settings = self.settings("this-pc", Account(pcs=(THIS,)), [])
        linked = AccountPC("x", "X", False, "2026-12-22T13:32:00+00:00", True, "", "2026-12-20T08:15:00+00:00")
        expected = real.fromtimestamp(real(2026, 12, 20, 8, 15, tzinfo=__import__("datetime").timezone.utc).timestamp())
        self.assertEqual(settings.when_linked(linked), f"{expected.day}\u00a0{expected.strftime('%b')} "
                                                       f"{expected.strftime('%H:%M')}")
        broken = AccountPC("x", "X", False, "2026-12-22T13:32:00+00:00", True, "", "not a time")
        seen = real.fromtimestamp(real(2026, 12, 22, 13, 32, tzinfo=__import__("datetime").timezone.utc).timestamp())
        self.assertEqual(settings.when_linked(broken), f"{seen.day}\u00a0{seen.strftime('%b')} "
                                                       f"{seen.strftime('%H:%M')}")

    def test_linked_at_is_read_from_devices_list_and_kept_short(self):
        pc = AccountPC.read({"deviceId": "AB", "name": "X", "linkedAt": "2026-12-20T08:15:00Z"})
        self.assertEqual(pc.linked, "2026-12-20T08:15:00Z")
        self.assertEqual(AccountPC.read({"deviceId": "AB", "name": "X", "linkedAt": None}).linked, "")
        self.assertEqual(AccountPC.read({"deviceId": "AB", "name": "X", "linkedAt": 5}).linked, "")
        self.assertEqual(len(AccountPC.read({"deviceId": "AB", "name": "X", "linkedAt": "9" * 500}).linked), 40)

    def test_a_devices_list_with_linked_at_shows_the_link_time_not_last_seen(self):
        """The 22 Dec release (2.13): devices/list carries linkedAt. Through the real client and its reply
        check, the notice shows when the PC was linked, never when it was last seen."""
        from datetime import timezone
        from sharever_connect.account_calls import AccountCalls
        from tests.test_social import client

        def device(device_id, name, this, seen, linked=None):
            item = {"deviceId": device_id, "name": name, "isThisDevice": this, "lastSeenAt": seen, "online": True,
                    "agentVersion": "0.5.0", "revoked": False}
            if linked is not None:
                item["linkedAt"] = linked
            return item

        mine = device("11111111-1111-4111-8111-111111111111", "Gaming-PC", True, "2026-12-22T13:00:00+00:00")
        social, _opener = client({"account/profile": {"displayName": "A", "handle": "a"},
                                  "devices/list": {"devices": [mine]}})
        account, toasts = AccountCalls(lambda: social), []
        self.settings(mine["deviceId"], account, toasts).load()
        self.assertEqual(toasts, [], "the first look only remembers")
        stranger = device("22222222-2222-4222-8222-222222222222", "DESKTOP-X1", False,
                          "2026-12-22T13:32:00+00:00", "2026-12-20T08:15:00+00:00")
        _opener.replies["devices/list"] = {"devices": [mine, stranger]}
        self.settings(mine["deviceId"], account, toasts).load()
        self.assertEqual(len(toasts), 1)
        linked = datetime(2026, 12, 20, 8, 15, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
        seen = datetime(2026, 12, 22, 13, 32, tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
        words, pc = toasts[0]
        self.assertEqual(pc.linked, "2026-12-20T08:15:00+00:00")
        self.assertEqual(words, f"New PC linked: DESKTOP-X1, {linked.day}\u00a0{linked.strftime('%b')} "
                                f"{linked.strftime('%H:%M')}. Not you? Remove it")
        self.assertNotIn(f"{seen.day}\u00a0{seen.strftime('%b')} {seen.strftime('%H:%M')}", words)


class ShortDatesHoldTogether(unittest.TestCase):
    """22 Dec (shot 17): a notice wrapped between "22" and "Dec". Every short date the notices use holds its day
    and month together with a no-break space."""

    def test_day_and_month_never_part(self):
        from datetime import datetime, timezone

        from sharever_connect import host_updates_qt, mods_ai, words
        self.assertEqual(words.short_day(datetime(2026, 12, 22, 14, 32)), "22\u00a0Dec")
        self.assertEqual(host_updates_qt.day_text(datetime(2026, 12, 19, 12).timestamp()), "19\u00a0Dec")
        now = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
        self.assertEqual(mods_ai.ago("2026-12-19T12:00:00Z", now), "on 19\u00a0Dec")


class NoticeWiring(unittest.TestCase):
    def test_remove_opens_that_pcs_own_remove_with_its_confirm(self):
        from sharever_connect.window import MainWindow
        notes, opened, asked = [], [], []
        dialog = SimpleNamespace(ask_remove=asked.append)
        rows = SimpleNamespace(manage_pcs=lambda: dialog)
        host = SimpleNamespace(ctx=SimpleNamespace(notifier=SimpleNamespace(emit=notes.append)),
                               views={SETTINGS: SimpleNamespace(account_rows=rows)}, open_view=opened.append)
        MainWindow.new_pc_toast(host, "New PC linked: DESKTOP-X1, 22 Dec 14:32. Not you? Remove it", STRANGER)
        note = notes[0]
        self.assertEqual((note.body, note.action, note.tone, note.page), (
            "New PC linked: DESKTOP-X1, 22 Dec 14:32. Not you? Remove it", "Remove", "warning", SETTINGS))
        self.assertTrue(note.feedback, "shown even with notifications off")
        note.run()
        self.assertEqual((opened, asked), ([SETTINGS], [STRANGER]))
        MainWindow.crew_joined(host, [("Friday crew", "<b>Bea</b>")])
        self.assertEqual((notes[-1].body, notes[-1].page), ("<b>Bea</b> joined Friday crew.", FRIENDS))


class CrewNoticeFromTheRoster(Temp, friends.Case):
    def model(self, client):
        session = friends.session()
        session.device_id = "this-pc"
        social = SocialModel(client, session, attempts=self.root / "claims.json")
        self.addCleanup(social.close)
        self.social, self.feed = social, SimpleNamespace(reading=False)
        return social

    def read(self, social):
        heard = []
        social.crew_joined.connect(heard.append)
        social.refresh(force=True)
        self.settle(idle=False)
        social.crew_joined.disconnect(heard.append)
        return heard

    def test_a_new_member_of_your_crew_is_announced_after_the_first_read(self):
        client = friends.FakeSocialClient()
        social = self.model(client)
        self.assertEqual(self.read(social), [], "the first read only remembers")
        client.crew_list = (crew([(friends.ALEX, "Alex"), (BEA, "Bea")], friends.CREW),)
        self.assertEqual(self.read(social), [[("Friday crew", "Bea")]])
        self.assertEqual(self.read(social), [])
        stored = json.loads((self.root / "seen-crews.json").read_text(encoding="utf-8"))
        self.assertNotIn("this-pc", json.dumps(stored))

    def test_no_device_id_no_store_no_notice(self):
        client = friends.FakeSocialClient()
        social = SocialModel(client, friends.session(), attempts=self.root / "claims.json")
        self.addCleanup(social.close)
        self.social, self.feed = social, SimpleNamespace(reading=False)
        self.read(social)
        client.crew_list = (crew([(BEA, "Bea")], friends.CREW),)
        self.assertEqual(self.read(social), [])
        self.assertFalse((self.root / "seen-crews.json").exists())


if __name__ == "__main__":
    unittest.main()
