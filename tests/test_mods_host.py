"""Mods part E: a hosted world's mod updates on its Mods tab (boards 18 and 19), with the Mods model, the real
staging, swap, receipts and old-version store in temp folders. A fake Steam makes each "download" on the spot;
nothing runs SteamCMD or ARK and nothing touches a real ARK folder."""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QWidget

from sharever_connect import host_updates_qt, mod_store
from sharever_connect.ark_worlds import read_record, write_record
from sharever_connect.client_mods import UPDATE, ModInfo, ServerMods
from sharever_connect.client_mods_qt import ClientModsModel
from sharever_connect.components import apply_theme
from sharever_connect.host_updates import ASK, AUTO, Choices, HostWorkshop, Room, Short
from sharever_connect.host_updates_qt import HostUpdates
from sharever_connect.mod_store import GIB, LIMIT
from sharever_connect.views import mods_host
from sharever_connect.views.mods_host import (AGAIN, APPLY, CANCEL, DETAILS, DOCTOR, ROLL_BACK, WHAT,
                                              HostUpdatesPanel, WhatChanged, attach_to, banner_words)
from tests.test_client_mods import FakeSocial
from tests.test_mod_store import workshop_item

WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"
OTHER = "5a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PRIMAL, STRUCT = "839162288", "731604991"
TITLES = {PRIMAL: "Primal Fear", STRUCT: "Super Structures"}
DEC_19, DEC_21 = 1766145600, 1766318400   # noon on 19 and 21 Dec 2025


class FakeHosting(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.engine = SimpleNamespace(run=None)
        self.evidence = SimpleNamespace(phase=None)
        self.start_failure = None
        self.busy = False
        self.web_progress = None


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.install = self.root / "hosting"
        (self.install / "server" / "ShooterGame" / "Content" / "Mods").mkdir(parents=True)
        self.workshop = HostWorkshop(self.install)
        self.workshop.state.mkdir(parents=True)
        self.running = False
        self.steam = {PRIMAL: "100", STRUCT: "7"}
        self.fetched = []
        self.gate = None
        self.items = 0

        def acquire(number, cancel, report):   # Steam's newest, made on the spot
            if self.gate is not None:
                self.gate.wait(5)
            self.fetched.append(number)
            version = self.steam[number]
            return self.workshop._publish(number, version, self.item(f"{number}@{version}"), cancel)
        self.enterContext(patch.object(self.workshop, "acquire", side_effect=acquire))
        self.put(PRIMAL, "100")
        self.put(STRUCT, "7")
        self.prepared(WORLD, PRIMAL, STRUCT)
        self.social = FakeSocial({WORLD: {"mods": [{"id": PRIMAL, "enabled": True}, {"id": STRUCT, "enabled": True}]},
                                  OTHER: {"mods": [{"id": PRIMAL, "enabled": True}]}})
        details = lambda numbers: {number: ModInfo(number, TITLES[number], 300 * 1024**2, self.steam[number],  # noqa
                                                   DEC_21) for number in numbers}
        self.model = ClientModsModel(self.social, self.root / "tools", find_game=lambda: None, details=details,
                                     server_root=lambda: self.install,
                                     server_engine=lambda root: ServerMods(root, server_running=lambda: self.running))
        self.addCleanup(self.close, self.model)
        self.hosting = FakeHosting()
        self.worker = SimpleNamespace(closed=False, identity="device", reports={}, now=lambda: 100.0)
        self.toasts = []
        self.ctx = SimpleNamespace(client_mods=self.model, hosting=self.hosting, window=None,
                                   crew=SimpleNamespace(jobs=SimpleNamespace(worker=self.worker)))
        self.updates = HostUpdates(self.ctx, server_running=lambda root: self.running,
                                   workshop=lambda root: self.workshop)
        self.ctx.host_updates = self.updates
        self.done = []   # (world id, outcome) of each finished update or roll back
        self.updates.finished.connect(lambda world, outcome: self.done.append((world, outcome)))
        self.addCleanup(self.drain)

    def item(self, payload):
        self.items += 1
        return workshop_item(self.root / "downloads" / str(self.items), payload.encode())

    def put(self, number, version):
        self.workshop._publish(number, version, self.item(f"{number}@{version}"), threading.Event())
        self.workshop.clean()
        receipt = self.workshop._receipt(number)
        os.utime(receipt, (DEC_19, DEC_19))   # installed on 19 Dec

    def prepared(self, world_id, *numbers):
        write_record(self.workshop.state / f"prepared-{world_id}.json",
                     {"version": 1, "plan": {"scope": [world_id, 7, 5], "map": "TheIsland", "branch": "public",
                                             "build": "1", "depot": "2", "order": list(numbers)},
                      "mods": [read_record(self.workshop._receipt(number)) for number in numbers],
                      "checkedAt": 1766000000})

    def installed(self, number):
        return (self.workshop.content / number / "Content" / "Test.uasset").read_bytes().decode()

    def settle(self, until, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if until():
                return
            time.sleep(0.005)
        self.fail("the host mods work did not finish")

    def idle(self):
        """No look at the files running or on its way."""
        updates = self.updates
        return not updates.looking and not updates.again and not updates.timer.isActive()

    def start(self, hosted=(WORLD,)):
        self.model.track([(WORLD, "Ragnarok Trio"), (OTHER, "Lost Island")], hosted=set(hosted))
        self.updates.track([{"worldId": WORLD, "name": "Ragnarok Trio", "status": "stopped", "hostIsThisDevice": True},
                            {"worldId": OTHER, "name": "Lost Island", "status": "stopped", "hostIsThisDevice": True}])
        self.settle(lambda: self.model.server(WORLD) is not None and WORLD in self.updates.facts)

    def look(self):
        """A fresh look at the files (after anything queued before), as after a refresh."""
        done = []
        self.model.check(then=lambda: done.append(True))
        self.settle(lambda: done and self.idle())
        self.updates.look()
        self.settle(self.idle)

    def steam_update(self, number, version):
        self.steam[number] = version
        self.model.details_at = float("-inf")   # Steam is asked again
        self.look()

    def wait_job(self, count=1):
        """Until ``count`` updates or roll backs have finished."""
        self.settle(lambda: len(self.done) >= count and self.updates.job is None)

    def drain(self):
        if self.gate is not None:
            self.gate.set()
        if self.updates.job is not None:
            self.updates.cancel()
        deadline = time.monotonic() + 8
        while self.updates.job is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.close(self.updates)

    def close(self, model):
        """Closed, and its workers done: one still writing (mod-sizes.json) kept the folder from going."""
        model.close()
        model.quick.shutdown(wait=True)
        model.slow.shutdown(wait=True)

    def banner(self):
        return banner_words(self.updates, WORLD, "Ragnarok Trio")

    def panel(self):
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        panel = HostUpdatesPanel(self.ctx, WORLD, "Ragnarok Trio",
                                 SimpleNamespace(toast=lambda *a: self.toasts.append(a)))
        panel.setParent(holder)
        panel.refresh()
        return panel


class BetweenSessionsTests(Case):
    def test_newer_versions_go_in_by_themselves_while_the_world_is_stopped(self):
        self.start()
        self.assertIsNone(self.banner())
        self.steam_update(PRIMAL, "200")
        self.wait_job()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertTrue(self.workshop.store.has(PRIMAL, "100"))
        self.assertEqual(self.fetched, [PRIMAL])
        self.look()
        self.assertIsNone(self.banner(), "nothing left to say")
        # The players' cards hear of it the way a command's report goes (worlds/report).
        _, report, scope = self.worker.reports[(WORLD, False)]
        self.assertEqual(scope.world_id, WORLD)
        self.assertEqual([(mod["id"], mod["state"], mod.get("version")) for mod in report["mods"]],
                         [(PRIMAL, "installed", "200"), (STRUCT, "installed", "7")])
        self.assertEqual(read_record(self.workshop.state / f"prepared-{WORLD}.json")["mods"][0]["version"], "200")

    def test_the_server_line_no_longer_offers_updates(self):
        self.start()
        self.updates.paused.add(WORLD)    # hold the automatic update for this look
        self.steam_update(PRIMAL, "200")
        self.assertEqual([item.id for item in self.model.server_states[WORLD] if item.state == UPDATE], [PRIMAL])
        self.assertEqual(self.model.server(WORLD).needed, ())
        self.assertFalse(self.model.should_offer(WORLD, "server"))

    def test_ask_first_waits_for_apply(self):
        Choices(self.install).set_mode(WORLD, ASK)
        Choices(self.install).set_mode(OTHER, ASK)
        self.start()
        self.steam_update(PRIMAL, "200")
        self.assertIsNone(self.updates.job)
        words = self.banner()
        self.assertEqual((words.kind, words.title, words.actions),
                         ("waiting", "1 update is waiting for you", (WHAT, APPLY)))
        self.assertEqual(words.text, "Primal Fear · 300 MB")
        self.assertTrue(self.updates.apply(WORLD))
        self.wait_job()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertEqual(Choices(self.install).mode(WORLD), ASK, "the choice stays for the next update")

    def test_nothing_changes_while_the_world_runs(self):
        self.start()
        self.hosting.engine.run = SimpleNamespace(studio_scope=SimpleNamespace(world_id=WORLD))
        self.steam_update(PRIMAL, "200")
        self.assertIsNone(self.updates.job)
        words = self.banner()
        self.assertEqual((words.title, words.text, words.actions),
                         ("1 update waits until the world stops",
                          "Players who join now get the versions this PC is running.", (WHAT,)))
        self.assertFalse(self.updates.apply(WORLD))
        self.hosting.engine.run = SimpleNamespace(studio_scope=SimpleNamespace(world_id=OTHER))
        self.assertEqual(self.banner().title, "1 update waits until Lost Island stops")
        self.hosting.engine.run = None
        self.hosting.changed.emit()
        self.settle(lambda: self.updates.job is not None or self.installed(PRIMAL).endswith("200"))
        self.wait_job()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")

    def test_an_ark_server_connect_didnt_start_holds_the_updates_too(self):
        self.running = True
        self.start()
        self.steam_update(PRIMAL, "200")
        self.assertIsNone(self.updates.job)
        words = self.banner()
        self.assertEqual((words.kind, words.title), ("running", "1 update waits until the ARK server stops"))
        self.assertFalse(self.updates.apply(WORLD))
        self.running = False
        self.look()
        self.wait_job()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")

    def test_a_start_makes_a_running_update_step_aside_before_files_move(self):
        self.start()
        self.gate = threading.Event()
        self.steam_update(PRIMAL, "200")
        self.settle(lambda: self.updates.job is not None)
        words = self.banner()
        self.assertEqual((words.kind, words.title, words.actions), ("working", "Updating mod 1 of 1", (CANCEL,)))
        self.assertIn("the old files stay in place until the new ones pass the check", words.text)
        self.updates.track([{"worldId": WORLD, "name": "Ragnarok Trio", "status": "starting",
                             "hostIsThisDevice": True}])
        self.assertTrue(self.updates.job.yielded)
        self.gate.set()
        self.wait_job()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        self.assertNotIn(WORLD, self.updates.errors, "a start taking over is nothing to report")
        self.assertEqual(self.banner().kind, "running")

    def test_cancel_stops_it_and_it_doesnt_start_again_by_itself(self):
        self.start()
        self.gate = threading.Event()
        self.steam_update(PRIMAL, "200")
        self.settle(lambda: self.updates.job is not None)
        self.updates.cancel()
        self.gate.set()
        self.wait_job()
        self.look()
        self.assertIsNone(self.updates.job)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        self.assertEqual(self.banner().title, "1 update is waiting for you")
        self.assertTrue(self.updates.apply(WORLD), "Apply still works")
        self.wait_job(2)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")

    def test_files_that_fail_the_check_change_nothing_and_say_so(self):
        self.start()
        real, calls = mod_store.fingerprint, []

        def wrong_after_the_swap(*paths, cancel=None):
            calls.append(paths)
            return "0" * 64 if len(calls) == 2 else real(*paths, cancel=cancel)
        with patch.object(mod_store, "fingerprint", side_effect=wrong_after_the_swap):
            self.steam_update(PRIMAL, "200")
            self.wait_job()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        words = self.banner()
        self.assertEqual((words.kind, words.title, words.actions),
                         ("problem", "Primal Fear didn’t pass the file check", (AGAIN,)))
        self.assertEqual(words.text, "Nothing was changed. The world still starts with the files from 19\u00a0Dec. "
                                     "(code M52)")
        self.look()
        self.assertIsNone(self.updates.job, "no automatic try again right away")
        self.assertTrue(self.updates.apply(WORLD))
        self.wait_job(2)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertNotIn(WORLD, self.updates.errors)

    def test_old_files_that_dont_fit_wait_for_the_host(self):
        room = Room(LIMIT + GIB, LIMIT, ("Primal Fear",), 15 * GIB, "D:", 200 * GIB)
        self.enterContext(patch.object(host_updates_qt, "room_for", return_value=room))
        self.start()
        self.steam_update(PRIMAL, "200")
        self.assertIsNone(self.updates.job)
        words = self.banner()
        self.assertEqual((words.kind, words.text), ("waiting", "Primal Fear · 300 MB · the old files need more room"))
        self.assertEqual(self.workshop.store.limit, LIMIT, "never raised without the host")
        panel = self.panel()
        with patch.object(panel, "ask_room", return_value="raise"):
            panel.apply()
        self.wait_job()
        self.assertEqual(self.workshop.store.limit, 15 * GIB)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")

    def test_updating_without_keeping_old_files_is_the_hosts_choice(self):
        room = Room(LIMIT + GIB, LIMIT, ("Primal Fear",), 15 * GIB, "D:", 200 * GIB)
        self.enterContext(patch.object(host_updates_qt, "room_for", return_value=room))
        self.start()
        self.steam_update(PRIMAL, "200")
        panel = self.panel()
        with patch.object(panel, "ask_room", return_value=None):
            panel.apply()
        self.assertIsNone(self.updates.job, "Not now changes nothing")
        with patch.object(panel, "ask_room", return_value="skip"):
            panel.apply()
        self.wait_job()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertFalse(self.workshop.store.has(PRIMAL, "100"))
        self.assertEqual(self.workshop.store.limit, LIMIT)

    def test_a_short_drive_waits_for_the_host(self):
        self.enterContext(patch.object(host_updates_qt, "space_for", return_value=Short("D:", 5 * GIB, GIB)))
        self.start()
        self.steam_update(PRIMAL, "200")
        self.assertIsNone(self.updates.job)
        self.assertEqual(self.banner().text, "Primal Fear · 300 MB · D: needs more free space")


class RollBackTests(Case):
    def fail_start(self):
        self.hosting.start_failure = {"worldId": WORLD, "at": time.time() + 1, "step": 2,
                                      "reason": "ARK closed before the world was ready."}
        self.hosting.changed.emit()
        self.look()

    def updated(self, keep=True):
        Choices(self.install).set_mode(WORLD, ASK)
        Choices(self.install).set_mode(OTHER, ASK)
        self.start()
        self.steam_update(PRIMAL, "200")
        self.updates.apply(WORLD, keep=keep)
        self.wait_job()
        self.look()

    def test_a_start_that_fails_after_an_update_can_go_back_without_a_download(self):
        self.updated()
        self.fail_start()
        words = self.banner()
        self.assertEqual((words.kind, words.title, words.actions),
                         ("failed", "Ragnarok Trio didn’t start after the update", (DETAILS, ROLL_BACK)))
        today = mods_host.day_text(time.time())
        self.assertEqual(words.text, f"Primal Fear from {today} is the likely cause. The files from 19\u00a0Dec are still "
                                     "on this PC. (code M55)")
        fetched = list(self.fetched)
        self.assertTrue(self.updates.roll_back(WORLD))
        self.wait_job(2)
        self.look()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        self.assertEqual(self.fetched, fetched, "no download")
        self.assertEqual(Choices(self.install).held(WORLD), {PRIMAL: "100"})
        words = self.banner()
        self.assertEqual((words.kind, words.title), ("waiting", "1 update is waiting for you"))
        _, report, _ = self.worker.reports[(WORLD, False)]
        self.assertEqual(report["mods"][0], {"id": PRIMAL, "state": "installed", "version": "100"})
        Choices(self.install).set_mode(WORLD, AUTO)   # even between sessions, the rolled back mod waits
        self.look()
        self.assertIsNone(self.updates.job)
        self.assertTrue(self.updates.apply(WORLD))   # Apply brings the newer files back, still no download
        self.wait_job(3)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertEqual(self.fetched, fetched)
        self.assertEqual(Choices(self.install).held(WORLD), {})

    def test_without_the_old_files_mod_doctor_is_offered(self):
        self.updated(keep=False)
        self.fail_start()
        words = self.banner()
        self.assertEqual((words.text, words.actions, words.note),
                         ("The older mod files are no longer on this PC. (code M60)", (DETAILS, DOCTOR),
                          mods_host.NO_ROLL_BACK_NOTE))
        self.assertFalse(self.updates.roll_back(WORLD))

    def test_a_world_that_ran_fine_after_the_update_offers_no_roll_back(self):
        self.updated()
        self.hosting.engine.run = SimpleNamespace(studio_scope=SimpleNamespace(world_id=WORLD))
        self.hosting.evidence.phase = SimpleNamespace(name="READY")
        self.look()
        self.hosting.engine.run = None
        self.fail_start()
        self.assertIsNone(self.updates.failure(WORLD))

    def test_a_kept_copy_that_changed_is_not_used_and_mod_doctor_is_offered(self):
        self.updated()
        self.fail_start()
        kept = self.workshop.store.get(PRIMAL, "100")
        (kept.path / "content" / "Content" / "Test.uasset").write_bytes(b"changed")
        self.assertTrue(self.updates.roll_back(WORLD))
        self.wait_job(2)
        self.look()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        words = self.banner()
        self.assertEqual((words.kind, words.title, words.actions),
                         ("problem", "Primal Fear couldn’t go back", (DOCTOR,)))
        self.assertEqual(words.text, "The files kept for it changed on this PC, so Connect removed them. Nothing "
                                     "else changed. (code M56)")

    def test_a_start_that_stopped_before_the_mods_ran_isnt_the_updates_doing(self):
        self.updated()
        self.hosting.start_failure = {"worldId": WORLD, "at": time.time() + 1, "step": 0,
                                      "reason": "Steam couldn’t be reached."}
        self.look()
        self.assertIsNone(self.updates.failure(WORLD))
        self.assertIsNone(self.banner())

    def test_the_roll_back_card_closes(self):
        self.updated()
        self.fail_start()
        self.updates.dismiss_failure(WORLD)
        self.assertIsNone(self.updates.failure(WORLD))


class GoneWorldTests(Case):
    """A world's kept-for record goes only on a definite answer from sharever.app."""

    def setUp(self):
        super().setUp()
        self.store = self.workshop.store
        self.store.protect(WORLD, {PRIMAL: "100"})
        self.store.protect(OTHER, {STRUCT: "7"})
        self.deleted = set()
        self.hosting.engine.web_deleted = lambda world_id: world_id in self.deleted

    def track(self, *worlds):
        self.updates.track(list(worlds))
        self.look()

    def test_a_world_another_pc_hosts_now_keeps_its_record(self):
        """Hosted elsewhere is not gone (22 Dec review): it may come back to this PC, and its kept versions with
        it. Only a definite delete releases the record."""
        self.start()
        self.track({"worldId": WORLD, "name": "Ragnarok Trio", "status": "stopped", "hostIsThisDevice": True},
                   {"worldId": OTHER, "name": "Lost Island", "status": "running", "hostIsThisDevice": False,
                    "hostDeviceId": "device-2"})
        self.assertEqual(self.store.protected_worlds(), {WORLD, OTHER})

    def test_a_world_deleted_on_sharever_is_released(self):
        self.start()
        self.deleted.add(OTHER)
        self.look()
        self.assertEqual(self.store.protected_worlds(), {WORLD})

    def test_deleted_is_read_on_the_ui_thread_and_ids_match_in_any_case(self):
        import threading
        self.start()
        threads = []

        def deleted(world_id):
            threads.append(threading.current_thread() is threading.main_thread())
            return world_id.lower() == OTHER.lower()
        self.hosting.engine.web_deleted = deleted
        self.updates.track([{"worldId": WORLD.upper(), "name": "Ragnarok Trio", "hostIsThisDevice": True},
                            {"worldId": OTHER.upper(), "name": "Lost Island", "hostIsThisDevice": True}])
        self.look()
        self.assertEqual(self.store.protected_worlds(), {WORLD})
        self.assertTrue(threads and all(threads), "asked on the UI thread only")

    def test_a_kept_for_world_not_listed_anywhere_is_still_asked_about(self):
        self.store.protect("4b7c2d1e-0000-4000-8000-00000000abcd", {STRUCT: "7"})
        self.deleted.add("4b7c2d1e-0000-4000-8000-00000000abcd")
        self.start()
        self.look()
        self.assertEqual(self.store.protected_worlds(), {WORLD, OTHER})

    def test_no_definite_answer_releases_nothing(self):
        self.start()
        self.track()                                                 # an empty list (offline, first start)
        self.track({"worldId": WORLD, "name": "Ragnarok Trio"})     # OTHER merely missing from a list
        self.track({"worldId": OTHER, "name": "Lost Island", "hostIsThisDevice": False, "hostDeviceId": None})
        self.track({"worldId": OTHER, "name": "Lost Island", "hostIsThisDevice": False, "hostDeviceId": "device-2",
                    "startingHere": True})
        self.hosting.engine.web_deleted = lambda world_id: (_ for _ in ()).throw(RuntimeError("no journal"))
        self.look()
        self.assertEqual(self.store.protected_worlds(), {WORLD, OTHER})

    def test_the_card_says_when_a_protected_copy_was_removed(self):
        self.start()
        self.store.protect(WORLD, {PRIMAL: "100", STRUCT: "7"})
        write_record(self.workshop.state / mod_store.LOST,
                     {"lost": [{"id": PRIMAL, "version": "90", "worlds": [WORLD], "at": 1}]})
        self.look()
        panel = self.panel()
        self.assertFalse(panel.card.lost.isHidden())
        self.assertEqual(panel.card.lost.text(), "The files of Primal Fear kept for Ragnarok Trio changed on this PC, "
                                                 "so Connect removed them. The next good run keeps the files in "
                                                 "place. (code M36)")


class PanelTests(Case):
    def test_the_card_says_which_old_files_are_kept_for_which_world(self):
        self.start()
        self.hosting.engine.run = SimpleNamespace(studio_scope=SimpleNamespace(world_id=WORLD))
        self.hosting.evidence.phase = SimpleNamespace(name="PLAYING")   # it ran well on 100
        self.look()
        self.hosting.engine.run = None
        self.assertEqual(self.workshop.store.protected()[(PRIMAL, "100")], (WORLD,))
        self.steam_update(PRIMAL, "200")   # goes in by itself between sessions
        self.wait_job()
        self.look()
        panel = self.panel()
        self.assertEqual(self.updates.facts[WORLD].protected, ((PRIMAL, "100", (WORLD,)),))
        self.assertEqual(panel.card.kept_shown, (("Primal Fear", ("Ragnarok Trio",)),))
        tags = [widget.text() for widget in panel.card.findChildren(QLabel) if widget.property("role") == "tag"]
        self.assertIn("Kept for Ragnarok Trio", tags)
        self.assertNotIn("oldest go first", mods_host.STORE_TIP)
        self.assertEqual(mods_host.kept_for_lines(((STRUCT, "7", (WORLD, OTHER)),), None, lambda world: ""),
                         ((f"Mod {STRUCT}", ("a world on this PC",)),))

    def test_the_card_shows_the_choice_and_the_old_files(self):
        self.start()
        panel = self.panel()
        self.assertFalse(panel.isHidden())
        self.assertTrue(panel.banner.isHidden(), "nothing to say yet")
        self.assertTrue(panel.card.auto.isChecked())
        self.assertEqual(panel.card.store_text.text(), "0 MB of 10 GB on this PC")
        panel.card.ask.click()
        self.settle(lambda: Choices(self.install).mode(WORLD) == ASK)
        self.look()
        self.assertTrue(panel.card.ask.isChecked())

    def test_the_banner_and_its_buttons(self):
        Choices(self.install).set_mode(WORLD, ASK)
        Choices(self.install).set_mode(OTHER, ASK)
        self.start()
        self.steam_update(PRIMAL, "200")
        panel = self.panel()
        self.assertEqual(panel.banner.title.text(), "1 update is waiting for you")
        shown = [text for text, control in ((c.text(), c) for c in panel.banner.findChildren(QPushButton))
                 if not control.isHidden()]
        self.assertEqual(shown, ["What changed", "Apply"])
        with patch.object(mods_host.WhatChanged, "exec", return_value=QDialog.DialogCode.Accepted):
            panel.banner.buttons[WHAT].click()
        self.wait_job()
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertEqual(self.toasts[-1][0], "Primal Fear updated")

    def test_what_changed_says_what_apply_does(self):
        Choices(self.install).set_mode(WORLD, ASK)
        Choices(self.install).set_mode(OTHER, ASK)
        self.start(hosted=(WORLD, OTHER))
        self.steam_update(PRIMAL, "200")
        facts = self.updates.facts[WORLD]
        dialog = WhatChanged(None, facts, "Ragnarok Trio", also=["Lost Island"])
        self.addCleanup(dialog.deleteLater)
        texts = [child.text() for child in dialog.findChildren(QWidget) if hasattr(child, "text")
                 and callable(child.text) and isinstance(child.text(), str)]
        self.assertIn("19\u00a0Dec → 21\u00a0Dec · 300 MB", texts)
        self.assertIn("When you press Apply.", texts)
        self.assertIn("Kept on this PC for a roll back.", texts)
        self.assertIn("Lost Island on this PC uses it too.", texts)
        self.assertIn("Change notes", texts)
        self.assertEqual((dialog.cancel_button.text(), dialog.confirm_button.text()), ("Not now", "Apply"))
        running = WhatChanged(None, facts, "Ragnarok Trio", running=True)
        self.addCleanup(running.deleteLater)
        self.assertIsNone(running.cancel_button)
        self.assertEqual(running.confirm_button.text(), "Close")

    def test_hidden_for_a_world_this_pc_doesnt_host(self):
        self.start()
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        panel = HostUpdatesPanel(self.ctx, OTHER, "Lost Island")
        panel.setParent(holder)
        panel.refresh()
        self.assertTrue(panel.isHidden())

    def test_the_world_pages_hook_puts_it_at_the_top_of_the_mods_tab(self):
        from sharever_connect.views.world_mods import WorldModsTab
        social = FakeSocial({WORLD: {"worldId": WORLD, "revision": 5, "role": "owner", "canEdit": True, "mods": []}})
        tab = WorldModsTab(("web", {"worldId": WORLD, "name": "Ragnarok Trio"}), social.call, lambda *a: None)
        self.addCleanup(tab.deleteLater)
        panel = attach_to(tab, self.ctx)
        self.assertIs(tab.layout().itemAt(0).widget(), panel)
        self.assertEqual(panel.world_name, "Ragnarok Trio")
        self.assertIsNone(attach_to(tab, SimpleNamespace()), "no Mods model: nothing to show")



class OutsideServerTests(Case):
    """build23 review: the files were looked at on every hosting poll before; now only when hosting changes. An
    ARK server Connect didn't start changes nothing in hosting's evidence (no run of Connect's own, so it stays
    "stopped"), so its closing was never noticed and updates waited for good. While one runs, one look a minute."""

    def test_hosting_evidence_doesnt_move_for_a_server_connect_didnt_start(self):
        from sharever_connect.ark_hosting import ArkHosting, Phase
        seen = []
        engine = ArkHosting(self.root / "worlds.json", seen.append)
        # The engine reads only Connect's own run: with none, a server someone else started stays unseen.
        engine.observe()
        engine.observe()
        self.assertEqual({item.phase for item in seen}, {Phase.STOPPED})
        self.assertEqual(len({item.process_running for item in seen}), 1, "the same evidence each poll")

    def test_an_outside_server_is_looked_at_again_until_it_closes(self):
        self.running = True
        self.start()
        self.assertTrue(self.updates.server_up)
        check = self.updates.server_check
        self.assertTrue(check.isActive() and check.isSingleShot())
        self.assertEqual(check.interval(), host_updates_qt.SERVER_CHECK_MS)
        self.assertEqual(self.banner_busy(), "the ARK server")
        self.running = False   # it closed: no hosting change says so
        check.timeout.emit()
        self.settle(self.idle)
        self.assertFalse(self.updates.server_up)
        self.assertFalse(check.isActive(), "nothing armed once no server runs")
        self.assertEqual(self.banner_busy(), "")

    def test_nothing_is_armed_for_connects_own_run_or_no_server(self):
        self.start()
        self.assertFalse(self.updates.server_check.isActive())
        self.running = True
        self.hosting.engine.run = SimpleNamespace(studio_scope=SimpleNamespace(world_id=WORLD))
        self.updates.look()
        self.settle(self.idle)
        self.assertTrue(self.updates.server_up)
        self.assertFalse(self.updates.server_check.isActive(), "Connect's own run: its stop is a hosting change")
        self.hosting.engine.run = None

    def banner_busy(self):
        return self.updates.busy_here()


if __name__ == "__main__":
    unittest.main()
