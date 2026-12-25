"""0.5.3: Delete crew… in Friends > Crews, for the crew's owner. sharever.app deletes a crew whatever its worlds do, so
the app looks first: a running world stops it, a newest save on a member's PC is named with a way to get it."""

import time
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from sharever_connect.friends_feed import WORLD_RUNS, error_text
from sharever_connect.social import Crew, Members, Person, SocialError
from sharever_connect.views.undo import later
from sharever_connect.views import crew_delete
from sharever_connect.views.crew_delete import (ANYWAY, CANT_LOOK, DELETE, GET, LOOKING, MEMBER, NO_WORLDS, UNKNOWN,
                                                YOURS_STAY, DeleteCrewDialog, Found, crew_worlds, look, running, runs_now)
from sharever_connect.views.world_people import WorldPeopleTab
from tests import test_friends   # by its module: a test class imported by name runs again here
from tests.test_friends import ALEX, CREW, ME, WORLD, FakeSocialClient

OTHER = "7a2d4f9e-0000-4000-8000-00000000aa01"
SHA, OLD = "a" * 64, "b" * 64
CREW_OF_TWO = Crew(CREW, "Friday crew", "owner", (Person(ME, "Me", "me", "owner"),), ((WORLD, "test5"), (OTHER, "Rex")))


def row(role="owner", status="stopped", world=WORLD, name="test5", crew=CREW):
    return {"worldId": world, "name": name, "status": status, "role": role, "privacy": "crew", "crewId": crew,
            "crewName": "Friday crew" if crew else None}


def save(yours=True, sha=SHA, role="source", epoch=3, available=True):
    return {"sha256": sha, "sizeBytes": 5, "hostEpoch": epoch, "role": role, "createdAt": "2026-12-24T09:00:00Z",
            "available": available, **({} if yours is None else {"ownedByYou": yours})}


class Site:
    def __init__(self, worlds, saves=(), **more):
        self.answers = {"worlds/list": {"worlds": list(worlds)}, "worlds/snapshots": {"snapshots": list(saves), **more}}
        self.calls = []

    def parity(self, path, body=None):
        self.calls.append((path, body))
        answer = self.answers[path]
        if isinstance(answer, Exception):
            raise answer
        return answer


class LookTests(unittest.TestCase):
    """What sharever.app and this PC say before a crew is deleted."""

    def risky(self, saves, status="stopped", copies=None, **more):
        return [where for _id, _name, where in look(Site([row(status=status)], saves, **more), copies, CREW_OF_TWO).risky]

    def test_own_worlds_and_other_makers_worlds(self):
        site = Site([row(), row("player", world=OTHER, name="Rex"), row(world="w-3", name="Else", crew=None)], [save()])
        found = look(site, None, CREW_OF_TWO)
        self.assertEqual((found.own, found.others), (((WORLD, "test5"),), ((OTHER, "Rex"),)))
        self.assertEqual((found.running, found.risky), ((), ()))
        self.assertEqual([body for path, body in site.calls if path == "worlds/snapshots"], [{"worldId": WORLD}],
                         "only your own worlds' saves are asked for")

    def test_a_world_the_crew_list_does_not_name_yet_counts(self):
        site = Site([row()])
        self.assertEqual([name for _id, name, _row in crew_worlds(site, Crew(CREW, "Friday crew", "owner"))], ["test5"])

    def test_where_the_newest_save_is(self):
        self.assertEqual(self.risky([save(True)]), [])
        self.assertEqual(self.risky([save(False)]), [MEMBER])
        self.assertEqual(self.risky([save(False), save(True, role="crew_replica")]), [], "a copy on your PC is enough")
        self.assertEqual(self.risky([save(False), save(True, OLD, epoch=2)]), [MEMBER], "your older one is not")
        self.assertEqual(self.risky([save(False), save(True, role="crew_replica", available=False)]), [MEMBER])
        self.assertEqual(self.risky([save(None)]), [UNKNOWN])
        self.assertEqual(self.risky([]), [UNKNOWN], "it ran, but no save is listed")

    def test_no_warning_where_the_crew_could_not_help(self):
        self.assertEqual(self.risky([], status="not_started"), [])
        self.assertEqual(self.risky([save(False, available=False)]), [], "nobody has it")
        self.assertEqual(self.risky([save(False, available=None)], latestSaveHeld=False), [])

    def test_a_save_on_this_pc_counts_at_once(self):
        copies = SimpleNamespace(engine=None, has_save=lambda world_id, sha: (world_id, sha) == (WORLD, SHA))
        self.assertEqual(self.risky([save(False)], copies=copies), [])

    def test_saves_that_cannot_be_read_are_not_known(self):
        site = Site([row()])
        site.answers["worlds/snapshots"] = SocialError("server_error", 500)
        self.assertEqual([where for *_, where in look(site, None, CREW_OF_TWO).risky], [UNKNOWN])

    def test_every_state_that_is_not_stopped_counts_as_running(self):
        for status, runs in (("running", True), ("starting", True), ("preparing", True), ("stopping", True),
                             ("stopped", False), ("not_started", False)):
            with self.subTest(status):
                self.assertEqual(bool(running([(WORLD, "test5", row(status=status))], None)), runs)

    def test_a_friends_pc_that_only_starts_the_world_holds_the_crew(self):
        """sharever.app: status stays "stopped" while a PC starts the world; effectiveStatus says "starting"."""
        for status, effective, runs in (("stopped", "starting", True), ("stopped", "stopped", False),
                                        ("stopped", None, False), ("running", "running", True),
                                        ("running", "stuck", True), ("stopping", "stuck", True),   # Stop's answer got lost
                                        ("starting", "stuck", False), ("stopped", "stuck", False)):
            with self.subTest(status=status, effective=effective):
                site = Site([{**row(status=status), "effectiveStatus": effective}], [save()])
                self.assertEqual(bool(look(site, None, CREW_OF_TWO).running), runs)
                self.assertEqual(runs_now(site, None, CREW_OF_TWO), runs)

    def test_a_running_world_in_a_list_with_gaps_still_holds_the_crew(self):
        class Gaps(dict):
            whole = False
        for state in ({"status": "running"}, {"status": "stopped", "effectiveStatus": "starting"}):
            with self.subTest(state):
                site = Site([])
                site.answers["worlds/list"] = Gaps(worlds=[{**row(), **state}])   # Rex is missing
                self.assertEqual(look(site, None, CREW_OF_TWO).running, ((WORLD, "test5"),))
                self.assertTrue(runs_now(site, None, CREW_OF_TWO, unsure=True))

    def test_a_world_missing_from_a_list_with_gaps_is_not_known(self):
        class Gaps(dict):
            whole = False
        site = Site([row()])
        site.answers["worlds/list"] = Gaps(worlds=[row()])
        with self.assertRaises(SocialError):
            look(site, None, CREW_OF_TWO)
        site.answers["worlds/list"] = {"worlds": [row()]}   # a whole list: Rex was deleted a moment ago
        self.assertEqual(look(site, None, CREW_OF_TWO).others, ())

    def test_a_world_taken_out_of_the_crew_a_moment_ago_is_not_the_crews(self):
        found = look(Site([row(status="running", crew=None)]), None, CREW_OF_TWO)
        self.assertEqual((found.own, found.running), ((), ()))

    def test_a_start_on_this_pc_counts_before_the_site_knows_of_it(self):
        world = [(WORLD, "test5", row())]
        pc = SimpleNamespace(engine=None, starting=WORLD.upper(), fetching=None, queued=None)
        self.assertTrue(running(world, pc))
        pc.fetching = WORLD   # Get latest save alone starts nothing
        self.assertFalse(running(world, pc))
        pc.queued = (WORLD, None, {})   # a Start pressed meanwhile
        self.assertTrue(running(world, pc))
        both = [*world, (OTHER, "Rex", row(world=OTHER))]
        pc.queued = (OTHER, None, {})   # of another world: that one starts, not the one whose save comes in
        self.assertEqual(running(both, pc), ((OTHER, "Rex"),))

    def test_while_a_world_runs_only_the_list_is_read(self):
        site = Site([row(status="running")], [save(False)])
        self.assertEqual(look(site, None, CREW_OF_TWO).risky, ())
        self.assertEqual([path for path, _body in site.calls], ["worlds/list"])

    def test_the_last_check_without_an_answer(self):
        site = Site([row()])
        for code, unsure, goes in (("server_error", True, True), ("network", True, True), ("server_error", False, False),
                                   ("unauthorized", True, False), ("rate_limited", True, False)):
            with self.subTest(code=code, unsure=unsure):
                site.answers["worlds/list"] = SocialError(code)
                if goes:   # the player was warned and goes on: never stuck
                    self.assertFalse(runs_now(site, None, CREW_OF_TWO, unsure))
                    pc = SimpleNamespace(engine=None, starting=WORLD, fetching=None)
                    self.assertTrue(runs_now(site, pc, CREW_OF_TWO, unsure), "this PC's own word still counts")
                else:
                    with self.assertRaises(SocialError):
                        runs_now(site, None, CREW_OF_TWO, unsure)

    def test_a_world_that_runs_on_this_pc_counts_whatever_the_site_says(self):
        with mock.patch.object(crew_delete.save_guard, "running_here", lambda copies, world_id: world_id == WORLD):
            self.assertEqual(running([(WORLD, "test5", row())], object()), ((WORLD, "test5"),))


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, found, read=True):
        """The dialog with its answer in (``read`` False: still on its way)."""
        self.asked = []

        def now(owner, key, work, done, failed=None):
            self.asked.append(done)
            if read:
                done(found)

        with mock.patch.object(crew_delete, "read_later", now):
            dialog = DeleteCrewDialog(None, "Friday crew", lambda: found)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.again.stop)
        return dialog

    def shown(self, dialog):
        return [b.text() for b in dialog.findChildren(QPushButton) if b.text() and not b.isHidden()]

    def test_plain(self):
        dialog = self.dialog(Found(own=((WORLD, "test5"),), others=((OTHER, "Rex"),)))
        self.assertEqual(dialog.heading.text(), "Delete Friday crew?")
        self.assertEqual(dialog.detail.text(), YOURS_STAY)
        self.assertEqual(dialog.others.text(), "Rex goes back to its maker.")
        self.assertTrue(dialog.warning.isHidden() and dialog.status.isHidden())
        self.assertEqual(self.shown(dialog), ["Cancel", DELETE])
        dialog.confirm_button.click()
        self.assertEqual((dialog.outcome, dialog.result()), ("delete", QDialog.DialogCode.Accepted))

    def test_several_worlds_of_others(self):
        dialog = self.dialog(Found(others=((OTHER, "Rex"), ("w", "Ice"))))
        self.assertEqual(dialog.others.text(), "Rex and Ice go back to their makers.")
        self.assertEqual(dialog.detail.text(), NO_WORLDS)

    def test_nothing_is_deleted_before_the_answer(self):
        dialog = self.dialog(None, read=False)
        self.assertEqual(dialog.status.text(), LOOKING)
        dialog.accept()   # Enter
        self.assertEqual((dialog.outcome, dialog.confirm_button.isEnabled()), ("", False))

    def test_no_answer_never_keeps_the_crew_for_good(self):
        dialog = self.dialog(None, read=False)
        dialog.late()
        self.assertEqual((dialog.warning.text(), dialog.confirm_button.text()), (CANT_LOOK, ANYWAY))
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.asked[0](Found(own=((WORLD, "test5"),)))   # it comes after all
        self.assertEqual(dialog.confirm_button.text(), DELETE)
        self.assertTrue(dialog.warning.isHidden())

    def test_a_running_world_holds_it_and_the_dialog_looks_again(self):
        own, rex = (WORLD, "test5"), (OTHER, "Rex")
        dialog = self.dialog(Found((own,), (rex,), (own, rex), ((*own, MEMBER),)))
        self.assertEqual(dialog.warning.text(), "Save and stop test5 first. Wait until Rex has stopped.")
        self.assertEqual(self.shown(dialog), ["Cancel", DELETE])
        dialog.accept()
        self.assertEqual((dialog.outcome, dialog.confirm_button.isEnabled()), ("", False))
        self.assertTrue(dialog.again.isActive())
        dialog.again.stop()
        dialog.tell(None)   # one look without an answer
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertTrue(dialog.again.isActive(), "it looks again")
        dialog.again.stop()
        dialog.tell(None)   # the second in a row: what ran then isn't known to run any more
        self.assertEqual((dialog.warning.text(), dialog.confirm_button.text()), (CANT_LOOK, ANYWAY))
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.tell(Found((own,), (rex,)))
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_the_newest_save_on_a_members_pc(self):
        dialog = self.dialog(Found(((WORLD, "test5"),), risky=((WORLD, "test5", MEMBER),)))
        self.assertIn("The newest save of test5 is on a member’s PC.", dialog.warning.text())
        self.assertEqual(self.shown(dialog), ["Cancel", ANYWAY, GET])
        self.assertEqual((dialog.get_button.property("kind"), dialog.confirm_button.property("kind")),
                         ("primary", "ghost"))
        dialog.get_button.click()
        self.assertEqual((dialog.outcome, dialog.get_world), ("get", (WORLD, "test5")))

    def test_delete_anyway_is_there(self):
        dialog = self.dialog(Found(((WORLD, "test5"),), risky=((WORLD, "test5", UNKNOWN),)))
        self.assertIn("can’t tell whether one of your PCs has the newest save of test5", dialog.warning.text())
        dialog.confirm_button.click()
        self.assertEqual(dialog.outcome, "delete")

    def test_names_are_plain_text(self):
        dialog = self.dialog(Found(((WORLD, "<b>x</b>"),), ((OTHER, "<i>y</i>"),), risky=((WORLD, "<b>x</b>", MEMBER),)))
        for words in (dialog.heading, dialog.others, dialog.warning):
            self.assertEqual(words.textFormat(), Qt.TextFormat.PlainText)


class ScreenTests(test_friends.ScreenTests):
    """The whole way through the window, with a fake site."""

    locals().update({n: None for n in dir(test_friends.ScreenTests) if n.startswith("test_")})

    def open_crews(self, role="owner", worlds=None, saves=()):
        client = FakeSocialClient()
        client.crew_list = (Crew(CREW, "Friday crew", role, (Person(ME, "Me", "me", role), Person(ALEX, "Alex", "alex")),
                                 ((WORLD, "test5"),)),)
        client.answers.update({"crews/delete": {"ok": True}, "worlds/snapshots": {"snapshots": list(saves)},
                               "worlds/list": {"worlds": [row()] if worlds is None else worlds}})
        window = self.make_window(client=client)
        view = self.open_friends(window)
        view.show_tab("crews")
        self.app.processEvents()
        return window, view

    def entries(self, view):
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the cards built before are gone
        return [action for more in view.crews_panel.findChildren(QPushButton) if hasattr(more, "menu_")
                for action in more.menu_.actions()]

    def press(self, view, answer):
        """Delete crew pressed; ``answer(dialog)`` stands for the player."""
        asked = []

        def exec_(dialog):
            asked.append(dialog)
            for _ in range(400):
                if dialog.known:
                    break
                QApplication.processEvents()
                time.sleep(0.005)
            answer(dialog)
            return dialog.result()

        with mock.patch.object(DeleteCrewDialog, "exec", exec_):
            next(a for a in self.entries(view) if a.text() == "Delete crew").trigger()
            until = time.monotonic() + 5   # the look for running worlds answers later: the question must be ours then
            while not asked and time.monotonic() < until:
                self.app.processEvents()
                time.sleep(0.005)
            self.settle()

    def one_press(self, view):
        """Delete crew pressed with nothing to lose: no question, and what waits for its Undo."""
        waiting = later(view.ctx)
        with mock.patch.object(DeleteCrewDialog, "exec", side_effect=AssertionError("asked")):
            next(a for a in self.entries(view) if a.text() == "Delete crew").trigger()
            until = time.monotonic() + 5
            while not waiting.entries and time.monotonic() < until:
                self.app.processEvents()
                time.sleep(0.005)
        return waiting, waiting.entries[0]

    def deletes(self):
        return [call for call in self.fake.calls if call[:2] == ("parity", "crews/delete")]

    def test_only_the_owner_has_it(self):
        _window, view = self.open_crews()
        self.assertEqual([a.text() for a in self.entries(view)].count("Delete crew"), 1)
        self.assertNotIn("Leave crew", [a.text() for a in self.entries(view)])
        _window, view = self.open_crews("member")
        self.assertNotIn("Delete crew", [a.text() for a in self.entries(view)])

    def test_deleting(self):
        _window, view = self.open_crews(saves=[save()])
        waiting, entry = self.one_press(view)
        self.assertEqual(self.deletes(), [], "nothing is sent while Undo can be pressed")
        self.assertNotIn(CREW, view.crew_cards)
        self.assertEqual(self.toasts[-1][0][:2], ("Friday crew deleted", "Your worlds stay yours."))
        waiting.go(entry)
        self.settle()
        self.assertEqual(self.deletes(), [("parity", "crews/delete", {"crewId": CREW})])
        self.feed.tick()   # the app's own second: the worlds may still be on their way right after the delete
        self.settle()
        after = self.fake.calls[self.fake.calls.index(self.deletes()[0]):]
        self.assertIn(("crews",), after, "the crews are read again")

    def test_undo_deletes_nothing(self):
        _window, view = self.open_crews(saves=[save()])
        waiting, entry = self.one_press(view)
        self.assertTrue(waiting.undo(entry))
        self.assertIn(CREW, view.crew_cards)
        self.assertEqual(self.deletes(), [])

    def test_cancel_deletes_nothing(self):
        _window, view = self.open_crews(saves=[save(False)])   # a member's PC may have the only newest save: asked
        self.press(view, lambda dialog: dialog.reject())
        self.assertEqual((self.deletes(), self.toasts), ([], []))

    def test_a_running_world_is_asked_about(self):
        _window, view = self.open_crews(worlds=[row(status="starting")], saves=[save()])
        self.press(view, lambda dialog: dialog.reject())
        self.assertEqual((self.deletes(), self.toasts), ([], []))

    def test_a_window_closed_while_it_looks_asks_nothing(self):
        window, view = self.open_crews(worlds=[row(status="starting")], saves=[save()])
        with mock.patch.object(view, "ask_delete_crew") as ask:
            next(a for a in self.entries(view) if a.text() == "Delete crew").trigger()
            window.hide()
            self.settle()
        ask.assert_not_called()
        self.assertEqual((self.deletes(), self.toasts), ([], []))

    def test_a_world_started_while_undo_could_be_pressed_stops_it(self):
        _window, view = self.open_crews(saves=[save()])
        waiting, entry = self.one_press(view)
        self.fake.answers["worlds/list"] = {"worlds": [row(status="starting")]}
        waiting.go(entry)
        self.settle()
        self.assertEqual(self.deletes(), [])
        self.assertIn(CREW, view.crew_cards, "it is back on the page")
        self.assertEqual(self.toasts[-1][0][0], "A world of this crew is running. It has to stop first.")

    def test_get_the_save_first_gets_it_and_keeps_the_crew(self):
        _window, view = self.open_crews(saves=[save(False)])
        got = []
        web = SimpleNamespace(worlds=[row()], get_latest=lambda world: got.append(world["worldId"]) or True)
        view.web_worlds = lambda: web
        with mock.patch("sharever_connect.overlays.open_world") as opened:
            self.press(view, lambda dialog: dialog.get_button.click())
        self.assertEqual((got, self.deletes()), ([WORLD], []))
        self.assertEqual(opened.call_args.args[1], WORLD)

    def test_an_error_is_said(self):
        for code, words in (("forbidden", "Only the crew’s owner can delete it."),
                            ("not_found", "This crew is gone already."),
                            (WORLD_RUNS, "A world of this crew is running. It has to stop first.")):
            self.assertEqual(error_text(code, "delete_crew"), words)


class AfterwardsTests(unittest.TestCase):
    """The world's open People tab forgets the deleted crew by itself."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_who_can_play_says_only_you_and_can_be_changed(self):
        owner = Person(ME, "Me", "me", "owner")
        answers = [Members("crew", CREW, "Friday crew", (owner,)), Members("crew", "", "", (owner,))]
        social = SimpleNamespace(crews=(CREW_OF_TWO,), crews_whole=True, friends=SimpleNamespace(friends=[]),
                                 members=lambda world_id, then: then(answers.pop(0), None) or True)
        tab = WorldPeopleTab(("web", row()), social, lambda *a: True, lambda *a: None)
        self.addCleanup(tab.close)
        self.assertEqual(tab.who.now_words(), "Everyone in Friday crew can play and start it.")
        social.crews, social.crews_whole = (), False
        tab.follow_feed()
        self.assertEqual(tab.who.now_words(), "Everyone in Friday crew can play and start it.", "a list with gaps proves nothing")
        social.crews = (CREW_OF_TWO,)
        tab.follow_feed()
        social.crews, social.crews_whole = (), True
        tab.follow_feed()
        self.assertEqual(tab.who.who, "solo")
        self.assertTrue(tab.who.rows["solo"].isChecked())
        self.assertEqual(tab.who.crew_pick.count(), 0)
        self.assertTrue(tab.who.rows["friends"].isEnabled(), "and it can be changed")

    def test_the_members_say_it_before_the_crew_list_does(self):
        owner = Person(ME, "Me", "me", "owner")
        answers = [Members("crew", CREW, "Friday crew", (owner,)), Members("crew", "", "", (owner,)),
                   Members("crew", "", "", (owner,))]
        social = SimpleNamespace(crews=(CREW_OF_TWO,), crews_whole=True, friends=SimpleNamespace(friends=[]),
                                 members=lambda world_id, then: then(answers.pop(0), None) or True)
        tab = WorldPeopleTab(("web", row()), social, lambda *a: True, lambda *a: None)
        self.addCleanup(tab.close)
        tab.load()
        self.assertEqual(tab.who.who, "solo")
        card = tab.who
        tab.load()
        self.assertIs(tab.who, card, "a choice being made there isn't taken away by every reading")

    def test_a_page_opened_on_an_old_card_believes_the_newer_answer(self):
        owner = Person(ME, "Me", "me", "owner")
        social = SimpleNamespace(crews=(), crews_whole=True, friends=SimpleNamespace(friends=[]),
                                 members=lambda world_id, then: then(Members("crew", "", "", (owner,)), None) or True)
        tab = WorldPeopleTab(("web", row()), social, lambda *a: True, lambda *a: None)
        self.addCleanup(tab.close)
        self.assertEqual((tab.who.who, tab.world_crew), ("solo", ""))


if __name__ == "__main__":
    unittest.main()
