"""The mod download that sat at "99%" (build26), and what keeps it from coming back.

On the owner's PC SteamCMD had ended cleanly ("Success. Downloaded item …", "Unloading Steam API...OK", 3 GB in
its content folder), yet Connect showed "Downloading 99%" for minutes: one core busy, nothing read or written,
no staging folder. The job was still in preparation_io.run_tool's loop. That loop read ONE line of SteamCMD's
output a turn and ran ``activity`` before each; for a mod download ``activity`` measures Steam's download folder,
a walk of every file. Once that walk took longer than its own 2-second pause it ran on every turn, so each line
SteamCMD had printed cost a whole walk, long after SteamCMD was gone.

Everything here is fake: a small Python script stands in for SteamCMD, and all folders are temporary.
"""

import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import psutil
from PySide6.QtWidgets import QApplication

from sharever_connect import ark_workshop, client_mods, client_mods_qt, mod_store, preparation_io
from sharever_connect.client_mods import ARK_OPEN, FILES_BUSY, MISSING, ClientMods, ModInfo, ModState, folder_size
from sharever_connect.client_mods_qt import ClientModsModel, Job, WorldMods
from sharever_connect.preparation_io import PrepareCancelled, PrepareError, run_tool
from sharever_connect.server_preparation import STALL_TEXT, Retry
from tests.test_get_all_ready import Case as ListCase
from tests.test_mods_page import PRIMAL, SPYGLASS

MOD = "839162288"
ACF = ('"AppWorkshop"\n{\n\t"appid"\t\t"346110"\n\t"WorkshopItemsInstalled"\n\t{\n\t\t"%s"\n\t\t{\n'
       '\t\t\t"size"\t\t"3195012345"\n\t\t\t"manifest"\t\t"1234567890123456789"\n\t\t}\n\t}\n}\n')

# What SteamCMD printed on the owner's PC, with the lines a real run prints before them. It writes them all at
# the end, as SteamCMD does when its output is a pipe, then ends cleanly.
STEAMCMD = r'''
import sys, time
number, wait = sys.argv[1], float(sys.argv[2])
time.sleep(wait)
lines = ["Redirecting stderr to 'logs\\stderr.txt'", "[  0%] Checking for available updates...",
         "[----] Verifying installation...", "Steam Console Client (c) Valve Corporation - version 1700000000",
         "-- type 'quit' to exit --", "Loading Steam API...OK", "Connecting anonymously to Steam Public...OK",
         "Waiting for client config...OK", "Waiting for user info...OK", "Downloading item %s ..." % number]
lines += ["[ %2d%%] Validating..." % step for step in range(0, 100, 5)]
lines += ['Success. Downloaded item %s to "steamapps\\workshop\\content\\346110\\%s" (3195012345 bytes) '
          % (number, number), "Updating workshop item details failed with Failure", "Unloading Steam API...OK"]
sys.stdout.write("\n".join(lines) + "\n")
sys.stdout.flush()
'''

# A tool that ends while another process still holds its output pipe open.
HELD_PIPE = r'''
import subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], close_fds=False)
print("child %d" % child.pid, flush=True)
print("Success. Downloaded item 1 to somewhere", flush=True)
'''


def ustr(text):
    data = text.encode("utf-8") + b"\0"
    return struct.pack("<i", len(data)) + data


def packed(data):
    block = zlib.compress(data)
    return struct.pack("<6Q", 0x9E2A83C1, 131072, len(block), len(data), len(block), len(data)) + block


def make_game(root):
    game = Path(root) / "steamapps" / "common" / "ARK"
    (game / "ShooterGame" / "Content" / "Mods").mkdir(parents=True)
    (game / "ShooterGame" / "Saved").mkdir(parents=True)
    return game


def downloaded_item(tools, number=MOD, files=600):
    """Steam's cache after a finished download: many small files in many folders, a few packed (.z) ones."""
    workshop = Path(tools) / "steamcmd" / "steamapps" / "workshop"
    item = workshop / "content" / "346110" / number / "WindowsNoEditor"
    item.mkdir(parents=True)
    (item / "mod.info").write_bytes(ustr("TestMod") + struct.pack("<I", 1) + ustr("TestMap"))
    (item / "modmeta.info").write_bytes(struct.pack("<I", 1) + ustr("ModType") + ustr("1"))
    for index in range(files):
        folder = item / f"Dinos{index % 40}" / f"Part{index % 3}"
        folder.mkdir(parents=True, exist_ok=True)
        if index % 100 == 0:
            (folder / f"asset{index}.uasset.z").write_bytes(packed(b"asset" * 400))
            (folder / f"asset{index}.uasset.z.uncompressed_size").write_bytes(b"2000")
        else:
            (folder / f"asset{index}.uasset").write_bytes(b"a" * 64)
    (workshop / f"appworkshop_346110.acf").write_text(ACF % number, encoding="utf-8")
    (Path(tools) / "steamcmd" / "steamcmd.exe").write_bytes(b"MZ")
    return item


def fake_steamcmd(script, *arguments):
    """subprocess.Popen for preparation_io: steamcmd.exe becomes ``script`` run by this Python, with
    ``arguments`` and then SteamCMD's own."""
    real = subprocess.Popen

    def popen(command, **options):
        if str(command[0]).endswith("steamcmd.exe"):
            options.pop("cwd", None)
            return real([sys.executable, str(script), *arguments, *map(str, command[1:])], **options)
        return real(command, **options)

    return patch.object(preparation_io.subprocess, "Popen", popen)


class RunToolTests(unittest.TestCase):
    """preparation_io.run_tool: the loop the job was stuck in."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def script(self, text):
        path = self.root / "tool.py"
        path.write_text(text, encoding="utf-8")
        return path

    def run_script(self, text, *arguments, activity=None, cancel=None, silent_timeout=600):
        lines = []
        with fake_steamcmd(self.script(text), *arguments):
            code = run_tool(self.root / "steamcmd.exe", [], cancel or threading.Event(), lines.append,
                            silent_timeout=silent_timeout, activity=activity)
        return code, lines

    def test_waiting_lines_are_all_read_before_activity_runs_again(self):
        calls = []

        def activity():   # a slow look at the download folder
            calls.append(time.monotonic())
            time.sleep(0.2)
            return False

        began = time.monotonic()
        code, lines = self.run_script(STEAMCMD, MOD, "0.5", activity=activity)
        took = time.monotonic() - began
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 33)
        self.assertIn("Updating workshop item details failed with Failure", lines)
        self.assertEqual(lines[-1], "Unloading Steam API...OK")
        # One line a turn (build26) ran activity 34 more times after the tool had ended: 7 seconds here, minutes
        # with a 3 GB mod's folder to walk.
        self.assertLess(took, 4.0)
        self.assertLess(len(calls), 12)

    def test_a_tool_that_ended_is_not_waited_for_while_its_pipe_stays_open(self):
        with patch.object(preparation_io, "EXIT_GRACE", 0.5):
            began = time.monotonic()
            code, lines = self.run_script(HELD_PIPE)
            took = time.monotonic() - began
        child = int(lines[0].split()[1])
        try:
            self.assertEqual(code, 0)
            self.assertEqual(lines[1], "Success. Downloaded item 1 to somewhere")
            self.assertLess(took, 10.0)   # build26: silent_timeout (10 minutes), with activity spinning meanwhile
        finally:
            subprocess.run([str(preparation_io.system_tool("taskkill.exe")), "/PID", str(child), "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                           creationflags=subprocess.CREATE_NO_WINDOW)

    def test_cancel_still_stops_it_at_once(self):
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        began = time.monotonic()
        with self.assertRaises(PrepareCancelled):
            self.run_script("import time; time.sleep(30)", cancel=cancel)
        self.assertLess(time.monotonic() - began, 10.0)

    def test_a_silent_tool_is_still_stopped(self):
        with self.assertRaises(PrepareError) as caught:
            self.run_script("import time; time.sleep(30)", silent_timeout=0.6)
        self.assertNotIsInstance(caught.exception, PrepareCancelled)
        self.assertIn("stopped responding", str(caught.exception))


class Clock:
    def __init__(self):
        self.at = 1000.0

    def monotonic(self):
        return self.at


class PacingTests(unittest.TestCase):
    """ark_workshop's check during the download: paced from its end, so a slow one never runs back to back."""

    def measured(self, cost, turns=400, turn=0.25):
        """How often the download folder is measured over ``turns`` turns of run_tool's loop, when one
        measurement takes ``cost`` seconds."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "state").mkdir()
        workshop = ark_workshop.Workshop(root, root / "state")
        clock, calls = Clock(), []

        def measure():
            calls.append(clock.at)
            clock.at += cost

        def tool(program, arguments, cancel, watch, *, activity, **_):
            for _ in range(turns):
                activity()
                clock.at += turn
            return 1

        workshop.on_activity = measure
        with (patch.object(ark_workshop, "run_tool", tool), patch.object(ark_workshop, "_bootstrap"),
              patch.object(ark_workshop, "_require_space"), patch.object(ark_workshop.time, "monotonic", clock.monotonic)):
            with self.assertRaises(PrepareError):
                workshop.acquire(MOD, threading.Event(), lambda step: None)
        return calls, clock.at - 1000.0

    def test_a_quick_measurement_runs_about_every_two_seconds(self):
        calls, spent = self.measured(cost=0.05)
        self.assertGreater(len(calls), 30)
        self.assertLess(len(calls), 55)   # 100 seconds of download
        self.assertTrue(all(later - earlier >= 2.0 for earlier, later in zip(calls, calls[1:])))

    def test_a_slow_measurement_never_runs_back_to_back(self):
        # build26: a 5-second walk ran on all 400 turns (the pause was counted from the walk's start).
        calls, spent = self.measured(cost=5.0)
        self.assertLess(len(calls), 30)
        self.assertLessEqual(len(calls) * 5.0, spent / 3 + 5.0)   # at most a third of the time
        self.assertTrue(all(later - earlier >= 15.0 for earlier, later in zip(calls, calls[1:])))


class StuckAtNinetyNineTests(unittest.TestCase):
    """The whole path the owner's PC took: ClientMods.install, SteamCMD's real last lines, a large content tree."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.game = make_game(self.root / "lib")
        self.tools = self.root / "tools"
        self.mods = ClientMods(self.tools, self.game, ark_open=lambda: False)
        self.script = self.root / "steamcmd.py"
        self.script.write_text(STEAMCMD, encoding="utf-8")

    def test_the_mod_is_installed_soon_after_steamcmd_ends(self):
        downloaded_item(self.tools)
        steps, walks = [], []

        def progress():   # the job's own: measure Steam's folder; slow, as for a 3 GB mod
            walks.append(self.mods.downloaded_bytes())
            time.sleep(2.2)

        began = time.monotonic()
        with patch.object(ark_workshop, "_bootstrap"), fake_steamcmd(self.script, MOD, "1.0"):
            receipt = self.mods.install(MOD, threading.Event(),
                                        lambda step: steps.append((step.stage, time.monotonic() - began)), progress)
        installing = dict(steps)["Installing"]
        # SteamCMD ends after 1 second and leaves 33 lines. build26 walked the folder once per line before it
        # went on: over 70 seconds here, 8 minutes and more on the owner's PC.
        self.assertLess(installing, 12.0)
        self.assertLess(len(walks), 5)
        self.assertGreater(walks[-1], 600 * 60)
        self.assertEqual(receipt["version"], "1234567890123456789")
        mods = self.game / "ShooterGame" / "Content" / "Mods"
        self.assertTrue((mods / (MOD + ".mod")).is_file())
        self.assertEqual((mods / MOD / "Dinos0" / "Part0" / "asset0.uasset").read_bytes(), b"asset" * 400)
        self.assertFalse((self.tools / "steamcmd" / "steamapps" / "workshop").exists())   # in ARK's folder now
        state = self.game / "ShooterGame" / "Saved" / ".sharever-mods"
        self.assertEqual([path.name for path in state.glob("mod-staging-*")], [])

    def test_cancel_keeps_steams_cache(self):
        item = downloaded_item(self.tools, files=20)
        cancel = threading.Event()
        threading.Timer(0.4, cancel.set).start()
        with patch.object(ark_workshop, "_bootstrap"), fake_steamcmd(self.script, MOD, "30"):
            with self.assertRaises(PrepareCancelled):
                self.mods.install(MOD, cancel, lambda step: None)
        self.assertTrue((item / "mod.info").is_file())   # build26 deleted all of it
        self.assertEqual(folder_size(self.mods.workshop.downloads), self.mods.downloaded_bytes())
        self.assertFalse((self.game / "ShooterGame" / "Content" / "Mods" / MOD).exists())

    def test_a_failed_download_keeps_steams_cache(self):
        item = downloaded_item(self.tools, files=20)
        fail = self.root / "fail.py"
        fail.write_text("import sys\nprint('ERROR! Download item %s failed (Failure).' % sys.argv[1])\nsys.exit(10)\n",
                        encoding="utf-8")
        with patch.object(ark_workshop, "_bootstrap"), fake_steamcmd(fail, MOD):
            with self.assertRaises(PrepareError) as caught:
                self.mods.install(MOD, threading.Event(), lambda step: None)
        self.assertIn("Steam couldn’t download mod", str(caught.exception))
        self.assertTrue((item / "mod.info").is_file())

    def test_folder_size_counts_every_file_in_every_folder(self):
        item = downloaded_item(self.tools, files=300)
        expected = sum(path.stat().st_size for path in self.mods.workshop.downloads.rglob("*") if path.is_file())
        self.assertEqual(self.mods.downloaded_bytes(), expected)
        self.assertEqual(folder_size(self.root / "missing"), 0)
        self.assertGreater(folder_size(item), 0)


# build27: honest phases, the stall watchdog and the speed-ups ----------------------------------------------------

# SteamCMD for any number of mods in one session: for each "+workshop_download_item 346110 <id>" it writes the
# mod into Steam's cache and prints SteamCMD's own lines. <tools>/mode.txt makes it misbehave:
#   "fail <id>"  that mod fails (and, as with +@ShutdownOnFailedCommand 1, the session ends there)
#   "hang"       the first session prints one line, then stands still (the next ones work)
#   "slow"       it takes 4 seconds before the first mod
#   "half <id>"  that mod comes half way (downloads/346110/<id>), then the tool goes on "downloading" for two minutes
SESSION = r'''
import os, shutil, struct, sys, time, zlib
tools, arguments = sys.argv[1], sys.argv[2:]
ids = [arguments[i + 2] for i, word in enumerate(arguments) if word == "+workshop_download_item"]
workshop = os.path.join(tools, "steamcmd", "steamapps", "workshop")
mode_file = os.path.join(tools, "mode.txt")
mode = open(mode_file).read().split() if os.path.exists(mode_file) else []
with open(os.path.join(tools, "sessions.log"), "a") as log:
    log.write("%d %s\n" % (os.getpid(), " ".join(arguments)))
def ustr(text):
    data = text.encode() + b"\0"
    return struct.pack("<i", len(data)) + data
def packed(data):
    block = zlib.compress(data)
    return struct.pack("<6Q", 0x9E2A83C1, 131072, len(block), len(data), len(block), len(data)) + block
print("Loading Steam API...OK", flush=True)
if mode[:1] == ["hang"]:
    os.remove(mode_file)
    print("Downloading item %s ..." % ids[0], flush=True)
    time.sleep(120)
if mode[:1] == ["slow"]:
    time.sleep(4)
done = []
for number in ids:
    print("Downloading item %s ..." % number, flush=True)
    if mode[:1] == ["fail"] and mode[1] == number:
        print("ERROR! Download item %s failed (Failure)." % number, flush=True)
        sys.exit(10)
    going = os.path.join(workshop, "downloads", "346110", number)
    if mode[:1] == ["half"] and mode[1] == number:
        os.makedirs(going, exist_ok=True)
        open(os.path.join(going, "part.bin"), "wb").write(b"p" * 2000)
        time.sleep(120)
    if os.path.isdir(going):   # it carries on, as SteamCMD does
        shutil.rmtree(going)
    item = os.path.join(workshop, "content", "346110", number, "WindowsNoEditor")
    os.makedirs(os.path.join(item, "Dinos"), exist_ok=True)
    open(os.path.join(item, "mod.info"), "wb").write(ustr("Mod" + number) + struct.pack("<I", 1) + ustr("TestMap"))
    open(os.path.join(item, "modmeta.info"), "wb").write(struct.pack("<I", 1) + ustr("ModType") + ustr("1"))
    for index in range(12):
        open(os.path.join(item, "Dinos", "plain%d.uasset" % index), "wb").write(number.encode() * 20)
    open(os.path.join(item, "Dinos", "big.umap.z"), "wb").write(packed(number.encode() * 9000))
    open(os.path.join(item, "Dinos", "big.umap.z.uncompressed_size"), "wb").write(b"1")
    done.append(number)
    here = sorted(os.listdir(os.path.join(workshop, "content", "346110")))
    body = "".join('\t\t"%s"\n\t\t{\n\t\t\t"manifest"\t\t"77%s"\n\t\t}\n' % (n, n) for n in here)
    open(os.path.join(workshop, "appworkshop_346110.acf"), "w").write(
        '"AppWorkshop"\n{\n\t"appid"\t\t"346110"\n\t"WorkshopItemsInstalled"\n\t{\n%s\t}\n}\n' % body)
    if "validate" in arguments:
        print("[ 50%] Validating...", flush=True)
    print('Success. Downloaded item %s to "x" (1 bytes) ' % number, flush=True)
print("Unloading Steam API...OK", flush=True)
'''

A, B, C = "731604991", "1404697612", "693416678"


class Build27Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.game = make_game(self.root / "lib")
        self.tools = self.root / "tools"
        (self.tools / "steamcmd").mkdir(parents=True)
        (self.tools / "steamcmd" / "steamcmd.exe").write_bytes(b"MZ")
        self.open = False
        self.mods = ClientMods(self.tools, self.game, ark_open=lambda: self.open)
        self.mods.workshop.sleep = lambda seconds: self.slept.append(seconds)
        self.slept = []
        script = self.root / "session.py"
        script.write_text(SESSION, encoding="utf-8")
        self.enterContext(patch.object(ark_workshop, "_bootstrap"))
        self.enterContext(fake_steamcmd(script, str(self.tools)))
        self.folder = self.game / "ShooterGame" / "Content" / "Mods"
        self.state = self.game / "ShooterGame" / "Saved" / ".sharever-mods"

    def mode(self, words):
        (self.tools / "mode.txt").write_text(words, encoding="utf-8")

    def sessions(self):
        log = self.tools / "sessions.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def here(self, number):
        return (self.folder / number / "Dinos" / "big.umap").is_file() and (self.folder / (number + ".mod")).is_file()

    def install(self, number, **more):
        steps = []
        receipt = self.mods.install(number, threading.Event(), steps.append, **more)
        return receipt, steps


class PhaseTests(Build27Case):
    def test_every_step_after_the_download_is_said(self):
        receipt, steps = self.install(A)
        stages = [step.stage for step in steps]
        self.assertEqual(list(dict.fromkeys(stages)), ["Downloading", "Checking files", "Unpacking", "Installing"])
        self.assertEqual(stages[-1], "Installing")                      # the fingerprint and the move
        unpacking = [step for step in steps if step.stage == "Unpacking" and step.total]
        self.assertEqual(unpacking[-1].done, unpacking[-1].total)       # by bytes unpacked, to the end
        self.assertEqual(unpacking[-1].total, sum(path.stat().st_size for path in (self.folder / A).rglob("*")
                                                  if path.is_file()))
        self.assertTrue(all(first.done <= second.done for first, second in zip(unpacking, unpacking[1:])))
        self.assertTrue(self.here(A))
        self.assertEqual(receipt["version"], "77" + A)

    def test_unpacking_reports_inside_one_large_file(self):
        source, output = self.root / "src", self.root / "out"
        source.mkdir()
        data = os.urandom(1024) * 3000   # 3 MB in 128 KB chunks
        chunks = [zlib.compress(data[at:at + 131072]) for at in range(0, len(data), 131072)]
        head = struct.pack("<4Q", 0x9E2A83C1, 131072, sum(map(len, chunks)), len(data))
        table = b"".join(struct.pack("<2Q", len(chunk), min(131072, len(data) - index * 131072))
                         for index, chunk in enumerate(chunks))
        (source / "Map.umap.z").write_bytes(head + table + b"".join(chunks))
        seen = []
        with patch.object(ark_workshop.time, "monotonic", side_effect=iter(range(0, 10**6)).__next__):
            ark_workshop._cook(source, output, threading.Event(), lambda done, total: seen.append((done, total)))
        self.assertEqual((output / "Map.umap").read_bytes(), data)
        self.assertGreater(len(seen), 10)
        self.assertEqual(seen[-1], (len(data), len(data)))
        self.assertLess(seen[0][0], len(data) // 4)

    def test_the_jobs_words_never_stay_on_a_download_percentage(self):
        job = Job("list:x", (A, B))
        job.next_mod(0, "Primal Fear", 1000)
        self.assertEqual(job.words(), "Downloading")
        job.advance(400, 1000, now=10.0)
        job.advance(1000, 1000, now=14.0)
        self.assertEqual(job.words(), "Downloading 99%")
        self.assertEqual(job.speed, 150.0)                      # measured
        job.set_phase(client_mods_qt.CHECK)
        self.assertEqual(job.words(), "Checking files")
        self.assertIsNone(job.speed)                            # nothing downloads now: no speed, no time left
        self.assertIsNone(job.time_left)
        job.set_phase(client_mods_qt.UNPACK, 0, None)
        self.assertEqual(job.words(), "Unpacking")
        job.set_phase(client_mods_qt.UNPACK, 412, 1000)
        self.assertEqual(job.words(), "Unpacking 41%")
        job.set_phase(client_mods_qt.INSTALL)
        self.assertEqual(job.words(), "Installing")
        job.set_phase(client_mods_qt.INSTALL, 250, 1000)
        self.assertEqual(job.words(), "Installing 25%")
        mods = WorldMods((ModState(A, "Primal Fear", 1000, MISSING), ModState(B, "S+", 10, MISSING)), job)
        self.assertEqual(mods.status(), "Installing · 1 of 2")
        job.next_mod(1, "S+", 10)
        self.assertEqual((job.phase, job.words()), (client_mods_qt.DOWNLOAD, "Downloading"))

    def test_a_step_that_stands_still_is_said_after_five_minutes(self):
        job = Job("list:x", (A,))
        job.next_mod(0, "Primal Fear", 1000)
        job.set_phase(client_mods_qt.UNPACK, 10, 100)
        at = job.beat
        self.assertEqual(job.quiet_words(at + 299), "")
        self.assertIn("No progress for 5 min", job.quiet_words(at + 301))
        self.assertIn("No progress for 7 min", job.quiet_words(at + 430))
        job.set_phase(client_mods_qt.UNPACK, 11, 100)           # it moved again
        self.assertEqual(job.quiet_words(job.beat + 5), "")
        job.retry(2, 3)                                         # a download is watched by the tool's own watchdog
        self.assertEqual(job.quiet_words(job.beat + 5000), "")


class WatchdogTests(Build27Case):
    def test_a_download_that_stands_still_is_closed_and_started_again(self):
        self.mode("hang")
        with patch.object(ark_workshop, "STALL_AFTER", 0.6):
            receipt, steps = self.install(A)
        sessions = self.sessions()
        self.assertEqual(len(sessions), 2)                              # the second continues: the content stays
        stalled = int(sessions[0].split()[0])
        self.assertFalse(psutil.pid_exists(stalled))                    # only the tool Connect started is closed
        self.assertIn(STALL_TEXT, [step.stage for step in steps])       # the plain reason
        self.assertEqual(self.slept, [1] * 15)                          # 15 seconds before the next try: never fast
        self.assertTrue(self.here(A))
        self.assertEqual(receipt["id"], A)

    def test_it_gives_up_after_three_tries_with_a_plain_reason(self):
        calls = []

        def stalls(*args, **kwargs):
            calls.append(1)
            error = PrepareError("Steam’s download tool stopped responding. Try again: the download goes on where "
                                 "it stopped.")
            error.kind = "stalled"
            raise error

        with patch.object(ark_workshop, "run_tool", stalls):
            steps = []
            with self.assertRaises(PrepareError) as caught:
                self.mods.install(A, threading.Event(), steps.append)
        self.assertEqual(len(calls), 3)                         # three in all, not three more by install()
        self.assertEqual(sum(self.slept), 15 + 30)
        self.assertEqual(str(caught.exception), "The download made no progress for 5 minutes, 3 times in a row. "
                                                "Check your internet connection, then try again: it continues where "
                                                "it stopped.")
        said = [(step.attempt, step.tries, step.kind) for step in steps if isinstance(step, Retry)]
        self.assertEqual(list(dict.fromkeys(said)), [(2, 3, "stalled"), (3, 3, "stalled")])

    def test_bytes_arriving_count_as_progress_without_any_line(self):
        script = self.root / "quiet.py"
        script.write_text("import time\ntime.sleep(1.5)\n", encoding="utf-8")
        with fake_steamcmd(script):
            code = run_tool(self.root / "steamcmd.exe", [], threading.Event(), lambda line: None,
                            silent_timeout=0.5, activity=lambda: True)   # the download folder grows
        self.assertEqual(code, 0)

    def test_a_stall_is_marked_and_the_tool_is_closed(self):
        script = self.root / "silent.py"
        script.write_text("import os, time\nprint(os.getpid(), flush=True)\ntime.sleep(120)\n", encoding="utf-8")
        lines = []
        with fake_steamcmd(script), self.assertRaises(PrepareError) as caught:
            run_tool(self.root / "steamcmd.exe", [], threading.Event(), lines.append, silent_timeout=0.5,
                     activity=lambda: False)
        self.assertEqual(caught.exception.kind, "stalled")
        self.assertFalse(psutil.pid_exists(int(lines[0])))

    def test_files_windows_wont_let_go_are_tried_once_more(self):
        real, calls = mod_store._cook, []

        def busy_once(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError(13, "The process cannot access the file")
            return real(*args, **kwargs)

        with patch.object(mod_store, "_cook", busy_once):
            self.install(A)
        self.assertTrue(self.here(A))
        with patch.object(mod_store, "_cook", side_effect=PermissionError(13, "in use")):
            with self.assertRaises(PrepareError) as caught:
                self.install(B)
        self.assertEqual(str(caught.exception), FILES_BUSY)
        self.assertFalse((self.folder / B).exists())
        self.assertEqual([path.name for path in self.state.glob("mod-staging-*")], [])
        self.assertTrue((self.mods.workshop.downloads / "content" / "346110" / B).is_dir())   # kept for the retry


class SpeedTests(Build27Case):
    def test_several_mods_come_down_in_one_session(self):
        got = self.mods.prefetch((A, B, C), 3000, threading.Event(), lambda step: None)
        self.assertEqual(got, (A, B, C))
        self.assertEqual(len(self.sessions()), 1)
        arguments = self.sessions()[0].split()[1:]
        self.assertEqual(arguments.count("+workshop_download_item"), 3)
        self.assertEqual(arguments[-1], "+quit")
        self.assertEqual(arguments.count("validate"), 3)
        for number in (A, B, C):
            self.assertFalse(self.here(number))                 # nothing is installed by a download
            receipt, steps = self.install(number)
            self.assertTrue(self.here(number))
            self.assertEqual(receipt["version"], "77" + number)
            self.assertNotIn("Downloading", [step.stage for step in steps])   # it is down already
            waiting = number != C
            self.assertEqual(self.mods.workshop.downloads.exists(), waiting)   # the cache goes with the last one
        self.assertEqual(len(self.sessions()), 1)               # SteamCMD wasn't started again
        self.assertEqual(self.mods.workshop.fetched, {})

    def test_a_mod_that_fails_in_the_session_downloads_on_its_own(self):
        self.mode(f"fail {B}")
        got = self.mods.prefetch((A, B, C), 3000, threading.Event(), lambda step: None)
        self.assertEqual(got, (A,))                             # only what SteamCMD itself said succeeded
        self.install(A)
        self.assertEqual(len(self.sessions()), 1)
        with self.assertRaises(PrepareError) as caught:
            self.install(B)
        self.assertIn(f"Steam couldn’t download mod {B}", str(caught.exception))
        self.assertFalse(self.here(B))
        (self.tools / "mode.txt").unlink()
        self.install(C)
        self.assertTrue(self.here(A) and self.here(C))

    def test_a_success_line_without_steams_record_is_not_trusted(self):
        with patch.object(self.mods.workshop, "downloaded", return_value=None):
            self.assertEqual(self.mods.prefetch((A, B), 2000, threading.Event(), lambda step: None), ())
        self.assertEqual(self.mods.workshop.fetched, {})

    def test_ark_opening_stops_the_session_and_nothing_is_installed(self):
        self.mode("slow")

        def progress():   # ARK starts while Steam's tool downloads
            self.open = True

        with self.assertRaises(PrepareError) as caught:
            self.mods.prefetch((A, B), 2000, threading.Event(), lambda step: None, progress)
        self.assertEqual(str(caught.exception), ARK_OPEN)
        self.assertEqual(list(self.folder.iterdir()), [])
        with self.assertRaises(PrepareError):
            self.install(A)                                     # still open: the guard holds for the install too
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_without_room_for_all_of_them_they_download_one_by_one(self):
        def no_room(path, minimum, *more):
            raise PrepareError("There isn’t enough free space on the drive.")

        with patch.object(client_mods, "_require_space", no_room):
            self.assertEqual(self.mods.prefetch((A, B), 2000, threading.Event(), lambda step: None), ())
        self.assertEqual(self.sessions(), [])
        self.install(A)
        self.assertEqual(len(self.sessions()), 1)
        self.assertTrue(self.here(A))

    def test_release_forgets_what_wasnt_installed(self):
        self.mods.prefetch((A, B), 2000, threading.Event(), lambda step: None)
        self.mods.release()
        self.install(A)
        self.assertEqual(len(self.sessions()), 2)               # asked of SteamCMD again, as before
        cache = self.mods.workshop.cache                        # B is down and waits: its download isn't thrown away
        self.assertEqual(cache.mods(), {B})

    def test_the_mod_is_read_in_full_once_not_twice(self):
        with patch.object(ark_workshop, "_digest", wraps=ark_workshop._digest) as read:
            receipt, _ = self.install(A)
        files = [path for path in (self.folder / A).rglob("*") if path.is_file()]
        self.assertEqual(read.call_count, len(files) + 1)       # every file and the .mod file, once
        with patch.object(ark_workshop, "_digest", wraps=ark_workshop._digest) as read:
            for _ in range(2):   # any later check reads every file again: only the rename is taken on trust
                self.assertEqual(ark_workshop.fingerprint(self.folder / A, self.folder / (A + ".mod")),
                                 receipt["sha"])
        self.assertEqual(read.call_count, 2 * (len(files) + 1))
        self.assertEqual(self.mods.workshop.installed(A), receipt)

    def test_a_file_that_changed_during_the_move_is_still_caught(self):
        real = mod_store.moved

        def tamper(staged, targets):
            real(staged, targets)
            victim = targets[0] / "Dinos" / "plain3.uasset"
            data = victim.read_bytes()
            victim.write_bytes(b"X" + data[1:])                 # the same size, other content
            os.utime(victim, ns=(1, victim.stat().st_mtime_ns + 2_000_000_000))

        with patch.object(mod_store, "moved", tamper):
            with self.assertRaises(PrepareError) as caught:
                self.install(A)
        self.assertEqual(str(caught.exception), "The installed Workshop item did not match its staged files.")
        self.assertFalse((self.folder / A).exists())
        self.assertFalse((self.folder / (A + ".mod")).exists())
        self.assertFalse(self.mods.workshop.intent.exists())
        self.assertIsNone(self.mods.receipt(A))

    def test_a_folder_swapped_for_other_files_is_still_caught(self):
        real = mod_store.moved

        def swap_in_a_copy(staged, targets):
            real(staged, targets)
            victim = targets[0] / "Dinos" / "plain3.uasset"
            info = victim.stat()
            copy = victim.with_name("copy")
            copy.write_bytes(b"Y" * info.st_size)
            os.utime(copy, ns=(info.st_atime_ns, info.st_mtime_ns))   # same name, size and time: another file
            victim.unlink()
            copy.rename(victim)

        with patch.object(mod_store, "moved", swap_in_a_copy):
            with self.assertRaises(PrepareError):
                self.install(A)
        self.assertFalse((self.folder / A).exists())

    def test_each_folder_is_checked_once_not_once_per_file(self):
        self.install(A)
        with patch.object(ark_workshop, "_check_path", wraps=ark_workshop._check_path) as check:
            ark_workshop.fingerprint(self.folder / A, self.folder / (A + ".mod"))
        files = [path for path in (self.folder / A).rglob("*") if path.is_file()]
        self.assertLess(check.call_count, len(files))            # build26: once per file, every parent each time
        link = self.root / "elsewhere"
        link.mkdir()
        (link / "stolen.uasset").write_bytes(b"x")
        import _winapi
        _winapi.CreateJunction(str(link), str(self.folder / A / "Linked"))   # a folder that leads elsewhere
        self.addCleanup(lambda: os.path.lexists(self.folder / A / "Linked") and os.rmdir(self.folder / A / "Linked"))
        with self.assertRaises(PrepareError):                    # the guard against redirected paths holds
            ark_workshop.fingerprint(self.folder / A, self.folder / (A + ".mod"))


class ModelTests(Build27Case):
    """The job as Download all runs it, with the real engine."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def model(self, sizes):
        social = SimpleNamespace(parity=True, call=lambda *args, **kwargs: None)
        model = ClientModsModel(social, self.tools, find_game=lambda: self.game, details=lambda numbers: {},
                                engine=lambda tools, root: self.mods)
        self.addCleanup(model.close)
        model._engine()
        model.details = {number: ModInfo(number, "Mod " + number, size, "77" + number)
                         for number, size in sizes.items()}
        self.words = []
        model.changed.connect(lambda: self.words.append(
            (model.job.index, model.job.words(), tuple(model.job.batch), model.world("list:x") is None)
        ) if model.job is not None else None)
        return model

    def run_list(self, model, numbers, timeout=60):
        self.assertTrue(model.download_list("list:x", numbers, "Pack"))
        deadline = time.monotonic() + timeout
        while model.job is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertIsNone(model.job, "the job did not finish")

    def test_download_all_uses_one_session_and_says_each_step(self):
        model = self.model({A: 4000, B: 5000, C: 6000})
        self.run_list(model, (A, B, C))
        self.assertEqual(model.errors, {})
        self.assertTrue(self.here(A) and self.here(B) and self.here(C))
        self.assertEqual(len(self.sessions()), 1)
        said = [words for _index, words, _batch, _ in self.words]
        for index in range(3):
            mine = [words for at, words, _batch, _ in self.words if at == index]
            self.assertTrue(any(words.startswith("Unpacking") for words in mine), mine)
            self.assertTrue(any(words.startswith("Installing") for words in mine), mine)
            order = [next(place for place, word in enumerate(("Downloading", "Downloaded", "Checking", "Unpacking",
                                                              "Installing", "Ready")) if words.startswith(word))
                     for words in mine]
            self.assertEqual(order, sorted(order), "a mod's phase only moves forward")
        self.assertIn((A, B, C), [batch for _i, _w, batch, _ in self.words])
        self.assertFalse(model.pulse.isActive())
        self.assertFalse(self.mods.workshop.downloads.exists())
        for index in (1, 2):   # down with the first one: no download is shown for them again
            self.assertEqual([words for at, words, _b, _ in self.words if at == index
                              and words.startswith("Downloading")], [])
        self.assertEqual(said[-1], "Ready")

    def test_a_big_mod_goes_alone_and_mods_of_unknown_size_too(self):
        model = self.model({A: 3 * 1024**3, B: 5000, C: None})
        self.run_list(model, (A, B, C))
        self.assertEqual(model.errors, {})
        self.assertTrue(self.here(A) and self.here(B) and self.here(C))
        self.assertEqual(len(self.sessions()), 3)
        self.assertTrue(all(line.count("+workshop_download_item") == 1 for line in self.sessions()))

    def test_ark_opening_stops_the_run_with_the_usual_words(self):
        model = self.model({A: 4000, B: 5000})
        self.open = True
        self.run_list(model, (A, B))
        self.assertIn("ARK was opened", model.errors[("game", "list:x")])
        self.assertEqual(list(self.folder.iterdir()), [])
        self.assertEqual(self.mods.workshop.fetched, {})

    def test_the_pulse_says_when_a_step_stands_still(self):
        model = self.model({A: 4000})
        job = Job("list:x", (A,))
        job.next_mod(0, "Mod", 4000)
        model.job = job
        seen = []
        model.changed.connect(lambda: seen.append(job.quiet_shown))
        job.set_phase(client_mods_qt.UNPACK, 1, 100)
        model._pulse()
        self.assertEqual(seen, [])                              # nothing to say, nothing redrawn
        job.beat -= 400
        model._pulse()
        model._pulse()
        self.assertEqual(seen, [6])                             # once per minute that passes, not per look
        self.assertIn("No progress for 6 min", WorldMods((ModState(A, "Mod", 4000, MISSING),), job).status())
        model.job = None


class ListPageTests(ListCase):
    """Download all, on a list's page: the current mod's row and the line under the bar."""

    def test_the_row_says_the_step_and_the_line_a_speed_only_while_measured(self):
        screen, bar = self.open()
        gate = self.hold(PRIMAL.id)
        self.engine.write[PRIMAL.id] = int(0.4 * 2 * 1024**3)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and self.model.job.done > 0)
        job = self.model.job
        self.assertEqual(self.status(screen, PRIMAL), "Downloading 40%")
        self.assertEqual(bar.line.text(), "Downloading · 1 of 2 · 819 MB of 2.5 GB · Estimating…")   # one sample
        first = job.samples[-1]
        job.samples.append((first[0] + 4.0, first[1] + 40 * 1024**2))
        self.model.changed.emit()
        self.assertEqual(bar.line.text(), "Downloading · 1 of 2 · 819 MB of 2.5 GB · 10.0 MB/s · Estimating…")
        job.pace.shown = 200.0
        for phase, done, total, words in ((client_mods_qt.CHECK, None, None, "Checking files"),
                                          (client_mods_qt.UNPACK, 30, 100, "Unpacking 30%"),
                                          (client_mods_qt.INSTALL, None, None, "Installing")):
            job.set_phase(phase, done, total)
            self.model.changed.emit()
            self.assertEqual(self.status(screen, PRIMAL), words)
            self.assertEqual(self.status(screen, SPYGLASS), "Waiting")
            self.assertTrue(bar.line.text().startswith(f"{words.removesuffix(' 30%')} · 1 of 2 · 819 MB of 2.5 GB · "
                                                       "about "), bar.line.text())   # nothing downloads: no speed
            self.assertNotIn("MB/s", bar.line.text())
        job.beat -= 600
        self.model.changed.emit()
        self.assertIn("No progress for 10 min", bar.line.text())
        gate.set()
        self.settle(lambda: self.idle(bar))

    def test_mods_that_come_down_together_say_so(self):
        screen, bar = self.open()
        gate = self.hold(PRIMAL.id)
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and not self.model.job.checking)
        job = self.model.job
        job.batch, job.fetched = (PRIMAL.id, SPYGLASS.id), frozenset()
        job.size, job.done = 2500 * 1024**2, 2250 * 1024**2
        job.got = {PRIMAL.id: 2 * 1024**3, SPYGLASS.id: 200 * 1024**2}
        self.model.changed.emit()
        self.assertEqual([self.status(screen, mod) for mod in (PRIMAL, SPYGLASS)], ["Downloaded", "Downloading 40%"])
        self.assertAlmostEqual(bar.meter.value, 0.88, delta=0.03)          # the bar counts all of them
        job.got[PRIMAL.id] = 1024**3
        self.model.changed.emit()
        self.assertEqual(self.status(screen, PRIMAL), "Downloading 50%")   # its own, not the batch's
        job.fetched = frozenset(job.batch)
        job.set_phase(client_mods_qt.UNPACK, 5, 10)
        self.model.changed.emit()
        self.assertEqual([self.status(screen, mod) for mod in (PRIMAL, SPYGLASS)], ["Unpacking 50%", "Downloaded"])
        job.batch, job.fetched = (), frozenset()
        gate.set()
        self.settle(lambda: self.idle(bar))


if __name__ == "__main__":
    unittest.main()
