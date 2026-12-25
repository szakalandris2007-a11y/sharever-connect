"""The Builder's pack never gets shorter by itself (24 Dec: a list of 20 mods came back as 14), whatever sharever.app
answers: pack_keeper's rule, then the same on the Builder's screen against the local fake server. Nothing real is
called."""

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QDialog, QScrollArea

from sharever_connect import ark_profiles, mods_api, pack_keeper
from sharever_connect.mods_api import ModEntry, Pack, Pick
from sharever_connect.pack_keeper import asked, beside, everything, merge, start_state
from sharever_connect.views import builder_changes, mods_builder
from tests import layout_fit, test_builder_small, test_mods_page
from tests.test_mods_builder import APP, BuilderTestCase

HERE = Path(__file__).resolve().parent
PRIMAL, S_PLUS, STORAGE = "839162288", "731604991", "1609138312"
ETERNAL, SPYGLASS, BOSSES = "893735676", "1404697612", "2222222"
NAMES = {PRIMAL: "Primal Fear", S_PLUS: "Structures Plus (S+)", STORAGE: "Dino Storage v2", ETERNAL: "ARK Eternal",
         SPYGLASS: "Awesome Spyglass!", BOSSES: "Primal Fear Boss Expansion"}


def many(count, off=()):
    return tuple(ModEntry(str(700_000 + n), f"Creature {chr(65 + n // 26)}{chr(65 + n % 26)}", n not in off)
                 for n in range(count))


def picks(ids, title="{}"):
    return tuple(Pick(mod_id, title.format(mod_id), "", None, ()) for mod_id in ids)


def ids_of(items):
    return [item.id for item in items]


def on_off(state):
    return [(entry.id, entry.enabled) for entry in everything(state)]


class WhatAMessageAsksFor(unittest.TestCase):
    def check(self, message, named=(), fewer=False):
        with self.subTest(message=message):
            found = asked(message, NAMES)
            self.assertEqual((set(found.named), found.fewer), (set(named), fewer))

    def test_by_name(self):
        for message in ("Remove Primal Fear", "remove primal fear.", "Primal Fear should go", "take Primal Fear out",
                        "Get rid of Primal Fear please", "Can you remove Primal Fear?", "I don't want Primal Fear",
                        "Remove Primal Fear because it doesn’t work", "Remove Primal Fear, keep S+",
                        "Replace Primal Fear with ARK Eternal", "Use ARK Eternal instead of Primal Fear",
                        "Primal Fear: remove it", "I want Primal Fear removed", "add S+ and remove Primal Fear",
                        "Vedd ki a Primal Feart", "a Primal Fear nem kell"):
            self.check(message, (PRIMAL,))
        self.check("Take out Primal Fear, S+ and Dino Storage", (PRIMAL, S_PLUS, STORAGE))
        self.check("Primal Fear and S+ should go", (PRIMAL, S_PLUS))
        self.check("Remove Primal Fear Boss Expansion", (BOSSES,))
        self.check("get rid of s+", (S_PLUS,))

    def test_by_number_or_link(self):
        self.check("remove 731604991", (S_PLUS,))
        self.check("remove https://steamcommunity.com/sharedfiles/filedetails/?id=731604991 please", (S_PLUS,))
        self.check("remove 7316049910")

    def test_in_doubt_the_mod_stays(self):
        for message in ("", "Primal Fear", "Primal Fear is great", "Don’t remove Primal Fear", "Never remove Primal Fear",
                        "Is it better without Primal Fear?", "Should I remove Primal Fear?", "Remove Primal Fear?",
                        "What happens if you remove Primal Fear?", "Remove Primal Fear if it is old",
                        "I don't want to remove Primal Fear", "Primal Fear was removed by mistake",
                        "Remove the fog from Primal Fear", "With Primal Fear loaded I want to remove the fog",
                        "Remove Primal Fear bosses", "Remove Primal Fear Aberration", "Remove Primal", "Remove it",
                        "Remove Dino Storage v3", "Increase the drop rates of S+", "Keep only S+",
                        "Ne vedd ki a Primal Feart"):
            self.check(message)
        two = {"11111": "Stacks", "22222": "Stacks", "33333": ""}
        self.assertEqual(asked("Remove Stacks", two).named, frozenset())
        self.assertEqual(asked("Remove 22222", two).named, {"22222"})

    def test_a_general_wish(self):
        for message in ("Fewer mods", "Smaller download", "less mods please", "Too many mods!", "Make the pack smaller",
                        "at most 5 mods", "no more than 4 mods", "under 5 GB", "Remove the dino mods", "Remove duplicates",
                        "Fewer mods if possible", "Kevesebb mod", "kisebb letöltés"):
            self.check(message, fewer=True)
        for message in ("Easier for new players", "Harder dinos, easy building", "fewer dinos", "less grinding",
                        "at most 10 mods", "add at most 3 mods", "Up to 30 mods", "Don't remove any mods",
                        "Would fewer mods be better?"):
            self.check(message)

    def test_what_a_wish_wants_to_keep(self):
        for message in ("Fewer mods, but keep S+", "Fewer mods except S+", "Remove all mods except S+",
                        "Make the download smaller without removing S+"):
            self.check(message, fewer=True)
            self.assertEqual(asked(message, NAMES).kept, {S_PLUS})

    def test_a_long_odd_message_is_no_trouble(self):
        names = {str(10_000 + n): f"Mod (name) [{n}] + * \\ {n}" for n in range(200)}
        for message in ("remove " * 150, "(" * 1000, ", and " * 160, "\ue000\ue001 remove \ue000", "?!.;" * 250):
            self.assertEqual(asked(message, names).named, frozenset())


class Rules(unittest.TestCase):
    def setUp(self):
        self.mods = many(20)
        self.ids = ids_of(self.mods)
        self.before = start_state(self.mods, "Mine")

    def test_twenty_in_and_an_answer_with_fourteen(self):
        left = self.ids[:3] + self.ids[6:8] + self.ids[11:]
        self.assertEqual(len(left), 14)
        change = merge(self.before, Pack("New", picks(left), ()), left, "Harder dinos")
        self.assertEqual(ids_of(everything(change.state)), self.ids, "all 20, each at its place")
        self.assertEqual(ids_of(change.state.pack.core), self.ids)
        self.assertEqual((change.words, change.names), ("Added 0 · Removed 0", ""))

    def test_only_the_mod_asked_for_by_name_goes(self):
        change = merge(self.before, Pack("New", picks(self.ids[:10]), ()), (), "Remove Creature AN")
        self.assertEqual(ids_of(change.removed), ["700013"])
        self.assertEqual(ids_of(everything(change.state)), [i for i in self.ids if i != "700013"])
        self.assertEqual(change.names, "Removed: Creature AN.")

    def test_a_wish_for_fewer_mods(self):
        answer = Pack("New", picks(self.ids[:10]), picks(self.ids[10:12]))
        change = merge(self.before, answer, (), "Fewer mods, but keep Creature AN")
        self.assertEqual(on_off(change.state), [(i, True) for i in self.ids[:10]] + [(i, False) for i in self.ids[10:12]]
                         + [("700013", True)])
        self.assertEqual(change.words, "Added 0 · Removed 7 · Turned off 2")
        cut_short = merge(self.before, answer, (), "Fewer mods", whole=False)
        self.assertEqual(len(everything(cut_short.state)), 20, "an answer cut short proves nothing")
        self.assertEqual(everything(merge(self.before, Pack("", (), ()), (), "Fewer mods").state), everything(self.before))

    def test_on_and_off_stay_as_the_player_has_them(self):
        world = start_state(many(6, off=(1, 4)), "World")
        self.assertEqual(ids_of(world.pack.optional), ["700001", "700004"])
        answer = Pack("New", picks(["700000", "700001", "999999"]), picks(["700002", "888888"]))
        change = merge(world, answer, (), "Harder dinos")
        self.assertEqual(dict(on_off(change.state)),
                         {"700000": True, "700001": False, "700002": True, "700003": True, "700004": False, "700005": True,
                          "999999": True, "888888": False})
        self.assertEqual(ids_of(change.added), ["999999", "888888"])
        self.assertTrue(dict(on_off(merge(world, answer, (), "Turn on Creature AB").state))["700001"], "he named it")

    def test_a_short_odd_or_repeated_order(self):
        self.assertEqual(beside("DB", "ABCD"), ("D", "A", "B", "C"))
        self.assertEqual(beside("", "AB"), ("A", "B"))
        a, b, c, d = self.ids[:4]
        four = start_state(self.mods[:4])
        order = merge(four, Pack("", picks([a, b, c, d]), ()), [d, "1", b, d, b, "x"]).state.order
        self.assertEqual(order, (d, a, b, c))
        self.assertEqual(merge(four, Pack("", picks([d, c, a]), ()), ()).state.order, (a, b, c, d))
        order = merge(four, Pack("", picks([a, "55555", c, d]), ()), [a, "55555", c, d]).state.order
        self.assertEqual(order, (a, b, "55555", c, d))

    def test_a_mod_the_builder_never_saw_stays(self):
        change = merge(self.before, Pack("", picks(self.ids[:5]), ()), (), "Fewer mods. Remove Creature AT",
                       unseen={"700019"})
        self.assertEqual(ids_of(everything(change.state)), self.ids[:5] + ["700019"])

    def test_repeated_mods_and_missing_facts(self):
        state = start_state(self.mods[:2] + self.mods[:1])
        self.assertEqual(ids_of(everything(state)), self.ids[:2])
        bare = Pick(self.ids[0], None, "", None, ())
        change = merge(state, Pack("", (bare, bare), (bare,)), ())
        self.assertEqual(ids_of(everything(change.state)), self.ids[:2])
        self.assertEqual(change.state.pack.core[0].title, "Creature AA")

    def test_which_ones_to_leave_out_first(self):
        self.assertEqual(pack_keeper.suggested_aside(many(60)), ())
        self.assertEqual(pack_keeper.suggested_aside(many(62, off=(5,))), ("700005", "700061"))
        self.assertEqual(pack_keeper.suggested_aside(many(62), ("700001",)), ("700001", "700061"))


class PackServer:
    """What the fake server answers with: core and optional ids, a loadOrder, anything else."""

    def __init__(self, case):
        self.case, self.core, self.optional, self.extra = case, (), (), {}

    def __call__(self, body):
        refusal = self.case.server.start_build(body)
        if refusal:
            return refusal

        def pick(mod_id):
            title = next((entry.label for entry in many(200) if entry.id == mod_id), f"Title {mod_id}")
            return {"id": mod_id, "title": title, "reason": "", "sizeBytes": 1000, "sources": []}
        return {"reply": "Done.", "summary": "Done.", "points": ["One"], "questions": [], "warnings": [],
                "pack": {"name": "Built", "core": [pick(i) for i in self.core],
                         "optional": [pick(i) for i in self.optional]},
                "research": {"done": [], "notResearched": []}, "left": 9, **self.extra}


class OnTheScreen(BuilderTestCase):
    def setUp(self):
        super().setUp()
        self.answer = self.server.do_mods_build = PackServer(self)

    def started(self, mods, name="Mine", **answer):
        for key, value in answer.items():
            setattr(self.answer, key, value)
        found = SimpleNamespace(mods=tuple(mods), name=name)
        panel = self.builder(lists=[("list", name)], fetch=lambda _list_id, done: done(found))
        panel.brief.start_from.setCurrentIndex(1)
        panel.start_button.click()
        return panel

    def sent(self, index=-1):
        return [(mod["id"], mod["enabled"]) for mod in self.builds()[index]["currentPack"]]

    def rows(self, panel):
        return {row.pick.id: row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)}

    def save(self, panel):
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.save_button.click()
        return [body for path, body in self.server.calls if path == "modlists/save"]

    def test_twenty_mods_stay_twenty(self):
        mods = many(20)
        ids = ids_of(mods)
        panel = self.started(mods, core=ids[:14], extra={"loadOrder": ids[:14]})
        self.assertEqual(self.sent(), [(i, True) for i in ids], "all of them from the first message on")
        self.assertEqual(ids_of(panel.entries()), ids)
        self.assertEqual(panel.change_line.words.text(), "Added 0 · Removed 0")
        bubble = panel.findChildren(mods_builder.AnswerBubble)[-1]
        self.assertEqual([line.mod_id for line in bubble.order_lines], ids, "the chat's order is the pack's")
        panel.send("Smoother please")
        self.assertEqual(self.sent(), [(i, True) for i in ids])

    def test_a_world_with_mods_that_are_off(self):
        mods = many(5, off=(1, 3))
        everything_ = [(entry.id, entry.enabled) for entry in mods]
        panel = self.started(mods, core=["700000", "700001"])
        self.assertEqual(self.sent(), everything_)
        panel.send("Harder dinos")
        self.assertEqual(self.sent(), everything_, "on and off as in the world")
        self.server.steam_gone.clear()
        with mock.patch.object(mods_builder.mods_ai, "check_on_steam",
                               lambda _api, ids: mods_builder.mods_ai.SteamCheck({i: f"Steam {i}" for i in ids})):
            save = self.save(panel)[-1]
        self.assertEqual([(m["id"], m["enabled"]) for m in save["mods"]], everything_, "and so they are saved")

    def test_an_import(self):
        text = "\n".join((HERE / name).read_text(encoding="utf-8")
                         for name in ("fixtures_ascendant_gus.ini", "fixtures_ascendant_game.ini"))
        mods = [ModEntry(mod_id, title or "", on) for mod_id, title, on in ark_profiles.read("", text).mods]
        panel = self.started(mods, core=ids_of(mods)[2:5])
        self.assertEqual([mod_id for mod_id, _on in self.sent()], ids_of(mods))
        self.assertEqual(len(panel.entries()), 16)

    def test_a_new_suggestion_goes_along_switched_off(self):
        panel = self.started((), core=["700000"], optional=["700001"])
        self.assertTrue(panel.change_line.isHidden(), "nothing to compare with yet")
        panel.send("More")
        self.assertEqual(self.sent(), [("700000", True), ("700001", False)])

    def test_remove_and_undo_and_what_is_sent_next(self):
        panel = self.started(many(4, off=(2,)), core=["700000", "700001", "700003"])
        panel.move_mod("700003", 0)
        order = panel.order
        before = [(entry.id, entry.enabled) for entry in everything(panel.state())]
        self.answer.core = ["700000", "999999"]
        panel.send("Remove Creature AB and Creature AC")
        self.assertEqual(panel.change_line.words.text(), "Added 1 · Removed 2")
        self.assertEqual(panel.change_line.names.text(), "Removed: Creature AB and Creature AC.")
        panel.change_line.undo_button.click()
        self.assertEqual([(entry.id, entry.enabled) for entry in everything(panel.state())], before)
        self.assertEqual((panel.order, panel.order_moved), (order, True))
        self.assertTrue(panel.change_line.isHidden())
        self.assertFalse(panel.undo_change())
        panel.send("Harder dinos")
        self.assertEqual(self.sent(), before)
        self.rows(panel)["700001"].remove.click()
        self.assertNotIn("700001", self.rows(panel))
        self.assertEqual(panel.change_line.words.text(), "Added 0 · Removed 1")
        panel.send("Smoother")
        self.assertNotIn("700001", dict(self.sent()))

    def later(self):
        waiting = []
        patcher = mock.patch.object(mods_builder, "read_later",
                                    lambda owner, key, work, done: waiting.append((work, done)))
        patcher.start()
        self.addCleanup(patcher.stop)
        return waiting

    def test_nothing_is_taken_out_or_undone_while_an_answer_is_on_its_way(self):
        panel = self.started(many(3), core=["700000"])
        waiting = self.later()
        panel.send("Harder dinos")
        self.assertFalse(panel.remove_mod("700000"))
        self.assertFalse(panel.undo_change())
        self.assertFalse(panel.change_line.undo_button.isEnabled())
        self.assertFalse(self.rows(panel)["700000"].remove.isEnabled())
        (work, done), = waiting
        done(work())
        self.assertTrue(self.rows(panel)["700000"].remove.isEnabled())

    def test_a_late_answer_after_start_over_is_dropped(self):
        panel = self.started(many(3), core=["700000"])
        waiting = self.later()
        panel.send("Harder dinos")
        panel.start_over()
        self.assertTrue(panel.brief.isVisibleTo(panel))
        self.assertTrue(panel.start_button.isEnabled())
        (work, done), = waiting
        done(work())
        self.assertIsNone(panel.pack)
        self.assertEqual((panel.start_pack, panel.messages, panel.busy), ((), 0, False))
        self.assertTrue(panel.change_line.isHidden())

    def test_sixty_one_mods_ask_before_anything_is_sent(self):
        mods = many(61, off=(7,))
        for said, sent in ((QDialog.DialogCode.Rejected, 0), (QDialog.DialogCode.Accepted, 1)):
            with mock.patch.object(builder_changes.ReadDialog, "exec", return_value=said) as asking:
                panel = self.started(mods, core=["700000"])
            asking.assert_called_once()
            self.assertEqual(len(self.builds()), sent)
            self.assertEqual(panel.brief.isVisibleTo(panel), not sent)
            self.assertTrue(sent or panel.start_button.isEnabled())
        self.assertEqual([i for i, _on in self.sent()], [i for i in ids_of(mods) if i != "700007"])
        self.assertEqual(ids_of(everything(panel.state())), ids_of(mods), "the one left out stays in the pack")
        panel.send("Fewer mods")   # the choice was made: not asked again
        self.assertEqual(on_off(panel.state()), [("700000", True), ("700007", False)])

    def test_the_question_about_which_ones_the_builder_reads(self):
        dialog = builder_changes.ReadDialog(None, many(62))
        self.addCleanup(dialog.deleteLater)
        self.assertIn("62", dialog.detail.text())
        self.assertEqual(dialog.aside, {"700060", "700061"})
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.switches["700060"].setChecked(True)
        self.assertEqual(dialog.count.text(), "61 of 60 chosen. Turn off 1 more.")
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.switches["700000"].setChecked(False)
        self.assertEqual(dialog.aside, {"700000", "700061"})
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_more_than_sixty_are_never_cut(self):
        with self.assertRaises(mods_api.ModsError):
            self.api.build(mods_api.Conversation(), "hi", brief={}, current_pack=many(61))
        self.assertEqual(self.builds(), [])

    def test_a_list_that_cant_be_read_leaves_start_building_there(self):
        panel = self.builder(lists=[("list", "Mine")], fetch=lambda _list_id, done: done(None))
        panel.brief.start_from.setCurrentIndex(1)
        panel.start_button.click()
        self.assertTrue(panel.start_button.isEnabled())

    def test_a_save_that_loses_mods_asks_first(self):
        mods = [ModEntry(mod_id, NAMES[mod_id]) for mod_id in (PRIMAL, S_PLUS, STORAGE)]
        panel = self.started(mods, core=[PRIMAL, S_PLUS])
        self.assertEqual(len(self.save(panel)), 1)
        self.assertEqual(self.removals, [], "nothing goes: no question")
        panel.send("Remove Dino Storage")
        self.agrees = False
        self.assertEqual(len(self.save(panel)), 1, "Cancel: nothing is saved")
        gone = (("Not in the pack any more", ["Dino Storage v2"]),)
        self.assertEqual(self.removals, [("Save without 1 mod?", "Save", gone)])
        self.assertFalse(panel.busy)
        self.agrees = True
        saves = self.save(panel)
        self.assertEqual([mod["id"] for mod in saves[-1]["mods"]], [ETERNAL, PRIMAL, S_PLUS], "and what Primal Fear needs")
        self.assertEqual(len(saves), 2)

    def test_a_mod_no_longer_on_steam_stays_with_its_warning(self):
        mods = [ModEntry(PRIMAL, "Primal Fear", True, True), ModEntry(S_PLUS, "Structures Plus (S+)")]
        self.server.steam_gone.add(PRIMAL)
        panel = self.started(mods, core=[S_PLUS])
        rows = self.rows(panel)
        self.assertEqual([chip.words for chip in rows[PRIMAL].alert_chips], ["No longer on Steam"])
        self.assertFalse(rows[S_PLUS].gone)
        save, = self.save(panel)
        self.assertEqual([mod["id"] for mod in save["mods"]], [PRIMAL, S_PLUS], "his own mod is saved too")
        self.assertEqual(self.removals, [])
        self.assertTrue(self.rows(panel)[PRIMAL].gone, "and still says so")

    def test_in_the_smallest_window_the_tab_has_a_dot_and_the_line_fits(self):
        panel = self.started([ModEntry(entry.id, f"{entry.label} with a rather long name for a mod") for entry in many(12)],
                             core=["700000"])
        holder = QScrollArea()
        holder.setWidgetResizable(True)
        holder.setWidget(panel)
        self.addCleanup(holder.deleteLater)
        holder.resize(*test_builder_small.page_size(800, 600))
        holder.show()
        self.settle()
        tab = panel.tabs.tabs["pack"]

        def dot():   # made when it is needed first
            return getattr(tab, "dot", None) is not None and tab.dot.isVisibleTo(panel)

        panel.show_side("pack")
        panel.show_side("chat")
        panel.send("Harder dinos")
        self.assertFalse(dot(), "the answer left 11 out: they all stay, nothing changed")
        self.answer.core = ["700000", "700001", "999999"]
        panel.send("Fewer mods")
        self.assertEqual(panel.change_line.words.text(), "Added 1 · Removed 10")
        self.assertTrue(dot())
        panel.show_side("pack")
        self.settle()
        self.assertFalse(dot(), "seen")
        self.assertTrue(panel.change_line.isVisibleTo(panel))
        self.assertLessEqual(panel.width(), holder.viewport().width())
        line = panel.change_line
        self.assertGreaterEqual(line.words.width(), line.words.sizeHint().width())
        self.assertLessEqual(line.undo_button.geometry().right(), line.width())
        self.assertEqual(layout_fit.problems(panel), [])

    @staticmethod
    def settle():
        for _ in range(6):
            APP.processEvents()

    def test_a_list_over_its_size_says_so(self):
        with mock.patch.object(builder_changes.ReadDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel = self.started(many(200), core=["700000", "999999"])
        self.assertEqual(len(panel.entries()), 201)
        self.assertEqual(self.save(panel), [])
        self.assertEqual(self.toasts[-1][1], "A list or a world holds 200 mods. Take 1 out of the pack first.")


class AWorldLosesMods(test_mods_page.Base):
    def test_use_in_a_world_names_them_first(self):
        now = [{"id": PRIMAL, "label": "Primal Fear", "enabled": True}, {"id": S_PLUS, "label": "", "enabled": True},
               {"id": STORAGE, "label": "Dino Storage v2", "enabled": True}, "odd", {"id": 5}]
        goes = pack_keeper.world_loses(now, (ModEntry(PRIMAL, "Primal Fear"), ModEntry(STORAGE, "Dino Storage v2", False)))
        self.assertEqual(goes, {S_PLUS: f"Workshop mod {S_PLUS}", STORAGE: "Dino Storage v2 (turned off)"})
        self.assertEqual(pack_keeper.world_loses(None, ()), {})

    def test_cancel_changes_nothing(self):
        made = self.api.save(name="Starter", mods=[test_mods_page.PRIMAL])
        full, calls, done, failed, questions = self.api.get(made.id), [], [], [], []
        world = {"revision": 4, "mods": [{"id": S_PLUS, "label": "Structures Plus", "enabled": True}]}

        def call(path, _body, then, _what):
            calls.append(path)
            then(world if path == "worlds/get" else {"ok": True}, None)
            return True
        model = self.view.model
        with mock.patch.object(model, "world_call", lambda: call), mock.patch.object(model, "act"):
            for yes in (False, True):
                model.use_in_world("w1", full, "follow", done.append, failed.append,
                                   ask=lambda goes, yes=yes: questions.append(goes) or yes)
        self.assertEqual(calls, ["worlds/get", "worlds/get", "worlds/update"])
        self.assertEqual(questions, [{S_PLUS: "Structures Plus"}] * 2)
        self.assertEqual(failed, [""])


class TheQuestion(unittest.TestCase):
    def test_it_says_which_ones_and_cancel_is_the_safe_choice(self):
        seen = []

        def look(dialog):
            seen.append((dialog.heading.text(), dialog.detail.text(), dialog.confirm_button.text(),
                         dialog.cancel_button.isDefault()))
            return QDialog.DialogCode.Rejected
        with mock.patch.object(builder_changes.Dialog, "exec", look):
            self.assertFalse(builder_changes.ask_removal(None, "Save without 2 mods?", "Save",
                                                         (("Not in the pack any more", ["A", "B"]), ("Steam", []))))
        self.assertEqual(seen, [("Save without 2 mods?", "Not in the pack any more: A, B.", "Save", True)])


if __name__ == "__main__":
    unittest.main()
