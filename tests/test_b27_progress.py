"""build27: what a mod download says it is doing, the time left, the watchdog, the sizes, the free space, Steam's
leftover cache, and files another program holds open. Fakes and temporary folders only (see test_b27_download)."""

import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import ark_workshop, client_mods_qt, mod_room, mod_store, mod_sync, preparation_io
from sharever_connect.ark_worlds import read_record, write_record
from sharever_connect.client_mods import FILES_BUSY, MISSING, READY, ClientMods, ModInfo
from sharever_connect.client_mods_qt import Job
from sharever_connect.mod_progress import DOWNLOAD, INSTALL, LOOK, UNPACK, Pace, of_words, size_words
from sharever_connect.mod_room import GIB, DiskSizes, Need, peaks, short_for
from sharever_connect.preparation_io import PrepareCancelled, PrepareError, run_tool
from sharever_connect.server_preparation import Progress, Retry, with_retries
from sharever_connect.steam_vdf import parse_vdf, without_items
from sharever_connect.views import mods_ready
from sharever_connect.views.mods import ModsSection
from tests import layout_fit, test_get_all_ready
from tests.test_b27_download import A, B, C, Build27Case, ModelTests as DownloadModelTests, fake_steamcmd
from tests.test_mods_page import PRIMAL, SPYGLASS

MB = 1024**2


class ModelCase(Build27Case):
    """The model with the real engine, without the tests of the class its helpers come from."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    model = DownloadModelTests.model
    run_list = DownloadModelTests.run_list


class PhasesOnlyGoForward(unittest.TestCase):
    def job(self, **sizes):
        sizes = sizes or {A: 1000, B: 1000}
        job = Job("list:x", tuple(sizes), total=sum(sizes.values()), sizes=dict(sizes))
        job.next_mod(0, "Primal Fear", sizes[job.numbers[0]])
        return job

    def test_the_five_phases_in_order_and_their_words(self):
        job = self.job()
        said = [job.words()]
        job.hear(Progress("Downloading"))
        job.advance(0, 1000, now=1.0)
        job.advance(1000, 1000, now=2.0)
        for update in (Progress("Checking files"), Progress("Unpacking", 0, None), Progress("Unpacking", 40, 100),
                       Progress("Installing", 0, 100), Progress("Installing", 60, 100)):
            self.assertTrue(job.hear(update), update)
            said.append(job.words())
        job.complete(1000)
        said.append(job.words())
        self.assertEqual(said, ["Downloading", "Checking files", "Unpacking", "Unpacking 40%", "Installing 0%",
                                "Installing 60%", "Ready"])

    def test_late_news_from_an_earlier_phase_is_ignored(self):
        job = self.job()
        job.advance(0, 1000, now=0.0)
        job.advance(1000, 1000, now=1.0)
        job.hear(Progress("Unpacking", 80, 100))
        for late in (Progress("Checking files"), Progress("Downloading"), Progress("Checking for updates"),
                     Progress(ark_workshop.LOOKING, 1, 2), Progress("Unpacking", 30, 100)):
            self.assertFalse(job.hear(late), late)
            self.assertEqual(job.words(), "Unpacking 80%")
        job.hear(Progress("Installing", 5, 100))
        self.assertFalse(job.hear(Progress("Unpacking", 100, 100)))
        self.assertEqual(job.words(), "Installing 5%")

    def test_steams_own_check_counts_only_once_the_bytes_are_here(self):
        job = self.job()
        job.advance(300, 1000, now=1.0)
        self.assertFalse(job.hear(Progress("Checking files")))   # it looks at what an earlier try left
        self.assertEqual(job.words(), "Downloading 30%")
        job.advance(1000, 1000, now=2.0)
        self.assertTrue(job.hear(Progress("Checking files")))

    def test_a_real_retry_says_which_try_it_is_and_may_start_over(self):
        job = self.job()
        job.advance(0, 1000, now=0.0)
        job.advance(1000, 1000, now=1.0)
        job.hear(Progress("Installing", 50, 100))
        job.hear(Retry("x", attempt=2, tries=3, kind="stalled"))   # build26b went on saying "Installing" here
        self.assertEqual(job.words(), "Trying again (2 of 3)")
        self.assertEqual(job.line(), "Trying again (2 of 3) · 1 of 2 · 1000 of 2 KB · Steam stood still"
                         .replace("1000 of 2 KB", of_words(1000, 2000)))
        self.assertFalse(job.hear(Progress("Downloading")))         # nothing has come yet: it still tries
        self.assertEqual(job.words(), "Trying again (2 of 3)")
        job.advance(200, 1000, now=20.0)                            # what is really here, less than before
        self.assertEqual((job.words(), job.done), ("Trying again (2 of 3)", 200))
        job.advance(300, 1000, now=22.0)
        self.assertEqual(job.words(), "Downloading 30%")
        self.assertTrue(job.hear(Progress("Unpacking", 1, 10)))
        self.assertTrue(job.hear(Retry("x", attempt=3, tries=3, kind="")))
        self.assertEqual(job.words(), "Trying again (3 of 3)")
        self.assertTrue(job.hear(Progress("Unpacking", 2, 10)))     # from what is down already
        self.assertEqual(job.words(), "Unpacking 20%")

    def test_each_row_says_its_own_mods_phase_and_percentage(self):
        job = self.job(**{A: 1000, B: 500, C: 100})
        job.batch, job.size = (A, B), 1500
        job.got = {A: 400, B: 0}
        self.assertEqual([job.row_words(n) for n in (A, B, C)], ["Downloading 40%", "Waiting", "Waiting"])
        job.got = {A: 1000, B: 250}
        self.assertEqual([job.row_words(n) for n in (A, B, C)], ["Downloaded", "Downloading 50%", "Waiting"])
        job.complete(1000)
        self.assertEqual(job.row_words(A), "Ready")
        job.next_mod(1, "S+", 500)
        self.assertEqual([job.row_words(n) for n in (A, B, C)], ["Ready", "Downloading", "Waiting"])

    def test_the_copy_here_is_looked_at_before_an_update(self):
        job = self.job()
        self.assertTrue(job.hear(Progress(ark_workshop.LOOKING, 30, 100)))
        self.assertEqual((job.phase, job.words()), (LOOK, "Checking your copy 30%"))
        self.assertTrue(job.hear(Progress("Checking for updates")))
        self.assertEqual(job.phase, DOWNLOAD)


class TimeLeft(unittest.TestCase):
    def test_nothing_is_said_before_ten_seconds_of_measuring(self):
        size = 1000 * MB
        job = Job("list:x", (A,), total=size, sizes={A: size})
        job.next_mod(0, "Mod", size)
        for second in range(0, 10, 2):
            job.advance(10 * MB * second, size, now=float(second))
            self.assertIsNone(job.time_left)
            self.assertIn("Estimating…", job.line())
        job.advance(100 * MB, size, now=10.0)
        self.assertNotIn("Estimating…", job.line())
        self.assertRegex(job.line(), r"^Downloading · 1 of 1 · 100 of 1000 MB · 10\.0 MB/s · about \d min left$")

    def test_without_every_size_there_is_no_guess(self):
        job = Job("list:x", (A, B), total=None, sizes={A: 10 * MB})
        job.next_mod(0, "Mod", 10 * MB)
        for second in range(0, 60, 2):
            job.advance(second * 1000, 10 * MB, now=float(second))
        self.assertIsNone(job.time_left)
        self.assertRegex(job.line(), r"^Downloading · 1 of 2 · \d+ KB/s$")   # what is measured, nothing more

    def test_bytes_an_earlier_try_left_are_no_speed(self):
        size = 1000 * MB
        job = Job("list:x", (A,), total=size, sizes={A: size})
        job.next_mod(0, "Mod", size)
        job.advance(900 * MB, size, now=0.0)   # here from yesterday
        for second in range(2, 14, 2):
            job.advance(900 * MB + second * MB, size, now=float(second))
        self.assertAlmostEqual(job.pace.rate(DOWNLOAD), MB, delta=0.01 * MB)

    def test_a_change_of_phase_never_makes_it_swing(self):
        """Six mods of 600 MB, 12 MB/s down, 60 MB/s unpacking, 200 MB/s installing: what is shown once a second
        stays near the truth, and never jumps."""
        size, numbers = 600 * MB, tuple(str(731604990 + n) for n in range(6))
        job = Job("list:x", numbers, total=6 * size, sizes={n: size for n in numbers})
        whole = 6 * (600 / 12 + 600 / 60 + 600 / 200)
        now, shown = 0.0, []
        for index in range(6):
            job.next_mod(index, "Mod", size)
            for step in range(0, 51):
                job.advance(int(step * 12 * MB), size, now=now + step)
                shown.append((now + step, job.time_left))
            now += 50
            for phase, seconds in ((UNPACK, 10), (INSTALL, 3)):
                for step in range(0, seconds + 1):
                    job.set_phase(phase, step, seconds, now=now + step)
                    shown.append((now + step, job.time_left))
                now += seconds
            job.complete(size)
        told = [(at, left) for at, left in shown if left is not None]
        self.assertGreater(len(told), 300)
        for (at, left), (later, after) in zip(told, told[1:]):
            self.assertLess(abs(after - left), 12.0, f"a jump at {later}")
        for at, left in told:
            if at > 60:
                self.assertAlmostEqual(left, whole - at, delta=0.35 * (whole - at) + 25, msg=f"at {at}")

    def test_pace_is_measured_per_phase(self):
        pace = Pace()
        pace.mark(DOWNLOAD, 0.0)
        pace.moved(DOWNLOAD, 100, 10.0)
        self.assertEqual(pace.rate(DOWNLOAD), 10.0)
        self.assertEqual(pace.rate(UNPACK), Pace.TYPICAL[UNPACK])
        pace.moved(UNPACK, 5, 11.0)            # the first look at a phase only starts its clock
        self.assertEqual(pace.spent[UNPACK], 0.0)


class TheLineOnTheListsPage(test_get_all_ready.Case):
    def test_it_goes_from_the_first_mod_to_the_last_and_never_back(self):
        screen, bar = self.open()
        first, second = self.hold(PRIMAL.id), self.hold(SPYGLASS.id)
        lines = []
        self.model.changed.connect(lambda: lines.append(bar.line.text()) if self.model.job else None)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and not self.model.job.checking)
        first.set()
        self.settle(lambda: self.model.job is not None and self.model.job.index == 1)
        second.set()
        self.settle(lambda: self.idle(bar))
        places = [line.split(" · ")[1] for line in lines if line.count(" · ") > 1]
        self.assertEqual(places, sorted(places))
        self.assertEqual(set(places), {"1 of 2", "2 of 2"})

    def test_the_longest_line_fits_a_narrow_window(self):
        screen, bar = self.open()
        self.hold(PRIMAL.id)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and not self.model.job.checking)
        job = self.model.job
        job.set_phase(UNPACK, 1, 100)
        job.beat -= 430
        job.pace.shown = 7000.0
        for look in (lambda: None, lambda: job.retry(2, 3, "Steam stood still")):
            look()
            for width in (420, 640, 1100):
                self.view.resize(width, 800)
                screen.resize(width, 800)
                self.model.changed.emit()
                for _ in range(5):
                    self.app.processEvents()
                self.assertEqual(layout_fit.problems(bar), [], (bar.line.text(), width))
        self.assertIn("Trying again (2 of 3) · 1 of 2 · ", bar.line.text())
        self.assertIn("Steam stood still", bar.line.text())

    def test_an_unexpected_error_is_said_and_never_shown_as_ready(self):
        """build26b: an error the engine didn't expect (WinError 5) came back as "nothing went wrong"."""
        screen, bar = self.open()
        for error, words in ((PermissionError(13, "Access is denied"), FILES_BUSY),
                             (RuntimeError("odd"), client_mods_qt.UNEXPECTED)):
            with patch.object(self.engine, "install", side_effect=error):
                (bar.start_button if self.shown(bar.start_button) else screen.rows[PRIMAL.id].retry).click()
                self.settle(lambda: self.idle(bar))
            self.assertIn(words, bar.problem.text())
            self.assertTrue(self.shown(bar.problem))
            self.assertFalse(self.shown(bar.all_ready))
            self.assertEqual(self.status(screen, PRIMAL), "Failed")
            self.assertEqual(self.status(screen, SPYGLASS), "")
            self.assertEqual(bar.done_ids, set())
        bar.start()                                                # and it can be tried again
        self.settle(lambda: self.idle(bar))
        self.assertEqual(self.engine.installs, [PRIMAL.id, SPYGLASS.id])
        self.assertEqual(bar.all_ready.text(), "All 3 mods ready")


class Watchdog(Build27Case):
    READS = """import sys, time
end = time.monotonic() + float(sys.argv[2])
with open(sys.argv[1], "rb") as file:
    while time.monotonic() < end:
        if not file.read(1 << 20):
            file.seek(0)
        time.sleep(0.02)
"""

    def script(self, text):
        path = self.root / "tool.py"
        path.write_text(text, encoding="utf-8")
        return path

    def test_a_quiet_tool_that_reads_files_is_working_not_stalled(self):
        big = self.root / "big.bin"
        big.write_bytes(os.urandom(4 * MB))
        with fake_steamcmd(self.script(self.READS), str(big), "4"):   # no line, no byte more: only reading
            code = run_tool(self.root / "steamcmd.exe", [], threading.Event(), lambda line: None,
                            silent_timeout=1.5, activity=lambda: False)
        self.assertEqual(code, 0)

    def test_a_stall_ends_the_tools_own_processes_and_no_other(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(other.kill)
        tree = ("import subprocess, sys, time\n"
                "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "print(child.pid, flush=True)\ntime.sleep(60)\n")
        lines = []
        with fake_steamcmd(self.script(tree)), self.assertRaises(PrepareError) as caught:
            run_tool(self.root / "steamcmd.exe", [], threading.Event(), lines.append, silent_timeout=1.0)
        self.assertEqual(caught.exception.kind, "stalled")
        psutil.wait_procs([psutil.Process(int(lines[0]))] if psutil.pid_exists(int(lines[0])) else [], timeout=5)
        self.assertFalse(psutil.pid_exists(int(lines[0])))
        self.assertIsNone(other.poll())

    def test_stalls_and_dropped_connections_are_counted_apart(self):
        kinds = iter(["network", "stalled", "network", "stalled", "network"])
        told = []

        def attempt():
            error = PrepareError("no")
            error.kind = next(kinds)
            raise error

        with self.assertRaises(PrepareError):
            with_retries(attempt, threading.Event(), told.append, sleep=lambda _: None)
        self.assertEqual([step.attempt for step in told if step.detail.endswith("in 1 s")], [2, 3, 4, 5])
        self.assertTrue(all(step.attempt <= step.tries <= 5 for step in told))

    def test_a_long_download_that_gets_on_has_no_time_limit(self):
        seen = []

        def tool(*args, timeout=None, **kwargs):
            seen.append(timeout)
            raise PrepareError("stop here")

        with patch.object(ark_workshop, "run_tool", tool), self.assertRaises(PrepareError):
            self.mods.workshop.acquire(A, threading.Event(), lambda step: None)
        self.assertGreaterEqual(seen[0], 24 * 3600)


class InstallProgress(Build27Case):
    def test_checking_and_installing_say_how_far_also_inside_one_large_file(self):
        folder = self.root / "mod"
        folder.mkdir()
        (folder / "Map.umap").write_bytes(b"x" * (8 * MB))
        (self.root / "mod.mod").write_bytes(b"d")
        ticks = []
        with ark_workshop.reading(ticks.append):
            ark_workshop.fingerprint(folder, self.root / "mod.mod")
        self.assertGreater(len(ticks), 4)
        self.assertEqual(sum(ticks), 8 * MB)
        with ark_workshop.reading(None):
            ark_workshop.fingerprint(folder, self.root / "mod.mod")   # no tick: nothing told

    def test_cancel_stops_inside_a_large_file(self):
        folder = self.root / "mod"
        folder.mkdir()
        (folder / "Map.umap").write_bytes(b"x" * (8 * MB))
        (self.root / "mod.mod").write_bytes(b"d")
        cancel, seen = threading.Event(), []

        def tick(count):
            seen.append(count)
            cancel.set()

        with ark_workshop.reading(tick), self.assertRaises(PrepareCancelled):
            ark_workshop.fingerprint(folder, self.root / "mod.mod", cancel=cancel)
        self.assertLess(len(seen), 3)

    def test_the_second_try_of_an_install_is_announced(self):
        real, calls = mod_store._cook, []

        def busy_once(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError(13, "in use")
            return real(*args, **kwargs)

        with patch.object(mod_store, "_cook", busy_once):
            _receipt, steps = self.install(A)
        again = [step for step in steps if isinstance(step, Retry)]
        self.assertEqual([(step.attempt, step.tries, step.kind) for step in again], [(2, 2, "busy")])
        self.assertTrue(self.here(A))

    def test_a_folder_led_elsewhere_while_its_files_were_read_is_caught(self):
        self.install(A)
        real, seen = ark_workshop._check_path, []

        def check(path):
            seen.append(Path(path).name)
            if seen.count("Dinos") > 1:                      # the last look at it
                raise PrepareError("redirected")
            return real(path)

        with patch.object(ark_workshop, "_check_path", check), self.assertRaises(PrepareError):
            ark_workshop.fingerprint(self.folder / A, self.folder / (A + ".mod"))


class HeldFiles(ModelCase):
    """23 Dec, the owner's PC: WinError 5 while an interrupted swap was undone, because something held a file."""

    def held(self, path, seconds=None):
        """A real open handle on ``path``, as an antivirus has one: the folders above it can't be renamed."""
        file = path.open("rb")
        self.addCleanup(file.close)
        if seconds:
            threading.Timer(seconds, file.close).start()
        return file

    def interrupted(self, number=A):
        """Files as Connect leaves them when it is closed in the middle of the swap: the new folder in place, its
        .mod file not yet, no receipt."""
        stage = self.state / ("mod-txn-" + "a" * 32)
        (stage / "backup").mkdir(parents=True)
        (stage / "descriptor").write_bytes(b"new")
        (self.folder / number / "Dinos").mkdir(parents=True)
        (self.folder / number / "Dinos" / "big.umap").write_bytes(b"new" * 100)
        write_record(self.mods.workshop.intent, {"job": stage.name, "id": number, "had": [False, False]})
        return stage

    def test_undoing_waits_for_a_file_that_is_held_for_a_moment(self):
        self.interrupted()
        self.held(self.folder / A / "Dinos" / "big.umap", 0.8)
        receipt, _steps = self.install(A)                    # build26b: PermissionError [WinError 5]
        self.assertEqual(receipt["id"], A)
        self.assertTrue(self.here(A))
        self.assertFalse(self.mods.workshop.intent.exists())

    def test_the_swap_waits_too(self):
        self.install(A)
        real, moves = preparation_io.move, []
        victim = self.folder / A / "Dinos" / "big.umap"
        self.held(victim, 0.8)                               # the old version, held while the new one goes in
        source = self.root / "new"
        (source / "Dinos").mkdir(parents=True)
        (source / "Dinos" / "big.umap").write_bytes(b"newer")
        with patch.object(mod_store, "descriptor", return_value=b"d"), \
                patch.object(mod_store, "move", lambda *a, **k: (moves.append(1), real(*a, **k))[1]):
            receipt = self.mods.workshop._publish(A, "99", source, threading.Event())
        self.assertEqual(receipt["version"], "99")
        self.assertEqual(victim.read_bytes(), b"newer")
        self.assertGreaterEqual(len(moves), 4)

    def test_held_for_good_it_says_so_loses_nothing_and_can_be_tried_again(self):
        stage = self.interrupted()
        file = self.held(self.folder / A / "Dinos" / "big.umap")
        with patch.object(preparation_io, "MOVE_FOR", 0.2):
            model = self.model({A: 4000})                            # its own tidying at start can't do it either
        with patch.object(preparation_io, "MOVE_FOR", 0.4):
            self.run_list(model, (A,))
        self.assertEqual(model.errors[("game", "list:x")], f"Not all mods for Pack downloaded. {FILES_BUSY}")
        self.assertTrue(self.mods.workshop.intent.exists())          # what the undoing needs is still there
        self.assertEqual((stage / "descriptor").read_bytes(), b"new")
        self.assertTrue((self.folder / A / "Dinos" / "big.umap").exists())
        self.assertEqual(self.mods.states((A,), model.details)[0].state, MISSING)
        file.close()
        self.run_list(model, (A,))
        self.assertEqual(model.errors, {})
        self.assertTrue(self.here(A))
        self.assertEqual(self.mods.states((A,), model.details)[0].state, READY)

    def test_the_wait_can_be_cancelled_and_other_errors_dont_wait(self):
        folder = self.root / "held"
        folder.mkdir()
        (folder / "file").write_bytes(b"x")
        self.held(folder / "file")
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        began = time.monotonic()
        with self.assertRaises(PrepareCancelled):
            preparation_io.move(folder, self.root / "there", cancel)
        self.assertLess(time.monotonic() - began, 5)
        began = time.monotonic()
        with self.assertRaises(FileNotFoundError):
            preparation_io.move(self.root / "nothing", self.root / "there")
        self.assertLess(time.monotonic() - began, 1)

    def test_switching_to_a_kept_version_says_it_plainly_too(self):
        self.interrupted()
        self.held(self.folder / A / "Dinos" / "big.umap")
        with patch.object(preparation_io, "MOVE_FOR", 0.2), self.assertRaises(PrepareError) as caught:
            self.mods.restore(A, "1", threading.Event())
        self.assertEqual(str(caught.exception), FILES_BUSY)


class Damaged(ModelCase):
    def test_a_finished_install_whose_files_were_damaged_is_downloaded_again(self):
        receipt, _ = self.install(A)
        (self.state / receipt["job"]).mkdir(exist_ok=True)
        write_record(self.mods.workshop.intent, {"job": receipt["job"], "id": A, "had": [False, False]})
        victim = self.folder / A / "Dinos" / "big.umap"
        victim.write_bytes(b"torn")                           # a power cut
        again = ClientMods(self.tools, self.game, ark_open=lambda: False)
        again.tidy()                                          # until build27: an error that stopped every install
        self.assertFalse(again.workshop.intent.exists())
        self.assertEqual(again.states((A,), {})[0].state, MISSING)
        self.install(A)
        self.assertTrue(self.here(A))
        self.assertNotEqual(victim.read_bytes(), b"torn")

    def test_half_unpacked_files_of_a_stop_go(self):
        leftover = self.state / "mod-staging-abc"
        (leftover / "content").mkdir(parents=True)
        (leftover / "content" / "big").write_bytes(b"x" * 1000)
        self.install(A)
        self.assertFalse(leftover.exists())


class Sizes(ModelCase):
    def test_the_size_on_disk_is_the_measured_one_remembered_per_version(self):
        self.install(A)
        real = sum(path.stat().st_size for path in (self.folder / A).rglob("*") if path.is_file())
        self.assertEqual(self.mods.disk_sizes((A, B)), {A: {"77" + A: real}})
        fresh = ClientMods(self.tools, self.game, ark_open=lambda: False)
        with patch("sharever_connect.client_mods.folder_size", side_effect=AssertionError("measured again")):
            self.assertEqual(fresh.disk_sizes((A,)), {A: {"77" + A: real}})

    def test_a_mod_installed_before_is_measured_once(self):
        self.install(A)
        self.mods.workshop.sizes.path.unlink()
        fresh = ClientMods(self.tools, self.game, ark_open=lambda: False)
        self.assertGreater(fresh.disk_sizes((A,))[A]["77" + A], 9000)
        self.assertTrue(fresh.workshop.sizes.path.exists())

    def test_another_version_has_no_size_on_disk(self):
        self.install(A)
        model = self.model({A: 4000})
        model.disk.update(self.mods.disk_sizes((A,)))
        self.assertGreater(model.disk_size(A), 0)
        model.details[A] = ModInfo(A, "Mod", 5000, "88")      # Steam has a newer one: it wasn't unpacked here
        self.assertIsNone(model.disk_size(A))
        self.assertIsNone(model.disk_size(B))

    def test_the_words(self):
        self.assertEqual(size_words(int(2.9 * GIB), int(4.2 * GIB)), "2.9 GB download · 4.2 GB on disk")
        self.assertEqual(size_words(int(2.9 * GIB), None), "2.9 GB")
        self.assertEqual(size_words(None, 5), "")

    def test_a_damaged_record_is_empty_and_the_record_stays_small(self):
        sizes = DiskSizes(self.root)
        sizes.path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(sizes.get(A, "1"))
        for index in range(DiskSizes.MODS + 50):
            with patch.object(mod_room, "write_record"):
                sizes.note(str(700000000 + index), "9" * 20, 24 * GIB)
        sizes.note(A, "8" * 20, 5)
        self.assertLess(sizes.path.stat().st_size, 64 * 1024)   # what read_record accepts
        self.assertEqual(DiskSizes(self.root).get(A, "8" * 20), 5)


class SizesOnTheListsPage(test_get_all_ready.Case):
    def test_rows_and_totals_show_one_size(self):
        disk = {PRIMAL.id: {"v1": int(2.9 * GIB)}}
        self.engine.disk_sizes = lambda numbers: disk
        screen, bar = self.open(mods=(PRIMAL, SPYGLASS))
        self.settle(lambda: screen.on_pc is not None)
        self.assertEqual(screen.rows[PRIMAL.id].toolTip(), "2 GB")
        self.assertEqual(screen.rows[SPYGLASS.id].toolTip(), "500 MB")
        self.assertIn("2.5 GB", screen.count.text())   # one size, not two: a card is no table (25 Dec)


class FreeSpace(ModelCase):
    def test_the_peak_on_two_drives_and_on_one(self):
        groups = [[Need(3 * GIB, 0, 4 * GIB)], [Need(1 * GIB, 0, 2 * GIB), Need(1 * GIB, 0, 2 * GIB)]]
        tools, ark, about = peaks(groups, False)
        self.assertEqual(tools, 3 * GIB + mod_room.TOOLS_ROOM)          # one mod's download goes before the next comes
        self.assertEqual(ark, 8 * GIB + mod_room.ARK_ROOM)
        self.assertFalse(about)
        tools, ark, _about = peaks(groups, True)
        # the last unpack: 6 GB in place, 2 GB being unpacked, its own 1 GB download still there
        self.assertEqual((tools, ark), (9 * GIB + mod_room.ARK_ROOM,) * 2)

    def test_the_old_version_counts_until_the_swap(self):
        first = Need(GIB, 0, 2 * GIB, frees=2 * GIB)
        self.assertEqual(peaks([[first], [first]], False)[1], 2 * GIB + mod_room.ARK_ROOM)
        kept = Need(GIB, 0, 2 * GIB)
        self.assertEqual(peaks([[kept], [kept]], False)[1], 4 * GIB + mod_room.ARK_ROOM)

    def test_what_is_here_already_isnt_needed_again_and_unknown_sizes_get_the_margin(self):
        self.assertEqual(peaks([[Need(3 * GIB, 2 * GIB, GIB)]], False)[0], GIB + mod_room.TOOLS_ROOM)
        _tools, ark, about = peaks([[Need(2 * GIB)]], False)
        self.assertEqual((ark, about), (5 * GIB + mod_room.ARK_ROOM, True))

    def test_the_short_drive_is_named(self):
        groups = [[Need(3 * GIB, 0, 4 * GIB)]]
        self.assertIsNone(short_for(groups, "C:", 5 * GIB, "D:", 5 * GIB))
        short = short_for(groups, "C:", 3 * GIB, "D:", 50 * GIB)
        self.assertEqual((short.drive, short.need, short.downloads), ("C:", 4 * GIB, True))
        short = short_for(groups, "C:", 50 * GIB, "D:", 2 * GIB)
        self.assertEqual((short.drive, short.downloads), ("D:", False))
        self.assertIsNone(short_for(groups, "C:", None, "D:", None))   # a drive that can't be read stops nothing

    def test_nothing_downloads_without_room_and_the_words_say_how_much(self):
        model = self.model({A: 2 * GIB, B: GIB})
        with patch.object(mod_sync, "free_space", lambda path: ("C:", 3 * GIB)):
            self.run_list(model, (A, B))
        self.assertEqual(self.sessions(), [])
        # 2.5 times the download while the real size isn't known: 5 + 2.5 GB, 1 GB of downloads, 0.5 GB room
        self.assertEqual(model.errors[("game", "list:x")],
                         "Not enough free space on C:. The mods need about 9.0 GB, and 3.0 GB is free. Free up 6.0 "
                         "GB, then try again. (code P01)")

    def test_a_mod_that_is_here_needs_no_room(self):
        self.install(A)
        model = self.model({A: 2 * GIB, B: 1000})
        with patch.object(mod_sync, "free_space", lambda path: ("C:", 3 * GIB)):
            self.run_list(model, (A, B))
        self.assertEqual(model.errors, {})
        self.assertTrue(self.here(B))


class Leftovers(ModelCase):
    def cache(self):
        return self.mods.workshop.cache

    def test_installing_one_mod_keeps_another_mods_download(self):
        self.mods.prefetch((A, B), 2000, threading.Event(), lambda step: None)
        self.mods.release()
        going = self.mods.workshop.downloads / "downloads" / "346110" / C
        going.mkdir(parents=True)
        (going / "part").write_bytes(b"p" * 500)              # stopped half way
        self.mods.prefetch((A, B), 2000, threading.Event(), lambda step: None)
        self.install(A)
        self.assertEqual(self.cache().mods(), {B, C})
        self.assertIsNone(self.mods.workshop.downloaded(A))   # and Steam's record says so too
        self.assertIsNotNone(self.mods.workshop.downloaded(B))
        sessions = len(self.sessions())
        self.install(B)
        self.assertEqual(len(self.sessions()), sessions)      # it was down: no new download
        self.assertEqual(self.cache().mods(), {C})
        self.install(C)
        self.assertFalse(self.mods.workshop.downloads.exists())   # the last one takes the rest with it

    def test_steams_record_loses_only_that_mod(self):
        text = ('"AppWorkshop"\r\n{\r\n\t"appid"\t\t"346110"\r\n\t"WorkshopItemsInstalled"\r\n\t{\r\n'
                '\t\t"731604991"\r\n\t\t{\r\n\t\t\t"manifest"\t\t"1"\r\n\t\t}\r\n\t\t"1404697612"\r\n\t\t{\r\n'
                '\t\t\t"manifest"\t\t"2"\r\n\t\t}\r\n\t}\r\n\t"WorkshopItemDetails"\r\n\t{\r\n\t\t"731604991"\r\n'
                '\t\t{\r\n\t\t\t"manifest"\t\t"1"\r\n\t\t\t"note"\t\t"a \\"quoted\\" } brace"\r\n\t\t}\r\n\t}\r\n}\r\n')
        left = without_items(text, ("workshopitemsinstalled", "workshopitemdetails"), A)
        self.assertEqual(parse_vdf(left), {"appworkshop": {"appid": "346110", "workshopitemsinstalled": {
            B: {"manifest": "2"}}, "workshopitemdetails": {}}})
        self.assertNotIn(A, left)
        self.assertEqual(without_items(text, ("workshopitemsinstalled",), C), text)
        with self.assertRaises(ValueError):
            without_items(text[:-10], ("workshopitemsinstalled",), A)

    def test_a_record_that_cant_be_read_keeps_everything(self):
        self.mods.prefetch((A, B), 2000, threading.Event(), lambda step: None)
        self.cache().record.write_text('"AppWorkshop" { broken', encoding="utf-8")
        self.cache().remove(A)
        self.assertEqual(self.cache().mods(), {A, B})
        self.assertGreater(self.mods.leftover_bytes(), 0)

    def test_settings_shows_it_and_clears_it_only_when_asked_and_nothing_runs(self):
        from PySide6.QtWidgets import QDialog
        model = self.model({A: 4000})
        going = self.mods.workshop.downloads / "downloads" / "346110" / C
        going.mkdir(parents=True)
        (going / "part").write_bytes(b"p" * (3 * MB))
        section = ModsSection(SimpleNamespace(client_mods=model, hosting=None))
        row = section.leftover
        page = QWidget()                                      # Settings, which the rows are put on
        for part in section.rows:
            part.setParent(page)
        self.addCleanup(page.deleteLater)
        self.assertIn(row, section.rows)
        self.assertTrue(row.isHidden())
        section.load()
        self.wait(lambda: model.leftover is not None)
        self.assertFalse(row.isHidden())
        self.assertEqual(row.detail.text(), "3 MB from downloads that stopped. The next download carries on from there.")
        self.assertTrue(row.clear_button.isEnabled())
        model.job = Job("list:y", (A,))
        model.changed.emit()
        self.assertFalse(row.clear_button.isEnabled())
        self.assertFalse(model.clear_leftover())
        self.assertTrue(going.exists())
        model.job = None
        model.changed.emit()
        self.wait(lambda: row.clear_button.isEnabled())
        for answer, gone in ((QDialog.DialogCode.Rejected, False), (QDialog.DialogCode.Accepted, True)):
            with patch.object(mods_ready, "Dialog") as asked:
                asked.return_value.exec.return_value = answer
                row.clear_button.click()
            self.assertEqual(asked.call_args.kwargs, {"confirm": "Clear", "destructive": True})
            self.wait(lambda: not model.clearing)
            self.assertEqual(going.exists(), not gone)
        self.wait(lambda: row.isHidden())                     # nothing left: no row

    def wait(self, until, timeout=10):
        deadline = time.monotonic() + timeout
        while not until() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertTrue(until())


if __name__ == "__main__":
    unittest.main()
