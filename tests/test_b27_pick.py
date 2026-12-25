"""build27: "Start from one of your lists" at the top of How it plays (the owner asked where to choose his mod list or
world profile). Always open, every state said plainly, what is in use with Change and Remove, the way there from
the empty Mods card, one picker only, and imports from it instead of a part of their own. Against the local fakes; no dialog blocks, nothing reaches the network."""

import unittest
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QMimeData, QPoint, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from sharever_connect import ark_profiles as profiles
from sharever_connect.mods_api import ModEntry, Settings
from sharever_connect.views import mod_picker
from sharever_connect.views.common import NEW_WORLD
from sharever_connect.views.create_world import Draft, Picked, picked_from, without_pick
from tests import test_build26_mods as b26
from tests import test_ui

PRIMAL, S_PLUS, TELEPORTERS = b26.PRIMAL, b26.S_PLUS, b26.TELEPORTERS
SPYGLASS = b26.SPYGLASS
RATES = "[ServerSettings]\nTamingSpeedMultiplier=5.0\nXPMultiplier=3.0\n"
WHOLE = RATES + "serverPVE=False\n\n[AwesomeTeleporters]\nTeleportCooldown=30\nAllowFindDinos=1\n"
GAME_INI = "[/script/shootergame.shootergamemode]\nBabyMatureSpeedMultiplier=10.0\n"


said = b26.source_words


class PickCase(unittest.TestCase):
    def setUp(self):
        b26.NewWorldFromAList.setUp(self)

    def use(self, made):
        self.view.choose_list(made.kind)
        self.picker.show_all_lists()
        self.picker.choice_rows[made.id].use.click()

    def mod_list(self, name="Starter", mods=(PRIMAL, TELEPORTERS)):
        return self.api.save(name=name, mods=list(mods))

    def rates(self, name="Rates"):
        return self.api.save(name=name, kind="settings", settings=Settings(RATES, "", None))

    def world(self, name="Whole world"):
        return self.api.save(name=name, kind="world", mods=[PRIMAL, TELEPORTERS],
                             settings=Settings(WHOLE, GAME_INI, "Ragnarok"))

    def add(self, entry):
        self.picker.add_found(SimpleNamespace(id=entry.id, title=entry.label))

    def ids(self):
        return [mod[0] for mod in self.view.draft.mods]

    def note(self):
        """What the rows of the lists in use say, from the top of the page down."""
        return said(self.picker, "note")

    def rows_shown(self):
        return [kind for kind, row in self.picker.source_rows.items() if not row.isHidden()]

    def undo(self):
        return self.harness.toasts[-1][3][1]()


class TheCard(PickCase):
    def test_each_kind_has_its_own_place(self):
        """The owner, 25 Dec: a whole profile at the top, mod lists at Mods, settings profiles at Settings."""
        made = {"world": self.world(), "mods": self.mod_list(), "settings": self.rates()}
        ways = {"world": self.view.profile_button, "mods": self.view.choose_list_button,
                "settings": self.view.choose_settings_button}
        self.assertEqual(self.rows_shown(), [], "nothing in the way until a list is in use")
        self.assertTrue(self.view.mods_card.header.isAncestorOf(ways["mods"]))
        self.assertTrue(self.view.adjust.header.isAncestorOf(ways["settings"]))
        self.assertFalse(self.view.form.isAncestorOf(ways["world"]), "over the page, beside its title")
        for kind, way in ways.items():
            way.click()
            self.assertEqual(list(self.picker.choice_rows), [made[kind].id], kind)
            self.assertEqual(self.picker.group_heads, [], "one kind, all mine: no heading")
            self.picker.chooser.reject()
            self.assertIsNone(self.picker.chooser, "and it closes")
        self.assertFalse(self.view.mods_card.expanded)
        self.use(made["mods"])
        self.assertEqual(self.rows_shown(), ["mods"])
        self.use(made["settings"])
        self.assertEqual(self.rows_shown(), ["mods", "settings"])
        self.use(made["world"])
        self.assertEqual(self.rows_shown(), ["world"], "one profile gave both: one row says it")

    def test_remove_takes_out_only_its_own_part(self):
        self.use(self.mod_list())
        self.use(self.rates())
        self.picker.source_rows["mods"].remove_button.click()
        self.assertEqual((self.ids(), self.note()), ([], "Settings from Rates"))
        self.assertEqual(dict(self.view.draft.edits)["XPMultiplier"], 3.0)
        self.undo()
        self.picker.source_rows["settings"].remove_button.click()
        self.assertEqual((self.ids(), self.note()), ([PRIMAL.id, TELEPORTERS.id], "Mods from Starter"))
        self.assertEqual(self.view.draft.edits, ())
    def test_each_row_says_its_mods_and_place(self):
        made, rates = self.mod_list(), self.rates()
        self.library.save(profiles.Profile(mods=((S_PLUS.id, "S+", True),)), "world", "Kept here")
        for kind, key, words in (("mods", made.id, "2 mods"), ("settings", rates.id, "Settings only"),
                                 ("world", None, "1 mod · on this PC")):
            self.view.choose_list(kind)
            row, = self.picker.choice_rows.values()
            self.assertEqual(row.line.text(), words)
            if key:
                self.assertEqual(row.choice.key, key)
            self.picker.chooser.reject()
    def test_a_followed_list_shows_beside_many_of_mine(self):
        for number in range(14):
            self.mod_list(f"Mine {number}")
        theirs = self.mod_list("Theirs")
        code, _ = self.api.share(theirs.id)
        self.server.lists[theirs.id]["owner"] = "friend"
        self.server.friends = {"friend"}
        self.api.follow(share_code=code)
        self.view.choose_list("mods")
        self.assertEqual(len(self.picker.choice_rows), mod_picker.SHOWN_LISTS)
        self.assertIn(theirs.id, self.picker.choice_rows)
        self.assertEqual([head.text() for head in self.picker.group_heads], ["Mine", "Following"])
        self.assertEqual(self.picker.more_lists.text(), "Show all 15")

    def test_a_long_or_marked_up_name_is_whole_plain_text(self):
        row = mod_picker.ListChoiceRow(mod_picker.ListChoice("x", "<b>Bold</b> " + "long name " * 12, "mods", 2))
        self.addCleanup(row.deleteLater)
        self.assertEqual(row.name.textFormat(), Qt.TextFormat.PlainText)
        self.assertTrue(row.name.wordWrap(), "on a second line, not cut")

    def test_a_press_anywhere_on_a_row_uses_it(self):
        made = self.mod_list()
        self.view.choose_list("mods")
        row = self.picker.choice_rows[made.id]
        QTest.mouseClick(row, Qt.MouseButton.LeftButton, pos=QPoint(20, 20))
        self.assertEqual(self.note(), "Mods from Starter")
    def test_every_button_has_a_word_and_takes_no_focus(self):
        self.library.save(profiles.Profile(mods=((S_PLUS.id, "S+", True),)), "mods", "Kept here")
        self.use(self.mod_list())
        controls = [self.view.profile_button, self.view.from_button, self.view.choose_list_button,
                    self.view.add_mods_button, self.view.choose_settings_button]
        for row in self.picker.source_rows.values():
            controls += row.findChildren(QPushButton)
        controls += self.picker.lists_box.findChildren(QPushButton)
        self.assertGreater(len(controls), 6)
        for control in controls:
            self.assertTrue(control.text(), control.accessibleName())
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus, control.text())


class States(PickCase):
    def shows(self, words):
        self.assertEqual(self.picker.list_line.text(), words)
        self.assertFalse(self.picker.list_line.isHidden())

    def test_none_yet_is_a_short_hint(self):
        self.view.choose_list("mods")
        self.shows("No mod lists yet. Make one under Mods.")
        for part in (self.picker.list_grid, self.picker.more_lists, self.picker.manage_button, self.picker.list_action,
                     self.picker.signin_button):
            self.assertTrue(part.isHidden())

    def test_loading(self):
        self.picker.source.model.lists.update(mine=None, following=None)
        self.picker.source.changed.emit()
        self.shows("Loading your lists…")

    def test_signed_out_has_sign_in(self):
        asked = []
        self.view.ctx.window.request_signin = lambda: asked.append(1) or True
        with mock.patch.object(self.picker.source.model.api, "lists",
                               side_effect=b26_error("unauthorized")):
            self.picker.source.model.lists.update(mine=None, following=None)
            self.view.choose_list("mods")
        self.shows("Sign in to your Sharever account to see your lists.")
        self.assertFalse(self.picker.signin_button.isHidden())
        self.assertEqual(self.picker.signin_button.text(), "Sign in")
        self.picker.signin_button.click()
        self.assertEqual(asked, [1])

    def test_not_answering_has_try_again_and_it_works(self):
        made = self.mod_list()
        self.picker.source.model.lists.update(mine=None, following=None)   # none read yet
        self.server.offline = True
        self.view.choose_list("mods")
        self.shows("Sharever isn’t answering, so your lists can’t be shown.")
        self.assertEqual(self.picker.list_action.text(), "Try again")
        self.assertFalse(self.picker.list_action.isHidden())
        self.server.offline = False
        self.picker.list_action.click()
        self.assertIn(made.id, self.picker.choice_rows)
        self.assertTrue(self.picker.list_line.isHidden())
        self.assertTrue(self.picker.list_action.isHidden())

    def test_profiles_on_this_pc_show_while_the_server_is_away(self):
        self.library.save(profiles.Profile(mods=((S_PLUS.id, "S+", True),)), "mods", "Kept here")
        self.server.offline = True
        self.view.choose_list("mods")
        self.shows("Not all of your lists could be read just now.")
        self.assertEqual(len(self.picker.choice_rows), 1)

    def test_before_sharever_app_answered_whether_it_has_lists(self):
        """The first probe is still out, then gets no answer, then a yes: said each time, without a new step."""
        from sharever_connect.server_features import ServerFeatures
        answer = [None]
        features = ServerFeatures(lambda: (answer[0], None), routes={"modlists": lambda: answer[0]})
        self.social.features = features
        self.social.linked = True
        self.social.check_features = lambda then: (features.check(), then(features))
        self.view.choose_list("mods")
        self.shows("Loading your lists…")
        answer[0] = "unknown"
        features.check()
        self.picker.source.look_again()
        self.shows("Sharever isn’t answering, so your lists can’t be shown.")
        answer[0] = "yes"
        made = self.mod_list()
        self.picker.list_action.click()   # asked at once, not a quarter of an hour later
        self.assertIn(made.id, self.picker.choice_rows)

    def test_a_pc_that_isnt_signed_in_says_so(self):
        self.social.features.live = False
        self.social.linked = False
        self.picker.source.look_again()
        self.shows("Sign in to your Sharever account to see your lists.")

    def test_a_list_that_cant_be_read_is_said_in_the_card(self):
        made = self.mod_list()
        self.view.choose_list("mods")
        self.server.offline = True
        self.picker.choice_rows[made.id].use.click()
        self.assertEqual(self.picker.list_problem.text.text(), mod_picker.LIST_FAILED)
        self.assertTrue(self.picker.list_problem.isVisibleTo(self.picker.chooser), "and the window stays open")


def b26_error(code):
    from sharever_connect.mods_api import ModsError
    return ModsError(code)


class InUse(PickCase):
    def test_after_a_pick_the_card_says_what_is_in_use(self):
        self.use(self.mod_list())
        self.use(self.rates())
        self.assertEqual(self.note(), "Mods from Starter · Settings from Rates")
        self.assertIsNone(self.picker.chooser, "the lists close")
        self.assertEqual((self.picker.source_rows["mods"].change_button.text(),
                          self.picker.source_rows["mods"].remove_button.text()), ("Change", "Remove"))
        self.assertFalse(self.picker.follow_row.isHidden())
        self.assertTrue(self.picker.source_rows["mods"].isAncestorOf(self.picker.follow))

    def test_change_shows_the_lists_again_and_hides_them(self):
        made, other = self.mod_list(), self.mod_list("Other", (S_PLUS,))
        self.use(made)
        self.picker.source_rows[self.rows_shown()[0]].change_button.click()
        self.assertIsNotNone(self.picker.chooser)
        self.assertEqual(self.note(), "Mods from Starter", "still in use until another is picked")
        self.picker.chooser.reject()
        self.assertEqual(self.ids(), [PRIMAL.id, TELEPORTERS.id])
        self.picker.source_rows[self.rows_shown()[0]].change_button.click()
        self.picker.choice_rows[other.id].use.click()
        self.assertEqual(self.note(), "Mods from Other")
        self.assertIsNone(self.picker.chooser)

    def test_a_list_picked_over_mods_added_by_hand_says_so_and_undo_brings_them_back(self):
        self.view.choose_list("mods")
        self.add(S_PLUS)
        self.add(SPYGLASS)
        before = self.view.draft
        self.use(self.mod_list())
        title, body, _tone, (word, _undo) = self.harness.toasts[-1]
        self.assertEqual((title, word), ("Mods changed", "Undo"))
        self.assertEqual(body, "This world uses the mods from Starter. The 2 mods you had added were taken out.")
        self.undo()
        self.assertEqual(self.view.draft, before)
        self.assertEqual([mod[0] for mod in self.picker.mods], [S_PLUS.id, SPYGLASS.id])
        self.assertFalse(self.picker.in_use)
        self.assertIsNone(self.picker.list_link())
        self.assertEqual(self.rows_shown(), [])

    def test_a_world_profile_picked_over_mods_brings_them_back_too(self):
        """build26's Undo put only the settings back: the mods had already been replaced."""
        self.view.choose_list("mods")
        self.add(S_PLUS)
        self.view.change(edits=(("XPMultiplier", 9.0),))
        before = self.view.draft
        self.use(self.world())
        body = self.harness.toasts[-1][1]
        self.assertIn("The mod you had added was taken out.", body)
        self.assertIn("The settings you had were replaced.", body)
        self.undo()
        self.assertEqual(self.view.draft, before)
        self.assertEqual(self.view.draft.map_name, "The Island")
        self.assertTrue(self.view.tiles["The Island"].isChecked())

    def test_a_pc_profile_picked_over_mods_brings_them_back_too(self):
        self.library.save(profiles.Profile(mods=((PRIMAL.id, "Primal", True),)), "mods", "Kept here")
        self.view.choose_list("mods")
        self.add(S_PLUS)
        next(row for key, row in self.picker.choice_rows.items() if key.startswith("pc:")).use.click()
        self.assertEqual(self.ids(), [PRIMAL.id])
        self.assertIn("The mod you had added was taken out.", self.harness.toasts[-1][1])
        self.undo()
        self.assertEqual(self.ids(), [S_PLUS.id])
        self.assertFalse(self.picker.in_use)

    def test_one_list_after_another_is_no_loss(self):
        self.use(self.mod_list())
        self.use(self.mod_list("Other", (S_PLUS,)))
        self.assertEqual(self.harness.toasts[-1][1], "This world uses the mods from Other.")
        self.undo()
        self.assertEqual(self.note(), "Mods from Starter")
        self.assertIsNotNone(self.picker.list_link(), "linked to the first one again")

    def test_a_pick_that_drops_a_mods_settings_makes_one_message_with_one_undo(self):
        self.use(self.world())
        before, said = self.view.draft, len(self.harness.toasts)
        self.use(self.mod_list("Other", (S_PLUS,)))
        self.assertEqual(len(self.harness.toasts), said + 1)
        self.undo()
        self.assertEqual(self.view.draft, before)

    def test_undo_leaves_the_name_and_who_plays_alone(self):
        self.use(self.mod_list())
        self.view.name_field.setText("Named later")
        self.undo()
        self.assertEqual((self.view.draft.name, self.view.name_field.text()), ("Named later", "Named later"))

    def test_a_changed_pc_profile_says_so_without_talking_of_following(self):
        self.library.save(profiles.Profile(mods=((PRIMAL.id, "Primal", True),)), "mods", "Kept here")
        self.view.choose_list("mods")
        next(iter(self.picker.choice_rows.values())).use.click()
        self.add(S_PLUS)
        self.assertEqual(said(self.picker, "changed"), "Changed from Kept here")
        self.assertEqual(self.rows_shown(), ["mods"], "what it brought can still be taken out")


class Remove(PickCase):
    def remove(self):
        for kind in self.rows_shown():
            self.picker.source_rows[kind].remove_button.click()

    def test_remove_puts_an_untouched_step_back_as_it_was(self):
        self.view.choose_list("mods")
        before = self.view.draft
        for made in (self.mod_list(), self.rates(), self.world()):
            self.use(made)
            self.assertNotEqual(self.view.draft, before)
            self.remove()
            self.assertEqual(self.view.draft, before, made.name)
            self.assertFalse(self.picker.in_use)
            self.assertFalse(self.picker.list_grid.isHidden())
        self.assertTrue(self.view.pve.isChecked(), "the profile had turned PvE off")
        self.assertTrue(self.view.start_over_row.isHidden(), "nothing left to start over from")

    def test_it_says_what_went_and_undo_brings_it_back(self):
        self.use(self.world())
        before, link = self.view.draft, self.picker.list_link()
        self.remove()
        title, body, _tone, (word, _undo) = self.harness.toasts[-1]
        self.assertEqual((title, word), ("Removed from this world", "Undo"))
        self.assertEqual(body, "The mods from Whole world and the settings from Whole world are out. What you added "
                               "or changed stays. The map is The Island again.")
        self.undo()
        self.assertEqual(self.view.draft, before)
        self.assertEqual(self.picker.list_link(), link, "and it is linked again")
        self.remove()
        self.assertEqual(self.ids(), [], "removing once more takes the same things")
        self.assertEqual(self.view.draft.edits, ())

    def test_mods_the_player_added_stay(self):
        self.view.choose_list("mods")
        self.add(TELEPORTERS)              # his before the pick, and in the list too
        self.use(self.mod_list())
        self.add(S_PLUS)
        self.picker.toggle(PRIMAL.id, False)
        self.remove()
        self.assertEqual(self.ids(), [TELEPORTERS.id, S_PLUS.id])

    def test_a_mod_taken_out_and_added_again_is_the_players(self):
        self.use(self.mod_list())
        self.picker.remove(PRIMAL.id)
        self.add(PRIMAL)
        self.remove()
        self.assertEqual(self.ids(), [PRIMAL.id])

    def test_a_mod_that_came_back_by_undo_is_still_the_lists(self):
        self.use(self.world())
        self.picker.remove(TELEPORTERS.id)
        self.undo()   # "Mod settings removed"
        self.assertIn(TELEPORTERS.id, self.ids())
        self.remove()
        self.assertEqual(self.ids(), [])

    def test_a_mod_doctor_fix_adds_the_players_mods(self):
        from sharever_connect.views.create_world import NewWorldSubject
        self.use(self.mod_list())
        NewWorldSubject(self.view).apply(None, (S_PLUS, PRIMAL, TELEPORTERS), lambda *a: None)
        self.remove()
        self.assertEqual(self.ids(), [S_PLUS.id])

    def test_values_the_player_changed_or_added_stay(self):
        self.use(self.world())
        edits = dict(self.view.draft.edits, XPMultiplier=7.0, HarvestAmountMultiplier=2.0)
        self.view.change(edits=tuple(sorted(edits.items())))
        self.view.pick_map("Ragnarok")
        self.remove()
        draft = self.view.draft
        self.assertEqual(dict(draft.edits), {"XPMultiplier": 7.0, "HarvestAmountMultiplier": 2.0},
                         "taming and maturing were the profile's")
        self.assertEqual((draft.sections, draft.pve, draft.map_name), ((), True, "The Island"))

    def test_a_value_moved_away_and_back_is_the_players(self):
        self.use(self.rates())
        edits = dict(self.view.draft.edits)
        self.view.change(edits=tuple(sorted(dict(edits, XPMultiplier=4.0).items())))
        self.view.change(edits=tuple(sorted(edits.items())))
        self.remove()
        self.assertEqual(dict(self.view.draft.edits), {"XPMultiplier": 3.0})

    def test_a_mod_setting_the_player_changed_is_kept_aside_when_its_mod_goes(self):
        self.use(self.world())
        self.view.draft = replace(self.view.draft, sections=(
            ("AwesomeTeleporters", (("TeleportCooldown", "75"), ("AllowFindDinos", "1"))),))
        self.view.look_at_pick()
        self.remove()
        self.assertEqual(self.view.draft.sections, (("AwesomeTeleporters", (("TeleportCooldown", "75"),)),))
        self.assertIn("kept aside", self.view.parked_line.text())
        from sharever_connect.views.create_world import request_body
        self.assertNotIn("iniOverrides", request_body(replace(self.view.draft, name="A")), "and not sent")

    def test_an_imports_values_stay(self):
        self.use(self.mod_list())
        self.view.choose_list("mods")
        self.view.take_import(replace(profiles.Profile(settings=(("XPMultiplier", "6.0"),)),
                                      mods=self.view.draft.mods + ((SPYGLASS.id, "SpyGlass", True),)))
        self.remove()
        self.assertEqual(self.ids(), [SPYGLASS.id])
        self.assertEqual(dict(self.view.draft.edits), {"XPMultiplier": 6.0})

    def test_two_profiles_one_after_the_other_go_back_to_before_the_first(self):
        self.use(self.world())
        self.use(self.rates())
        self.assertEqual(self.view.draft.map_name, "Ragnarok")
        self.remove()
        self.assertEqual(self.view.draft, Draft())

    def test_the_pure_rule(self):
        before = Draft(edits=(("A", 1), ("B", 2)))
        after = replace(before, edits=(("A", 1), ("C", 3)), pve=False)
        picked = picked_from(before, after, Picked())
        self.assertEqual(picked.edits, (("C", 3),), "A was his already")
        self.assertEqual(without_pick(after, picked), replace(before, edits=(("A", 1),)))
        self.assertFalse(without_pick(replace(after, pve=False), replace(picked, pve=None)).pve)


class RestOfTheStep(PickCase):
    def test_start_over_clears_the_settings_and_the_card_agrees(self):
        self.use(self.world())
        self.view.start_over()
        self.assertEqual(self.note(), "Mods from Whole world", "the mods stay, and are still named")
        self.undo()
        self.assertEqual(self.note(), "Mods and settings from Whole world")
        self.view.start_over()
        self.picker.source_rows[self.rows_shown()[0]].remove_button.click()
        self.assertEqual(self.view.draft, Draft())

    def test_another_play_style_takes_a_profiles_settings_out_with_a_word_and_undo(self):
        self.use(self.rates())
        before = self.view.draft
        self.view.styles["pvp1000"].click()
        self.assertEqual(self.note(), "")
        self.assertEqual(self.harness.toasts[-1][:2], ("1000x PvP chosen", "The settings from Rates were taken out."))
        self.undo()
        self.assertEqual(self.view.draft, before)
        self.assertEqual(self.note(), "Settings from Rates")

    def test_the_preview_follows_a_pick_and_its_remove(self):
        self.use(self.world())
        self.assertEqual(self.view.sum_line.text(), "Ragnarok · PvP · Official, adjusted · 2 mods · Friends")
        self.picker.source_rows[self.rows_shown()[0]].remove_button.click()
        self.assertEqual(self.view.sum_line.text(), "The Island · PvE · Official · Friends")

    def test_a_kept_draft_comes_back_with_what_is_in_use(self):
        self.use(self.world())
        kept = self.view.keep_draft()
        self.view.reset()
        self.assertFalse(self.picker.in_use)
        self.view.put_back(kept)
        self.assertEqual(self.note(), "Mods and settings from Whole world")
        self.picker.source_rows[self.rows_shown()[0]].remove_button.click()
        self.assertEqual(self.view.draft, Draft())

    def test_start_from_a_list_and_from_an_import(self):
        full = self.world()
        self.view.choose_list("mods")
        self.assertTrue(self.view.start_from_list(full, name="Mine", follow=False))
        self.assertEqual(self.note(), "Mods and settings from Whole world")
        self.assertFalse(self.picker.follow.isChecked())
        self.assertTrue(self.view.start_from_profile(profiles.Profile(mods=((S_PLUS.id, "S+", True),))))
        self.assertFalse(self.picker.in_use, "an import is no list")
        self.assertEqual(self.rows_shown(), [])

    def test_a_reset_step_opens_on_the_lists(self):
        self.use(self.mod_list())
        self.view.reset()
        self.assertFalse(self.picker.in_use)
        self.assertEqual(self.harness.toasts[-1][0], "Mods changed", "and says nothing about it")


class Imports(PickCase):
    """The old "Start from another server" part is gone: an import starts on the top card or by a drop, and what
    it was the only place for is somewhere else."""

    def setUp(self):
        super().setUp()
        self.said = []
        self.view.say_problem = self.said.append
        self.view.choose_list("world")
        self.root = Path(self.folder.name)
        self.gus, self.game = self.root / "GameUserSettings.ini", self.root / "Game.ini"
        self.gus.write_text(WHOLE, encoding="utf-8")
        self.game.write_text(GAME_INI, encoding="utf-8")

    def use_review(self):
        self.assertIsNotNone(self.view.reviewing, "the one Review import page")
        self.view.leave_review(use=True)

    def settings(self):
        return dict(self.view.draft.edits)

    def test_the_old_part_is_gone_and_one_link_took_its_place(self):
        step = self.view.form
        words = [w.text() for w in step.findChildren(QLabel) + step.findChildren(QPushButton)]
        for gone in ("Start from another server", "Import settings…", "Paste", "Save as a profile…", "View as INI"):
            self.assertNotIn(gone, words)
        self.assertTrue(self.picker.lists_box.isAncestorOf(self.picker.import_link))
        self.assertEqual(self.picker.import_link.text(), "Import from a file…")
        self.assertEqual([action.text() for action in self.picker.import_menu.actions()],
                         ["A ZIP or INI files…", "A folder…"])
        self.use(self.mod_list())
        self.view.choose_list("world")
        self.assertTrue(self.picker.import_link.isVisibleTo(self.picker.chooser), "also while a list is in use")

    def test_files_and_a_folder_come_in_through_the_review(self):
        for kind, picker, picked in (
                ("files", "sharever_connect.views.profiles_view.choose_files", [str(self.game), str(self.gus)]),
                ("folder", "sharever_connect.views.mods_import.choose_folder", [str(self.root)])):
            with mock.patch(picker, lambda _parent, picked=picked: picked):
                self.picker.import_actions[kind].trigger()
            self.use_review()
            self.assertEqual(self.settings()["XPMultiplier"], 3.0, kind)
            self.assertIn("AwesomeTeleporters", dict(self.view.draft.sections))
            self.assertEqual(self.harness.toasts[-1][0], "Settings imported")
            self.undo()
            self.assertEqual(self.view.draft, Draft())

    def test_a_read_that_breaks_is_said_and_doesnt_hang(self):
        with mock.patch.object(profiles, "read_paths", side_effect=RuntimeError("odd file")):
            self.drop(self.gus)
        self.assertEqual(self.said, ["Connect couldn’t read that file."])
        self.assertTrue(self.picker.list_problem.isHidden())

    def test_nothing_picked_changes_nothing(self):
        with mock.patch("sharever_connect.views.profiles_view.choose_files", lambda _parent: []):
            self.picker.import_actions["files"].trigger()
        self.assertIsNone(self.view.reviewing)
        self.assertEqual(self.said, [])

    def drop(self, *paths, text=""):
        mime = QMimeData()
        if paths:
            mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        else:
            mime.setText(text)
        step = self.view.form
        self.assertTrue(step.acceptDrops())
        step.dropEvent(SimpleNamespace(mimeData=lambda: mime, acceptProposedAction=lambda: None))

    def test_a_drop_anywhere_on_the_step_still_works(self):
        packed = self.root / "server.zip"
        with zipfile.ZipFile(packed, "w") as archive:
            archive.write(self.gus, "GameUserSettings.ini")
        self.drop(packed)
        self.use_review()
        self.assertEqual(self.settings()["TamingSpeedMultiplier"], 5.0)
        self.drop(self.gus, self.game)
        self.use_review()
        self.drop(text="XPMultiplier=8.0")
        self.use_review()
        self.assertEqual(self.settings()["XPMultiplier"], 8.0)

    def test_a_file_that_holds_nothing_is_said_plainly(self):
        notes = self.root / "notes.txt"
        notes.write_text("hello there", encoding="utf-8")
        self.drop(notes)
        self.assertEqual(self.said, ["Connect couldn’t find settings or Workshop mods in that."])
        self.assertTrue(self.picker.list_problem.isHidden(), "Reading the import… is gone")

    def test_files_are_read_off_the_ui_thread_and_a_late_answer_opens_nothing(self):
        held = []
        with mock.patch.object(b26.background, "read_later", lambda _o, _k, work, done: held.append((work, done))):
            self.drop(self.gus)
        self.assertEqual(self.picker.list_problem.text.text(), "Reading the import…")
        self.assertIsNone(self.view.reviewing)
        self.view.reset()   # left New world meanwhile (Discard)
        work, done = held[0]
        done(work())
        self.assertIsNone(self.view.reviewing, "no page jumps in front of him")

    def test_start_over_is_a_quiet_link_at_the_end_with_what_it_would_reset(self):
        step = self.view.form
        self.assertTrue(self.view.start_over_row.isHidden(), "a fresh step has nothing to say")
        self.drop(self.gus, self.game)
        self.use_review()
        self.assertTrue(self.view.start_over_button.isVisibleTo(step))
        self.assertEqual(self.view.start_over_button.property("kind"), "link")
        self.assertEqual(self.view.brought_line.text(), "Changed: 3 settings · 2 mod settings")
        self.view.start_over_button.click()
        self.assertTrue(self.view.start_over_row.isHidden())
        self.assertEqual(self.harness.toasts[-1][0], "Started over")

    def test_what_the_host_cant_take_yet_is_still_said(self):
        self.social.features.overrides = self.social.features.available = False
        self.game.write_text("[/script/shootergame.shootergamemode]\nHarvestResourceItemAmountClassMultipliers="
                             "(ClassName=\"PrimalItemResource_Wood_C\",Multiplier=2.0)\n", encoding="utf-8")
        self.drop(self.game)
        self.use_review()
        self.assertEqual(self.view.held_line.text(), profiles.GATED)
        self.assertTrue(self.view.held_line.isVisibleTo(self.view.form))

    def test_pasted_settings_are_under_mods_import(self):
        """New world's Paste, now where the other sources are: the same reader, then the same preview."""
        from sharever_connect.views import mods_import
        self.assertIn(("paste", "Pasted settings", "INI lines, an ActiveMods line, or Workshop IDs and links."),
                      mods_import.SOURCES)
        dialog = mods_import.ImportSource(None)
        self.addCleanup(dialog.deleteLater)
        with mock.patch("sharever_connect.views.profiles_view.clipboard_settings", lambda: ""), \
                mock.patch.object(mods_import, "read_later", b26.now):
            dialog.rows["paste"].click()
            self.assertFalse(dialog.text.isHidden())
            self.assertTrue(dialog.files.isHidden() and dialog.link.isHidden())
            self.assertFalse(dialog.confirm_button.isEnabled(), "nothing pasted yet")
            dialog.text.setPlainText("hello there")
            dialog.accept()
            self.assertIsNone(dialog.profile)
            self.assertIn("couldn’t find", dialog.status.text.text())
            dialog.text.setPlainText(f"ActiveMods={PRIMAL.id},{S_PLUS.id}\nXPMultiplier=2.0")
            self.assertEqual(dialog.status.text.text(), "")
            dialog.accept()
        self.assertEqual([mod[0] for mod in dialog.profile.mods], [PRIMAL.id, S_PLUS.id])
        self.assertEqual(dict(dialog.profile.settings)["XPMultiplier"], "2.0")
        preview = mods_import.ImportPreview(None, dialog.profile, self.picker.source.model, lambda *_words: None,
                                            new_world=self.view.start_from_profile, lookup=lambda _ids: {})
        self.addCleanup(preview.deleteLater)
        self.assertEqual(preview.name.text(), "", "a paste has no name to offer")
        preview.accept()                       # Create a world with this
        self.assertEqual(self.ids(), [PRIMAL.id, S_PLUS.id])
        self.assertEqual(self.settings(), {"XPMultiplier": 2.0})

    def test_the_clipboard_is_offered_only_when_it_holds_settings(self):
        from sharever_connect.views import profiles_view
        for text, offered in (("XPMultiplier=2.0", True), ("a private note", False), ("", False)):
            clipboard = SimpleNamespace(text=lambda text=text: text)
            with mock.patch.object(profiles_view, "QGuiApplication", SimpleNamespace(clipboard=lambda: clipboard)):
                self.assertEqual(profiles_view.clipboard_settings(), text if offered else "")


class EmptyModsCard(PickCase):
    def test_folded_and_empty_it_offers_both_ways(self):
        self.view.choose_list("mods")
        card = self.view.mods_card
        self.assertFalse(card.expanded)
        self.assertEqual(card.summary.text(), "")
        self.assertEqual((self.view.choose_list_button.text(), self.view.add_mods_button.text()),
                         ("Use a mod list", "Add mods"))
        self.assertTrue(card.header.isAncestorOf(self.view.empty_actions), "shown while it is folded")
        self.assertFalse(self.view.empty_actions.isHidden())
        self.add(S_PLUS)
        self.assertTrue(self.view.add_mods_button.isHidden(), "it has mods now")
        self.picker.remove(S_PLUS.id)
        self.assertFalse(self.view.add_mods_button.isHidden())

    def test_add_mods_opens_the_card_with_its_search_and_paste_field(self):
        self.view.choose_list("mods")
        self.view.add_mods_button.click()
        self.assertTrue(self.view.mods_card.expanded)
        for field in (self.picker.search.field, self.picker.field):
            self.assertTrue(self.view.mods_card.body.isAncestorOf(field))

    def test_choose_one_of_my_lists_opens_the_lists(self):
        self.mod_list()
        self.use(self.rates())     # settings in use, no mods
        self.view.choose_list_button.click()
        self.assertTrue(self.picker.list_grid.isVisibleTo(self.picker.chooser))
        self.assertFalse(self.view.mods_card.expanded)


class OnePicker(PickCase):
    def test_use_is_offered_in_one_place_only(self):
        self.library.save(profiles.Profile(mods=((S_PLUS.id, "S+", True),)), "world", "Kept here")
        self.mod_list()
        self.view.choose_list("world")
        self.assertFalse(hasattr(self.view, "profiles_button"))
        self.assertEqual([b for b in self.view.form.findChildren(QPushButton)
                          if b.text() == "Use" and b.isVisibleTo(self.view.form)], [], "none on the page itself")
        self.assertEqual(len(self.picker.choice_rows), 1)

    def test_manage_profiles_opens_the_files_without_a_second_use(self):
        self.library.save(profiles.Profile(mods=((S_PLUS.id, "S+", True),)), "world", "Kept here")
        self.view.choose_list("world")
        self.assertEqual(self.picker.manage_button.text(), "Manage profiles on this PC")
        self.assertTrue(self.picker.manage_button.isVisibleTo(self.picker.chooser))
        self.picker.manage_button.click()
        words = [b.text() for b in self.dialogs[-1].findChildren(QPushButton)]
        self.assertEqual([word for word in words if word in ("Use", "Share", "Export…", "Delete")],
                         ["Share", "Export…", "Delete"])


class InTheWindow(unittest.TestCase):
    """The real window: the lists fit it at every size, and closing them moves nothing."""

    def test_the_lists_open_over_the_page_and_leave_it_where_it_was(self):
        app = QApplication.instance() or QApplication([])
        from sharever_connect.components import apply_theme
        apply_theme(app)
        screens = test_ui.ScreenTests("run")
        screens.app = app
        self.addCleanup(screens.doCleanups)
        window = screens.make(test_ui.IDLE)
        window.guide.close_guide()
        window.show()
        view = window.views[NEW_WORLD]
        picker, source = view.mod_picker, view.list_source
        source.start = lambda fresh=False: None
        source.choices = lambda: [mod_picker.ListChoice(str(n), f"List {n}", "world", 9, 3 << 30, n < 5)
                                  for n in range(8)]
        for width, height in ((900, 640), (1920, 1080), (2560, 1440)):
            window.resize(width, height)
            view.start()
            view.name_field.setText("Island")
            window.open_view(NEW_WORLD)
            bar = window.stack.currentWidget().verticalScrollBar()
            bar.setValue(bar.maximum() // 2)
            QTest.qWait(100)
            at = bar.value()
            dialog = view.choose_list("world")
            QTest.qWait(300)
            self.assertTrue(dialog.isVisible())
            self.assertLessEqual(dialog.height(), window.screen().availableGeometry().height(), f"{width}x{height}")
            self.assertEqual(len(picker.choice_rows), 8)
            dialog.reject()
            QTest.qWait(50)
            self.assertIsNone(picker.chooser)
            self.assertEqual(bar.value(), at, "the page under it stayed where it was")


if __name__ == "__main__":
    unittest.main()
