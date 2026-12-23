"""A mod's description in Details (23 Dec): the readable descriptionText a new sharever.app sends with
mods/lookup, the cleaned old flattened description from a server before it, and on top the short AI summary of
mods/describe ("AI summary · can be wrong") with the original one press away. Old and new server, each
reason there is no summary, a malformed and a slow reply, and the two once-per-run lines on the contract log.
Only the local fake of sharever.app answers; nothing reaches the network."""

import logging
import threading
import unittest
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel

from sharever_connect import background, mods_ai, mods_api, social, workshop_search as ws
from sharever_connect.mod_text import BULLETS, HEADING, PARAGRAPH
from sharever_connect.views import mod_sheet
from tests.fake_mods_server import DESCRIBE_LIMIT, FakeModsServer
from tests.test_mod_sheet import APP, PRIMAL, SheetBase
from tests.test_mods_browse import NoPage, pump

FLAT = ("Mod ID:839162288 Get the Expansion Mods: https://i.imgur.com/abc123.png Primal Fear is a massive dino "
        "mod!!!! Tame, kill and ride over 200 creatures.")
READABLE = ("Primal Fear is a massive dino mod.\n\nWhat you get\n• Over 200 creatures\n• New bosses\n\n"
            "More: https://steamcommunity.com/sharedfiles/filedetails/?id=893735676 and https://youtube.com/watch?v=1")
ITEM = ws.WorkshopItem(PRIMAL, "Primal Fear")


class DescribeBase(SheetBase):
    def setUp(self):
        super().setUp()
        self.server = FakeModsServer()
        self.server.lookup_texts[PRIMAL] = (FLAT, READABLE)
        self.workshop = ws.ServerWorkshop(self.server.route, NoPage())
        self.allowance = mods_ai.Allowance()
        self.describer = mods_ai.Describer(lambda: mods_api.ModsApi(self.server.post), self.allowance)

    def new_server(self):
        self.server.description_text = self.server.describe_live = self.server.limits_live = True

    def open(self, describer="own"):
        return self.sheet(ITEM, self.workshop, describer=self.describer if describer == "own" else describer)

    def describes(self):
        return [body for path, body in self.server.calls if path == "mods/describe"]

    def shown(self, sheet):
        return [label.text() for label in sheet.body.findChildren(QLabel)]

    def only_the_original(self, sheet):
        self.assertIsNone(sheet.ai_label)
        self.assertIsNone(sheet.ai_text)
        self.assertIsNone(sheet.ai_bars)
        self.assertIsNone(sheet.original_button)
        self.assertIsNotNone(sheet.about)
        words = " ".join(self.shown(sheet)).lower()
        for word in ("ai summary", "error", "couldn", "failed", "unavailable", "try again"):
            self.assertNotIn(word, words)


class OriginalText(DescribeBase):
    def test_an_old_server_gets_the_flattened_description_cleaned(self):
        sheet = self.open(None)
        self.assertEqual(sheet.full.description_text, "")
        sheet.read_more.click()
        text = sheet.about.text()
        self.assertEqual(text, "Get the Expansion Mods: Primal Fear is a massive dino mod! Tame, kill and ride over "
                               "200 creatures.")
        self.assertEqual(self.describes(), [])

    def test_a_new_servers_description_text_is_used_and_still_cleaned(self):
        self.new_server()
        sheet = self.open(None)
        self.assertEqual(sheet.full.description_text, READABLE)
        sheet.read_more.click()
        self.assertEqual([block.kind for block in sheet.about.blocks], [PARAGRAPH, PARAGRAPH, BULLETS, PARAGRAPH])
        self.assertEqual(sheet.about.blocks[2].items, ("Over 200 creatures", "New bosses"))
        last = sheet.about.blocks[3].text
        self.assertIn("https://steamcommunity.com/sharedfiles/filedetails/?id=893735676", last)
        self.assertNotIn("youtube", last, "the app's own allowlist on top of the server's")
        for line in sheet.about.labels:
            self.assertEqual(line.textFormat(), Qt.TextFormat.PlainText)
            self.assertEqual(line.textInteractionFlags(), Qt.TextInteractionFlag.NoTextInteraction)

    def test_item_fields(self):
        row = {"id": PRIMAL, "found": True, "appMatches": True, "banned": False, "title": "Primal Fear"}
        self.assertEqual(ws.server_item(row).description_text, "")
        self.assertEqual(ws.server_item(dict(row, descriptionText=None)).description_text, "")
        self.assertEqual(ws.server_item(dict(row, descriptionText=7)).description_text, "")
        self.assertEqual(ws.server_item(dict(row, descriptionText="a\n\n\n\nb\x00")).description_text, "a\n\nb")
        self.assertEqual(len(ws.server_item(dict(row, descriptionText="x" * 9000)).description_text), 4000)


class Summary(DescribeBase):
    def test_used_then_cached(self):
        self.new_server()
        sheet = self.open()
        self.assertEqual(self.describes(), [{"gameId": "ark_se", "ids": [PRIMAL]}])
        self.assertEqual(sheet.ai_label.text(), "AI summary · can be wrong")
        self.assertEqual([(block.kind, block.text) for block in sheet.ai_text.blocks], [
            (HEADING, "What it does"), (PARAGRAPH, "Primal Fear in a few made-up words."),
            (HEADING, "Good to know"), (PARAGRAPH, "First line.\nSecond line.")])
        for line in sheet.ai_text.labels + [sheet.ai_label]:
            self.assertEqual(line.textFormat(), Qt.TextFormat.PlainText)
        self.assertIsNone(sheet.about, "the original is folded away")
        self.assertIsNone(sheet.read_more)
        self.assertEqual(sheet.original_button.text(), "Show original")
        self.assertEqual(sheet.original_button.focusPolicy(), Qt.FocusPolicy.NoFocus)
        sheet.original_button.click()
        self.assertEqual(sheet.original_button.text(), "Hide original")
        self.assertEqual(sheet.about.blocks[2].items, ("Over 200 creatures", "New bosses"))
        sheet.original_button.click()
        self.assertIsNone(sheet.about)
        self.assertEqual(self.server.used["describe"], 1)
        # Opened again: the summary kept for this run, nothing asked
        again = self.open()
        self.assertEqual(len(self.describes()), 1)
        self.assertIsNotNone(again.ai_text)
        # Another run of Connect: the server has it, "cached", free
        fresh = mods_ai.Describer(lambda: mods_api.ModsApi(self.server.post), mods_ai.Allowance())
        found = fresh.ask(PRIMAL)
        self.assertEqual((found.ai, found.reason, len(found.sections)), ("cached", None, 2))
        self.assertEqual(self.server.used["describe"], 1)

    def test_no_summary_shows_only_the_original_and_no_error(self):
        self.new_server()
        for reason, ai in (("no_description", "skipped"), ("error", "unavailable"), ("busy", "unavailable"),
                           ("unavailable", "unavailable"), ("rate_limited", "unavailable")):
            with self.subTest(reason=reason):
                self.server.describe_reason = reason
                found = self.describer.ask(PRIMAL)
                self.assertEqual((found.ai, found.reason, found.sections), (ai, reason, ()))
                sheet = self.open()
                self.only_the_original(sheet)
                self.assertIsNone(sheet.ai_note)
        self.server.describe_reason = None
        self.server.steam_gone.add(PRIMAL)   # Steam no longer has it
        self.assertEqual(self.describer.ask(PRIMAL).reason, "not_found")

    def test_a_limit_adds_one_quiet_line(self):
        self.new_server()
        for reason in ("daily_limit", "monthly_limit"):
            with self.subTest(reason=reason):
                self.server.describe_reason = reason
                sheet = self.open()
                self.only_the_original(sheet)
                self.assertEqual(sheet.ai_note.text(), "AI summaries are paused for today.")
                self.assertEqual(sheet.ai_note.property("role"), "small")
                self.assertEqual(sheet.ai_note.textFormat(), Qt.TextFormat.PlainText)
        self.server.describe_reason = None
        self.server.used["describe"] = DESCRIBE_LIMIT   # the fake's own daily count
        self.assertTrue(self.describer.ask(PRIMAL).paused)
        self.server.used["describe"] = 0
        self.server.monthly_cap = True
        self.assertEqual(self.describer.ask(PRIMAL).reason, "monthly_limit")

    def test_an_old_server_is_asked_once_and_then_left_alone(self):
        sheet = self.open()   # mods/describe answers 404
        self.only_the_original(sheet)
        self.assertIsNone(sheet.ai_note)
        self.assertEqual(len(self.describes()), 1)
        self.assertTrue(self.describer.gone)
        self.only_the_original(self.open())
        self.assertEqual(len(self.describes()), 1)

    def test_limits_without_describe_mean_no_call_at_all(self):
        self.server.limits_live = True   # mods/limits answers, without "describe"
        limits = mods_api.ModsApi(self.server.post).limits()
        self.assertIsNone(limits.describe)
        self.allowance.apply(limits, 0)
        self.assertFalse(self.describer.ready())
        self.only_the_original(self.open())
        self.assertEqual(self.describes(), [])
        self.server.describe_live = True   # after the Publish: limits carry it, summaries are asked for
        limits = mods_api.ModsApi(self.server.post).limits()
        self.assertEqual((limits.describe.left, limits.describe.limit), (DESCRIBE_LIMIT, DESCRIBE_LIMIT))
        self.allowance.apply(limits, 0)
        self.assertIsNotNone(self.open().ai_text)

    def test_no_sharever_account_or_no_describer_asks_nothing(self):
        self.new_server()
        self.only_the_original(self.open(None))
        self.only_the_original(self.open(mods_ai.Describer(lambda: None, mods_ai.Allowance())))
        self.assertEqual(self.describes(), [])

    def test_a_failed_call_shows_only_the_original(self):
        self.new_server()
        for status, answer in ((500, {"error": "server_error"}), (400, {"error": "invalid_request"}),
                               (429, {"error": "rate_limited"}), (503, {"error": "ai_unavailable"})):
            with self.subTest(status=status):
                self.server.fail["mods/describe"] = (status, answer)
                sheet = self.open()
                self.only_the_original(sheet)
                self.assertIsNone(sheet.ai_note)
        self.assertFalse(self.describer.gone, "only a 403 or 404 means the route isn't there")
        self.server.offline = True
        self.assertIsNone(self.describer.ask(PRIMAL))
        self.server.offline = False
        self.assertIsNotNone(self.open().ai_text)

    def test_a_malformed_reply_shows_only_the_original(self):
        self.new_server()
        good = {"id": PRIMAL, "sections": [{"heading": "What it does", "text": "Dinos."}], "ai": "used",
                "aiReason": None}
        self.assertEqual(mods_api.Described.read(good).sections, (("What it does", "Dinos."),))
        bad_items = [
            dict(good, sections=[{"heading": "x" * 41, "text": "Dinos."}]),
            dict(good, sections=[{"heading": "What", "text": "x" * 501}]),
            dict(good, sections=[{"heading": "What", "text": "Dinos."}] * 6),
            dict(good, sections=[]),
            dict(good, sections=[{"heading": "", "text": "Dinos."}]),
            dict(good, sections=[{"heading": "What", "text": "   "}]),
            dict(good, sections=[{"heading": "What", "text": ["Dinos."]}]),
            dict(good, sections=[{"heading": 4, "text": "Dinos."}]),
            dict(good, sections=[{"heading": "What", "text": "Dinos.", "html": "<b>x</b>"}]),
            dict(good, sections=["What it does"]),
            dict(good, sections="What it does"),
            dict(good, ai="maybe"),
            dict(good, ai="unavailable"),
            dict(good, aiReason="because"),
            dict(good, id="not-an-id"),
            dict(good, id=839162288),
            "text", None, 7,
        ]
        for item in bad_items:
            with self.subTest(item=str(item)[:60]):
                self.assertIsNone(mods_api.Described.read(item))
                self.server.describe_reply = {"items": [item], "left": 3}
                self.only_the_original(self.open())
        for reply in ({"items": "none"}, {"left": 3}, {"items": [good] * 6}, {"items": [dict(good, id="893735676")]}):
            with self.subTest(reply=str(reply)[:60]):
                self.server.describe_reply = reply
                self.only_the_original(self.open())
        self.assertEqual(self.describer.kept, {})

    def test_markup_in_a_summary_is_only_words(self):
        self.new_server()
        self.server.describe_reply = {"items": [{
            "id": PRIMAL, "ai": "used", "aiReason": None,
            "sections": [{"heading": "<b>Bold</b>", "text": '<a href="http://evil.example/x">x</a>\x00\u202e ok'}]}]}
        sheet = self.open()
        self.assertEqual([label.text() for label in sheet.ai_text.labels],
                         ["<b>Bold</b>", '<a href="http://evil.example/x">x</a> ok'])
        for line in sheet.ai_text.labels:
            self.assertEqual(line.textFormat(), Qt.TextFormat.PlainText)
            self.assertEqual(line.textInteractionFlags(), Qt.TextInteractionFlag.NoTextInteraction)

    def test_a_slow_reply_shows_grey_bars_then_the_summary(self):
        self.new_server()
        self.server.describe_wait = threading.Event()
        self.addCleanup(self.server.describe_wait.set)
        ui_thread = threading.get_ident()
        asked_on = []
        ask = self.describer.ask
        self.describer.ask = lambda mod_id: (asked_on.append(threading.get_ident()), ask(mod_id))[1]
        with mock.patch.object(mod_sheet, "read_later", background.read_later):
            sheet = self.open()
            self.assertTrue(sheet.summary_loading)
            self.assertIsInstance(sheet.ai_bars, mod_sheet.SummaryBars)
            self.assertEqual(sheet.ai_label.text(), "AI summary · can be wrong")
            self.assertIsNone(sheet.ai_text)
            self.assertTrue(pump(lambda: sheet.loaded, 3.0), "the rest of the sheet doesn't wait for the summary")
            self.assertIsInstance(sheet.ai_bars, mod_sheet.SummaryBars)
            self.assertEqual(sheet.heading.text(), "Primal Fear")
            self.server.describe_wait.set()
            self.assertTrue(pump(lambda: sheet.ai_text is not None, 3.0))
        self.assertIsNone(sheet.ai_bars)
        self.assertFalse(sheet.summary_loading)
        self.assertEqual(sheet.ai_text.blocks[0].text, "What it does")
        self.assertTrue(asked_on and all(thread != ui_thread for thread in asked_on), "never on the UI thread")


class Requests(unittest.TestCase):
    def test_what_mods_describe_may_be_sent(self):
        ok = {"gameId": "ark_se", "ids": [PRIMAL]}
        self.assertTrue(mods_api.valid_request("mods/describe", ok))
        self.assertTrue(mods_api.valid_request("mods/describe", {"gameId": "ark_se",
                                                                 "ids": [str(10000 + i) for i in range(5)]}))
        for bad in ({"gameId": "ark_se", "ids": []}, {"gameId": "ark_se", "ids": [str(10000 + i) for i in range(6)]},
                    {"gameId": "ark_se", "ids": [PRIMAL, PRIMAL]}, {"gameId": "ark_se", "ids": ["abc"]},
                    {"gameId": "ark_se", "ids": [839162288]}, {"ids": [PRIMAL]}, {"gameId": "ark_se"},
                    dict(ok, text="x")):
            self.assertFalse(mods_api.valid_request("mods/describe", bad), bad)
        self.assertIn("mods/describe", social.SocialClient.ROUTES)

    def test_the_fake_refuses_what_the_server_would(self):
        server = FakeModsServer()
        api = mods_api.ModsApi(server.post)
        with self.assertRaises(mods_api.ModsError) as old:
            api.describe([PRIMAL])
        self.assertEqual(old.exception.status, 404)
        server.describe_live = True
        self.assertEqual(api.describe([PRIMAL, "1111111111"])["1111111111"].reason, "not_found")
        self.assertEqual(len(api.describe([str(20000 + i) for i in range(9)])), 5, "never more than five ids a call")
        for body in ({"gameId": "other", "ids": [PRIMAL]}, {"gameId": "ark_se", "ids": []},
                     {"gameId": "ark_se", "ids": [PRIMAL] * 2}, {"gameId": "ark_se", "ids": ["x"]}):
            with self.assertRaises(mods_api.ModsError) as refused:
                server.post("mods/describe", body)
            self.assertEqual((refused.exception.status, refused.exception.code), (400, "invalid_request"))


class ContractLog(DescribeBase):
    def setUp(self):
        super().setUp()
        social._FIELDS_NOTED.clear()
        self.addCleanup(social._FIELDS_NOTED.clear)

    def lines(self, work):
        with self.assertLogs("sharever_connect.contract", "INFO") as caught:
            logging.getLogger("sharever_connect.contract").info("-")
            work()
        return [record.getMessage() for record in caught.records if record.getMessage() != "-"]

    def no_values(self, line):
        self.assertNotRegex(line, r"[0-9]", "no id, count or text from a reply")
        for word in ("Primal", "ark_se", "dino", "http"):
            self.assertNotIn(word, line)

    def test_lookup_says_once_whether_description_text_came(self):
        def old():
            self.workshop.items(["1234567890"])   # Steam knows no such mod: tells nothing, waits
            self.workshop.items([PRIMAL])
            self.workshop.lookup([PRIMAL])
            self.workshop.previews([PRIMAL])
        lines = self.lines(old)
        self.assertEqual(lines, ["mods/lookup fields: descriptionText absent"])
        self.no_values(lines[0])
        self.assertEqual(self.lines(lambda: self.workshop.items([PRIMAL])), [], "once per run")
        social._FIELDS_NOTED.clear()
        self.server.description_text = True
        lines = self.lines(lambda: (self.workshop.items([PRIMAL]), self.workshop.items([PRIMAL])))
        self.assertEqual(lines, ["mods/lookup fields: descriptionText present"])
        self.no_values(lines[0])
        self.assertEqual([path for path, _body in self.server.calls if path != "mods/lookup"], [], "no extra calls")

    def test_describe_says_once_how_its_first_call_went(self):
        def fresh():
            return mods_ai.Describer(lambda: mods_api.ModsApi(self.server.post), mods_ai.Allowance())
        self.server.describe_live = True
        lines = self.lines(lambda: (fresh().ask(PRIMAL), fresh().ask(PRIMAL), fresh().ask("893735676")))
        self.assertEqual(lines, ["mods/describe: ok"])
        self.no_values(lines[0])
        cases = (("not_found", lambda: setattr(self.server, "describe_live", False)),
                 ("client_error", lambda: self.server.fail.update({"mods/describe": (400, {"error": "invalid_request"})})),
                 ("client_error", lambda: self.server.fail.update({"mods/describe": (429, {"error": "rate_limited"})})),
                 ("server_error", lambda: self.server.fail.update({"mods/describe": (503, {"error": "ai_unavailable"})})),
                 ("server_error", lambda: setattr(self.server, "describe_reply", {"items": "x"})),
                 ("network", lambda: setattr(self.server, "offline", True)))
        for word, arrange in cases:
            with self.subTest(word=word):
                social._FIELDS_NOTED.clear()
                self.server.describe_live, self.server.offline, self.server.describe_reply = True, False, None
                self.server.fail.clear()
                arrange()
                lines = self.lines(lambda: (fresh().ask(PRIMAL), fresh().ask(PRIMAL)))
                self.assertEqual(lines, [f"mods/describe: {word}"])
                self.no_values(lines[0])
        before = len(self.server.calls)
        social._FIELDS_NOTED.clear()
        self.assertEqual(self.lines(lambda: None), [], "nothing is asked just to write the line")
        self.assertEqual(len(self.server.calls), before)
        _ = APP


if __name__ == "__main__":
    unittest.main()
