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
from unittest.mock import patch

from sharever_connect import ark_workshop, preparation_io
from sharever_connect.client_mods import ClientMods, folder_size
from sharever_connect.preparation_io import PrepareCancelled, PrepareError, run_tool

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
    """subprocess.Popen for preparation_io: steamcmd.exe becomes ``script`` run by this Python."""
    real = subprocess.Popen

    def popen(command, **options):
        if str(command[0]).endswith("steamcmd.exe"):
            options.pop("cwd", None)
            return real([sys.executable, str(script), *arguments], **options)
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


if __name__ == "__main__":
    unittest.main()
