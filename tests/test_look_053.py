"""Look fixes of 0.5.3, all found while playing: a menu item that is off looks off and says why under it, a Worlds card
is only as tall as its own words, a world being left says that and nothing else, and a start the player cancelled is
a quiet line, not a red failure."""

import os
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QColor, QEnterEvent, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QPushButton

from sharever_connect.ark_hosting import LOAD_STOPPED, Phase
from sharever_connect.command_execution import USER_STOPPED, USER_STOPPED_LOADED
from sharever_connect.components import OneLine
from sharever_connect.popover import MenuRow, PopMenu, refuse, refuse_native
from sharever_connect.save_guard import LEAVING_LINE, PendingLeaves
from sharever_connect.theme import Select
from sharever_connect.views import save_first
from sharever_connect.views.start_steps import CANCELLED, UNCHANGED, cancelled_words
from sharever_connect.views.web_worlds import effective
from sharever_connect.views.card_words import FAILED
from tests import test_start_state, test_ui
from tests.test_social import WORLD, WORLD_KEY

WHY = "This PC is getting another world’s save. Wait until it’s here."
LONG = "The Long Winter Of The Seven Wandering Dodo Farmers And Their Very Patient Friends"


def listed(number, name, **more):
    return {**test_start_state.LISTED, "worldId": f"11111111-0000-4000-8000-00000000000{number}", "name": name,
            "status": "stopped", "hostDeviceId": "pc-9", "hostIsThisDevice": False, "crewName": "Friday crew", **more}


def brightest(widget):
    """The brightest pixel of what ``widget`` paints on black (0 to 255)."""
    picture = QPixmap(widget.size())
    picture.fill(QColor("black"))
    widget.render(picture)
    image = picture.toImage()
    return max(QColor(image.pixel(x, y)).lightness() for x in range(image.width()) for y in range(image.height()))


def seen(widget, kind=QLabel):
    return [item.text() for item in widget.findChildren(kind) if item.isVisibleTo(widget) and item.text()]


class Window(test_start_state.StartStateTests):
    locals().update({n: None for n in dir(test_start_state.StartStateTests) if n.startswith("test_")})


class Menus(Window):
    def menu(self, *actions):
        window = self.open()
        menu = PopMenu(window.more_button)
        self.addCleanup(menu.hide_now)
        for words, change in actions:
            change(menu.addAction(words))
        menu.open()
        menu.motion.finish()
        self.pump()
        return menu, [row for row in menu.rows if isinstance(row, MenuRow)]

    def test_a_row_that_is_off_is_dimmer_has_no_hand_and_no_hover_shade(self):
        _menu, (on, off) = self.menu(("Check save", lambda a: None), ("Check save", lambda a: refuse(a, WHY)))
        self.assertGreater(brightest(on.words), brightest(off.words) + 80)
        self.assertEqual(on.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertEqual(off.cursor().shape(), Qt.CursorShape.ArrowCursor)
        for row in (on, off):
            QApplication.sendEvent(row, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
            row.shade.finish()
        self.assertEqual((on.shade.value > 0, off.shade.value), (True, 0))

    def test_the_reason_stands_under_the_words_and_goes_with_it(self):
        menu, (row,) = self.menu(("Send save to…", lambda a: refuse(a, WHY)))
        self.assertEqual((row.detail.text(), row.detail.isVisibleTo(menu)), (WHY, True))
        self.assertGreaterEqual(row.detail.height(), row.detail.heightForWidth(row.detail.width()))
        tall = menu.height()
        refuse(row.action, "Connect is busy.")
        self.assertEqual(row.detail.text(), "Connect is busy.", "another reason while it is open")
        refuse(row.action)
        self.assertEqual((row.detail.isVisibleTo(menu), row.isEnabled()), (False, True))
        self.assertLess(menu.height(), tall, "no gap where the reason was")

    def test_what_an_action_does_is_never_its_reason(self):
        def off(action):
            action.setToolTip("Sends this save to another PC")
            action.setEnabled(False)
        menu, (row,) = self.menu(("Send save to…", off))
        self.assertFalse(row.detail.isVisibleTo(menu))
        self.assertNotIn("Sends", row.toolTip())

    def test_windows_own_menu_says_it_after_the_words(self):
        menu = QMenu()
        action = menu.addAction("Save now")
        refuse_native(action, "Save now", "the world is still starting")
        self.assertEqual((action.text(), action.isEnabled()), ("Save now (the world is still starting)", False))
        refuse_native(action, "Save now")
        self.assertEqual((action.text(), action.isEnabled()), ("Save now", True))

    def test_the_tray_and_the_menus_of_the_window_give_their_reasons(self):
        window = self.open()
        self.hosting.evidence = replace(test_ui.LIVE, phase=Phase.STARTING, world=WORLD_KEY)
        window.update_tray("Starting", "warning", True)
        self.assertEqual(window.save_action.text(), "Save now (the world is still starting)")
        self.assertEqual(window.stop_action.text(), "Save and stop (the world is still starting)")
        window.ctx.updates = NS(state="downloading", version="9.9.9", checked="")
        window.update_more_menu()
        self.assertEqual(window.update_action.property("why"), "You can install it once it’s here.")
        window.ctx.updates = NS(state="none", version=None, checked="checking")
        window.update_more_menu()
        self.assertEqual(window.check_action.property("why"), "Connect is checking right now.")
        window.offline_busy = True
        window.update_offline()
        self.assertEqual(window.online_action.property("why"), "Your last choice is still on its way.")

    def test_the_version_line_stays_when_the_menus_rows_change(self):
        window = self.open()
        self.addCleanup(window.more_menu.hide_now)
        for state in ("none", "downloading", "none"):
            window.ctx.updates = NS(state=state, version="9.9.9", checked="checking")
            window.update_more_menu()
            window.more_menu.open()
            self.pump()
            self.assertIn("Early test", " ".join(row.text() for row in window.more_menu.rows if isinstance(row, QLabel)))
            window.more_menu.hide_now()

    def test_a_running_worlds_menu_says_stop_it_first(self):
        window = self.open()
        self.show(self.key)
        self.hosting.evidence = replace(test_ui.LIVE, world=WORLD_KEY, map="Ragnarok")
        self.hosting.changed.emit()
        self.pump()
        self.page.open_more()
        self.addCleanup(self.page.more_menu.hide_now)
        off = [action for action in self.page.more_menu.actions() if action.text() and not action.isEnabled()]
        self.assertTrue(off)
        for action in off:
            self.assertTrue(action.property("why"), action.text())
        self.assertIn("Stop the world first.", [row.detail.text() for row in self.page.more_menu.rows
                                                if isinstance(row, MenuRow) and row.detail.isVisibleTo(row)])
        self.assertTrue(window.isVisible())

    def test_the_save_actions_say_what_this_pc_is_doing(self):
        from sharever_connect.views.save_menu import busy_words
        crew = NS(starting=WORLD, pulling=None, sender=NS(sending=None))
        with mock.patch("sharever_connect.views.save_menu.busy", return_value=True):
            self.assertEqual(busy_words(crew, WORLD), "This PC is getting or starting this world right now.")
            crew.starting = None
            self.assertEqual(busy_words(crew, WORLD), "This PC is sending a save of this world right now.")
        with mock.patch("sharever_connect.views.save_menu.busy", return_value=False):
            self.assertEqual(busy_words(crew, WORLD), "")

    def test_an_entry_of_a_list_can_be_off_with_its_reason(self):
        window = self.open()
        choice = Select(window)
        choice.addItems(["Everyone", "Friday crew"])
        choice.refuse(1, "Nobody else is in this crew yet.")
        choice.resize(260, 36)
        choice.show()
        choice.showPopup()
        self.addCleanup(choice.hidePopup)
        rows = [row for row in choice._list.rows if isinstance(row, MenuRow)]
        self.assertEqual([row.isEnabled() for row in rows], [True, False])
        self.assertEqual(rows[1].detail.text(), "Nobody else is in this crew yet.")


class Cards(Window):
    ROWS = (listed(1, "Tiny"), listed(2, LONG, status="running", hostName="Christopher"),
            listed(3, "Desert Camp", mapId="ScorchedEarth_P"))

    def cards(self, rows=ROWS, width=1280):
        self.open(listed=rows, kept=False)
        self.hosting.worlds = ()
        self.window.resize(width, 800)
        self.again()
        return self.view.rows_by_key()

    def again(self):
        self.view.signature = None
        self.view.refresh()
        self.pump()
        self.view.card_sizer.settle()
        self.pump()

    def test_a_card_keeps_its_size_whatever_it_says(self):
        """The owner, 25 Dec: "a méret mindig ugyanaz". Longer words get "…" and are whole on hover."""
        self.cards()
        before = {key: card.line.size() for key, card in self.view.rows_by_key().items()}
        self.view.ready_host.row_text = lambda world: ("Ready to host ✓ " + "and more words " * 12
                                                       if world["name"] == "Tiny" else "")
        self.again()
        cards = self.view.rows_by_key()
        self.assertEqual({key: card.line.size() for key, card in cards.items()}, before)
        self.assertEqual(len({card.line.height() for card in cards.values()}), 1)
        for card in cards.values():
            self.assertEqual(card.line.y(), 0, "at the top of its row")
            for fact in card.line.facts.facts:
                self.assertLessEqual(fact.geometry().right(), card.line.facts.width())

    def test_the_status_stays_on_the_picture_and_a_long_name_is_whole_on_hover(self):
        for width in (966, 1280):
            with self.subTest(width):
                card = self.cards(width=width)[("web", self.ROWS[1]["worldId"])]
                name = next(item for item in card.findChildren(OneLine) if item.text() == LONG)
                self.assertTrue(name.shown_text().endswith("…"))
                self.assertEqual(name.toolTip(), LONG)
                self.assertLess(name.height(), 2 * name.fontMetrics().height())
                tag = card.tag
                band = card.line.facts.band
                corner = tag.mapTo(card, QPoint(tag.width(), tag.height()))
                self.assertLessEqual(corner.x(), band.mapTo(card, QPoint(band.width(), 0)).x())
                self.assertLess(corner.y(), name.mapTo(card, QPoint(0, 0)).y(), "the name has its line for itself")
                self.assertGreater(tag.mapTo(card, QPoint(0, 0)).x(), card.width() // 2, "at the right of the picture")
                self.window.hide()

    def test_a_name_with_markup_stays_plain_on_hover(self):
        odd = "<b>Bold</b> " + LONG
        card = self.cards(rows=(listed(1, odd),))[("web", listed(1, odd)["worldId"])]
        name = next(item for item in card.findChildren(OneLine) if item.text() == odd)
        self.assertNotIn("<b>", name.toolTip())


class Leaving(Cards):
    locals().update({n: None for n in dir(Cards) if n.startswith("test_")})
    ROWS = (listed(1, "Tiny", modsCount=3), listed(2, "Old Harbour", modsCount=2), listed(3, "Desert Camp"))

    def leave(self, kind, *numbers):
        self.cards()
        leaving = PendingLeaves(self.folder / "leaves.json", lambda: None, lambda *_a: False, account=lambda: "me",
                                crews=lambda: None)
        worlds = [(self.ROWS[n - 1]["worldId"], self.ROWS[n - 1]["name"]) for n in numbers]
        key = leaving.add(kind, worlds[0][0] if kind == "world" else "c" * 8 + "-0000-4000-8000-000000000001",
                          worlds[0][1] if kind == "world" else "Friday crew", "", worlds)
        self.window.ctx.leaving = leaving
        # what these cards say otherwise: the mods and where the save is
        facts = mock.patch("sharever_connect.views.worlds.mods_fact", lambda *_a, **_k: ("3 mods to get", "accent"))
        facts.start()
        self.addCleanup(facts.stop)
        self.again()
        return leaving, key

    def card(self, number):
        return self.view.rows_by_key()[("web", self.ROWS[number - 1]["worldId"])]

    def test_its_card_says_that_with_one_button(self):
        leaving, key = self.leave("world", 1)
        card = self.card(1)
        line = leaving.words(key)[0]
        self.assertCountEqual(seen(card), ["Tiny", card.tag.text.text(), line])
        self.assertEqual(seen(card, QPushButton), [save_first.DECIDE])
        self.assertIn("3 mods to get", self.card(2).line.facts.said(), "the other cards as ever")
        self.assertEqual(seen(self.card(2), QPushButton), ["Open world"])

    def test_the_button_asks_to_stay_or_leave_and_opens_nothing_else(self):
        _leaving, key = self.leave("world", 1)
        decide = next(item for item in self.card(1).findChildren(QPushButton) if item.text() == save_first.DECIDE)
        with mock.patch.object(save_first, "stay", return_value=True) as stay, \
                mock.patch.object(self.view, "select") as select:
            decide.click()
            self.pump()
        stay.assert_called_once_with(self.window, self.window.ctx, key, "Tiny", save_first.STAY_WORLD)
        select.assert_not_called()

    def test_a_crews_other_world_only_says_the_crew_is_being_left(self):
        leaving, key = self.leave("crew", 1, 2)
        leaving.live[key] = {**leaving.live.get(key, {}), "waits": frozenset({self.ROWS[0]["worldId"]})}
        self.view.refresh()   # without a push: the page's own signature has to see it
        self.pump()
        self.assertIn(LEAVING_LINE, seen(self.card(2)))
        self.assertNotIn(LEAVING_LINE, seen(self.card(1)))
        with mock.patch.object(save_first, "stay", return_value=False) as stay:
            self.view.decide_leave(self.ROWS[1]["worldId"])
        self.assertEqual(stay.call_args.args[2:], (key, "Friday crew", save_first.STAY_CREW))


class Cancelled(Window):
    def end(self, reason, status="error"):
        self.open()
        self.command("world.start")
        self.step_fails(reason)
        self.view.web.worlds = [{**world, "status": status, "statusNote": reason,
                                 "lastStartFailure": {"deviceId": None, "name": "This PC", "step": "start",
                                                      "at": "2026-12-24T08:00:00Z"}}
                                if world["worldId"] == WORLD else world for world in self.view.web.worlds]
        self.view.signature = None
        self.view.refresh()
        self.hosting.changed.emit()
        self.pump()
        self.show(self.key)
        return self.view.steps

    def said(self):
        return " ".join(seen(self.window))

    def test_it_is_one_quiet_line_with_start_again_and_close(self):
        for reason, line in ((USER_STOPPED, UNCHANGED), (LOAD_STOPPED, UNCHANGED),
                             (USER_STOPPED_LOADED, USER_STOPPED_LOADED)):
            with self.subTest(reason):
                steps = self.end(reason)
                box = steps.widget
                self.assertEqual(seen(box), [CANCELLED, line])
                self.assertEqual(seen(box, QPushButton), ["Start again", "Close"])
                self.assertNotEqual(steps.retry.property("kind"), "primary")
                self.assertFalse(steps.failed)
                self.assertFalse(self.page.says_failed())
                self.assertEqual(self.page.state.text.text(), "Ready")
                self.assertNotIn("Needs attention", self.said())
                self.assertNotIn("didn’t finish", self.said())
                self.assertNotIn(FAILED, self.words(self.key))
                self.assertEqual([note for note in self.notes if note.tone == "error"], [])
                self.window.hide()

    def test_its_buttons(self):
        steps = self.end(USER_STOPPED)
        with mock.patch.object(self.view.web, "start") as start:
            steps.retry.click()
        self.assertEqual(start.call_args.args[0]["worldId"], WORLD)
        self.assertIsNone(self.hosting.start_failure)
        steps = self.end(USER_STOPPED)
        steps.close.click()
        self.pump()
        self.assertFalse(steps.widget.isVisibleTo(self.window))
        self.assertNotIn("Needs attention", self.said(), "the site's list still says error for a while")

    def test_a_real_failure_stays_red_and_the_card_is_whole_again_after_a_cancel(self):
        steps = self.end(USER_STOPPED)
        self.step_fails("Steam couldn’t download a mod.")
        self.pump()
        self.assertTrue(steps.failed and not steps.cancelled)
        self.assertIn("didn’t finish", steps.title.text())
        self.assertEqual(steps.retry.text(), "Try again")
        self.assertTrue(steps.track.isVisibleTo(steps.widget))
        self.assertTrue(self.page.says_failed())
        self.assertIn(FAILED, self.words(self.key))

    def test_what_sharever_app_keeps_of_it_is_no_problem_either(self):
        site = {"worldId": WORLD, "name": "Tiny", "status": "error", "hostDeviceId": "pc-9", "statusNote": USER_STOPPED,
                "lastStartFailure": {"deviceId": "pc-9", "name": "Laptop", "step": "start", "at": "2026-12-24T08:00:00Z"}}
        quiet = effective(site, "me")
        self.assertEqual((quiet["status"], quiet["statusNote"], quiet["lastStartFailure"]), ("stopped", None, None))
        real = effective({**site, "statusNote": "ARK closed while loading the map."}, "me")
        self.assertTrue(real["statusNote"] and real["lastStartFailure"])

    def test_a_start_cancelled_while_ark_loads_isnt_attention(self):
        from sharever_connect.ark_hosting import Evidence
        from sharever_connect.views.state import HostingView
        crashed = Evidence(phase=Phase.CRASHED, process_running=False, message=LOAD_STOPPED)
        for failure, word in ((None, "Stopped"), ({"reason": USER_STOPPED}, "Stopped"),
                              ({"reason": "Sharever gave the world to another PC."}, "Needs attention")):
            with self.subTest(failure):
                jobs = NS(evidence=crashed, start_failure=failure, web_kind=None)
                self.assertEqual(HostingView(jobs, NS(busy=False)).status()[0], word)

    def test_only_the_players_own_stop_counts(self):
        for reason in ("", None, "The start was stopped.", "Steam couldn’t download a mod."):
            self.assertEqual(cancelled_words(reason), "")

    def test_no_mod_is_blamed_for_it(self):
        from sharever_connect.host_updates_qt import HostUpdates
        facts = NS(history={"731604991": {"back": False, "proven": False, "at": 1.0, "from": "1"}}, kept=())
        for reason, blamed in ((USER_STOPPED, False), ("ARK closed.", True)):
            model = NS(ctx=NS(hosting=NS(start_failure={"worldId": WORLD, "at": 5.0, "step": 3, "reason": reason})),
                       facts={WORLD: facts}, dismissed=set())
            with self.subTest(reason):
                self.assertEqual(HostUpdates.failure(model, WORLD) is not None, blamed)


if __name__ == "__main__":
    unittest.main()
