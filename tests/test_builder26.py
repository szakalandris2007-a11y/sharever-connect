"""The Modpack Builder's answer in parts (build26, website dd2b93f), against the local fake of sharever.app.

mods/build's reply has a structured shape, every field optional: summary, points, loadOrder and warningItems
([{kind, title, text, modIds}]), with a reason on each optional pick. The chat shows a short bold summary, short
points and the load order as a numbered list with each mod's small picture; the pack has Core and Optional
with their counts, a numbered Load order that can be dragged, and what to know as compact cards grouped by kind
(amber only for a real risk). An older reply (a text, and warnings as strings) is split into the same parts.
Anything longer than its lines is behind More. Save as list, Use in a world and Create a world carry the mods in
the load order. Everything from the server is plain text, whatever it holds. Nothing real is called."""

import re
import unittest
from unittest import mock

from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QAbstractButton, QDialog, QLabel, QScrollArea

from sharever_connect import mods_ai, mods_api
from sharever_connect.components import stable_gutter
from sharever_connect.mods_api import ModsApi, ModsError, Pack, PackWarning, Pick
from sharever_connect.views import mods_builder, mods_doctor
from sharever_connect.views.mods_parts import ModTile
from tests import layout_fit
from tests.fake_mods_server import LIMITS
from tests.test_mods_builder import APP, BuilderFakeServer, BuilderTestCase
from tests.test_plain_text import offenders

S_PLUS, SPYGLASS, STORAGE, PRIMAL, ETERNAL = "731604991", "1404697612", "1609138312", "839162288", "893735676"
MARKUP = "<b>bold</b> <a href=\"http://evil.example/x\">x</a> <img src=\"http://evil.example/p.png\">"
LONG = ("Dino Storage v2 and other storage mods change the same items, so tames kept in one can be lost when the "
        "other loads first, and a world that already has both needs a backup before either is taken out. ") * 2


def read(doc, text="", pack=None):
    return mods_api.read_answer(doc, text, pack)


def build(doc):
    """What ModsApi.build makes of ``doc`` as mods/build's answer."""
    return ModsApi(lambda path, body, limit: doc).build(mods_api.Conversation(), "a pack", brief={})


def pack_of(core=(), optional=()):
    def picks(ids):
        return tuple(Pick(mod_id, f"Mod {mod_id}", "", None, ()) for mod_id in ids)
    return Pack("P", picks(core), picks(optional))


class Wire(unittest.TestCase):
    """mods/build's answer in parts: one place reads it (mods_api.read_answer)."""

    def test_the_structured_reply_is_read_by_its_names(self):
        answer = read({"summary": "A small start.  Two\nsentences.", "points": ["One.", "Two."],
                       "loadOrder": [STORAGE, S_PLUS, "nope", S_PLUS],
                       "warningItems": [{"kind": "compat", "title": "Clash", "text": "They clash.",
                                         "modIds": [STORAGE, "x", 5]}]})
        self.assertTrue(answer.structured)
        self.assertEqual(answer.summary, "A small start. Two sentences.", "one line, however it was sent")
        self.assertEqual(answer.points, ("One.", "Two."))
        self.assertEqual(answer.load_order, (STORAGE, S_PLUS), "ids only, each once")
        self.assertEqual(answer.warnings, (PackWarning("compatibility", "Clash", "They clash.", (STORAGE,)),))

    def test_every_kind_has_its_group_and_an_unknown_one_is_other(self):
        kinds = ["balance", "nonsense", "outdated", "server", "performance", "compat", "COMPATIBILITY", 7, None]
        answer = read({"summary": "x", "warningItems": [{"kind": kind, "title": f"T{index}", "text": "t"}
                                                        for index, kind in enumerate(kinds)]})
        self.assertEqual([warning.kind for warning in answer.warnings],
                         ["compatibility", "compatibility", "performance", "server", "outdated", "balance",
                          "other", "other", "other"], "grouped in the kinds' order")
        self.assertEqual(mods_api.WARNING_KINDS,
                         ("compatibility", "performance", "server", "outdated", "balance", "other"))

    def test_the_old_warnings_are_only_the_fallback(self):
        both = read({"summary": "x", "warningItems": [{"kind": "server", "title": "Restart", "text": "Once."}],
                     "warnings": ["Restart: Once."]})
        self.assertEqual(both.warnings, (PackWarning("server", "Restart", "Once."),), "never shown twice")
        old = read({"warnings": ["Restart after adding: The world must restart once.", "No title here", 5, None,
                                 "x" * 80 + ": a title too long to be one"]}, "Hello.")
        self.assertEqual(old.warnings[0], PackWarning("other", "Restart after adding",
                                                      "The world must restart once."))
        self.assertEqual(old.warnings[1], PackWarning("other", "", "No title here"))
        self.assertEqual(len(old.warnings), 3)
        self.assertEqual(old.warnings[2].title, "")

    def test_an_older_reply_is_split_from_its_text(self):
        text = ("A first pack is ready.\n• Harder dinos\n- Easy building\n* A third\n\nA closing paragraph\n"
                "that runs on.\nWarning: Primal Fear: much stronger wild dinos\nwarning: plain words\n-5 is no point")
        answer = read({}, text)
        self.assertFalse(answer.structured)
        self.assertEqual(answer.summary, "A first pack is ready.")
        self.assertEqual(answer.points, ("Harder dinos", "Easy building", "A third"))
        self.assertEqual(answer.paragraphs, ("A closing paragraph that runs on.", "-5 is no point"))
        self.assertEqual(answer.warnings, (PackWarning("other", "Primal Fear", "much stronger wild dinos"),
                                           PackWarning("other", "", "plain words")))
        self.assertEqual(answer.load_order, ())
        alone = read({}, "Here is a small start.")
        self.assertEqual((alone.summary, alone.blocks), ("", (("text", "Here is a small start."),)))
        long_first = read({}, "x" * 400 + "\n\nSecond.")
        self.assertEqual(long_first.summary, "", "a long first paragraph is a paragraph, never a bold wall")

    def test_the_summary_alone_is_an_answer_and_joins_the_history(self):
        conversation = mods_api.Conversation()
        api = ModsApi(lambda path, body, limit: {"summary": "A start.", "points": ["One."]})
        reply = api.build(conversation, "a pack", brief={})
        self.assertEqual(reply.reply, "A start.\n- One.")
        self.assertEqual(conversation.history[-1], {"role": "assistant", "text": "A start.\n- One."})
        for dropped in ({"summary": 5}, {"summary": "  "}, {"points": ["x"]}, {"summary": None, "reply": None}):
            with self.subTest(dropped=dropped), self.assertRaises(ModsError) as caught:
                build(dropped)
            self.assertEqual(caught.exception.code, "bad_answer")

    def test_wrong_types_are_left_out_never_a_crash(self):
        odd = [5, None, True, 1.5, "text", [], {}, [5, None, [], {}], {"a": 1}, [[S_PLUS]], [{"kind": []}],
               [{"title": 7, "text": ["x"], "modIds": "731604991"}], [{"modIds": {"a": 1}}]]
        for value in odd:
            for field in ("summary", "points", "loadOrder", "warningItems", "warnings"):
                with self.subTest(field=field, value=value):
                    answer = read({field: value}, "Hello.")
                    self.assertIsInstance(answer.summary, str)
                    for kind, words in answer.blocks:
                        self.assertIsInstance(words, str)
                    for warning in answer.warnings:
                        self.assertIsInstance(warning.title, str)
                        self.assertIsInstance(warning.text, str)
                        self.assertTrue(all(re.fullmatch(r"\d{5,12}", mod_id) for mod_id in warning.mods))
                    self.assertTrue(all(re.fullmatch(r"\d{5,12}", mod_id) for mod_id in answer.load_order))
                    reply = build({"reply": "Hello.", field: value})
                    self.assertEqual(reply.reply, "Hello.")
        self.assertEqual(read({"summary": ["x"], "points": "one"}, "Hello.").blocks, (("text", "Hello."),))

    def test_every_length_is_capped(self):
        huge = "word " * 200_000
        answer = read({"summary": huge, "points": [huge] * 5000, "loadOrder": [str(10_000 + n) for n in range(5000)],
                       "warningItems": [{"kind": "k" * 100_000, "title": huge, "text": huge,
                                         "modIds": [str(10_000 + n) for n in range(5000)]}] * 500
                       + [{"kind": "server", "title": f"T{n}", "text": huge} for n in range(500)]})
        self.assertLessEqual(len(answer.summary), mods_api.SUMMARY_MAX)
        self.assertEqual(len(answer.points), mods_api.POINTS_MAX)
        self.assertTrue(all(len(words) <= mods_api.POINT_MAX for words in answer.points))
        self.assertEqual(len(answer.load_order), mods_api.ORDER_MAX)
        self.assertLessEqual(len(answer.warnings), mods_api.WARNINGS_MAX)
        for warning in answer.warnings:
            self.assertLessEqual(len(warning.title), mods_api.WARNING_TITLE_MAX)
            self.assertLessEqual(len(warning.text), mods_api.WARNING_TEXT_MAX)
            self.assertLessEqual(len(warning.mods), mods_api.WARNING_MODS_MAX)
        self.assertEqual((mods_api.POINTS_MAX, mods_api.WARNING_TITLE_MAX, mods_api.WARNING_TEXT_MAX), (6, 60, 240))
        old = read({"warnings": [huge] * 5000}, "- point\n" * 5000 + huge)
        self.assertLessEqual(len(old.blocks), mods_api.BLOCKS_MAX)
        self.assertTrue(all(len(words) <= mods_api.BLOCK_MAX for _kind, words in old.blocks))
        self.assertLessEqual(len(old.warnings), mods_api.WARNINGS_MAX)

    def test_markup_stays_text_and_hidden_characters_and_other_links_go(self):
        source = {"title": "Workshop page", "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=" + S_PLUS,
                  "tier": 1, "quote": ""}
        pack = Pack("P", (Pick.read({"id": S_PLUS, "title": "S+", "reason": "", "sources": [source]}),), ())
        answer = read({"summary": MARKUP + " \u202eevil\u200b\x07 https://evil.example/now",
                       "points": [f"See {source['url']} and https://evil.example/x"],
                       "warningItems": [{"kind": "<b>server</b>", "title": "<i>T</i>", "text": MARKUP}]}, "", pack)
        self.assertIn("<b>bold</b>", answer.summary, "as its own characters")
        for hidden in ("\u202e", "\u200b", "\x07", "https://evil.example/now"):
            self.assertNotIn(hidden, answer.summary)
        self.assertEqual(answer.points, (f"See {source['url']} and",), "only a source's own address stays")
        self.assertEqual(answer.warnings[0].kind, "other")
        self.assertEqual(answer.warnings[0].title, "<i>T</i>")

    def test_the_fake_server_sends_the_same_shape(self):
        from tests.fake_mods_server import FakeModsServer
        server = FakeModsServer()
        server.build_structured = True
        doc = server.post("mods/build", {"gameId": "ark_se", "conversationId": "c", "brief": {}, "currentPack": [],
                                         "history": [], "message": "a pack", "research": False})
        self.assertEqual({"summary", "points", "loadOrder", "warningItems", "warnings", "reply", "pack"} - set(doc),
                         set())
        self.assertLessEqual(len(doc["points"]), 6)
        for item in doc["warningItems"]:
            self.assertEqual(set(item), {"kind", "title", "text", "modIds"})
            self.assertIn(item["kind"], ("compat", "performance", "server", "outdated", "balance"))
            self.assertLessEqual(len(item["title"]), 60)
            self.assertLessEqual(len(item["text"]), 240)
        ids = {pick["id"] for part in ("core", "optional") for pick in doc["pack"][part]}
        self.assertEqual(set(doc["loadOrder"]), ids, "every core and optional id")
        self.assertEqual(doc["reply"].split("\n")[0], doc["summary"])
        self.assertTrue(all(line.startswith("• ") for line in doc["reply"].split("\n")[1:]))
        self.assertTrue(all(pick["reason"] for pick in doc["pack"]["optional"]))


class Order(unittest.TestCase):
    """Where each pick stands in the load order (mods_ai.load_order), and a drag's drop (mods_ai.moved)."""

    def test_the_servers_order_is_kept_and_other_ids_are_dropped(self):
        pack = pack_of(("10001", "10002"), ("10003",))
        self.assertEqual(mods_ai.load_order(pack, ("10003", "99999", "10002", "10001", "10003")),
                         ("10003", "10002", "10001"))

    def test_a_pick_the_order_leaves_out_is_never_just_at_the_end(self):
        pack = pack_of(("10001", "10002"), ("10003", "10004", "10005"))
        self.assertEqual(mods_ai.load_order(pack), ("10001", "10002", "10003", "10004", "10005"),
                         "no order from the server: core, then optional, as the pack has them")
        self.assertEqual(mods_ai.load_order(pack, ("10001", "10005", "10002")),
                         ("10001", "10005", "10002", "10003", "10004"), "after the core picks")
        self.assertEqual(mods_ai.load_order(pack, ("10002", "10005"), {"10004": ("10001",)}),
                         ("10002", "10001", "10004", "10003", "10005"),
                         "a core pick after the core placed, an optional one right after the mod it needs")
        self.assertEqual(mods_ai.load_order(pack, ("10001", "10002", "10005"), {"10003": ("10001",),
                                                                                "10004": ("10001", "10005")}),
                         ("10001", "10003", "10002", "10005", "10004"), "after the last of the mods it needs")
        self.assertEqual(mods_ai.load_order(None), ())

    def test_a_drop_moves_one_mod_among_the_ones_shown(self):
        order = ("a", "off", "b", "c")
        shown = ["a", "b", "c"]
        self.assertEqual(mods_ai.moved(order, shown, "c", 0), ("c", "a", "off", "b"))
        self.assertEqual(mods_ai.moved(order, shown, "a", 3), ("off", "b", "c", "a"))
        self.assertEqual(mods_ai.moved(order, shown, "a", 2), ("off", "b", "a", "c"))
        for same in (0, 1):
            self.assertEqual(tuple(item for item in mods_ai.moved(order, shown, "a", same) if item != "off"),
                             ("a", "b", "c"))
        entries = [mods_api.ModEntry(mod_id, mod_id) for mod_id in ("b", "x", "a")]
        self.assertEqual([entry.id for entry in mods_ai.in_order(entries, ("a", "b"))], ["a", "b", "x"])

    def test_a_lead_ends_at_a_sentence_or_a_word(self):
        self.assertEqual(mods_ai.lead_of("Short.", 60), ("Short.", ""))
        self.assertEqual(mods_ai.lead_of("One sentence that is long enough. And a second one after it.", 40),
                         ("One sentence that is long enough.", "And a second one after it."))
        lead, rest = mods_ai.lead_of("A very long sentence without any stop that goes on and on for a while", 40)
        self.assertTrue(lead.endswith("…") and rest.startswith("…"))
        self.assertLessEqual(len(lead), 41)
        self.assertEqual((lead[:-1] + " " + rest[1:]).split(),
                         "A very long sentence without any stop that goes on and on for a while".split())
        lead, rest = mods_ai.lead_of("W" * 500, 40)
        self.assertLessEqual(len(lead), 41)


class StructuredServer(BuilderFakeServer):
    """The fake's structured answer (FakeModsServer.structured_build), changed by ``change`` for one test."""

    build_structured = True
    change = None

    def do_mods_build(self, body):
        if not self.build_structured:
            return super().do_mods_build(body)
        refusal = self.start_build(body)
        if refusal:
            return refusal
        core = [{"id": S_PLUS, "title": "Structures Plus (S+)", "reason": "Better building.", "sizeBytes": 1000,
                 "sources": []}]
        doc = self.structured_build(core)
        doc["left"] = LIMITS["build"] - self.used["build"]
        if callable(self.change):
            self.change(doc)
        return doc


class Case(BuilderTestCase):
    def setUp(self):
        super().setUp()
        self.server = StructuredServer()
        self.api = ModsApi(self.server.post)

    def started(self, change=None, **extra):
        self.server.change = change
        panel = mods_builder.BuilderPanel(self.api, lambda t, b="": self.toasts.append((t, b)),
                                          allowance=self.allowance, **extra)
        panel.resize(1180, 900)
        self.addCleanup(panel.deleteLater)
        panel.start_button.click()
        self.assertIsNotNone(panel.pack)
        return panel

    def shown(self, panel, width, height=900):
        holder = QScrollArea()
        holder.setWidgetResizable(True)
        holder.setWidget(panel)
        stable_gutter(holder)
        holder.resize(width, height)
        holder.show()
        self.addCleanup(holder.deleteLater)
        self.settle()
        return holder

    @staticmethod
    def settle():
        for _ in range(6):
            APP.processEvents()

    @staticmethod
    def answer(panel):
        return panel.findChildren(mods_builder.AnswerBubble)[-1]

    @staticmethod
    def picks(panel):
        return {row.pick.id: row for row in panel.row_widgets if isinstance(row, mods_builder.PickRow)}

    def saves(self):
        return [body for path, body in self.server.calls if path == "modlists/save"]


class AnswerInParts(Case):
    def test_a_bold_summary_then_points_then_the_numbered_order_with_pictures(self):
        panel = self.started()
        bubble = self.answer(panel)
        self.assertEqual(bubble.summary.text(), "A small, safe start: 1 core mod and 2 optional ones.")
        self.assertEqual(bubble.summary.lead.property("role"), "row-title", "bold")
        self.assertIs(bubble.words, bubble.summary.lead)
        self.assertEqual([point.text() for point in bubble.points],
                         ["Building is easier with Structures Plus.", "Both optional mods are light.",
                          "Nothing here changes creatures."])
        self.assertTrue(all(point.dot.text() == "•" for point in bubble.points))
        self.assertEqual(bubble.texts, [], "no wall of text beside them")
        self.assertEqual(bubble.order_title.text(), "LOAD ORDER · 3")
        self.assertEqual([(line.number.text(), line.name.text()) for line in bubble.order_lines],
                         [("1.", "Dino Storage v2"), ("2.", "Structures Plus (S+)"), ("3.", "Awesome Spyglass!")])
        for line in bubble.order_lines:
            self.assertIsInstance(line.tile, ModTile)
            self.assertEqual((line.tile.mod_id, line.tile.side), (line.mod_id, 24), "its small picture")
        column = bubble.layout()
        places = [column.indexOf(part) for part in (bubble.summary, *bubble.points, *bubble.order_lines)]
        self.assertEqual(places, sorted(places), "summary, points, then the order")
        self.assertTrue(all(place >= 0 for place in places))

    def test_the_orders_pictures_are_asked_for_like_the_picks(self):
        from PySide6.QtGui import QPixmap
        pictures, asked = mock.MagicMock(), []
        pictures.cached.return_value = None
        pictures.want_ids.side_effect = lambda owner, ids, side, ratio, done, previews=None: \
            asked.append((list(ids), side, done)) or True
        panel = self.started(pictures=pictures)
        by_side = {side: (ids, done) for ids, side, done in asked}
        self.assertEqual(by_side[24][0], [STORAGE, S_PLUS, SPYGLASS])
        by_side[24][1](STORAGE, QPixmap(24, 24))
        lines = {line.mod_id: line for line in self.answer(panel).order_lines}
        self.assertTrue(lines[STORAGE].tile.has_picture)
        self.assertFalse(lines[S_PLUS].tile.has_picture)

    def test_a_long_order_shows_its_start_and_more_opens_the_rest(self):
        ids = [str(20_000 + n) for n in range(9)]

        def many(doc):
            doc["pack"]["core"] = [{"id": mod_id, "title": f"Mod {n}", "reason": "", "sources": []}
                                   for n, mod_id in enumerate(ids)]
            doc["pack"]["optional"] = []
            doc["loadOrder"] = list(reversed(ids)) + ["99999999"]
        panel = self.started(many)
        self.shown(panel, 1180)
        bubble = self.answer(panel)
        self.assertEqual(len(bubble.order_lines), 9, "an id that isn't in the pack is no line")
        self.assertEqual(bubble.order_lines[0].name.text(), "Mod 8")
        seen = [line for line in bubble.order_lines if line.isVisibleTo(panel)]
        self.assertEqual(len(seen), mods_builder.ORDER_SHOWN)
        self.assertEqual(bubble.order_more.text(), "More")
        self.assertEqual(bubble.order_more.focusPolicy(), Qt.FocusPolicy.NoFocus)
        bubble.order_more.click()
        mods_builder.Reveal.of(bubble.order_rest).finish()
        self.assertTrue(all(line.isVisibleTo(panel) for line in bubble.order_lines))
        self.assertEqual(bubble.order_more.text(), "Less")
        self.assertEqual(panel.order_box.names(), [f"Mod {n}" for n in range(8, -1, -1)], "the pack has it all")

    def test_questions_stay_under_the_answer(self):
        def ask(doc):
            doc["questions"] = ["Is there a mod that has to be in?"]
        bubble = self.answer(self.started(ask))
        self.assertEqual([line.text() for line in bubble.questions], ["Is there a mod that has to be in?"])

    def test_an_older_reply_shows_paragraphs_points_and_other_cards(self):
        self.server.build_structured = False
        old = self.server.do_mods_build

        def older(body):
            doc = old(body)
            if isinstance(doc, dict):
                doc["reply"] = ("A first pack is ready.\n\nIt keeps Primal Fear at its heart and adds what it "
                                "needs.\n• Harder dinos\n- Easy building\nWarning: Bosses: they need a full tribe")
                doc["warnings"] = ["Primal Fear makes wild dinos much stronger. Hard for new players."]
            return doc
        self.server.do_mods_build = older
        panel = self.started()
        bubble = self.answer(panel)
        self.assertEqual(bubble.summary.text(), "A first pack is ready.")
        self.assertEqual([part.text() for part in bubble.texts],
                         ["It keeps Primal Fear at its heart and adds what it needs."])
        self.assertEqual([point.text() for point in bubble.points], ["Harder dinos", "Easy building"])
        self.assertEqual(bubble.order_lines, [], "no order unless the server sent one")
        self.assertEqual([line.text() for line in bubble.questions], ["Is there a mod that has to be in?"])
        cards = panel.warning_cards
        self.assertEqual([(card.kind.words, card.warning.title) for card in cards],
                         [("Other", ""), ("Other", "Bosses")])
        self.assertEqual(cards[0].text.text(), "Primal Fear makes wild dinos much stronger. Hard for new players.")
        self.assertEqual(cards[1].text.text(), "they need a full tribe")
        self.assertTrue(all(not card.risk and card.property("tone") == "tip" for card in cards),
                        "an old warning is neutral, never a wall of yellow")
        self.assertFalse(any(label.text().startswith("Warning:") for label in panel.findChildren(QLabel)))
        self.assertEqual(panel.order_box.names(), ["Primal Fear", "ARK Eternal", "Structures Plus (S+)"],
                         "the pack's own order")

    def test_the_retry_and_the_not_researched_note_are_kept(self):
        panel = self.started()
        self.assertFalse(panel.pack_note.isHidden())
        self.assertEqual(panel.pack_note.text(), "Not researched")
        before = len(panel.findChildren(mods_builder.Bubble))
        self.server.fail["mods/build"] = (500, {"error": "server_error"})
        panel.input.setText("Add more dinos")
        panel.send_button.click()
        self.assertFalse(panel.failed_row.isHidden())
        self.assertEqual(panel.failed_line.text(), "The Builder couldn’t answer. Try again.")
        self.assertEqual(len(panel.findChildren(mods_builder.Bubble)), before + 1, "the chat is kept")
        panel.retry_button.click()
        self.assertTrue(panel.failed_row.isHidden())
        self.assertEqual(len(panel.findChildren(mods_builder.AnswerBubble)), 2)


class PackColumn(Case):
    def test_core_and_optional_have_their_counts(self):
        panel = self.started()
        core, optional = panel.sections["Core"], panel.sections["Optional"]
        self.assertEqual((core.title.text(), core.count.text(), core.note.text()), ("CORE", "1", "Always in"))
        self.assertEqual((optional.title.text(), optional.count.text(), optional.note.text()),
                         ("OPTIONAL", "2", "0 of 2 on"))
        self.assertEqual((core.text(), optional.text()), ("Core · 1", "Optional · 2"))
        self.assertEqual([type(widget).__name__ for widget in panel.row_widgets],
                         ["SectionHead", "PickRow", "SectionHead", "PickRow", "PickRow"])
        self.picks(panel)[SPYGLASS].switch.setChecked(True)
        self.assertEqual(optional.note.text(), "1 of 2 on")
        self.assertEqual(panel.pack_line.text(), "2 mods · 48 MB")

    def test_each_optional_mod_has_its_reason_on_one_line_and_the_switches_stand_in_one_column(self):
        def reasons(doc):
            doc["pack"]["optional"][0]["reason"] = LONG
        for width in (1024, 2560):
            with self.subTest(width=width):
                panel = self.started(reasons)
                self.shown(panel, width)
                rows = self.picks(panel)
                spy, storage = rows[SPYGLASS], rows[STORAGE]
                self.assertEqual(storage.reason.text(), "Keeps tames safe and the server light.")
                self.assertTrue(storage.reason.more.isHidden(), "it fits: nothing to open")
                for row in (spy, storage):
                    line = row.reason.lead
                    self.assertLessEqual(line.heightForWidth(line.width()), line.fontMetrics().lineSpacing() + 4,
                                         "one line")
                self.assertTrue(spy.reason.lead.text().endswith("…"))
                self.assertFalse(spy.reason.more.isHidden())
                self.assertIsNone(rows[S_PLUS].switch, "a core mod is always in")
                edges = {row.switch.mapTo(panel, row.switch.rect().topRight()).x() for row in (spy, storage)}
                self.assertEqual(len(edges), 1, "the switches stand in one column")
                sizes = {row.size.mapTo(panel, row.size.rect().topRight()).x() for row in (spy, storage)}
                self.assertEqual(len(sizes), 1, "and the sizes end at one edge")
                panel.parentWidget().parentWidget().hide()

    def test_more_folds_the_rest_of_a_reason_open(self):
        def reasons(doc):
            doc["pack"]["optional"][0]["reason"] = LONG
        panel = self.started(reasons)
        self.shown(panel, 1180)
        reason = self.picks(panel)[SPYGLASS].reason
        self.assertEqual(reason.more.text(), "More")
        self.assertEqual(reason.more.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertTrue(reason.rest.isHidden())
        reason.more.click()
        self.assertTrue(reason.rest.isVisibleTo(panel))
        mods_builder.Reveal.of(reason.rest).finish()
        self.assertEqual(reason.more.text(), "Less")
        whole = reason.lead.text().rstrip("…") + " " + reason.rest.text().lstrip("…")
        self.assertEqual(whole.split(), LONG.split(), "the lead and the rest are the whole reason, nothing twice")
        reason.more.click()
        mods_builder.Reveal.of(reason.rest).finish()
        self.assertTrue(reason.rest.isHidden())
        self.assertEqual(reason.more.text(), "More")


class Cards(Case):
    def test_the_cards_are_grouped_by_kind_each_with_its_word_title_text_and_chips(self):
        def mixed(doc):
            doc["warningItems"] = list(reversed(doc["warningItems"])) + [
                {"kind": "mystery", "title": "Sizes are Steam's", "text": "A size may differ.", "modIds": []},
                {"kind": "compat", "title": "A second clash", "text": "Another pair.", "modIds": [S_PLUS, STORAGE]}]
        panel = self.started(mixed)
        cards = panel.warning_cards
        self.assertEqual([card.kind.words for card in cards],
                         ["Compatibility", "Compatibility", "Performance", "Server", "Outdated", "Balance", "Other"])
        self.assertEqual(panel.warnings.count(), len(cards))
        first = cards[0]
        self.assertEqual(first.title.text(), "Two storage mods clash")
        self.assertEqual(first.title.objectName(), "noteTitle", "bold")
        self.assertEqual(first.text.text(),
                         "Dino Storage v2 and other storage mods change the same items. Use one of them.")
        self.assertEqual([chip.text() for chip in first.chips], ["Dino Storage v2"])
        self.assertEqual([chip.text() for chip in cards[1].chips], ["Structures Plus (S+)", "Dino Storage v2"])
        self.assertEqual(cards[3].chips, [], "no mods named: no chips")
        for card in cards:
            self.assertIsInstance(card.kind, mods_doctor.Chip, "an icon with its word")
            self.assertFalse(card.kind.findChild(QLabel).pixmap().isNull())
            self.assertTrue(card.kind.words)

    def test_amber_is_only_for_real_risks(self):
        panel = self.started()
        tones = {card.kind.words: (card.property("tone"), card.kind.property("tone")) for card in panel.warning_cards}
        self.assertEqual(tones, {"Compatibility": ("risk", "warning"), "Server": ("risk", "warning"),
                                 "Outdated": ("risk", "warning"), "Performance": ("tip", "neutral"),
                                 "Balance": ("tip", "neutral")})
        amber = [label for label in panel.pack_card.findChildren(QLabel) if label.property("role") == "warning-small"]
        self.assertEqual(amber, [], "no run of yellow paragraphs")
        self.assertEqual(mods_builder.WARNING_LOOK["other"][2], False)

    def test_a_cards_text_is_one_line_with_more_for_the_rest(self):
        def long(doc):
            doc["warningItems"][0]["text"] = LONG[:240]
        for width in (1024, 2560):
            with self.subTest(width=width):
                panel = self.started(long)
                self.shown(panel, width)
                card, short = panel.warning_cards[0], panel.warning_cards[2]
                line = card.text.lead
                self.assertLessEqual(line.heightForWidth(line.width()), line.fontMetrics().lineSpacing() + 4,
                                     "one line")
                self.assertFalse(card.text.more.isHidden())
                self.assertEqual(card.text.more.text(), "More")
                self.assertTrue(short.text.more.isHidden(), "a text that fits has no More")
                self.assertEqual(short.text.lead.text(), "The world must restart once.")
                before = card.height()
                card.text.more.click()
                mods_builder.Reveal.of(card.text.rest).finish()
                self.settle()
                self.assertTrue(card.text.rest.isVisibleTo(panel))
                self.assertGreater(card.height(), before)
                whole = line.text().rstrip("…") + " " + card.text.rest.text().lstrip("…")
                self.assertEqual(whole.split(), LONG[:240].split())
                panel.parentWidget().parentWidget().hide()

    def test_a_chip_names_only_a_mod_of_the_pack_and_many_end_in_a_count(self):
        ids = [str(30_000 + n) for n in range(9)]

        def many(doc):
            doc["pack"]["core"] = [{"id": mod_id, "title": "A mod with a very long name indeed " + mod_id,
                                    "reason": "", "sources": []} for mod_id in ids]
            doc["warningItems"] = [{"kind": "server", "title": "All of them", "text": "x",
                                    "modIds": ids + ["4444444444"]}]
        panel = self.started(many)
        card, = panel.warning_cards
        self.assertEqual(len(card.chips), mods_builder.CHIPS_SHOWN)
        self.assertTrue(all(len(chip.text()) <= mods_builder.CHIP_NAME for chip in card.chips))
        tags = [label.text() for label in card.findChildren(QLabel) if label.property("role") == "tag"]
        self.assertEqual(tags[-1], "+3 more")
        self.assertFalse(any("4444444444" in text for text in tags), "a mod that isn't in the pack")


class Brevity(Case):
    def test_the_summary_is_two_lines_and_a_point_one_with_more_for_the_rest(self):
        def wordy(doc):
            doc["summary"] = LONG[:300]
            doc["points"] = [LONG[:240], "Both optional mods are light."]
        for width in (1024, 2560):
            with self.subTest(width=width):
                panel = self.started(wordy)
                self.shown(panel, width)
                bubble = self.answer(panel)
                summary, long_point, short_point = bubble.summary, *bubble.points
                spacing = summary.lead.fontMetrics().lineSpacing()
                self.assertLessEqual(summary.lead.heightForWidth(summary.lead.width()), 2 * spacing + 4,
                                     "at most two lines")
                self.assertFalse(summary.more.isHidden())
                self.assertTrue(summary.lead.text().endswith("…"))
                line = long_point.lead
                self.assertLessEqual(line.heightForWidth(line.width()), line.fontMetrics().lineSpacing() + 4,
                                     "one line")
                self.assertTrue(line.text().endswith("…"))
                self.assertFalse(long_point.more.isHidden())
                self.assertTrue(short_point.more.isHidden())
                self.assertEqual(short_point.lead.text(), "Both optional mods are light.")
                summary.more.click()
                mods_builder.Reveal.of(summary.rest).finish()
                self.assertTrue(summary.rest.isVisibleTo(panel))
                self.assertEqual((summary.lead.text().rstrip("…") + " " + summary.rest.text().lstrip("…")).split(),
                                 LONG[:300].split(), "nothing is lost, nothing is said twice")
                panel.parentWidget().parentWidget().hide()

    def test_what_fits_follows_the_width(self):
        def wordy(doc):
            doc["points"] = ["Building is easier with Structures Plus, which adds snapping, pipes and machines."]
        panel = self.started(wordy)
        holder = self.shown(panel, 1024)
        point = self.answer(panel).points[0]
        narrow = len(point.lead.text())
        self.assertFalse(point.more.isHidden())
        holder.resize(2560, 900)
        self.settle()
        self.assertTrue(point.more.isHidden(), "with room for all of it there is nothing to open")
        self.assertGreater(len(point.lead.text()), narrow)
        self.assertEqual(point.lead.text(), point.text())


class LoadOrder(Case):
    def test_the_pack_shows_the_order_numbered_as_the_server_set_it(self):
        panel = self.started()
        box = panel.order_box
        self.assertFalse(box.isHidden())
        self.assertEqual((box.head.title.text(), box.head.count.text()), ("LOAD ORDER", "1"))
        self.assertEqual(box.names(), ["Structures Plus (S+)"])
        rows = self.picks(panel)
        rows[SPYGLASS].switch.setChecked(True)
        self.assertEqual(box.names(), ["Structures Plus (S+)", "Awesome Spyglass!"])
        rows[STORAGE].switch.setChecked(True)
        self.assertEqual(box.names(), ["Dino Storage v2", "Structures Plus (S+)", "Awesome Spyglass!"],
                         "switched on, it stands where the server's order has it: never just at the end")
        self.assertEqual([box.rows[mod_id].place.text() for mod_id in box.ids], ["1.", "2.", "3."])
        self.assertEqual(box.head.note.text(), "Drag to reorder. Saved in this order.")
        self.assertNotIn("mods/lookup", [path for path, _ in self.server.calls], "the order said it all")
        rows[STORAGE].switch.setChecked(False)
        self.assertEqual(box.names(), ["Structures Plus (S+)", "Awesome Spyglass!"])

    def needs_pack(self, doc):
        """No order from the server: Primal Fear (optional) needs ARK Eternal (core, first)."""
        def one(mod_id, title):
            return {"id": mod_id, "title": title, "reason": "", "sources": []}
        doc["pack"]["core"] = [one(ETERNAL, "ARK Eternal"), one(S_PLUS, "Structures Plus (S+)")]
        doc["pack"]["optional"] = [one(SPYGLASS, "Awesome Spyglass!"), one(PRIMAL, "Primal Fear")]
        del doc["loadOrder"]

    def test_without_the_servers_place_it_goes_after_the_mods_it_needs_else_after_core(self):
        panel = self.started(self.needs_pack)
        rows = self.picks(panel)
        rows[SPYGLASS].switch.setChecked(True)
        self.assertEqual(panel.order_box.names(), ["ARK Eternal", "Structures Plus (S+)", "Awesome Spyglass!"],
                         "it needs nothing: right after the core mods")
        lookups = [body for path, body in self.server.calls if path == "mods/lookup"]
        self.assertEqual(len(lookups), 1, "what the picks need is asked once (free, no AI)")
        rows[PRIMAL].switch.setChecked(True)
        self.assertEqual(panel.order_box.names(),
                         ["ARK Eternal", "Primal Fear", "Structures Plus (S+)", "Awesome Spyglass!"],
                         "right after the mod it needs")
        self.assertEqual(len([path for path, _ in self.server.calls if path == "mods/lookup"]), 1)
        self.assertEqual(len([path for path, _ in self.server.calls if path == "mods/build"]), 1, "no AI call")

    def test_save_as_list_carries_the_order(self):
        panel = self.started()
        for row in self.picks(panel).values():
            if row.switch is not None:
                row.switch.setChecked(True)
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.save_button.click()
        self.assertEqual([mod["id"] for mod in self.saves()[-1]["mods"]], [STORAGE, S_PLUS, SPYGLASS])

    def test_use_in_a_world_carries_the_order(self):
        used = []
        panel = self.started(use=used.append)
        self.picks(panel)[STORAGE].switch.setChecked(True)
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.use_button.click()
        saved, = used
        self.assertEqual([entry.id for entry in saved.mods], [STORAGE, S_PLUS])

    def test_create_a_world_carries_the_order(self):
        made = []
        panel = self.started(create=lambda name, entries: made.append(entries))
        for row in self.picks(panel).values():
            if row.switch is not None:
                row.switch.setChecked(True)
        panel.create_button.click()
        entries, = made
        self.assertEqual([entry.id for entry in entries], [STORAGE, S_PLUS, SPYGLASS])

    def test_the_next_message_sends_the_pack_in_its_order(self):
        panel = self.started()
        self.picks(panel)[STORAGE].switch.setChecked(True)
        panel.input.setText("Fewer mods")
        panel.send_button.click()
        self.assertEqual([mod["id"] for mod in self.builds()[-1]["currentPack"]], [STORAGE, S_PLUS])

    def drag(self, panel, mod_id, to_row, below=False):
        box = panel.order_box
        row, target = box.rows[mod_id], box.rows[to_row]
        start = QPointF(row.handle.mapToGlobal(row.handle.rect().center()))
        edge = target.rect().bottomLeft() if below else target.rect().topLeft()
        end = QPointF(target.mapToGlobal(edge)) + QPointF(4, 3 if below else -3)
        box.dragged("start", row, start)
        box.dragged("move", row, end)
        line_shown = not box.drop_line.isHidden()
        box.dragged("drop", row, end)
        return line_shown

    def test_a_drag_moves_a_mod_and_every_action_carries_it(self):
        used, made = [], []
        panel = self.started(use=used.append, create=lambda name, entries: made.append(entries))
        for row in self.picks(panel).values():
            if row.switch is not None:
                row.switch.setChecked(True)
        self.shown(panel, 1180)
        box = panel.order_box
        self.assertEqual(list(box.ids), [STORAGE, S_PLUS, SPYGLASS])
        row = box.rows[SPYGLASS]
        self.assertFalse(row.handle.isHidden())
        self.assertEqual(row.handle.accessibleName(), "Drag to move Awesome Spyglass!")
        self.assertEqual(row.handle.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertTrue(self.drag(panel, SPYGLASS, STORAGE), "a line shows where it lands")
        self.assertTrue(box.drop_line.isHidden())
        self.assertEqual(list(box.ids), [SPYGLASS, STORAGE, S_PLUS])
        self.assertEqual([box.rows[mod_id].place.text() for mod_id in box.ids], ["1.", "2.", "3."])
        self.assertEqual([entry.id for entry in panel.entries()], [SPYGLASS, STORAGE, S_PLUS])
        self.settle()
        self.drag(panel, SPYGLASS, S_PLUS, below=True)
        self.assertEqual(list(box.ids), [STORAGE, S_PLUS, SPYGLASS], "and to the end")
        self.settle()
        self.drag(panel, S_PLUS, STORAGE)
        want = [S_PLUS, STORAGE, SPYGLASS]
        self.assertEqual(list(box.ids), want)
        panel.create_button.click()
        self.assertEqual([entry.id for entry in made[-1]], want)
        with mock.patch.object(mods_builder.SaveDialog, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.use_button.click()
        self.assertEqual([mod["id"] for mod in self.saves()[-1]["mods"]], want)
        self.assertEqual([entry.id for entry in used[-1].mods], want)

    def test_a_dragged_order_outlives_switching_a_mod_off_and_on(self):
        panel = self.started()
        rows = self.picks(panel)
        rows[SPYGLASS].switch.setChecked(True)
        self.assertTrue(panel.move_mod(SPYGLASS, 0))
        self.assertFalse(panel.move_mod(SPYGLASS, 0), "dropped where it stood: nothing moves")
        self.assertEqual([entry.id for entry in panel.entries()], [SPYGLASS, S_PLUS])
        rows[STORAGE].switch.setChecked(True)
        self.assertEqual([entry.id for entry in panel.entries()], [STORAGE, SPYGLASS, S_PLUS],
                         "the other mod takes its own place; the dragged one stays before the one it was put before")
        rows[SPYGLASS].switch.setChecked(False)
        rows[SPYGLASS].switch.setChecked(True)
        self.assertEqual([entry.id for entry in panel.entries()], [STORAGE, SPYGLASS, S_PLUS])

    def test_a_new_answer_sets_the_order_again_and_start_over_forgets_it(self):
        panel = self.started()
        self.picks(panel)[STORAGE].switch.setChecked(True)
        panel.move_mod(STORAGE, 2)
        self.assertEqual([entry.id for entry in panel.entries()], [S_PLUS, STORAGE])
        panel.input.setText("Fewer mods")
        panel.send_button.click()
        self.assertEqual([entry.id for entry in panel.entries()], [STORAGE, S_PLUS], "the Builder's order")
        panel.start_over()
        self.assertEqual((panel.order, panel.order_box.ids), ((), ()))
        self.assertTrue(panel.order_box.isHidden())


class Hostile(Case):
    def hostile(self, doc):
        doc["summary"] = MARKUP
        doc["points"] = [MARKUP, "<h1>big</h1>", 5, None]
        doc["reply"] = MARKUP
        doc["questions"] = [MARKUP]
        doc["warningItems"] = [{"kind": MARKUP, "title": MARKUP, "text": MARKUP, "modIds": [S_PLUS]}]
        doc["pack"]["name"] = MARKUP
        for pick in doc["pack"]["core"] + doc["pack"]["optional"]:
            pick["title"], pick["reason"] = MARKUP, MARKUP

    def test_markup_from_the_server_shows_as_its_own_characters(self):
        panel = self.started(self.hostile)
        for row in self.picks(panel).values():
            if row.switch is not None:
                row.switch.setChecked(True)
        self.shown(panel, 1180)
        self.assertEqual(offenders(panel), [])
        labels = panel.findChildren(QLabel)
        with_markup = [label for label in labels if "<b>" in label.text() or "<h1>" in label.text()]
        self.assertGreaterEqual(len(with_markup), 8, "the data did reach the screen")
        for label in labels:
            if label.text():
                self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText, label.text()[:60])
            self.assertFalse(label.openExternalLinks())
        bubble = self.answer(panel)
        self.assertIn("<b>bold</b>", bubble.summary.text())
        self.assertEqual(panel.warning_cards[0].kind.words, "Other")
        self.assertIn("<b>bold</b>", panel.warning_cards[0].title.text())

    def test_huge_and_wrong_answers_never_break_the_screen(self):
        huge = "A" * 2000 + " " + "word " * 600   # the whole answer stays under the 1 MB a reply may be

        def big(doc):
            doc["summary"] = huge
            doc["points"] = [huge] * 60
            doc["loadOrder"] = [S_PLUS] * 5000 + ["x", 5, None]
            doc["warningItems"] = [{"kind": "server", "title": huge + str(n), "text": huge,
                                    "modIds": [S_PLUS] * 500} for n in range(40)]
            for pick in doc["pack"]["optional"]:
                pick["reason"] = huge
        panel = self.started(big)
        self.shown(panel, 1024)
        bubble = self.answer(panel)
        self.assertLessEqual(len(bubble.points), mods_api.POINTS_MAX)
        self.assertLessEqual(len(panel.warning_cards), mods_api.WARNINGS_MAX)
        self.assertLessEqual(len(bubble.summary.text()), mods_api.SUMMARY_MAX)
        self.assertLessEqual(panel.width(), 1024, "no text makes the page wider than its window")
        self.assertEqual(layout_fit.problems(panel), [])

        for wrong in ({"summary": 5, "points": "x", "loadOrder": {"a": 1}, "warningItems": "x", "warnings": 7},
                      {"summary": [], "points": [[], {}, 5], "loadOrder": [[S_PLUS]], "warningItems": [5, "x", {}]},
                      {"summary": None, "points": None, "loadOrder": None, "warningItems": None}):
            with self.subTest(wrong=wrong):
                self.server.conversations.clear()   # each its own day: never the three-packs limit
                panel = self.started(lambda doc, wrong=wrong: doc.update(wrong))
                bubble = self.answer(panel)
                self.assertEqual(bubble.summary.text(), "A small, safe start: 1 core mod and 2 optional ones.",
                                 "split from the old text instead")
                self.assertEqual(len(bubble.points), 3)
                self.assertEqual(bubble.order_lines, [])
                self.assertEqual(panel.order_box.names(), ["Structures Plus (S+)"])

    def test_an_answer_with_nothing_readable_is_the_retry(self):
        panel = self.started()
        self.server.fail["mods/build"] = (200, {"summary": 5, "points": ["x"], "pack": None})
        panel.input.setText("Add more dinos")
        panel.send_button.click()
        self.assertFalse(panel.failed_row.isHidden())
        self.assertEqual(panel.failed_line.text(), mods_builder.NO_ANSWER)


class Fit(Case):
    def test_it_all_fits_a_small_and_a_very_wide_window(self):
        def wordy(doc):
            doc["summary"] = LONG[:300]
            doc["points"][0] = LONG[:240]
            doc["warningItems"][0]["text"] = LONG[:240]
            doc["warningItems"][1]["title"] = "A title that is as long as a title may be on the wire, sixty"
            doc["pack"]["optional"][0]["reason"] = LONG
            doc["pack"]["optional"][1]["title"] = "A mod whose name goes on for quite a while (v2, remastered)"
        for width in (1024, 2560):
            with self.subTest(width=width):
                panel = self.started(wordy, use=lambda saved: None, create=lambda name, entries: None)
                for row in self.picks(panel).values():
                    if row.switch is not None:
                        row.switch.setChecked(True)
                holder = self.shown(panel, width, 900)
                self.assertEqual(layout_fit.problems(panel), [], f"closed, at {width}")
                self.assertLessEqual(panel.width(), holder.viewport().width())
                side_by_side = panel.columns.direction() == mods_builder.QBoxLayout.Direction.LeftToRight
                self.assertTrue(side_by_side)
                for card in panel.warning_cards:
                    right = card.mapTo(panel.pack_card, card.rect().topRight()).x()
                    self.assertLessEqual(right, panel.pack_card.width())
                bubble = self.answer(panel)
                folds = [bubble.summary, *bubble.points, panel.warning_cards[0].text,
                         self.picks(panel)[SPYGLASS].reason]
                self.assertFalse(bubble.summary.more.isHidden())
                for fold in folds:
                    if fold.cut:
                        fold.more.click()
                        mods_builder.Reveal.of(fold.rest).finish()
                        self.assertTrue(fold.rest.isVisibleTo(panel))
                self.settle()
                self.assertEqual(layout_fit.problems(panel), [], f"everything open, at {width}")
                self.assertEqual(panel.pack_card.findChildren(QScrollArea), [], "one scroll: the page's")
                holder.hide()


class Rules(Case):
    def test_no_new_control_takes_tab_focus(self):
        def wordy(doc):
            doc["summary"] = LONG[:300]
        panel = self.started(wordy)
        self.picks(panel)[STORAGE].switch.setChecked(True)
        new = [panel.answer_more] if hasattr(panel, "answer_more") else []
        bubble = self.answer(panel)
        new += [bubble.summary.more, *(point.more for point in bubble.points)]
        new += [card.text.more for card in panel.warning_cards if card.text is not None]
        new += [row.handle for row in panel.order_box.rows.values()]
        self.assertGreater(len(new), 8)
        for control in new:
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_the_new_words_say_no_we_and_name_nothing_by_hover_alone(self):
        words = [mods_builder.LOAD_ORDER, mods_builder.ORDER_DRAG, mods_builder.ORDER_PLAIN, mods_builder.CORE_NOTE,
                 mods_doctor.BETA, *(look[0] for look in mods_builder.WARNING_LOOK.values())]
        for text in words:
            self.assertIsNone(re.search(r"\b(we|us|our|I|me)\b", text, re.I), text)
        panel = self.started()
        for button in panel.findChildren(QAbstractButton):
            if not button.icon().isNull():
                self.assertTrue(button.text() or button.accessibleName(), "an icon always has its word")
        for card in panel.warning_cards:
            self.assertEqual(card.toolTip(), "")
            self.assertEqual(card.kind.toolTip(), "", "the kind is a word on the card, never a tooltip")

    def test_every_kind_has_its_own_word_and_icon(self):
        from sharever_connect.components import ICON_PATHS
        self.assertEqual(tuple(mods_builder.WARNING_LOOK), mods_api.WARNING_KINDS)
        self.assertEqual([look[0] for look in mods_builder.WARNING_LOOK.values()],
                         ["Compatibility", "Performance", "Server", "Outdated", "Balance", "Other"])
        icons = [look[1] for look in mods_builder.WARNING_LOOK.values()]
        self.assertEqual(len(set(icons)), len(icons))
        self.assertTrue(all(name in ICON_PATHS for name in icons))


class Beta(Case):
    def test_the_builder_says_beta_by_its_title(self):
        panel = self.started()
        self.assertEqual(panel.beta.text(), "Beta")
        self.assertEqual(panel.beta.property("role"), "tag", "the calm tag, never red")
        self.assertEqual(panel.beta.textFormat(), Qt.TextFormat.PlainText)
        head = panel.layout().itemAt(0).layout()
        self.assertGreater(head.indexOf(panel.beta), head.indexOf(panel.heading))
        self.assertIsNot(panel.beta.property("tone"), "error")

    def test_mod_doctor_says_beta_by_its_title_and_on_its_two_ai_buttons(self):
        subject = mods_builder.DraftSubject("The pack", (mods_api.ModEntry(S_PLUS, "Structures Plus (S+)"),), None)
        panel = mods_doctor.DoctorPanel(subject, self.api, None)
        self.addCleanup(panel.deleteLater)
        self.assertEqual(panel.heading.text(), "Mod Doctor")
        self.assertEqual((panel.beta.text(), panel.beta.property("role")), ("Beta", "tag"))
        self.assertEqual(panel.ai_button.text(), "Check with AI · Beta")
        self.assertEqual(panel.deep_button.text(), "Deep check · Beta")
        self.assertEqual(panel.log_button.text(), "Add server log", "no AI of its own: no Beta")
        panel.resize(820, 700)
        panel.show()
        self.settle()
        self.assertEqual(layout_fit.problems(panel), [])
        panel.hide()


if __name__ == "__main__":
    unittest.main()
