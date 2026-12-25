"""A world's People tab (build13 feedback): who can join, roles, removing someone after a question, and
inviting friends; only the creator changes anything (sharever.app refuses it to everyone else)."""
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect.social import Members, Person
from sharever_connect.views import world_people
from sharever_connect.views.world_people import ALL_IN, READ_ONLY, WorldPeopleTab
from tests.test_world_settings_tab import WORLD, FakeSocial

OWNER = Person("u-1", "Ábel", "abel", "owner")
ADMIN = Person("u-2", "Bea", "bea", "admin")
PLAYER = Person("u-3", "Csaba", "", "player")
FRIEND = Person("u-4", "Dóra", "dora")


class PeopleSocial(FakeSocial):
    def __init__(self, members, friends=(FRIEND,)):
        super().__init__({})
        self.list = members
        self.friends = SimpleNamespace(friends=list(friends))
        self.invited = []

    def members(self, world_id, callback):
        self.calls.append(("worlds/members", {"worldId": world_id}))
        callback(Members("friends", "", "", tuple(self.list)), None)
        return True   # SocialModel's calls say whether they were sent

    def invite(self, world_id, user_ids, callback):
        self.invited.append((world_id, tuple(user_ids)))
        callback(len(user_ids), None)
        return True


class WorldPeopleTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, role="owner", members=(PLAYER, OWNER, ADMIN), friends=(FRIEND,)):
        self.social = PeopleSocial(members, friends)
        self.toasts = []
        tab = WorldPeopleTab(("web", {"worldId": WORLD, "role": role}), self.social, self.social.call,
                             lambda *a: self.toasts.append(a))
        self.addCleanup(tab.close)
        return tab

    def buttons(self, tab):
        return {b.accessibleName(): b for b in tab.findChildren(QPushButton)}

    def test_owner_first_then_admins_and_players(self):
        tab = self.tab()
        self.assertEqual([p.label for p in tab.members], ["Ábel", "Bea", "Csaba"])

    def test_owner_changes_roles_and_removes_after_a_question(self):
        tab = self.tab()
        self.assertNotIn("u-1", tab.row_menus, "nobody removes the owner")
        self.assertNotIn("u-1", tab.manager_toggles)
        tab.manager_toggles["u-3"].click()
        self.assertEqual(self.social.calls[-2], ("worlds/member-role",
                                                 {"worldId": WORLD, "userId": "u-3", "role": "admin"}))
        with mock.patch.object(world_people, "confirm", return_value=False):
            self.remove(tab, "u-2")
        self.assertNotIn("worlds/member-remove", [path for path, _ in self.social.calls], "said no: nothing sent")
        with mock.patch.object(world_people, "confirm", return_value=True):
            self.remove(tab, "u-2")
        self.assertIn(("worlds/member-remove", {"worldId": WORLD, "userId": "u-2"}), self.social.calls)

    def invite(self, tab, name):
        next(action for action in tab.invite_menu.actions() if action.text() == name).trigger()

    def remove(self, tab, user_id):
        next(action for action in tab.row_menus[user_id].actions() if action.text() == "Remove…").trigger()

    def test_a_manager_changes_nothing_here(self):
        """sharever.app takes an invite, a removal and a role from the world's creator only."""
        tab = self.tab(role="admin")
        self.assertFalse(tab.row_menus or tab.manager_toggles or tab.toggles)
        self.assertEqual(tab.status.text(), READ_ONLY)
        self.assertIsNone(tab.inviting)

    def test_loading_that_cannot_be_sent_offers_to_try_again(self):
        social = PeopleSocial((OWNER,))
        social.members = lambda world_id, callback: False   # not linked right now: nothing will answer
        tab = WorldPeopleTab(("web", {"worldId": WORLD, "role": "owner"}), social, social.call, lambda *a: None)
        self.addCleanup(tab.close)
        self.assertNotIn("Loading", tab.status.text(), "never stuck on Loading")
        self.assertFalse(tab.retry.isHidden())

    def test_an_invite_is_sent_once_and_one_that_cannot_go_says_so(self):
        tab = self.tab()
        held = []
        self.social.invite = lambda world_id, users, callback: held.append(callback) or True
        self.invite(tab, "Dóra")
        self.invite(tab, "Dóra")
        self.assertEqual(len(held), 1, "one invite while the first is on its way")
        held[0](1, None)
        self.social.invite = lambda *_a: False
        self.invite(tab, "Dóra")
        self.assertEqual(self.toasts[-1][0], "Dóra wasn’t invited")

    def test_a_reply_after_the_page_was_rebuilt_is_left_alone(self):
        import shiboken6
        social, held = PeopleSocial((OWNER,)), []
        social.members = lambda world_id, callback: held.append(callback) or True
        tab = WorldPeopleTab(("web", {"worldId": WORLD, "role": "owner"}), social, social.call, lambda *a: None)
        shiboken6.delete(tab)
        held[0](Members("friends", "", "", (OWNER,)), None)   # no RuntimeError from a deleted label

    def test_invite_a_friend_not_in_the_world(self):
        tab = self.tab()
        self.invite(tab, "Dóra")
        self.assertEqual(self.social.invited, [(WORLD, ("u-4",))])
        self.assertEqual(self.toasts[-1][0], "Dóra was invited")

    def test_all_friends_in_already(self):
        tab = self.tab(friends=(PLAYER,))
        self.assertEqual([action.text() for action in tab.invite_menu.actions()], [ALL_IN])
        self.assertFalse(tab.invite_menu.actions()[0].isEnabled())

    def test_a_player_sees_the_list_only(self):
        tab = self.tab(role="player")
        self.assertEqual(tab.status.text(), READ_ONLY)
        self.assertIsNone(tab.inviting)
        self.assertFalse([n for n in self.buttons(tab) if n.startswith(("Remove", "Invite"))])
        self.assertFalse(tab.row_menus or tab.manager_toggles)


if __name__ == "__main__":
    unittest.main()
