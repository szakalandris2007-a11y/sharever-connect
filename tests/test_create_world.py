"""Worlds step 2: New world in three steps (plan rev35, boards 01-11). A fake server only: nothing is sent
anywhere and no world is made."""
import os
import unittest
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
from sharever_connect.views.create_world import CreateWorldView, Draft, name_problem, preview_lines, request_body

NEW_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"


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
        self.assertIn("already have a world called Island Crew", name_problem("island crew", ["Island Crew"]))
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
        self.assertEqual([words for _icon, words in preview_lines(Draft())],
                         ["The Island", "PvE · Game defaults", "Me and friends I invite", "Hosted on this PC"])
        self.assertEqual(preview_lines(Draft(who="solo"))[2][1], "Only me")
        draft = Draft(name="Island Crew", style="pvp1000", pve=False, friends=("a", "b"))
        self.assertEqual(preview_lines(draft)[1:3], [("Rocket", "PvP · 1000x PvP"), ("Users", "Me and 2 friends")])
        self.assertEqual(preview_lines(Draft(style="pvp1000", pve=False, edits=(("XPMultiplier", 5.0),)))[1][1],
                         "PvP · 1000x PvP, adjusted")
        self.assertEqual(preview_lines(Draft(pve=False))[1][1], "PvP · Game defaults, adjusted")
        self.assertEqual(preview_lines(Draft(style="custom", edits=(("XPMultiplier", 5.0),)))[1][1], "PvE · Custom")
        crews = (Crew("c1", "Night Owls", "owner"),)
        self.assertEqual(preview_lines(Draft(who="crew", crew_id="c1"), crews)[2][1], "Night Owls")

    def test_step_one_needs_a_name_and_shows_the_paid_note(self):
        h = self.harness()
        view = h.view
        self.assertFalse(view.next_button.isEnabled())
        self.assertTrue(view.tiles["The Island"].isChecked())
        view.name_field.setText("Island Crew")
        self.assertTrue(view.next_button.isEnabled())
        self.assertEqual(view.preview.texts()[0:2], ["Island Crew", "The Island"])
        view.tiles["Aberration"].setChecked(True)
        self.assertFalse(view.paid_note.isHidden())
        self.assertEqual(view.preview.texts()[1], "Aberration")
        view.name_field.setText("x" * 52)
        self.assertEqual(view.counter.text(), "52 / 60")
        self.assertFalse(view.counter.isHidden())

    def test_a_name_already_used_keeps_continue_grey(self):
        h = self.harness()
        h.web.worlds = [{"worldId": "x", "name": "Island Crew", "role": "owner"}]
        h.view.name_field.setText("Island Crew")
        self.assertFalse(h.view.next_button.isEnabled())
        self.assertIn("already have a world", h.view.problem.text())

    def test_back_keeps_everything(self):
        h = self.harness()
        view = h.view
        view.name_field.setText("Island Crew")
        view.go_on()
        view.styles["pvp1000"].setChecked(True)
        view.go_on()
        self.assertEqual(view.next_button.text(), "Create world")
        view.go_back()
        view.go_back()
        self.assertEqual((view.step, view.name_field.text(), view.draft.style), (0, "Island Crew", "pvp1000"))

    def test_closing_asks_only_when_something_was_filled_in(self):
        h = self.harness()
        with patch.object(Dialog, "exec", lambda d: self.fail("nothing to discard")):
            h.view.close_flow()
        self.assertEqual(h.opened, [WORLDS])
        h.view.name_field.setText("Island")
        asked = []
        with patch.object(Dialog, "exec", lambda d: asked.append(d.heading.text()) or Dialog.DialogCode.Rejected):
            h.view.close_flow()
        self.assertEqual((asked, h.view.name_field.text()), (["Discard this new world?"], "Island"))

    def test_create_sends_once_invites_friends_and_opens_the_world(self):
        social = FakeSocial(friends=[person("u1", "Bence"), person("u2", "Dani"), person("u3", "Levi")])
        h = Harness(social)
        view = h.view
        view.name_field.setText("Island Crew")
        view.go_on()
        view.go_on()
        view.friend_boxes["u1"].setChecked(True)
        view.friend_boxes["u2"].setChecked(True)
        self.assertEqual(view.preview.texts()[3], "Me and 2 friends")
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

    def test_a_new_crew_is_made_first(self):
        social = FakeSocial()
        h = Harness(social)
        view = h.view
        view.name_field.setText("Night world")
        view.show_step(2)
        view.crew_card.setChecked(True)
        self.assertFalse(view.next_button.isEnabled())
        view.crew_name.setText("Night Owls")
        self.assertEqual(view.preview.texts()[3], "Night Owls")
        view.go_on()
        self.assertEqual([path for path, _ in social.calls], ["crews/create", "worlds/create"])
        self.assertEqual(social.calls[1][1]["crewId"], "c0ffee00-0000-4000-8000-000000000001")

    def test_who_plays_is_one_choice_of_three(self):
        """build13 (András): two options showed as chosen at once and switching was odd. One choice of three;
        only the chosen card shows its own controls."""
        social = FakeSocial()
        h = Harness(social)
        view = h.view
        view.show_step(2)
        cards = (view.solo_card, view.friends_card, view.crew_card)
        self.assertEqual([c.text() for c in cards], ["Only me", "Me and friends I invite", "My crew"])
        for card, who in zip(cards * 2, ("solo", "friends", "crew") * 2):
            card.setChecked(True)
            self.assertEqual([c.isChecked() for c in cards], [c is card for c in cards], who)
            self.assertEqual(view.draft.who, who)
            self.assertEqual(view.friend_details.isHidden(), who != "friends")
            self.assertEqual(view.crew_details.isHidden(), who != "crew")
        from PySide6.QtCore import QPoint
        from PySide6.QtTest import QTest
        frame = view.solo_card.parentWidget()
        QTest.mouseClick(frame, Qt.MouseButton.LeftButton, pos=QPoint(frame.width() - 10, frame.height() - 6))
        self.assertTrue(view.solo_card.isChecked(), "a click anywhere on the card picks it")
        self.assertFalse(view.crew_card.isChecked())
        view.name_field.setText("Just me")
        view.go_on()
        self.assertEqual(social.calls[-1][1]["privacy"], "private")

    def test_appearing_offline_blocks_create_and_says_so(self):
        h = self.harness(offline=True)
        h.view.name_field.setText("Island Crew")
        h.view.show_step(2)
        self.assertFalse(h.view.next_button.isEnabled())
        self.assertFalse(h.view.offline.isHidden())

    def test_a_refusal_keeps_the_form_and_says_why(self):
        social = FakeSocial(replies={"worlds/create": (None, "Hosting is turned off for this PC.", "forbidden")})
        h = Harness(social)
        h.view.name_field.setText("Island Crew")
        h.view.show_step(2)
        h.view.go_on()
        self.assertFalse(h.view.creating)
        self.assertIn("Hosting is turned off", h.view.problem.text())
        self.assertEqual((h.view.step, h.view.name_field.text()), (2, "Island Crew"))
        self.assertEqual(h.opened, [])

    def test_no_answer_reads_the_list_before_trying_again(self):
        social = FakeSocial(answer=False, replies={"worlds/list": {"worlds": [
            {"worldId": NEW_ID, "name": "Island Crew", "role": "owner"}]}})
        h = Harness(social)
        h.view.name_field.setText("Island Crew")
        h.view.show_step(2)
        h.view.go_on()
        self.assertEqual(h.view.next_button.text(), "Creating…")
        h.view.find_or_retry("Island Crew", None, False)   # what the 20 s timer does
        self.assertEqual([path for path, _ in social.calls], ["worlds/create", "worlds/list"])
        self.assertEqual(h.page.created, NEW_ID, "it was made: no second create")
        social2 = FakeSocial(answer=False, replies={"worlds/list": {"worlds": []}})
        h2 = Harness(social2)
        h2.view.name_field.setText("Island Crew")
        h2.view.show_step(2)
        h2.view.go_on()
        h2.view.attempt = None
        h2.view.find_or_retry("Island Crew", None, False)
        self.assertEqual([path for path, _ in social2.calls], ["worlds/create", "worlds/list", "worlds/create"])

    def test_new_world_is_a_page_under_worlds(self):
        self.assertEqual(NEW_WORLD, 8)


if __name__ == "__main__":
    unittest.main()


class PickOnPressTests(unittest.TestCase):
    """build13 (András): picking a map or a play style felt late and the tiles grew on hover."""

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
        self.addCleanup(host.deleteLater)
        QTest.mousePress(second, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        self.assertTrue(second.isChecked(), "chosen while still pressed")
        self.assertFalse(first.isChecked())
        QTest.mouseRelease(second, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        self.assertTrue(second.isChecked(), "letting go doesn't undo it")
        self.assertIsNone(pop.kind_of(second))
        self.assertIsNone(second.graphicsEffect())



class HowItPlaysTests(unittest.TestCase):
    """build13 (András): Game defaults, 1000x PvP and Custom; every one can be adjusted before it is made."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_the_1000x_table_is_the_agreed_one(self):
        from sharever_connect.ark_catalog import PVP_1000, WILD_DIFFICULTY, catalog
        self.assertEqual(WILD_DIFFICULTY, 10.0, "wild dinos up to level 300 (András, 16 Dec)")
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
        from sharever_connect.views.settings_editor import SettingsEditor, start_value
        editor = SettingsEditor("TheIsland", PVP_1000)
        self.addCleanup(editor.deleteLater)
        seen = []
        editor.changed.connect(seen.append)
        editor.search.setText("XPMultiplier")
        editor.show_list()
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

    def test_the_editor_shows_one_category_or_the_search(self):
        from sharever_connect.ark_catalog import CATEGORIES
        from sharever_connect.views.settings_editor import SettingsEditor
        editor = SettingsEditor("TheIsland", {})
        self.addCleanup(editor.deleteLater)
        built = len(editor.rows)
        self.assertGreater(built, 0)
        self.assertTrue(all(r.setting.category == CATEGORIES[0] for r in editor.rows.values()),
                        "only the first category is built at first")
        editor.search.setText("taming")
        editor.show_list()
        self.assertIn("match", editor.note.text())


class CreationFitsTests(unittest.TestCase):
    """build13: the fourth map column and the preview ran past a 1280 px window."""

    def test_the_map_grid_takes_as_many_columns_as_fit(self):
        from sharever_connect.map_tiles import MAX_PICKER_WIDTH, MIN_PICKER_WIDTH, MapGrid
        for width in range(2 * MIN_PICKER_WIDTH + 12, 2400, 7):
            columns = MapGrid.columns_for(width)
            tile = (width - 12 * (columns - 1)) / columns
            self.assertGreaterEqual(tile, MIN_PICKER_WIDTH - 0.01, width)
            self.assertTrue(tile <= MAX_PICKER_WIDTH or columns == 6, width)

    def test_the_preview_goes_under_the_form_when_narrow(self):
        from sharever_connect.views.create_world import PREVIEW_NARROW, PREVIEW_WIDE, preview_layout
        self.assertEqual(preview_layout(800), (False, PREVIEW_WIDE))
        self.assertEqual(preview_layout(1000), (True, PREVIEW_NARROW))
        self.assertEqual(preview_layout(1600), (True, PREVIEW_WIDE))


class ModsStepTests(unittest.TestCase):
    """build13 (András): mods belong in the creation flow. Pasted IDs and links, load order, names from Steam."""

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
        picker.move("889745138", -1)
        self.assertEqual([m[0] for m in picker.value()], ["889745138", "731604991"])
        picker.toggle("889745138", False)
        self.assertFalse(picker.value()[0][2])
        picker.remove("731604991")
        self.assertEqual(picker.value(), (("889745138", "", False),))
        picker.field.setText("not a mod")
        picker.add_pasted()
        self.assertEqual(picker.problem.text(), NOTHING_FOUND)
        self.assertTrue(seen)
        picker.deleteLater()

    def test_limit_of_200(self):
        from sharever_connect.views.mod_picker import FULL, MOD_LIMIT, ModPicker
        picker = ModPicker(lookup=lambda ids: {})
        picker.field.setText(" ".join(str(100000 + n) for n in range(MOD_LIMIT + 5)))
        picker.add_pasted()
        self.assertEqual(len(picker.value()), MOD_LIMIT)
        self.assertEqual(picker.problem.text(), FULL)
        picker.deleteLater()

    def test_the_body_carries_mods_in_order_and_fits_the_contract(self):
        from sharever_connect.views.create_world import Draft, preview_lines, request_body
        draft = Draft(name="Rex", mods=(("889745138", "Awesome SpyGlass!", True), ("731604991", "", False)))
        body = request_body(draft)
        self.assertEqual(body["mods"], [{"id": "889745138", "label": "Awesome SpyGlass!", "enabled": True},
                                        {"id": "731604991", "enabled": False}])
        self.assertIn("1 mod", preview_lines(draft)[1][1])
        self.assertNotIn("mods", request_body(Draft(name="Rex")))
        from sharever_connect import parity
        import jsonschema
        jsonschema.validate(body["mods"], parity.MODS)
