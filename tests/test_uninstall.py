import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect.game_discovery import MANAGED_MARK, MANAGED_MARKER
from sharever_connect.local import Paths
from sharever_connect import uninstall
from sharever_connect.uninstall import UnsafePath, WindowsEnvironment, plan, remove_tree, run


class FakeEnvironment(WindowsEnvironment):
    """Real files in a temp folder; Windows firewall/registry/MSI replaced by in-memory state."""

    def __init__(self, paths, *, running=False, rules=(), autostart=(), msi=None, firewall_ok=True, network=None):
        super().__init__(paths, network=network)
        self.running = running
        self.rules = list(rules)
        self.autostart = list(autostart)
        self.msi = msi
        self.firewall_ok = firewall_ok
        self.scheduled = None
        self.identity_removed = False

    def remove_app_identity(self):
        self.identity_removed = True
        return True

    def hosting_running(self):
        if isinstance(self.running, Exception):
            raise self.running
        return self.running

    def firewall_rules(self):
        return list(self.rules)

    def remove_firewall_rules(self, names):
        if self.firewall_ok:
            self.rules.clear()
        return self.firewall_ok

    def autostart_entries(self):
        return list(self.autostart)

    def remove_autostart(self, name):
        self.autostart.remove(name)

    def msi_install(self):
        return self.msi

    def schedule_after_exit(self, targets, product_code):
        self.scheduled = (list(targets), product_code)
        return True


def write(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class UninstallTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.paths = Paths(self.base / "LocalAppData/Sharever/Connect")
        self.paths.create()
        write(self.paths.state / "device-v2.dpapi", b"sealed")
        write(self.paths.state / "device-v2.old.dpapi", b"sealed")   # a key that was replaced
        write(self.paths.state / "commands-v2.sqlite3", b"journal")
        write(self.paths.state / "preferences.json", b"{}")
        write(self.paths.logs / "connect.jsonl", b"{}\n")
        # Default managed server folder inside Connect's folder, plus one the user chose elsewhere.
        self.inside = self.managed(self.paths.root / "hosting")
        self.elsewhere = self.managed(self.base / "Games/ShareverServer")
        (self.paths.state / "game-folders.json").write_text(
            json.dumps({"version": 1, "manual": [], "hosting": str(self.elsewhere)}), encoding="utf-8")
        # Things that must never be touched.
        self.steam = write(self.base / "Steam/steamapps/common/ARK/ShooterGame.exe")
        self.unmarked = write(self.base / "Games/NotManaged/world.ark")
        self.neighbour = write(self.base / "LocalAppData/Sharever/Other/keep.txt")

    def managed(self, root):
        write(root / "server/ShooterGame/Saved/SavedArks/TheIsland.ark", b"world")
        (root / MANAGED_MARKER).write_text(json.dumps(MANAGED_MARK), encoding="utf-8")
        return root

    def env(self, **options):
        return FakeEnvironment(self.paths, **options)

    def assert_untouched(self):
        for path in (self.steam, self.unmarked, self.neighbour):
            self.assertTrue(path.exists(), path)

    def test_plan_measures_items_and_keeps_worlds_by_default_choice(self):
        items = plan(True, env=self.env(rules=["Sharever Connect Local ARK abc"]))
        kinds = {item.kind: item for item in items}
        self.assertEqual(kinds["credentials"].size_bytes, len(b"sealed"))
        self.assertTrue(kinds["credentials"].will_remove)
        servers = [item for item in items if item.kind == "server"]
        self.assertEqual({Path(item.path) for item in servers}, {self.inside, self.elsewhere})
        self.assertTrue(all(not item.will_remove and item.size_bytes > 0 for item in servers))
        self.assertIn("firewall", kinds)
        self.assertTrue(all(item.will_remove for item in plan(False, env=self.env()) if item.kind == "server"))
        self.assertTrue((self.paths.state / "device-v2.dpapi").exists())  # planning changes nothing

    def test_running_world_blocks_everything(self):
        for running in (True, RuntimeError("unknown")):
            with self.subTest(running=running):
                results = run(False, env=self.env(running=running))
                self.assertEqual([(r.step, r.ok) for r in results], [("hosting", False)])
                self.assertTrue((self.paths.state / "device-v2.dpapi").exists())
                self.assertTrue(self.inside.exists() and self.elsewhere.exists())

    def test_keep_worlds_removes_connect_data_but_not_server_folders(self):
        env = self.env(rules=["Sharever Connect Local ARK abc"], autostart=["Sharever Connect"])
        results = {r.step: r for r in run(True, env=env)}
        self.assertTrue(all(r.ok is not False for r in results.values()), results)
        self.assertFalse((self.paths.state).exists())
        self.assertFalse((self.paths.logs).exists())
        self.assertTrue((self.inside / "server/ShooterGame/Saved/SavedArks/TheIsland.ark").exists())
        self.assertTrue((self.elsewhere / "server/ShooterGame/Saved/SavedArks/TheIsland.ark").exists())
        self.assertIn(str(self.elsewhere), results["servers"].detail)
        self.assertEqual(env.rules, [])
        self.assertEqual(env.autostart, [])
        self.assertIn("still on your list", results["device"].detail)
        self.assert_untouched()

    def test_delete_worlds_removes_marked_folders_and_connect_folder(self):
        env = self.env(msi=("{11111111-2222-3333-4444-555555555555}", self.base / "Programs/Sharever Connect"))
        results = {r.step: r for r in run(False, env=env)}
        self.assertTrue(results["servers"].ok)
        self.assertFalse(self.inside.exists())
        self.assertFalse(self.elsewhere.exists())
        self.assertFalse(self.paths.root.exists())
        self.assertIsNone(results["program"].ok)  # Windows Installer finishes after exit
        self.assertEqual(env.scheduled[1], "{11111111-2222-3333-4444-555555555555}")
        self.assert_untouched()

    @unittest.skipUnless(os.name == "nt", "Windows keeps open files from being deleted")
    def test_connect_own_open_log_is_finished_after_exit_not_claimed_done(self):
        env = self.env()
        with open(self.paths.logs / "connect.jsonl", "ab"):
            results = {r.step: r for r in run(False, env=env)}
        self.assertIsNone(results["app_data"].ok)
        targets, product = env.scheduled
        self.assertIn(("tree", self.paths.logs), targets)
        self.assertIn(("empty", self.paths.root), targets)
        self.assertIsNone(product)
        self.assertFalse((self.paths.state / "device-v2.dpapi").exists())
        self.assertFalse((self.paths.state / "device-v2.old.dpapi").exists())

    def network(self):
        folder = self.base / "AppData/Roaming/Sharever/Network"
        for name in ("identity.json", "api-token", "netd.log", "netd.log.1"):
            write(folder / name, b"secret")
        return folder

    def test_sharever_network_folder_is_planned_and_removed(self):
        folder = self.network()
        env = self.env(network=folder)
        items = [item for item in plan(True, env=env) if item.kind == "network"]
        self.assertEqual([(Path(item.path), item.size_bytes, item.will_remove) for item in items],
                         [(folder, 4 * len(b"secret"), True)])
        results = {r.step: r for r in run(True, env=env)}
        self.assertIs(results["network"].ok, True)
        self.assertFalse(folder.exists())
        self.assertFalse(folder.parent.exists())  # the empty Sharever folder in AppData goes too
        self.assert_untouched()

    def test_sharever_network_is_kept_out_of_test_and_missing_folders(self):
        self.assertIsNone(WindowsEnvironment(self.paths).network_root())  # never the real %APPDATA%
        results = {r.step: r for r in run(True, env=self.env())}
        self.assertIs(results["network"].ok, True)
        self.assertNotIn("network", {item.kind for item in plan(True, env=self.env())})

    @unittest.skipUnless(os.name == "nt", "Windows keeps open files from being deleted")
    def test_open_netd_log_is_finished_after_exit(self):
        folder = self.network()
        env = self.env(network=folder)
        with open(folder / "netd.log", "ab"):
            results = {r.step: r for r in run(True, env=env)}
        self.assertIsNone(results["network"].ok)
        self.assertFalse((folder / "identity.json").exists())
        self.assertFalse((folder / "api-token").exists())
        targets, _ = env.scheduled
        self.assertIn(("file", folder / "netd.log"), targets)
        self.assertIn(("empty", folder), targets)

    def test_failed_firewall_removal_is_reported_not_claimed(self):
        results = {r.step: r for r in run(True, env=self.env(rules=["Sharever Connect Local ARK abc"],
                                                              firewall_ok=False))}
        self.assertIs(results["firewall"].ok, False)

    def test_unmarked_or_steam_folders_are_never_managed(self):
        (self.paths.state / "game-folders.json").write_text(
            json.dumps({"hosting": str(self.unmarked.parent)}), encoding="utf-8")
        steam_like = self.managed(self.base / "SteamLib")
        (steam_like / "steamapps").mkdir()
        (self.paths.state / "ark-local-worlds.json").write_text(
            json.dumps({"worlds": [{"install": str(steam_like)}]}), encoding="utf-8")
        self.assertEqual(self.env().managed_roots(), [self.inside])

    def test_remove_tree_refuses_outside_roots(self):
        with self.assertRaises(UnsafePath):
            remove_tree(self.steam, [self.paths.root])
        self.assertTrue(self.steam.exists())

    @unittest.skipUnless(os.name == "nt", "Windows junction check")
    def test_junction_inside_connect_folder_is_unlinked_not_followed(self):
        target = write(self.base / "Precious/save.ark")
        junction = self.paths.state / "link"
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(target.parent)],
                              capture_output=True, check=False)
        if made.returncode:
            self.skipTest("Could not create a junction")
        results = {r.step: r for r in run(True, env=self.env())}
        self.assertIsNot(results["app_data"].ok, False)
        self.assertFalse(junction.exists())
        self.assertTrue(target.exists())


    def test_before_removal_runs_once_before_anything_is_deleted(self):
        seen = []
        env = self.env()
        run(True, env=env, before_removal=lambda: seen.append((self.paths.state / "device-v2.dpapi").exists()))
        self.assertEqual(seen, [True])
        self.assertTrue(env.identity_removed)
        self.assertFalse(self.paths.state.exists())

    def test_the_device_step_says_whether_this_pc_left_the_account(self):
        from sharever_connect.uninstall import DEVICE_FORGOTTEN
        results = {r.step: r for r in run(True, env=self.env(), before_removal=lambda: [None, DEVICE_FORGOTTEN])}
        self.assertIn("removed from your Sharever account", results["device"].detail)
        results = {r.step: r for r in run(True, env=self.env(), before_removal=lambda: [None])}
        self.assertIn("still on your list", results["device"].detail)

    def test_before_removal_is_skipped_when_a_world_runs_and_its_failure_does_not_stop_removal(self):
        seen = []
        run(True, env=self.env(running=True), before_removal=lambda: seen.append(1))
        self.assertEqual(seen, [])

        def broken():
            raise RuntimeError("netd gone")
        results = {r.step: r for r in run(True, env=self.env(), before_removal=broken)}
        self.assertTrue(results["hosting"].ok)
        self.assertFalse(self.paths.state.exists())

    # 0.3.2: what the 0.3.1 removal left behind ----------------------------------------------------

    @unittest.skipUnless(os.name == "nt", "Windows keeps open files from being deleted")
    def test_open_command_journal_finishes_after_exit_instead_of_failing(self):
        env = self.env()
        with open(self.paths.state / "commands-v2.sqlite3", "ab"):   # the command journal, still open
            results = {r.step: r for r in run(False, env=env)}
        self.assertIsNone(results["device"].ok)
        self.assertIn("after Connect closes", results["device"].detail)
        self.assertFalse((self.paths.state / "device-v2.dpapi").exists())   # the sign-in itself is gone now
        targets, _ = env.scheduled
        self.assertIn(("file", self.paths.state / "commands-v2.sqlite3"), targets)
        self.assertIn(("empty", self.paths.root), targets)
        self.assertIn(("empty", self.paths.root.parent), targets)
        # Every file comes before the folders that hold it.
        kinds = [kind for kind, _ in targets]
        self.assertEqual(kinds, sorted(kinds, key=lambda kind: kind == "empty"))
        self.assertFalse(any(result.ok is False for result in results.values()), results)

    def test_files_of_connect_0_2_are_removed_and_the_sharever_folder_goes_when_empty(self):
        sharever = self.paths.root.parent
        legacy = [write(sharever / name, b"old") for name in uninstall.LEGACY_FILES]
        other = write(sharever / "logs/someone-else.log", b"keep")
        items = [item for item in plan(True, env=self.env()) if item.path == str(sharever)]
        self.assertEqual([(item.kind, item.size_bytes) for item in items], [("app_data", 3 * len(legacy))])
        run(False, env=self.env())
        self.assertFalse(any(path.exists() for path in legacy))
        self.assertTrue(other.exists())          # only the exact 0.2 names, never a whole folder
        self.assert_untouched()

        other.unlink()
        self.neighbour.unlink()
        self.neighbour.parent.rmdir()
        write(sharever / "preferences.json", b"old")
        write(self.paths.logs / "connect.jsonl")
        run(False, env=self.env())
        self.assertFalse(sharever.exists())      # %LOCALAPPDATA%\Sharever is gone entirely

    def test_keeping_worlds_leaves_the_server_folder_and_removes_the_rest(self):
        sharever = self.paths.root.parent
        write(sharever / "desktop-window.ini", b"old")
        run(True, env=self.env())
        self.assertFalse((sharever / "desktop-window.ini").exists())
        self.assertTrue((self.inside / "server/ShooterGame/Saved/SavedArks/TheIsland.ark").exists())
        self.assertEqual(sorted(path.name for path in self.paths.root.iterdir()), ["hosting"])

    def test_keeping_worlds_keeps_what_connect_knows_about_them(self):
        # 0.4.8: a reinstall on the laptop lost TEST2's only save record. The world list and the save
        # packages stay with the kept saves; the sign-in and per-run state still go.
        write(self.paths.state / "ark-local-worlds.json", b"{}")
        write(self.paths.state / "world-access.dpapi", b"sealed")
        package = write(self.paths.state / "handover/replicas-out/w/w-e1-s1.sharever-world", b"save")
        run(True, env=self.env())
        self.assertTrue(package.exists())
        self.assertTrue((self.paths.state / "ark-local-worlds.json").exists())
        self.assertTrue((self.paths.state / "world-access.dpapi").exists())
        for gone in ("device-v2.dpapi", "commands-v2.sqlite3", "preferences.json"):
            self.assertFalse((self.paths.state / gone).exists(), gone)
        self.assertFalse(self.paths.logs.exists())
        labels = {item.label for item in plan(True, env=self.env())}
        self.assertIn("Connect settings and logs", labels)

    def test_deleting_worlds_also_deletes_what_connect_knew_about_them(self):
        write(self.paths.state / "ark-local-worlds.json", b"{}")
        write(self.paths.state / "handover/replicas-out/w/w-e1-s1.sharever-world", b"save")
        run(False, env=self.env())
        self.assertFalse(self.paths.root.exists())

    def test_plan_is_fast_and_lists_everything_even_when_time_runs_out(self):
        for index in range(300):
            write(self.inside / f"server/ShooterGame/Content/file{index}.bin", b"0123456789")
        exact = {item.path: item.size_bytes for item in plan(True, env=self.env())}
        self.assertEqual(exact[str(self.inside)], 300 * 10 + len(b"world") + len(json.dumps(MANAGED_MARK)))
        # The Connect folder's own size leaves out the server folder inside it.
        self.assertLess(exact[str(self.paths.root)], 300 * 10)
        rushed = plan(True, env=self.env(), seconds=0)
        self.assertEqual({item.path for item in rushed}, set(exact))       # same list, sizes unknown
        self.assertEqual({item.path: item.size_bytes for item in rushed if item.kind == "server"},
                         {str(self.inside): 0, str(self.elsewhere): 0})

    def test_tree_size_counts_files_once_and_skips_links_and_excluded_folders(self):
        import time

        folder = self.base / "Sizes"
        write(folder / "a.bin", b"12345")
        write(folder / "sub/b.bin", b"123")
        write(folder / "skip/c.bin", b"1234567")
        self.assertEqual(uninstall.tree_size(folder), 15)
        self.assertEqual(uninstall.tree_size(folder, exclude=[folder / "skip"]), 8)
        self.assertEqual(uninstall.tree_size(folder / "a.bin"), 5)
        self.assertEqual(uninstall.tree_size(folder / "missing"), 0)
        self.assertIsNone(uninstall.tree_size(folder, time.monotonic() - 1))

    def test_a_declined_windows_prompt_is_reported_clearly(self):
        env = self.env(rules=["sharever-netd", "Sharever Network"])

        def declined(names):
            raise uninstall.ElevationDeclined()
        env.remove_firewall_rules = declined
        results = {r.step: r for r in run(True, env=env)}
        self.assertIs(results["firewall"].ok, False)
        self.assertIn("didn’t allow it", results["firewall"].detail)
        self.assertIn("sharever-netd, Sharever Network", results["firewall"].detail)
        self.assertFalse(self.paths.state.exists())   # the rest of the removal still ran

    def test_a_firewall_that_cannot_be_read_is_logged_and_does_not_stop_planning(self):
        env = self.env()

        def unreadable():
            raise RuntimeError("PowerShell exited with 1")
        env.firewall_rules = unreadable
        with self.assertLogs("sharever_connect.uninstall", "WARNING"):
            items = plan(True, env=env)
        self.assertNotIn("firewall", {item.kind for item in items})
        with self.assertLogs("sharever_connect.uninstall", "ERROR") as logged:
            results = {r.step: r for r in run(True, env=env)}
        self.assertIs(results["firewall"].ok, False)
        self.assertIn("PowerShell exited with 1", "\n".join(logged.output))

    def test_firewall_script_matches_by_name_and_by_program_folder(self):
        folders = [Path("C:/Program Files/Sharever Connect"), Path("C:/Users/O'Brien/Sharever")]
        listing = uninstall.firewall_script(folders, remove=False)
        removal = uninstall.firewall_script(folders, remove=True)
        self.assertIn("-like '*Sharever*'", listing)
        self.assertIn("'C:\\Program Files\\Sharever Connect\\'", listing)   # a folder, not a name prefix
        self.assertIn("'C:\\Users\\O''Brien\\Sharever\\'", listing)          # quotes escaped
        self.assertIn("-PolicyStore PersistentStore", listing)
        self.assertNotIn("Remove-NetFirewallRule", listing)
        self.assertIn("Remove-NetFirewallRule", removal)
        network = self.base / "AppData/Roaming/Sharever/Network"
        env = FakeEnvironment(self.paths, network=network)
        self.assertEqual(set(env.program_folders()), {self.paths.root, self.inside, self.elsewhere, network})

    @unittest.skipUnless(os.name == "nt", "the after-exit clean-up is a Windows command line")
    def test_after_exit_clean_up_waits_for_connect_and_opens_no_window(self):
        from unittest.mock import patch

        env = WindowsEnvironment(self.paths)
        legacy = self.paths.root.parent / "preferences.json"
        with patch("sharever_connect.uninstall.subprocess.Popen") as popen:
            self.assertTrue(env.schedule_after_exit(
                [("tree", self.paths.logs), ("file", legacy), ("empty", self.paths.root)], "{GUID}"))
        command = popen.call_args.args[0]
        wait = uninstall._encoded(f"Wait-Process -Id {os.getpid()} -Timeout 300 -ErrorAction SilentlyContinue")
        self.assertLess(command.index(wait), command.index("rd /s /q"))
        self.assertLess(command.index("rd /s /q"), command.index("msiexec.exe /x {GUID}"))
        flags = popen.call_args.kwargs["creationflags"]
        self.assertTrue(flags & subprocess.CREATE_NO_WINDOW)
        self.assertFalse(flags & subprocess.DETACHED_PROCESS)
        with self.assertRaises(UnsafePath), patch("sharever_connect.uninstall.subprocess.Popen") as popen:
            env.schedule_after_exit([("file", self.neighbour)], None)
        popen.assert_not_called()


class RemovalJobTests(unittest.TestCase):
    """uninstall.RemovalJob (uninstall_qt.py), with the worker thread run inline."""

    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.paths = Paths(self.base / "Connect")
        self.paths.create()
        write(self.paths.state / "device-v2.dpapi", b"sealed")
        self.env = FakeEnvironment(self.paths)
        self.events = []

    def job(self, keep_worlds=True, **options):
        options.setdefault("thread", lambda work: work())
        options.setdefault("before_removal", lambda: self.events.append("before"))
        job = uninstall.RemovalJob(keep_worlds, env=self.env, **options)
        job.step.connect(lambda name, index, total: self.events.append(("step", name, index, total)))
        job.finished.connect(lambda ok, message: self.events.append(("finished", ok, message)))
        job.failed.connect(lambda message: self.events.append(("failed", message)))
        return job

    def test_steps_in_order_then_finished(self):
        from sharever_connect.uninstall_qt import DONE, STEPS

        job = self.job()
        self.assertTrue(job.start())
        steps = [event for event in self.events if isinstance(event, tuple) and event[0] == "step"]
        names = [name for name in STEPS if name != "servers"]  # keeping worlds, no server folders
        self.assertEqual(steps, [("step", name, index, 7) for index, name in enumerate(names)])
        self.assertEqual(self.events[2], "before")          # after the hosting check, before deleting
        self.assertEqual(self.events[-1], ("finished", True, DONE))
        self.assertFalse(job.running)
        self.assertFalse(self.paths.state.exists())

    def test_deleting_worlds_reports_the_servers_step(self):
        from sharever_connect.uninstall_qt import STEPS

        self.job(keep_worlds=False).start()
        self.assertEqual([event[1] for event in self.events if event[0] == "step"], list(STEPS))

    def test_running_world_fails_after_the_first_step_and_removes_nothing(self):
        self.env.running = True
        self.job().start()
        self.assertEqual(self.events[0], ("step", "hosting", 0, 7))
        self.assertEqual(self.events[1][0], "failed")
        self.assertIn("Not done · Checking that no world is running", self.events[1][1])
        self.assertEqual(len(self.events), 2)
        self.assertTrue(self.paths.state.exists())

    def test_a_step_that_fails_is_reported_with_every_step(self):
        self.env.firewall_ok = False
        self.env.rules = ["Sharever Connect ARK x"]
        self.job().start()
        kind, message = self.events[-1]
        self.assertEqual(kind, "failed")
        self.assertIn("Not done · Removing firewall rules", message)
        self.assertIn("Done · Signing this PC out of Sharever", message)

    def test_busy_job_refuses_a_second_start(self):
        pending = []
        job = self.job(thread=pending.append)
        self.assertTrue(job.start())
        self.assertFalse(job.start())
        pending[0]()
        self.assertFalse(job.running)

    def test_a_crash_becomes_one_failure(self):
        from unittest.mock import patch

        from sharever_connect.uninstall_qt import FAILED

        with patch("sharever_connect.uninstall.run", side_effect=RuntimeError("boom")), \
                self.assertLogs("sharever_connect.uninstall", "ERROR"):
            self.job().start()
        self.assertEqual(self.events, [("step", "hosting", 0, 7), ("failed", FAILED)])

    def test_registered_callbacks_run_before_removal_and_die_with_their_owner(self):
        class Owner:
            def __init__(self, seen):
                self.seen = seen

            def prepare(self):
                self.seen.append("owner")

        seen = []
        owner = Owner(seen)
        uninstall.on_before_removal(owner.prepare)
        uninstall.before_removal()
        self.assertEqual(seen, ["owner"])
        del owner
        uninstall.before_removal()
        self.assertEqual(seen, ["owner"])

    def test_real_thread_delivers_finished(self):
        import threading
        import time

        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        finished = threading.Event()
        job = uninstall.RemovalJob(True, env=self.env, before_removal=lambda: None)
        job.finished.connect(lambda ok, message: finished.set())   # queued to this (the UI) thread
        job.start()
        deadline = time.monotonic() + 10
        while not finished.is_set() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        self.assertTrue(finished.is_set())


@unittest.skipUnless(os.name == "nt", "web commands (and their journal) run on Windows only")
class CommandJournalRemovalTests(unittest.TestCase):
    def test_removal_closes_the_command_journal_on_the_ui_thread_so_it_can_be_deleted(self):
        import threading
        import time
        from unittest.mock import MagicMock

        from PySide6.QtWidgets import QApplication

        from sharever_connect.command_qt import CommandJobs

        app = QApplication.instance() or QApplication([])
        path = Path(self.enterContext(TemporaryDirectory())) / "state/commands-v2.sqlite3"
        path.parent.mkdir()
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        jobs = CommandJobs(path, MagicMock(), hosting, MagicMock(), None)
        self.assertIsNotNone(jobs.journal)
        with self.assertRaises(PermissionError):
            path.unlink()                                 # open while Connect runs
        removal = threading.Thread(target=uninstall.before_removal)   # as RemovalJob runs it
        removal.start()
        deadline = time.monotonic() + 10
        while removal.is_alive() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        self.assertFalse(removal.is_alive())
        self.assertTrue(jobs.worker.closed)
        self.assertFalse(jobs.timer.isActive())
        path.unlink()                                     # closed: removal can delete it now
        jobs.close()                                      # Connect's own exit later is harmless


class RemoveLinkTests(unittest.TestCase):
    def test_settings_remove_link_opens_the_dialog_and_cancel_removes_nothing(self):
        from unittest.mock import MagicMock, patch

        from PySide6.QtWidgets import QApplication, QLabel, QPushButton

        from sharever_connect.components import apply_theme
        from sharever_connect.local import Preferences
        from sharever_connect.views import settings
        from sharever_connect.views.common import Context

        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        window = MagicMock()
        view = settings.SettingsView(Context(window), Preferences(), lambda *a: None, QLabel())
        links = [b for b in view.findChildren(QPushButton) if b.text() == "Remove…"]
        self.assertEqual(len(links), 1)

        environment = MagicMock()
        environment.hosting_running.return_value = False
        from sharever_connect.views import removal as removal_view
        with patch.object(uninstall, "run") as removal, \
                patch.object(uninstall, "WindowsEnvironment", return_value=environment), \
                patch.object(removal_view.RemovalJob, "measure"), \
                patch.object(settings.RemoveDialog, "exec", return_value=0) as shown:  # Cancel / Esc
            links[0].click()
        shown.assert_called_once()
        removal.assert_not_called()
        window.finish_exit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
