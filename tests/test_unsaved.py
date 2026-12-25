"""A world's changes that aren't saved yet (0.5.5): the bar under the page, the question before they are left
behind, and the line on a world that runs without what was saved meanwhile (views/unsaved.py)."""

from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtTest import QTest

from sharever_connect.views.common import HOME, HOSTING, WORLDS
from sharever_connect.views.unsaved import DROP, MEANWHILE, SAVE, STAY, Guard, UnsavedDialog, unsaved_tabs
from tests import test_start_state
from tests.test_social import WORLD

MODS = [{"id": "731604991", "label": "Structures Plus", "enabled": True},
        {"id": "1404697612", "label": "Awesome Spyglass", "enabled": True}]


class Site:
    """sharever.app behind the page's tabs. ``hold``: a save's answer waits for ``answer``."""

    def __init__(self):
        self.revision, self.calls, self.hold, self.held, self.refuse = 3, [], False, [], None
        self.lines = ""                          # the world's Game.ini lines
        self.told = lambda _body, _reply: None   # SocialModel.world_updated: before the caller's own answer

    def call(self, path, body, then, action):
        self.calls.append((path, dict(body)))
        if path == "worlds/get":
            then({"worldId": body["worldId"], "name": "x", "mapId": "TheIsland", "revision": self.revision,
                  "role": "owner", "canEdit": True, "settings": {"MaxPlayers": 10, "serverPVE": True},
                  "mods": MODS, "gameIniOverrides": self.lines, "iniOverrides": ""}, None, None)
        elif path != "worlds/update":
            pass                                 # the People tab's own read: its answer is still on its way
        elif self.hold:
            self.held.append((body, then))
        else:
            self.answer_one(body, then)
        return True

    def answer_one(self, body, then):
        if self.refuse is not None:
            then(None, *self.refuse)
        elif body["expectedRevision"] != self.revision:
            then(None, "Someone else changed it.", "stale_revision")
        else:
            self.revision += 1
            self.lines = body.get("gameIniOverrides", self.lines)
            self.told(body, {"revision": self.revision})
            then({"revision": self.revision}, None, None)

    def answer(self):
        held, self.held = self.held, []
        for body, then in held:
            self.answer_one(body, then)

    def saves(self):
        return [body for path, body in self.calls if path == "worlds/update"]


class UnsavedCase(test_start_state.StartStateTests):
    locals().update({n: None for n in dir(test_start_state.StartStateTests) if n.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.open()
        self.web = Site()
        self.web.told = self.model.world_updated.emit
        self.enterContext(patch.object(self.page.world_menu, "call", self.web.call))
        self.asked, self.choices = [], []

        def ask(guard, title, detail, save, drop):
            self.asked.append((title, detail, save, drop))
            return self.choices.pop(0)

        self.enterContext(patch.object(Guard, "ask", ask))
        self.show(self.key)
        self.strip = self.window.save_strip

    def edit(self, players=12):
        self.page.show_tab("settings")
        self.pump()
        self.page.settings_tab.take("MaxPlayers", players)
        self.settle()
        return self.page.settings_tab

    def drop_mod(self):
        self.page.show_tab("mods")
        self.pump()
        tab = self.page.mods_tab
        tab.picker.set_mods(tab.start[:1])
        tab.show_changes()
        self.settle()
        return tab

    def settle(self):
        self.strip.slide.setCurrentTime(10_000)
        self.pump()


class SaveStripTests(UnsavedCase):
    def test_it_is_in_sight_as_soon_as_something_changed(self):
        self.page.show_tab("settings")
        self.pump()
        self.assertTrue(self.strip.isHidden())
        tab = self.edit()
        self.assertFalse(self.strip.isHidden())
        self.assertEqual(self.strip.words.text(), "1 change not saved yet")
        window = self.window
        bottom = self.strip.card.mapTo(window, self.strip.card.rect().bottomRight())
        self.assertTrue(window.rect().contains(bottom), "the bar is inside the window")
        area = window.stack.widget(HOSTING)
        self.assertGreaterEqual(self.strip.mapTo(window, self.strip.rect().topLeft()).y(),
                                area.mapTo(window, area.rect().bottomLeft()).y(), "never over the page")
        self.assertFalse(tab.bar.isVisible(), "one bar at a time")

    def test_it_is_as_wide_as_the_cards_above_it(self):
        self.edit()
        page, card = self.page.banner, self.strip.card
        for width in (1000, 1400, 1900):
            self.window.resize(width, 800)
            self.settle()
            self.assertEqual(card.mapTo(self.window, card.rect().topLeft()).x(),
                             page.mapTo(self.window, page.rect().topLeft()).x())
            self.assertEqual(card.width(), page.width())

    def test_save_changes_saves_and_the_bar_goes(self):
        tab = self.edit()
        self.web.hold = True
        self.strip.save.click()
        self.assertEqual(self.strip.words.text(), "Saving…")
        self.assertFalse(self.strip.save.isEnabled() or self.strip.discard.isEnabled())
        self.web.answer()
        self.settle()
        self.assertEqual([body["settings"] for body in self.web.saves()], [{"MaxPlayers": 12}])
        self.assertTrue(self.strip.isHidden())
        self.assertFalse(tab.bar.isVisibleTo(tab), "nothing to save: no bar at all")

    def test_discard_takes_the_changes_back(self):
        tab = self.edit()
        self.strip.discard.click()
        self.settle()
        self.assertEqual(tab.edits, {})
        self.assertTrue(self.strip.isHidden())
        self.assertEqual(self.web.saves(), [])

    def test_it_stays_on_the_worlds_other_tabs_and_says_whose_changes(self):
        self.edit()
        for other in ("overview", "saves", "people"):
            self.page.show_tab(other)
            self.settle()
            self.assertEqual(self.strip.words.text(), "Settings: 1 change not saved yet")
        self.drop_mod()
        self.assertEqual(self.strip.words.text(), "Changes not saved yet", "the open tab's own come first")
        self.strip.save.click()
        self.settle()
        self.assertEqual(self.strip.words.text(), "Settings: 1 change not saved yet")
        self.strip.save.click()
        self.settle()
        self.assertTrue(self.strip.isHidden())
        self.assertEqual([body["expectedRevision"] for body in self.web.saves()], [3, 4],
                         "the second save knows the first one's revision")

    def test_a_world_changed_meanwhile_says_what_to_do(self):
        tab = self.edit()
        self.web.revision = 9
        self.strip.save.click()
        self.settle()
        self.assertEqual(self.strip.words.text(), MEANWHILE)
        self.assertEqual(tab.edits, {"MaxPlayers": 12})
        self.strip.save.click()
        self.settle()
        self.assertTrue(self.strip.isHidden())
        self.assertEqual(self.web.revision, 10)

    def test_a_refused_value_holds_save_back(self):
        tab = self.edit()
        with patch.object(tab, "problems", lambda: [object()]):
            tab.show_changes()
            self.assertEqual(self.strip.words.text(), "Fix the marked setting before saving.")
            self.assertFalse(self.strip.save.isEnabled())
            self.assertTrue(self.strip.discard.isEnabled())

    def test_it_comes_and_goes_in_one_move_without_moving_the_page(self):
        self.page.show_tab("settings")
        self.pump()
        heights = []
        self.page.settings_tab.take("MaxPlayers", 12)
        self.app.processEvents()
        height = self.window.stack.height()
        self.strip.slide._advance(self.strip.slide._began + 60)
        self.assertGreater(self.strip.away, 0.0)
        self.assertLess(self.strip.away, 1.0)
        for moment in (90, 150, 250):
            self.strip.slide._advance(self.strip.slide._began + moment)
            self.app.processEvents()
            heights.append(self.window.stack.height())
        self.assertEqual(set(heights), {height}, "only the card moves")
        self.assertEqual(self.strip.away, 0.0)

    def test_a_toast_stands_above_it(self):
        self.edit()
        toast = self.window.toasts.show("Settings imported", "13 changes to save.", "success")
        self.settle()
        self.assertLess(toast.geometry().bottom(), self.strip.mapTo(toast.parentWidget(), self.strip.card.pos()).y())
        self.strip.discard.click()
        self.assertEqual(self.window.toasts.floor, 0)
        self.edit()
        self.choices = [DROP]
        self.window.open_view(HOME)
        self.assertEqual(self.window.toasts.floor, 0)

    def test_less_motion_shows_it_at_once(self):
        with patch("sharever_connect.views.docked.reduces_motion", return_value=True):
            self.page.show_tab("settings")
            self.page.settings_tab.take("MaxPlayers", 12)
            self.assertEqual((self.strip.isHidden(), self.strip.away), (False, 0.0))
            self.page.settings_tab.discard_changes()
            self.assertTrue(self.strip.isHidden())


class LeavingTests(UnsavedCase):
    def test_nothing_changed_asks_nothing(self):
        self.page.show_tab("settings")
        self.page.show_tab("mods")
        self.window.open_view(HOME)
        self.assertEqual(self.window.stack.currentIndex(), HOME)
        self.assertEqual(self.asked, [])

    def test_leaving_asks_and_closing_the_question_stays(self):
        tab = self.edit()
        self.choices = [STAY]
        self.window.open_view(WORLDS)
        self.assertEqual(self.window.stack.currentIndex(), HOSTING)
        self.assertEqual(tab.edits, {"MaxPlayers": 12})
        self.assertFalse(self.strip.isHidden())
        title, detail, save, drop = self.asked[0]
        self.assertEqual((title, save, drop), ("Save your changes?", "Save changes", "Don’t save"))
        self.assertEqual(detail, "Ragnarok Primal Fear has changes that aren’t saved yet: 1 setting.")

    def test_save_changes_saves_first_and_then_goes(self):
        self.edit()
        self.web.hold = True
        self.choices = [SAVE]
        self.window.open_view(HOME)
        self.assertEqual(self.window.stack.currentIndex(), HOSTING, "not before it is saved")
        self.web.answer()
        self.pump()
        self.assertEqual(self.window.stack.currentIndex(), HOME)
        self.assertTrue(self.strip.isHidden())
        self.assertEqual(len(self.asked), 1)

    def test_both_tabs_are_saved_one_after_the_other(self):
        self.edit()
        self.drop_mod()
        self.choices = [SAVE]
        self.window.open_view(HOME)
        self.pump()
        self.assertEqual(self.asked[0][1], "Ragnarok Primal Fear has changes that aren’t saved yet: 1 setting and "
                                           "its mods.")
        self.assertEqual([sorted(set(body) - {"worldId", "expectedRevision"}) for body in self.web.saves()],
                         [["mods"], ["settings"]])
        self.assertEqual(self.window.stack.currentIndex(), HOME)

    def test_a_save_that_fails_stays_and_never_leaves_later(self):
        tab = self.edit()
        self.web.refuse = ("No connection.", "offline")
        self.choices = [SAVE]
        self.window.open_view(HOME)
        self.pump()
        self.assertEqual(self.window.stack.currentIndex(), HOSTING)
        self.assertEqual(tab.edits, {"MaxPlayers": 12})
        self.web.refuse = None
        self.strip.save.click()
        self.pump()
        self.assertEqual(self.window.stack.currentIndex(), HOSTING, "a later save is only a save")

    def test_a_save_refused_later_stays_too(self):
        tab = self.edit()
        self.web.hold, self.web.refuse = True, ("No connection.", "offline")
        self.choices = [SAVE]
        self.window.open_view(HOME)
        self.web.answer()   # the refusal, a moment after the press
        self.pump()
        self.assertEqual((self.window.stack.currentIndex(), tab.edits), (HOSTING, {"MaxPlayers": 12}))
        self.web.hold, self.web.refuse = False, None
        self.strip.save.click()
        self.pump()
        self.assertEqual(self.window.stack.currentIndex(), HOSTING, "a later save is only a save")

    def test_dont_save_leaves_and_the_page_is_read_anew_next_time(self):
        self.edit()
        self.choices = [DROP]
        self.window.open_view(HOME)
        self.window.page_enter.tween.finish()
        self.pump()
        self.assertEqual(self.window.stack.currentIndex(), HOME)
        self.assertIsNone(self.page.settings_tab)
        self.assertEqual(self.web.saves(), [])
        self.show(self.key)
        self.page.show_tab("settings")
        self.pump()
        self.assertEqual(self.page.settings_tab.edits, {})
        self.assertTrue(self.strip.isHidden())
        self.assertEqual(len(self.asked), 1)

    def test_another_world_asks_too(self):
        tab = self.edit()
        self.choices = [STAY]
        self.view.select(self.other)
        self.pump()
        self.assertEqual((self.page.key, self.page.tab), (self.key, "settings"))
        self.assertIs(self.page.settings_tab, tab)
        self.choices = [SAVE]
        self.view.select(self.other)
        self.pump()
        self.assertEqual(self.page.key, self.other)
        self.assertEqual(len(self.web.saves()), 1)
        self.assertEqual(len(self.asked), 2)

    def test_the_mouses_back_button_keeps_its_trail(self):
        self.edit()
        self.choices = [STAY, DROP]
        self.window.go_back_page()
        self.assertEqual(self.window.stack.currentIndex(), HOSTING)
        self.window.go_back_page()
        self.assertEqual(self.window.stack.currentIndex(), WORLDS)

    def test_a_press_while_it_saves_waits_without_a_question(self):
        self.edit()
        self.web.hold = True
        self.strip.save.click()
        self.window.open_view(HOME)
        self.assertEqual((self.asked, self.window.stack.currentIndex()), ([], HOSTING))
        self.web.answer()
        self.pump()
        self.assertEqual(self.window.stack.currentIndex(), HOME)

    def test_a_refused_value_can_be_fixed_or_given_up(self):
        tab = self.edit()
        with patch.object(tab, "problems", lambda: [object()]):
            tab.show_changes()
            self.choices = [STAY]
            self.window.open_view(HOME)
            self.assertEqual(self.asked[0][0], "Fix a marked setting first")
            self.assertEqual(self.asked[0][2], "", "no Save that can't work")

    def test_quitting_asks_and_dont_save_quits(self):
        self.edit()
        with patch.object(self.window, "finish_exit") as gone:
            self.choices = [STAY]
            self.window.request_exit()
            gone.assert_not_called()
            self.choices = [SAVE]
            self.window.request_exit()
            self.pump()
            gone.assert_called_once()
        self.assertEqual(len(self.web.saves()), 1)

    def test_closing_the_window_without_a_tray_asks_too(self):
        self.edit()
        with patch.object(self.window, "finish_exit") as gone, \
                patch.object(self.window, "tray_available", return_value=False):
            self.choices = [STAY]
            self.window.close()
            gone.assert_not_called()
            self.assertTrue(self.window.isVisible())
            self.choices = [DROP]
            self.window.close()
            gone.assert_called_once()

    def test_an_update_waits_for_the_answer(self):
        self.edit()
        self.window.ctx.updates = SimpleNamespace(file="x.msi", update=SimpleNamespace(sha256="0"), state="ready")
        with patch.object(self.window, "finish_exit") as gone, \
                patch.object(self.window, "update_blocked", return_value=""), \
                patch("sharever_connect.window.install_after_exit", return_value=True) as installs:
            self.choices = [STAY]
            self.assertFalse(self.window.install_update())
            installs.assert_not_called()
            self.choices = [SAVE]
            self.window.install_update()
            self.pump()
            installs.assert_called_once()
            gone.assert_called_once()


class StartingTests(UnsavedCase):
    def start(self):
        with patch.object(self.view.web, "start") as started:
            self.page.main.click()
            self.pump()
        return started.call_count

    def test_start_asks_first(self):
        self.edit()
        self.choices = [STAY]
        self.assertEqual(self.start(), 0)
        title, detail, save, drop = self.asked[0]
        self.assertEqual((title, save, drop), ("Save your changes first?", "Save and start", "Start without them"))
        self.assertIn("Without saving, it starts without them.", detail)

    def test_save_and_start(self):
        self.edit()
        self.choices = [SAVE]
        self.assertEqual(self.start(), 1)
        self.assertEqual(len(self.web.saves()), 1)
        self.assertEqual(len(self.asked), 1)

    def test_start_without_them_keeps_the_changes_in_their_tab(self):
        tab = self.edit()
        self.choices = [DROP]
        self.assertEqual(self.start(), 1)
        self.assertEqual(tab.edits, {"MaxPlayers": 12})
        self.assertIs(self.page.settings_tab, tab)
        self.assertFalse(self.strip.isHidden())

    def test_only_a_start_asks(self):
        action = SimpleNamespace(isEnabled=lambda: True, text=lambda: self.words)
        for self.words, starts in (("Start", True), ("Leave", False),
                                   ("Clear and start here…", True), ("Use the save on this PC…", True),
                                   ("Starting…", False), ("Join", False), ("Go online", False),
                                   ("Stop", False), ("Save and stop", False), ("Stopping…", False)):
            self.assertEqual(self.page.starts(action), starts, self.words)

    def test_save_and_start_never_presses_what_the_button_became(self):
        self.edit()
        self.web.hold = True
        self.choices = [SAVE]
        pressed = []
        self.assertEqual(self.start(), 0)
        joins = SimpleNamespace(isEnabled=lambda: True, text=lambda: "Join", click=lambda: pressed.append("Join"))
        with patch.object(self.page, "card", SimpleNamespace(action=joins)), \
                patch.object(self.page, "card_gone", lambda: False), patch.object(self.page, "sync"), \
                patch.object(self.page, "take_fresh_card"):
            self.web.answer()
            self.app.processEvents()
            self.app.processEvents()
        self.assertEqual((pressed, len(self.web.saves())), ([], 1), "another PC started it meanwhile")


class OtherTabTests(UnsavedCase):
    """A save on one tab is a newer version of the world: the other tab takes it with what it changed."""

    def setUp(self):
        super().setUp()
        self.web.lines = "[/script/shootergame.shootergamemode]\nMaxTribeLogs=100"
        self.page.show_tab("mods")
        self.page.show_tab("settings")
        self.pump()
        self.mods, self.settings = self.page.mods_tab, self.page.settings_tab

    def test_a_mods_settings_never_take_back_lines_the_settings_tab_saved(self):
        lines = self.web.lines + "\nOverrideEngramEntries=(EngramIndex=1,EngramHidden=True)"
        body = {"worldId": WORLD, "expectedRevision": 3, "gameIniOverrides": lines}
        self.web.call("worlds/update", body, lambda *_answer: None, "save")
        self.assertEqual((self.mods.revision, self.mods.game_ini), (4, lines))
        self.assertEqual((self.settings.revision, self.settings.game_ini), (4, lines))

    def test_after_a_gap_the_old_lines_keep_their_old_revision(self):
        self.model.world_updated.emit({"worldId": WORLD, "expectedRevision": 7, "gameIniOverrides": "x"},
                                      {"revision": 8})
        self.assertEqual((self.mods.revision, self.settings.revision), (3, 3), "so a save is refused, not lost")

    def test_mods_set_from_another_page_show_and_unsaved_ones_stay(self):
        body = {"worldId": WORLD, "expectedRevision": 3, "mods": MODS[:1]}
        self.model.world_updated.emit(body, {"revision": 4})
        self.assertEqual((len(self.mods.start), self.mods.changed(), self.mods.revision), (1, False, 4))
        self.mods.picker.set_mods(())
        self.mods.show_changes()
        self.model.world_updated.emit({**body, "expectedRevision": 4, "mods": MODS}, {"revision": 5})
        self.assertEqual((self.mods.picker.value(), self.mods.revision), ((), 4))

    def test_another_worlds_save_changes_nothing_here(self):
        self.model.world_updated.emit({"worldId": "x", "expectedRevision": 3, "gameIniOverrides": "x"}, {"revision": 4})
        self.assertEqual((self.mods.revision, self.settings.revision), (3, 3))


class DialogTests(UnsavedCase):
    def dialog(self):
        dialog = UnsavedDialog(self.window, "Save your changes?", "x", "Save changes", "Don’t save")
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        return dialog

    def test_each_way_out(self):
        for press, choice in ((lambda d: d.confirm_button.click(), SAVE), (lambda d: d.cancel_button.click(), DROP),
                              (lambda d: d.close_x.click(), STAY), (lambda d: d.reject(), STAY),
                              (lambda d: QTest.keyClick(d, Qt.Key.Key_Escape), STAY)):
            dialog = self.dialog()
            press(dialog)
            self.assertEqual(dialog.choice, choice)
            self.assertFalse(dialog.isVisible())

    def test_keep_editing_changes_nothing(self):
        dialog = UnsavedDialog(self.window, "Fix a marked setting first", "x", "", "Don’t save")
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.confirm_button.text(), "Keep editing")
        dialog.show()
        dialog.confirm_button.click()
        self.assertEqual(dialog.choice, STAY)


class Told(QObject):
    world_updated = Signal(object, object)
    changed = Signal()


class OldSettingsTests(UnsavedCase):
    def setUp(self):
        super().setUp()
        self.old = self.page.old_settings
        self.told = Told()
        self.told.world_updated.connect(self.old.note)

    def line(self):
        self.page.sync()
        return self.page.not_in_use.words.text() if not self.page.not_in_use.isHidden() else ""

    def runs_here(self, revision):
        self.hosting.engine.run = SimpleNamespace(studio_scope=SimpleNamespace(world_id=WORLD, revision=revision,
                                                                               epoch=1))
        self.enterContext(patch.object(self.page, "world_running", lambda: self.hosting.engine.run is not None))

    def test_a_save_while_it_runs_here_shows_until_it_runs_with_it(self):
        self.runs_here(3)
        self.assertEqual(self.line(), "")
        self.told.world_updated.emit({"worldId": WORLD, "settings": {"MaxPlayers": 12}}, {"revision": 4})
        self.assertEqual(self.line(), "Your saved changes aren’t in the running world yet. They work after Save and "
                                      "stop, then Start.")
        self.assertEqual(self.line()[:4], "Your", "it stays")
        self.hosting.engine.run.studio_scope.revision = 4
        self.assertEqual(self.line(), "")
        self.hosting.engine.run.studio_scope.revision = 3
        self.assertEqual(self.line(), "", "over for good")

    def test_every_page_that_saves_a_world_is_heard(self):
        """The app's own signal: a save on Settings, and what Creatures, Mod settings and Use in a world send."""
        self.runs_here(3)
        self.edit()
        self.strip.save.click()
        self.settle()
        self.assertTrue(self.line(), "the Settings tab's Save changes")
        for part in ({"gameIniOverrides": "a"}, {"iniOverrides": "a"}, {"settings": {"XPMultiplier": 2.0}, "mods": []}):
            self.old.waiting.clear()
            self.assertEqual(self.line(), "")
            self.model.world_updated.emit({"worldId": WORLD, "expectedRevision": 90, **part}, {"revision": 91})
            self.assertTrue(self.line(), part)

    def test_it_is_gone_once_the_world_has_stopped(self):
        self.runs_here(3)
        self.told.world_updated.emit({"worldId": WORLD, "mods": []}, {"revision": 4})
        self.hosting.engine.run = None
        self.assertEqual(self.line(), "")
        self.assertFalse(self.old.waits(WORLD))

    def test_a_rename_or_a_stopped_world_says_nothing(self):
        self.told.world_updated.emit({"worldId": WORLD, "settings": {"MaxPlayers": 12}}, {"revision": 4})
        self.runs_here(3)
        self.told.world_updated.emit({"worldId": WORLD, "name": "New name"}, {"revision": 5})
        self.assertEqual(self.line(), "")

    def listed(self, **changes):
        row = {**test_start_state.LISTED, "status": "running", "hostIsThisDevice": False, **changes}
        self.view.web.worlds = [row]

    def test_on_a_friends_pc_it_goes_with_the_stop(self):
        self.hosting.engine.run = None
        self.listed()
        self.told.world_updated.emit({"worldId": WORLD, "settings": {"MaxPlayers": 12}}, {"revision": 4})
        self.assertEqual(self.old.line(WORLD), "Your saved changes aren’t in the running world yet. They work the "
                                               "next time it starts.")
        self.listed(status="stopping")
        self.view.web.changed.emit()
        self.listed()
        self.view.web.changed.emit()
        self.assertEqual(self.old.line(WORLD), "")

    def test_on_a_friends_pc_nothing_is_claimed_after_a_blind_time(self):
        self.hosting.engine.run = None
        self.listed()
        self.view.web.loaded_at = 1000.0
        self.view.web.changed.emit()
        self.told.world_updated.emit({"worldId": WORLD, "settings": {"MaxPlayers": 12}}, {"revision": 4})
        self.view.web.loaded_at = 1200.0
        self.view.web.changed.emit()
        self.assertTrue(self.old.waits(WORLD))
        self.view.web.loaded_at = 1600.0
        self.view.web.changed.emit()
        self.assertFalse(self.old.waits(WORLD))

    def test_what_ran_here_isnt_taken_from_the_sites_late_list(self):
        self.hosting.engine.run = None
        self.listed(hostIsThisDevice=True)
        self.assertFalse(self.old.runs(WORLD))


class UnsavedTabsTests(UnsavedCase):
    def test_only_open_tabs_with_changes_count(self):
        self.assertEqual(unsaved_tabs(self.page), [])
        self.page.show_tab("settings")
        self.page.show_tab("mods")
        self.assertEqual(unsaved_tabs(self.page), [])
        tab = self.edit()
        self.assertEqual(unsaved_tabs(self.page), [("Settings", tab)])
