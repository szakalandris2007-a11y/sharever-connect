"""0.5.3: a crew world's ⋯ menu in the real window: Leave crew… opens the leave right there and leaves that crew, and
Open <crew> shows that crew's card on Friends."""

import os
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QDialog

from sharever_connect.social import Crew, Person
from sharever_connect.social_qt import SocialModel
from sharever_connect.views import common as V, save_first
from sharever_connect.views.world_menu import WorldMenu
from sharever_connect.views.world_page import WorldPage
from tests import test_ui
from tests.test_layout_048 import ROWS
from tests.test_small_windows import Walk

MINE = "c0000000-0000-4000-8000-000000000001"
THEIRS = "c0000000-0000-4000-8000-000000000002"


@unittest.skipUnless(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "offscreen Qt only")
class LeaveCrewInTheWindow(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def start(self):
        from tests.test_friends import ALEX, ME, FakeSocialClient, session
        client = self.client = FakeSocialClient()
        me = Person(ME, "Me", "me", "member")
        alex = Person(ALEX, "Alex", "alex", "owner")
        # two crews of one name: only the world tells which one is meant
        client.crew_list = (Crew(MINE, "Friday crew", "owner", (Person(ME, "Me", "me", "owner"),), ()),
                            Crew(THEIRS, "Friday crew", "member", (alex, me), ((ROWS[0]["worldId"], "Crew Island"),)))
        row = {**ROWS[0], "crewName": "Friday crew", "role": "player"}
        client.answers["worlds/list"] = {"worlds": [row]}
        social = SocialModel(client, session())
        self.addCleanup(social.close)
        window = self.make(test_ui.IDLE, social=social)
        self.enterContext(mock.patch("sharever_connect.platform.system_reduces_motion", return_value=True))
        window.guide.close_guide()
        window.tour.hide()
        window.can_save = False
        window.show()
        self.walk = Walk(self.app, window)
        window.open_view(V.WORLDS)
        for _ in range(40):
            window.friends_feed.tick()
            self.walk.settle(0.05)
            view = window.views[V.WORLDS]
            if social.crews and any(key[0] == "web" for key in view.rows_by_key()):
                break
        view.select(next(key for key in view.rows_by_key() if key[0] == "web"))
        self.walk.settle(0.1)
        return window, social, WorldMenu(window.findChild(WorldPage))

    def test_leave_crew_leaves_the_crew_of_this_world(self):
        window, social, menu = self.start()
        said, left = [], []

        def exec_(dialog):
            said.append((dialog.heading.text(), dialog.detail.text(), dialog.cancel_button.text(),
                         dialog.confirm_button.text()))
            dialog.confirm_button.click()
            return QDialog.DialogCode(dialog.result())

        with mock.patch.object(save_first.LeaveCrewDialog, "exec", exec_), \
                mock.patch.object(window.friends_feed, "leave_crew", lambda crew, *more: left.append(crew.crew_id)):
            menu.run("leave_crew")
            self.walk.settle(0.1)
        self.assertEqual(said, [("Leave Friday crew?", "You’re in this world through Friday crew. Crew Island goes from "
                                 "your list. You can join again with an invite code.", "Stay", "Leave crew")])
        self.assertEqual(left, [THEIRS])

    def test_open_crew_shows_that_card(self):
        window, _social, menu = self.start()
        lit = []
        with mock.patch.object(window, "light_up", lit.append):
            menu.run("crew")
            self.walk.settle(0.2)
        friends = window.views[V.FRIENDS]
        self.assertTrue(friends.isVisible())
        # The page draws its cards again when its refresh answers: the new card is lit then, each card once.
        self.assertTrue(lit and lit[-1] is friends.crew_cards[THEIRS])
        self.assertEqual(len({id(card) for card in lit}), len(lit))
        self.assertTrue(friends.crew_cards[THEIRS].isVisible())


if __name__ == "__main__":
    unittest.main()
