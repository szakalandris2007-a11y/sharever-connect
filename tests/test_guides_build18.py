"""build18 feedback on Help's guides (the owner): "Invite your friends says to invite from the world's People part;
my world is a crew world, and there's nobody there for me" and "the last step of Start your first world doesn't
make clear: click your world and press Start".

Invite your friends goes the way this PC's worlds really take invites: an account world's People tab, a crew's
invite code on Friends → Crews, or New world when the only world lives on this PC (no call puts a world of this
PC in the account); with no friends yet, Add friend comes first. Start your first world ends with "Click your
world" (its card on Worlds) and "Press Start" (the world page's Start). Each step lights a control that is there.
"""
import time
import unittest
import uuid

from sharever_connect.social import Crew, Friends, Person
from sharever_connect.social_qt import SocialModel
from sharever_connect.views import guides as g
from sharever_connect.views.common import FRIENDS, HELP, HOSTING, NEW_WORLD, WORLDS
from tests import test_ui
from tests.test_friends import ALEX, CREW, FakeSocialClient, ME, session

ACCOUNT = str(uuid.UUID(int=50))
CREW_WORLD = str(uuid.UUID(int=53))


def account_world(**more):
    world = {"worldId": ACCOUNT, "name": "Valley", "role": "owner", "privacy": "invite", "mapId": "TheIsland",
             "status": "stopped"}
    world.update(more)
    return world


def crew_world():
    return {"worldId": CREW_WORLD, "name": "Crew Island", "role": "owner", "privacy": "crew", "crewId": CREW,
            "crewName": "Friday crew", "mapId": "TheIsland", "status": "stopped"}


class Build18Window:
    """A window with a fake sharever.app: the account's worlds, friends and crews as given."""

    def build(self, web=(), friends=True, crews=None, local=test_ui.WORLD_LIST, crew_role="owner"):
        fake = FakeSocialClient()
        if not friends:
            fake.state = Friends()
        if crews is not None:
            fake.crew_list = crews
        elif crew_role != "owner":
            fake.crew_list = (Crew(CREW, "Friday crew", crew_role, (Person(ALEX, "Alex", "alex", "owner"),
                                                                    Person(ME, "Me", "me", "member")),
                                   ((CREW_WORLD, "Crew Island"),)),)
        fake.answers["worlds/list"] = {"worlds": [dict(w) for w in web]}
        fake.member_lists = {ACCOUNT: (ME,)}
        self.fake = fake
        social = SocialModel(fake, session())
        self.addCleanup(social.close)
        window = self.make(test_ui.IDLE, social=social, worlds=local)
        window.resize(1360, 900)
        window.ctx.toast = lambda *args, **kwargs: None
        window.tour.close_tour()
        if getattr(window, "guide", None) is not None:
            window.guide.close_guide()
        social.refresh(force=True)
        self.settle(lambda: social.loaded)
        web_list = window.views[WORLDS].web
        web_list.load()
        self.settle(lambda: not web_list.loading)
        window.open_view(HELP)
        self.settle(lambda: False, 0.3)
        return window

    def settle(self, until, longest=5.0):
        from PySide6.QtTest import QTest
        end = time.monotonic() + longest
        while time.monotonic() < end:
            self.app.processEvents()
            if until():
                break
            QTest.qWait(10)
        self.app.processEvents()

    def guide(self, window, key):
        return next(x for x in g.guides(window.ctx, window.ui) if x.key == key)

    def show(self, window, index):
        tour = window.tour
        tour.go_to(index)
        self.settle(lambda: False, 0.15)
        tour.glide.stop()
        tour._moved(tour.goal())
        return tour

    def lit(self, window, index):
        """The step's control: there, on screen, and lit."""
        tour = self.show(window, index)
        step = tour.step
        widget = g.find(window, step.key)
        self.assertIsNotNone(widget, step.title)
        self.assertTrue(widget.isVisible(), step.title)
        self.assertFalse(tour.light.isEmpty(), step.title)
        return widget

    def click_light(self, window):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        tour = window.tour
        QTest.mouseClick(tour, Qt.MouseButton.LeftButton, pos=tour.light.center().toPoint())
        self.settle(lambda: False, 0.3)

    def walk(self, window, key):
        guide = self.guide(window, key)
        window.tour.open_walk(guide.title, guide.walk, g.find)
        self.addCleanup(lambda: window.tour.isVisible() and window.tour.close_tour())
        return guide


class InviteTests(Build18Window, test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_an_account_world_invites_from_its_people_tab(self):
        window = self.build(web=[account_world()])
        self.assertEqual(g.invite_route(window.ctx).kind, "account")
        guide = self.walk(window, "invite")
        self.assertEqual([s.title for s in guide.walk], ["Friends", "Add a friend", "Open Valley", "Invite them"])
        self.assertEqual(guide.tag, "Guide · 2 of 4 steps left")
        card = self.lit(window, 2)
        self.assertEqual(card.objectName(), "worldCard")
        self.assertEqual(window.stack.currentIndex(), WORLDS)
        self.click_light(window)   # the card: the world's page opens on People
        page = window.views[HOSTING]
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        self.assertEqual(page.tab, "people")
        self.assertEqual(window.tour.index, 3, "opening the People tab checks the step off")
        self.settle(lambda: getattr(g.find(window, "guide-invite"), "text", lambda: "")() == "Invite friends")
        invite = self.lit(window, 3)
        self.assertEqual(invite.text(), "Invite friends")
        self.assertTrue(page.people_tab.isAncestorOf(invite))

    def test_a_crew_world_invites_with_the_crews_code(self):
        window = self.build(web=[crew_world()])
        route = g.invite_route(window.ctx)
        self.assertEqual((route.kind, route.crew.name), ("crew", "Friday crew"))
        guide = self.walk(window, "invite")
        self.assertEqual([s.title for s in guide.walk][2:], ["Open your crew", "Copy the invite code"])
        self.assertNotIn("People", " ".join(s.text for s in guide.walk))
        row = self.lit(window, 2)
        self.assertTrue(row.accessibleName().startswith("Friday crew"), row.accessibleName())
        self.click_light(window)
        self.assertEqual(window.views[FRIENDS].tab, "crews")
        self.assertEqual(window.tour.index, 3)
        copy = self.lit(window, 3)
        self.assertEqual(copy.text(), "Copy invite code")
        self.assertIn("Everyone in Friday crew can join Crew Island", guide.walk[3].text)

    def test_a_crew_member_is_told_who_has_the_code(self):
        window = self.build(web=[dict(crew_world(), role="player")], crew_role="member")
        guide = self.walk(window, "invite")
        self.assertEqual(guide.walk[3].title, "Ask for the invite code")
        self.assertIn("Only Alex can invite", guide.walk[3].text)
        self.lit(window, 2)
        self.click_light(window)
        header = self.lit(window, 3)
        self.assertTrue(header.accessibleName().startswith("Friday crew"))

    def test_a_world_on_this_pc_only_points_to_new_world(self):
        window = self.build(web=[], crews=())
        route = g.invite_route(window.ctx)
        self.assertEqual((route.kind, route.world), ("local", "Island Crew"))
        guide = self.walk(window, "invite")
        self.assertEqual([s.title for s in guide.walk], ["Friends", "Add a friend", "Make a world to share"])
        self.assertIn("Island Crew is only on this PC", guide.walk[2].text)
        self.assertNotIn("People tab", " ".join(s.text for s in guide.walk))
        self.assertEqual(guide.caption, "Island Crew lives only on this PC. Make a world friends can join.")
        button = self.lit(window, 2)
        self.assertEqual(button.text(), "New world")

    def test_no_friends_yet_adds_one_first(self):
        window = self.build(web=[account_world()], friends=False)
        guide = self.walk(window, "invite")
        self.assertEqual(guide.tag, "Guide · 3 of 4 steps left")
        self.assertEqual(guide.caption, "Add a friend by their name, then invite them.")
        self.assertEqual(window.tour.index, 0)
        add = self.lit(window, 1)
        self.assertEqual(add.text(), "Add friend")
        for index in range(len(guide.walk)):
            self.lit(window, index)


class StartWorldTests(Build18Window, test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_click_your_world_then_press_start(self):
        window = self.build(web=[], crews=())
        guide = self.walk(window, "world")
        self.assertEqual([s.title for s in guide.walk], ["Worlds", "Make a world", "Click your world", "Press Start"])
        self.assertEqual(guide.tag, "Guide · 2 of 4 steps left")
        card = self.lit(window, 2)
        self.assertEqual(card.objectName(), "worldCard")
        self.assertIn("Click Island Crew", window.tour.text.text())
        self.click_light(window)
        page = window.views[HOSTING]
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        self.assertEqual(page.source()[1].title, "Island Crew")
        self.assertEqual(window.tour.index, 3, "the world's page open: Press Start lights up")
        start = self.lit(window, 3)
        self.assertIs(start, page.main)
        self.assertEqual(start.text(), "Start and join")
        self.assertEqual(window.tour.next.text(), "Done")
        window.tour.next.click()   # Done closes, as before
        self.assertFalse(window.tour.isVisible())

    def test_press_start_from_worlds_still_lights_your_world(self):
        window = self.build(web=[], crews=())
        self.walk(window, "world")
        self.lit(window, 2)
        spot = self.lit(window, 3)   # Next without clicking: the card, which opens the page
        self.assertEqual(spot.objectName(), "worldCard")
        self.click_light(window)
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        self.assertIs(self.lit(window, 3), window.views[HOSTING].main)

    def test_no_world_yet_stays_on_make_a_world(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        window = self.build(web=[], crews=(), local=())
        guide = self.walk(window, "world")
        self.assertEqual(guide.tag, "Guide · 3 of 4 steps left")
        tour = window.tour
        self.lit(window, 1)
        self.assertFalse(tour.next.isEnabled())
        tour.go_next()
        QTest.keyClick(tour, Qt.Key.Key_Return)
        self.assertEqual(tour.index, 1, "no world: the guide stays on Make a world")
        self.assertTrue(tour.close_button.isVisibleTo(tour))
        # New world through the light: the page is the player's, the card waits in a corner
        self.click_light(window)
        self.assertEqual(window.stack.currentIndex(), NEW_WORLD)
        tour._check_walk()
        self.assertTrue(tour.isVisible())
        self.assertTrue(tour.away)
        self.assertFalse(tour.mask().isEmpty())
        self.assertFalse(tour.mask().contains(tour.rect().center()), "the page under it takes clicks")
        self.assertTrue(tour.mask().contains(tour.card.geometry().center()))


class LocalPeopleTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_a_world_on_this_pc_only_offers_new_world(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from sharever_connect.views import world_people
        holder = QWidget()
        layout = QVBoxLayout(holder)
        pressed = []
        frame = world_people.local_people(layout, lambda: pressed.append(True))
        holder.show()
        self.addCleanup(holder.deleteLater)
        self.assertIn("nobody can be invited", world_people.LOCAL_WHY)
        make = frame.new_world
        self.assertEqual(make.text(), "New world")
        self.assertFalse(make.icon().isNull(), "words and an icon")
        self.assertEqual(make.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertTrue(make.isVisible())
        make.click()
        self.assertEqual(pressed, [True])
        self.assertNotIn(" we ", f" {world_people.LOCAL_WHY.lower()} ")

    def test_the_world_pages_people_tab_uses_it_for_a_world_on_this_pc(self):
        from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget
        from sharever_connect.views import world_tabs
        from sharever_connect.views.common import WORLDS
        window = self.make(test_ui.IDLE)
        holder = QWidget()
        layout = QVBoxLayout(holder)
        self.addCleanup(holder.deleteLater)
        pressed = []
        world_tabs.fill_people(layout, ("local", {}), None, lambda: pressed.append(True))
        buttons = [b for b in holder.findChildren(QPushButton) if b.text() == "New world"]
        self.assertEqual(len(buttons), 1)
        buttons[0].click()
        self.assertEqual(pressed, [True])
        texts = " ".join(w.text() for w in holder.findChildren(QLabel))
        self.assertNotIn("nobody is invited to it", texts, "the button card, not the old text alone")
        # The real page passes its New world: it opens Worlds' New world.
        from sharever_connect.views.world_page import WorldPage
        opened = []
        view = window.views[WORLDS]
        view.open_create = lambda: opened.append(True)
        fake = type("P", (), {"ctx": window.ctx})()
        WorldPage.new_world(fake)
        self.assertEqual(opened, [True])


if __name__ == "__main__":
    unittest.main()
