"""New world starts from one of my lists (21 Dec; build27: "Start from one of your lists", a card of its own at the
top of How it plays). My lists and the ones I follow, private ones too, world and settings profiles with them, and the profiles
saved on this PC; one click puts the mods in, in order, and links the world to the list. Fake server only."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication

from sharever_connect import ark_profiles as profiles
from sharever_connect import background, mods_api
from sharever_connect.components import apply_theme
from sharever_connect.mods_api import ModEntry, Settings
from sharever_connect.views import mod_picker, mods_page
from tests.fake_mods_server import FakeModsServer
from tests.test_build26_mods import source_words as said

APP = QApplication.instance() or QApplication([])
S_PLUS = ModEntry("731604991", "Structures Plus (S+)")
PRIMAL = ModEntry("839162288", "Primal Fear")
NAMELESS = ModEntry("1404697612", "")
SIXTEEN = tuple(ModEntry(str(700000000 + n), f"Mod {n}") for n in range(16))
GB = 1024 ** 3


def now(owner, key, work, done):
    done(work())


class Features:
    live = True

    def has(self, name):
        return self.live and name == "modlists"


class ListPickTests(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        self.patch_reads(now)
        self.server = FakeModsServer(friends={"friend"})
        self.features = Features()
        self.ctx = SimpleNamespace(social=SimpleNamespace(features=self.features,
                                                          client=SimpleNamespace(mods_post=self.server.post)))
        self.api = mods_api.ModsApi(self.server.post)
        self.mine = self.api.save(name="Ascendant base", mods=[PRIMAL, S_PLUS, NAMELESS])
        theirs = self.api.save(name="Bence’s pack", mods=[S_PLUS])
        code, _ = self.api.share(theirs.id)
        self.server.lists[theirs.id]["owner"] = "friend"
        self.api.follow(share_code=code)
        self.theirs = theirs

    def patch_reads(self, how):
        for target in (mods_page, background):
            patcher = mock.patch.object(target, "read_later", how)
            patcher.start()
            self.addCleanup(patcher.stop)

    def picker(self, library=None):
        names = []
        picker = mod_picker.ModPicker(lookup=lambda ids: names.append(ids) or {i: f"Named {i}" for i in ids},
                                      search=False, lists=mod_picker.ListSource(self.ctx, library=library))
        self.addCleanup(picker.deleteLater)
        return picker, names

    def use(self, picker, list_id):
        picker.choice_rows[list_id].use.click()

    def test_my_lists_and_followed_ones_are_offered_mine_first(self):
        self.server.sizes[self.mine.id] = 3 * GB
        picker, _ = self.picker()
        self.assertEqual(list(picker.choice_rows), [self.mine.id, self.theirs.id])
        mine, theirs = picker.choice_rows[self.mine.id], picker.choice_rows[self.theirs.id]
        self.assertEqual((mine.name.text(), mine.line.text()), ("Ascendant base", "3 mods · 3 GB"))
        self.assertEqual((theirs.name.text(), theirs.line.text()), ("Bence’s pack", "1 mod"))
        self.assertEqual([head.text() for head in picker.group_heads], ["Mine", "Following"])
        self.assertEqual(mine.use.text(), "Use", "a word, not only an icon")
        self.assertTrue(picker.list_line.isHidden(), "the quiet line is only for when there are none")
        self.assertEqual({row.isHidden() for row in picker.source_rows.values()}, {True}, "nothing is in use yet")

    def test_one_click_fills_the_mods_in_order_and_links_the_world_following(self):
        picker, names = self.picker()
        self.use(picker, self.mine.id)
        self.assertEqual([m[0] for m in picker.mods], [PRIMAL.id, S_PLUS.id, NAMELESS.id])
        self.assertEqual(picker.mods[2][1], f"Named {NAMELESS.id}", "a missing name comes from Steam")
        self.assertEqual(names, [[NAMELESS.id]])
        self.assertEqual(said(picker, "note"), "Mods from Ascendant base")
        self.assertFalse(picker.follow_row.isHidden(), "Follow updates is a visible switch")
        self.assertTrue(picker.follow.isChecked(), "and on for a list of mine")
        self.assertEqual(picker.list_link(), (self.mine.id, self.mine.revision, "follow"))
        # The world is linked after worlds/create, with the sync the switch says.
        page = SimpleNamespace(mod_picker=picker)
        from sharever_connect.views.create_world import CreateWorldView
        world_id = "11111111-2222-4333-8444-555555555555"
        self.assertTrue(CreateWorldView.link_list(page, world_id))
        link = self.server.worlds[world_id]
        self.assertEqual((link["modlistId"], link["modlistRevision"], link["modlistSync"]),
                         (self.mine.id, self.mine.revision, "follow"))
        picker.follow.setChecked(False)
        self.assertTrue(CreateWorldView.link_list(page, world_id))
        self.assertEqual(self.server.worlds[world_id]["modlistSync"], "pinned", "off: this version stays")

    def test_a_followed_list_is_copied_in_and_follows_only_when_turned_on(self):
        # quick26 (was "follows as Following does"): "follow" puts the owner's next version into the world at
        # its next start, so someone else's list starts off. The world keeps what it got unless he turns it on.
        picker, _ = self.picker()
        self.use(picker, self.theirs.id)
        self.assertFalse(picker.follow.isChecked())
        self.assertEqual(picker.list_link(), (self.theirs.id, self.theirs.revision, "pinned"))
        self.assertEqual(picker.follow_hint.tip_text, mod_picker.FOLLOW_LINE_THEIRS)
        self.assertIn("owner", picker.follow_hint.tip_text)
        picker.follow.setChecked(True)
        self.assertEqual(picker.list_link(), (self.theirs.id, self.theirs.revision, "follow"))
        self.use(picker, self.mine.id)
        self.assertTrue(picker.follow.isChecked(), "a list of his own follows, as before")
        self.assertEqual(picker.follow_hint.tip_text, mod_picker.FOLLOW_LINE)

    def test_editing_the_mods_says_the_world_wont_follow_the_list(self):
        picker, _ = self.picker()
        self.use(picker, self.mine.id)
        self.assertEqual(said(picker, "changed"), "")
        picker.remove(S_PLUS.id)
        self.assertIsNone(picker.list_link())
        self.assertEqual(said(picker, "changed"), "Changed from Ascendant base: this world won’t follow it")
        self.assertTrue(picker.source_rows["mods"].slot.isHidden())
        self.assertEqual(said(picker, "note"), "")
        # Turning a mod off is no change to which mods the list has; their order is
        self.use(picker, self.mine.id)
        picker.toggle(PRIMAL.id, False)
        self.assertIsNotNone(picker.list_link())
        picker.shift(PRIMAL.id, 1)
        self.assertIsNone(picker.list_link())
        picker.shift(PRIMAL.id, -1)
        self.assertIsNotNone(picker.list_link(), "back as the list has them: it follows again")
        self.assertEqual(said(picker, "changed"), "")

    def test_with_no_lists_a_quiet_line_says_where_they_come_from(self):
        self.server.lists.clear()
        self.server.follows.clear()
        picker, _ = self.picker()
        self.assertEqual(picker.choice_rows, {})
        self.assertFalse(picker.list_line.isHidden())
        self.assertEqual(picker.list_line.text(), "No mod lists yet. Make one under Mods.")

    def test_nothing_is_asked_before_the_routes_are_live(self):
        self.features.live = False
        before = len(self.server.calls)
        picker, _ = self.picker()
        self.assertEqual(picker.list_line.text(), mod_picker.CHOOSERS["mods"][2])
        self.assertEqual(picker.choice_rows, {})
        self.assertEqual(len(self.server.calls), before)

    def test_a_private_list_of_16_shows_when_the_lists_arrive_after_the_step_was_built(self):
        """build25, the owner: "Primal Fear Ragnarok Edition", 16 mods, private, and no row in New world. New world
        is built when Connect starts, before sharever.app has said it has lists; the one read at build time
        found nothing live and nothing asked again."""
        made = self.api.save(name="Primal Fear Ragnarok Edition", mods=list(SIXTEEN))
        self.assertEqual(self.server.lists[made.id]["visibility"], "private")
        self.server.sizes[made.id] = 21 * GB
        self.features.live = False                 # Connect is starting: the probe hasn't answered
        held = []
        self.patch_reads(lambda owner, key, work, done: held.append((work, done)))
        picker, _ = self.picker()
        self.assertEqual(picker.choice_rows, {})
        self.features.live = True                  # ...it has now, and the step is shown
        picker.source.start()
        self.assertEqual(picker.list_line.text(), "Loading your lists…")
        self.assertFalse(picker.list_line.isHidden())
        while held:                                # the answers arrive
            work, done = held.pop(0)
            done(work())
        row = picker.choice_rows[made.id]
        self.assertEqual((row.name.text(), row.line.text()), ("Primal Fear Ragnarok Edition",
                                                              "16 mods · 21 GB"))
        self.assertTrue(picker.list_line.isHidden())
        row.use.click()
        while held:
            work, done = held.pop(0)
            done(work())
        self.assertEqual([m[0] for m in picker.mods], [entry.id for entry in SIXTEEN], "one click, in order")
        # He can still change the mods right there afterwards
        picker.toggle(SIXTEEN[3].id, False)
        picker.shift(SIXTEEN[1].id, -1)
        self.assertEqual(picker.mods[0][0], SIXTEEN[1].id)
        self.assertFalse(picker.value()[3][2])

    def test_the_step_asks_again_each_time_it_is_shown(self):
        picker, _ = self.picker()
        late = self.api.save(name="Made a minute ago", mods=[S_PLUS])
        self.assertIn(late.id, picker.choice_rows, "0.5.3: every page hears of a new list at once")
        self.api.delete(late.id)
        picker.source.start(fresh=True)            # what show_step(1) does
        self.assertNotIn(late.id, picker.choice_rows)

    def test_more_than_twelve_lists_fold_behind_show_all(self):
        for number in range(12):
            self.api.save(name=f"Extra {number}", mods=[S_PLUS])
        picker, _ = self.picker()
        self.assertEqual(len(picker.choice_rows), mod_picker.SHOWN_LISTS)
        self.assertEqual(picker.more_lists.text(), "Show all 14")
        self.assertFalse(picker.more_lists.isHidden())
        picker.more_lists.click()
        self.assertEqual(len(picker.choice_rows), 14)
        self.assertTrue(picker.more_lists.isHidden())

    def test_profiles_are_offered_too_and_one_on_this_pc_is_tagged(self):
        world = self.api.save(name="Whole world", kind="world", mods=[PRIMAL],
                              settings=Settings("[ServerSettings]\nXPMultiplier=3.0\n", "", "Ragnarok"))
        rates = self.api.save(name="Rates only", kind="settings",
                              settings=Settings("[ServerSettings]\nTamingSpeedMultiplier=5.0\n", "", None))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        library = profiles.Library(Path(folder.name))
        library.save(profiles.Profile(mods=((S_PLUS.id, "S+", True),)), "mods", "Kept here")
        picker, _ = self.picker(library=lambda: library)
        for kind, made, words in (("world", world, "1 mod"), ("settings", rates, "Settings only")):
            picker.open_lists(kind)
            self.assertEqual([(key, row.line.text()) for key, row in picker.choice_rows.items()], [(made.id, words)])
        picker.open_lists("mods")
        rows = picker.choice_rows
        local = next(row for key, row in rows.items() if key.startswith("pc:"))
        self.assertEqual((local.name.text(), local.line.text()), ("Kept here", "1 mod · on this PC"))
        # Mine: the account's first, this PC's after; then Following
        self.assertEqual(list(rows), [self.mine.id, local.choice.key, self.theirs.id])
        self.assertEqual([head.text() for head in picker.group_heads], ["Mine", "Following"])
        used, picked = [], []
        picker.list_used.connect(used.append)
        picker.profile_used.connect(picked.append)
        picker.open_lists("settings")
        self.use(picker, rates.id)
        self.assertEqual(picker.mods, [], "a settings profile brings no mods")
        self.assertEqual(used[-1].settings.ini, "[ServerSettings]\nTamingSpeedMultiplier=5.0\n")
        self.assertIsNone(picker.list_link())
        self.assertEqual(said(picker, "note"), "Settings from Rates only")
        picker.open_lists("mods")
        next(row for key, row in picker.choice_rows.items() if key.startswith("pc:")).use.click()
        self.assertEqual(picked[0].mods[0][0], S_PLUS.id)

    def test_a_list_that_cant_be_read_says_so(self):
        picker, _ = self.picker()
        self.server.offline = True
        self.use(picker, self.theirs.id)
        self.assertEqual(picker.list_problem.text.text(), mod_picker.LIST_FAILED, "said in the lists' own card")
        self.assertFalse(picker.list_problem.isHidden())
        self.assertEqual(picker.mods, [])
        self.assertTrue(picker.choice_rows[self.theirs.id].use.isEnabled(), "another try is possible")


class WorkshopIdField(unittest.TestCase):
    """build26: the red "That doesn't look like a Workshop ID or link." never stands over an empty field."""

    def setUp(self):
        apply_theme(APP)
        self.picker = mod_picker.ModPicker(lookup=lambda ids: {}, search=False)
        self.addCleanup(self.picker.deleteLater)

    def test_an_empty_add_says_nothing(self):
        for text in ("", "   "):
            self.picker.field.setText(text)
            self.picker.add_button.click()
            self.assertEqual(self.picker.problem.text(), "")
            self.assertTrue(self.picker.problem.isHidden())

    def test_the_error_goes_when_the_field_changes(self):
        self.picker.field.setText("not a mod")
        self.picker.add_button.click()
        self.assertEqual(self.picker.problem.text(), mod_picker.NOTHING_FOUND)
        self.assertFalse(self.picker.problem.isHidden())
        self.picker.field.setText("not a mo")
        self.assertTrue(self.picker.problem.isHidden())
        self.picker.field.setText("still not one")
        self.picker.add_button.click()
        self.picker.field.clear()
        self.assertEqual(self.picker.problem.text(), "", "an emptied field has no error under it")

    def test_the_error_goes_when_the_mods_are_set(self):
        self.picker.field.setText("not a mod")
        self.picker.add_button.click()
        self.picker.set_mods((("731604991", "S+", True),))
        self.assertTrue(self.picker.problem.isHidden())
        self.assertEqual(self.picker.problem.text(), "")

    def test_a_full_list_still_says_so_after_the_field_empties(self):
        self.picker.field.setText(" ".join(str(100000 + n) for n in range(mod_picker.MOD_LIMIT + 5)))
        self.picker.add_button.click()
        self.assertEqual(self.picker.field.text(), "")
        self.assertEqual(self.picker.problem.text(), mod_picker.FULL)


if __name__ == "__main__":
    unittest.main()
