"""Go back to an earlier save (Part F): who was playing at each timed or manual save, the Backups rows with the local
time, the reason, "N playing" and Go back to this save, the owner and stopped-world rules, the question, the step that
keeps the current save first, and the copy gone back to being the newest (highest seq) so nothing older overwrites
it. The backups are read off the UI thread."""

import json
import logging
import os
import shutil
import tempfile
import unittest
from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting, Ports, Run
from sharever_connect.ark_local_protocol import LocalOperation, Roster, execute_local
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.preparation_io import PrepareError
from tests import test_ui
from tests.test_handover import KEY, WORLD_ID

UTC = timezone.utc
LOCAL = "e" * 32
MAP = b"m" * 1000


def write(world, name, data):
    path = world.directory / name
    path.write_bytes(data)
    return path


def fake(seq, reason, created, size=2 * 1024**2, held=False, players=None):
    return world_saves.Snapshot(seq, seq - 1 or None, created.isoformat().replace("+00:00", "Z"), reason,
                                "TheIsland", None, size, (), Path("x"), held=held, players=players)


class Base(unittest.TestCase):
    studio = False

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        if self.studio:
            self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "install"), has_verified_save=True,
                               studio=True, managed_epoch=4, session_name="Crew Island")
        else:
            self.world = World(LOCAL, "TheIsland", "The Island", str(self.root / "install"), has_verified_save=True)
        own_world_directory(self.world, allow_create=True)
        write(self.world, "TheIsland.ark", MAP)
        write(self.world, "76561198000000001.arkprofile", b"p" * 100)
        self.observed = []
        self.host = ArkHosting(self.root / "host.json", self.observed.append)
        self.host.worlds[self.world.key] = self.world

    def snapshots(self):
        return world_saves.snapshots(self.world)

    def unlocked(self):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(patch("sharever_connect.ark_hosting.install_lock", side_effect=lambda _: nullcontext()))
        stack.enter_context(patch("sharever_connect.ark_hosting.uses_executable", return_value=False))
        return stack


# 1. Who was playing ---------------------------------------------------------------------------------------------

class RosterTests(unittest.TestCase):
    def ask(self, payload):
        connection = Mock()
        connection.__enter__ = Mock(return_value=connection)
        connection.__exit__ = Mock(return_value=False)
        with (patch("sharever_connect.ark_local_protocol.socket.create_connection", return_value=connection),
              patch("sharever_connect.ark_local_protocol.secrets.randbelow", return_value=1),
              patch("sharever_connect.ark_local_protocol._receive", side_effect=[(2, 2, b""), (3, 0, payload)])):
            return execute_local(29001, "placeholder", LocalOperation.PLAYERS)

    def test_the_same_player_list_gives_the_count_and_the_names(self):
        roster = self.ask("0. Anna, 76561198000000001\n1. Bj\u00f6rn, the Tall, 76561198000000002".encode("utf-8"))
        self.assertIsInstance(roster, Roster)
        self.assertEqual(roster, 2)
        self.assertEqual(min(5, roster), 2)
        self.assertEqual(f"{roster}", "2")
        self.assertEqual(repr(roster), "2", "it prints as the count only, never the names")
        self.assertEqual(roster.people, ({"steamId": "76561198000000001", "name": "Anna"},
                                         {"steamId": "76561198000000002", "name": "Bj\u00f6rn, the Tall"}))
        self.assertEqual(roster.names, ("Anna", "Bj\u00f6rn, the Tall"))

    def test_nobody_online(self):
        roster = self.ask(b"No Players Connected")
        self.assertEqual((roster, roster.names), (0, ()))

    def test_names_are_capped_and_plain(self):
        rows = [f"{index}. {'x' * 90}\x07, 7656119800000{index:04d}" for index in range(80)]
        roster = self.ask("\n".join(rows).encode("utf-8"))
        self.assertEqual(roster, 80)
        self.assertEqual(len(roster.names), 70)
        self.assertTrue(all(len(name) == 64 and name.isprintable() for name in roster.names))


class ManifestPlayersTests(Base):
    def test_a_copy_notes_the_names_and_older_copies_have_none(self):
        old, _ = world_saves.take(self.world, "manual")
        self.assertIsNone(old.players)
        self.assertNotIn("players", json.loads((old.path / "manifest.json").read_text()))
        write(self.world, "TheIsland.ark", MAP + b"1")
        noted, _ = world_saves.take(self.world, "automatic", players=("Anna", "Ben"))
        self.assertEqual(noted.players, ("Anna", "Ben"))
        self.assertEqual(json.loads((noted.path / "manifest.json").read_text())["players"], ["Anna", "Ben"])
        write(self.world, "TheIsland.ark", MAP + b"2")
        empty, _ = world_saves.take(self.world, "manual", players=())
        self.assertEqual(empty.players, ())
        world_saves._MANIFESTS.clear()
        self.assertEqual([item.players for item in self.snapshots()], [None, ("Anna", "Ben"), ()])

    def test_names_are_capped_when_written_and_when_read(self):
        names = [f"Player {index} " + "y" * 80 for index in range(90)]
        snapshot, _ = world_saves.take(self.world, "manual", players=names)
        self.assertEqual(len(snapshot.players), world_saves.PLAYERS_KEPT)
        self.assertTrue(all(len(name) <= world_saves.PLAYER_NAME_LIMIT for name in snapshot.players))
        self.assertEqual(world_saves.player_names(["a\nb\x00", "  ", "ok"]), ("ab", "ok"))
        self.assertIsNone(world_saves.player_names("Anna"))
        self.assertIsNone(world_saves.player_names(["Anna", 3]))

    def test_a_manifest_with_bad_players_still_reads(self):
        snapshot, _ = world_saves.take(self.world, "manual")
        path = snapshot.path / "manifest.json"
        data = json.loads(path.read_text())
        data["players"] = {"not": "a list"}
        path.write_text(json.dumps(data))
        world_saves._MANIFESTS.clear()
        listed = self.snapshots()
        self.assertEqual([item.seq for item in listed], [snapshot.seq])
        self.assertIsNone(listed[0].players)


class EnginePlayersTests(Base):
    def setUp(self):
        super().setUp()
        self.run = Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0)
        self.host._write(run=self.run)

    def stamp(self):
        from sharever_connect.ark_worlds import save_stamp
        return save_stamp(self.world)

    def test_timed_and_manual_saves_note_the_latest_player_list(self):
        self.host._online = (self.run.nonce, ("Anna", "Ben"))
        records = []
        handler = logging.Handler()
        handler.emit = records.append
        logging.getLogger().addHandler(handler)
        self.addCleanup(logging.getLogger().removeHandler, handler)
        previous = logging.getLogger().level
        logging.getLogger().setLevel(logging.DEBUG)
        self.addCleanup(logging.getLogger().setLevel, previous)
        self.assertTrue(self.host._snapshot(self.world, "automatic", self.stamp()))
        self.assertEqual(self.snapshots()[-1].players, ("Anna", "Ben"))
        write(self.world, "TheIsland.ark", MAP + b"m")
        self.assertTrue(self.host._snapshot(self.world, "manual", self.stamp()))
        self.assertEqual(self.snapshots()[-1].players, ("Anna", "Ben"))
        logged = " ".join(record.getMessage() for record in records)
        self.assertNotIn("Anna", logged)
        self.assertNotIn("Ben", logged)

    def test_other_kinds_and_another_run_note_nobody(self):
        self.host._online = (self.run.nonce, ("Anna",))
        self.host._snapshot(self.world, "autosave", self.stamp())
        self.assertIsNone(self.snapshots()[-1].players)
        write(self.world, "TheIsland.ark", MAP + b"x")
        self.host._snapshot(self.world, "pre-stop", self.stamp())
        self.assertIsNone(self.snapshots()[-1].players)
        self.host._online = ("c" * 32, ("Anna",))   # a list from an earlier run
        write(self.world, "TheIsland.ark", MAP + b"y")
        self.host._snapshot(self.world, "manual", self.stamp())
        self.assertIsNone(self.snapshots()[-1].players)

    def test_the_watch_keeps_the_names_from_the_query_it_already_makes(self):
        # The engine asks ARK once per watch turn (LocalOperation.PLAYERS); the Roster it gets is kept, no other ask.
        asked = []

        def command(run, world, operation, **_):
            asked.append(operation)
            return Roster(2, ("Anna", "Ben"), people)
        people = ({"steamId": "76561190000000001", "name": "Anna"}, {"steamId": "76561190000000002", "name": "Ben"})
        from sharever_connect.ark_local_protocol import GameQuery
        with (patch.object(self.host, "_command", command), patch.object(self.host, "_process", return_value=Mock()),
              patch.object(self.host, "_safe_firewall", return_value=True),
              patch.object(self.host, "_shown", return_value=True),
              patch.object(self.host, "_query", return_value=GameQuery("x", "TheIsland", 5)),
              patch.object(self.host, "_automatic") as automatic,
              patch.object(self.host, "_reachability", return_value={}),
              patch("sharever_connect.ark_hosting.unthrottle")):
            self.host.run = self.run
            self.host._unthrottled = self.run.nonce
            self.assertIsNone(self.host.players_here(), "not known before the first look")
            self.host.observe()
            self.assertEqual(self.host.players_here(), list(people), "what every page lists")
            change = self.host.evidence.people_change
            self.host.observe()
            self.assertEqual(self.host.evidence.people_change, change, "the same two")
            people = tuple({**player, "name": player["name"] + "x"} for player in people)
            self.host.observe()
            self.assertNotEqual(self.host.evidence.people_change, change, "as many, but other people")
            self.host._write(run=replace(self.run, nonce="c" * 32))
            self.assertIsNone(self.host.players_here(), "a list from an earlier run")
        self.assertEqual(asked, [LocalOperation.PLAYERS] * 3)
        self.assertEqual(self.host._online, (self.run.nonce, ("Anna", "Ben")))
        players = automatic.call_args[0][2]
        self.assertEqual(players, 2)
        self.assertIs(type(players), int, "the count goes on as a plain number")


# 3. Go back: the step ---------------------------------------------------------------------------------------------

class GoBackTests(Base):
    def test_it_puts_the_copy_back_keeps_the_current_save_first_and_makes_it_the_newest(self):
        old, _ = world_saves.take(self.world, "manual")
        write(self.world, "TheIsland.ark", MAP + b"later")
        later, _ = world_saves.take(self.world, "automatic")
        write(self.world, "TheIsland.ark", MAP + b"dino died")   # saved by ARK, not copied yet
        with self.unlocked():
            self.host.go_back(self.world.key, old.seq)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), MAP)
        items = self.snapshots()
        before = [item for item in items if item.reason == "pre-restore"]
        self.assertEqual(len(before), 1)
        self.assertFalse(before[0].held)
        self.assertEqual((before[0].path / "TheIsland.ark").read_bytes(), MAP + b"dino died")
        newest = items[-1]
        self.assertEqual(newest.reason, "go-back")
        self.assertGreater(newest.seq, max(item.seq for item in items[:-1]))
        self.assertEqual((newest.path / "TheIsland.ark").read_bytes(), MAP)
        self.assertTrue(newest.source_matches(__import__("sharever_connect.ark_worlds", fromlist=["x"])
                                              .save_stamp(self.world)))
        self.assertIsNone(world_saves.check_live(self.world), "the next start doesn't think it went back by itself")
        self.assertIn(later.seq, [item.seq for item in items])

    def test_when_the_current_save_is_a_copy_already_that_copy_is_its_backup(self):
        old, _ = world_saves.take(self.world, "manual")
        write(self.world, "TheIsland.ark", MAP + b"later")
        later, _ = world_saves.take(self.world, "automatic")
        with self.unlocked():
            self.host.go_back(self.world.key, old.seq)
        items = self.snapshots()
        self.assertEqual([item.reason for item in items], ["manual", "automatic", "go-back"])
        self.assertEqual((items[1].path / "TheIsland.ark").read_bytes(), MAP + b"later")
        self.assertGreater(items[-1].seq, later.seq)

    def test_a_held_copy_cant_be_chosen(self):
        world_saves.take(self.world, "manual")
        write(self.world, "TheIsland.ark", MAP[:10])
        with self.assertLogs("sharever_connect.world_saves", "WARNING"):
            held, _ = world_saves.take(self.world, "automatic")
        self.assertTrue(held.held)
        with self.unlocked(), self.assertRaises(PrepareError):
            self.host.go_back(self.world.key, held.seq)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), MAP[:10])

    def test_only_while_the_world_is_stopped(self):
        old, _ = world_saves.take(self.world, "manual")
        write(self.world, "TheIsland.ark", MAP + b"later")
        self.host._write(run=Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 1.0))
        with self.unlocked(), self.assertRaisesRegex(PrepareError, "busy"):
            self.host.go_back(self.world.key, old.seq)
        self.host._write(run=None)
        with patch("sharever_connect.ark_hosting.install_lock", side_effect=lambda _: nullcontext()), \
                patch("sharever_connect.ark_hosting.uses_executable", return_value=True), \
                self.assertRaisesRegex(PrepareError, "Stop your world"):
            self.host.go_back(self.world.key, old.seq)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), MAP + b"later")

    def test_a_copy_that_cant_be_kept_again_still_goes_back(self):
        old, _ = world_saves.take(self.world, "manual")
        write(self.world, "TheIsland.ark", MAP + b"later")
        real = world_saves.take

        def take(world, reason, **kwargs):
            if reason == "go-back":
                raise PrepareError("There isn’t enough free space.")
            return real(world, reason, **kwargs)
        with self.unlocked(), patch("sharever_connect.ark_hosting.world_saves.take", take), \
                self.assertLogs("sharever_connect.ark_hosting", "WARNING"):
            self.host.go_back(self.world.key, old.seq)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), MAP)
        self.assertIn("Press Save once it runs", self.observed[-1].message)

    def test_the_hosting_step(self):
        from sharever_connect.hosting_panel import HostingJobs
        engine = Mock()
        submitted = []
        jobs = SimpleNamespace(preparation=SimpleNamespace(busy=False), active=lambda: False, engine=engine,
                               went_back=Mock(),
                               submit=lambda work, action=False: submitted.append((work, action)) or True)
        self.assertTrue(HostingJobs.go_back(jobs, "k", 3))
        engine.go_back.assert_not_called()          # off the UI thread: the step runs it
        work, action = submitted[0]
        self.assertTrue(action)
        work()
        engine.go_back.assert_called_once_with("k", 3)
        jobs.went_back.emit.assert_called_once_with("k", engine.go_back.return_value)
        for active in (True, None):
            jobs.active = lambda value=active: value
            self.assertFalse(HostingJobs.go_back(jobs, "k", 3))
        jobs.active, jobs.preparation.busy = (lambda: False), True
        self.assertFalse(HostingJobs.go_back(jobs, "k", 3))
        self.assertEqual(len(submitted), 1)


# 4. The copy gone back to is the newest --------------------------------------------------------------------------

class NewestAfterGoingBackTests(Base):
    studio = True

    def test_seq_stays_monotonic_after_a_restore_and_the_next_save_carries_the_restored_content(self):
        first, _ = world_saves.take(self.world, "manual")
        for step in range(3):
            write(self.world, "TheIsland.ark", MAP + bytes([65 + step]) * 10)
            world_saves.take(self.world, "automatic")
        write(self.world, "TheIsland.ark", MAP + b"not copied yet")
        highest = max(item.seq for item in self.snapshots())
        world_saves.restore(self.world, first.seq)
        after = max(item.seq for item in self.snapshots())
        self.assertGreater(after, highest, "the pre-restore copy is above every copy")
        # Even with the sequence file gone, folder names keep numbers unique.
        (world_saves.root(self.world) / "sequence.json").unlink()
        nxt, created = world_saves.take(self.world, "manual")
        self.assertTrue(created)
        self.assertGreater(nxt.seq, max(item.seq for item in self.snapshots() if item.seq != nxt.seq))
        self.assertEqual(world_saves.last_seq(self.world), nxt.seq)
        package = world_handoff.export_package(self.world, self.snapshots()[-1], self.root / "out", world_id=WORLD_ID,
                                               host_epoch=4)
        self.assertEqual(package.seq, nxt.seq)
        self.assertEqual(self.packed_map(package), MAP, "the next package carries the save gone back to")

    def test_going_back_makes_the_save_gone_back_to_the_next_package(self):
        first, _ = world_saves.take(self.world, "manual")
        write(self.world, "TheIsland.ark", MAP + b"undone")
        world_saves.take(self.world, "automatic")
        write(self.world, "TheIsland.ark", MAP + b"undone, saved again")
        with self.unlocked():
            self.host.go_back(self.world.key, first.seq)
        newest = self.snapshots()[-1]
        self.assertEqual(newest.reason, "go-back")
        package = world_handoff.export_package(self.world, newest, self.root / "out", world_id=WORLD_ID, host_epoch=4)
        self.assertEqual(self.packed_map(package), MAP)
        self.assertEqual(package.seq, world_saves.last_seq(self.world))
        # A crew PC holding the undone copy can't send it back over this one: its seq is lower.
        undone = [item for item in self.snapshots() if item.reason == "pre-restore"][0]
        self.assertLess(undone.seq, package.seq)

    @unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
    def test_replication_packs_the_save_gone_back_to_not_the_undone_one(self):
        from sharever_connect.replication import ReplicaSender
        from tests.test_crew_hosting import run_now
        from tests.test_damaged_save import Offers, evidence
        first, _ = world_saves.take(self.world, "autosave")
        engine = SimpleNamespace(run=SimpleNamespace(world=KEY), worlds={KEY: self.world},
                                 _epoch_retired=lambda world_id, epoch: False, web_deleted=lambda world: False)
        clock = [0.0]
        sender = ReplicaSender(engine, Offers(), self.root / "sent", run_now, now=lambda: clock[0])
        sender.recovered = True
        sender.tick(evidence(True, "PLAYING"))
        write(self.world, "TheIsland.ark", MAP + b"undone")
        world_saves.take(self.world, "automatic")
        with self.unlocked():
            self.host.go_back(self.world.key, first.seq)
        engine.run = None
        for _ in range(3):
            clock[0] += 5
            sender.tick(evidence(False, "STOPPED"))
        newest = self.snapshots()[-1]
        self.assertEqual(sender.packed[WORLD_ID], (4, newest.seq))
        package = world_handoff.read_package(sender.paths[WORLD_ID])
        self.assertEqual(self.packed_map(package), MAP)

    def packed_map(self, package):
        import zipfile
        with zipfile.ZipFile(package.path) as archive:
            name = next(item for item in archive.namelist() if item.casefold().endswith("theisland.ark"))
            return archive.read(name)


# 2 and 3. The rows, the question and the rules -------------------------------------------------------------------

class RowsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def rows(self, items, **options):
        from PySide6.QtWidgets import QVBoxLayout, QWidget
        from sharever_connect.views.worlds import backup_rows
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        chosen = []
        buttons = backup_rows(QVBoxLayout(holder), items, options.pop("reason", ""), chosen.append, **options)
        return holder, buttons, chosen

    def texts(self, holder):
        from PySide6.QtWidgets import QLabel
        return [item.text() for item in holder.findChildren(QLabel)]

    def test_a_row_shows_the_local_time_the_reason_who_played_and_go_back(self):
        from PySide6.QtCore import Qt
        from sharever_connect.views.damaged_save import copy_clock
        made = datetime.now(UTC) - timedelta(minutes=30)
        holder, buttons, chosen = self.rows([fake(4, "automatic", made, players=("Anna", "Ben", "Cid"))])
        clock, _ = copy_clock(made.isoformat())
        texts = self.texts(holder)
        self.assertIn(f"{clock} · Timed save", texts)
        self.assertIn("3 playing · Anna, Ben, Cid", texts)
        self.assertIn("30 min ago · 2 MB", texts)
        self.assertEqual([b.text() for b in buttons], ["Go back to this save"])
        self.assertEqual(buttons[0].focusPolicy(), Qt.FocusPolicy.NoFocus)
        buttons[0].click()
        self.assertEqual(chosen, [4])

    def test_reasons_are_short_words(self):
        from sharever_connect.views.worlds import REASONS, backup_title
        made = datetime(2026, 12, 21, 14, 5, tzinfo=UTC)
        words = {reason: backup_title(fake(1, reason, made)).split(" · ", 1)[1] for reason in world_saves.REASONS}
        self.assertEqual(words["automatic"], "Timed save")
        self.assertEqual(words["autosave"], "ARK autosave")
        self.assertEqual(words["manual"], "Manual save")
        self.assertEqual(words["pre-stop"], "Before stop")
        self.assertEqual(words["pre-restore"], "Before restore")
        self.assertEqual(words["handoff"], "From another PC")
        self.assertTrue(set(world_saves.REASONS) <= set(REASONS), "every kind has its word")
        self.assertTrue(all(len(word) <= 32 for word in words.values()))
        self.assertTrue(backup_title(fake(1, "manual", made)).startswith(
            __import__("sharever_connect.views.damaged_save", fromlist=["x"]).copy_clock(made.isoformat())[0]))

    def test_older_copies_show_no_players_line_and_nobody_reads_plainly(self):
        from sharever_connect.views.worlds import players_text
        now = datetime.now(UTC)
        holder, _, _ = self.rows([fake(2, "manual", now, players=()), fake(1, "manual", now)])
        texts = self.texts(holder)
        self.assertEqual([text for text in texts if "playing" in text], ["Nobody playing"])
        self.assertEqual(players_text(None), "")

    def test_many_names_keep_the_count_visible_and_the_whole_list_on_hover(self):
        from PySide6.QtWidgets import QLabel
        from sharever_connect.components import tip_words
        names = tuple(f"Survivor number {index}" for index in range(40))
        holder, _, _ = self.rows([fake(1, "manual", datetime.now(UTC), players=names)])
        holder.resize(420, 200)
        holder.show()
        self.app.processEvents()
        line = holder.findChild(QLabel, "backupPlayers")
        self.assertTrue(line.shown_text().startswith("40 playing · "), "the count shows without hover")
        self.assertTrue(line.shown_text().endswith("…"))
        self.assertEqual(tip_words(line.toolTip()), "40 playing · " + ", ".join(names))
        holder.hide()

    def test_a_name_that_looks_like_markup_shows_as_written(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        holder, _, _ = self.rows([fake(1, "manual", datetime.now(UTC), players=("<b>Rex</b>",))])
        line = holder.findChild(QLabel, "backupPlayers")
        self.assertEqual(line.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(line.text(), "1 playing · <b>Rex</b>")

    def test_held_copies_have_their_tag_instead_of_the_button(self):
        from sharever_connect.components import Pill
        now = datetime.now(UTC)
        holder, buttons, _ = self.rows([fake(2, "automatic", now, held=True), fake(1, "automatic", now)])
        self.assertEqual([pill.text.text() for pill in holder.findChildren(Pill)], ["Looks damaged"])
        self.assertEqual(len(buttons), 1)

    def test_while_the_world_runs_each_row_says_stop_it_first(self):
        holder, buttons, _ = self.rows([fake(1, "manual", datetime.now(UTC))], running=True)
        self.assertEqual(buttons, [])
        self.assertIn("Stop the world to go back.", self.texts(holder))

    def test_someone_who_doesnt_own_the_world_sees_the_list_only(self):
        holder, buttons, _ = self.rows([fake(1, "manual", datetime.now(UTC))], can_go_back=False)
        self.assertEqual(buttons, [])
        self.assertNotIn("Stop the world to go back.", self.texts(holder))
        self.assertTrue(any(text.endswith(" · Manual save") for text in self.texts(holder)))

    def test_busy_disables_with_the_reason(self):
        from sharever_connect.components import tip_words
        _, buttons, _ = self.rows([fake(1, "manual", datetime.now(UTC))], reason="Connect is still busy.")
        self.assertFalse(buttons[0].isEnabled())
        self.assertEqual(tip_words(buttons[0].toolTip()), "Connect is still busy.")

    def test_the_question(self):
        from sharever_connect.views.worlds import go_back_question
        made = datetime.now(UTC).replace(second=0, microsecond=0)
        clock = made.astimezone().strftime("%H:%M")
        self.assertEqual(go_back_question(made.isoformat().replace("+00:00", "Z")),
                         (f"Go back to {clock}?", "The current save is kept as a backup first."))
        self.assertEqual(go_back_question(None)[0], "Go back to this save?")

    def test_a_web_world_running_elsewhere_counts_as_running(self):
        from sharever_connect.views.common import WORLDS
        from sharever_connect.views.worlds import backups_running
        web = World(KEY, "TheIsland", "Crew Island", "x", studio=True)
        hosting = SimpleNamespace(active=lambda: False)
        view = SimpleNamespace(web=SimpleNamespace(worlds=[{"worldId": WORLD_ID, "role": "owner",
                                                            "status": "running"}]))
        ctx = SimpleNamespace(hosting=hosting, window=SimpleNamespace(views={WORLDS: view}))
        self.assertTrue(backups_running(ctx, web))
        view.web.worlds[0]["status"] = "stopped"
        self.assertFalse(backups_running(ctx, web))
        hosting.active = lambda: True
        self.assertTrue(backups_running(ctx, web))


class BackupsScreenTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def items(self):
        now = datetime.now(UTC)
        long_names = tuple(f"A Rather Long Survivor Name {index}" for index in range(12))
        return [fake(9, "automatic", now - timedelta(minutes=5), players=long_names),
                fake(8, "automatic", now - timedelta(minutes=10), held=True, players=("Anna",)),
                fake(7, "manual", now - timedelta(hours=3), players=()),
                fake(6, "pre-restore", now - timedelta(days=2)),
                fake(5, "fork", now - timedelta(days=3))]

    def test_the_dialog_reads_off_the_ui_thread_and_fits(self):
        from PySide6.QtWidgets import QLabel, QWidget
        from tests.layout_fit import problems
        from sharever_connect.views.worlds import BackupsDialog
        window = self.make(test_ui.IDLE)
        self.hosting.snapshots.return_value = self.items()
        for width, height in ((1024, 700), (1280, 800)):
            window.resize(width, height)
            dialog = BackupsDialog(window, window.ctx, test_ui.WORLD_LIST[0])
            self.addCleanup(dialog.deleteLater)
            self.assertIn("Loading backups…", [item.text() for item in dialog.findChildren(QLabel)])
            QWidget.show(dialog)
            dialog.arrival.finish()
            test_ui.settle_reads(self.app)
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(len(dialog.restores), 4, "every good copy but the held one")
            self.assertEqual(problems(dialog), [], f"at {width}x{height}")
            self.assertLessEqual(dialog.height(), dialog.screen().availableGeometry().height())
            dialog.reject()

    def test_the_saves_tab_reads_off_the_ui_thread_and_fits(self):
        from tests.layout_fit import problems
        from sharever_connect.views.common import HOSTING, WORLDS
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.show()
        self.addCleanup(window.hide)
        self.hosting.snapshots.return_value = self.items()
        for width, height in ((1024, 700), (1280, 800)):
            window.resize(width, height)
            window.open_view(WORLDS)
            window.page_enter.tween.finish()
            test_ui.settle_reads(self.app)
            window.views[WORLDS].select(("local", "island"))
            window.page_enter.tween.finish()
            page = window.views[HOSTING]
            page.show_tab("saves")
            page.fill()
            test_ui.settle_reads(self.app)
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(len(page.restores), 4)
            self.assertEqual(problems(page.saves), [], f"at {width}x{height}")


if __name__ == "__main__":
    unittest.main()
