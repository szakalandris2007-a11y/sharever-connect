"""A save that is complete but bad (power loss damaged ARK's .ark): Start checks ARK's live files against the newest
good copy first, and a new automatic copy that looks damaged is held (never packed, offered or seeded)."""

import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sharever_connect import world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_worlds import World, own_world_directory
from sharever_connect.preparation_io import PrepareError
from sharever_connect.replication import ReplicaSender
from sharever_connect.world_saves import SuspectSave
from tests.test_crew_hosting import run_now
from tests.test_handover import KEY, WORLD_ID

UTC = timezone.utc
LOCAL = "c" * 32
MAP = b"m" * 1000
PROFILE = b"p" * 100
TRIBE = b"t" * 100


def write(world, name, data, mtime=None):
    path = world.directory / name
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, ns=(mtime, mtime))
    return path


def good_saves(world):
    own_world_directory(world, allow_create=True)
    write(world, "TheIsland.ark", MAP)
    write(world, "76561198000000001.arkprofile", PROFILE)
    write(world, "1234.arktribe", TRIBE)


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
        good_saves(self.world)

    def snapshots(self):
        return world_saves.snapshots(self.world)

    def mtime(self, name):
        return (self.world.directory / name).stat().st_mtime_ns


# Part A: the check before Start -----------------------------------------------------------------------------------

class CheckLiveTests(Base):
    def setUp(self):
        super().setUp()
        self.good, _ = world_saves.take(self.world, "manual")

    def code(self):
        found = world_saves.check_live(self.world)
        return found[0] if found else ""

    def test_a_normal_save_is_fine(self):
        write(self.world, "TheIsland.ark", MAP + b"more")   # ARK saved again, a bit bigger
        self.assertEqual(self.code(), "")

    def test_the_same_files_as_the_good_copy_are_fine(self):
        self.assertEqual(self.code(), "")

    def test_a_missing_map_is_suspect(self):
        (self.world.directory / "TheIsland.ark").unlink()
        self.assertEqual(self.code(), world_saves.MAP_MISSING)

    def test_an_empty_map_is_suspect(self):
        write(self.world, "TheIsland.ark", b"")
        self.assertEqual(self.code(), world_saves.MAP_EMPTY)

    def test_a_map_under_half_the_good_copy_is_suspect(self):
        write(self.world, "TheIsland.ark", MAP[:499])
        self.assertEqual(self.code(), world_saves.MAP_SMALL)
        write(self.world, "TheIsland.ark", MAP[:500])       # exactly half: not under it
        self.assertEqual(self.code(), "")

    def test_every_profile_and_tribe_gone_is_suspect(self):
        (self.world.directory / "76561198000000001.arkprofile").unlink()
        self.assertEqual(self.code(), "")                     # a tribe is still there
        (self.world.directory / "1234.arktribe").unlink()
        self.assertEqual(self.code(), world_saves.PLAYERS_GONE)

    def test_a_map_that_went_back_in_time_is_suspect(self):
        older = self.good.files[[n for n, *_ in self.good.files].index("TheIsland.ark")][3] - 10**10
        write(self.world, "TheIsland.ark", b"x" * 1000, mtime=older)
        self.assertEqual(self.code(), world_saves.WENT_BACK)

    def test_an_older_map_with_the_very_same_bytes_is_fine(self):
        # A handover's copy can carry another PC's clock: the same bytes are never "back in time".
        older = self.mtime("TheIsland.ark") - 10**10
        write(self.world, "TheIsland.ark", MAP, mtime=older)
        self.assertEqual(self.code(), "")

    def test_no_copies_never_blocks(self):
        shutil.rmtree(world_saves.root(self.world))
        (self.world.directory / "TheIsland.ark").unlink()
        self.assertIsNone(world_saves.check_live(self.world))

    def test_the_newest_good_copy_is_the_one_offered_not_a_held_one(self):
        write(self.world, "TheIsland.ark", MAP[:100])
        held, created = world_saves.take(self.world, "automatic")
        self.assertTrue(created and held.held)
        code, good = world_saves.check_live(self.world)
        self.assertEqual((code, good.seq), (world_saves.MAP_SMALL, self.good.seq))


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class StartTests(Base):
    """ArkHosting.start / start_studio refuse a damaged-looking save with SuspectSave, before touching anything."""

    def setUp(self):
        super().setUp()
        self.good, _ = world_saves.take(self.world, "manual")
        self.host = ArkHosting(self.root / "host.json", lambda _: None)
        self.host.worlds[self.world.key] = self.world
        self.launched = []

    def start(self):
        install = Path(self.world.install)
        with (patch("sharever_connect.ark_hosting.windows_supported", return_value=True),
              patch("sharever_connect.ark_hosting.check_install", return_value=install / "ARK.exe"),
              patch("sharever_connect.ark_hosting.install_lock", side_effect=lambda _: nullcontext()),
              patch("sharever_connect.ark_hosting.uses_executable", return_value=False),
              patch("sharever_connect.ark_hosting.build_note", return_value=""),
              patch("sharever_connect.ark_hosting.StudioEngine") as self.studio_engine,
              patch("sharever_connect.ark_hosting.WorldConfigs") as self.configs,
              patch.object(ArkHosting, "_launch", side_effect=lambda world, exe, **_: self.launched.append(world.key)),
              patch.object(ArkHosting, "observe")):
            self.host.start(install, self.world.key)

    def test_each_suspect_rule_blocks_start(self):
        damage = {
            world_saves.MAP_MISSING: lambda: (self.world.directory / "TheIsland.ark").unlink(),
            world_saves.MAP_EMPTY: lambda: write(self.world, "TheIsland.ark", b""),
            world_saves.MAP_SMALL: lambda: write(self.world, "TheIsland.ark", MAP[:10]),
            world_saves.PLAYERS_GONE: lambda: [(self.world.directory / name).unlink()
                                               for name in ("76561198000000001.arkprofile", "1234.arktribe")],
            world_saves.WENT_BACK: lambda: write(self.world, "TheIsland.ark", b"y" * 1000,
                                                 mtime=self.mtime("TheIsland.ark") - 10**10),
        }
        for code, harm in damage.items():
            with self.subTest(code=code):
                good_saves(self.world)
                harm()
                with self.assertLogs("sharever_connect.ark_hosting", "WARNING") as logged:
                    with self.assertRaises(SuspectSave) as raised:
                        self.start()
                self.assertIsInstance(raised.exception, PrepareError)
                self.assertEqual((raised.exception.seq, raised.exception.created_at, raised.exception.code),
                                 (self.good.seq, self.good.created_at, code))
                self.assertIs(self.host.suspect_save, raised.exception)
                self.assertEqual(logged.output, [f"WARNING:sharever_connect.ark_hosting:Start: the save looks "
                                                 f"damaged (code {code})"])
                self.assertEqual(self.launched, [])

    def test_a_refused_start_touches_no_settings(self):
        write(self.world, "TheIsland.ark", MAP[:10])
        with self.assertLogs("sharever_connect.ark_hosting", "WARNING"), self.assertRaises(SuspectSave):
            self.start()
        self.studio_engine.assert_not_called()
        self.configs.assert_not_called()

    def test_a_normal_save_starts(self):
        write(self.world, "TheIsland.ark", MAP + b"later")
        self.start()
        self.assertEqual(self.launched, [self.world.key])
        self.assertIsNone(self.host.suspect_save)

    def test_no_copies_never_blocks(self):
        shutil.rmtree(world_saves.root(self.world))
        write(self.world, "TheIsland.ark", MAP[:10])
        self.start()
        self.assertEqual(self.launched, [self.world.key])

    def test_confirm_restores_the_newest_good_copy_keeps_the_damaged_one_held_and_starts(self):
        write(self.world, "TheIsland.ark", MAP[:100])
        held, _ = world_saves.take(self.world, "automatic")           # ARK's next autosave: held
        self.assertTrue(held.held)
        with self.assertLogs("sharever_connect.ark_hosting", "WARNING"), self.assertRaises(SuspectSave) as raised:
            self.start()
        self.assertEqual(raised.exception.seq, self.good.seq)           # the newest copy that isn't held
        write(self.world, "TheIsland.ark", MAP[:50])                    # damaged further before the answer
        with patch("sharever_connect.ark_hosting.install_lock", side_effect=lambda _: nullcontext()), \
                patch("sharever_connect.ark_hosting.uses_executable", return_value=False):
            self.host.restore_damaged(self.world.key, raised.exception.seq)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), MAP)
        before = [item for item in self.snapshots() if item.reason == "pre-restore"]
        self.assertEqual(len(before), 1)
        self.assertTrue(before[0].held)                                  # the damaged save, kept but never shared
        self.start()
        self.assertEqual(self.launched, [self.world.key])

    def test_cancel_changes_nothing(self):
        write(self.world, "TheIsland.ark", MAP[:100])
        listed = [(item.seq, item.held) for item in self.snapshots()]
        with self.assertLogs("sharever_connect.ark_hosting", "WARNING"), self.assertRaises(SuspectSave):
            self.start()
        # Cancel: nobody calls anything. The files and copies are as they were.
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), MAP[:100])
        self.assertEqual([(item.seq, item.held) for item in self.snapshots()], listed)

    def test_a_held_copy_is_never_restored_by_the_confirm_path(self):
        write(self.world, "TheIsland.ark", MAP[:100])
        held, _ = world_saves.take(self.world, "automatic")
        with self.assertRaises(PrepareError):
            self.host.restore_damaged(self.world.key, held.seq)


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class StudioStartTests(Base):
    studio = True

    def test_a_web_world_start_is_refused_too(self):
        good, _ = world_saves.take(self.world, "pre-stop")
        write(self.world, "TheIsland.ark", b"")
        host = ArkHosting(self.root / "host.json", lambda _: None)
        host.worlds[KEY] = self.world
        scope = SimpleNamespace(world_id=WORLD_ID, epoch=4)
        request = SimpleNamespace(preparation=SimpleNamespace(map_id="TheIsland"))
        install = Path(self.world.install)
        with (patch("sharever_connect.ark_hosting.windows_supported", return_value=True),
              patch("sharever_connect.ark_hosting.Start.parse", return_value=request),
              patch("sharever_connect.ark_hosting.check_install", return_value=install / "ARK.exe"),
              patch("sharever_connect.ark_hosting.install_lock", side_effect=lambda _: nullcontext()),
              patch("sharever_connect.ark_hosting.uses_executable", return_value=False),
              patch("sharever_connect.ark_hosting.WorldConfigs") as configs,
              patch.object(ArkHosting, "_launch") as launch,
              self.assertLogs("sharever_connect.ark_hosting", "WARNING"),
              self.assertRaises(SuspectSave) as raised):
            host.start_studio(install, scope, {}, "Crew Island")
        self.assertTrue(raised.exception.studio)
        self.assertEqual((raised.exception.world, raised.exception.seq), (KEY, good.seq))
        launch.assert_not_called()
        configs.assert_not_called()


class RestoreOverDamageTests(Base):
    def setUp(self):
        super().setUp()
        self.good, _ = world_saves.take(self.world, "manual")

    def test_an_empty_map_doesnt_stop_the_restore_and_other_saves_are_put_aside_not_lost(self):
        write(self.world, "TheIsland.ark", b"")
        write(self.world, "76561198000000002.arkprofile", b"new-player")
        world_saves.restore(self.world, self.good.seq, hold_before=True)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), MAP)
        self.assertFalse((self.world.directory / "76561198000000002.arkprofile").exists())
        self.assertEqual((self.world.directory / "76561198000000002.arkprofile.sharever-kept").read_bytes(),
                         b"new-player")

    def test_an_empty_profile_is_left_out_of_the_kept_copy(self):
        write(self.world, "TheIsland.ark", MAP[:100])
        write(self.world, "76561198000000002.arkprofile", b"")
        world_saves.restore(self.world, self.good.seq, hold_before=True)
        before = [item for item in self.snapshots() if item.reason == "pre-restore"][0]
        self.assertTrue(before.held)
        self.assertNotIn("76561198000000002.arkprofile", {name for name, *_ in before.files})
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), MAP)


# Part B: held copies -----------------------------------------------------------------------------------------------

class HeldTests(Base):
    def setUp(self):
        super().setUp()
        self.good, _ = world_saves.take(self.world, "automatic")

    def manifest(self, snapshot):
        return json.loads((snapshot.path / "manifest.json").read_text(encoding="utf-8"))

    def test_a_suspect_automatic_copy_is_held(self):
        for reason, harm in (("automatic", lambda: write(self.world, "TheIsland.ark", MAP[:10])),
                             ("autosave", lambda: [(self.world.directory / name).unlink() for name in
                                                   ("76561198000000001.arkprofile", "1234.arktribe")])):
            with self.subTest(reason=reason):
                good_saves(self.world)
                write(self.world, "TheIsland.ark", MAP + reason.encode())
                world_saves.take(self.world, "automatic")         # a good one in between
                harm()
                with self.assertLogs("sharever_connect.world_saves", "WARNING"):
                    held, created = world_saves.take(self.world, reason)
                self.assertTrue(created)
                self.assertTrue(held.held)
                self.assertIs(self.manifest(held)["held"], True)

    def test_a_normal_automatic_copy_is_not_held(self):
        write(self.world, "TheIsland.ark", MAP + b"later")
        snapshot, _ = world_saves.take(self.world, "automatic")
        self.assertFalse(snapshot.held)
        self.assertNotIn("held", self.manifest(snapshot))

    def test_manual_and_pre_stop_copies_are_never_auto_held(self):
        for reason in ("manual", "pre-stop"):
            with self.subTest(reason=reason):
                write(self.world, "TheIsland.ark", MAP[: 10 + len(reason)])
                snapshot, created = world_saves.take(self.world, reason)
                self.assertTrue(created)
                self.assertFalse(snapshot.held)

    def test_the_comparison_skips_held_copies(self):
        write(self.world, "TheIsland.ark", MAP[:10])
        first, _ = world_saves.take(self.world, "automatic")
        write(self.world, "TheIsland.ark", MAP[:11])            # still under half of the last good copy
        second, _ = world_saves.take(self.world, "automatic")
        self.assertTrue(first.held and second.held)

    def test_old_manifests_without_the_flag_read_as_not_held(self):
        data = self.manifest(self.good)
        self.assertNotIn("held", data)
        self.assertFalse(self.snapshots()[-1].held)
        data["held"] = "yes"                                    # only a real true holds
        (self.good.path / "manifest.json").write_text(json.dumps(data), encoding="utf-8")
        self.assertFalse(self.snapshots()[-1].held)

    def test_un_hold_clears_only_the_flag(self):
        write(self.world, "TheIsland.ark", MAP[:10])
        held, _ = world_saves.take(self.world, "automatic")
        before = self.manifest(held)
        self.assertTrue(world_saves.set_held(self.world, held.seq, False))
        after = self.manifest(held)
        self.assertNotIn("held", after)
        before.pop("held")
        self.assertEqual(after, before)
        self.assertFalse(self.snapshots()[-1].held)
        world_saves.verify(self.snapshots()[-1])                 # its files are untouched
        self.assertFalse(world_saves.set_held(self.world, held.seq, False))
        self.assertFalse(any(path.name.endswith(".tmp") for path in held.path.iterdir()))


def fake(seq, reason, created, size=1, held=False):
    return world_saves.Snapshot(seq, seq - 1 or None, created.isoformat().replace("+00:00", "Z"), reason,
                                "TheIsland", None, size, (), Path("x"), held=held)


class RetentionTests(unittest.TestCase):
    def test_prune_keeps_the_newest_good_copy_while_held_ones_are_newer(self):
        now = datetime(2026, 12, 4, tzinfo=UTC)
        items = [fake(1, "automatic", now - timedelta(days=30))]
        items += [fake(seq, "automatic", now, held=True) for seq in range(2, 20)]
        kept = world_saves.keep(items, now)
        self.assertIn(1, kept)
        self.assertIn(19, kept)
        self.assertIn(1, world_saves.keep(items, now, tidy=True))

    def test_held_copies_dont_push_good_automatic_ones_out(self):
        now = datetime(2026, 12, 4, tzinfo=UTC)
        good = [fake(seq, "automatic", now - timedelta(days=20, hours=seq)) for seq in range(1, 11)]
        held = [fake(seq, "automatic", now, held=True) for seq in range(11, 16)]
        kept = world_saves.keep(good + held, now)
        self.assertTrue({item.seq for item in good[-world_saves.KEEP_AUTOMATIC:]} <= kept)
        self.assertEqual({item.seq for item in held} & kept, {13, 14, 15})   # HELD_KEPT newest held

    def test_the_disk_cap_never_drops_the_newest_good_copy(self):
        now = datetime(2026, 12, 4, tzinfo=UTC)
        cap = world_saves.DISK_CAP_BYTES
        items = [fake(1, "manual", now, cap), fake(2, "automatic", now, cap), fake(3, "automatic", now, 1, held=True)]
        self.assertTrue({2, 3} <= world_saves.keep(items, now))

    def test_prune_on_disk_keeps_the_newest_good_copy(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        world = World(LOCAL, "TheIsland", "The Island", str(root / "install"))
        good_saves(world)
        good, _ = world_saves.take(world, "automatic")
        with self.assertLogs("sharever_connect.world_saves", "WARNING"):
            for size in range(10, 10 + world_saves.KEEP_AUTOMATIC + 4):
                write(world, "TheIsland.ark", MAP[:size])
                world_saves.take(world, "automatic")
        seqs = [item.seq for item in world_saves.snapshots(world)]
        self.assertIn(good.seq, seqs)
        world_saves.tidy(world)
        self.assertIn(good.seq, [item.seq for item in world_saves.snapshots(world)])


def evidence(running, phase):
    return SimpleNamespace(process_running=running, phase=SimpleNamespace(name=phase))


class Offers:
    def __init__(self):
        self.offered = []

    def offer_file(self, world_id, path):
        package = world_handoff.read_package(Path(path))
        self.offered.append(package.seq)
        return {"sha256": package.sha256, "size": package.size}

    def open_world(self, world_id):
        return True


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class ReplicationTests(Base):
    studio = True

    def setUp(self):
        super().setUp()
        self.good, _ = world_saves.take(self.world, "autosave")
        self.engine = SimpleNamespace(run=SimpleNamespace(world=KEY), worlds={KEY: self.world},
                                      _epoch_retired=lambda world_id, epoch: False, web_deleted=lambda world: False)
        self.clock = [0.0]
        self.offers = Offers()
        self.sender = ReplicaSender(self.engine, self.offers, self.root / "sent", run_now, now=lambda: self.clock[0])
        self.sender.recovered = True
        self.sender.tick(evidence(True, "PLAYING"))                # it runs here

    def stopped(self):
        self.engine.run = None
        for _ in range(3):
            self.clock[0] += 5
            self.sender.tick(evidence(False, "CRASHED"))

    def packages(self):
        return sorted((self.root / "sent" / WORLD_ID).glob("*" + world_handoff.SUFFIX)) \
            if (self.root / "sent" / WORLD_ID).exists() else []

    def held_newest(self):
        write(self.world, "TheIsland.ark", MAP[:10])
        with self.assertLogs("sharever_connect.world_saves", "WARNING"):
            held, _ = world_saves.take(self.world, "automatic")
        self.assertTrue(held.held)
        return held

    def test_a_held_newest_copy_is_never_packed_and_nothing_older_goes_instead(self):
        held = self.held_newest()
        with self.assertLogs("sharever_connect.replication", "WARNING"):
            self.stopped()
        self.assertEqual(self.packages(), [])                     # not the held one, not the good one before it
        self.assertNotIn(WORLD_ID, self.sender.packed)
        self.assertEqual(self.sender.seeds, {})
        self.assertFalse(self.sender.final_pending(WORLD_ID))     # the stop doesn't wait on it for good
        self.assertFalse(self.sender.final_ready(WORLD_ID, 4))    # never a final save
        self.assertIn(KEY, self.sender.held)
        with self.assertRaises(world_handoff.HandoffError):
            world_handoff.export_package(self.world, held, self.root / "out", world_id=WORLD_ID, host_epoch=4)

    def test_un_hold_makes_it_packable(self):
        held = self.held_newest()
        with self.assertLogs("sharever_connect.replication", "WARNING"):
            self.stopped()
        world_saves.set_held(self.world, held.seq, False)
        self.sender.release(KEY)
        self.stopped()
        self.assertEqual(self.sender.packed[WORLD_ID], (4, held.seq))
        self.assertNotIn(KEY, self.sender.held)

    def test_a_good_newest_copy_is_packed_as_before(self):
        write(self.world, "TheIsland.ark", MAP + b"later")
        newest, _ = world_saves.take(self.world, "automatic")
        self.stopped()
        self.assertEqual(self.sender.packed[WORLD_ID], (4, newest.seq))

    def test_after_a_restart_a_held_world_isnt_seeded_again(self):
        self.stopped()                                            # the good copy is packed and seeded
        self.assertEqual(self.sender.packed[WORLD_ID], (4, self.good.seq))
        self.held_newest()
        sender = ReplicaSender(self.engine, self.offers, self.root / "sent", run_now, now=lambda: self.clock[0])
        sender.transport = Mock()
        sender.tick(evidence(False, "STOPPED"))                   # recover()
        self.assertIn(KEY, sender.held)
        self.assertEqual(sender.seeds, {})


# The UI: the question, the tag and the button ----------------------------------------------------------------------

class QuestionTests(unittest.TestCase):
    def test_the_good_copys_local_time(self):
        from sharever_connect.views.damaged_save import question
        made = datetime(2026, 12, 23, 13, 5, tzinfo=UTC)
        local = made.astimezone()
        suspect = SuspectSave(LOCAL, 3, made.isoformat().replace("+00:00", "Z"), "D3")
        title, body, action = question(suspect, now=local)
        clock = local.strftime("%H:%M")
        self.assertEqual(title, "This save looks damaged")
        self.assertEqual(body, f"The last good copy is from today {clock}.")
        self.assertEqual(action, f"Start from the {clock} copy")
        _, body, action = question(suspect, now=local + timedelta(days=2))
        self.assertEqual(action, f"Start from the {local.strftime('%b')} {local.day}, {clock} copy")
        self.assertNotIn("we", f" {title} {body} {action} ".lower().split())


def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class FakeHosting:
    def __init__(self):
        from PySide6.QtCore import QObject, Signal

        class Signals(QObject):
            suspect_found = Signal(object)
            completed = Signal(object, str, bool)
        self.signals = Signals()
        self.suspect_found, self.completed = self.signals.suspect_found, self.signals.completed
        self.restore_damaged = Mock(return_value=True)
        self.set_held = Mock(return_value=True)


class PromptTests(unittest.TestCase):
    def setUp(self):
        app()
        from PySide6.QtWidgets import QWidget
        self.view = QWidget()
        self.addCleanup(self.view.deleteLater)
        self.hosting = FakeHosting()
        self.toasts = []
        self.ctx = SimpleNamespace(hosting=self.hosting, toast=lambda *a, **k: self.toasts.append(a))
        self.view.web = SimpleNamespace(worlds=[{"worldId": WORLD_ID, "role": "owner"}], start=Mock())

    def prompt(self):
        from sharever_connect.views.damaged_save import DamagedSavePrompt
        with patch("sharever_connect.components.Dialog") as dialog:
            prompt = DamagedSavePrompt(self.view, self.ctx)
            self.hosting.suspect_found.emit(SuspectSave(LOCAL, 3, "2026-12-23T13:05:00Z", "D1"))
        title, body = dialog.call_args.args[1:3]
        self.assertEqual(title, "This save looks damaged")
        self.assertTrue(dialog.call_args.kwargs["confirm"].startswith("Start from the "))
        self.assertEqual(dialog.call_args.kwargs["cancel"], "Cancel")
        return prompt

    def test_cancel_changes_nothing(self):
        from PySide6.QtWidgets import QDialog
        prompt = self.prompt()
        prompt.answered(SuspectSave(LOCAL, 3, "2026-12-23T13:05:00Z", "D1"), QDialog.DialogCode.Rejected.value)
        self.hosting.restore_damaged.assert_not_called()
        self.assertEqual(self.toasts, [])

    def test_confirm_restores_and_starts_a_local_world_in_one_step(self):
        from PySide6.QtWidgets import QDialog
        prompt = self.prompt()
        prompt.answered(SuspectSave(LOCAL, 3, "2026-12-23T13:05:00Z", "D1"), QDialog.DialogCode.Accepted.value)
        self.hosting.restore_damaged.assert_called_once_with(LOCAL, 3, start=True)

    def test_confirm_restores_a_web_world_then_starts_it_from_sharever(self):
        from sharever_connect.views.damaged_save import DamagedSavePrompt
        prompt = DamagedSavePrompt(self.view, self.ctx)
        prompt.start_from_copy(SuspectSave(KEY, 5, "2026-12-23T13:05:00Z", "D3", studio=True))
        self.hosting.restore_damaged.assert_called_once_with(KEY, 5)
        self.view.web.start.assert_not_called()
        self.hosting.completed.emit((), "", False)                  # a poll: not the restore
        self.view.web.start.assert_not_called()
        self.hosting.completed.emit((), "", True)                   # the restore step ended well
        self.view.web.start.assert_called_once_with(self.view.web.worlds[0])
        self.hosting.completed.emit((), "", True)
        self.view.web.start.assert_called_once()                    # only once

    def test_a_failed_restore_doesnt_start(self):
        from sharever_connect.views.damaged_save import DamagedSavePrompt
        prompt = DamagedSavePrompt(self.view, self.ctx)
        prompt.start_from_copy(SuspectSave(KEY, 5, "2026-12-23T13:05:00Z", "D3", studio=True))
        self.hosting.completed.emit((), "Connect couldn’t find that saved copy.", True)
        self.view.web.start.assert_not_called()


class BackupRowsTests(unittest.TestCase):
    def setUp(self):
        app()

    def rows(self, items, share):
        from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget
        from sharever_connect.components import Pill
        from sharever_connect.views.worlds import backup_rows
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        backup_rows(QVBoxLayout(holder), items, "", lambda seq: None, share)
        tags = [pill.text.text() for pill in holder.findChildren(Pill)]
        buttons = [b for b in holder.findChildren(QPushButton) if b.text() == "It’s fine, share it"]
        return tags, buttons

    def test_the_tag_and_button_appear_for_held_copies_only(self):
        now = datetime(2026, 12, 4, tzinfo=UTC)
        shared = []
        tags, buttons = self.rows([fake(2, "automatic", now, 10, held=True), fake(1, "automatic", now, 10)],
                                  shared.append)
        self.assertEqual(tags, ["Looks damaged"])
        self.assertEqual(len(buttons), 1)
        from PySide6.QtCore import Qt
        self.assertEqual(buttons[0].focusPolicy(), Qt.FocusPolicy.NoFocus)
        buttons[0].click()
        self.assertEqual(shared, [2])

    def test_no_button_for_someone_who_doesnt_own_the_world(self):
        now = datetime(2026, 12, 4, tzinfo=UTC)
        tags, buttons = self.rows([fake(2, "automatic", now, 10, held=True)], None)
        self.assertEqual((tags, buttons), (["Looks damaged"], []))

    def test_no_tag_for_good_copies(self):
        now = datetime(2026, 12, 4, tzinfo=UTC)
        self.assertEqual(self.rows([fake(1, "manual", now, 10)], lambda seq: None), ([], []))

    def test_owner_and_share(self):
        from sharever_connect.views.common import WORLDS
        from sharever_connect.views.worlds import share_held, world_owner
        local = World(LOCAL, "TheIsland", "The Island", str(Path(tempfile.gettempdir()) / "x"))
        web = World(KEY, "TheIsland", "Crew Island", str(Path(tempfile.gettempdir()) / "x"), studio=True)
        view = SimpleNamespace(web=SimpleNamespace(worlds=[{"worldId": WORLD_ID, "role": "member"}]))
        views = {WORLDS: view}
        hosting = FakeHosting()
        toasts = []
        ctx = SimpleNamespace(window=SimpleNamespace(views=views), hosting=hosting, toast=lambda *a: toasts.append(a))
        self.assertTrue(world_owner(ctx, local))
        self.assertFalse(world_owner(ctx, web))
        view.web.worlds[0]["role"] = "owner"
        self.assertTrue(world_owner(ctx, web))
        done = []
        self.assertTrue(share_held(ctx, web, 7, then=lambda: done.append(True)))
        hosting.set_held.assert_called_once_with(KEY, 7, False)
        self.assertEqual(done, [True])
        self.assertNotIn(" we ", " ".join(" ".join(t) for t in toasts).lower())


if __name__ == "__main__":
    unittest.main()
