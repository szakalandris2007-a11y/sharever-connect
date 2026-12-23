"""Found with the first big modded world (23 Dec): ARK answers a save only once it is written, stands still
meanwhile, may close late, and leaves a world's password in the settings file all worlds share."""
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import ark_hosting, ark_local_protocol
from sharever_connect.ark_hosting import RCON_GRACE_S, STOP_SAVED, WORLD_SILENT, ArkHosting, Phase
from sharever_connect.ark_local_protocol import GameQuery, LocalOperation, NoReply, execute_local
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.preparation_io import PrepareError
from sharever_connect.world_access import Access, file_password
from tests import test_world_saves
from tests.test_many_mods_ready import HostCase


class SlowArk:
    """A control port that answers a command after ``wait`` seconds (None: never)."""

    def __init__(self, case, wait):
        self.wait, self.commands = wait, []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.done = threading.Event()
        case.addCleanup(self.server.close)
        case.addCleanup(self.done.set)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        sock, _ = self.server.accept()
        with sock:
            for first in (True, False):
                length, = struct.unpack("<i", sock.recv(4, socket.MSG_WAITALL))
                frame = sock.recv(length, socket.MSG_WAITALL)
                number, _kind = struct.unpack_from("<ii", frame)
                body = b"" if first else b"World Saved"
                if not first:
                    self.commands.append(frame[8:-2])
                    if self.wait is None:
                        self.done.wait(20)
                        return
                    time.sleep(self.wait)
                sock.sendall(struct.pack("<iii", len(body) + 10, number, 2 if first else 0) + body + b"\0\0")
            self.done.wait(5)


class SlowAnswerTests(unittest.TestCase):
    def test_a_save_that_takes_longer_than_a_command_is_waited_for(self):
        ark = SlowArk(self, 4)   # every other command gives up after 3 seconds
        execute_local(ark.port, "a" * 48, LocalOperation.SAVE)
        self.assertEqual(len(ark.commands), 1, "sent once")

    def test_no_answer_to_a_save_is_told_apart(self):
        with patch.object(ark_local_protocol, "SAVE_REPLY_SECONDS", 0):
            with self.assertRaises(NoReply):
                execute_local(SlowArk(self, None).port, "a" * 48, LocalOperation.SAVE)


class SilentSaveTests(test_world_saves.SafeStopTests):
    locals().update({n: None for n in dir(test_world_saves.SafeStopTests) if n.startswith("test_")})

    @staticmethod
    def silent(inner, run, world, operation):
        inner(run, world, operation)
        if operation is LocalOperation.SAVE:
            raise NoReply("silent")

    def test_without_an_answer_the_files_decide(self):
        inner = self.command
        self.command = lambda run, world, operation, **rest: self.silent(inner, run, world, operation)
        self.stop()
        self.assertIsNone(self.host.run)
        self.assertTrue(self.host.saved_stop)

    def test_without_an_answer_and_without_a_new_save_nothing_is_claimed(self):
        self.on_save = lambda: None
        inner = self.command
        self.command = lambda run, world, operation, **rest: self.silent(inner, run, world, operation)
        with self.assertRaisesRegex(PrepareError, "didn’t confirm a full save"):
            self.stop()
        self.assertEqual(self.commands, [LocalOperation.SAVE], "never told to exit")
        self.assert_not_saved_and_stopped()


class SilentWorldTests(HostCase):
    def test_a_loaded_world_that_goes_quiet(self):
        self.look()
        self.assertIs(self.host.evidence.phase, Phase.READY)
        now = time.monotonic()
        self.query.side_effect = TimeoutError()
        self.command.side_effect = TimeoutError()
        with patch.object(ark_hosting.time, "monotonic", lambda: now + self.later):
            for self.later in (1, 30, RCON_GRACE_S - 5):
                evidence = self.look()
                self.assertIs(evidence.phase, Phase.READY, "ARK stands still while it saves")
                self.assertIsNotNone(evidence.join_target)
            self.later = RCON_GRACE_S + 5
            evidence = self.look()
            self.assertIs(evidence.phase, Phase.ATTENTION)
            self.assertEqual(evidence.message, WORLD_SILENT)
            self.assertFalse(evidence.loading, "Save and stop is offered")
            self.query.side_effect = self.command.side_effect = None
            self.later = RCON_GRACE_S + 15
            self.assertIs(self.look().phase, Phase.READY)

    def test_a_long_note_never_makes_the_record_unreadable(self):
        self.host._write(run=None, last="x" * 700)
        again = ArkHosting(self.root / "host.json", lambda _: None)
        again.restore()
        self.assertIn(self.world.key, again.worlds)

    def late_close(self, written):
        folder = own_world_directory(self.world, allow_create=True) or self.world.directory
        (folder / "Ragnarok.ark").write_bytes(b"final save")
        os.utime(folder / "Ragnarok.ark", (written, written))
        self.host._write(run=replace(self.host.run, exit_requested=True))
        self.host._process.return_value = None
        with patch.object(self.host, "_snapshot") as keep:
            self.look()
        return keep

    def test_a_close_that_took_longer_than_the_wait_keeps_the_final_save(self):
        keep = self.late_close(time.time())
        self.assertIs(self.host.evidence.phase, Phase.STOPPED)
        self.assertIn(STOP_SAVED, self.host.evidence.message)
        self.assertEqual(keep.call_args.args[1], "pre-stop")

    def test_a_late_close_without_a_new_save_claims_none(self):
        keep = self.late_close(time.time() - 9000)
        self.assertFalse(keep.called)
        self.assertNotIn(STOP_SAVED, self.host.evidence.message)

    def test_a_late_close_with_an_error_claims_none(self):
        self.host.child = SimpleNamespace(poll=lambda: 3)
        self.late_close(time.time())
        self.assertNotIn(STOP_SAVED, self.host.evidence.message)


class LeftoverPasswordTests(unittest.TestCase):
    TEXT = ("[ServerSettings]\r\nServerPassword=Raptor-42\r\nMaxTamedDinos=5000\r\nserverpassword=second\r\n"
            "[SessionSettings]\r\nSessionName=Mine\r\nServerPassword=not here\r\n")

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.host = ArkHosting(self.root / "host.json", lambda _: None)
        self.world = World("a" * 32, "Ragnarok", "Open", str(self.root / "install"), studio=True)
        self.file = self.world.server / "ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(self.TEXT.encode())
        self.copy = self.file.with_name("GameUserSettings.before-password-removed.ini")

    def test_another_worlds_password_goes_and_every_other_byte_stays(self):
        with patch.object(self.host, "access", SimpleNamespace(knows=lambda word: word == "Raptor-42")):
            self.host._drop_old_password(self.world)
        self.assertEqual(self.file.read_bytes().decode(), self.TEXT.replace("ServerPassword=Raptor-42\r\n", "")
                         .replace("serverpassword=second\r\n", ""))
        self.assertEqual(file_password(self.file), "")
        self.assertFalse(self.copy.exists())

    def test_one_connect_doesnt_know_leaves_a_copy(self):
        with patch.object(self.host, "access", SimpleNamespace(knows=lambda word: False)), \
                self.assertLogs("sharever_connect.ark_hosting", "WARNING") as logs:
            self.host._drop_old_password(self.world)
        self.assertEqual(self.copy.read_bytes(), self.TEXT.encode())
        self.assertNotIn("Raptor-42", "".join(logs.output))

    def test_a_file_without_one_isnt_written(self):
        self.file.write_bytes(b"[ServerSettings]\r\nRCONPort=1\r\n")
        with patch.object(ark_hosting, "edit_server_settings") as edit:
            self.host._drop_old_password(self.world)
        self.assertFalse(edit.called)
        self.file.unlink()
        self.host._drop_old_password(self.world)

    def test_the_passwords_connect_knows(self):
        store = self.host.access
        store.set("b" * 32, Access(password="Raptor-42"))
        self.assertTrue(store.knows("Raptor-42"))
        self.assertFalse(store.knows("other"))


if __name__ == "__main__":
    unittest.main()
