"""The Modpack Builder and the Mods page's AI hook against the local fake of sharever.app: nothing is asked
before a press, each message and lookup is its own press with its cost on screen, the pack is a draft until
Save as list, and Mod Doctor opens from a list's Check. Nothing real is called."""

import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication, QDialog

from sharever_connect import ark_profiles as profiles
from sharever_connect import mods_ai, mods_api
from sharever_connect.components import apply_theme
from sharever_connect.mods_api import ModEntry
from sharever_connect.views import mods_builder, mods_doctor, mods_page
from tests.fake_mods_server import LIMITS, FakeModsServer

APP = QApplication.instance() or QApplication([])
HERE = Path(__file__).resolve().parent
S_PLUS = ModEntry("731604991", "Structures Plus (S+)")
PRIMAL = ModEntry("839162288", "Primal Fear")
WORKSHOP = "https://steamcommunity.com/sharedfiles/filedetails/?id="


def now(owner, key, work, done):
    done(work())


SOURCE_KINDS = (("Workshop page", WORKSHOP + "{id}", 1), ("ARK wiki", "https://ark.wiki.gg/wiki/Mod:{id}", 3),
                ("Discussion", "https://steamcommunity.com/workshop/filedetails/discussion/{id}/", 4))


def pick(mod_id, title, reason, size, sources=1):
    return {"id": mod_id, "title": title, "reason": reason, "sizeBytes": size,
            "sources": [{"title": words, "url": url.format(id=mod_id), "tier": tier, "quote": title}
                        for words, url, tier in SOURCE_KINDS[:sources]]}


class BuilderFakeServer(FakeModsServer):
    """The fake with a fuller Builder answer (core and optional picks, a question, a warning, picks whose
    sources weren't checked) and a research answer with a claim. Test-only."""

    def do_mods_build(self, body):
        refusal = self.start_build(body)
        if refusal:
            return refusal
        return {"reply": "A first pack is ready: 3 core mods and 2 optional ones. Say what to change.",
                "questions": ["Is there a mod that has to be in?"],
                "warnings": ["Primal Fear makes wild dinos much stronger. Hard for new players."],
                "pack": {"name": "Ragnarok Primal Fear",
                         "core": [pick("839162288", "Primal Fear", "The harder dino tiers", 2.9 * 1024 ** 3, 3),
                                  pick("893735676", "ARK Eternal", "Primal Fear needs it", 400 * 1024 ** 2),
                                  pick("731604991", "Structures Plus (S+)", "Asked for · easy building",
                                       890 * 1024 ** 2, 2)],
                         "optional": [pick("1404697612", "Awesome Spyglass!", "Shows levels before a fight",
                                           48 * 1024 ** 2, 0),
                                      pick("1609138312", "Dino Storage v2", "Keeps strong tames safe", None)]},
                "research": {"done": ["839162288"], "notResearched": ["1404697612"]},
                "left": LIMITS["build"] - self.used["build"]}

    def do_mods_research(self, body):
        reply = super().do_mods_research(body)
        if isinstance(reply, tuple):
            return reply
        reply.update(noSources=False, claims=[{"text": "Shows a creature’s level and stats.",
                                               "sources": [{"title": "Workshop page", "url": WORKSHOP + body["modIds"][0],
                                                            "tier": 1, "quote": ""}]}])
        return reply


class BuilderTestCase(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)
        for target in (mods_builder, mods_doctor, mods_page):
            patcher = mock.patch.object(target, "read_later", now)
            patcher.start()
            self.addCleanup(patcher.stop)
        timer = mock.patch.object(mods_builder.QTimer, "singleShot", lambda *a: None)
        timer.start()
        self.addCleanup(timer.stop)
        self.server = BuilderFakeServer()
        self.api = mods_api.ModsApi(self.server.post)
        self.allowance = mods_ai.Allowance()
        self.toasts, self.saved, self.checked = [], [], []
        self.removals = []   # the questions before mods go: (title, confirm, ((why, names), ...))
        asking = mock.patch.object(mods_builder, "ask_removal", self.asked_removal)
        asking.start()
        self.addCleanup(asking.stop)

    agrees = True

    def asked_removal(self, _parent, title, confirm, parts, _note=""):
        self.removals.append((title, confirm, tuple((why, list(names)) for why, names in parts if names)))
        return self.agrees

    def builder(self, lists=(), fetch=None):
        panel = mods_builder.BuilderPanel(self.api, lambda t, b="": self.toasts.append((t, b)), lists=lists,
                                          fetch_list=fetch, saved=self.saved.append, check=self.checked.append,
                                          allowance=self.allowance)
        panel.resize(1180, 900)
        self.addCleanup(panel.deleteLater)
        return panel

    def builds(self):
        return [body for path, body in self.server.calls if path == "mods/build"]


class BuilderTests(BuilderTestCase):
    def test_nothing_is_asked_before_start_and_the_cost_is_on_screen(self):
        panel = self.builder()
        # only the free allowance read (mods/limits, no AI call); this server doesn't have it yet
        self.assertEqual(self.server.calls, [("mods/limits", {})])
        self.assertIs(panel.allowance.limits_live, False)
        self.assertEqual(panel.start_cost.text(), "Each message uses 1 of today’s Builder messages")
        self.assertTrue(panel.start_button.isEnabled())
        self.assertFalse(panel.work.isVisibleTo(panel))

    def test_start_sends_the_brief_once_and_shows_the_answer_and_the_pack(self):
        panel = self.builder()
        panel.brief.pick_style("hardcore")
        panel.brief.map.setCurrentIndex(panel.brief.map.findData("Ragnarok"))
        panel.brief.wants.setText("Much harder dinos, easy building")
        panel.start_button.click()
        call, = self.builds()
        self.assertEqual(call["brief"], {"mapId": "Ragnarok", "players": 3, "style": "hardcore",
                                         "wants": "Much harder dinos, easy building", "maxMods": 15})
        self.assertEqual(call["message"], "Much harder dinos, easy building")
        self.assertIs(call["research"], False)
        self.assertEqual(call["currentPack"], [])
        self.assertTrue(panel.work.isVisibleTo(panel))
        self.assertEqual(panel.brief_line.text(), "Ragnarok · 3 players · Hardcore · up to 15 mods")
        self.assertEqual(panel.count.text(), "Message 1 of 12 · 19 Builder messages left today")
        self.assertEqual(panel.pack_line.text(), "3 mods · 4.2 GB")
        self.assertEqual(panel.pack_name.text(), "Ragnarok Primal Fear")
        rows = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)]
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0].count_label.text(), "3 notes", "its three sources, inside the closed row")
        self.assertFalse(any(row.expanded for row in rows), "a new pack starts closed")
        self.assertIsNone(rows[0].look_up, "researched picks need no lookup")
        spy = rows[3]
        self.assertEqual(spy.look_up.text(), "Look up sources…")
        self.assertFalse(spy.switch.isChecked(), "optional mods start off: the player chooses")
        self.assertEqual(panel.warnings.count(), 1)

    def test_a_suggestion_is_sent_at_once_as_his_message(self):
        """build27, decided: a click on a suggestion sends it; it is in the chat as the player's own message."""
        panel = self.builder()
        panel.start_button.click()
        mine = len(panel.findChildren(mods_builder.Bubble, "bubbleMine"))
        panel.suggest("Fewer mods")
        self.assertEqual(panel.input.text(), "", "sent, not left in the box")
        self.assertEqual(len(self.builds()), 2)
        said = panel.findChildren(mods_builder.Bubble, "bubbleMine")
        self.assertEqual(len(said), mine + 1)
        self.assertEqual(said[-1].words.text(), "Fewer mods")
        second = self.builds()[1]
        self.assertEqual(second["message"], "Fewer mods")
        self.assertEqual([turn["role"] for turn in second["history"]], ["user", "assistant"])
        self.assertEqual([(m["id"], m["enabled"]) for m in second["currentPack"]],
                         [("839162288", True), ("893735676", True), ("731604991", True), ("1404697612", False),
                          ("1609138312", False)], "the whole pack goes with the next message, the ones that are off too")

    def test_optional_mods_switched_on_join_the_saved_list(self):
        panel = self.builder()
        panel.start_button.click()
        rows = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)]
        rows[4].switch.setChecked(True)
        self.assertEqual(panel.pack_line.text(), "4 mods · 4.2 GB and more")
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.save_button.click()
        save = [body for path, body in self.server.calls if path == "modlists/save"][-1]
        self.assertEqual([m["id"] for m in save["mods"]], ["839162288", "893735676", "731604991", "1609138312"])
        self.assertEqual(save["name"], "Ragnarok Primal Fear")
        self.assertEqual(self.saved[0].name, "Ragnarok Primal Fear")
        self.assertEqual(panel.saved_line.text(), mods_builder.SAVED_PICK.format(name="Ragnarok Primal Fear"))
        self.assertFalse(panel.use_button.isVisibleTo(panel))   # no page to use it from: says where instead

    def save_pack(self, panel):
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.save_button.click()
        return [body for path, body in self.server.calls if path == "modlists/save"]

    def test_a_pick_steam_doesnt_know_is_left_out_of_the_saved_list(self):
        self.server.steam_gone.add("893735676")   # the fake lookup answers: not found
        panel = self.builder()
        panel.start_button.click()
        save, = self.save_pack(panel)
        lookup, = [body for path, body in self.server.calls if path == "mods/lookup"]
        self.assertEqual(lookup["ids"], ["839162288", "893735676", "731604991"])
        self.assertEqual([(m["id"], m["label"]) for m in save["mods"]],
                         [("839162288", "Primal Fear"), ("731604991", "Structures Plus (S+)")])
        self.assertEqual(self.removals, [("Save without 1 mod?", "Save", (("Steam doesn’t have", ["ARK Eternal"]),))],
                         "asked by name before anything is saved")
        self.assertEqual(self.toasts[-1], ("Saved to My lists", "Ragnarok Primal Fear. Left out Workshop mod "
                                           "893735676: Steam doesn’t know it as an ARK mod."))

    def test_good_picks_are_saved_under_steams_titles(self):
        panel = self.builder()
        panel.start_button.click()
        save, = self.save_pack(panel)
        self.assertEqual([m["id"] for m in save["mods"]], ["839162288", "893735676", "731604991"])
        self.assertEqual(save["mods"][1]["label"], "ARK Eternal")
        self.assertEqual(self.toasts[-1], ("Saved to My lists", "Ragnarok Primal Fear"))

    def test_when_steam_cant_be_checked_nothing_is_saved(self):
        panel = self.builder()
        panel.start_button.click()
        self.server.lookup_live = False   # a server without mods/lookup: 404
        self.assertEqual(self.save_pack(panel), [])
        self.assertEqual(self.toasts[-1], ("The pack wasn’t saved", mods_builder.NOT_CHECKED))
        self.assertFalse(panel.busy)
        self.assertEqual(self.saved, [])

    def test_each_pick_shows_its_workshop_picture(self):
        from PySide6.QtGui import QPixmap
        pictures, asked = mock.MagicMock(), []
        pictures.cached.return_value = None
        pictures.want_ids.side_effect = lambda owner, ids, side, ratio, done, previews=None: \
            asked.append((list(ids), side, done)) or True
        panel = mods_builder.BuilderPanel(self.api, pictures=pictures, allowance=self.allowance)
        self.addCleanup(panel.deleteLater)
        self.assertEqual(asked, [], "nothing before a pack")
        panel.start_button.click()
        (ids, side, done), = asked
        self.assertEqual((ids, side), (["839162288", "893735676", "731604991", "1404697612", "1609138312"], 36))
        done("839162288", QPixmap(36, 36))
        rows = {row.pick.id: row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)}
        self.assertTrue(rows["839162288"].tile.has_picture)
        self.assertFalse(rows["731604991"].tile.has_picture)

    def test_a_saved_pack_offers_use_in_a_world(self):
        used = []
        panel = mods_builder.BuilderPanel(self.api, lambda t, b="": self.toasts.append((t, b)), use=used.append,
                                          allowance=self.allowance)
        self.addCleanup(panel.deleteLater)
        self.assertFalse(panel.use_button.isEnabled(), "no pack yet")
        panel.start_button.click()
        self.assertTrue(panel.use_button.isVisibleTo(panel))
        self.assertEqual(panel.use_button.text(), "Use in a world")
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.save_button.click()
        self.assertEqual(panel.saved_line.text(), "Saved as Ragnarok Primal Fear under My lists.")
        self.assertEqual(used, [], "saving alone opens nothing")
        panel.use_button.click()
        saved, = used
        self.assertEqual([entry.id for entry in saved.mods], ["839162288", "893735676", "731604991"])
        self.assertEqual(len([path for path, _ in self.server.calls if path == "modlists/save"]), 1, "saved once")
        self.assertNotIn("worlds/modlist", [path for path, _ in self.server.calls])   # the dialog decides that
        panel.start_over()
        self.assertFalse(panel.use_button.isEnabled())
        self.assertFalse(panel.saved_line.isVisibleTo(panel))

    def test_use_in_a_world_on_a_draft_saves_it_first_with_only_steam_confirmed_picks(self):
        used = []
        self.server.steam_gone.add("893735676")
        panel = mods_builder.BuilderPanel(self.api, lambda t, b="": self.toasts.append((t, b)), use=used.append,
                                          allowance=self.allowance)
        self.addCleanup(panel.deleteLater)
        panel.start_button.click()
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            panel.use_button.click()
        self.assertEqual(used, [], "the save dialog was closed: nothing opens")
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.use_button.click()
        saved, = used
        self.assertEqual([entry.id for entry in saved.mods], ["839162288", "731604991"])

    def test_a_list_to_start_from_goes_with_the_first_message(self):
        gus = (HERE / "fixtures_ascendant_gus.ini").read_text(encoding="utf-8")
        game = (HERE / "fixtures_ascendant_game.ini").read_text(encoding="utf-8")
        profile = profiles.read("", gus + "\n" + game)
        entries = [ModEntry(mod_id, title or "", True) for mod_id, title, *_ in profile.mods]
        made = self.api.save(name="Ascendant", mods=entries)
        panel = self.builder(lists=[(made.id, "Ascendant · 16 mods")],
                             fetch=lambda list_id, done: done(self.api.get(list_id)))
        panel.brief.start_from.setCurrentIndex(1)
        panel.start_button.click()
        call = self.builds()[0]
        self.assertEqual([m["id"] for m in call["currentPack"]], [entry.id for entry in entries])
        self.assertEqual(len(call["currentPack"]), 16)

    def test_sources_while_building_is_the_players_choice(self):
        panel = self.builder()
        panel.brief.research.setChecked(True)
        panel.start_button.click()
        self.assertIs(self.builds()[0]["research"], True)

    def test_look_up_asks_first_then_shows_claims_with_their_sources(self):
        panel = self.builder()
        panel.start_button.click()
        spy = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)][3]
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            spy.look_up.click()
        self.assertNotIn("mods/research", [path for path, _ in self.server.calls])
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            spy.look_up.click()
        research = [body for path, body in self.server.calls if path == "mods/research"]
        self.assertEqual(research, [{"gameId": "ark_se", "modIds": ["1404697612"]}])
        self.assertEqual(spy.count_label.text(), "1 note", "said on the closed row")
        spy.header.clicked.emit()
        self.assertEqual(spy.claims.count(), 2)
        self.assertEqual(self.allowance.line("research", 0), "5 source lookups left today")

    def test_when_the_days_messages_are_used_up_sending_stops_and_says_so(self):
        panel = self.builder()
        self.server.used["build"] = LIMITS["build"]
        panel.start_button.click()
        self.assertIn("No Builder messages left today", panel.count.text())
        self.assertFalse(panel.send_button.isEnabled())
        panel.input.setText("More")
        self.assertFalse(panel.send_button.isEnabled())
        self.assertFalse(panel.send("More"))
        self.assertEqual(len(self.builds()), 1)

    def test_a_lost_connection_puts_the_message_back(self):
        panel = self.builder()
        panel.start_button.click()
        self.server.offline = True
        panel.input.setText("Smaller download")
        panel.send_button.click()
        self.assertEqual(panel.input.text(), "Smaller download")
        self.server.offline = False
        self.assertEqual(panel.messages, 1)

    def test_not_on_sharever_app_yet(self):
        self.server.fail["mods/build"] = (404, {"error": "not_found"})
        panel = self.builder()
        panel.start_button.click()
        note = panel.bubbles.itemAt(panel.bubbles.count() - 1).layout().itemAt(0).widget()
        self.assertIn("The Modpack Builder isn’t on Sharever yet", note.words.text())

    def test_check_with_mod_doctor_checks_the_draft_without_changing_it(self):
        panel = self.builder()
        panel.start_button.click()
        panel.check_button.click()
        subject, = self.checked
        self.assertEqual([entry.id for entry in subject.mods], ["839162288", "893735676", "731604991"])
        self.assertFalse(subject.can_edit)
        doctor = mods_doctor.DoctorPanel(subject, self.api, allowance=self.allowance)
        self.addCleanup(doctor.deleteLater)
        self.assertIs([body for path, body in self.server.calls if path == "mods/doctor"][-1]["ai"], False)

    def test_start_over_forgets_the_conversation(self):
        panel = self.builder()
        panel.start_button.click()
        first = panel.conversation.id
        panel.start_over()
        self.assertNotEqual(panel.conversation.id, first)
        self.assertIsNone(panel.pack)
        self.assertTrue(panel.brief.isVisibleTo(panel))

    def test_a_small_window_shows_the_chat_or_the_pack_with_tabs(self):
        panel = self.builder()
        panel.start_button.click()
        panel.show()
        panel.resize(760, 900)
        self.assertEqual([part.isVisibleTo(panel) for part in (panel.tabs, panel.chat, panel.pack_card)],
                         [True, True, False])
        panel.tabs.tabs["pack"].click()
        self.assertEqual([part.isVisibleTo(panel) for part in (panel.tabs, panel.chat, panel.pack_card)],
                         [True, False, True])
        panel.resize(1180, 900)
        self.assertEqual([part.isVisibleTo(panel) for part in (panel.tabs, panel.chat, panel.pack_card)],
                         [False, True, True])

    def test_the_chat_grows_with_its_messages_without_a_resize(self):
        """22 Dec (shot 09): after the first answer the chat stayed 40 px tall, the question cut and the answer
        behind a scroll bar, until the window was resized. The answer comes later, off the UI thread, as in the
        app; the chat grows as messages come, up to its cap, with no resize."""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QScrollArea

        from sharever_connect.components import stable_gutter
        waiting = []
        deferred = mock.patch.object(mods_builder, "read_later",
                                     lambda owner, key, work, done: waiting.append((work, done)))
        deferred.start()
        self.addCleanup(deferred.stop)

        def settle():
            for _ in range(5):
                APP.processEvents()

        for width in (1000, 760):   # beside the pack, and the pack under the chat
            with self.subTest(width=width):
                panel = self.builder()
                holder = QScrollArea()
                holder.setWidgetResizable(True)
                holder.setWidget(panel)
                stable_gutter(holder)   # as the window holds a page: its width never moves with the bar
                holder.resize(width, 700)
                holder.show()
                self.addCleanup(holder.deleteLater)
                # Its bar already showing (a longer chat), so no width change re-measures it by chance
                panel.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
                settle()
                panel.brief.wants.setText("Much harder dinos, easy building")
                panel.start_button.click()
                settle()
                while waiting:
                    work, done = waiting.pop(0)
                    done(work())
                    panel.layout().activate()   # measured at once, as the page does, before the answer shows
                    settle()
                chat = panel.scroll
                need = min(chat.content_height(), chat.cap)
                self.assertGreater(need, 100)
                self.assertGreaterEqual(chat.viewport().height(), need, "as tall as its messages, up to its cap")
                panel.add_bubble("One more line to see. " * 12, mine=False)
                settle()
                need = min(chat.content_height(), chat.cap)
                self.assertGreaterEqual(chat.viewport().height(), need)
                panel.to_bottom()
                layout = chat.widget().layout()
                last = layout.itemAt(layout.count() - 1).layout().itemAt(0).widget()
                bottom = last.mapTo(chat.viewport(), last.rect().bottomLeft()).y()
                self.assertLessEqual(bottom, chat.viewport().height(), "the last message is in sight")

    def test_the_chat_and_the_pack_line_up_with_the_pages_edges(self):
        """22 Dec (shots 09 and 09b): the chat and pack cards sat 9 px in from the page's content edges on each
        side (the cards' row kept Qt's own margins). They line up with the heading and the brief."""
        from PySide6.QtCore import QPoint
        panel = self.builder()
        panel.show()
        panel.start_button.click()
        for width, side in ((1180, "chat"), (760, "chat"), (760, "pack")):   # beside each other, and one at a time
            with self.subTest(width=width, side=side):
                panel.resize(width, 900)
                panel.show_side(side)
                for _ in range(3):
                    APP.processEvents()
                for card_ in (part for part in (panel.chat, panel.pack_card) if part.isVisibleTo(panel)):
                    left = card_.mapTo(panel, QPoint(0, 0)).x()
                    right = left + card_.width()
                    beside = panel.chat.width() + panel.columns.spacing()
                    self.assertTrue(left == 0 or width == 1180 and left == beside, f"left edge at {left}")
                    self.assertTrue(right == panel.width() or width == 1180 and right == panel.chat.width(),
                                    f"right edge at {right}")
                self.assertEqual(panel.work.mapTo(panel, QPoint(0, 0)).x(), panel.brief.mapTo(panel, QPoint(0, 0)).x())

    def test_no_words_use_we_or_i(self):
        import re
        texts = [mods_builder.TITLE, mods_builder.INTRO, mods_builder.WRONG, mods_builder.CANT_KNOW,
                 mods_builder.NOT_LIVE, mods_builder.NO_PACK, mods_builder.DRAFT, mods_builder.SAVED,
                 mods_builder.RESEARCH_DOES, *mods_builder.SUGGESTIONS, *mods_builder.STYLE_DETAIL.values()]
        for text in texts:
            self.assertIsNone(re.search(r"\b(we|our|us|I|me)\b", text), text)


class TurnLimitTests(BuilderTestCase):
    """A Builder conversation ends after MAX_TURNS of the player's messages; the pack stays and can be saved."""

    def talk(self, panel, times):
        for index in range(times):
            panel.input.setText(f"Change {index}")
            panel.send_button.click()

    def test_after_twelve_messages_the_box_closes_and_the_pack_can_still_be_saved(self):
        self.assertEqual((mods_api.MAX_TURNS, mods_api.HISTORY_MAX), (12, 12))
        panel = self.builder()
        panel.start_button.click()
        self.talk(panel, 10)
        self.assertEqual(panel.conversation.turns, 11)
        self.assertFalse(panel.full_row.isVisibleTo(panel))
        self.talk(panel, 1)
        self.assertEqual(len(self.builds()), 12)
        # the server's history: one entry per role, at most 12 (the last 6 turns)
        last = self.builds()[-1]
        self.assertEqual(len(last["history"]), 12)
        self.assertEqual([turn["role"] for turn in last["history"][:2]], ["user", "assistant"])
        self.assertTrue(panel.conversation.full)
        self.assertEqual(panel.count.text(), "Message 12 of 12 · 8 Builder messages left today")
        self.assertTrue(panel.full_row.isVisibleTo(panel))
        self.assertEqual(panel.full_line.text(), "This pack conversation is full")
        self.assertEqual(panel.new_pack_button.text(), "Start a new pack")
        self.assertFalse(panel.input_row.isVisibleTo(panel))
        self.assertFalse(panel.suggestions.isVisibleTo(panel))
        self.assertFalse(panel.send_button.isEnabled())
        self.assertFalse(panel.send("One more"))
        self.assertEqual(len(self.builds()), 12, "nothing more goes out")
        self.assertTrue(panel.save_button.isEnabled(), "the picks stay and can be saved")
        save, = self.save_pack(panel)
        self.assertEqual(len(save["mods"]), 3)
        panel.new_pack_button.click()
        self.assertTrue(panel.brief.isVisibleTo(panel))
        self.assertFalse(panel.conversation.full)

    def save_pack(self, panel):
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.save_button.click()
        return [body for path, body in self.server.calls if path == "modlists/save"]

    def test_a_failed_message_is_not_a_turn(self):
        panel = self.builder()
        panel.start_button.click()
        self.server.offline = True
        self.talk(panel, 3)
        self.server.offline = False
        self.assertEqual(panel.conversation.turns, 1)

    def test_the_fake_refuses_more_history_than_the_schema_allows(self):
        conversation = mods_api.Conversation()
        conversation.history = [{"role": "user", "text": "x"}] * 13
        body = {"gameId": "ark_se", "conversationId": conversation.id, "brief": {}, "message": "Hi",
                "history": conversation.history}
        self.assertFalse(mods_api.valid_request("mods/build", body), "the schema's maxItems is 12 entries")
        with self.assertRaises(mods_api.ModsError) as caught:
            self.server.post("mods/build", body)
        self.assertEqual((caught.exception.code, caught.exception.field), ("invalid_request", "history"))


class StartScreenTests(BuilderTestCase):
    def test_no_native_spin_boxes_or_combo_boxes(self):
        from PySide6.QtWidgets import QAbstractSpinBox, QComboBox
        from sharever_connect.theme import Select
        panel = self.builder(lists=[("a" * 8 + "-0000-0000-0000-" + "0" * 12, "Old · 3 mods")])
        self.assertEqual(panel.brief.findChildren(QAbstractSpinBox), [])
        combos = panel.brief.findChildren(QComboBox)
        self.assertEqual(len(combos), 4)   # map, players, size, start from
        for combo in combos:
            self.assertIsInstance(combo, Select, combo.accessibleName())
        heights = {panel.brief.map.maximumHeight(), panel.brief.players.maximumHeight(),
                   panel.brief.most.maximumHeight()}
        self.assertEqual(heights, {40})
        self.assertEqual([panel.brief.players.itemText(i) for i in (0, 2, 9)], ["1 player", "3 players", "10+ players"])
        self.assertEqual([panel.brief.most.itemText(i) for i in range(4)],
                         ["Up to 10 mods", "Up to 15 mods", "Up to 20 mods", "Up to 30 mods"])
        panel.brief.players.setCurrentIndex(9)
        panel.brief.most.setCurrentIndex(3)
        self.assertEqual((panel.brief.value()["players"], panel.brief.value()["maxMods"]), (10, 30))

    def visible_texts(self, panel, words):
        from PySide6.QtWidgets import QLabel
        return [item.text() for item in panel.findChildren(QLabel)
                if item.isVisibleTo(panel) and words in item.text()]

    def test_the_limit_line_shows_once_beside_start_building(self):
        self.server.limits_live = True
        self.server.conversations.add("earlier")
        panel = self.builder()
        both = ["2 of 3 packs left today · 20 of 20 Builder messages left today"]   # one line, no dangling dot
        self.assertEqual(self.visible_texts(panel, "Builder messages"), both)
        self.assertEqual(self.visible_texts(panel, "packs"), both)
        self.assertIs(panel.start_cost.parentWidget(), panel.start_button.parentWidget())
        self.assertIs(panel.start_button.parentWidget().parentWidget(), panel.brief, "inside the card")
        self.assertEqual(panel.brief.start_layout.contentsMargins().left(), 0, "on the card content's edge")
        panel.start_button.click()
        self.assertEqual(self.visible_texts(panel, "Builder messages"),
                         ["Message 1 of 12 · 19 of 20 Builder messages left today"])
        self.assertEqual(self.allowance.line("packs", 0), "1 of 3 packs left today")

    def test_no_packs_left_today_turns_start_off(self):
        self.server.limits_live = True
        self.server.conversations.update({"a", "b", "c"})
        panel = self.builder()
        self.assertTrue(panel.start_cost.text().startswith("No packs left today · "), panel.start_cost.text())
        self.assertFalse(panel.start_button.isEnabled())
        self.assertFalse(panel.start())
        self.assertEqual(self.builds(), [])

    def test_a_fourth_conversation_is_refused_by_the_server_and_said_plainly(self):
        self.server.conversations.update({"a", "b", "c"})   # this server has no mods/limits: only its answer says
        panel = self.builder()
        panel.start_button.click()
        note = panel.bubbles.itemAt(panel.bubbles.count() - 1).layout().itemAt(0).widget()
        self.assertEqual(note.words.text(), "No packs left today. The pack so far stays here.")
        self.assertFalse(panel.start_button.isEnabled())


class MonthlyCapTests(BuilderTestCase):
    def test_mods_limits_unavailable_stops_every_ai_button_with_one_line(self):
        self.server.limits_live = True
        self.server.monthly_cap = True
        self.server.resumes_at = "2027-01-01T00:00:00Z"
        panel = self.builder()
        self.assertEqual(panel.start_cost.text(), "AI is paused until 1 January. Everything else works.")
        self.assertFalse(panel.start_button.isEnabled())
        self.assertFalse(panel.start())
        doctor = mods_doctor.DoctorPanel(SimpleNamespace(name="L", mods=(S_PLUS,), map_id=None, where="list",
                                                         can_edit=True, blocked=""), self.api, allowance=self.allowance)
        self.addCleanup(doctor.deleteLater)
        self.assertFalse(doctor.ai_button.isEnabled())
        self.assertFalse(doctor.deep_button.isEnabled())
        self.assertEqual(doctor.cost.text(), "Rules checks are free · AI is paused until 1 January. "
                                             "Everything else works.")
        self.assertNotIn("isn’t available right now", doctor.cost.text())

    def test_a_monthly_limit_answer_without_a_date_leaves_the_date_out(self):
        panel = self.builder()
        self.server.monthly_cap = True
        panel.start_button.click()
        note = panel.bubbles.itemAt(panel.bubbles.count() - 1).layout().itemAt(0).widget()
        self.assertEqual(note.words.text(), "AI is paused. Everything else works.")
        self.assertTrue(self.allowance.paused)
        self.assertEqual(panel.send_cost.text(), "AI is paused. Everything else works.")
        self.assertFalse(panel.send_button.isEnabled())

    def test_other_ai_unavailable_reasons_are_not_the_paused_line(self):
        panel = self.builder()
        panel.start_button.click()
        for reason in ("not_configured", "incomplete", "error"):
            self.server.ai_down = reason
            panel.input.setText("Fewer mods")
            panel.send_button.click()
            note = panel.bubbles.itemAt(panel.bubbles.count() - 1).layout().itemAt(0).widget()
            self.assertEqual(note.words.text(), "AI isn’t available right now. Try again later.")
            self.assertFalse(self.allowance.paused)
        self.assertEqual(self.allowance.line("build", 0), "19 Builder messages left today", "its left is kept")
        self.server.ai_down = None
        self.assertTrue(panel.send_button.isEnabled() or panel.input.text() == "")

    def test_research_at_the_cap_says_paused(self):
        panel = self.builder()
        panel.start_button.click()
        self.server.monthly_cap = True
        self.server.resumes_at = "2027-01-01"
        spy = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)][3]
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            spy.look_up.click()
        self.assertEqual(self.toasts[-1], ("AI is paused", "AI is paused until 1 January. Everything else works."))


class TooLongTests(BuilderTestCase):
    def test_a_long_chat_still_sends_with_the_oldest_turns_dropped(self):
        panel = self.builder()
        panel.start_button.click()
        for index in range(7):
            panel.input.setText(f"{index} " + "x" * 990)
            panel.send_button.click()
        last = self.builds()[-1]
        self.assertEqual(len(last["message"]), 992)
        self.assertLessEqual(mods_api.build_size(last["history"], last["message"], last["brief"]),
                             mods_api.BUILD_BUDGET)
        self.assertEqual(panel.conversation.turns, 8, "every message answered")

    def test_a_413_says_so_and_puts_the_message_back(self):
        panel = self.builder()
        panel.start_button.click()
        self.server.fail["mods/build"] = (413, {"error": "payload_too_large", "field": "history"})
        panel.input.setText("Swap Primal Fear for something lighter")
        panel.send_button.click()
        note = panel.bubbles.itemAt(panel.bubbles.count() - 1).layout().itemAt(0).widget()
        self.assertEqual(note.words.text(), mods_builder.TOO_LONG)
        self.assertEqual(panel.input.text(), "Swap Primal Fear for something lighter")
        self.assertEqual(panel.conversation.turns, 1)
        self.assertTrue(panel.send_button.isEnabled())


class SourceQuoteTests(BuilderTestCase):
    def test_a_picks_sources_show_their_quotes(self):
        panel = self.builder()
        panel.start_button.click()
        primal = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)][0]
        self.assertIsNone(primal.sources, "made when the row is first opened")
        primal.header.clicked.emit()
        self.assertEqual([quote.text() for quote in primal.sources.quotes], ["“Primal Fear”"] * 3)
        self.assertEqual([link.text() for link in primal.sources.links],
                         ["Workshop page · steamcommunity.com", "ARK wiki · ark.wiki.gg",
                          "Discussion · steamcommunity.com"])

    def test_a_claim_without_a_quote_is_at_most_a_possible_issue(self):
        panel = self.builder()
        panel.start_button.click()
        spy = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)][3]
        with mock.patch.object(mods_builder.ResearchDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            spy.look_up.click()
        spy.header.clicked.emit()
        line = spy.claims.itemAt(0).widget()
        self.assertEqual(line.chip.words, "Possible issue")
        self.assertEqual(spy.claims.itemAt(1).widget().quotes, [])

    def test_a_quoted_claim_shows_its_quote_under_its_source(self):
        quoted = mods_api.Claim("Shows levels.", (mods_api.Source("Workshop page", WORKSHOP + "1404697612", 1,
                                                                 "Shows dino levels"),))
        research = mods_api.Research("mod", (quoted,), False, "x", False, 5)
        panel = self.builder()
        panel.start_button.click()
        spy = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)][3]
        spy.show_research(research)
        spy.header.clicked.emit()
        self.assertIsNone(spy.claims.itemAt(0).widget().chip)
        sources = spy.claims.itemAt(1).widget()
        self.assertEqual([quote.text() for quote in sources.quotes], ["“Shows dino levels”"])
        layout = sources.links[0].parentWidget().layout()
        self.assertLess(layout.indexOf(sources.links[0]), layout.indexOf(sources.quotes[0]), "the quote is under it")


class PackActionTests(BuilderTestCase):
    def test_create_a_world_hands_only_confirmed_picks_to_new_world(self):
        made = []
        self.server.steam_gone.add("893735676")
        panel = mods_builder.BuilderPanel(self.api, lambda t, b="": self.toasts.append((t, b)),
                                          create=lambda name, entries: made.append((name, entries)),
                                          allowance=self.allowance)
        self.addCleanup(panel.deleteLater)
        self.assertFalse(panel.create_button.isEnabled())
        panel.start_button.click()
        self.assertEqual(panel.create_button.text(), "Create a world with this")
        panel.create_button.click()
        (name, entries), = made
        self.assertEqual(name, "Ragnarok Primal Fear")
        self.assertEqual([(entry.id, entry.label) for entry in entries],
                         [("839162288", "Primal Fear"), ("731604991", "Structures Plus (S+)")])
        self.assertEqual(self.removals, [("Create a world without 1 mod?", "Create",
                                          (("Steam doesn’t have", ["ARK Eternal"]),))])
        self.assertEqual(self.toasts[-1], ("Some picks were left out",
                                           "Steam doesn’t know Workshop mod 893735676 as an ARK mod."))
        self.assertNotIn("modlists/save", [path for path, _ in self.server.calls], "nothing is saved for it")

    def test_when_steam_cant_be_checked_no_world_is_started(self):
        made = []
        panel = mods_builder.BuilderPanel(self.api, lambda t, b="": self.toasts.append((t, b)),
                                          create=lambda name, entries: made.append(entries), allowance=self.allowance)
        self.addCleanup(panel.deleteLater)
        panel.start_button.click()
        self.server.lookup_live = False
        panel.create_button.click()
        self.assertEqual(made, [])
        self.assertEqual(self.toasts[-1], ("No world was started", mods_builder.CREATE_NOT_CHECKED))
        self.assertFalse(panel.busy)

    def test_without_a_page_to_go_to_the_two_world_actions_are_not_shown(self):
        panel = self.builder()
        panel.start_button.click()
        self.assertFalse(panel.create_button.isVisibleTo(panel))
        self.assertFalse(panel.use_button.isVisibleTo(panel))
        self.assertTrue(panel.save_button.isVisibleTo(panel))
        self.assertTrue(panel.check_button.isVisibleTo(panel))

    def test_no_suggested_settings_unless_the_answer_carries_them(self):
        from PySide6.QtWidgets import QLabel
        reply = self.server.do_mods_build
        self.server.do_mods_build = lambda body: dict(reply(body), settings={"TamingSpeedMultiplier": 3})
        panel = self.builder()
        panel.start_button.click()
        self.assertNotIn("settings", mods_api.BuildReply.__dataclass_fields__, "the contract's answer has none")
        texts = [item.text() for item in panel.findChildren(QLabel)]
        self.assertFalse(any("Suggested settings" in text or "Taming" in text for text in texts))

    def test_a_small_window_scrolls_the_pack_with_the_page_and_its_actions_follow_it(self):
        """22 Dec (the owner: one scroll): the pack no longer scrolls in a box of its own inside the page; its
        picks, warnings and actions are all on the card, the actions under the picks, nothing cut."""
        from PySide6.QtWidgets import QScrollArea
        self.server.limits_live = True
        panel = self.builder()
        holder = QScrollArea()
        holder.setWidgetResizable(True)
        holder.setWidget(panel)
        holder.resize(1000, 640)
        holder.show()
        self.addCleanup(holder.deleteLater)
        panel.start_button.click()
        long = "Primal Fear makes wild dinos much stronger and its bosses need a full tribe. " * 3
        panel.show_warnings((long,))
        for _ in range(5):
            APP.processEvents()
        self.assertIs(panel.actions_box.parentWidget(), panel.pack_card, "the actions are on the card")
        self.assertEqual(panel.pack_card.findChildren(QScrollArea), [], "no scroll of its own inside the page")
        self.assertFalse(panel.pack_list.isAncestorOf(panel.save_button))
        self.assertTrue(panel.pack_list.isAncestorOf(panel.row_widgets[1]))
        self.assertGreater(panel.actions_box.geometry().top(), panel.pack_list.geometry().bottom(),
                           "under the list")
        warning = panel.warnings.itemAt(0).widget()
        self.assertTrue(warning.wordWrap())
        right = warning.mapTo(panel.pack_list, warning.rect().topRight()).x()
        self.assertLessEqual(right, panel.pack_list.width(), "never cut at the edge")
        self.assertGreaterEqual(warning.height(), warning.heightForWidth(warning.width()), "all its lines")
        count_right = panel.count.mapTo(panel, panel.count.rect().topRight()).x()
        self.assertLessEqual(count_right, panel.width() - mods_builder.SCROLL_ROOM, "the uses line clears the bar")


class CreateHookTests(BuilderTestCase):
    def test_the_page_hands_the_picks_to_new_world_as_an_import(self):
        from sharever_connect.views.common import NEW_WORLD
        opened, reviewed, started = [], [], []
        new_world = SimpleNamespace(review=reviewed.append, start=lambda: started.append(True))
        views = [None] * NEW_WORLD + [new_world]
        view = SimpleNamespace(ctx=SimpleNamespace(window=SimpleNamespace(views=views), open_view=opened.append))
        screens = mods_builder.AiScreens.__new__(mods_builder.AiScreens)
        screens.view = view
        self.assertTrue(screens.create_world("Ragnarok Primal Fear", (S_PLUS, PRIMAL)))
        self.assertEqual((opened, started), ([NEW_WORLD], [True]))
        profile, = reviewed
        self.assertEqual(profile.kind, "mods")
        self.assertEqual(profile.mods, (("731604991", "Structures Plus (S+)", True), ("839162288", "Primal Fear", True)))
        self.assertEqual((profile.settings, profile.map_id), ((), ""), "only the mods go along")
        view.ctx.window.views = []
        self.assertFalse(screens.create_world("X", (S_PLUS,)))

    def test_new_worlds_own_review_takes_the_picks(self):
        from sharever_connect.views.common import NEW_WORLD
        from tests.test_create_world import FakeSocial, Harness
        harness = Harness(FakeSocial())
        self.addCleanup(harness.view.deleteLater)
        views = [None] * NEW_WORLD + [harness.view]
        screens = mods_builder.AiScreens.__new__(mods_builder.AiScreens)
        screens.view = SimpleNamespace(ctx=SimpleNamespace(window=SimpleNamespace(views=views),
                                                           open_view=harness.opened.append))
        self.assertTrue(screens.create_world("Ragnarok Primal Fear", (S_PLUS, PRIMAL)))
        self.assertIsNotNone(harness.view.reviewing, "New world shows its import review")
        harness.view.leave_review(use=True)
        self.assertEqual([mod[0] for mod in harness.view.draft.mods], ["731604991", "839162288"])


class Features:
    def has(self, name):
        return name == "modlists"


class PageHookTests(BuilderTestCase):
    def setUp(self):
        super().setUp()
        self.ctx = SimpleNamespace(social=SimpleNamespace(features=Features(),
                                                          client=SimpleNamespace(mods_post=self.server.post)),
                                   toast=lambda title, body="", *a, **k: self.toasts.append((title, body)))
        pictures = mock.MagicMock()
        pictures.cached.return_value = None
        with mock.patch("sharever_connect.mod_pictures.shared", return_value=pictures):
            self.view = mods_page.ModsView(self.ctx)
        self.view.resize(1180, 820)
        self.addCleanup(self.view.deleteLater)

    def test_the_head_has_build_a_pack_and_each_list_a_check(self):
        self.assertEqual(self.view.ai.build_button.text(), "Build a pack")
        self.assertTrue(self.view.ai.build_button.isEnabled())
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL])
        self.view.show_tab("mine")
        card, = self.view.cards["mine"]
        self.assertEqual(list(card.buttons), ["Use in a world", "More"])
        self.assertIn("Check", [words for words, _action in card.more_actions])
        self.assertNotIn("mods/doctor", [path for path, _ in self.server.calls])

    def test_check_opens_mod_doctor_in_the_pages_place_and_back_returns(self):
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL])
        self.view.show_tab("mine")
        self.view.cards["mine"][0].more("Check")
        screen = self.view.ai.screen
        self.assertIsInstance(screen.panel, mods_doctor.DoctorPanel)
        self.assertFalse(self.view.layout().itemAt(0).widget().isVisibleTo(self.view))
        self.assertIs([body for path, body in self.server.calls if path == "mods/doctor"][-1]["ai"], False)
        self.assertTrue(self.view.back_one())
        self.assertIsNone(self.view.ai.screen)
        self.assertTrue(self.view.layout().itemAt(0).widget().isVisibleTo(self.view))
        self.assertFalse(self.view.back_one())

    def test_build_a_pack_then_its_doctor_then_back_to_the_chat(self):
        self.view.ai.build_button.click()
        builder = self.view.ai.screen.panel
        self.assertIsInstance(builder, mods_builder.BuilderPanel)
        builder.start_button.click()
        builder.check_button.click()
        self.assertIsInstance(self.view.ai.screen.panel, mods_doctor.DoctorPanel)
        self.assertTrue(self.view.back_one())
        self.assertIs(self.view.ai.screen.panel, builder, "the chat is still there")
        self.assertEqual(builder.messages, 1)
        self.assertTrue(self.view.back_one())
        self.assertIsNone(self.view.ai.screen)

    def test_esc_goes_back_like_the_link(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        self.api.save(name="Starter", mods=[S_PLUS, PRIMAL])
        self.view.ai.build_button.click()
        builder = self.view.ai.screen.panel
        builder.start_button.click()
        builder.check_button.click()
        QTest.keyClick(self.view.ai.screen, Qt.Key.Key_Escape)   # the draft's Doctor → the Builder
        self.assertIs(self.view.ai.screen.panel, builder)
        builder.input.setText("Fewer mods")
        QTest.keyClick(builder.input, Qt.Key.Key_Escape)          # from the typed field too, nothing sent
        self.assertIsNone(self.view.ai.screen)
        self.assertNotIn("Fewer mods", [body.get("message") for body in self.builds()])
        self.assertTrue(self.view.layout().itemAt(0).widget().isVisibleTo(self.view))
        self.view.show_tab("mine")
        self.view.cards["mine"][0].more("Check")
        QTest.keyClick(self.view.ai.screen, Qt.Key.Key_Escape, Qt.KeyboardModifier.ControlModifier)
        self.assertIsNotNone(self.view.ai.screen, "only a plain Esc")
        QTest.keyClick(self.view.ai.screen, Qt.Key.Key_Escape)
        self.assertIsNone(self.view.ai.screen)

    def test_a_pack_saved_here_opens_the_pages_use_in_a_world(self):
        from sharever_connect.views import mods_dialogs
        self.view.ai.build_button.click()
        builder = self.view.ai.screen.panel
        builder.start_button.click()
        shown = []
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted), \
                mock.patch.object(mods_dialogs.UseInWorld, "exec", lambda dialog: shown.append(dialog)):
            builder.save_button.click()
            builder.use_button.click()
        dialog, = shown
        self.assertEqual(dialog.full.name, "Ragnarok Primal Fear")
        self.assertEqual(dialog.heading.text(), "Use Ragnarok Primal Fear in a world")

    def test_before_sharever_app_has_the_routes_nothing_opens(self):
        self.ctx.social.features = SimpleNamespace(has=lambda name: False)
        self.view.redraw()
        self.view.model.changed.emit()
        self.assertFalse(self.view.ai.build_button.isEnabled())
        self.assertIsNone(self.view.ai.open_builder())


@unittest.skipUnless(os.environ.get("MODS_SHOTS"), "screenshots on request")
class Screenshots(BuilderTestCase):
    def shoot(self, panel, name, size):
        from PySide6.QtWidgets import QScrollArea
        holder = QScrollArea()
        holder.setWidgetResizable(True)
        holder.setWidget(panel)
        holder.resize(*size)
        holder.show()
        self.keep = getattr(self, "keep", []) + [holder]
        for _ in range(5):
            APP.processEvents()
        panel.grab().save(os.path.join(os.environ["MODS_SHOTS"], name))

    def test_screenshots(self):
        self.shoot(self.builder(), "builder-brief.png", (1100, 1000))
        panel = self.builder()
        panel.brief.map.setCurrentIndex(panel.brief.map.findData("Ragnarok"))
        panel.brief.wants.setText("Much harder dinos, easy building")
        panel.start_button.click()
        rows = [row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)]
        rows[3].switch.setChecked(True)
        rows[0].set_expanded(True, animate=False)
        self.shoot(panel, "builder.png", (1180, 1100))
        small = self.builder()
        small.start_button.click()
        self.shoot(small, "builder-small.png", (760, 1500))
        compact = mods_builder.BuilderPanel(self.api, use=lambda saved: None, create=lambda name, entries: None,
                                            allowance=self.allowance)
        self.addCleanup(compact.deleteLater)
        compact.start_button.click()
        compact.row_widgets[1].set_expanded(True, animate=False)
        self.shoot(compact, "builder-1000x640.png", (1000, 640))


class SendRobustness(BuilderTestCase):
    def test_a_crash_in_send_still_ends_busy(self):
        """Not only a ModsError: anything that goes wrong in Send ends busy and says so (22 Dec review)."""
        panel = self.builder()
        with mock.patch.object(self.api, "build", side_effect=RuntimeError("odd")):
            panel.start_button.click()
        self.assertFalse(panel.busy)
        self.assertTrue(panel.send("Another try"), "Send works again")


if __name__ == "__main__":
    unittest.main()
