"""0.5.4: settings lines pasted into a world that is there already. What isn't pasted stays byte for byte, the mod list
is never touched, one save at the world's revision, and Undo."""

import os
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import paste_lines
from sharever_connect.paste_lines import ImportProblem, left_words, lines_shown, read, words
from sharever_connect.views import paste_window, world_mods
from tests.test_mod_form import WorldTab, app
from tests.test_mod_form import words as shown_words

FEAR = "839162288"   # Primal Fear
GUS = "[PrimalFear]\r\n; mine\r\nPreventKamikazeDodoSpawn=true\r\nPrimalSmithySpeedMultiplier=1.0\r\n\r\n[Other]\r\nA=1\r\n"
MODE = "/script/shootergame.shootergamemode"


def stack(name, count):
    return f'ConfigOverrideItemMaxQuantity=(ItemClassString="{name}",Quantity=(MaxItemQuantity={count},bIgnoreMultiplier=true))'


GAME = f"[{MODE}]\n{stack('A_C', 5)}\n{stack('B_C', 5)}\n"


class EngineTests(unittest.TestCase):
    def part(self, found, title):
        return next(part for part in found.parts if part.title == title)

    def test_new_changed_and_the_same_per_section(self):
        found = read("[primalfear]\nPreventKamikazeDodoSpawn=True\nPrimalSmithySpeedMultiplier=4\nStonePrimalForgeSpeedMultiplier=2\n"
                     "[Brand New]\nX=1\n", GUS, GAME)
        self.assertEqual([words(part) for part in found.parts], ["1 new · 1 changed · 1 the same", "1 new"])
        self.assertEqual(lines_shown(self.part(found, "Primal Fear"), 9),
                         ["PrimalSmithySpeedMultiplier: 1.0 → 4", "StonePrimalForgeSpeedMultiplier: 2"])
        self.assertEqual(found.after, (
            "[PrimalFear]\r\n; mine\r\nPreventKamikazeDodoSpawn=true\r\nPrimalSmithySpeedMultiplier=4\r\n"
            "StonePrimalForgeSpeedMultiplier=2\r\n\r\n[Other]\r\nA=1\r\n\r\n[Brand New]\r\nX=1\r\n", GAME))
        self.assertIsNone(found.problem)
        self.assertFalse(read("[PrimalFear]\nPreventKamikazeDodoSpawn=true\nPrimalSmithySpeedMultiplier=1\n", GUS, GAME).changes)

    def test_a_list_loses_none_of_its_other_lines(self):
        found = read(f"[{MODE}]\n{stack('B_C', 9)}\n{stack('C_C', 9)}\n", GUS, GAME)
        self.assertEqual(found.after, (GUS, f"[{MODE}]\n{stack('A_C', 5)}\n{stack('B_C', 9)}\n{stack('C_C', 9)}\n"))
        self.assertEqual(words(found.parts[0]), "1 new · 1 changed")
        self.assertEqual((found.parts[0].title, lines_shown(found.parts[0], 1)),
                         ("Game.ini", ["ConfigOverrideItemMaxQuantity: B_C", "and 1 more"]))
        rows = "HarvestResourceItemAmountClassMultipliers=(ClassName=\"{}\",Multiplier={})"
        found = read(f"[{MODE}]\n{rows.format('Wood', 3)}", "", f"[{MODE}]\n{rows.format('Wood', 1)}\n{rows.format('Stone', 1)}\n")
        self.assertEqual(found.after[1], f"[{MODE}]\n{rows.format('Wood', 3)}\n{rows.format('Stone', 1)}\n")

    def test_a_list_without_names_is_replaced_whole_and_an_unknown_one_keeps_every_line(self):
        points = "OverridePlayerLevelEngramPoints={}\n"
        old = f"[{MODE}]\n" + points.format(1) * 3 + "Last=1\n"
        self.assertEqual(read(f"[{MODE}]\n" + points.format(7) * 2, "", old).after[1],
                         f"[{MODE}]\n" + points.format(7) * 2 + "Last=1\n")
        self.assertEqual(read("[Unknown]\nEntry=a\nEntry=b\n", "", "").after[0], "[Unknown]\nEntry=a\nEntry=b\n")
        self.assertEqual(read("[PrimalFear]\nPrimalSmithySpeedMultiplier=2\nPrimalSmithySpeedMultiplier=3\n", "", "").after[0],
                         "[PrimalFear]\nPrimalSmithySpeedMultiplier=3\n", "a single setting: the last counts, as in ARK")

    def test_lines_that_count_by_themselves_never_take_one_away(self):
        area = 'ConfigAddNPCSpawnEntriesContainer=(NPCSpawnEntriesContainerClassString="Beach_C",NPCSpawnEntries=((AnEntryName="{}")))'
        shop = 'ShopItem=(Category="Armor",Item="Big {}")'
        for section, line in ((MODE, area), (MODE, area.replace("Add", "Subtract")), ("Shop", shop), ("Shop", "Block={}")):
            with self.subTest(line):
                world = f"[{section}]\n{line.format('A')}\n{line.format('B')}\n"
                texts = ("", world) if section == MODE else (world, "")
                found = read(f"[{section}]\n{line.format('C')}\n{line.format('A')}\n", *texts)
                self.assertEqual("".join(found.after), world + line.format("C") + "\n")
                self.assertEqual(words(found.parts[0]), "1 new · 1 the same")
                self.assertFalse(read(f"[{section}]\n{line.format('C')}\n", *found.after).changes)

    def test_one_structure_against_one_is_changed_and_shown(self):
        world = '[MyMod]\nSpawn=(ClassName="Rex_C",Weight=1)\n'
        found = read(world.replace("=1)", "=2)"), world, "")
        self.assertEqual(found.after[0], world.replace("=1)", "=2)"))
        self.assertEqual(lines_shown(found.parts[0], 9),
                         ['Spawn: (ClassName="Rex_C",Weight=1) → (ClassName="Rex_C",Weight=2)'])

    def test_a_line_there_twice_stays_twice_and_spaces_in_quotes_count(self):
        world = f'[{MODE}]\n' + 'ConfigAddNPCSpawnEntriesContainer=(NPCSpawnEntriesContainerClassString="Beach_C")\n' * 2
        self.assertFalse(read(world.replace("=(NPC", "=( NPC"), "", world).changes)
        self.assertEqual(read('[Shop]\nBlock="Big Rex"\n', '[Shop]\nBlock="BigRex"\nBlock="A"\n', "").after[0],
                         '[Shop]\nBlock="BigRex"\nBlock="A"\nBlock="Big Rex"\n')

    def test_arks_own_sections_never_go_to_game_ini(self):
        for section in ("ServerSettings", "/Script/Engine.GameSession"):
            world = f"[{section}]\nOld=1\n"
            self.assertEqual(read(f"[{section}]\nMyNewThing=1\n", "", world).after, (f"[{section}]\nMyNewThing=1\n", world))

    def test_engram_numbers_and_the_two_level_lines(self):
        engram, ramp = "OverrideEngramEntries=(EngramIndex={},EngramHidden={})", "LevelExperienceRampOverrides=(ExperiencePointsForLevel[0]={})"
        world = f"[{MODE}]\n{engram.format(1, 'false')}\n{engram.format(2, 'false')}\n{ramp.format(5)}\n{ramp.format(9)}\n"
        found = read(f"[{MODE}]\n{engram.format(2, 'true')}\n{engram.format(5, 'true')}\n{ramp.format(7)}\n", "", world)
        self.assertEqual(found.after[1], f"[{MODE}]\n{engram.format(1, 'false')}\n{engram.format(2, 'true')}\n{ramp.format(7)}\n"
                                         f"{ramp.format(9)}\n{engram.format(5, 'true')}\n", "the tames' levels stay")

    def test_a_section_the_world_has_in_game_ini_stays_there(self):
        self.assertEqual(read("[MyMod]\nFoo=2\n", "", "[MyMod]\nFoo=1\n").after, ("", "[MyMod]\nFoo=2\n"))
        self.assertEqual(read("[MyMod]\nFoo=2\n", "[MyMod]\nFoo=1\n", "[MyMod]\nFoo=1\n").after,
                         ("[MyMod]\nFoo=2\n", "[MyMod]\nFoo=1\n"))

    def test_nothing_goes_into_the_section_above_or_vanishes_unsaid(self):
        found = read("[A]\nX=1\nturn this on\n[B] ; the second one\nY=2\n[C\nZ=3\n", "", "")
        self.assertEqual(found.after[0], "[A]\nX=1\n\n[B]\nY=2\n")
        self.assertEqual(left_words(found.left_out), ["Left out: turn this on. " + paste_lines.NOT_A_LINE,
                                                      "Left out: [C. " + paste_lines.BAD_HEADER])

    def test_what_an_import_leaves_out_stays_out_and_is_named(self):
        found = read("ActiveMods=839162288\nLoose=1\n[ServerSettings]\nServerPassword=secret-word\nRCONPort=1\nXPMultiplier=5\n"
                     "[PrimalFear]\nApiKey=abc\nLink=https://x.example\nPreventKamikazeDodoSpawn=false\n", GUS, GAME)
        said = " ".join(left_words(found.left_out))
        for part in ("ActiveMods. " + paste_lines.MODS_STAY, "XPMultiplier. " + paste_lines.UNDER_SETTINGS,
                     "Loose. " + paste_lines.NO_SECTION, "ServerPassword, RCONPort, ApiKey. " + paste_lines.HOST_KEEPS, "Link"):
            self.assertIn(part, said)
        self.assertEqual(found.after[0], GUS.replace("Spawn=true", "Spawn=false"))
        self.assertNotIn("secret-word", said + "".join(found.after))
        self.assertEqual(len(found.parts), 1)

    def test_nothing_to_paste(self):
        for text in ("", "hello there", "x" * (paste_lines.PASTE_LIMIT + 1)):
            with self.assertRaises(ImportProblem):
                read(text, GUS, GAME)

    def test_pasting_twice_changes_nothing_more(self):
        text = f"[PrimalFear]\nNew=1\nNew=2\n[{MODE}]\n{stack('Z_C', 1)}\n{stack('A_C', 2)}\nOverridePlayerLevelEngramPoints=5\n"
        once = read(text, GUS, GAME)
        self.assertTrue(once.changes)
        self.assertFalse(read(text, *once.after).changes)

    def test_a_text_without_a_last_line_end(self):
        self.assertEqual(read("[A]\nY=2", "[A]\nX=1", "").after[0], "[A]\nX=1\nY=2\n")

    def test_lines_the_host_would_refuse_are_a_problem_and_old_ones_are_not(self):
        bad = f"[{MODE}]\nOverridePlayerLevelEngramPoints=many\n"
        self.assertEqual(read(bad, "", "").problem[1], "engram")
        self.assertIsNone(read("[PrimalFear]\nX=1\n", "", bad).problem, "the world's own business")


class TabTests(WorldTab, unittest.TestCase):
    def setUp(self):
        app()

    def open(self, use, tab=None):
        """Paste lines pressed; ``use(window)`` stands for the player."""
        tab = tab or self.tab([FEAR], GUS, GAME)
        self.use, self.wrong = use, []
        tab.paste.click()
        if self.wrong:
            raise self.wrong[0]
        return tab

    def paste(self, window, text="[PrimalFear]\nPreventKamikazeDodoSpawn=false\n"):
        window.text.setPlainText(text)
        until = time.monotonic() + 10
        while window.found is None and not window.said.text() and time.monotonic() < until:
            QApplication.processEvents()
            time.sleep(0.002)

    def save(self, window):
        self.paste(window)
        self.assertTrue(window.confirm_button.isEnabled())
        window.confirm_button.click()

    def test_a_paste_is_saved_with_one_request_without_the_mods_and_undone(self):
        tab = self.open(self.save)
        after = GUS.replace("Spawn=true", "Spawn=false")
        self.assertEqual(self.site.saves(), [{"worldId": self.site.world["worldId"], "expectedRevision": 5, "iniOverrides": after}])
        self.assertEqual(self.toasts[-1][0], "Lines saved")
        self.assertFalse(self.opened[-1].isVisible())
        self.assertFalse(tab.undo_row.isHidden())
        tab.undo.click()
        self.assertEqual(self.texts(), (GUS, GAME))
        self.assertEqual(len(self.site.saves()), 2)
        self.assertTrue(tab.undo_row.isHidden())
        self.assertEqual((tab.ini, tab.revision), (GUS, 7))

    def test_unsaved_mod_changes_stay_and_are_not_sent(self):
        tab = self.tab([FEAR, "731604991"], GUS, GAME)
        tab.picker.remove("731604991")
        self.open(self.save, tab)
        self.assertNotIn("mods", self.site.saves()[-1])
        self.assertTrue(tab.changed())

    def test_the_preview_and_its_words(self):
        def look(window):
            self.assertFalse(window.confirm_button.isEnabled())
            self.paste(window, "ActiveMods=1111111\n[PrimalFear]\nNew=<b>1</b>\n[PrimalFearBoss]\nAlphaDamageMultiplier=2\n")
            said = shown_words(window)
            for part in ("Primal Fear", "New: <b>1</b>", paste_window.NOT_ITS_MOD, "ActiveMods. " + paste_lines.MODS_STAY):
                self.assertIn(part, said)
            self.paste(window, "[PrimalFear]\nPreventKamikazeDodoSpawn=TRUE\n")
            self.assertEqual(window.said.text(), paste_window.NO_CHANGE)
            self.assertFalse(window.confirm_button.isEnabled())
            window.text.clear()
            self.assertIsNone(window.preview)
            self.paste(window, "nothing here")
            self.assertEqual(window.said.text(), paste_lines.NOTHING)

        self.open(look)
        self.assertEqual(self.site.saves(), [])

    def test_a_world_changed_meanwhile_keeps_the_paste_and_both_changes(self):
        theirs = GUS.replace("A=1", "A=2")

        def use(window):
            self.site.world.update(iniOverrides=theirs, revision=9)
            self.save(window)
            self.assertEqual(window.said.text(), world_mods.SETTINGS_AGAIN)
            until = time.monotonic() + 10
            while window.found is None and time.monotonic() < until:   # read against the new lines, off the UI thread
                QApplication.processEvents()
                time.sleep(0.002)
            self.assertEqual(window.said.text(), world_mods.SETTINGS_AGAIN, "why stays on screen")
            self.assertTrue(window.isVisible() and window.confirm_button.isEnabled())
            window.confirm_button.click()

        self.open(use)
        self.assertEqual(self.texts()[0], theirs.replace("Spawn=true", "Spawn=false"))

    def test_an_undo_never_takes_a_later_change_away(self):
        tab = self.open(self.save)
        theirs = self.texts()[0].replace("A=1", "A=2")
        self.site.world.update(iniOverrides=theirs, revision=20)
        tab.undo.click()
        self.assertEqual(self.texts()[0], theirs)
        self.assertEqual(self.toasts[-1][:2], ("Nothing was undone", world_mods.NOT_UNDONE))
        self.assertTrue(tab.undo_row.isHidden())

    def test_an_undo_after_only_the_revision_moved_on(self):
        tab = self.open(self.save)
        self.site.world.update(revision=20)
        tab.undo.click()
        self.assertEqual(self.texts()[0], GUS)

    def test_a_refused_save_and_a_failed_undo_say_so(self):
        def use(window):
            self.site.error = ("Sharever didn’t answer.", "network")
            self.save(window)
            self.assertEqual(window.said.text(), "Sharever didn’t answer.")
            self.assertTrue(window.confirm_button.isEnabled())
            self.site.error = None
            window.confirm_button.click()

        tab = self.open(use)
        self.site.error = ("Sharever didn’t answer.", "network")
        tab.undo.click()
        self.assertEqual(self.toasts[-1][0], "Nothing was undone")
        self.assertTrue(tab.undo.isEnabled())
        self.assertFalse(tab.undo_row.isHidden())

    def test_a_closed_window_is_answered_on_the_page(self):
        def use(window):
            self.site.held = []
            self.save(window)
            self.assertEqual(window.said.text(), paste_window.SAVING)
            window.reject()

        self.open(use)
        self.site.held[0]()
        self.assertEqual(self.toasts[-1][0], "Lines saved")

    def test_only_the_owner_has_it_and_only_where_lines_are_kept(self):
        self.assertFalse(self.tab([FEAR], GUS).paste.isHidden())
        self.assertTrue(self.tab([FEAR], GUS, role="admin").paste.isHidden())
        self.assertTrue(self.tab([FEAR], GUS, role="player", canEdit=False).paste.isHidden())
        with mock.patch.object(world_mods.WorldModsTab, "stores_lines", lambda _tab: False):
            self.assertTrue(self.tab([FEAR], GUS).paste.isHidden())

    def test_a_big_paste_never_holds_the_window(self):
        def use(window):
            big = "[Unknown]\n" + "".join(f"Key{n}={n}\n" for n in range(4000))
            begun = time.perf_counter()
            window.text.setPlainText(big)
            self.assertLess(time.perf_counter() - begun, 0.25)
            self.paste(window, big)
            self.assertIn("4000 new", shown_words(window))

        self.open(use)


if __name__ == "__main__":
    unittest.main()
