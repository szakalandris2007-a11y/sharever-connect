"""build26 review fixes: a profile's engram points per level reach its Game.ini text (and are read from it); bad
engram lines are refused before saving, in the words the host uses; a repeated key is written where the game reads
it; "Show all N" shows its words; Who can play is free again once the world stops, and never changes a crew's
name; a profile's reset goes back to its saved value; an unfinished number never empties a setting; a ZIP's text
files are capped together. Against local fakes: nothing reaches the network."""

import io
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from sharever_connect import ark_profiles as profiles
from sharever_connect.ark_catalog import ENGRAM_KEY, catalog
from sharever_connect.components import apply_theme
from sharever_connect.ark_studio_config import ENGRAM_REFUSED, SettingsRefused, render
from sharever_connect.ini_safety import ini_problem, profile_problem
from sharever_connect.mods_api import Settings, settings_problem
from sharever_connect.views import mod_picker, mods_kinds, world_page
from sharever_connect.views.mods_parts import world_refusal
from sharever_connect.views.settings_editor import ENGRAM_CATEGORY, REMOVED, NumberBox, SettingEditRow
from sharever_connect.views.world_people import WorldPeopleTab
from sharever_connect.views.world_privacy import STOP_FIRST
from tests import test_mod_list_pick, test_world_privacy
from tests.test_mods_page import S_PLUS

APP = QApplication.instance() or QApplication([])
apply_theme(APP)
MODE = "/script/shootergame.shootergamemode"
INI = "[ServerSettings]\nXPMultiplier=3.0\n"
GAME_INI = f"[{MODE}]\nBabyMatureSpeedMultiplier=10.0\n{ENGRAM_KEY}=8\n{ENGRAM_KEY}=8\n{ENGRAM_KEY}=12\n"
SENTENCE = "Engram points per level: use up to 200 lines of whole numbers from 0 to 999 in Game.ini."


def engram(*values):
    return f"[{MODE}]\n" + "".join(f"{ENGRAM_KEY}={value}\n" for value in values)


class Card(unittest.TestCase):
    def card(self, settings, kind="world"):
        card = mods_kinds.SettingsCard(kind, settings, editable=True)
        self.addCleanup(card.deleteLater)
        card.resize(900, 900)
        self.changes = []
        card.changed.connect(lambda: self.changes.append(card.value()))
        return card


class ProfileEngram(Card):
    """1: the profile's editor shows its engram lines and writes changes back into the Game.ini text."""

    def test_the_editor_starts_from_the_engram_lines_the_profile_holds(self):
        card = self.card(Settings(INI, GAME_INI, None))
        self.assertEqual(card.editor.engram, [8, 8, 12])
        card.editor.open_category(ENGRAM_CATEGORY)
        self.assertEqual(card.editor.engram_row.points(), [8, 8, 12], "never shown as the game's default")

    def test_a_change_is_written_into_the_game_ini_text_so_save_appears(self):
        card = self.card(Settings(INI, GAME_INI, None))
        card.editor.take_engram([5, 5, 5, 20])
        game = card.value().game_ini
        self.assertEqual([line for line in game.splitlines() if line.startswith(ENGRAM_KEY)],
                         [f"{ENGRAM_KEY}={n}" for n in (5, 5, 5, 20)])
        self.assertIn("BabyMatureSpeedMultiplier=10.0", game, "every other line stays")
        self.assertEqual(len(self.changes), 1, "the page has a change to save")
        self.assertEqual(card.value().ini, INI)
        card.editor.take_engram([])   # the game's default: the lines go
        self.assertNotIn(ENGRAM_KEY, card.value().game_ini)
        self.assertEqual(len(self.changes), 2)

    def test_lines_typed_as_ini_show_in_the_editor_afterwards(self):
        card = self.card(Settings(INI, "", None))
        self.assertEqual(card.editor.engram, [])
        card.view_ini.click()
        card.texts["gameIni"].setPlainText(engram(3, 4))
        card.view_ini.click()
        self.assertEqual(card.editor.engram, [3, 4])


class EngramRule(unittest.TestCase):
    """2: what the host refuses at a world's start is refused before saving, in the same plain sentence."""

    BAD = (("in GameUserSettings.ini", engram(8), True), ("201 lines", engram(*[1] * 201), False),
           ("over 999", engram(8, 1000), False), ("not a number", engram("many"), False),
           ("negative", engram(-1), False), ("a fraction", engram("1.5"), False))

    def test_the_sentence(self):
        self.assertEqual(ENGRAM_REFUSED, SENTENCE)

    def test_the_check_before_saving_names_it(self):
        for name, text, settings_file in self.BAD:
            with self.subTest(name):
                self.assertEqual(ini_problem(text, settings_file), ("engram", ENGRAM_KEY))
        for text in (engram(*[999] * 200), engram(0), engram()):
            self.assertIsNone(ini_problem(text, False))
        self.assertIsNone(ini_problem(INI, True))

    def test_lists_and_profiles_are_refused_before_saving(self):
        self.assertEqual(settings_problem("settings", (), Settings(INI, engram(1000))),
                         ("settings.gameIni", "engram", ENGRAM_KEY))
        self.assertEqual(settings_problem("world", (), Settings(engram(8), "")),
                         ("settings.ini", "engram", ENGRAM_KEY))
        self.assertIsNone(settings_problem("settings", (), Settings(INI, engram(8, 8, 12))))
        refused = SimpleNamespace(kind="settings", name="Mine")
        with mock.patch.object(mods_kinds, "share_parts",
                                        return_value=("settings", (), Settings(INI, engram(1000)))):
            self.assertEqual(mods_kinds.share_problem(refused), SENTENCE)

    def test_a_profile_never_goes_into_a_world_with_them(self):
        problem = profile_problem(INI, engram(8, 1000))
        self.assertEqual(problem, ("Game.ini", "engram", ENGRAM_KEY))
        self.assertEqual(profile_problem(engram(8), ""), ("GameUserSettings.ini", "engram", ENGRAM_KEY))
        self.assertEqual(world_refusal(problem), f"Game.ini: {SENTENCE} Nothing was changed in the world.")
        self.assertIsNone(profile_problem(INI, engram(8, 8, 12)))

    def test_the_host_still_refuses_and_says_the_same(self):
        for name, text, settings_file in self.BAD:
            with self.subTest(name), self.assertRaises(SettingsRefused) as caught:
                render(text if settings_file else "", "" if settings_file else text, {}, [])
            self.assertEqual(str(caught.exception), SENTENCE)
        self.assertIn(f"{ENGRAM_KEY}=12", render("", engram(8, 8, 12), {}, [])[1])


class RepeatedKey(unittest.TestCase):
    """3: the game (and section_values) read a repeated key's last line, so that is the one written."""

    def test_the_value_is_written_where_the_game_reads_it(self):
        text = "[ServerSettings]\nXPMultiplier=1\nTamingSpeedMultiplier=2\nXPMultiplier=4\n; note\n\n[Other]\nXPMultiplier=9\n"
        new = profiles.with_section(text, "ServerSettings", {"XPMultiplier": "7"})
        self.assertEqual(profiles.section_values(new, "ServerSettings"),
                         {"TamingSpeedMultiplier": "2", "XPMultiplier": "7"})
        self.assertEqual(new, "[ServerSettings]\nTamingSpeedMultiplier=2\nXPMultiplier=7\n; note\n\n[Other]\n"
                              "XPMultiplier=9\n", "one line, in place of the last copy; nothing else moves")

    def test_a_single_line_keeps_its_place_and_new_keys_go_to_the_sections_end(self):
        text = "[ServerSettings]\nxpmultiplier=1\nB=2\n\n[Other]\nC=3\n"
        new = profiles.with_section(text, "ServerSettings", {"XPMultiplier": "5", "New": "1"})
        self.assertEqual(new, "[ServerSettings]\nxpmultiplier=5\nB=2\nNew=1\n\n[Other]\nC=3\n")

    def test_a_section_written_twice_keeps_one_line_too(self):
        text = "[A]\nK=1\n[B]\nK=5\n[A]\nK=2\n"
        new = profiles.with_section(text, "A", {"K": "3"})
        self.assertEqual(new, "[A]\n[B]\nK=5\n[A]\nK=3\n")
        self.assertEqual(profiles.section_values(new, "A"), {"K": "3"})


class ShowAll(test_mod_list_pick.ListPickTests):
    """4: "Show all N" is a button with words, as wide as they need."""
    locals().update({n: None for n in dir(test_mod_list_pick.ListPickTests) if n.startswith("test_")})

    def test_show_all_fits_its_words(self):
        for number in range(5):
            self.api.save(name=f"Extra {number}", mods=[S_PLUS])
        picker, _ = self.picker()
        picker.resize(900, 900)
        picker.show()
        APP.processEvents()
        more = picker.more_lists
        self.assertEqual(more.text(), "Show all 7")
        self.assertFalse(more.icon().isNull(), "an icon with its words")
        self.assertFalse(more.property("iconOnly"), "never held at an icon's square")
        words = more.fontMetrics().horizontalAdvance(more.text())
        self.assertGreaterEqual(more.width(), words + more.iconSize().width())
        self.assertGreaterEqual(more.width(), more.sizeHint().width())
        self.assertGreater(more.maximumWidth(), 36)


class WhoCanPlayAfterAStop(test_world_privacy.WhoCanPlayTests):
    """5 and 6: the card is free again once the world stops; a crew's name keeps its letters."""
    locals().update({n: None for n in dir(test_world_privacy.WhoCanPlayTests) if n.startswith("test_")})

    def refused(self):
        site = test_world_privacy.Site("invite")
        site.server.running.add(site.world_id)
        card = self.card(site)
        card.set_running(True)
        card.rows["solo"].click()
        card.save.click()
        self.assertEqual(card.locked, STOP_FIRST)
        self.assertFalse(card.rows["solo"].isEnabled())
        return site, card

    def test_it_is_free_again_when_the_world_stops(self):
        site, card = self.refused()
        card.set_running(True)   # still running: it keeps waiting
        self.assertEqual(card.locked, STOP_FIRST)
        site.server.running.discard(site.world_id)
        card.set_running(False)
        self.assertEqual(card.locked, "")
        self.assertTrue(card.note.isHidden())
        self.assertTrue(all(row.isEnabled() for row in card.rows.values()))
        card.rows["solo"].click()
        self.assertTrue(card.save.isEnabled())
        card.save.click()
        self.assertEqual(site.world["privacy"], "private")
        self.assertEqual(self.toasts[-1][0], "Who can play changed")

    def test_a_page_that_knew_less_frees_it_too(self):
        site = test_world_privacy.Site("invite")
        site.server.running.add(site.world_id)
        card = self.card(site)
        card.set_running(False)   # the list was read before the world started
        card.rows["solo"].click()
        card.save.click()
        self.assertEqual(card.locked, STOP_FIRST)
        card.set_running(True)    # the page caught up: a press asks sharever.app again, which decides
        self.assertEqual(card.locked, "")
        card.rows["solo"].click()
        card.save.click()
        self.assertEqual(card.locked, STOP_FIRST)
        self.assertEqual(len(self.sent()), 2)

    def test_the_people_tab_passes_it_on_and_remembers_it_for_a_card_built_later(self):
        heard = []
        tab = SimpleNamespace(who=SimpleNamespace(set_running=heard.append), running=None)
        WorldPeopleTab.set_running(tab, 1)
        self.assertEqual((heard, tab.running), ([True], True))
        tab.who = None
        WorldPeopleTab.set_running(tab, False)
        self.assertIs(tab.running, False)

    def test_the_worlds_page_says_whether_its_world_runs(self):
        heard = []
        tab = test_world_privacy.QLabel()
        self.addCleanup(tab.deleteLater)
        tab.set_running = heard.append
        page = SimpleNamespace(people_tab=tab, key="w", running_key=lambda: None,
                               source=lambda: ("web", {"status": "running"}))
        page.world_running = lambda: world_page.WorldPage.world_running(page)
        world_page.WorldPage.tell_running(page)
        page.source = lambda: ("web", {"status": "stopped"})
        world_page.WorldPage.tell_running(page)
        page.running_key = lambda: "w"   # it runs on this PC
        world_page.WorldPage.tell_running(page)
        page.people_tab = None           # no People tab open: nothing to tell
        world_page.WorldPage.tell_running(page)
        self.assertEqual(heard, [True, False, True])

    def test_a_crews_name_keeps_its_letters_in_the_toast(self):
        card = self.card(test_world_privacy.Site("invite"))
        card.rows["crew"].click()
        card.save.click()
        self.assertEqual(self.toasts[-1][:3], ("Who can play changed", "Everyone in Night Raiders.", "success"))
        card.rows["solo"].click()
        with mock.patch.object(test_world_privacy.world_privacy, "confirm", return_value=True):
            card.save.click()
        self.assertEqual(self.toasts[-1][1], "Only you.")


class ProfileReset(Card):
    """7: a row's reset goes back to the value the profile holds; it never takes the saved line away."""

    def row(self, card, key="XPMultiplier"):
        return card.editor.row(catalog().settings[key])

    def test_reset_puts_the_saved_value_back(self):
        card = self.card(Settings(INI, GAME_INI, None))
        row = self.row(card)
        self.assertEqual((row.start, row.box.value(), row.mark.isHidden()), (3.0, 3.0, True))
        row.box.setValue(5.0)
        self.assertEqual(profiles.section_values(card.value().ini, "ServerSettings"), {"XPMultiplier": "5"})
        self.assertFalse(row.reset.isHidden())
        row.reset.click()
        self.assertEqual(profiles.section_values(card.value().ini, "ServerSettings"), {"XPMultiplier": "3"},
                         "the saved line is back, not gone")
        self.assertEqual(row.box.value(), 3.0)
        self.assertTrue(row.reset.isHidden())

    def test_emptying_the_field_still_takes_the_line_out_and_reset_brings_it_back(self):
        card = self.card(Settings(INI, GAME_INI, None))
        row = self.row(card)
        row.box.setValue(None)
        self.assertEqual(card.editor.edits, {"XPMultiplier": REMOVED})
        self.assertNotIn("XPMultiplier", card.value().ini)
        row.reset.click()
        self.assertEqual(profiles.section_values(card.value().ini, "ServerSettings"), {"XPMultiplier": "3"})

    def test_a_setting_the_profile_never_held_goes_back_to_no_line(self):
        card = self.card(Settings(INI, "", None))
        row = self.row(card, "TamingSpeedMultiplier")
        self.assertTrue(row.box.is_empty())
        row.box.setValue(4.0)
        self.assertIn("TamingSpeedMultiplier=4", card.value().ini)
        row.reset.click()
        self.assertNotIn("TamingSpeedMultiplier", card.value().ini)

    def test_unsaved_settings_put_back_keep_the_saved_start(self):
        card = self.card(Settings(INI, "", None))
        card.set_settings(Settings("[ServerSettings]\nXPMultiplier=6.0\n", "", None), loaded=False)
        self.assertEqual((card.editor.base, card.editor.edits), ({"XPMultiplier": 3.0}, {"XPMultiplier": 6.0}))
        card.set_settings(Settings("[ServerSettings]\nXPMultiplier=6.0\n", "", None))   # saved and read again
        self.assertEqual((card.editor.base, card.editor.edits), ({"XPMultiplier": 6.0}, {}))


class UnfinishedNumber(unittest.TestCase):
    """8: "-" or "." is not an empty field: the value before it comes back, and nothing is sent."""

    def test_an_unfinished_number_puts_the_value_back(self):
        for integer, start, words in ((False, 2.5, "2.5"), (True, 7, "7")):
            box = NumberBox(integer)
            box.set_silently(start)
            heard = []
            box.valueChanged.connect(heard.append)
            for typed in ("-", ".", "-.", ",") if not integer else ("-",):
                box.setText(typed)
                box.commit()
                self.assertEqual((box.text(), box.value(), heard), (words, start, []), typed)
            box.setText("")
            box.commit()
            self.assertEqual((heard, box.is_empty()), ([None], True), "only an empty field means not set")

    def test_an_empty_field_stays_empty_after_an_unfinished_number(self):
        box = NumberBox(False, fallback=1.0)
        heard = []
        box.valueChanged.connect(heard.append)
        box.setText("-")
        box.commit()
        self.assertEqual((box.text(), box.is_empty(), heard), ("", True, []))

    def test_a_saved_setting_of_a_world_is_never_removed_by_it(self):
        row = SettingEditRow(catalog().settings["XPMultiplier"], 3.0, None, removal="send")
        self.addCleanup(row.deleteLater)
        heard = []
        row.edited.connect(lambda key, value: heard.append((key, value)))
        row.box.setText(".")
        row.box.commit()
        self.assertEqual((heard, row.box.value(), row.mark.isHidden()), ([], 3.0, True))
        row.box.setText("")
        row.box.commit()
        self.assertEqual(heard, [("XPMultiplier", REMOVED)])


class ZipTextCap(unittest.TestCase):
    """9: a small ZIP can't unpack to more text than 8 MB all together."""

    @staticmethod
    def packed(files):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, text in files:
                archive.writestr(name, text)
        return data.getvalue()

    def test_text_files_over_the_cap_together_are_refused_in_plain_words(self):
        big = "731604991," + " " * (1_900_000)
        data = self.packed([("GameUserSettings.ini", INI)] + [(f"mods/ModID-{n}.txt", big) for n in range(5)])
        self.assertLess(len(data), 100_000, "a small ZIP")
        with self.assertRaises(profiles.ImportProblem) as caught:
            profiles.read("server.zip", data)
        self.assertEqual(str(caught.exception), "The files in that ZIP are too big together. Pick the folder’s "
                                                "Game.ini and GameUserSettings.ini instead.")

    def test_files_under_the_cap_together_are_read(self):
        self.assertEqual(profiles.ZIP_TEXT_LIMIT, 8 * 1024 ** 2)
        data = self.packed([("GameUserSettings.ini", INI), ("ModID-a.txt", "731604991," + " " * 1_000_000),
                            ("ModID-b.txt", "880871931" + " " * 1_000_000)])
        profile = profiles.read("server.zip", data)
        self.assertEqual([mod[0] for mod in profile.mods], ["731604991", "880871931"])
        self.assertEqual(dict(profile.settings)["XPMultiplier"], "3.0")


if __name__ == "__main__":
    unittest.main()
