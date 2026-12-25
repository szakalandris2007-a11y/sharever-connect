"""The Creatures sheet (0.5.5): what it reads, what a switch changes, and the one save it sends."""
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QHelpEvent, QPixmap, QRegion
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

import sharever_connect
from sharever_connect import creature_rules
from sharever_connect.ark_worlds import World
from sharever_connect.components import apply_theme
from sharever_connect.creature_count import Kind, Living
from sharever_connect.creatures import NEVER, NONE, ON, OTHER_MAPS, SOME, STOPPED, UNSURE, Creature
from sharever_connect.social_qt import NOT_CONNECTED, PARITY_ERRORS
from sharever_connect.views import creature_cards, world_creatures
from sharever_connect.views.creature_cards import GAP, UNKNOWN_HEAD, WHOLE, CreatureCards, Row, head_for, head_picture, tint_for, \
    whole_state
from sharever_connect.views.world_creatures import AMOUNT, HOW, READ_ONLY, STALE, CreaturesSheet, Found
from tests.save_builder import Save
from tests.test_world_settings_tab import WORLD, FakeSocial

PF = "839162288"
REX = Creature("Rex_Character_BP_C", "Rex", "Rex", zones=True)
TOXIC = Creature("Toxic_Rex_C", "Toxic Rex", "ToxicRex", PF, parent=REX.cls)
CHAOS = Creature("Chaos_Rex_C", "Chaos Rex", "ChaosRex", PF, parent=REX.cls)
DODO = Creature("Dodo_Character_BP_C", "Dodo", "Dodo", zones=True, tameable=False)
BOSS = Creature("Broodmother_C", "Broodmother", "Spider", boss=True, lives=NEVER)
WYVERN = Creature("Wyvern_C", "Wyvern", "Wyvern", lives=OTHER_MAPS)
FOUND = Found((REX, TOXIC, CHAOS, DODO, BOSS, WYVERN),
              Living({REX.cls: Kind(5, 1), TOXIC.cls: Kind(3), DODO.cls: Kind(40)}), {PF: "Primal Fear"})
HEADER = f"[{creature_rules.SECTION}]\n"
EDITABLE = {"worldId": WORLD, "revision": 3, "role": "owner", "canEdit": True, "mapId": "Ragnarok",
            "settings": {"MaxPlayers": 10}, "gameIniOverrides": HEADER + "bUseCorpseLocator=True\n"}


class CreaturesSheetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def sheet(self, *args, **kwargs):
        """The sheet as it stands a moment after it opened: the pages behind its list are built too."""
        sheet = self.new_sheet(*args, **kwargs)
        until = time.monotonic() + 5
        while sheet.unbuilt and time.monotonic() < until:
            self.app.processEvents()
        self.assertEqual(sheet.unbuilt, [])
        return sheet

    def new_sheet(self, editable=EDITABLE, update=({"revision": 4}, None, None), found=FOUND, respawn=None):
        self.social = FakeSocial({"worlds/get": (dict(editable), None, None), "worlds/update": update})
        self.toasts, self.readers = [], []
        host = QWidget()
        host.resize(1100, 860)
        host.show()

        def read(then):
            self.readers.append(then)
            if found is not None:
                then(found)

        sheet = CreaturesSheet(host, WORLD, "Ragnarok", self.social.call, lambda *a: self.toasts.append(a), read,
                               respawn)
        sheet.show()
        self.addCleanup(host.close)
        self.addCleanup(sheet.hide)
        return sheet

    def test_the_pages_behind_the_list_come_after_it_or_with_the_first_press(self):
        """25 Dec: built with the sheet, they held its opening a third longer."""
        sheet = self.new_sheet()
        self.assertEqual(len(sheet.unbuilt), 2)
        sheet.open_one("rex")                                # faster than anybody can press
        self.assertEqual((sheet.unbuilt, sheet.one_title.text()), ([], "Rex"))
        self.assertEqual(len(sheet.kinds.rows), 3)
        for _ in range(20):
            self.app.processEvents()
        self.assertEqual(len(sheet.findChildren(CreatureCards)), 2, "built once")

    def test_a_mods_long_names_never_widen_the_smallest_window(self):
        long = "An Extraordinarily Long Creature Name & More " * 12
        odd = Creature("Odd_Rex_C", long + "Rex", "OddRex", PF, parent=REX.cls)
        alone = Creature("Odd_C", long, "Odd", PF)
        apply_theme(self.app)                        # before the window, as the app does
        sheet = self.sheet(found=Found((REX, odd, alone), Living({REX.cls: Kind(5), odd.cls: Kind(2), alone.cls: Kind(1)}),
                                       {PF: "A mod with a name that is as long as Steam lets anybody write one " * 2}),
                           respawn=lambda on: None)
        host = sheet.parentWidget()
        host.resize(800, 600)
        sheet.fit()
        sheet.switch_species("rex", 1)
        sheet.set_amount(AMOUNT, 0.5)
        lone = next(key for key in sheet.by_key if key != "rex")
        for page, place in (("list", (None,)), ("species", ("rex",)), ("kind", ("rex", odd.key)),
                            ("a species of one kind", (lone, alone.key))):
            sheet.show_page(*place)
            self.app.processEvents()
            sheet.fit()
            self.assertLessEqual(sheet.width(), 800, page)
            self.assertLessEqual(sheet.minimumSizeHint().width(), 800, page)
            self.assertLessEqual(sheet.height(), 600, page)

    def test_a_page_never_makes_a_small_window_grow(self):
        """0.5.6: for a moment both pages stood in it, and it kept their height: 640 px in a window of 600."""
        apply_theme(self.app)
        for width, height in ((800, 600), (900, 640), (1100, 700)):
            sheet = self.sheet()
            sheet.parentWidget().resize(width, height)
            sheet.fit()
            size = sheet.size()
            kind = sheet.by_key["rex"].kinds[0].key
            for place in (("rex",), ("rex", kind), ("rex",), (None,), ("rex", kind)):
                sheet.show_page(*place)
                for _ in range(3):
                    self.app.processEvents()
                self.assertLessEqual(sheet.height(), max(size.height(), 584), (width, height, place))
            sheet.show_page(None)
            self.app.processEvents()
            self.assertEqual(sheet.size(), size, (width, height))

    def updates(self):
        return [body for path, body in self.social.calls if path == "worlds/update"]

    def test_the_list_shows_what_lives_here_most_first(self):
        sheet = self.sheet()
        self.assertEqual([(row.title, row.number, row.states) for row in sheet.list.rows],
                         [("Dodo", "40", (ON, NONE)), ("Rex", "8", (ON, ON))])
        self.assertEqual(sheet.numbers.text(), "48 wild creatures · 6% from mods")
        self.assertTrue(sheet.detail.isHidden(), "nothing to say")
        self.assertEqual(sheet.how.tip_text, HOW)
        self.assertFalse(sheet.confirm_button.isEnabled())
        self.assertTrue(sheet.discard.isHidden())
        sheet.pick("all")
        self.assertEqual([row.title for row in sheet.list.rows], ["Dodo", "Rex", "Wyvern"],
                         "with the creatures of other maps, never a boss that isn’t wild")

    def test_modded_off_and_plain_on_is_one_press_and_one_save(self):
        sheet = self.sheet()
        sheet.switch_species("rex", 1)
        self.assertEqual(sheet.list.rows[1].states, (ON, STOPPED))
        self.assertTrue(sheet.list.rows[1].marked)
        self.assertEqual(sheet.note.text(), "1 species changed")
        sheet.save_changes()
        self.assertEqual(self.updates(), [{
            "worldId": WORLD, "expectedRevision": 3, "gameIniOverrides":
            EDITABLE["gameIniOverrides"] + 'NPCReplacements=(FromClassName="Chaos_Rex_C",ToClassName="")\n'
            'NPCReplacements=(FromClassName="Toxic_Rex_C",ToClassName="")\n'}])
        self.assertEqual(self.toasts[-1][0], "Creatures saved")
        self.assertEqual((sheet.revision, sheet.changes, sheet.note.text()), (4, {}, ""))
        sheet.switch_species("rex", 1)                       # and back on: the world's text as it was
        sheet.save_changes()
        self.assertEqual(self.updates()[-1]["gameIniOverrides"], EDITABLE["gameIniOverrides"])
        self.assertEqual(self.updates()[-1]["expectedRevision"], 4)

    def test_a_switch_and_back_is_no_change(self):
        sheet = self.sheet()
        sheet.switch_species("dodo", 0)
        sheet.switch_species("dodo", 0)
        self.assertEqual(sheet.note.text(), "")
        self.assertFalse(sheet.confirm_button.isEnabled())
        sheet.save_changes()
        self.assertEqual(self.updates(), [])

    def test_some_kinds_off_shows_in_the_middle_and_a_press_turns_all_on(self):
        sheet = self.sheet()
        sheet.open_one("rex")
        self.assertEqual([row.title for row in sheet.kinds.rows], ["Rex", "Toxic Rex", "Chaos Rex"])
        sheet.switch_kind(TOXIC.key, 0)
        self.assertEqual(sheet.kinds.rows[1].states, (STOPPED,))
        self.assertEqual(sheet.list.rows[1].states, (ON, SOME))
        sheet.switch_species("rex", 1)
        self.assertEqual(sheet.list.rows[1].states, (ON, ON))

    def test_damage_and_taming(self):
        sheet = self.sheet()
        sheet.open_one("rex")
        sheet.open_one_kind(TOXIC.key)
        sheet.kind_damage.slider.setValue(world_creatures.DAMAGE_STEPS.index(2))
        sheet.kind_tame.click()
        self.assertEqual(sheet.rules.deals, {TOXIC.key: 2.0})
        self.assertEqual(sheet.rules.untameable, {TOXIC.key})
        self.assertEqual(sheet.kind_row(sheet.one_kind()).detail, "2× damage · Can’t be tamed here")
        sheet.show_page(None)
        self.assertTrue(sheet.list.rows[1].marked)
        sheet.discard_changes()
        self.assertFalse(sheet.rules)

    def test_how_common_goes_for_all_of_one_tag_and_is_saved_as_one_line(self):
        base = Creature("Wyvern_C", "Wyvern", "Wyvern", lives=NEVER)
        fire = Creature("Fire_Wyvern_C", "Fire Wyvern", "Wyvern", parent=base.cls, zones=True, picked=True)
        ice = Creature("Ice_Wyvern_C", "Ice Wyvern", "Wyvern", parent=base.cls, zones=True, picked=True)
        alpha = Creature("Mega_Fire_Wyvern_C", "Alpha Fire Wyvern", "Wyvern", parent=fire.cls)
        sheet = self.sheet(found=Found((base, fire, ice, alpha), Living({fire.cls: Kind(4), alpha.cls: Kind(6)}), {}))
        key = sheet.list.rows[0].key
        self.assertEqual(sheet.list.rows[0].detail, "3 kinds")
        sheet.show_page(key, fire.key)
        self.assertEqual((sheet.kind_common.isHidden(), sheet.kind_with.isHidden()), (False, True))
        self.assertIn("Also changes Ice Wyvern.", sheet.kind_common.about.text())
        sheet.kind_common.slider.setValue(4)
        self.assertEqual((sheet.kind_common.words.text(), sheet.note.text()), ("Many more", "1 species changed"))
        sheet.show_page(key)
        self.assertEqual({row.title: "More common" in row.detail for row in sheet.kinds.rows},
                         {"Fire Wyvern": True, "Ice Wyvern": True, "Alpha Fire Wyvern": False})
        sheet.show_page(key, alpha.key)
        self.assertEqual((sheet.kind_common.isHidden(), sheet.kind_with.isHidden()), (True, False))
        self.assertTrue(sheet.kind_source.isHidden())
        sheet.show_page(key, fire.key)
        sheet.switch_kind(fire.key, 0)
        self.assertTrue(sheet.kind_common.isHidden(), "an animal that is off has no number")
        self.assertIn("Alpha Fire Wyvern has its own switch.", sheet.kind_on_row.about.text())
        sheet.switch_kind(fire.key, 0)
        sheet.pick("changed")
        self.assertEqual(len(sheet.list.rows), 1)
        sheet.save_changes()
        self.assertIn("DinoSpawnWeightMultipliers=(DinoNameTag=Wyvern,SpawnWeightMultiplier=5)",
                      self.updates()[0]["gameIniOverrides"])

    def test_an_alpha_leads_to_the_creature_it_comes_with(self):
        rex = Creature("Rex_Character_BP_C", "Rex", "Rex", zones=True, picked=True)
        alpha = Creature("MegaRex_C", "Alpha T-Rex", "Elite Rex", parent=rex.cls, turns_from=(rex.cls,))
        sheet = self.sheet(found=Found((rex, alpha), Living({rex.cls: Kind(5)}), {}))
        self.assertEqual(sheet.kind_common.words.width(), sheet.kind_damage.words.width())
        sheet.show_page("rex", alpha.key)
        self.assertEqual(sheet.kind_with.about.text(),
                         "Some Rex turn into this one. More of them means more of these.")
        sheet.kind_source.click()
        self.assertEqual((sheet.open_species, sheet.open_kind), ("rex", rex.key))

    def test_every_handle_is_where_its_value_belongs(self):
        """The rule of tests/test_b27_slider_routes, for the steps here: placing a handle is no edit."""
        sheet = self.sheet()
        moved = []
        for row, steps in ((sheet.kind_damage, world_creatures.DAMAGE_STEPS),):
            row.moved.connect(moved.append)
            self.assertEqual((row.slider.minimum(), row.slider.maximum()), (0, len(steps) - 1))
            self.assertEqual(row.slider.mark, steps.index(1))
            for value in steps:
                row.show_value(value)
                place = steps.index(value)
                self.assertEqual((row.slider.value(), row.slider.sliderPosition()), (place, place))
            row.show_value(steps[-1] * 3)          # from a file: as it is, the handle at the nearest step
            self.assertEqual((row.slider.value(), row.words.text()), (len(steps) - 1, f"{steps[-1] * 3:g}×"))
        self.assertEqual(moved, [])
        self.assertFalse(sheet.changes)

    def test_only_1_is_normal(self):
        """25 Dec, his own world: 1.5 said "Normal" while the row said "More common"."""
        row = self.sheet().kind_common
        for value, words in ((0.05, "Far fewer"), (0.15, "Far fewer"), (0.7, "Fewer"), (0.99, "Fewer"), (1, "Normal"),
                             (1.01, "More"), (1.5, "More"), (2.5, "More"), (4, "Many more"), (50, "Many more")):
            row.show_value(value)
            self.assertEqual((row.words.text(), world_creatures.COMMON_WORDS[row.slider.value()]), (words, words), value)

    def test_one_with_the_same_name_says_whose_it_is(self):
        """"Corrupted Trike: also changes Corrupted Trike" (25 Dec, his own world)."""
        plain = Creature("Trike_C", "Corrupted Trike", "Trike", zones=True, picked=True)
        modded = Creature("Trike_PF_C", "Corrupted Trike", "Trike", mod="839162288", zones=True, picked=True)
        sheet = self.sheet(found=Found((plain, modded), Living({plain.cls: Kind(4)}), {"839162288": "Primal Fear"}))
        sheet.show_page(sheet.list.rows[0].key, modded.key)
        self.assertIn("Also changes Corrupted Trike (ARK).", sheet.kind_common.about.text())
        sheet.show_page(sheet.list.rows[0].key, plain.key)
        self.assertIn("Also changes Corrupted Trike (Primal Fear).", sheet.kind_common.about.text())

    def test_too_many_choices_say_what_to_do(self):
        sheet = self.sheet()
        with patch.object(creature_rules, "TEXT_LIMIT", len(sheet.text) + 20):
            sheet.switch_species("rex", 1)
        self.assertEqual(self.toasts[-1][:2], (
            "That’s too many", "That’s more changes than one world can keep. Switch off fewer at once, for example "
                               "one mod’s."))
        self.assertEqual((sheet.changes, sheet.list.rows[1].states), ({}, (ON, ON)))

    def test_a_kind_nobody_can_tame_has_no_taming_switch(self):
        sheet = self.sheet()
        sheet.open_one("dodo")
        self.assertTrue(sheet.kind_tame_row.isHidden())

    def test_turn_all_off_touches_only_what_the_list_shows(self):
        sheet = self.sheet()
        sheet.source.setCurrentIndex(sheet.source.findData(PF))
        self.assertEqual([row.title for row in sheet.list.rows], ["Rex"])
        sheet.switch_shown(False)
        self.assertEqual(sheet.rules.off, {TOXIC.key, CHAOS.key}, "with one mod chosen, only its kinds")
        sheet.source.setCurrentIndex(0)
        sheet.search.setText("dodo")
        sheet.show_rows()
        sheet.switch_shown(False)
        self.assertEqual(sheet.rules.off, {TOXIC.key, CHAOS.key, DODO.key})
        sheet.search.setText("")
        sheet.pick("changed")
        self.assertEqual(len(sheet.list.rows), 2)

    def test_the_number_of_creatures_goes_with_the_same_save(self):
        sheet = self.sheet()
        sheet.set_amount(AMOUNT, 0.6)
        self.assertEqual(sheet.note.text(), "Number of creatures changed")
        sheet.save_changes()
        self.assertEqual(self.updates()[-1]["settings"], {AMOUNT: 0.6})
        self.assertEqual((sheet.amount, sheet.amount_edit), (0.6, None))

    def test_a_name_typed_before_0_5_5_moves_to_the_lines(self):
        sheet = self.sheet(dict(EDITABLE, settings={"PreventDinoTameClassNames": f'"{REX.cls}"'}))
        self.assertEqual(sheet.rules.untameable, {REX.key})
        self.assertFalse(sheet.confirm_button.isEnabled(), "nothing was chosen here")
        sheet.switch_species("dodo", 0)
        sheet.save_changes()
        body = self.updates()[-1]
        self.assertEqual(body["settings"], {"PreventDinoTameClassNames": None})
        self.assertIn(f'PreventDinoTameClassNames="{REX.cls}"', body["gameIniOverrides"])

    def test_someone_else_changed_the_world(self):
        sheet = self.sheet(update=(None, PARITY_ERRORS["stale_revision"], "stale_revision"))
        sheet.switch_species("rex", 1)
        newer = dict(EDITABLE, revision=9, gameIniOverrides=HEADER + "B=1\n")
        self.social.replies["worlds/get"] = (newer, None, None)
        sheet.save_changes()
        self.assertEqual(self.toasts[-1][1], STALE)
        self.assertEqual((sheet.revision, sheet.list.rows[1].states), (9, (ON, STOPPED)))
        self.assertTrue(sheet.confirm_button.isEnabled())
        self.social.replies["worlds/update"] = ({"revision": 10}, None, None)
        sheet.save_changes()
        self.assertTrue(self.updates()[-1]["gameIniOverrides"].startswith(HEADER + "B=1\nNPCReplacements="))

    def test_only_the_owner_changes_anything(self):
        for editable in (dict(EDITABLE, role="admin"), dict(EDITABLE, canEdit=False)):
            sheet = self.sheet(editable)
            sheet.switch_species("rex", 1)
            self.assertFalse(sheet.changes)
            self.assertFalse(sheet.list.isEnabled())
            self.assertTrue(sheet.confirm_button.isHidden())
            self.assertIn(READ_ONLY, sheet.detail.text())

    def test_nothing_is_said_or_chosen_before_the_files_are_read(self):
        """The save alone doesn't say what is a boss or a mod's: a boss must never be switched off by a guess."""
        boss = Living({**FOUND.living.kinds, BOSS.cls: Kind(1)})
        for found in (Found(None, boss), Found((), boss, {}, world_creatures.NOT_READ)):
            sheet = self.sheet(found=found)
            self.assertNotIn("%", sheet.numbers.text())
            self.assertEqual(sheet.list.rows, ())
            sheet.switch_shown(False)
            sheet.take({(creature_rules.OFF, BOSS.cls): True})
            self.assertFalse(sheet.changes)
        self.assertEqual((sheet.waiting_words.text(), sheet.spinner.isHidden()), (world_creatures.NOT_READ, True))

    def test_turn_all_off_leaves_out_what_no_file_describes(self):
        sheet = self.sheet(found=Found(FOUND.creatures, Living({DODO.cls: Kind(4), "Odd_C": Kind(2)})))
        sheet.switch_shown(False)
        known = {DODO.key, REX.key, TOXIC.key, CHAOS.key}
        self.assertEqual(sheet.rules.off, known)
        sheet.switch_species("odd", 1)
        self.assertEqual(sheet.rules.off, known | {"odd_c"}, "by itself it can be")

    def test_a_row_per_name_and_what_is_behind_show_more(self):
        """His pictures of 25 Dec: the same Pteranodon eight times, and creatures that don't live wild."""
        def ptero(name, title="Pteranodon", mod="", **how):
            return Creature(name, title, "Ptera", mod, parent="" if name == "Ptero_C" else "Ptero_C", **how)
        kinds = (ptero("Ptero_C"), ptero("Ptero_Rag_C"), ptero("Ptero_Race_C", lives=NEVER),
                 ptero("Fable_C", "Fabled Pteranodon", PF), ptero("Bog_C", "Bog Pteranodon", lives=OTHER_MAPS),
                 ptero("Quest_C", "Quest Pteranodon", lives=NEVER), ptero("Odd_C", "Odd Pteranodon", PF, lives=UNSURE))
        found = Found(kinds, Living({"Ptero_C": Kind(4), "Ptero_Rag_C": Kind(3)}), {PF: "Primal Fear"})
        sheet = self.sheet(found=found)
        self.assertEqual([(row.title, row.number, row.detail) for row in sheet.list.rows],
                         [("Pteranodon", "7", "2 kinds")])
        sheet.open_one("pteranodon")
        self.assertEqual([(row.title, row.number, row.group) for row in sheet.kinds.rows],
                         [("Pteranodon", "7", "ARK"), ("Fabled Pteranodon", "0", "Primal Fear")])
        self.assertEqual((sheet.more_link.text(), sheet.end_line.text()),
                         ("Show 2 more kinds", world_creatures.NOT_LISTED))
        sheet.switch_kind("ptero_c", 0)
        self.assertEqual(sheet.rules.off, {"ptero_c", "ptero_rag_c"})
        sheet.more_link.click()
        self.assertEqual([(row.title, row.detail) for row in sheet.kinds.rows][2:],
                         [("Fabled Pteranodon", ""), ("Odd Pteranodon", "")])
        self.assertEqual({row.title: (row.group, row.detail) for row in sheet.kinds.rows}["Bog Pteranodon"],
                         ("ARK", "Other maps"))
        self.assertTrue(sheet.more_link.isHidden())
        sheet.show_page(None)
        sheet.open_one("pteranodon")
        self.assertEqual(len(sheet.kinds.rows), 2, "closed again")
        self.assertEqual(sheet.one_words.text(), "7 wild")

    def test_where_the_living_ones_come_from(self):
        for counts, words in (({REX.cls: 5, TOXIC.cls: 2}, "7 wild · 2 from mods"),
                              ({TOXIC.cls: 2}, "2 wild · 2 from mods"),
                              ({REX.cls: 5}, "5 wild")):
            sheet = self.sheet(found=Found(FOUND.creatures, Living({cls: Kind(n) for cls, n in counts.items()}), {}))
            sheet.open_one("rex")
            self.assertEqual(sheet.one_words.text(), words)

    def test_a_switch_turns_only_what_the_list_shows(self):
        bog = Creature("Bog_C", "Bog Rex", "Rex", parent=REX.cls, lives=OTHER_MAPS)
        sheet = self.sheet(found=Found((*FOUND.creatures, bog), FOUND.living, {PF: "Primal Fear"}))
        sheet.switch_species("rex", 0)
        self.assertEqual(sheet.rules.off, {REX.key}, "Bog Rex isn’t on the screen")
        sheet.switch_species("rex", 0)
        sheet.switch_shown(False)
        self.assertEqual(sheet.rules.off, {REX.key, DODO.key, TOXIC.key, CHAOS.key})
        sheet.discard_changes()
        sheet.pick("all")
        sheet.switch_species("rex", 0)
        self.assertEqual(sheet.rules.off, {REX.key, bog.key})
        sheet.pick("here")
        self.assertIn("2 of 4 off", [row.detail for row in sheet.list.rows], "what is chosen here stays visible")
        sheet.open_one("wyvern")
        self.assertEqual((sheet.open_species, sheet.open_kind), ("wyvern", WYVERN.key))

    def test_the_empty_list_says_why(self):
        sheet = self.sheet()
        for tab, words, answer in (
                ("here", "wyvern", "Nothing here matches. All also shows the creatures of other maps."),
                ("all", "brood", world_creatures.NOT_WILD), ("here", "brood", world_creatures.NOT_WILD),
                ("all", "nonsense", "No creature matches."), ("changed", "", "Nothing is changed in this world yet.")):
            with self.subTest(tab=tab, words=words):
                sheet.search.setText(words)
                sheet.pick(tab)
                sheet.show_rows()
                self.assertEqual((sheet.empty.text(), sheet.empty.isHidden(), sheet.list_area.isHidden()),
                                 (answer, False, True))

    def test_bosses_that_live_here(self):
        wild = Creature("Primal_C", "Primal Carno", mod=PF, boss=True)
        arena = Creature("Arena_C", "Arena Carno", mod=PF, boss=True, lives=UNSURE)
        sheet = self.sheet(found=Found((wild, arena), Living({"Arena_C": Kind(2)}), {PF: "Primal Fear"}))
        sheet.open_one(sheet.species[0].key)
        sheet.open_one_kind(arena.key)
        self.assertTrue(sheet.kind_words.text().startswith("2 wild · "), sheet.kind_words.text())
        for item in sheet.species:
            for kind in item.kinds:
                row = sheet.kind_row(kind)
                self.assertEqual((row.detail, row.states), {
                    "Primal Carno": ("Boss", (ON,)),
                    "Arena Carno": ("Boss, always on", (NONE,))}[row.title])

    def test_a_mods_kinds_turned_off_at_its_heading(self):
        sheet = self.sheet()
        sheet.open_one("rex")
        self.assertEqual(sheet.kinds.rows[0].group, "ARK")
        sheet.switch_group("Primal Fear")
        self.assertEqual({row.group: row.states for row in sheet.kinds.rows if row.group in ("ARK", "Primal Fear")},
                         {"ARK": (ON,), "Primal Fear": (STOPPED,)})

    def test_opening_and_another_change_leave_every_line_of_the_world_alone(self):
        """Lines from a file or by hand: weights, a mission creature that is off, one creature for another."""
        lines = ('NPCReplacements=(FromClassName="Broodmother_C",ToClassName="")\n'
                 'NPCReplacements=(FromClassName="Dodo_Character_BP_C",ToClassName="Rex_Character_BP_C")\n'
                 'DinoSpawnWeightMultipliers=(DinoNameTag="Rex",SpawnWeightMultiplier=0.5)\n'
                 'NPCReplacements=(FromClassName="Not_Here_C",ToClassName="")\n')
        sheet = self.sheet(dict(EDITABLE, gameIniOverrides=HEADER + lines))
        for tab in ("all", "changed", "here"):
            sheet.pick(tab)
        self.assertNotIn("0.5", " ".join(row.detail for row in sheet.list.rows))
        for item in sheet.species:
            sheet.open_one(item.key)
            sheet.show_page(None)
        self.assertEqual((sheet.text, sheet.changes, sheet.confirm_button.isEnabled()), (HEADER + lines, {}, False))
        sheet.open_one("rex")
        sheet.switch_kind(TOXIC.key, 0)
        sheet.save_changes()
        sent = self.updates()[-1]["gameIniOverrides"]
        self.assertTrue(sent.startswith(HEADER + lines), sent)
        self.assertEqual(sent[len(HEADER + lines):], 'NPCReplacements=(FromClassName="Toxic_Rex_C",ToClassName="")\n')

    def test_a_long_mod_name_ends_in_dots_and_is_whole_in_the_tooltip(self):
        long = "ARK Eternal and everything that belongs to it, in one name"
        sheet = self.sheet(found=Found(FOUND.creatures, FOUND.living, {PF: long}))
        apply_theme(self.app)
        sheet.source.setCurrentIndex(sheet.source.findData(PF))
        self.app.processEvents()
        self.assertLessEqual(sheet.source.width(), world_creatures.SOURCE_WIDE)
        self.assertTrue(sheet.source.shown_text().endswith("…"), sheet.source.shown_text())
        with patch("sharever_connect.theme.QToolTip.showText") as tip:
            QApplication.sendEvent(sheet.source, QHelpEvent(QEvent.Type.ToolTip, QPoint(5, 5), QPoint(5, 5)))
        self.assertIn(long, tip.call_args.args[1])
        sheet.source.setCurrentIndex(0)
        self.assertEqual(sheet.source.shown_text(), sheet.source.currentText())

    def test_until_the_files_are_read_there_is_a_number_and_no_list(self):
        sheet = self.sheet(found=None)
        self.assertEqual((sheet.waiting_words.text(), sheet.spinner.isHidden()), (world_creatures.READING, False))
        self.assertTrue(sheet.browse.isHidden())
        self.assertIs(sheet.focusWidget(), sheet, "not in the number of creatures: a key pressed there would change it")
        self.readers[0](Found(None, FOUND.living))
        self.assertEqual(sheet.numbers.text(), "48 wild creatures")
        self.assertTrue(sheet.browse.isHidden())
        self.readers[0](FOUND)
        self.assertEqual([row.title for row in sheet.list.rows], ["Dodo", "Rex"])
        self.assertTrue(sheet.waiting.isHidden())
        self.assertFalse(sheet.browse.isHidden())
        self.assertIs(sheet.focusWidget(), sheet.search)

    def test_no_save_on_this_pc(self):
        sheet = self.sheet(found=Found(FOUND.creatures, None, FOUND.mod_names))
        self.assertEqual((sheet.detail.text(), sheet.numbers.text()), (world_creatures.NO_SAVE, ""))
        self.assertEqual([(row.title, row.number) for row in sheet.list.rows], [("Dodo", "–"), ("Rex", "–")])
        sheet.open_one("rex")
        self.assertEqual({row.number for row in sheet.kinds.rows}, {"–"})
        self.assertTrue(sheet.one_words.isHidden(), "nobody counted, so not „none“ either")
        sheet.open_one_kind(TOXIC.key)
        self.assertEqual(sheet.kind_words.text(), "Primal Fear")

    def test_a_creature_its_mod_places_by_itself(self):
        """The switch may do nothing for it, so the page doesn't promise that."""
        placed = Creature("Fey_C", "Fey Rex", "Fey", PF, parent=REX.cls, placed=True)
        sheet = self.sheet(found=Found((*FOUND.creatures, placed), FOUND.living, FOUND.mod_names))
        sheet.open_one("rex")
        self.assertEqual({row.title: (row.detail, row.states) for row in sheet.kinds.rows}["Fey Rex"],
                         ("Added by the mod itself", (ON,)))
        for key, words in ((placed.key, world_creatures.PLACED), (TOXIC.key, "")):
            sheet.show_page("rex", key)
            self.assertEqual((sheet.kind_on_row.about.text(), sheet.kind_on_row.isHidden()), (words, False))

    def test_respawn_is_asked_for_only_with_a_save_and_the_tick(self):
        asked = []
        sheet = self.sheet(respawn=asked.append)
        self.assertTrue(sheet.respawn_box.isHidden())
        sheet.switch_species("rex", 1)
        self.assertFalse(sheet.respawn_box.isHidden())
        self.assertEqual(asked, [])
        sheet.save_changes()
        self.assertEqual(asked, [True])
        sheet.switch_species("rex", 1)
        sheet.respawn_box.setChecked(False)
        sheet.save_changes()
        self.assertEqual(asked, [True])

    def test_closing_with_choices_asks_first(self):
        sheet = self.sheet()
        sheet.switch_species("rex", 1)
        with patch.object(world_creatures, "confirm", return_value=False) as asked:
            sheet.reject()
        self.assertTrue(asked.called and sheet.isVisible())
        with patch.object(world_creatures, "confirm", return_value=True):
            sheet.reject()
        self.assertFalse(sheet.isVisible())

    def held(self, sheet):
        """The sheet's next calls wait here for their answer."""
        waiting = []
        sheet.call = lambda path, body, then, action: waiting.append((path, body, then)) or True
        return waiting

    def test_choices_made_while_a_save_is_on_its_way_wait_for_the_next_one(self):
        sheet = self.sheet()
        waiting = self.held(sheet)
        sheet.switch_species("rex", 1)
        sheet.set_amount(AMOUNT, 0.6)
        sheet.save_changes()
        self.assertFalse(sheet.confirm_button.isEnabled() or sheet.discard.isEnabled())
        sheet.set_amount(AMOUNT, 0.3)
        sheet.switch_species("dodo", 0)
        waiting[0][2]({"revision": 4}, None, None)
        self.assertEqual((sheet.amount, sheet.amount_edit), (0.6, 0.3))
        self.assertEqual(sheet.note.text(), "1 species changed, number of creatures changed")
        self.assertEqual((sheet.list.rows[0].states, sheet.list.rows[1].states), ((STOPPED, NONE), (ON, STOPPED)))
        sheet.save_changes()
        self.assertEqual(waiting[1][1]["settings"], {AMOUNT: 0.3})
        self.assertEqual(creature_rules.read(waiting[1][1]["gameIniOverrides"]).off, {TOXIC.key, CHAOS.key, DODO.key})
        self.assertEqual(waiting[1][1]["expectedRevision"], 4)

    def test_closed_while_a_save_is_on_its_way(self):
        asked, saved = [], []
        for reply, heard in ((({"revision": 4}, None, None), ("Creatures saved",)),
                             ((None, "x", "stale_revision"),
                              ("Creatures weren’t saved", world_creatures.STALE_CLOSED))):
            sheet = self.sheet(respawn=asked.append)
            sheet.saved = lambda: saved.append(1)
            waiting = self.held(sheet)
            sheet.switch_species("rex", 1)
            sheet.save_changes()
            with patch.object(world_creatures, "confirm", return_value=False) as question:
                sheet.reject()
            self.assertFalse(question.called or sheet.isVisible())
            waiting[0][2](*reply)
            self.assertEqual(self.toasts[-1][:len(heard)], heard)
        self.assertEqual((asked, saved, len(waiting)), ([True], [1], 1))

    def test_a_newer_version_that_cant_be_read(self):
        for answer in (lambda *_a: False, lambda _path, _body, then, _action: then(None, "no", "x") or True):
            sheet = self.sheet(update=(None, PARITY_ERRORS["stale_revision"], "stale_revision"))
            sheet.switch_species("rex", 1)
            first = sheet.call
            sheet.call = lambda path, *rest: (first if path == "worlds/update" else answer)(path, *rest)
            sheet.save_changes()
            self.assertEqual(self.toasts[-1][0], "This world couldn’t be read again")
            self.assertTrue(sheet.confirm_button.isEnabled())
            self.assertEqual((sheet.confirm_button.text(), sheet.list.rows[1].states), ("Save changes", (ON, STOPPED)))

    def test_a_newer_version_without_room_for_the_choices(self):
        sheet = self.sheet(update=(None, PARITY_ERRORS["stale_revision"], "stale_revision"))
        sheet.switch_species("rex", 1)
        full = HEADER + "A=" + "1" * (creature_rules.TEXT_LIMIT - len(HEADER) - 10)
        self.social.replies["worlds/get"] = (dict(EDITABLE, gameIniOverrides=full, revision=5), None, None)
        sheet.save_changes()
        self.assertEqual(self.toasts[-1][0], "Your choices no longer fit")
        self.assertEqual((sheet.revision, sheet.changes, sheet.confirm_button.text()), (5, {}, "Save changes"))

    def test_enter_in_the_search_closes_nothing(self):
        sheet = self.sheet()
        sheet.search.setFocus()
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            QTest.keyClick(sheet.search, key)
        self.assertTrue(sheet.isVisible())
        QTest.keyClick(sheet.search, Qt.Key.Key_Escape)
        self.assertFalse(sheet.isVisible())

    def test_names_typed_as_one_list_before_0_5_5(self):
        typed = f"{REX.cls},{DODO.cls}, é"
        sheet = self.sheet(dict(EDITABLE, settings={"PreventDinoTameClassNames": typed}))
        self.assertEqual(sheet.rules.untameable, {REX.key, DODO.key})
        self.assertEqual(sheet.note.text(), "")

    def test_no_connection(self):
        sheet = self.sheet()
        sheet.switch_species("rex", 1)
        sheet.call = lambda *a: False
        sheet.save_changes()
        self.assertEqual(self.toasts[-1][:2], ("Creatures weren’t saved", NOT_CONNECTED))
        self.assertTrue(sheet.confirm_button.isEnabled())


class ReaderTests(unittest.TestCase):
    """reader: where the numbers and the names come from."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.world = World("a" * 32, "Ragnarok", "Trio", str(Path(folder.name).resolve()), studio=True)
        self.world.directory.mkdir(parents=True)
        self.heard = []
        self.tab = QWidget()
        self.addCleanup(self.tab.close)
        self.tab.picker = SimpleNamespace(value=lambda: ((PF, "Primal Fear", True), ("1", "Off", False)))

    def save(self, folder, amount, cut=None):
        save = Save()
        for number in range(amount):
            save.creature(DODO.cls, f"Dodo#{number}")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "Ragnarok.ark").write_bytes(save.bytes()[:cut])

    def read(self, world, files=lambda world, ids: ((REX,), "")):
        def now(_owner, _key, work, done, failed):
            try:
                result = work()
            except Exception as error:   # noqa: BLE001 - as read_later does
                return failed(error)
            done(result)
        with patch("sharever_connect.background.read_later", now), patch.object(world_creatures, "installed", files):
            world_creatures.reader(self.tab, lambda: world, self.tab.picker.value)(self.heard.append)
        return self.heard

    def test_the_saves_numbers_come_before_the_names(self):
        self.save(self.world.directory, 3)
        asked = []
        first, second = self.read(self.world, lambda *given: asked.append(given) or ((REX,), ""))
        self.assertEqual((first.creatures, first.living.wild), (None, 3))
        self.assertEqual((second.creatures, second.living.wild, second.note), ((REX,), 3, ""))
        self.assertEqual([item.title for item in second.species], ["Dodo", "Rex"], "grouped off the window's thread")
        self.assertEqual(asked, [(self.world, (PF,))], "only the mods that are on")

    def test_while_ark_writes_the_save_the_newest_copy_counts(self):
        self.save(self.world.directory, 5, cut=40)
        copies = []
        for amount in (1, 2):
            folder = self.world.directory.parent / f"copy-{amount}"
            self.save(folder, amount)
            copies.append(SimpleNamespace(path=folder))
        with patch.object(world_creatures, "snapshots", lambda world: copies):
            self.assertEqual(self.read(self.world)[0].living.wild, 2)

    def test_no_save_at_all_and_files_that_cant_be_read(self):
        def broken(*_given):
            raise OSError("gone")
        first, second = self.read(self.world, broken)
        self.assertIsNone(first.living)
        self.assertEqual((second.creatures, second.note), ((), world_creatures.NOT_READ))

    def test_a_world_that_never_ran_here(self):
        self.assertEqual([found.note for found in self.read(None)], [world_creatures.NOT_HERE])

    def test_without_arks_server_here(self):
        self.assertEqual(self.read(self.world, world_creatures.installed)[-1].note, world_creatures.NOT_HERE)

    def test_a_mod_that_isnt_downloaded_yet_is_said(self):
        mods = self.world.server / "ShooterGame/Content/Mods"
        (mods / PF).mkdir(parents=True)
        reader = SimpleNamespace(read=lambda install, ids, kept, map_id: [REX] if map_id == "Ragnarok" else [],
                                 Kept=lambda folder: folder)
        with patch.dict("os.environ", {"LOCALAPPDATA": self.world.install}), \
                patch.dict("sys.modules", {"sharever_connect.creature_files": reader}), \
                patch.object(sharever_connect, "creature_files", reader, create=True):
            self.assertEqual(world_creatures.installed(self.world, (PF,)), ((REX,), ""))
            found, note = world_creatures.installed(self.world, (PF, "2"))
            self.assertEqual((found, note[:14]), ((REX,), "1 of this worl"))
            self.assertIn("aren’t", world_creatures.installed(self.world, (PF, "2", "3"))[1])


class CreatureCardsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def rows(self, count=3):
        view = CreatureCards()
        view.resize(700, view.height())
        view.set_rows(Row(str(number), f"Row {number}", "detail", "5", (ON, ON if number == 0 else NONE), source="ARK")
                      for number in range(count))
        self.heard = []
        view.switched.connect(lambda key, index: self.heard.append((key, index)))
        view.opened.connect(self.heard.append)
        view.show()
        self.addCleanup(view.close)
        return view

    def test_a_press_goes_to_the_switch_or_opens_the_card(self):
        view = self.rows()
        self.assertEqual((view.columns, view.height()), (3, view.row_rect(0).height()))
        middle = view.row_rect(2).center()
        for point, heard in ((view.switch_rect(1, 0).center(), [("1", 0)]), (middle, ["2"]),
                             (view.switch_rect(0, WHOLE).center(), [("0", WHOLE)]),
                             (view.switch_rect(0, 0).center(), [("0", 0)]), (view.switch_rect(0, 1).center(), [("0", 1)]),
                             (view.row_rect(1).bottomLeft() + QPoint(30, -10), ["1"]),
                             (view.row_rect(0).topRight() + QPoint(GAP // 2, 60), [])):
            with self.subTest(point=point):
                self.heard.clear()
                QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=point)
                self.assertEqual(self.heard, heard)

    def test_scrolling_moves_painted_cards_and_the_next_lines_are_ready(self):
        """25 Dec: every small step of the wheel painted eight whole cards anew, 11 ms each time."""
        view = self.rows(60)
        area = QScrollArea()
        area.setWidget(view)
        area.resize(720, 500)
        area.show()
        self.addCleanup(area.close)
        self.addCleanup(area.takeWidget)                        # the cards close by themselves
        painted = []
        real = CreatureCards._paint_row
        with patch.object(CreatureCards, "_paint_row", autospec=True,
                          side_effect=lambda self, painter, place, row: (painted.append(place),
                                                                         real(self, painter, place, row))):
            for _ in range(60):
                self.app.processEvents()
            line = view.card_size().height() + GAP
            seen = set(view.places_in(QRect(0, 0, 700, 500 + 2 * line)))
            self.assertEqual((sorted(painted), len(painted)), (sorted(seen), len(set(painted))), "each once, two lines ahead")
            painted.clear()
            for top in range(0, 2 * line, 9):
                area.verticalScrollBar().setValue(top)
                view.repaint()
                self.assertFalse(seen & set(painted))
            painted.clear()
            place = view.places_in(view.visibleRegion().boundingRect())[4]
            view._point(view.row_rect(place).center())          # under the pointer it is painted live, as it warms
            view.repaint()
            self.assertIn(place, painted)

    def test_a_full_screen_of_new_cards_takes_several_short_paints(self):
        view = self.rows(12)
        view.resize(1100, view.height())
        self.app.processEvents()
        with patch.object(creature_cards, "TURN_S", 0):
            view.faces.clear()
            view.repaint()
            self.assertEqual((len(view.faces), view.bare.isEmpty()), (0, False), "all bare, and known to be")
        self.app.processEvents()
        for _ in range(30):
            self.app.processEvents()
        self.assertEqual((len(view.faces), view.bare.isEmpty()), (12, True))

    def test_a_painted_card_is_never_an_old_one(self):
        view = self.rows()
        first = view.face(1)
        self.assertIs(view.face(1), first)
        view.set_row(replace(view.rows[1], states=(STOPPED, NONE)))
        self.assertIsNot(view.face(1), first)
        off = view.face(1)
        view.setEnabled(False)
        self.assertIsNot(view.face(1), off)

    def test_a_quiet_word_is_whole_or_not_there(self):
        view = self.rows()
        said = []
        real = CreatureCards._words
        with patch.object(CreatureCards, "_words", autospec=True,
                          side_effect=lambda self, painter, text, *more: (said.append(text),
                                                                          real(self, painter, text, *more))[1]):
            for name in ("Rex", "Brute X-Megalodon with a", "A name that takes the whole of its card"):
                said.clear()
                view.set_rows([Row("a", name, "Other maps", "", (ON,), source="ARK")] * 1)
                view.face(0)
                self.assertEqual("Other maps" in said, name == "Rex", name)

    def test_the_cards_fill_every_width_without_touching(self):
        view = self.rows(9)
        for width in (180, 430, 700, 1100):
            view.resize(width, view.height())
            self.app.processEvents()
            rects = [view.row_rect(place) for place in range(9)]
            with self.subTest(width=width):
                self.assertEqual(view.height(), rects[-1].bottom() + 1)
                self.assertLess(width - max(rect.right() for rect in rects) - 1, view.columns)
                self.assertFalse(any(one.intersects(other) for one in rects for other in rects if one is not other))

    def test_what_a_name_says_it_is(self):
        for names, head in ((("Alpha Fire Wyvern",), "creature-wyvern"), (("Dodo Rex",), "creature-dodorex"),
                            (("Chaos", "Rex"), "emblem-rex"), (("Dragonfly",), "creature-dragonfly"),
                            (("Ankylosaurus",), "creature-ankylo"), (("Alpha Indominus Rex",), "creature-indominus"),
                            (("Jerboa Mother",), "creature-jerboa"), (("Skeletal Stego",), "creature-stego"),
                            (("Meadow Fae",), UNKNOWN_HEAD), (("Triceratops",), "creature-trike"), ((), UNKNOWN_HEAD)):
            self.assertEqual(head_for(*names), head, names)

    def test_a_kind_has_the_colour_its_name_speaks_of(self):
        self.assertIsNone(tint_for("Alpha Rex"))
        self.assertNotEqual(tint_for("Ice Wyvern"), tint_for("Fire Wyvern"))
        ice, red = (head_picture("creature-wyvern", 200, 112, 1.0, tint).toImage().pixelColor(100, 60)
                    for tint in (tint_for("Ice Wyvern"), None))
        self.assertGreater(ice.blue(), ice.red())
        self.assertGreater(red.red(), red.blue())

    def test_the_kinds_of_one_mod_stand_together_and_switch_together(self):
        view = CreatureCards(foot=False)
        view.resize(700, 10)
        view.set_rows([Row(str(n), f"Kind {n}", states=(ON,), group=group) for n, group in enumerate(
            ["ARK"] * 4 + ["Primal Fear"] * 2 + ["Ark Eternal"])])
        self.addCleanup(view.close)
        view.show()
        switched, pressed = [], []
        view.group_switched.connect(switched.append)
        view.switched.connect(lambda *each: pressed.append(each))
        self.assertEqual([group[1:] for group in view.groups], [(0, 4), (4, 6), (6, 7)])
        rects = [view.row_rect(place) for place in range(7)] + [view.heading_rect(number) for number in range(3)]
        self.assertFalse(any(one.intersects(other) for one in rects for other in rects if one is not other))
        self.assertEqual(view.height(), view.row_rect(6).bottom() + 1)
        self.assertEqual(view.places_in(view.row_rect(5)), [5])
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=view.group_switch(1).center())
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=view.switch_rect(5, 0).center())
        self.assertEqual((switched, pressed), (["Primal Fear"], [("5", 0)]))
        view.set_row(Row("4", "Kind 4", states=(STOPPED,), group="Primal Fear"))
        self.assertEqual([view.group_state(number) for number in range(3)], [ON, SOME, ON])

    def test_every_drawing_is_there(self):
        from sharever_connect.components import ASSETS
        from sharever_connect.views.creature_cards import HEADS
        for head in (*HEADS, UNKNOWN_HEAD):
            self.assertTrue((ASSETS / "emblems" / f"{head}.svg").is_file(), head)
        words = [word for each in HEADS.values() for word in each.split()]
        self.assertEqual(len(words), len(set(words)), "a name with two drawings")

    def test_creatures_nobody_knows_share_one_picture_and_never_a_mods(self):
        """25 Dec: "Monga" and "Hover Skiff" had their mod's logo, and the next one a paw."""
        for name, key, head in (("Mongo", "mongo_argent_character_bp_c", "creature-bird"),
                                ("Monga", "MongaPhoenix_Character_BP_C", "creature-phoenix"),
                                ("Peter", "thylacoleo_character_bp_princeandrew_minions_c", "creature-thylacoleo"),
                                ("BlackieDon", "megajump_blackiedon_character_bp_c", UNKNOWN_HEAD),
                                ("Seahorse", "seahorse_character_bp_rift_c", UNKNOWN_HEAD),
                                ("Mudpuppy", "mudpuppy_character_bp_c", UNKNOWN_HEAD),
                                ("Chaos Guardian", "wyvernguardian_character_bp_c", "creature-wyvern"),
                                ("Head", "abionichammerhead_character_bp_c", "emblem-mega"),
                                ("Jinx", "jinx_dino_character_bp_c", UNKNOWN_HEAD), ("Ryu", "", UNKNOWN_HEAD),
                                ("Rex", "mongo_argent_character_bp_c", "emblem-rex"), ("Swarm", "", "creature-swarm"),
                                ("Hover Skiff", "tekhoverskiff_character_bp_c", "creature-skiff")):
            self.assertEqual(head_for(name, classes=(key,)), head, name)
        view = self.rows(1)
        view.set_rows((Row("a", "Jinx", states=(ON,), head=UNKNOWN_HEAD), Row("b", "Ryu", states=(ON,))))
        self.assertIs(*(view.picture(row, 200, 112) for row in view.rows))

    def test_one_state_for_a_whole_card(self):
        for states, whole in (((ON, NONE), ON), ((ON, STOPPED), SOME), ((STOPPED, STOPPED), STOPPED), ((NONE,), NONE)):
            self.assertEqual(whole_state(states), whole)
    def test_a_press_that_ends_elsewhere_does_nothing(self):
        view = self.rows()
        QTest.mousePress(view, Qt.MouseButton.LeftButton, pos=view.switch_rect(0, 0).center())
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, pos=view.switch_rect(1, 0).center())
        self.assertEqual(self.heard, [])

    def test_only_the_cards_on_the_screen_are_painted(self):
        view = self.rows(5000)
        with patch.object(CreatureCards, "_paint_row") as painted:
            view.render(QPixmap(700, 500), QPoint(), QRegion(view.row_rect(100).united(view.row_rect(109))))
        self.assertEqual([call.args[1] for call in painted.call_args_list], [100, 103, 106, 109])

    def test_a_switch_glides_and_its_motion_is_forgotten(self):
        view = self.rows()
        view.set_row(Row("1", "Row 1", "detail", "5", (STOPPED, NONE)))
        view.set_row(Row("gone", "Gone"))
        for tween in list(view.knobs.values()):
            tween.finish()
        self.assertEqual(view.knobs, {})
        self.assertEqual(view.rows[1].states, (STOPPED, NONE))


if __name__ == "__main__":
    unittest.main()
