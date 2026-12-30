"""Two trial apps on one PC, driverless (no network card), each with its own folder and port; needs SHAREVER_NETD."""

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from sharever_connect.components import apply_theme
from tests.layout_fit import problems

from .engine import Engine, read_code
from .room import CONNECTING, DIRECT, IDLE, ON, SILENT
from .trial import Friends, SwapCodes, TrialRoom, TrialWindow

NETD = os.environ.get("SHAREVER_NETD", "")


def code_of(name="Bea", key=b"k" * 32, **more):
    value = {"v": 1, "n": name, "k": base64.b64encode(key).decode(), "e": ["10.0.0.9:51899"], **more}
    return "SHN1." + base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def until(self, what, seconds=20):
        end = time.monotonic() + seconds
        while not what():
            self.app.processEvents()
            time.sleep(0.01)
            self.assertLess(time.monotonic(), end, "it took too long")

    def room(self, port=51901, program="/nowhere"):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        engine = Engine(program, folder.name, ("--relay=", "--no-stun", "--mode", "mirror", "--port", str(port),
                                              "--public", f"127.0.0.1:{port}"))
        room = TrialRoom(engine, Friends(Path(folder.name) / "friends.json"))
        self.addCleanup(engine.close)
        return room


class CodeTests(Base):
    def test_only_whole_codes_are_read(self):
        good = code_of()
        self.assertEqual(read_code(f"  {good[:40]}\n{good[40:]} ")[0], "Bea")   # broken over lines by a chat
        for bad in ("", "SHN1.", good[:-9], good[5:], code_of(key=b"short"), code_of(v=2), code_of(name=5), "SHN1.é"):
            self.assertIsNone(read_code(bad), bad)

    def test_a_new_code_takes_the_old_ones_place(self):
        room = self.room()
        self.assertTrue(room.add(code_of()))
        self.assertTrue(room.add(code_of(e=["10.0.0.7:51899"])))
        self.assertTrue(room.add(code_of("Alex", b"a" * 32)))
        self.assertFalse(room.add("hello"))
        self.assertEqual([one.label for one in room.friends], ["Alex", "Bea"])
        again = Friends(room.known.path)
        self.assertEqual([one.label for one in again.people()], ["Alex", "Bea"])
        self.assertIn("10.0.0.7", base64.urlsafe_b64decode(again.codes[room.friends[1].user_id][1][5:] + "==").decode())

    def test_a_missing_engine_is_said(self):
        room = self.room()
        room.engine.start()
        self.until(lambda: room.problem is not None)
        self.assertIn("couldn’t start", room.problem.text)
        self.assertEqual(room.state, IDLE)

    def test_every_game_has_its_picture(self):
        from .art import Scene
        from .games import GAMES, OTHER
        for game in (*GAMES, OTHER):
            self.assertGreaterEqual(Scene(game.key).whole.width(), 900, game.key)

    def test_nothing_is_cut(self):
        room = self.room()
        window = TrialWindow(room)
        window.show()
        for size in ((720, 560), (1080, 860), (1920, 1000)):
            window.resize(*size)
            for people in ((), (code_of("A very long name of a PC in the living room"), code_of("Alex", b"a" * 32))):
                for code in people:
                    room.add(code)
                self.until(lambda: True)
                for _ in range(10):
                    self.app.processEvents()
                self.assertEqual(problems(window), [], size)
        dialog = SwapCodes(window, room)
        dialog.show()
        dialog.field.setText("SHN1.x")
        for _ in range(10):
            self.app.processEvents()
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(problems(dialog), [])
        dialog.field.setText(code_of("Dani", b"d" * 32))
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.accept()
        self.assertIn("Dani", [one.label for one in room.friends])
        window.close()


@unittest.skipUnless(NETD, "SHAREVER_NETD names no engine")
class TwoPcTests(Base):
    def pair(self):
        one, two = self.room(51901, NETD), self.room(51902, NETD)
        for room in (one, two):
            room.engine.start()
        self.until(lambda: one.code and two.code)
        self.assertTrue(one.add(two.code) and two.add(one.code))
        return one, two

    def test_connect_leave_and_connect_again(self):
        one, two = self.pair()
        for _ in range(2):
            for room in (one, two):
                room.connect_with(room.friends)
                self.assertEqual(room.state, CONNECTING)
            try:
                self.until(lambda: one.state == ON and two.state == ON, 40)
            except AssertionError:
                for room in (one, two):
                    print(room.state, room.seats, room.engine.ready, room.engine.waiting, *room.engine.log[-40:], sep="\n  ")
                raise
            self.assertEqual(one.seats[0].link, DIRECT)
            self.assertEqual(one.seats[0].address, two.address)
            for room in (one, two):
                room.leave()
                self.assertEqual(room.state, IDLE)
            self.until(lambda: one.engine.ready and two.engine.ready)
            self.assertIsNone(one.problem or two.problem)

    def test_a_friend_who_does_not_answer_is_named_and_can_come_later(self):
        one, two = self.pair()
        one.connect_with(one.friends)
        self.until(lambda: one.problem is not None, 60)
        self.assertEqual(one.seats[0].link, SILENT)
        two.connect_with(two.friends)
        self.until(lambda: one.state == ON, 40)
        self.assertIsNone(one.problem)


@unittest.skipUnless(os.environ.get("SHAREVER_TRY_FIREWALL"), "changes this PC's firewall")
class FirewallTests(Base):
    def shell(self, words):
        return subprocess.run(["powershell.exe", "-NoProfile", "-Command", words], capture_output=True, text=True,
                              check=True).stdout.strip()

    def test_allow_switches_the_games_block_rule_off(self):
        game = socket.create_server(("0.0.0.0", 0))
        self.addCleanup(game.close)
        path = getattr(sys, "_base_executable", sys.executable)   # the game: this very Python
        for name, action in (("LAN try block", "Block"), ("LAN try allow", "Allow")):
            self.shell(f"New-NetFirewallRule -DisplayName '{name}' -Program '{path}' -Direction Inbound -Action {action}")
            self.addCleanup(self.shell, f"Remove-NetFirewallRule -DisplayName '{name}'")
        room = self.room()
        room.got_door(game.getsockname()[1], True)
        room.fix(room.problem)
        self.until(lambda: room.problem is None or room.problem.key == "seen", 60)
        self.assertIsNone(room.problem)
        self.assertEqual(self.shell("(Get-NetFirewallRule -DisplayName 'LAN try block').Enabled"), "False")
        self.assertEqual(self.shell("(Get-NetFirewallRule -DisplayName 'LAN try allow').Enabled"), "True")


if __name__ == "__main__":
    unittest.main()
