import json
import os
import subprocess
import unittest
from unittest.mock import patch
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import psutil

from sharever_connect import world_saves
from sharever_connect.ark_hosting import (
    EMERGENCY_STOPPED, STOP_SAVED, STOP_UNCONFIRMED, ArkHosting, Phase, Ports, Run,
)
from sharever_connect.ark_local_protocol import LocalOperation, ObservationError
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.preparation_io import PrepareError

UTC = timezone.utc


class Clock:
    """Monotonic time that advances on every read, so waits finish instantly."""

    def __init__(self, step=0.5):
        self.now, self.step = 0.0, step

    def __call__(self):
        self.now += self.step
        return self.now


class Base(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.world = World("a" * 32, "TheIsland", "The Island", str(self.root / "install"))
        own_world_directory(self.world, allow_create=True)
        self.write("TheIsland.ark", b"map-v1")
        self.write("76561198000000001.arkprofile", b"profile-v1")
        self.write("1234.arktribe", b"tribe-v1")

    def write(self, name, data):
        path = self.world.directory / name
        path.write_bytes(data)
        return path

    def read(self, name):
        return (self.world.directory / name).read_bytes()


class SnapshotTests(Base):
    def test_snapshot_is_complete_verified_and_described_by_its_manifest(self):
        snapshot, created = world_saves.take(self.world, "manual", server_build="21241282")
        self.assertTrue(created)
        self.assertEqual(snapshot.seq, 1)
        self.assertIsNone(snapshot.parent)
        folder = world_saves.root(self.world)
        self.assertEqual(snapshot.path.parent, folder)
        self.assertFalse(any(entry.name.endswith(".partial") for entry in folder.iterdir()))
        manifest = json.loads((snapshot.path / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual((manifest["world"], manifest["slot"], manifest["map"], manifest["reason"],
                          manifest["server_build"]), (self.world.key, self.world.slot, "TheIsland", "manual", "21241282"))
        self.assertEqual({item["name"] for item in manifest["files"]},
                         {"TheIsland.ark", "76561198000000001.arkprofile", "1234.arktribe"})
        self.assertTrue(manifest["created_at"].endswith("Z"))
        world_saves.verify(snapshot)

    def test_unchanged_saves_are_not_copied_twice_and_seq_is_monotonic(self):
        first, _ = world_saves.take(self.world, "automatic")
        again, created = world_saves.take(self.world, "automatic")
        self.assertFalse(created)
        self.assertEqual(again.seq, first.seq)
        self.write("TheIsland.ark", b"map-v2")
        second, created = world_saves.take(self.world, "automatic")
        self.assertTrue(created)
        self.assertEqual((second.seq, second.parent), (2, 1))
        # Deleting snapshots (and the sequence file) never makes a number reusable.
        world_saves._remove_tree(second.path, world_saves.root(self.world))
        (world_saves.root(self.world) / "sequence.json").unlink()
        self.write("TheIsland.ark", b"map-v3")
        third, _ = world_saves.take(self.world, "manual")
        self.assertGreater(third.seq, first.seq)
        self.write("TheIsland.ark", b"map-v4")
        fourth, _ = world_saves.take(self.world, "manual")
        self.assertGreater(fourth.seq, third.seq)

    def test_sequence_file_keeps_numbers_unique_after_deleting_the_newest(self):
        world_saves.take(self.world, "manual")
        self.write("TheIsland.ark", b"map-v2")
        second, _ = world_saves.take(self.world, "manual")
        world_saves._remove_tree(second.path, world_saves.root(self.world))
        self.write("TheIsland.ark", b"map-v3")
        third, _ = world_saves.take(self.world, "manual")
        self.assertEqual(third.seq, 3)

    def test_world_written_during_copy_leaves_no_snapshot(self):
        original = world_saves._copy

        def copy_then_autosave(source, target, size):
            digest = original(source, target, size)
            self.write("TheIsland.ark", b"map-written-meanwhile")
            return digest

        with patch.object(world_saves, "_copy", copy_then_autosave), self.assertRaises(PrepareError):
            world_saves.take(self.world, "automatic")
        self.assertEqual(world_saves.snapshots(self.world), [])
        self.assertEqual([entry.name for entry in world_saves.root(self.world).iterdir()], ["sequence.json"])

    def test_world_without_a_map_cannot_be_snapshotted(self):
        (self.world.directory / "TheIsland.ark").unlink()
        with self.assertRaises(PrepareError):
            world_saves.take(self.world, "manual")

    def test_tampered_manifest_or_partial_folder_is_never_listed(self):
        snapshot, _ = world_saves.take(self.world, "manual")
        (world_saves.root(self.world) / "000009-20261204T120000Z.partial").mkdir()
        manifest = snapshot.path / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["world"] = "b" * 32
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(world_saves.snapshots(self.world), [])

    def test_a_listed_snapshot_is_not_parsed_again_but_a_changed_manifest_is(self):
        snapshot, _ = world_saves.take(self.world, "manual")
        self.assertEqual([s.seq for s in world_saves.snapshots(self.world)], [1])
        with patch.object(world_saves.json, "loads", side_effect=AssertionError("parsed again")):
            self.assertEqual([s.seq for s in world_saves.snapshots(self.world)], [1])
        manifest = snapshot.path / "manifest.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["world"] = "b" * 32
        manifest.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(world_saves.snapshots(self.world), [])

    def test_a_manifest_changed_in_size_or_time_alone_is_read_and_checked_again(self):
        import os
        snapshot, _ = world_saves.take(self.world, "manual")
        manifest = snapshot.path / "manifest.json"
        self.assertEqual(len(world_saves.snapshots(self.world)), 1)
        original = manifest.read_bytes()
        info = manifest.stat()
        data = json.loads(original)
        # Same size, new time: a tampered field of equal length.
        data["world"] = "b" * 32
        tampered = json.dumps(data).encode()
        tampered = tampered + b" " * (len(original) - len(tampered)) if len(tampered) < len(original) else tampered
        manifest.write_bytes(tampered[:len(original)] if len(tampered) > len(original) else tampered)
        os.utime(manifest, ns=(info.st_atime_ns, info.st_mtime_ns + 10_000_000))
        self.assertEqual(manifest.stat().st_size, info.st_size)
        self.assertEqual(world_saves.snapshots(self.world), [])
        # Same time, new size.
        manifest.write_bytes(original + b" ")
        os.utime(manifest, ns=(info.st_atime_ns, info.st_mtime_ns))
        self.assertEqual(manifest.stat().st_mtime_ns, info.st_mtime_ns)
        with patch.object(world_saves.json, "loads", wraps=world_saves.json.loads) as loads:
            self.assertEqual([s.seq for s in world_saves.snapshots(self.world)], [1])
            self.assertEqual(loads.call_count, 1, "read again")

    def test_a_damaged_save_file_is_still_refused_when_restored(self):
        snapshot, _ = world_saves.take(self.world, "manual")
        world_saves.snapshots(self.world)   # its manifest is now known
        (snapshot.path / "TheIsland.ark").write_bytes(b"map-XX")   # same size, other bytes
        with self.assertRaises(Exception):
            world_saves.verify(snapshot)


def fake(seq, reason, created, size=1):
    return world_saves.Snapshot(seq, seq - 1 or None, created.isoformat().replace("+00:00", "Z"), reason,
                                "TheIsland", None, size, (), Path("x"))


class RetentionTests(unittest.TestCase):
    def test_keeps_the_newest_automatic_one_per_day_for_a_week_and_every_manual(self):
        now = datetime(2026, 12, 4, 18, 0, tzinfo=UTC)
        items = []
        seq = 0
        for day in range(10, -1, -1):  # 10 days ago .. today, 4 automatic per day
            for hour in range(4):
                seq += 1
                items.append(fake(seq, "automatic", now - timedelta(days=day, hours=hour)))
        seq += 1
        items.append(fake(seq, "manual", now - timedelta(days=30)))
        seq += 1
        items.append(fake(seq, "pre-stop", now - timedelta(days=20)))
        kept = world_saves.keep(items, now)
        automatic = [item for item in items if item.reason == "automatic"]
        self.assertTrue({item.seq for item in sorted(automatic, key=lambda i: i.seq)[-world_saves.KEEP_AUTOMATIC:]}
                        <= kept)
        self.assertIn(seq, kept)
        self.assertIn(seq - 1, kept)
        days = {datetime.fromisoformat(item.created_at.replace("Z", "+00:00")).date()
                for item in automatic if item.seq in kept}
        self.assertEqual(len([d for d in days if (now.date() - d).days < 7]), 7)
        old = [item for item in automatic if (now - datetime.fromisoformat(item.created_at.replace("Z", "+00:00"))).days >= 8]
        self.assertFalse(any(item.seq in kept for item in old))

    def test_disk_cap_drops_oldest_but_never_the_newest(self):
        now = datetime(2026, 12, 4, tzinfo=UTC)
        cap = world_saves.DISK_CAP_BYTES
        items = [fake(1, "manual", now, cap), fake(2, "manual", now, cap), fake(3, "automatic", now, cap * 2)]
        self.assertEqual(world_saves.keep(items, now), {3})

    def test_disk_cap_keeps_this_pcs_own_save_from_before_an_import(self):
        now = datetime(2026, 12, 4, tzinfo=UTC)
        cap = world_saves.DISK_CAP_BYTES
        items = [fake(1, "pre-import", now, cap), fake(2, "manual", now, cap), fake(3, "handoff", now, cap)]
        self.assertEqual(world_saves.keep(items, now), {1, 3})


class RestoreTests(Base):
    def test_restore_keeps_current_saves_first_then_puts_back_exact_files(self):
        old, _ = world_saves.take(self.world, "manual")
        self.write("TheIsland.ark", b"map-v2-later")
        self.write("76561198000000002.arkprofile", b"new-player")
        world_saves.restore(self.world, old.seq)
        self.assertEqual(self.read("TheIsland.ark"), b"map-v1")
        self.assertFalse((self.world.directory / "76561198000000002.arkprofile").exists())
        listed = world_saves.snapshots(self.world)
        pre = [item for item in listed if item.reason == "pre-restore"]
        self.assertEqual(len(pre), 1)
        self.assertIn("76561198000000002.arkprofile", {name for name, *_ in pre[0].files})
        history = (Path(self.world.install) / "worlds" / self.world.key / "history.jsonl").read_text().splitlines()
        self.assertEqual(json.loads(history[-1])["seq"], old.seq)
        self.assertFalse(any(path.name.endswith(".sharever-restore") for path in self.world.directory.iterdir()))
        # And the pre-restore copy can undo the restore.
        world_saves.restore(self.world, pre[0].seq)
        self.assertEqual(self.read("TheIsland.ark"), b"map-v2-later")

    def test_damaged_snapshot_is_refused_and_world_untouched(self):
        old, _ = world_saves.take(self.world, "manual")
        self.write("TheIsland.ark", b"map-v2")
        (old.path / "TheIsland.ark").write_bytes(b"corrupted")
        with self.assertRaises(PrepareError):
            world_saves.restore(self.world, old.seq)
        self.assertEqual(self.read("TheIsland.ark"), b"map-v2")

    def test_unknown_seq_is_refused(self):
        with self.assertRaises(PrepareError):
            world_saves.restore(self.world, 99)

    @unittest.skipUnless(os.name == "nt", "Windows junction check")
    def test_linked_snapshot_folder_is_refused(self):
        outside = self.root / "outside"
        outside.mkdir()
        folder = world_saves.root(self.world)
        folder.parent.mkdir(parents=True, exist_ok=True)
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(folder), str(outside)], capture_output=True, check=False)
        if made.returncode:
            self.skipTest("Could not create a junction")
        with self.assertRaises(PrepareError):
            world_saves.take(self.world, "manual")
        self.assertEqual(list(outside.iterdir()), [])


class SafeStopTests(Base):
    """'Saved and stopped' only with: SaveWorld acknowledged, the map changed and
    stayed stable, DoExit sent, the process exited, and the final files still hold the save."""

    def setUp(self):
        super().setUp()
        self.run = Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0)
        self.observed = []
        self.host = ArkHosting(self.root / "host.json", self.observed.append)
        self.host.worlds[self.world.key] = self.world
        self.host._write(run=self.run)
        self.commands = []
        self.exit_code = 0
        self.on_save = lambda: self.write("TheIsland.ark", b"map-saved")
        self.on_exit = lambda: None
        self.keep_writing = False

    def command(self, run, world, operation, **_):
        self.commands.append(operation)
        if operation is LocalOperation.SAVE:
            self.on_save()
        elif operation is LocalOperation.EXIT:
            self.on_exit()

    def process(self, run, world):
        if self.keep_writing and LocalOperation.SAVE in self.commands:
            with (self.world.directory / "TheIsland.ark").open("ab") as file:
                file.write(b"+")
        return Mock()

    @contextmanager
    def watch(self, process):
        def wait(seconds):
            if isinstance(self.exit_code, BaseException):
                raise self.exit_code
            return self.exit_code
        yield wait

    def stop(self):
        with (patch.object(self.host, "_command", self.command), patch.object(self.host, "_process", self.process),
              patch("sharever_connect.ark_hosting.watch_exit", self.watch),
              patch("sharever_connect.ark_hosting.time.monotonic", Clock()),
              patch("sharever_connect.ark_hosting.time.sleep")):
            self.host.save(stop=True)

    def assert_not_saved_and_stopped(self):
        self.assertFalse(self.host.saved_stop)
        self.assertFalse(any(e.message.startswith(STOP_SAVED) for e in self.observed))

    def test_the_log_says_why_no_copy_could_be_kept(self):
        """26 Dec 21:10: "no copy could be kept", and nothing anywhere said what had stopped it."""
        with (patch("sharever_connect.ark_hosting.world_saves.take", side_effect=PermissionError(13, "in use")),
              self.assertLogs("sharever_connect.ark_hosting", "WARNING") as said):
            self.assertFalse(self.host._snapshot(self.world, "automatic", None))
        self.assertIn("No copy of the save could be kept (automatic)", said.output[0])
        self.assertIn("PermissionError: [Errno 13] in use", said.output[0])
        self.assertIn("couldn’t keep a backup copy", self.host.save_notice)

    def test_confirmed_save_and_clean_exit_report_saved_and_keep_a_pre_stop_copy(self):
        self.stop()
        self.assertEqual(self.commands, [LocalOperation.SAVE, LocalOperation.EXIT])
        self.assertIsNone(self.host.run)
        self.assertTrue(self.host.saved_stop)
        self.assertEqual(self.observed[-1].phase, Phase.STOPPED)
        self.assertEqual(self.observed[-1].message, STOP_SAVED)
        latest = world_saves.snapshots(self.world)[-1]
        self.assertEqual(latest.reason, "pre-stop")
        self.assertIn(("TheIsland.ark", len(b"map-saved")), {(n, s) for n, s, *_ in latest.files})

    def test_unacknowledged_saveworld_never_exits(self):
        def refuse(run, world, operation, **_):
            self.commands.append(operation)
            raise ObservationError("Unexpected ARK control acknowledgement.")

        with patch.object(self.host, "_command", refuse), self.assertRaises(ObservationError):
            self.host.save(stop=True)
        self.assertEqual(self.commands, [LocalOperation.SAVE])
        self.assertEqual(self.host.run, self.run)
        self.assert_not_saved_and_stopped()

    def test_save_that_never_reaches_disk_times_out_without_exit(self):
        self.on_save = lambda: None
        with self.assertRaisesRegex(PrepareError, "didn’t confirm the save"):
            self.stop()
        self.assertNotIn(LocalOperation.EXIT, self.commands)
        self.assert_not_saved_and_stopped()
        self.assertEqual(world_saves.snapshots(self.world), [])

    def test_save_that_never_settles_times_out_without_exit(self):
        self.keep_writing = True
        with self.assertRaisesRegex(PrepareError, "didn’t confirm the save"):
            self.stop()
        self.assertNotIn(LocalOperation.EXIT, self.commands)
        self.assert_not_saved_and_stopped()

    def test_exit_timeout_is_not_reported_as_stopped(self):
        self.exit_code = psutil.TimeoutExpired(60, pid=481)
        with self.assertRaisesRegex(PrepareError, "hasn’t stopped"):
            self.stop()
        self.assertTrue(self.host.run.exit_requested)
        self.assert_not_saved_and_stopped()

    def test_unclean_exit_code_is_not_reported_as_saved_and_stopped(self):
        self.exit_code = 3
        self.stop()
        self.assertIsNone(self.host.run)
        self.assertEqual(self.observed[-1].phase, Phase.CRASHED)
        self.assert_not_saved_and_stopped()

    def test_missing_or_older_map_after_exit_is_stopped_without_a_confirmed_save(self):
        for damage in ("delete", "older"):
            with self.subTest(damage=damage):
                self.host._write(run=self.run)
                self.commands.clear()
                self.observed.clear()
                self.host.saved_stop = False
                self.write("TheIsland.ark", b"map-v1")

                def on_exit():
                    path = self.world.directory / "TheIsland.ark"
                    if damage == "delete":
                        path.unlink()
                    else:
                        os.utime(path, ns=(1, 1))

                self.on_exit = on_exit
                self.stop()
                self.assertEqual(self.observed[-1].message, STOP_UNCONFIRMED)
                self.assertEqual(self.host.last, STOP_UNCONFIRMED)
                self.assert_not_saved_and_stopped()

    def test_newer_complete_map_written_during_exit_still_counts_as_saved(self):
        self.on_exit = lambda: self.write("TheIsland.ark", b"map-saved-again-on-exit")
        self.stop()
        self.assertTrue(self.host.saved_stop)
        sizes = {name: size for name, size, *_ in world_saves.snapshots(self.world)[-1].files}
        self.assertEqual(sizes["TheIsland.ark"], len(b"map-saved-again-on-exit"))

    def test_emergency_stop_is_labelled_unsafe_and_writes_no_copy(self):
        process = Mock()
        with patch.object(self.host, "_process", return_value=process):
            self.host.emergency_stop()
        process.kill.assert_called_once()
        self.assertEqual(self.observed[-1].phase, Phase.CRASHED)
        self.assertEqual(self.observed[-1].message, EMERGENCY_STOPPED)
        self.assertIn("without saving", EMERGENCY_STOPPED)
        self.assertEqual(world_saves.snapshots(self.world), [])

    def test_restore_requires_a_stopped_world(self):
        world_saves.take(self.world, "manual")
        with self.assertRaisesRegex(PrepareError, "busy saving, starting or stopping"):
            self.host.restore_snapshot(self.world.key, 1)
        self.host._write(run=None)
        with patch("sharever_connect.ark_hosting.uses_executable", return_value=True), \
                self.assertRaisesRegex(PrepareError, "Stop your world"):
            self.host.restore_snapshot(self.world.key, 1)
        self.write("TheIsland.ark", b"map-later")
        with patch("sharever_connect.ark_hosting.uses_executable", return_value=False):
            self.host.restore_snapshot(self.world.key, 1)
        self.assertEqual(self.read("TheIsland.ark"), b"map-v1")
        self.assertEqual([item.seq for item in self.host.snapshots(self.world.key)][0], 2)  # newest first: pre-restore


class AutomaticSaveTests(Base):
    def setUp(self):
        super().setUp()
        self.run = Run(self.world.key, "b" * 32, Ports(29500, 29502, 29503), 1.0, "protected", 481, 123.0)
        self.host = ArkHosting(self.root / "host.json", lambda evidence: None)
        self.host.worlds[self.world.key] = self.world
        self.host._write(run=self.run)

    def test_timer_sends_saveworld_and_keeps_a_copy(self):
        self.host.next_auto_save = 0.0
        saved = (("TheIsland.ark", 9, 99, 1),)
        with (patch.object(self.host, "_save", return_value=(self.run, saved)) as save,
              patch.object(self.host, "_snapshot") as snapshot,
              patch("sharever_connect.ark_hosting.time.monotonic", return_value=10.0)):
            self.host._automatic(self.run, self.world)
        save.assert_called_once()
        snapshot.assert_called_once_with(self.world, "automatic", saved)
        self.assertGreaterEqual(self.host.next_auto_save, 10.0 + 10 * 60)

    def test_failed_automatic_save_is_shown_and_retried_next_interval(self):
        self.host.next_auto_save = 0.0
        with (patch.object(self.host, "_save", side_effect=PrepareError("x")),
              patch("sharever_connect.ark_hosting.time.monotonic", return_value=10.0)):
            self.host._automatic(self.run, self.world)
        self.assertIn("automatic save", self.host.save_notice)
        self.assertEqual(self.host.next_auto_save, 10.0 + 10 * 60)

    def tick(self, *times):
        clock = iter(times)
        with patch("sharever_connect.ark_hosting.time.monotonic", lambda: next(clock)):
            for _ in times:
                self.host._automatic(self.run, self.world)

    def test_a_players_own_file_alone_makes_no_copy_of_the_world(self):
        self.host.next_auto_save = 10_000.0
        self.tick(1.0, 5.0)
        self.assertEqual(len(world_saves.snapshots(self.world)), 1)
        for turn in range(5):
            self.write("76561190000000001.arkprofile", b"player" + bytes([turn]) * (turn + 1))
            self.tick(10.0 + turn * 20, 20.0 + turn * 20)
        self.assertEqual(len(world_saves.snapshots(self.world)), 1)
        self.write("TheIsland.ark", b"map-newer")
        self.tick(200.0, 210.0)
        newest = world_saves.snapshots(self.world)[-1]
        self.assertEqual(len(world_saves.snapshots(self.world)), 2)
        self.assertTrue(any(name.endswith(".arkprofile") for name, *_ in newest.files))   # it goes with the next one

    def test_a_players_own_file_after_the_last_copy_is_no_save_on_exit(self):
        self.host.next_auto_save = 10_000.0
        self.tick(1.0, 5.0)
        self.write("76561190000000001.arkprofile", b"player-later")
        self.assertIsNone(self.host._saved_on_exit(self.world, self.run))
        self.write("TheIsland.ark", b"map-at-the-end")
        self.assertIsNotNone(self.host._saved_on_exit(self.world, self.run))

    def test_a_timed_save_says_so_in_the_log(self):
        saved = (("TheIsland.ark", 9, 99, 1),)
        for result, copy, words in (({"return_value": (self.run, saved)}, True, "Timed save done"),
                                    ({"return_value": (self.run, saved)}, False, "no copy could be kept"),
                                    ({"side_effect": PrepareError("x")}, True, "Timed save not confirmed")):
            self.host.next_auto_save = 0.0
            with (patch.object(self.host, "_save", **result), patch.object(self.host, "_snapshot", return_value=copy),
                  self.assertLogs("sharever_connect.ark_hosting", "INFO") as logs):
                self.host._automatic(self.run, self.world)
            self.assertIn(words, " ".join(logs.output))

    def test_arks_own_autosave_is_copied_once_it_is_stable(self):
        self.host.next_auto_save = 10_000.0
        clock = iter([1.0, 2.0, 5.0, 6.0])
        with patch("sharever_connect.ark_hosting.time.monotonic", lambda: next(clock)):
            self.host._automatic(self.run, self.world)   # first sighting
            self.assertEqual(world_saves.snapshots(self.world), [])
            self.host._automatic(self.run, self.world)   # 1 s later: not yet stable
            self.assertEqual(world_saves.snapshots(self.world), [])
            self.host._automatic(self.run, self.world)   # 4 s later: copy it
            self.assertEqual([s.reason for s in world_saves.snapshots(self.world)], ["autosave"])
            self.host._automatic(self.run, self.world)   # unchanged: nothing new
        self.assertEqual(len(world_saves.snapshots(self.world)), 1)
        self.assertTrue(self.host.worlds[self.world.key].has_verified_save)


if __name__ == "__main__":
    unittest.main()
