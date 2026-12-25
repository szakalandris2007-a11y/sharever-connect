"""New world on one page (0.5.6). A fake server only: nothing is sent anywhere and no world is made."""
import os
import unittest
from dataclasses import replace
from PySide6.QtCore import Qt
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from sharever_connect.components import Dialog
from sharever_connect.social import Crew, Friends, Person
from sharever_connect.views import create_world
from sharever_connect.views.common import NEW_WORLD, WORLDS
from sharever_connect.views.create_world import CreateWorldView, Draft, draft_line, name_problem, request_body

NEW_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"


def discard(widget):
    """A test's top-level widget, gone now. Its deleteLater would only run in the next event loop, which is a later
    test module's: there a SettingsEditor's few hundred rows took 220 ms to delete, inside test_layout_fit's
    settle(150), and the page was measured one layout pass early (22 Dec)."""
    import shiboken6
    if shiboken6.isValid(widget):
        widget.hide()
        shiboken6.delete(widget)


class FakeSocial:
    available = True

    def __init__(self, friends=(), crews=(), offline=False, answer=True, replies=None):
        self.friends = Friends(friends=tuple(friends))
        self.crews = tuple(crews)
        self.session = SimpleNamespace(appear_offline=offline)
        self.calls, self.invites, self.answer = [], [], answer
        self.replies = replies or {}
        self.pending = []

    def call(self, path, body, then, action):
        self.calls.append((path, body))
        reply = self.replies.get(path, {"worldId": NEW_ID, "revision": 1} if path == "worlds/create"
                                 else {"crewId": "c0ffee00-0000-4000-8000-000000000001"} if path == "crews/create"
                                 else {"worlds": []})
        if path == "worlds/create" and not self.answer:
            self.pending.append(then)
            return True
        if isinstance(reply, tuple):
            then(*reply)
        else:
            then(reply, None, None)
        return True

    def invite(self, world_id, user_ids, callback):
        self.invites.append((world_id, tuple(user_ids)))
        callback(len(user_ids), None)


class FakeWeb(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.worlds = []
        self.loads = 0

    def load(self):
        self.loads += 1


def person(user_id, name):
    return Person(user_id=user_id, name=name)


class Harness:
    def __init__(self, social):
        self.opened, self.toasts, self.selected = [], [], []
        self.web = FakeWeb()
        worlds = SimpleNamespace(web=self.web, select=self.selected.append)
        page = SimpleNamespace(created=None)
        window = SimpleNamespace(views=[None, worlds, page], change_appear_offline=lambda value: None)
        self.ctx = SimpleNamespace(social=social, window=window, open_view=self.opened.append,
                                   toast=lambda *a: self.toasts.append(a))
        self.view = CreateWorldView(self.ctx)
        self.page = page


class CreateWorldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def harness(self, **kwargs):
        return Harness(FakeSocial(**kwargs))

    def test_the_rules_for_a_name(self):
        self.assertEqual(name_problem("   "), create_world.NAME_MISSING)
        self.assertEqual(name_problem("  Island   Crew "), "")
        self.assertIn("already have a world with this name", name_problem("island crew", ["Island Crew"]))
        self.assertIn("60 characters", name_problem("x" * 61))
        for bad in ("Dino | Land", "Dino\x07Land", "Dino\x9bLand"):
            self.assertIn("special characters", name_problem(bad), repr(bad))

    def test_the_body_goes_in_one_call_with_this_pc_as_host(self):
        body = request_body(Draft(name=" Island  Crew ", map_name="Ragnarok", style="pvp1000", pve=False,
                                  edits=(("XPMultiplier", 2.0),)))
        self.assertEqual((body["name"], body["mapId"], body["privacy"], body["preset"], body["hostThisDevice"]),
                         ("Island Crew", "Ragnarok", "invite", "custom", True))
        # Typed, as sharever.app wants them (build13: "True" as text came back 400 invalid_request).
        self.assertIs(body["settings"]["serverPVE"], False)
        self.assertEqual(body["settings"]["XPMultiplier"], 2.0, "the player's edit wins over the preset")
        self.assertEqual(body["settings"]["TamingSpeedMultiplier"], 1000.0)
        self.assertIsInstance(body["settings"]["XPMultiplier"], float)
        self.assertIs(body["settings"]["ShowFloatingDamageText"], True)
        solo = request_body(Draft(name="A", who="solo"))
        self.assertEqual(solo["privacy"], "private")
        self.assertNotIn("crewId", body)
        crew = request_body(Draft(name="A", who="crew"), "c1")
        self.assertEqual((crew["privacy"], crew["crewId"]), ("crew", "c1"))
        from sharever_connect import parity
        schema = parity.V28["worlds/create"][0]
        self.assertTrue(set(body) <= set(schema["properties"]))

    def test_the_preview_follows_every_choice(self):
        self.assertEqual(draft_line(Draft()), "The Island · PvE · Official · Friends")
        self.assertTrue(draft_line(Draft(who="solo")).endswith(" · Only me"))
        draft = Draft(name="Island Crew", style="pvp1000", pve=False, friends=("a", "b"))
        self.assertEqual(draft_line(draft), "The Island · PvP · 1000x PvP · 2 friends")
        self.assertIn("1000x PvP, adjusted", draft_line(Draft(style="pvp1000", edits=(("XPMultiplier", 5.0),))))
        self.assertEqual(draft_line(Draft(pve=False, mods=(("731604991", "S+", True),))),
                         "The Island · PvP · Official · 1 mod · Friends")
        crews = (Crew("c1", "Night Owls", "owner"),)
        self.assertTrue(draft_line(Draft(who="crew", crew_id="c1"), crews).endswith(" · Night Owls"))

    def test_a_name_is_all_it_needs(self):
        """Every other choice has a good answer already: the free map, Official, PvE, friends."""
        h = self.harness()
        view = h.view
        self.assertFalse(view.create_button.isEnabled())
        self.assertEqual(view.problem.text(), create_world.NAME_MISSING)
        self.assertEqual(view.problem.property("role"), "small", "nothing is wrong yet, so nothing is red")
        self.assertTrue(view.tiles["The Island"].isChecked() and view.styles["defaults"].isChecked())
        view.name_field.setText("Island Crew")
        self.assertTrue(view.create_button.isEnabled())
        self.assertEqual(view.create_button.text(), "Create world")
        self.assertEqual((view.sum_name.text(), view.sum_line.text()),
                         ("Island Crew", "The Island · PvE · Official · Friends"))
        view.create_button.click()
        self.assertEqual([path for path, _ in h.ctx.social.calls], ["worlds/create"])

    def test_the_bar_and_the_notes_follow_the_choices(self):
        view = self.harness().view
        view.name_field.setText("Island Crew")
        self.assertEqual(view.paid_note.text(), "")
        view.tiles["Aberration"].setChecked(True)
        self.assertEqual(view.paid_note.text(), create_world.PAID_NOTE)
        view.styles["pvp1000"].setChecked(True)
        self.assertFalse(view.pve.isChecked(), "1000x PvP starts with PvP")
        self.assertEqual(view.sum_line.text(), "Aberration · PvP · 1000x PvP · Friends")
        view.name_field.setText("x" * 52)
        self.assertEqual(view.counter.text(), "52 / 60")
        self.assertFalse(view.counter.isHidden())

    def test_the_chosen_map_is_in_the_row_while_the_others_are_folded(self):
        view = self.harness().view
        self.assertFalse(view.maps.open)
        self.assertEqual(view.maps.more.text(), "All 12 maps")
        view.maps.more.click()
        view.tiles["Fjordur"].setChecked(True)
        self.assertEqual(view.maps.grid.tiles[0].map_name, "The Island", "no tile moves under the hand")
        view.maps.more.click()
        self.assertEqual(view.maps.grid.tiles[0].map_name, "Fjordur")
        self.assertEqual(len(set(view.maps.grid.tiles)), 12)

    def test_a_name_already_used_keeps_create_grey(self):
        h = self.harness()
        h.web.worlds = [{"worldId": "x", "name": "Island Crew", "role": "owner"}]
        h.view.name_field.setText("Island Crew")
        self.assertFalse(h.view.create_button.isEnabled())
        self.assertIn("already have a world", h.view.problem.text())
        self.assertEqual(h.view.problem.property("role"), "field-error")

    def test_another_worlds_settings_and_mods_in_one_press(self):
        """Start from… names the player's other worlds: their settings, PvE and mods go in together, with Undo."""
        reply = {"world": {"worldId": "w1", "name": "Old one", "map": "Ragnarok"},
                 "settings": {"XPMultiplier": 3.0, "serverPVE": False}, "mods": [
                     {"id": "731604991", "label": "S+", "enabled": True}]}
        social = FakeSocial(replies={"worlds/get": reply})
        h = Harness(social)
        h.web.worlds = [{"worldId": "w1", "name": "Old one", "role": "owner"},
                        {"worldId": "w2", "name": "Not mine", "role": "member"}]
        view = h.view
        view.name_field.setText("New one")
        menu = view.open_start_from()
        words = [action.text() for action in menu.actions()]
        self.assertIn("Old one", words)
        self.assertNotIn("Not mine", words)
        menu.close()
        self.assertTrue(view.copy_world(h.web.worlds[0]))
        self.assertEqual(dict(view.draft.edits).get("XPMultiplier"), 3.0)
        self.assertEqual([mod[0] for mod in view.draft.mods], ["731604991"])
        self.assertFalse(view.pve.isChecked())
        self.assertEqual(view.draft.name, "New one", "the name stays")

    def test_closing_asks_only_when_something_was_filled_in(self):
        h = self.harness()
        with patch.object(Dialog, "exec", lambda d: self.fail("nothing to discard")):
            h.view.go_back()
        self.assertEqual(h.opened, [WORLDS])
        h.view.name_field.setText("Island")
        asked = []
        with patch.object(Dialog, "exec", lambda d: asked.append(d.heading.text()) or Dialog.DialogCode.Rejected):
            h.view.go_back()
        self.assertEqual((asked, h.view.name_field.text()), (["Discard this new world?"], "Island"))

    def test_create_sends_once_invites_friends_and_opens_the_world(self):
        social = FakeSocial(friends=[person("u1", "Bence"), person("u2", "Dani"), person("u3", "Levi")])
        h = Harness(social)
        view = h.view
        view.name_field.setText("Island Crew")
        view.friend_boxes["u1"].setChecked(True)
        view.friend_boxes["u2"].setChecked(True)
        self.assertTrue(view.sum_line.text().endswith(" · 2 friends"))
        view.go_on()
        view.go_on()   # a second click while it's being made does nothing
        self.assertEqual([path for path, _ in social.calls], ["worlds/create"])
        self.assertEqual(social.invites, [(NEW_ID, ("u1", "u2"))])
        self.assertEqual(h.opened, [WORLDS])
        self.assertEqual(h.page.created, NEW_ID)
        h.web.worlds = [{"worldId": NEW_ID, "name": "Island Crew"}]
        h.web.changed.emit()
        QApplication.processEvents()
        self.assertEqual(h.selected, [("web", NEW_ID)])
        self.assertFalse(view.draft.touched())

    def test_a_second_world_can_be_made_right_after_the_first(self):
        """Walk of 24 Dec: the page stayed grey after a world was made, until Connect was started again."""
        social = FakeSocial()
        view = Harness(social).view
        for name in ("Island Crew", "Second World"):
            self.assertTrue(view.name_field.isEnabled() and view.back_link.isEnabled(), name)
            view.name_field.setText(name)
            self.assertTrue(view.create_button.isEnabled(), name)
            view.create_button.click()
        self.assertEqual([body["name"] for path, body in social.calls if path == "worlds/create"],
                         ["Island Crew", "Second World"])

    def test_settings_that_cant_be_sent_are_named_not_dropped(self):
        """20 Dec review: request_body dropped rejected settings and still said World created."""
        from sharever_connect.views.create_world import draft_settings, left_out_words
        social = FakeSocial()
        h = Harness(social)
        view = h.view
        view.name_field.setText("Island Crew")
        view.draft = replace(view.draft, edits=(("XPMultiplier", 2.0), ("NotARealSetting", 1),
                                                ("AlsoUnknown", True), ("MaxPlayers", "lots")))
        typed, problems = draft_settings(view.draft)
        self.assertEqual(sorted(problems), ["AlsoUnknown", "MaxPlayers", "NotARealSetting"])
        self.assertEqual(typed["XPMultiplier"], 2.0)
        view.go_on()
        sent = social.calls[-1][1]["settings"]
        self.assertNotIn("NotARealSetting", sent)
        title, words, kind = h.toasts[-1][:3]
        self.assertEqual(kind, "warning")
        self.assertIn("settings left out", title)
        self.assertEqual(words, "3 settings weren’t saved because Sharever doesn’t know them yet: "
                                "AlsoUnknown, MaxPlayers, NotARealSetting.")
        self.assertEqual(left_out_words({}), "")
        self.assertIn("and 2 more", left_out_words({f"K{n}": "x" for n in range(5)}))

    def test_a_new_crew_is_made_first(self):
        social = FakeSocial()
        h = Harness(social)
        view = h.view
        view.name_field.setText("Night world")
        view.crew_card.setChecked(True)
        self.assertFalse(view.create_button.isEnabled())
        view.crew_name.setText("Night Owls")
        self.assertTrue(view.sum_line.text().endswith(" · Night Owls"))
        view.go_on()
        self.assertEqual([path for path, _ in social.calls], ["crews/create", "worlds/create"])
        self.assertEqual(social.calls[1][1]["crewId"], "c0ffee00-0000-4000-8000-000000000001")

    def test_a_crew_just_made_is_kept_when_the_world_fails(self):
        """The crew list doesn't name it yet: that is no sign of a deleted crew, and no reason to make a second."""
        social = FakeSocial(replies={"worlds/create": (None, "Sharever can't do that now", "server_error")})
        view = Harness(social).view
        view.name_field.setText("Night world")
        view.crew_card.setChecked(True)
        view.crew_name.setText("Night Owls")
        view.go_on()
        self.assertTrue(view.create_button.isEnabled())
        view.go_on()
        self.assertEqual([path for path, _ in social.calls], ["crews/create", "worlds/create", "worlds/create"])

    def test_a_crew_deleted_meanwhile_is_not_sent(self):
        crews = (Crew("a", "Work people", "member"), Crew("b", "Family", "owner"))
        social = FakeSocial(crews=crews)
        view = Harness(social).view
        view.name_field.setText("Night world")
        view.crew_card.setChecked(True)
        view.crew_pick.setCurrentIndex(1)
        self.assertEqual(view.draft.crew_id, "b")
        social.crews = crews[:1]
        view.go_on()
        self.assertEqual(social.calls, [], "another crew is never taken unseen")
        self.assertEqual((view.draft.crew_id, view.crew_pick.currentText()), ("a", "Work people"))
        social.crews = ()
        view.refresh()
        self.assertEqual(view.draft.crew_id, "")

    def test_a_crew_from_the_short_sheet_deleted_before_the_last_step_is_not_sent(self):
        crews = (Crew("a", "Work people", "member"), Crew("b", "Family", "owner"))
        social = FakeSocial(crews=crews)
        view = Harness(social).view
        view.prefill("Night world", None, "crew", "b")
        self.assertEqual(view.draft.crew_id, "b")
        social.crews = crews[:1]
        view.refresh()
        self.assertEqual((view.draft.crew_id, view.crew_pick.currentText()), ("a", "Work people"))

    def test_who_plays_is_one_choice_of_three(self):
        """build13 (the owner): two options showed as chosen at once and switching was odd. One choice of three;
        only the chosen card shows its own controls."""
        social = FakeSocial(friends=[person("u1", "Bence")])
        h = Harness(social)
        view = h.view
        cards = (view.solo_card, view.friends_card, view.crew_card)
        self.assertEqual([c.text() for c in cards], ["Only me", "Friends", "My crew"])
        for card, who in zip(cards * 2, ("solo", "friends", "crew") * 2):
            card.setChecked(True)
            self.assertEqual([c.isChecked() for c in cards], [c is card for c in cards], who)
            self.assertEqual(view.draft.who, who)
            self.assertEqual(view.friend_details.isHidden(), who != "friends")
            self.assertTrue(view.who_line.text())
            self.assertEqual(view.crew_details.isHidden(), who != "crew")
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        tile = view.solo_card
        tile.resize(tile.sizeHint())
        QTest.mousePress(tile, Qt.MouseButton.LeftButton, pos=QPoint(tile.width() - 4, tile.height() - 4))
        self.assertTrue(tile.isChecked(), "a press anywhere on the tile picks it")
        QTest.mouseRelease(tile, Qt.MouseButton.LeftButton, pos=QPoint(tile.width() - 4, tile.height() - 4))
        self.assertFalse(view.crew_card.isChecked())
        view.name_field.setText("Just me")
        view.go_on()
        self.assertEqual(social.calls[-1][1]["privacy"], "private")

    def test_an_offline_pc_goes_online_first_with_the_same_button(self):
        h = self.harness(offline=True)
        h.ctx.window.change_appear_offline = lambda value: setattr(h.ctx.social.session, "appear_offline", value)
        h.view.name_field.setText("Island Crew")
        self.assertEqual((h.view.create_button.text(), h.view.problem.text()),
                         ("Go online", create_world.OFFLINE_SHORT))
        h.view.create_button.click()
        self.assertEqual(h.ctx.social.calls, [], "going online makes nothing yet")
        self.assertEqual((h.view.create_button.text(), h.view.create_button.isEnabled()), ("Create world", True))

    def test_a_refusal_keeps_the_form_and_says_why(self):
        social = FakeSocial(replies={"worlds/create": (None, "Hosting is turned off for this PC.", "forbidden")})
        h = Harness(social)
        h.view.name_field.setText("Island Crew")
        h.view.go_on()
        self.assertFalse(h.view.creating)
        self.assertIn("Hosting is turned off", h.view.problem.text())
        self.assertEqual(h.view.name_field.text(), "Island Crew")
        self.assertEqual(h.opened, [])

    def test_no_answer_reads_the_list_before_trying_again(self):
        social = FakeSocial(answer=False, replies={"worlds/list": {"worlds": [
            {"worldId": NEW_ID, "name": "Island Crew", "role": "owner"}]}})
        h = Harness(social)
        h.view.name_field.setText("Island Crew")
        h.view.go_on()
        self.assertEqual(h.view.create_button.text(), "Creating…")
        h.view.find_or_retry("Island Crew", None, False)   # what the 20 s timer does
        self.assertEqual([path for path, _ in social.calls], ["worlds/create", "worlds/list"])
        self.assertEqual(h.page.created, NEW_ID, "it was made: no second create")
        social2 = FakeSocial(answer=False, replies={"worlds/list": {"worlds": []}})
        h2 = Harness(social2)
        h2.view.name_field.setText("Island Crew")
        h2.view.go_on()
        h2.view.attempt = None
        h2.view.find_or_retry("Island Crew", None, False)
        self.assertEqual([path for path, _ in social2.calls], ["worlds/create", "worlds/list", "worlds/create"])

    def test_no_answer_after_the_link_dropped_unlocks_the_flow(self):
        social = FakeSocial(answer=False)
        h = Harness(social)
        h.view.name_field.setText("Island Crew")
        h.view.go_on()
        self.assertTrue(h.view.creating)
        social.call = lambda *_a: False   # signed out or the link dropped: the model sends nothing
        h.view.attempt = None
        h.view.find_or_retry("Island Crew", None, False)   # what the 20 s timer does
        self.assertFalse(h.view.creating, "never stuck on Creating…: Back, Esc and Cancel work again")
        self.assertIn("Look in Worlds", h.view.problem.text())
        h.view.go_on()
        h.view.social = lambda: None   # and with no account at all
        h.view.attempt = None
        h.view.find_or_retry("Island Crew", None, False)
        self.assertFalse(h.view.creating)

    def test_new_world_is_a_page_under_worlds(self):
        self.assertEqual(NEW_WORLD, 8)


if __name__ == "__main__":
    unittest.main()


class PickOnPressTests(unittest.TestCase):
    """build13 (the owner): picking a map or a play style felt late and the tiles grew on hover."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_a_map_is_chosen_on_press_and_never_grows(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QWidget, QHBoxLayout
        from sharever_connect import pop
        from sharever_connect.map_tiles import MapTile
        host = QWidget()
        row = QHBoxLayout(host)
        first, second = MapTile("The Island"), MapTile("Ragnarok")
        row.addWidget(first)
        row.addWidget(second)
        first.setChecked(True)
        host.show()
        self.addCleanup(discard, host)
        QTest.mousePress(second, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        self.assertTrue(second.isChecked(), "chosen while still pressed")
        self.assertFalse(first.isChecked())
        QTest.mouseRelease(second, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        self.assertTrue(second.isChecked(), "letting go doesn't undo it")
        self.assertIsNone(pop.kind_of(second))
        self.assertIsNone(second.graphicsEffect())



class HowItPlaysTests(unittest.TestCase):
    """build13 (the owner): Game defaults, 1000x PvP and Custom; every one can be adjusted before it is made."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_the_1000x_table_is_the_agreed_one(self):
        from sharever_connect.ark_catalog import PVP_1000, WILD_DIFFICULTY, catalog
        self.assertEqual(WILD_DIFFICULTY, 10.0, "wild dinos up to level 300 (the owner, 16 Dec)")
        self.assertEqual((PVP_1000["XPMultiplier"], PVP_1000["TamingSpeedMultiplier"],
                          PVP_1000["HarvestAmountMultiplier"], PVP_1000["EggHatchSpeedMultiplier"],
                          PVP_1000["BabyMatureSpeedMultiplier"], PVP_1000["MatingIntervalMultiplier"],
                          PVP_1000["OverrideOfficialDifficulty"], PVP_1000["DifficultyOffset"]),
                         (1000.0, 1000.0, 1000.0, 1000.0, 1000.0, 0.001, 10.0, 1.0))
        for key in PVP_1000:
            self.assertIsNotNone(catalog().setting(key), key)
        body = request_body(Draft(name="Rex", style="pvp1000", pve=False))
        self.assertIs(body["settings"]["serverPVE"], False)
        self.assertEqual(body["settings"]["ItemStackSizeMultiplier"], 100.0)

    def test_game_defaults_sends_only_its_switches(self):
        body = request_body(Draft(name="Rex"))
        self.assertEqual(set(body["settings"]), {"serverPVE", "AllowSharedConnections", "EnablePvPGamma",
                                                 "DisablePvEGamma", "ShowFloatingDamageText"})

    def test_the_editor_starts_from_the_preset_and_marks_changes(self):
        from sharever_connect.ark_catalog import PVP_1000, catalog
        from sharever_connect.views.settings_board import SettingsEditor
        from sharever_connect.views.settings_editor import start_value
        editor = SettingsEditor("TheIsland", PVP_1000)
        self.addCleanup(discard, editor)
        seen = []
        editor.changed.connect(seen.append)
        editor.search.setText("XPMultiplier")
        editor.show_search()
        row = editor.rows["XPMultiplier"]
        self.assertEqual(row.box.value(), 1000.0)
        self.assertTrue(row.mark.isHidden())
        row.box.setValue(250.0)
        self.assertEqual(seen[-1], {"XPMultiplier": 250.0})
        self.assertFalse(row.mark.isHidden())
        row.reset_value()
        self.assertEqual(seen[-1], {})
        self.assertEqual(start_value(catalog().setting("XPMultiplier"), {}), 1.0, "the game's default")
        self.assertNotIn("serverPVE", [s.key for s in editor.settings()], "PvE has its own switch")

    def test_the_editor_opens_on_simple_and_builds_a_category_when_opened(self):
        from sharever_connect.ark_catalog import CATEGORIES
        from sharever_connect.views.settings_board import SettingsEditor
        from sharever_connect.views.settings_editor import CATEGORY_ICONS
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        self.assertEqual((editor.view, editor.rows), ("simple", {}), "no full row is built before a category opens")
        self.assertTrue(editor.simple.isVisibleTo(editor))
        self.assertEqual(list(editor.folds), list(CATEGORIES))
        for name in editor.folds:
            self.assertTrue(CATEGORY_ICONS[name], "every category has its icon")
        editor.open_category("Taming")
        self.assertGreater(len(editor.rows), 0)
        self.assertTrue(all(r.setting.category == "Taming" for r in editor.rows.values()),
                        "only the opened category is built")
        self.assertFalse(editor.back_one(), "without a search it leaves the step to the page")

    def test_rows_never_become_windows_of_their_own(self):
        """A label shown before its row had a parent opened as its own window for a moment (and cost 15 ms a row)."""
        from PySide6.QtCore import QEvent, QObject
        from PySide6.QtWidgets import QApplication, QWidget
        from sharever_connect.views.settings_board import SettingsEditor

        class Windows(QObject):
            def __init__(self):
                super().__init__()
                self.shown = []

            def eventFilter(self, watched, event):   # noqa: N802
                if event.type() == QEvent.Type.Show and isinstance(watched, QWidget) and watched.isWindow():
                    self.shown.append(type(watched).__name__)
                return False

        app = QApplication.instance()
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        editor.show()
        watch = Windows()
        app.installEventFilter(watch)
        self.addCleanup(app.removeEventFilter, watch)
        for name in editor.folds:
            editor.open_category(name)
        editor.show_view("changed")
        editor.show_view("simple")
        editor.search.setText("speed")
        editor.show_search()
        self.assertEqual(watch.shown, [])

    def test_stack_size_says_that_items_keep_their_weight(self):
        from sharever_connect.views.settings_board import SettingsEditor
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        editor.search.setText("stack size")
        editor.show_search()
        stack = editor.rows["ItemStackSizeMultiplier"]
        self.assertEqual((stack.spec.kind, stack.box.value()), ("log", 1.0))
        self.assertIn("Items keep their weight, so full stacks get heavier", stack.why.tip_text)

    def test_stack_size_and_carry_weight_reach_the_right_ini_lines_and_1x_writes_nothing(self):
        """The fake server's part: what New world sends, rendered by the same code that writes the host's files."""
        from sharever_connect.ark_studio_config import render
        from sharever_connect.views.create_world import Draft, request_body
        from sharever_connect.ark_catalog import catalog
        from sharever_connect.views.settings_board import SettingsEditor
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        seen = []
        editor.changed.connect(seen.append)
        for key in ("ItemStackSizeMultiplier", "PerLevelStatsMultiplier_Player[7]"):
            editor.row(catalog().setting(key))
        editor.rows["ItemStackSizeMultiplier"].box.setValue(10.0)
        editor.rows["PerLevelStatsMultiplier_Player[7]"].slider.setValue(
            editor.rows["PerLevelStatsMultiplier_Player[7]"].spec.to_position(2.0))
        body = request_body(Draft(name="Rex", edits=tuple(seen[-1].items())))
        self.assertEqual(body["settings"]["ItemStackSizeMultiplier"], 10.0)
        self.assertEqual(body["settings"]["PerLevelStatsMultiplier_Player[7]"], 2.0)
        gus, game = render("", "", {"ItemStackSizeMultiplier": 10.0, "PerLevelStatsMultiplier_Player[7]": 2.0}, [])
        self.assertRegex(gus, r"(?s)\[ServerSettings\][^\[]*\nItemStackSizeMultiplier=10")
        self.assertNotIn("PerLevelStatsMultiplier", gus)
        self.assertRegex(game, r"(?s)\[/script/shootergame\.shootergamemode\][^\[]*PerLevelStatsMultiplier_Player\[7\]=2")
        self.assertNotIn("ItemStackSizeMultiplier", game)
        editor.rows["ItemStackSizeMultiplier"].box.setValue(1.0)
        editor.rows["PerLevelStatsMultiplier_Player[7]"].reset_value()
        self.assertEqual(seen[-1], {}, "back at 1x: nothing to send")
        body = request_body(Draft(name="Rex", edits=tuple(seen[-1].items())))
        self.assertNotIn("ItemStackSizeMultiplier", body["settings"])
        self.assertNotIn("PerLevelStatsMultiplier_Player[7]", body["settings"])

    def test_the_search_finds_settings_in_every_category(self):
        from sharever_connect.views.settings_board import SettingsEditor
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        editor.open_category("Breeding")
        editor.search.setText("taming")
        editor.show_search()
        self.assertIn("match", editor.found_note.text())
        shown = {r.setting.category for r in editor.rows.values() if not r.isHidden() and r.parent() is not None
                 and editor.found_layout.indexOf(r) >= 0}
        self.assertGreater(len(shown), 1, "a search isn't limited to the open category")
        editor.search.setText("zzzz-nothing")
        editor.show_search()
        self.assertIn("Nothing matches", editor.found_note.text())
        self.assertTrue(editor.back_one())
        self.assertEqual(editor.search.text(), "")


class SettingSliderTests(unittest.TestCase):
    """20 Dec (the owner): multipliers and bounded numbers slide, full width from the start, a mark at the default."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])   # run alone, it built widgets with no application

    def test_every_multiplier_slides_on_a_log_scale_marked_at_its_default(self):
        from sharever_connect.ark_catalog import catalog
        from sharever_connect.setting_ranges import is_multiplier, spec_for
        multipliers = [s for s in catalog().form(None) if is_multiplier(s)]
        self.assertGreater(len(multipliers), 100)
        for setting in multipliers:
            spec = spec_for(setting)
            self.assertIsNotNone(spec, setting.key)
            self.assertEqual(spec.kind, "log", setting.key)
            if spec.mark:
                self.assertLessEqual(spec.low, spec.mark, setting.key)
                self.assertGreaterEqual(spec.high, spec.mark, setting.key)
        spec = spec_for(catalog().setting("XPMultiplier"))
        low, high = spec.positions()
        self.assertEqual(spec.to_value(spec.to_position(1.0)), 1.0)
        self.assertAlmostEqual(spec.to_position(2.0) - spec.to_position(1.0),
                               spec.to_position(1.0) - spec.to_position(0.5), delta=1, msg="log: 2x as far as 0.5x")
        self.assertEqual(spec.to_value(spec.to_position(1.5)), 1.5, "slider stops are round numbers")

    def test_a_preset_value_past_the_usual_range_widens_the_slider(self):
        from sharever_connect.ark_catalog import catalog
        from sharever_connect.setting_ranges import spec_for
        spec = spec_for(catalog().setting("XPMultiplier"), 1000.0)
        self.assertGreaterEqual(spec.high, 1000.0)
        self.assertEqual(spec.to_position(1000.0), spec.positions()[1])
        small = spec_for(catalog().setting("XPMultiplier"), 0.001)
        self.assertLessEqual(small.low, 0.001)

    def test_bounded_numbers_slide_and_unbounded_ones_keep_a_field(self):
        from sharever_connect.ark_catalog import catalog
        from sharever_connect.setting_ranges import BOUNDS, spec_for
        known = {s.key for s in catalog().form(None)}
        for key in BOUNDS:
            if key in known:
                spec = spec_for(catalog().setting(key))
                self.assertEqual(spec.kind, "linear", key)
        for setting in catalog().form(None):
            if setting.type in ("boolean", "text"):
                self.assertIsNone(spec_for(setting), setting.key)

    def test_the_slider_and_the_box_move_together_and_the_box_keeps_exact_values(self):
        from sharever_connect.views.settings_board import SettingsEditor
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        editor.open_category("Taming")
        row = editor.rows["TamingSpeedMultiplier"]
        self.assertIsNotNone(row.slider)
        seen = []
        editor.changed.connect(seen.append)
        row.slider.setValue(row.spec.to_position(4.0))
        self.assertEqual(row.box.value(), 4.0)
        self.assertEqual(seen[-1], {"TamingSpeedMultiplier": 4.0})
        row.box.setValue(3.1234)
        self.assertEqual(row.slider.value(), row.spec.to_position(3.1234))
        self.assertEqual(row.box.value(), 3.1234, "the slider moving doesn't round a typed value")
        self.assertFalse(row.mark.isHidden())
        row.reset_value()
        self.assertEqual(row.box.value(), 1.0)
        self.assertEqual(seen[-1], {})

    def test_no_rows_are_built_ahead_while_a_slider_is_dragged(self):
        # 24 Dec: a drag is no animation, so four rows were built inside every step of it. They wait for the hand.
        import time
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from sharever_connect.views.settings_board import SettingsEditor
        app = QApplication.instance() or QApplication([])
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        editor.resize(1100, 800)
        editor.show()
        editor.open_category("Taming")
        for _ in range(5):
            app.processEvents()
        slider = editor.rows["TamingSpeedMultiplier"].slider
        window = editor.windowHandle()
        left, width = slider._track()

        def at(share):
            return slider.mapTo(editor.window(), QPoint(round(left + width * share), slider.height() // 2))

        def turn(seconds, until=lambda: False):
            end = time.perf_counter() + seconds
            while time.perf_counter() < end and not until():
                app.processEvents()
                time.sleep(0.002)

        QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(0.1))
        try:
            turn(0.02)
            built = len(editor.rows)
            self.assertLess(built, len(editor.settings()), "some rows are still to be built")
            for step in range(1, 9):
                QTest.mouseMove(window, at(0.1 + step / 10))
                turn(0.02)
            self.assertEqual(len(editor.rows), built, "none is built under the hand")
        finally:
            QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(0.9))
        turn(10, lambda: len(editor.rows) == len(editor.settings()))
        self.assertEqual(len(editor.rows), len(editor.settings()), "and all of them once it lets go")

    def test_a_slider_drags_from_the_first_press_and_the_wheel_leaves_it(self):
        # the owner (21 Dec): a slider had to be clicked before it would drag. One press on the handle or anywhere on
        # the track, then a move, in one gesture: the value follows the mouse at every step, without a stall. The
        # press goes through the window, the way a real one reaches the slider through its row and page.
        import time
        from PySide6.QtCore import QPoint, QPointF
        from PySide6.QtGui import QWheelEvent
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication
        from sharever_connect.views.settings_board import SettingsEditor
        app = QApplication.instance() or QApplication([])
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        editor.resize(1100, 800)
        editor.show()
        editor.open_category("Taming")
        for _ in range(5):
            app.processEvents()
        row = editor.rows["TamingSpeedMultiplier"]
        slider = row.slider
        start = slider.value()
        left, width = slider._track()
        handle = slider._x(start, left, width)
        window = editor.windowHandle()

        def at(x):
            return slider.mapTo(editor.window(), QPoint(round(x), slider.height() // 2))

        for label_, first in (("handle", handle), ("track", left + width * 0.1)):
            values, boxes, spent = [], [], []
            QTest.mousePress(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(first))
            app.processEvents()
            values.append(slider.value())
            for step in range(1, 9):
                x = first + (left + width * 0.9 - first) * step / 8
                began = time.perf_counter()
                QTest.mouseMove(window, at(x))
                app.processEvents()
                spent.append((time.perf_counter() - began) * 1000)
                values.append(slider.value())
                boxes.append(row.box.value())
            QTest.mouseRelease(window, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, at(x))
            app.processEvents()
            self.assertEqual(values[1:], sorted(values[1:]), f"{label_}: it followed the mouse {values}")
            self.assertGreater(len(set(values)), 6, f"{label_}: a new value at every step {values}")
            self.assertFalse(slider.isSliderDown(), f"{label_}: let go")
            self.assertEqual(boxes[-1], row.spec.to_value(values[-1]), f"{label_}: the box moved with it")
            self.assertLess(max(spent), 16, f"{label_}: each step of the drag in time {spent}")
            if label_ == "track":
                self.assertEqual(values[0], slider._value_at(first), "a press on the track puts the handle there")
        # The wheel over a slider scrolls the page and leaves the value.
        value = slider.value()
        centre = QPointF(slider.width() / 2, slider.height() / 2)
        wheel = QWheelEvent(centre, QPointF(slider.mapToGlobal(centre.toPoint())), QPoint(0, 0), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
                            False)
        QApplication.sendEvent(slider, wheel)
        self.assertEqual(slider.value(), value)

    def test_a_blank_per_stat_multiplier_shows_one_and_sends_nothing_until_moved(self):
        from sharever_connect.views.settings_board import SettingsEditor
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(discard, editor)
        seen = []
        editor.changed.connect(seen.append)
        editor.open_category("Stats")
        row = editor.rows["PerLevelStatsMultiplier_Player[0]"]
        self.assertEqual(row.box.value(), 1.0)
        self.assertIsNotNone(row.slider)
        self.assertEqual(seen, [], "showing the game's normal sends nothing")
        row.box.setValue(2.0)
        self.assertEqual(seen[-1], {"PerLevelStatsMultiplier_Player[0]": 2.0})
        row.reset_value()
        self.assertEqual(seen[-1], {})
        self.assertEqual(row.box.value(), 1.0)

    def test_the_help_line_leaves_the_default_to_the_control(self):
        from sharever_connect.setting_ranges import help_without_default, shown_default
        from sharever_connect.ark_catalog import catalog
        self.assertEqual(help_without_default("How fast taming goes. Default: 1.0."), "How fast taming goes.")
        self.assertEqual(shown_default(catalog().setting("XPMultiplier")), "1×")


class CreationFitsTests(unittest.TestCase):
    """build13: the fourth map column and the preview ran past a 1280 px window."""

    def test_the_map_grid_takes_as_many_columns_as_fit(self):
        from sharever_connect.map_tiles import MAX_PICKER_WIDTH, MIN_PICKER_WIDTH, MOST_COLUMNS, MapGrid
        for width in range(MIN_PICKER_WIDTH, 2400, 7):
            columns = MapGrid.columns_for(width)
            tile = (width - 12 * (columns - 1)) / columns
            self.assertGreaterEqual(tile, MIN_PICKER_WIDTH - 0.01, width)
            self.assertTrue(tile <= MAX_PICKER_WIDTH or columns == MOST_COLUMNS, width)

    def test_three_maps_to_a_row_in_a_normal_window_each_half_as_big_again(self):
        """20 Dec (the owner): the tiles were small (about 140 px at 1360 x 900, four or more to a row)."""
        from sharever_connect.map_tiles import MapGrid, type_sizes
        for width in range(588, 1000, 4):   # the picker's width from 800 to 1920 px windows (preview beside it)
            columns = MapGrid.columns_for(width)
            self.assertEqual(columns, 3, width)
            self.assertGreaterEqual((width - 24) / 3, 1.3 * 140, width)
        self.assertGreater(type_sizes(300)[0], type_sizes(180)[0], "the name grows with the tile")
        self.assertGreater(type_sizes(300)[1], type_sizes(180)[1], "and so does the chip")


class ModsStepTests(unittest.TestCase):
    """build13 (the owner): mods belong in the creation flow. Pasted IDs and links, load order, names from Steam."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_ids_from_links_and_numbers(self):
        from sharever_connect.views.mod_picker import workshop_ids
        text = ("https://steamcommunity.com/sharedfiles/filedetails/?id=731604991, 1404697612\n"
                "steamcommunity.com/workshop/filedetails/?l=en&id=889745138 731604991 12 abc")
        self.assertEqual(workshop_ids(text), ["731604991", "889745138", "1404697612"])
        self.assertEqual(workshop_ids("nothing here 1234"), [])

    def test_add_order_toggle_remove(self):
        from sharever_connect.views.mod_picker import ModPicker, NOTHING_FOUND
        asked = []
        picker = ModPicker(lookup=lambda ids: asked.append(ids) or {"731604991": "Structures Plus (S+)"})
        seen = []
        picker.changed.connect(seen.append)
        picker.field.setText("731604991 889745138")
        picker.add_pasted()
        self.assertEqual(asked, [["731604991", "889745138"]])
        self.assertEqual(picker.value(), (("731604991", "Structures Plus (S+)", True), ("889745138", "", True)))
        picker.field.setText("731604991")
        picker.add_pasted()
        self.assertEqual(len(picker.value()), 2, "no repeats")
        picker.shift("889745138", -1)
        self.assertEqual([m[0] for m in picker.value()], ["889745138", "731604991"])
        picker.toggle("889745138", False)
        self.assertFalse(picker.value()[0][2])
        picker.remove("731604991")
        self.assertEqual(picker.value(), (("889745138", "", False),))
        picker.field.setText("not a mod")
        picker.add_pasted()
        self.assertEqual(picker.problem.text(), NOTHING_FOUND)
        self.assertTrue(seen)
        discard(picker)

    def test_limit_of_200(self):
        from sharever_connect.views.mod_picker import FULL, MOD_LIMIT, ModPicker
        picker = ModPicker(lookup=lambda ids: {})
        picker.field.setText(" ".join(str(100000 + n) for n in range(MOD_LIMIT + 5)))
        picker.add_pasted()
        self.assertEqual(len(picker.value()), MOD_LIMIT)
        self.assertEqual(picker.problem.text(), FULL)
        discard(picker)

    def test_the_body_carries_mods_in_order_and_fits_the_contract(self):
        from sharever_connect.views.create_world import Draft, draft_line, request_body
        draft = Draft(name="Rex", mods=(("889745138", "Awesome SpyGlass!", True), ("731604991", "", False)))
        body = request_body(draft)
        self.assertEqual(body["mods"], [{"id": "889745138", "label": "Awesome SpyGlass!", "enabled": True},
                                        # the site refuses a mod without a label (ParityMods)
                                        {"id": "731604991", "label": "Workshop mod 731604991", "enabled": False}])
        self.assertIn(" · 1 mod · ", draft_line(draft))
        self.assertNotIn("mods", request_body(Draft(name="Rex")))
        from sharever_connect import parity
        import jsonschema
        jsonschema.validate(body["mods"], parity.MODS)
