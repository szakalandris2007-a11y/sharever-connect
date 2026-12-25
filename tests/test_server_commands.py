"""Commands the world's creator sends from the Live page (server_commands): what may be typed, what runs first, and
what is said about the answer. ARK here is a fake control port on 127.0.0.1 made by the test, never a real server."""

import logging
import socket
import struct
import threading
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sharever_connect import ark_hosting, command_execution, server_commands, world_saves
from sharever_connect.ark_hosting import ArkHosting, Phase, Ports, Run
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.server_commands import (Kind, Outcome, Refused, ServerCommand, carry_out, destructive, refusal,
                                              shown_answer, time_of_day, typed, wipe_wild_dinos)

PASSWORD = "c0de" * 12
NOTHING = b"Server received, But no response!! \n "


class RuleTests(unittest.TestCase):
    def test_what_stops_the_server_is_refused_however_it_is_written(self):
        for text in ("DoExit", "doexit", "DOEXIT", "Quit", "exit", "  Exit  ", "cheat DoExit", "CHEAT   quit",
                     "admincheat DoExit", "AdminCheat cheat DoExit", "ListPlayers|DoExit", "ListPlayers | cheat  doexit",
                     "ServerChat hello|DoExit", "DoExit now", "exit.x", "quit_x", "ScriptCommand DoExit",
                     "Shutdown", "servertravel Ragnarok", "open TheIsland", "RestartLevel", "debug crash"):
            with self.subTest(text), self.assertRaises(Refused) as refused:
                typed(text)
            self.assertIn("Save and stop", str(refused.exception))

    def test_a_save_and_the_lists_point_at_their_own_places(self):
        for text, place in (("SaveWorld", "Save now"), ("cheat saveworld", "Save now"),
                            ("ListPlayers|SaveWorld", "Save now"),
                            ("AllowPlayerToJoinNoCheck 76561198000000001", "People tab"),
                            ("admincheat disallowplayertojoinnocheck 76561198000000001", "People tab"),
                            ("AddToWhitelist 1", "People tab"),
                            ("EnableCheats abc", "server password on the world’s Settings tab"),
                            ("SetServerPassword abc", "server password on the world’s Settings tab"),
                            ("getall ShooterGameSession ServerPassword", "server password on the world’s Settings tab"),
                            ("Set ShooterGameSession ServerAdminPassword x", "server password on the world’s Settings tab"),
                            ("Foo ServerAdminPassword=x", "server password on the world’s Settings tab"),
                            ("exec commands.txt", "Type the command itself"),
                            ("ke * DoExit", "Type the command itself")):
            with self.subTest(text):
                self.assertIn(place, refusal(text))

    def test_one_printable_line_that_starts_with_a_name(self):
        for text in ("", " ", "a" * (server_commands.LIMIT + 1), "ListPlayers\nDoExit", "ListPlayers\rx", "tab\there",
                     "bell\x07", "Zero\u200bWidth", "line\u2028break", "Name\u00a0x", None, 5, b"ListPlayers"):
            with self.subTest(text):
                self.assertEqual(refusal(text), server_commands.ONE_LINE)
        for text in ("|DoExit", "ListPlayers||x", "ListPlayers|", "cheat", "cheat |ListPlayers", '"DoExit"', "(DoExit)",
                     "exit;x", "/DoExit", "Do\u0415xit", "\uff24oExit", "123"):
            with self.subTest(text):
                self.assertEqual(refusal(text), server_commands.NO_NAME)
        with self.assertRaises(Refused):
            typed("ListPlayers\nDoExit")

    def test_changing_the_map_is_a_stop_without_a_save(self):
        for text in ("OpenMap Ragnarok", "cheat openmap TheIsland", "ListPlayers|OPENMAP TheIsland"):
            with self.subTest(text):
                self.assertEqual(refusal(text), server_commands.USE_STOP)

    def test_the_example_prints_no_steam_ids(self):
        self.assertNotIn("ListPlayers", server_commands.NO_NAME)
        self.assertEqual(refusal("ServerChat Hello"), "")

    def test_ordinary_commands_go_through(self):
        for text in ("ListPlayers", "cheat SetTimeOfDay 08:00", "KickPlayer 76561198000000001",
                     "ServerChat The exit is north", "ServerChat ask me for the password", "Broadcast Mentés előtt!",
                     "GetGameLog", "slomo 1",
                     "GiveItemNum 1 1 1 0|GiveItemNum 2 1 1 0", "DestroyWildDinos"):
            with self.subTest(text):
                self.assertEqual(refusal(text), "")
                self.assertEqual(typed(f"  {text} ").text, text)

    def test_destructive_ones_are_known_by_name_with_their_own_spelling(self):
        for text, name in (("DestroyWildDinos", "DestroyWildDinos"),
                           ("cheat destroyALL Raptor_Character_BP_C", "destroyALL"),
                           ("ListPlayers|DestroyTribeIdDinos 7", "DestroyTribeIdDinos"),
                           ("ScriptCommand WipeStructures", "WipeStructures"), ("KillAOE dinos 5000", "KillAOE"),
                           ("destroyall.x", "destroyall.x"), ("ListPlayers", ""), ("ServerChat destroy them", ""),
                           ("SetTimeOfDay 08:00", ""), ("ClearCryoSickness", "")):
            with self.subTest(text):
                self.assertEqual(destructive(text), name)
                self.assertEqual(typed(text).saves_first, bool(name))

    def test_the_time_is_checked_and_written_one_way(self):
        for text, sent in (("8:05", "08:05"), ("08:00", "08:00"), (" 23:59 ", "23:59"), ("0:00", "00:00")):
            self.assertEqual(time_of_day(text).text, "SetTimeOfDay " + sent)
            self.assertFalse(time_of_day(text).saves_first)
        for text in ("", "24:00", "12:60", "12", "12:5", "12:00|DoExit", "12:00 DoExit", "-1:00", "١٢:٠٠", None, 8):
            with self.subTest(text), self.assertRaises(Refused):
                time_of_day(text)

    def test_a_command_can_only_be_one_of_the_three_kinds_and_never_prints_its_text(self):
        for kind, text in ((Kind.WIPE, "DestroyAll x"), (Kind.TIME, "SetTimeOfDay 12:00|DoExit"), (Kind.TIME, "DoExit"),
                           (Kind.TIME, "SetTimeOfDay 8:00"), (Kind.TYPED, "DoExit"), ("typed", "ListPlayers")):
            with self.subTest(text), self.assertRaises(Refused):
                ServerCommand(kind, text)
        self.assertNotIn("secret", repr(typed("ServerChat secret plan")))
        self.assertTrue(wipe_wild_dinos().saves_first)


class AnswerTests(unittest.TestCase):
    def test_the_empty_answer_is_no_answer_about_success(self):
        for raw in (NOTHING, b"", b" \n", b"Server received, But no response!!", b"server received, but no response"):
            self.assertEqual(shown_answer(raw), ("", False))

    def test_words_are_plain_limited_and_never_the_password(self):
        self.assertEqual(shown_answer(b"0. Anna, 76561198000000001\n \n"), ("0. Anna, 76561198000000001", False))
        text, cut = shown_answer(b"<b>x</b>\x07\x1b[0m \xff")
        self.assertTrue(text.startswith("<b>x</b>"))
        self.assertTrue(all(char.isprintable() for char in text))
        self.assertFalse(cut)
        text, cut = shown_answer(b"\n".join(b"line %d" % n for n in range(99)))
        self.assertEqual((len(text.split("\n")), cut), (server_commands.ANSWER_LINES, True))
        text, cut = shown_answer(b"x" * 9000)
        self.assertEqual((len(text), cut), (server_commands.ANSWER_CHARS, True))
        self.assertNotIn(PASSWORD, shown_answer(f"ServerAdminPassword={PASSWORD}".encode(), PASSWORD)[0])


class FakeArk:
    """A control port like ARK's on a free port of 127.0.0.1. ``answers``: command -> bytes, None (never answers) or
    a callable run before the answer; "close" as an answer hangs up after the command arrived."""

    def __init__(self, answers=None, password=PASSWORD):
        self.answers, self.password, self.got = answers or {}, password, []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.over = threading.Event()
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def close(self):
        self.over.set()
        self.server.close()
        self.thread.join(5)

    def serve(self):
        while not self.over.is_set():
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            with sock:
                try:
                    self.talk(sock)
                except (OSError, struct.error):
                    pass

    @staticmethod
    def read(sock):
        size, = struct.unpack("<i", sock.recv(4, socket.MSG_WAITALL))
        frame = sock.recv(size, socket.MSG_WAITALL)
        return (*struct.unpack_from("<ii", frame), frame[8:-2])

    @staticmethod
    def write(sock, ident, kind, body):
        sock.sendall(struct.pack("<iii", len(body) + 10, ident, kind) + body + b"\0\0")

    def talk(self, sock):
        ident, _, password = self.read(sock)
        good = password.decode() == self.password
        self.write(sock, ident if good else -1, 2, b"")
        if not good:
            return
        ident, _, body = self.read(sock)
        self.got.append(body.decode("utf-8"))
        answer = self.answers.get(self.got[-1], NOTHING)
        if callable(answer):
            answer = answer()
        if answer is None:
            self.over.wait(5)
        elif answer != "close":
            self.write(sock, ident, 0, answer)


class EngineCase(unittest.TestCase):
    """The real hosting engine on a world folder of its own, with the fake ARK as its server."""

    KEY = "a" * 32

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.world = World(self.KEY, "TheIsland", "Test Island", str(self.root / "install"))
        own_world_directory(self.world, allow_create=True)
        self.map = self.world.directory / "TheIsland.ark"
        self.map.write_bytes(b"old" * 1000)
        self.ark = FakeArk({"SaveWorld": self.save_map})
        self.addCleanup(self.ark.close)
        self.phases = []
        self.host = ArkHosting(self.root / "host.json", lambda evidence: self.phases.append(evidence.phase))
        self.host.worlds[self.KEY] = self.world
        self.host._write(run=Run(self.KEY, "b" * 32, Ports(29500, 29502, self.ark.port), 1.0, "protected", 481, 123.0,
                                 ready=True))
        self.process = Mock(pid=481)
        for name, value in (("_process", lambda run, world: self.process), ("_safe_firewall", lambda *a, **k: True),
                            ("_password", lambda run: PASSWORD), ("observe", self.look)):
            self.enterContext(patch.object(self.host, name, value))
        self.enterContext(patch.object(ark_hosting, "sockets_owned", return_value=True))
        self.enterContext(patch.object(ark_hosting, "SAVE_STABLE_SECONDS", 0.05))
        self.enterContext(patch.object(ark_hosting, "server_build", return_value=None))
        self.enterContext(patch.object(server_commands, "REPLY_SECONDS", 0.3))
        self.enterContext(patch.object(server_commands, "SLOW_REPLY_SECONDS", 0.3))
        self.look()

    def look(self):
        if self.process is None:
            self.host._write(run=None, last="The server closed.")
            self.host._emit(Phase.CRASHED)
        elif self.host.run is not None:
            self.host._emit(Phase.PLAYING, True)

    def save_map(self):
        time.sleep(0.02)
        self.map.write_bytes(b"new" * 1100)
        return b"World Saved"

    def send(self, command, **options):
        with self.assertLogs("sharever_connect.server_commands", logging.INFO) as logs:
            result = carry_out(self.host, command, **options)
        self.logged = "\n".join(logs.output)
        return result


class SendingTests(EngineCase):
    def test_a_wipe_saves_and_keeps_a_copy_before_it_goes_out(self):
        copies = []
        self.ark.answers["DestroyWildDinos"] = lambda: copies.extend(world_saves.snapshots(self.world)) or NOTHING
        result = self.send(wipe_wild_dinos())
        self.assertEqual(self.ark.got, ["SaveWorld", "DestroyWildDinos"])
        self.assertEqual([copy.reason for copy in copies], ["manual"], "the copy was there before the wipe")
        self.assertEqual((result.outcome, result.saved, result.answer), (Outcome.SILENT, True, ""))
        self.assertIsNotNone(self.host.run.saved_at)

    def test_no_proven_save_no_wipe(self):
        self.ark.answers["SaveWorld"] = b"World Saved"   # it says so, and writes nothing
        with patch.object(ark_hosting, "SAVE_TIMEOUT_SECONDS", 0.4):
            result = self.send(wipe_wild_dinos())
        self.assertEqual(result.outcome, Outcome.NOT_SAVED)
        self.assertIn("didn’t confirm the save", result.problem)
        self.assertEqual(self.ark.got, ["SaveWorld"])
        self.assertEqual(self.phases[-1], Phase.PLAYING, "the page doesn't stay on Saving")

    def test_no_backup_copy_no_wipe(self):
        with patch.object(world_saves, "take", side_effect=OSError("disk full")):
            result = self.send(typed("cheat DestroyAll Raptor_Character_BP_C"))
        self.assertEqual(result.outcome, Outcome.NOT_SAVED)
        self.assertIn("backup copy", result.problem)
        self.assertEqual(self.ark.got, ["SaveWorld"])

    def test_the_world_ending_in_the_middle_ends_the_command(self):
        def crash():
            self.process = None
            return b"World Saved"

        self.ark.answers["SaveWorld"] = crash
        result = self.send(wipe_wild_dinos())
        self.assertEqual(result.outcome, Outcome.NOT_SAVED)
        self.assertIn("closed before the save", result.problem)
        self.assertEqual(self.ark.got, ["SaveWorld"])
        self.assertEqual(self.send(typed("ListPlayers")).problem, server_commands.WORLD_GONE)

    def test_the_world_ending_after_its_save_gets_no_wipe(self):
        keep = self.host._snapshot

        def snapshot(*args):
            kept = keep(*args)
            self.process = None
            return kept

        with patch.object(self.host, "_snapshot", snapshot):
            result = self.send(wipe_wild_dinos())
        self.assertEqual((result.outcome, result.problem, result.saved),
                         (Outcome.NOT_SENT, server_commands.WORLD_GONE, True))
        self.assertEqual(self.ark.got, ["SaveWorld"])

    def test_a_quick_command_goes_out_once_without_a_save(self):
        self.ark.answers["ListPlayers"] = b"No Players Connected \n "
        result = self.send(typed("ListPlayers"))
        self.assertEqual((result.outcome, result.answer, result.saved),
                         (Outcome.ANSWERED, "No Players Connected", False))
        self.assertEqual(self.send(time_of_day("8:00")).outcome, Outcome.SILENT)
        self.assertEqual(self.ark.got, ["ListPlayers", "SetTimeOfDay 08:00"])

    def test_a_lost_answer_may_have_worked_and_is_never_tried_again(self):
        for answer in (None, "close", b"x" * 20000):   # silence, a hang-up, a frame Connect doesn't take
            with self.subTest(answer=str(answer)[:9]):
                self.ark.got.clear()
                self.ark.answers["SetTimeOfDay 08:00"] = answer
                self.assertEqual(self.send(time_of_day("08:00")).outcome, Outcome.LOST)
                self.assertEqual(self.ark.got, ["SetTimeOfDay 08:00"])
                if answer is None:   # this fake serves one caller at a time: a new one for the next answer
                    self.ark.close()
                    self.ark = FakeArk(self.ark.answers)
                    self.addCleanup(self.ark.close)
                    self.host.run = replace(self.host.run, ports=Ports(29500, 29502, self.ark.port))

    def test_what_never_reached_ark_was_not_sent(self):
        self.ark.password = "other"
        result = self.send(typed("ListPlayers"))
        self.assertEqual(result.outcome, Outcome.NOT_SENT)
        self.assertIn("didn’t accept Connect’s password", result.problem)
        self.ark.close()
        result = self.send(typed("ListPlayers"))
        self.assertEqual((result.outcome, result.problem), (Outcome.NOT_SENT, server_commands.UNREACHED))
        self.assertEqual(self.ark.got, [])

    def test_nothing_goes_to_a_world_that_loads_saves_stops_or_moved(self):
        ready = self.host.run
        for change in ({"ready": False}, {"exit_requested": True}):
            self.host.run = replace(ready, **change)
            self.assertEqual(self.send(typed("ListPlayers")).outcome, Outcome.NOT_SENT)
        self.host.run = ready
        for phase in (Phase.RUNNING, Phase.SAVING, Phase.STOPPING, Phase.ATTENTION):
            self.host._emit(phase, True)
            self.assertEqual(self.send(wipe_wild_dinos()).problem, server_commands.NOT_READY)
        self.look()
        moved = str(uuid.UUID(hex=self.KEY))
        self.host.run = replace(ready, studio_scope=Scope(moved, 1, 2))
        self.host.mark_superseded({moved: 2})
        self.assertIn("moved to another PC", self.send(typed("ListPlayers")).problem)
        self.assertEqual(self.ark.got, [])

    def test_closing_connect_during_the_save_leaves_the_world_alone(self):
        result = self.send(wipe_wild_dinos(), closed=lambda: True)
        self.assertEqual((result.outcome, self.ark.got), (Outcome.NOT_SAVED, []))
        result = self.send(wipe_wild_dinos(), closed=lambda: "SaveWorld" in self.ark.got)
        self.assertEqual((result.outcome, result.problem), (Outcome.NOT_SENT, server_commands.CLOSING))
        self.assertEqual(self.ark.got, ["SaveWorld"])

    def test_the_log_says_that_a_command_was_sent_and_how_it_ended_only(self):
        self.ark.answers["ServerChat secret plan"] = b"hidden reply"
        self.assertEqual(self.send(typed("ServerChat secret plan")).answer, "hidden reply")
        self.assertIn("Server command (typed): ARK answered", self.logged)
        with patch.object(self.host, "_command", side_effect=RuntimeError("ServerChat secret plan")):
            result = self.send(typed("ServerChat secret plan"))
        self.assertEqual(result.outcome, Outcome.NOT_SENT)
        for word in ("secret", "hidden", PASSWORD):
            self.assertNotIn(word, self.logged)
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"secret plan", path.read_bytes())


class RemoteTests(EngineCase):
    def test_no_command_from_sharever_app_reaches_a_typed_line(self):
        scope = Scope(str(uuid.UUID(hex=self.KEY)), 1, 2)
        self.host.run = replace(self.host.run, studio_scope=scope)
        for route in (lambda c: self.host.admin(scope, c), self.host.local_admin):
            with self.assertRaises(ValueError):
                route(typed("ListPlayers"))
        self.assertEqual(self.ark.got, [])
        source = Path(command_execution.__file__).read_text(encoding="utf-8")
        self.assertNotIn("server_commands", source)


class SubmitTests(EngineCase):
    """Through HostingJobs: on its own thread, one at a time, the answer on the UI thread."""

    def jobs(self):
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtWidgets import QApplication
        from sharever_connect.hosting_panel import HostingJobs
        self.app = QCoreApplication.instance() or QApplication([])
        with patch.object(HostingJobs, "initialize"):
            jobs = HostingJobs(SimpleNamespace(state=self.root), SimpleNamespace(busy=False))
            self.app.processEvents()
        jobs.engine = self.host
        self.addCleanup(jobs.close)
        return jobs

    def pump(self, until, longest=5):
        end = time.monotonic() + longest
        while not until() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(until())

    def test_one_at_a_time_off_the_ui_thread(self):
        jobs, seen, gate = self.jobs(), [], threading.Event()
        self.ark.answers["ListPlayers"] = lambda: gate.wait(5) and b"No Players Connected"
        with patch.object(server_commands, "REPLY_SECONDS", 5):
            began = time.perf_counter()
            self.assertTrue(server_commands.submit(jobs, typed("ListPlayers"),
                                                   lambda result: seen.append((result, threading.current_thread()))))
            self.assertLess(time.perf_counter() - began, 0.05)
            self.assertTrue(jobs.busy)
            self.assertFalse(server_commands.submit(jobs, typed("ListPlayers"), seen.append))
            self.assertFalse(jobs.save())
            gate.set()
            self.pump(lambda: seen and not jobs.busy)
        self.assertEqual(seen[0][0].answer, "No Players Connected")
        self.assertIs(seen[0][1], threading.current_thread())
        self.assertEqual(self.ark.got, ["ListPlayers"])

    def test_closing_in_the_middle_ends_soon_and_calls_nobody(self):
        jobs, seen = self.jobs(), []
        self.ark.answers["ListPlayers"] = None
        self.assertTrue(server_commands.submit(jobs, typed("ListPlayers"), seen.append))
        began = time.monotonic()
        jobs.close()
        self.assertLess(time.monotonic() - began, 4)
        self.app.processEvents()
        self.assertEqual(seen, [])
        self.assertFalse(server_commands.submit(jobs, typed("ListPlayers"), seen.append))

    def test_only_a_checked_command_is_taken(self):
        with self.assertRaises(ValueError):
            server_commands.submit(self.jobs(), "ListPlayers", lambda result: None)


if __name__ == "__main__":
    unittest.main()
