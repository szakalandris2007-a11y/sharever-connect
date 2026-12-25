"""Who can play, after a world was made (build22 had no way to change it): the owner's card on the world's
People tab, its one worlds/privacy call, the question before a world leaves its crew, and the site's refusals in
plain words. The calls go through the real SocialClient to tests/fake_parity_server.py."""

import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLabel

from sharever_connect.social import Crew, Members, Person, SocialClient, SocialError, message
from sharever_connect.social_qt import PARITY_ERRORS
from sharever_connect.views import world_privacy
from sharever_connect.views.world_people import WorldPeopleTab
from sharever_connect.views.world_privacy import (NO_CREWS, OWNER_ONLY, STOP_FIRST, TITLE, TITLE_CREW, WhoCanPlay,
                                                   privacy_body, who_of)
from tests.fake_parity_server import FakeParityServer

CREW = "7a2d4f9e-0000-4000-8000-000000000002"
OTHER = "7a2d4f9e-0000-4000-8000-000000000003"
CREWS = (Crew(CREW, "Night Raiders", "owner"), Crew(OTHER, "<b>Day</b> Shift", "member"))
OWNER = Person("u-1", "Ábel", "abel", "owner")


class Site:
    """The fake site behind SocialModel.call's shape: call(path, body, then, action) -> then(reply, words, code)."""

    def __init__(self, privacy="invite", crew=None, **options):
        self.server = FakeParityServer(crews={CREW: "Night Raiders", OTHER: "Day Shift"}, **options)
        self.client = SocialClient("https://sharever.app", lambda: "device-token", self.server)
        body = {"name": "Rex", "mapId": "TheIsland", "privacy": privacy}
        if crew:
            body["crewId"] = crew
        self.world_id = self.client.parity("worlds/create", body)["worldId"]
        self.server.requests.clear()
        self.linked = True

    @property
    def world(self):
        return self.server.worlds[self.world_id]

    def summary(self):
        return next(w for w in self.client.parity("worlds/list")["worlds"] if w["worldId"] == self.world_id)

    def call(self, path, body, then, action):
        if not self.linked:
            return False
        try:
            then(self.client.parity(path, body), None, None)
        except SocialError as error:
            then(None, message(error, action, PARITY_ERRORS), error.code)
        return True


class WhoCanPlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def card(self, site, crews=CREWS):
        self.site, self.toasts, self.changes = site, [], []
        card = WhoCanPlay(("web", site.summary()), site.call, lambda *a: self.toasts.append(a), lambda: crews,
                          lambda: self.changes.append(1))
        card.frame.resize(700, 500)
        card.frame.show()
        self.addCleanup(card.frame.close)
        return card

    def sent(self):
        return [body for path, body in self.site.server.requests if path == "worlds/privacy"]

    def chosen(self, card):
        return next(key for key, tab in card.rows.items() if tab.isChecked())

    def test_three_choices_and_the_state_now(self):
        card = self.card(Site("invite"))
        self.assertEqual([row.text() for row in card.rows.values()], ["Only me", "Invited friends", "My crew"])
        self.assertEqual((self.chosen(card), card.now_words()), ("friends", "You and the friends you invite can play."))
        self.assertTrue(card.crew_pick.isHidden() and card.note.isHidden())
        for control in [card.crew_pick, *card.rows.values()]:
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
        crew = self.card(Site("crew", CREW))
        self.assertEqual((self.chosen(crew), crew.now_words()),
                         ("crew", "Everyone in Night Raiders can play and start it."))
        self.assertEqual(crew.crew_pick.currentData(), CREW)
        self.assertEqual((crew.title.text(), card.title.text()), (TITLE_CREW, TITLE), "only a crew may start it")
        self.assertEqual(self.card(Site("private")).now_words(), "Only you can play.")

    def test_only_me_and_friends_count_at_once_and_send_no_crew(self):
        card = self.card(Site("invite"))
        card.rows["friends"].click()
        self.assertEqual(self.sent(), [], "that is what it is already")
        card.rows["solo"].click()
        self.assertEqual(self.sent(), [{"worldId": self.site.world_id, "privacy": "private"}])
        self.assertEqual((self.site.world["privacy"], self.site.world["crewId"]), ("private", None))
        self.assertEqual(self.toasts[-1][:3], ("Who can play changed", "Only you can play.", "success"))
        self.assertEqual((self.changes, self.chosen(card)), ([1], "solo"))
        card.rows["friends"].click()
        self.assertEqual(self.sent()[-1], {"worldId": self.site.world_id, "privacy": "invite"})

    def test_one_of_several_crews_is_picked_before_anything_changes(self):
        card = self.card(Site("private"))
        card.rows["crew"].click()
        self.assertFalse(card.crew_pick.isHidden())
        self.assertEqual((self.sent(), card.crew_pick.currentIndex(), self.chosen(card)), ([], -1, "crew"))
        self.assertEqual([card.crew_pick.itemText(n) for n in range(card.crew_pick.count())],
                         ["Night Raiders", "<b>Day</b> Shift"])   # a crew's name as written, never markup
        self.choose(card, 1)
        self.assertEqual(self.sent(), [{"worldId": self.site.world_id, "privacy": "crew", "crewId": OTHER}])
        self.assertEqual(self.site.world["crewId"], OTHER)
        self.assertEqual(self.toasts[-1][1], "Everyone in <b>Day</b> Shift can play and start it.")

    @staticmethod
    def choose(card, index):
        card.crew_pick.setCurrentIndex(index)
        card.crew_pick.activated.emit(index)

    def test_the_only_crew_counts_at_once(self):
        card = self.card(Site("invite"), crews=CREWS[:1])
        with mock.patch.object(world_privacy, "confirm", return_value=True) as asked:
            card.rows["crew"].click()
        self.assertEqual(asked.call_count, 0, "into a crew from none: no question")
        self.assertEqual(self.sent(), [{"worldId": self.site.world_id, "privacy": "crew", "crewId": CREW}])
        self.assertTrue(card.crew_pick.isHidden())

    def test_no_crew_yet_says_so_and_sends_nothing(self):
        card = self.card(Site("private"), crews=())
        card.rows["crew"].click()
        self.assertFalse(card.note.isHidden())
        self.assertIn(NO_CREWS, [w.text() for w in card.note.findChildren(QLabel)])
        self.assertEqual((self.sent(), self.chosen(card)), ([], "solo"))

    def test_leaving_a_crew_asks_first(self):
        card = self.card(Site("crew", CREW))
        with mock.patch.object(world_privacy, "confirm", return_value=False) as asked:
            card.rows["solo"].click()
        self.assertEqual((self.sent(), self.chosen(card)), ([], "crew"))
        self.assertIn("Night Raiders", asked.call_args.args[1])
        self.assertEqual(self.site.world["crewId"], CREW)
        with mock.patch.object(world_privacy, "confirm", return_value=True):
            card.rows["solo"].click()
        self.assertEqual(self.sent(), [{"worldId": self.site.world_id, "privacy": "private"}])
        other = self.card(Site("crew", CREW))
        with mock.patch.object(world_privacy, "confirm", return_value=True) as asked:
            self.choose(other, 1)
        self.assertEqual(asked.call_count, 1)
        self.assertEqual(self.sent()[-1]["crewId"], OTHER)

    def test_a_running_world_waits_for_a_stop(self):
        site = Site("invite")
        site.server.running.add(site.world_id)
        card = self.card(site)
        card.rows["solo"].click()
        self.assertEqual(site.world["privacy"], "invite")
        self.assertEqual(self.toasts[-1][:3], ("Who can play didn’t change", STOP_FIRST, "error"))
        self.assertEqual(STOP_FIRST, "Stop the world to change who can play.")
        self.assertIn(STOP_FIRST, [w.text() for w in card.note.findChildren(QLabel)])
        self.assertFalse(card.note.isHidden())
        self.assertEqual(self.chosen(card), "friends", "back to what the world is")
        self.assertFalse(any(row.isEnabled() for row in card.rows.values()))
        card.change("solo")
        self.assertEqual((len(self.sent()), self.changes), (1, []))

    def test_someone_else_and_a_lost_link_get_plain_words(self):
        card = self.card(Site("invite", owner=False))
        card.rows["solo"].click()
        self.assertEqual(self.toasts[-1][:3], ("Who can play didn’t change", OWNER_ONLY, "error"))
        self.assertTrue(card.rows["solo"].isEnabled())
        self.site.linked = False
        card.rows["solo"].click()
        self.assertIn("isn’t connected", self.toasts[-1][1])
        self.assertEqual((self.chosen(card), card.saving), ("friends", False))

    def test_the_body_and_the_reading_of_a_worlds_privacy(self):
        self.assertEqual(privacy_body("w", "crew", CREW), {"worldId": "w", "privacy": "crew", "crewId": CREW})
        self.assertEqual(privacy_body("w", "friends", CREW), {"worldId": "w", "privacy": "invite"})
        self.assertEqual(privacy_body("w", "solo"), {"worldId": "w", "privacy": "private"})
        self.assertEqual([who_of(*pair) for pair in (("private", ""), ("invite", ""), ("friends", None),
                                                     ("crew", CREW), ("invite", CREW), ("crew", ""),
                                                     ("crew", None))],
                         ["solo", "friends", "friends", "crew", "crew", "solo", "solo"])   # a deleted crew's world


class PeopleTabTests(unittest.TestCase):
    """The card sits on the world's People tab, for the owner only."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, role, world=None, members=Members("invite", "", "", (OWNER,))):
        site = Site("invite")
        loads = []

        def read(world_id, callback):
            loads.append(world_id)
            callback(members, None)
            return True

        social = SimpleNamespace(members=read, crews=CREWS, friends=SimpleNamespace(friends=[]))
        self.reloads = []
        summary = {**site.summary(), "role": role} if world is None else {**world, "worldId": site.world_id, "role": role}
        tab = WorldPeopleTab(("web", summary), social, site.call, lambda *a: None,
                             changed=lambda: self.reloads.append(1))
        self.addCleanup(tab.close)
        return tab, site, loads

    def test_the_owner_changes_it_and_the_lists_are_read_again(self):
        tab, site, loads = self.tab("owner")
        self.assertIsNotNone(tab.who)
        tab.resize(900, 700)
        tab.show()
        QApplication.processEvents()
        self.assertLess(tab.who.frame.mapTo(tab, QPoint(0, 0)).y(), tab.list_frame.mapTo(tab, QPoint(0, 0)).y())
        tab.who.rows["solo"].click()
        self.assertEqual(site.world["privacy"], "private")
        self.assertEqual((self.reloads, len(loads)), ([1], 2))

    def test_admins_and_players_never_see_it(self):
        for role in ("admin", "player"):
            tab, _site, _loads = self.tab(role)
            self.assertIsNone(tab.who)
            names = [b.accessibleName() for b in tab.findChildren(QAbstractButton)]
            self.assertNotIn("Only me", names)
            self.assertEqual(tab.findChildren(QComboBox), [])

    def test_nothing_is_shown_until_the_site_says_what_the_world_is(self):
        tab, _site, _loads = self.tab("owner", world={}, members=Members("", "", "", (OWNER,)))
        self.assertIsNone(tab.who)
        tab, _site, _loads = self.tab("owner", world={}, members=Members("crew", CREW, "Night Raiders", (OWNER,)))
        self.assertEqual(tab.who.now_words(), "Everyone in Night Raiders can play and start it.")


if __name__ == "__main__":
    unittest.main()
