"""Ask Sharever: redaction, the opt-in context, the transport against a fake server, and the HostingJobs jobs."""

import io
import json
import time
import unittest
import urllib.error
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import assistant
from sharever_connect.assistant import (MAX_BODY, QUESTION_MAX, AssistantClient, allowed_link, build_context, clean_settings,
                                        log_tail, request_body, sanitize_context, scrub)

NAMES = {"KestrelPC", "Kestrel"}
USER = "Kestrel"
CONVERSATION = "0b5c6c5e-9a43-4d62-9e9b-1d1f0c2a7e11"
SECRETS = [
    "ServerAdminPassword=hunter2secret", "ServerPassword=friendsonly", "SpectatorPassword=watchme",
    "RCONPort=27020", "Authorization: Device shvd_abcDEF123456789", "shvc_cred_0123456789abcdef",
    "Bearer eyJhbGciOiJIUzI1NiJ9.payload.sig", "api-token: 9f8e7d6c5b4a39281706f5e4d3c2b1a0",
    "netd key 9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c", "steam 76561198012345678 joined",
    "mail me at someone.name@example.com", "from 192.168.1.23:7777", "peer 2001:db8:85a3::8a2e:370:7334",
    "fe80::1%12", "C:\\Users\\Kestrel\\AppData\\Local\\Sharever", "D:/Games/ARK/ShooterGame",
    "C:\\Program Files\\Sharever Connect\\x.exe", "\\\\NAS\\share\\saves", "/home/kestrel/.config/sharever",
    "Hello from KestrelPC", "user kestrel logged in",
]
LEAKS = ["hunter2secret", "friendsonly", "watchme", "27020", "shvd_", "shvc_", "eyJhbGci", "9f8e7d6c5b4a",
         "76561198012345678", "example.com", "192.168", "2001:db8", "fe80", "Users\\Kestrel", "D:/Games",
         "Program Files", "NAS", "/home/", "KestrelPC", "kestrel"]


class Response(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.close()


class FakeServer:
    """Stands in for urlopen: records requests and answers from ``replies`` (status or exception, body)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def __call__(self, request, timeout=None):
        body = json.loads(request.data) if request.data else None
        self.requests.append(SimpleNamespace(url=request.full_url, method=request.get_method(),
                                             headers=dict(request.header_items()), body=body))
        status, reply = self.replies.pop(0)
        if isinstance(status, Exception):
            raise status
        data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
        if status != 200:
            raise urllib.error.HTTPError(request.full_url, status, "error", {}, io.BytesIO(data))
        return Response(data)


class RedactionTests(unittest.TestCase):
    def test_every_secret_and_identifier_is_removed(self):
        cleaned = scrub("\n".join(SECRETS), NAMES)
        for leak in LEAKS:
            with self.subTest(leak=leak):
                self.assertNotIn(leak.casefold(), cleaned.casefold())

    def test_ordinary_log_lines_stay_readable(self):
        line = "[2026.12.05-12.34.56:789][ 42]Server: Island is ready. Players: 3, saving in 15 min"
        self.assertEqual(scrub(line, NAMES), line)
        self.assertEqual(scrub("2026-12-05T12:00:00+00:00 device_connected", NAMES),
                         "2026-12-05T12:00:00+00:00 device_connected")

    def test_this_pcs_username_and_name_are_found_without_being_given(self):
        with patch("getpass.getuser", return_value="zsofia"), \
                patch.dict("os.environ", {"USERNAME": "zsofia", "COMPUTERNAME": "ZSOFIA-DESKTOP"}), \
                patch("socket.gethostname", return_value="zsofia-desktop.lan"):
            self.assertEqual(scrub("ZSOFIA-DESKTOP hosted by Zsofia"), "[user] hosted by [user]")

    def test_links_only_to_sharever(self):
        self.assertTrue(allowed_link("https://sharever.app/help/fw"))
        self.assertFalse(allowed_link("https://discord.gg/abc"))   # no Sharever Discord server yet
        for url in ("http://sharever.app/x", "https://sharever.app.evil.com/x", "https://sharever.app:444/x",
                    "https://user@sharever.app/x", "javascript:alert(1)", None):
            self.assertFalse(allowed_link(url))

    def test_settings_are_an_allowlist_of_gameplay_numbers(self):
        kept = clean_settings({"XPMultiplier": 2.5, "difficultyoffset": 1, "ServerAdminPassword": "x",
                               "ServerPassword": "y", "RCONPort": 27020, "RCONEnabled": True, "SessionName": "Mine",
                               "Port": 7777, "Message": "hi", "TamingSpeedMultiplier": "3",
                               "HarvestAmountMultiplier": "C:\\Users\\Kestrel", "MadeUpKey": 1})
        self.assertEqual(kept, {"XPMultiplier": 2.5, "DifficultyOffset": 1, "TamingSpeedMultiplier": "3"})
        many = {f"PerLevelStatsMultiplier_Player[{index}]": 1.0 for index in range(12)}
        self.assertLessEqual(len(clean_settings(many)), assistant.SETTINGS_LIMIT)

    def test_context_is_opt_in_redacted_allowlisted_and_bounded(self):
        info = {"appVersion": "0.3.0", "page": "hosting", "hostingState": "needs_attention",
                "problemCode": "port_in_use", "firewall": "ok", "networkPath": "relay", "map": "TheIsland",
                "modIds": ["731604991", "C:\\mods", *["123456"] * 80], "unknown": "C:\\Users\\Kestrel",
                "settings": {"XPMultiplier": 2, "ServerAdminPassword": "hunter2secret"},
                "logTail": "\n".join(SECRETS) + "x" * 20000}
        self.assertIsNone(build_context(info, False, NAMES))
        context = build_context(info, True, NAMES)
        dumped = json.dumps(context)
        for leak in LEAKS:
            self.assertNotIn(leak.casefold(), dumped.casefold())
        self.assertEqual(context["world"]["settings"], {"XPMultiplier": 2})
        self.assertEqual(len(context["world"]["modIds"]), 50)
        self.assertLessEqual(len(context["logTail"]), 8000)
        self.assertNotIn("unknown", context)
        self.assertIsNone(build_context({"networkPath": "vpn", "map": "../etc", "page": "evil"}, True, NAMES))

    def test_a_context_from_the_page_is_checked_again(self):
        sneaky = {"page": "hosting", "password": "x", "logTail": "ServerPassword=friendsonly",
                  "world": {"map": "TheIsland", "settings": {"ServerAdminPassword": "x", "XPMultiplier": 3}}}
        self.assertEqual(sanitize_context(sneaky, NAMES),
                         {"page": "hosting", "world": {"map": "TheIsland", "settings": {"XPMultiplier": 3}},
                          "logTail": "ServerPassword=[secret]"})
        self.assertIsNone(sanitize_context("junk"))

    def test_body_is_trimmed_to_16_kb_and_the_question_loses_secrets(self):
        context = {"logTail": "ok line\n" * 4000, "world": {"settings": {"XPMultiplier": 2}}}
        data = request_body("Why? ServerPassword=friendsonly shvd_abcdef123456", CONVERSATION, context)
        body = json.loads(data)
        self.assertLessEqual(len(data), MAX_BODY)
        self.assertEqual(body["question"], "Why? ServerPassword=[secret] [token]")
        self.assertEqual(body["conversationId"], CONVERSATION)
        self.assertNotIn("conversationId", json.loads(request_body("Hi", "not-a-uuid")))

    def test_log_tail_keeps_only_allowlisted_events(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        log = folder / "connect.jsonl"
        log.write_text("\n".join(json.dumps(line) for line in (
            {"at": "2026-12-05T12:00:00+00:00", "event": "app_started"},
            {"at": "2026-12-05T12:01:00+00:00", "event": "secret_event", "detail": "C:\\Users\\Kestrel"},
            {"at": "2026-12-05T12:02:00+00:00", "event": "ark_join", "stage": "connected"})) + "\nnot json\n")
        self.assertEqual(log_tail(log, NAMES), "2026-12-05T12:00:00+00:00 app_started\n"
                                               "2026-12-05T12:02:00+00:00 ark_join connected")
        self.assertEqual(log_tail(folder / "missing.jsonl", NAMES), "")


class HelpPageRedactionTests(unittest.TestCase):
    """The Help page's former redaction and link tests (tests/test_help.py), run against the engine."""

    def test_link_allowlist(self):
        for url in ("https://sharever.app/help", "https://sharever.app", "https://www.sharever.app/a?b=c"):
            self.assertTrue(allowed_link(url), url)
        for url in ("http://sharever.app/help", "https://sharever.app.evil.com/", "https://evilsharever.app/",
                    "https://user:pw@sharever.app/", "https://sharever.app:8443/", "javascript:alert(1)",
                    "https://discord.com/invite/x", "https://sub.discord.gg/x", "https://discord.gg/sharever", "file:///C:/x", "", None, 5,
                    "https://sharever.app\\@evil.com/", "https://" + "a" * 600 + ".sharever.app/"):
            self.assertFalse(allowed_link(url), url)

    def test_scrub_removes_every_identifying_thing(self):
        text = (r"C:\Users\Kestrel\AppData\Local\Sharever\Connect\logs and C:\Program Files (x86)\Steam\steamapps "
                r"and D:/Games/ARK/ShooterGame.exe and \\nas\share\saves\ark.zip and /home/kestrel/.config/x "
                "and ~/ark/save mail me at kestrel.k+ark@example.co.uk, Steam 76561198012345678, "
                "lan 192.168.1.20:7777, wan 84.2.3.4, v6 2001:db8:85a3::8a2e:370:7334 and fe80::1%eth0 "
                "and 2001:0db8:0000:0000:0000:ff00:0042:8329, token shvd_AbCdEf1234567890_xyz, "
                "header Bearer abc.def.ghi, user KESTREL said hi")
        clean = scrub(text, USER)
        for leak in ("Users", "Kestrel", "kestrel", "KESTREL", "Program Files", "steamapps", "ShooterGame", "nas",
                     "share", ".config", "example.co.uk", "76561198012345678", "192.168", "84.2.3.4", "2001:",
                     "fe80", "8a2e", "shvd_", "abc.def", "AppData", "D:/Games", "~/ark"):
            self.assertNotIn(leak, clean, leak)
        for kept in ("[path]", "[email]", "[steam id]", "[address]", "[token]", "[user]", "said hi"):
            self.assertIn(kept, clean)

    def test_scrub_keeps_ordinary_words_times_and_site_links(self):
        text = "At 12:30:45 the server on The Island stopped; see https://sharever.app/help/join and/or ask 2/3."
        self.assertEqual(scrub(text, USER), text)
        self.assertEqual(scrub("", USER), "")
        self.assertEqual(scrub(None, USER), "")

    def test_settings_allowlist_drops_secrets_and_unknown_keys(self):
        settings = {"DifficultyOffset": 1.0, "XPMultiplier": 2, "AllowThirdPersonPlayer": True,
                    "ServerAdminPassword": "hunter2", "ServerPassword": "pw", "SpectatorPassword": "pw",
                    "RCONPort": 27020, "RCONEnabled": True, "MyApiKey": "k", "AuthToken": "t", "ClientSecret": "s",
                    "SessionName": "Kestrel world", "AltSaveDirectoryName": "x", "SomethingMadeUp": 1,
                    "HarvestAmountMultiplier": "C:\\Users\\Kestrel", "MaxPlayers": [1], 5: 1}
        clean = clean_settings(settings, USER)
        self.assertEqual(set(clean), {"DifficultyOffset", "XPMultiplier", "AllowThirdPersonPlayer"})
        # The engine is stricter than the page was: a setting that isn't a plain number or switch is dropped.
        many = {key: 1 for key in assistant.SETTING_KEYS}
        self.assertLessEqual(len(clean_settings(many)), assistant.SETTINGS_LIMIT)

    def test_context_is_empty_unless_ticked_and_only_allowlisted(self):
        info = {"appVersion": "0.3.0", "page": "hosting", "hostingState": "needs_attention",
                "problemCode": "hosting_needs_attention", "firewall": "declined", "networkPath": "relay",
                "map": "TheIsland", "modIds": ["731604991", "evil", "1" * 20] + [str(10 ** 6 + i) for i in range(80)],
                "settings": {"XPMultiplier": 2, "ServerPassword": "x"},
                "logTail": "2026-12-05T12:00:00+00:00 app_started C:\\Users\\Kestrel\\x 10.0.0.2",
                "worldName": "Kestrel's base", "username": "Kestrel", "deviceToken": "shvd_secret123456",
                "ip": "10.0.0.2", "path": "C:\\Users\\Kestrel"}
        self.assertIsNone(build_context(info, False, USER))
        context = build_context(info, True, USER)
        self.assertEqual(set(context), {"appVersion", "page", "hostingState", "problemCode", "firewall",
                                        "networkPath", "world", "logTail"})
        self.assertEqual(set(context["world"]), {"map", "modIds", "settings"})
        self.assertEqual(context["world"]["settings"], {"XPMultiplier": 2})
        self.assertEqual(len(context["world"]["modIds"]), assistant.MOD_LIMIT)
        self.assertNotIn("evil", context["world"]["modIds"])
        dumped = json.dumps(context)
        for leak in ("Kestrel", "10.0.0.2", "shvd_", "Users", "base"):
            self.assertNotIn(leak, dumped, leak)
        odd = build_context({"appVersion": "evil string", "page": "C:\\x", "hostingState": "hacked",
                             "firewall": "open", "networkPath": "10.0.0.1", "problemCode": "Bad Code!",
                             "map": "../../etc"}, True, USER)
        self.assertIsNone(odd)

    def test_log_tail_keeps_only_allowlisted_events_and_fields(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "connect.jsonl"
            lines = [{"at": "2026-12-05T12:00:00+00:00", "event": "app_started"},
                     {"at": "2026-12-05T12:01:00+00:00", "event": "ark_join", "attempt": "ab" * 16, "stage": "checking"},
                     {"at": "2026-12-05T12:02:00+00:00", "event": "made_up", "detail": "C:\\Users\\Kestrel"},
                     {"at": "2026-12-05T12:03:00+00:00", "event": "device_connected", "token": "shvd_x1234567890",
                      "ip": "10.1.2.3"},
                     "not json"]
            path.write_text("\n".join(item if isinstance(item, str) else json.dumps(item) for item in lines),
                            encoding="utf-8")
            tail = log_tail(path, USER)
            self.assertEqual(tail.splitlines(), ["2026-12-05T12:00:00+00:00 app_started",
                                                 "2026-12-05T12:01:00+00:00 ark_join checking",
                                                 "2026-12-05T12:03:00+00:00 device_connected"])
            path.write_text("\n".join(json.dumps({"at": "2026-12-05T12:00:00+00:00", "event": "app_activated"})
                                      for _ in range(500)), encoding="utf-8")
            self.assertLessEqual(len(log_tail(path, USER)), assistant.LOG_MAX)
            self.assertLessEqual(len(log_tail(path, USER, limit=100)), 100)
        self.assertEqual(log_tail(Path(folder) / "missing.jsonl", USER), "")

    def test_what_help_reads_of_this_pc_has_no_names_paths_or_addresses(self):
        text = ("2026-12-26T14:00:00+00:00 device_connected\n[!] Save copies: Kestrel’s Island: not sent\n"
                "12-26 14:00 crew_hosting: A handover step failed (sharever_connect.preparation_io.PrepareError: The world "
                "folder could not be verified at prepare.py:12)\nD:\\Servers\\Nora 10.0.0.2 on Nora-PC")
        read = assistant.pc_report(text, {"Kestrel’s Island", "Nora", "PC", None}, "Kestrel")
        self.assertIn("The world folder could not be verified", read)
        self.assertIn("2026-12-26T14:00 device_connected", read)
        for leak in ("Kestrel", "Nora", "Servers", "10.0.0.2", ":00:00"):
            self.assertNotIn(leak, read)
        self.assertEqual(assistant.pc_report("one two three", limit=5), "three")
        self.assertEqual(assistant.pc_report(None), "")

    def test_a_question_waits_longer_for_its_answer_than_a_search(self):
        waited = []

        def opener(request, timeout=None):
            waited.append(timeout)
            raise OSError
        client = assistant.AssistantClient(lambda: "shvd_x", opener)
        client.search("mods")
        client.ask("why")
        self.assertEqual(waited, [assistant.TIMEOUT, assistant.ASK_TIMEOUT])

    def test_body_stays_under_16_kb_trimming_the_log_first(self):
        context = {"appVersion": "0.3.0", "world": {"map": "TheIsland", "modIds": ["731604991"] * 50,
                                                    "settings": {"XPMultiplier": 2}},
                   "logTail": "2026-12-05T12:00:00+00:00 app_activated\n" * 400}
        body = request_body("Why can’t my friends join? " * 40, CONVERSATION, context)
        self.assertLessEqual(len(body), MAX_BODY)
        doc = json.loads(body)
        self.assertEqual(len(doc["question"]), assistant.QUESTION_MAX)
        self.assertEqual(doc["conversationId"], CONVERSATION)
        self.assertIn("logTail", doc["context"])
        self.assertIn("settings", doc["context"]["world"])  # the log went first
        self.assertTrue(doc["context"]["logTail"].endswith("app_activated\n"))  # newest kept
        huge = dict(context, logTail="é" * 30000)
        self.assertLessEqual(len(request_body("Q", None, huge)), MAX_BODY)
        small = json.loads(request_body("Q", "not-a-uuid", None))
        self.assertEqual(small, {"question": "Q"})
        self.assertEqual(json.loads(request_body("my token shvd_abcdefghijkl", None))["question"], "my token [token]")


class ClientTests(unittest.TestCase):
    def client(self, *replies, token="shvd_secret_token"):
        self.server = FakeServer(*replies)
        return AssistantClient(lambda: token, opener=self.server)

    def test_search_needs_no_sign_in(self):
        client = self.client((200, {"results": []}))
        self.assertEqual(client.search(" firewall blocked "), (200, {"results": []}))
        request = self.server.requests[0]
        self.assertEqual((request.method, request.url),
                         ("GET", "https://sharever.app/api/public/help/search?q=firewall+blocked&limit=5"))
        self.assertNotIn("Authorization", request.headers)

    def test_ask_sends_the_device_credential_and_a_checked_context(self):
        client = self.client((200, {"answer": "Allow Connect.", "source": "faq"}))
        status, doc = client.ask("Why can't friends join?", {"page": "hosting", "logTail": "from 10.0.0.5"},
                                 CONVERSATION)
        self.assertEqual((status, doc["answer"]), (200, "Allow Connect."))
        request = self.server.requests[0]
        self.assertEqual(request.url, "https://sharever.app/api/public/connect/v1/assistant/ask")
        self.assertEqual(request.headers["Authorization"], "Device shvd_secret_token")
        self.assertEqual(request.body, {"question": "Why can't friends join?", "conversationId": CONVERSATION,
                                        "context": {"page": "hosting", "logTail": "from [address]"}})

    def test_errors_come_back_as_status_and_doc(self):
        cases = [((429, {"error": "daily_limit", "retryAfter": 3600}), (429, {"error": "daily_limit", "retryAfter": 3600})),
                 ((404, b"<html>"), (404, None)), ((502, b""), (502, None)),
                 ((urllib.error.URLError("down"), b""), (0, None)), ((TimeoutError(), b""), (0, None)),
                 ((200, b"not json"), (200, None)), ((200, b"x" * (assistant.MAX_REPLY + 5)), (200, None))]
        for reply, expected in cases:
            with self.subTest(expected=expected):
                self.assertEqual(self.client(reply).ask("Hello?"), expected)

    def test_no_credential_means_no_request(self):
        client = self.client(token=None)
        self.assertEqual(client.ask("Hello?"), (401, {"error": "unauthorized"}))
        self.assertEqual(client.feedback(CONVERSATION, True), (0, None))
        self.assertEqual(self.server.requests, [])

    def test_feedback(self):
        client = self.client((200, {}))
        self.assertEqual(client.feedback(CONVERSATION, True), (200, {}))
        self.assertEqual(self.server.requests[0].body, {"conversationId": CONVERSATION, "helpful": True})
        self.assertEqual(client.feedback("nope", True), (0, None))


class HostingJobsAskTests(unittest.TestCase):
    def make(self, *replies, client=True):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.local import Paths

        self.app = QApplication.instance() or QApplication([])
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        self.server = FakeServer(*replies)
        jobs = HostingJobs(paths, SimpleNamespace(), self.app,
                           assistant=AssistantClient(lambda: "shvd_token", opener=self.server) if client else None)
        jobs.engine.restore = jobs.engine.observe = lambda: None
        self.addCleanup(jobs.deleteLater)
        self.addCleanup(jobs.close)
        return jobs

    def wait(self, replies, count):
        deadline = time.monotonic() + 5
        while len(replies) < count and time.monotonic() < deadline:
            time.sleep(0.01)
            self.app.processEvents()

    def test_search_and_ask_call_back_on_the_ui_thread_and_never_log(self):
        import threading

        jobs = self.make((200, {"results": [{"id": "a"}]}), (200, {"answer": "Try this."}), (200, {}))
        replies = []

        def record(status, doc):
            replies.append((status, doc, threading.current_thread() is threading.main_thread()))

        with self.assertNoLogs(level="DEBUG"):
            self.assertTrue(jobs.can_ask())
            self.assertTrue(jobs.search("crash", record))
            self.wait(replies, 1)
            self.assertTrue(jobs.ask("World crashed, ServerPassword=friendsonly?",
                                     {"page": "hosting", "logTail": "C:\\Users\\Someone\\log"}, CONVERSATION, record))
            self.wait(replies, 2)
            self.assertTrue(jobs.help_feedback(CONVERSATION, False))
            deadline = time.monotonic() + 5
            while len(self.server.requests) < 3 and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertEqual(replies, [(200, {"results": [{"id": "a"}]}, True), (200, {"answer": "Try this."}, True)])
        asked = self.server.requests[1].body
        self.assertEqual(asked["question"], "World crashed, ServerPassword=[secret]")  # the value runs to the next space
        self.assertEqual(asked["context"], {"page": "hosting", "logTail": "[path]"})
        self.assertEqual(self.server.requests[2].body, {"conversationId": CONVERSATION, "helpful": False})

    def test_offline_and_failing_callbacks_are_contained(self):
        jobs = self.make((urllib.error.URLError("down"), b""))
        replies = []
        jobs.search("x", lambda status, doc: replies.append((status, doc)) or 1 / 0)
        self.wait(replies, 1)
        self.assertEqual(replies, [(0, None)])

    def test_world_details_are_allowlisted_from_the_worlds_own_files(self):
        jobs = self.make()
        self.assertEqual(jobs.world_details(), {"modIds": [], "settings": {}})
        install = Path(self.enterContext(TemporaryDirectory()))
        config = install / "server/ShooterGame/Saved/Config/WindowsServer"
        config.mkdir(parents=True)
        (config / "GameUserSettings.ini").write_text(
            "[ServerSettings]\nServerAdminPassword=hunter2\nServerPassword=friends\nRCONPort=27020\n"
            "XPMultiplier=2.5\nSessionName=Kestrel world\nDifficultyOffset=1\nDifficultyOffset=2\n"
            "HarvestAmountMultiplier=C:\\Users\\Kestrel\n[SessionSettings]\nPort=7777\n", encoding="utf-8")
        (config / "Game.ini").write_bytes(b"\xef\xbb\xbf[/script/shootergame.shootergamemode]\r\n"
                                          b"bAllowCustomRecipes=True\r\n")
        jobs.engine.worlds = {"k": SimpleNamespace(server=install / "server")}
        jobs.evidence = jobs.evidence.__class__(world="k")
        details = jobs.world_details()
        self.assertEqual(details["settings"], {"XPMultiplier": "2.5", "bAllowCustomRecipes": "True"})
        self.assertNotIn("hunter2", json.dumps(details))

    def test_without_a_client_nothing_is_asked(self):
        jobs = self.make(client=False)
        self.assertFalse(jobs.can_ask())
        self.assertFalse(jobs.search("x"))
        self.assertFalse(jobs.ask("x"))
        self.assertFalse(jobs.help_feedback(CONVERSATION, True))


if __name__ == "__main__":
    unittest.main()
