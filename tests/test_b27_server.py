"""build27, a hosting PC's own mods: copied from the player's Steam when it has them whole, downloaded with every step
said otherwise, and read in full once per session, not once per step of a start.

Temporary folders and a fake SteamCMD (test_b27_download) only."""

import os
import struct
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import ark_workshop, client_mods, host_updates, mod_copies
from sharever_connect.ark_studio import StudioEngine
from sharever_connect.client_mods import BY_STEAM, MISSING, READY, ModInfo, ServerMods
from sharever_connect.client_mods_qt import (GAME, SERVER, ClientModsModel, Job, WorldMods, server_offer,
                                             server_status)
from sharever_connect.mod_copies import SteamCopies
from sharever_connect.mod_room import Need, peaks
from sharever_connect.mod_run import Run, RunNotes
from sharever_connect.preparation_io import PrepareError
from sharever_connect.server_preparation import Progress
from sharever_connect.views.mods import ServerLine
from sharever_connect.views.mods_interrupted import InterruptedCard
from sharever_connect.views.start_steps import current_step
from tests.test_b27_download import A, B, C, Build27Case, packed, ustr

WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"


class ServerCase(Build27Case):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        self.running = False
        (self.tools / "server" / "ShooterGame" / "Content" / "Mods").mkdir(parents=True)
        self.mods_folder = self.tools / "server" / "ShooterGame" / "Content" / "Mods"
        self.steam = self.root / "lib" / "steamapps" / "workshop"
        self.newest = {}
        self.asked = []
        self.copies = SteamCopies(lambda: self.steam, self.ask)
        self.enterContext(patch.object(mod_copies, "shared", self.copies))
        self.server = ServerMods(self.tools, server_running=lambda: self.running)
        self.server.workshop.sleep = lambda seconds: None

    def ask(self, number):
        self.asked.append(number)
        version = self.newest.get(number)
        return ModInfo(number, "Mod " + number, 4000, version) if version else None

    def in_steam(self, *numbers, version=None, whole=True):
        """The player's Steam has ``numbers``: files, and Steam's own record with version and size."""
        sizes = {}
        for number in numbers:
            item = self.steam / "content" / "346110" / number / "WindowsNoEditor"
            (item / "Dinos").mkdir(parents=True)
            (item / "mod.info").write_bytes(ustr("Mod" + number) + struct.pack("<I", 1) + ustr("TestMap"))
            (item / "modmeta.info").write_bytes(struct.pack("<I", 1) + ustr("ModType") + ustr("1"))
            (item / "Dinos" / "plain.uasset").write_bytes(b"from steam " + number.encode())
            (item / "Dinos" / "big.umap.z").write_bytes(packed(number.encode() * 9000))
            (item / "Dinos" / "big.umap.z.uncompressed_size").write_bytes(b"1")
            sizes[number] = sum(path.stat().st_size for path in item.rglob("*") if path.is_file())
            self.newest.setdefault(number, version or "77" + number)
            if not whole:
                (item / "Dinos" / "plain.uasset").unlink()
        self.record(sizes, version)

    def record(self, sizes, version=None):
        body = "".join(f'"{number}"\n{{\n"size" "{size}"\n"manifest" "{version or "77" + number}"\n}}\n'
                       for number, size in sizes.items())
        (self.steam / "appworkshop_346110.acf").write_text(
            f'"AppWorkshop"\n{{\n"appid" "346110"\n"WorkshopItemsInstalled"\n{{\n{body}}}\n}}\n', encoding="utf-8")

    def in_server(self, number):
        return ((self.mods_folder / number / "Dinos" / "big.umap").is_file()
                and (self.mods_folder / (number + ".mod")).is_file())

    def from_steam(self, number):
        return (self.mods_folder / number / "Dinos" / "plain.uasset").is_file()

    def get(self, number):
        steps = []
        return self.server.install(number, threading.Event(), steps.append), steps

    def files(self, root):
        return {path.relative_to(root).as_posix(): (path.stat().st_size, path.stat().st_mtime_ns)
                for path in Path(root).rglob("*")}


class CopyTests(ServerCase):
    def test_a_mod_steam_has_is_copied_and_steams_folder_stays_untouched(self):
        self.in_steam(A)
        before = self.files(self.steam)
        receipt, steps = self.get(A)
        self.assertEqual(self.sessions(), [])                       # Steam's download tool never ran
        self.assertEqual(receipt["version"], "77" + A)
        self.assertTrue(self.in_server(A) and self.from_steam(A))
        self.assertEqual((self.mods_folder / A / "Dinos" / "big.umap").read_bytes(), A.encode() * 9000)
        self.assertEqual(self.files(self.steam), before)
        self.assertEqual(list(dict.fromkeys(step.stage for step in steps))[-2:],
                         ["Copying from your Steam", "Installing"])
        self.assertEqual(self.server.workshop.installed(A), receipt)

    def test_a_copied_mod_is_not_downloaded_just_to_look_for_an_update(self):
        self.in_steam(A)
        receipt, _ = self.get(A)
        again, steps = self.get(A)                                  # every start checks its mods
        self.assertEqual((again, self.sessions()), (receipt, []))
        self.assertEqual(steps[-1].stage, "Up to date")
        # The player unsubscribed: the server's copy is still the newest one, so there is nothing to fetch.
        (self.steam / "appworkshop_346110.acf").unlink()
        self.assertEqual(self.get(A)[0], receipt)
        self.assertEqual(self.sessions(), [])

    def test_a_newer_version_in_steam_is_copied_over_the_old_one(self):
        self.in_steam(A)
        self.get(A)
        self.newest[A] = "99"
        record = self.steam / "appworkshop_346110.acf"
        record.write_text(record.read_text(encoding="utf-8").replace("77" + A, "99"), encoding="utf-8")
        self.copies.infos.clear()
        self.assertEqual(self.get(A)[0]["version"], "99")
        self.assertEqual(self.sessions(), [])

    def downloaded_instead(self):
        receipt, steps = self.get(A)
        self.assertEqual(len(self.sessions()), 1)
        self.assertIn("Downloading", [step.stage for step in steps])
        self.assertTrue(self.in_server(A))
        self.assertFalse(self.from_steam(A))                        # nothing of Steam's folder got in
        self.assertEqual(receipt["version"], "77" + A)

    def test_mods_are_found_where_ark_was_moved_to_meanwhile(self):
        self.in_steam(A)
        now = [0.0]
        self.copies.now = lambda: now[0]
        self.assertIsNotNone(self.copies.current(A))
        old, self.steam = self.steam, self.root / "other" / "steamapps" / "workshop"
        self.steam.parent.mkdir(parents=True)
        old.rename(self.steam)                            # Steam moved ARK and its mods to another drive
        self.assertIsNone(self.copies.current(A))         # looked for once a minute, not at every mod
        now[0] = 61.0
        self.assertEqual(self.copies.current(A).folder, self.steam / "content" / "346110" / A)
        self.copies._find = lambda: None                  # its drive is away: nothing to copy, nothing breaks
        now[0] = 122.0
        self.assertIsNone(self.copies.current(A))
        self.assertIsNone(self.copies.find(A))

    def test_an_incomplete_copy_is_downloaded(self):
        self.in_steam(A, whole=False)
        self.downloaded_instead()

    def test_an_old_copy_is_downloaded(self):
        self.in_steam(A, version="5")
        self.newest[A] = "77" + A
        self.downloaded_instead()

    def test_without_steams_answer_nobody_guesses_that_a_copy_is_current(self):
        self.in_steam(A)
        self.newest.clear()
        self.downloaded_instead()

    def test_a_damaged_file_of_the_right_size_is_downloaded(self):
        self.in_steam(A)
        victim = self.steam / "content" / "346110" / A / "WindowsNoEditor" / "Dinos" / "big.umap.z"
        victim.write_bytes(victim.read_bytes()[:-20] + b"\0" * 20)
        self.downloaded_instead()

    def test_a_copy_steam_changes_meanwhile_is_downloaded(self):
        self.in_steam(A)
        real = ark_workshop._cook

        def cook(source, output, cancel, progress=None):
            size = real(source, output, cancel, progress)
            if self.steam in Path(source).parents:
                self.record({A: 12345})                             # Steam began an update
            return size

        with patch("sharever_connect.mod_store._cook", cook):
            self.downloaded_instead()

    def test_steams_web_is_asked_once_a_minute_when_it_is_silent(self):
        self.in_steam(A, B)
        self.newest.clear()
        self.get(A)
        self.get(B)
        self.assertEqual(self.asked, [A])

    def test_the_players_game_is_never_filled_from_there(self):
        self.assertIsNone(client_mods.ClientWorkshop(self.tools, self.game).copies)


class ServerRunTests(ServerCase):
    """Download on a hosted world, as the app runs it: no engine for the game's own mods."""

    def model(self, numbers, sizes=4000):
        social = SimpleNamespace(parity=True, call=lambda *args, **kwargs: None)
        details = {number: ModInfo(number, "Mod " + number, sizes, "77" + number) for number in numbers}
        model = ClientModsModel(social, self.tools, find_game=lambda: self.game, details=lambda asked: details,
                                server_root=lambda: self.tools, server_engine=lambda root: self.server)
        self.addCleanup(model.close)
        model.details = dict(details)
        model.lists, model.hosted = {WORLD: (tuple(numbers), model.now())}, {WORLD}
        model.names[WORLD] = "Island"
        model.check()
        self.wait(lambda: model.server(WORLD) is not None)
        return model

    def wait(self, until, timeout=30):
        deadline = time.monotonic() + timeout
        while not until() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertTrue(until())

    def test_copies_first_and_the_rest_in_one_session_with_every_step_said(self):
        self.in_steam(A)
        model = self.model((A, B, C))
        self.assertTrue(model.through_steam)
        mods = model.server(WORLD)
        self.assertEqual([(item.state, item.source) for item in mods.states],
                         [(MISSING, BY_STEAM), (MISSING, None), (MISSING, None)])
        self.assertEqual(server_status(mods), "Server: 2 mods to download · under 1 MB, 1 to copy from your Steam")
        self.assertIn("copy 1 mod from your Steam and download 2 mods", server_offer(mods))
        lines = []
        model.changed.connect(lambda: lines.append(server_status(model.server(WORLD)))
                              if model.server(WORLD).job else None)
        self.assertTrue(model.download(WORLD, SERVER, fresh_first=False))
        self.wait(lambda: model.job is None and model.server(WORLD).ready)
        self.assertEqual(model.errors, {})
        self.assertTrue(self.from_steam(A) and self.in_server(B) and self.in_server(C))
        self.assertEqual(len(self.sessions()), 1)                   # B and C with one sign-in
        self.assertNotIn(A, " ".join(self.sessions()))
        said = " | ".join(lines)
        self.assertIn("The server’s own copy: Copying from your Steam", said)
        self.assertIn("Unpacking · 2 of 3", said)
        self.assertIn("Installing · 3 of 3", said)
        self.assertEqual(server_status(model.server(WORLD)), "Server mods ready ✓")
        page = QWidget()                                            # the end is said on the world's card for a while
        self.addCleanup(page.deleteLater)
        line = ServerLine(SimpleNamespace(client_mods=model), WORLD, "Island")
        line.setParent(page)
        line.refresh()
        self.assertFalse(line.isHidden())
        self.assertEqual((line.status.text(), line.offer.text()),
                         ("Server mods ready ✓", "Finished: 1 copied from your Steam, 2 downloaded."))
        now = model.now()
        model.now = lambda: now + 601
        line.refresh()
        self.assertTrue(line.isHidden())
        self.assertTrue(self.server.workshop.downloads.exists())    # the next update downloads only what changed
        self.assertEqual(self.server.workshop.fetched, {})

    def test_all_in_steam_needs_no_download_at_all(self):
        self.in_steam(A, B)
        model = self.model((A, B))
        self.assertEqual(server_status(model.server(WORLD)), "Server: 2 mods to copy from your Steam")
        self.assertEqual(server_offer(model.server(WORLD)), "Get ready now: copy 2 mods from your Steam for the "
                                                            "server. Then the first Start is quick.")
        model.download(WORLD, SERVER, fresh_first=False)
        self.wait(lambda: model.job is None and model.server(WORLD).ready)
        self.assertEqual(self.sessions(), [])

    def test_a_server_that_starts_stops_the_session(self):
        model = self.model((A, B))
        self.running = True
        model.download(WORLD, SERVER, fresh_first=False)
        self.wait(lambda: model.job is None)
        self.assertEqual(self.sessions(), [])
        self.assertEqual(model.errors, {})                          # the start does it: nothing went wrong

    def test_a_full_drive_is_said_before_anything_downloads(self):
        model = self.model((A, B), sizes=50 * 1024**3)
        with patch("sharever_connect.mod_sync.free_space", return_value=("D:", 10 * 1024**3)):
            model.download(WORLD, SERVER, fresh_first=False)
            self.wait(lambda: model.job is None)
        self.assertIn("Not enough free space on D:", model.errors[(SERVER, WORLD)])
        self.assertEqual(self.sessions(), [])

    def test_copied_mods_need_no_room_for_a_download(self):
        self.in_steam(A)
        details = {A: ModInfo(A, "", 10 * 1024**3, "77" + A), B: ModInfo(B, "", 10 * 1024**3, "77" + B)}
        asked = []
        with patch.object(client_mods, "short_for", side_effect=lambda needs, *rest: asked.append((needs, rest))):
            self.server.shortage([(A,), (B,)], details)
        (((copy,), (fetch,)), rest), = asked
        self.assertEqual((copy.down - copy.here, fetch.down - fetch.here), (0, 10 * 1024**3))
        self.assertTrue(rest[-1])                                   # a server's downloads stay in Steam's cache
        group = [[Need(100, disk=10)], [Need(100, disk=10)]]
        self.assertEqual(peaks(group, False, keeps=True)[0] - peaks(group, False)[0], 100)

    def test_a_cut_during_the_servers_download_is_offered_again_and_goes_on(self):
        self.mode(f"half {B}")
        model = self.model((A, B))
        model.look_for_interrupted()
        model.download(WORLD, SERVER, fresh_first=False)
        part = self.tools / "steamcmd" / "steamapps" / "workshop" / "downloads" / "346110" / B / "part.bin"
        self.wait(part.exists)
        model.close()                                               # Connect is closed right then
        model.slow.shutdown(wait=True)
        self.assertEqual([run.kind for run in RunNotes(self.tools).read()], [SERVER])
        (self.tools / "mode.txt").unlink()
        model = self.model((A, B))
        self.assertTrue(model.server(WORLD).needed)
        model.look_for_interrupted()
        self.wait(lambda: model.interrupted)
        self.assertIsNone(model.job)                                # an offer, nothing by itself
        page = QWidget()
        self.addCleanup(page.deleteLater)
        card = InterruptedCard(SimpleNamespace(client_mods=model, hosting=SimpleNamespace(ark_client_open=True)), page)
        self.assertEqual((card.title.text(), card.text.text()),
                         ("The server’s mod download was interrupted", "Island · 2 of 2 mods left"))
        self.assertTrue(card.blocked.isHidden())                    # ARK may stay open: these aren't the game's mods
        self.assertTrue(card.continue_button.isEnabled())
        card.continue_button.click()
        self.wait(lambda: model.job is None and model.server(WORLD).ready)
        self.assertTrue(self.in_server(A) and self.in_server(B))
        self.assertEqual(RunNotes(self.tools).read(), ())

    def test_an_old_note_about_the_games_mods_offers_no_download(self):
        RunNotes(self.tools).begin(Run("list:x", GAME, "Dino Pack", (A,), {A: "77" + A}))
        model = self.model((B,))
        model.look_for_interrupted()
        self.wait(lambda: RunNotes(self.tools).read() == ())
        self.assertEqual(model.interrupted, ())                     # those come through the player's Steam now

    def test_the_time_left_doesnt_wait_for_a_download_that_never_comes(self):
        job = Job(WORLD, (A, B), total=2000, sizes={A: 1000, B: 1000}, kind=SERVER, copied=frozenset({A, B}))
        job.next_mod(0, "Mod", 1000)
        for at in range(0, 21, 5):
            job.set_phase("unpack", at * 40, 1000, now=100.0 + at)
        self.assertIsNotNone(job.time_left)
        self.assertTrue(job.line().startswith("Copying from your Steam · 1 of 2"), job.line())
        job.hear(Progress("Downloading"))                           # it wasn't whole after all
        self.assertEqual(job.phase_words(), "Downloading")
        self.assertNotIn(A, job.copied)


class StartTests(ServerCase):
    """A start gets missing mods too: its card says how much is down, and every file is read in full only once."""

    def test_the_start_card_says_how_much_is_down(self):
        self.newest[A] = "77" + A
        going = self.tools / "steamcmd" / "steamapps" / "workshop" / "downloads" / "346110" / A
        going.mkdir(parents=True)
        workshop = self.server.workshop
        said = []
        workshop.reporting = said.append
        look = workshop._watched(A)
        clock = [100.0]
        with patch.object(ark_workshop.time, "monotonic", lambda: clock[0]):
            for size in (500, 1000, 1000, 2000):
                (going / "part.bin").write_bytes(b"p" * size)
                look()
                clock[0] += 8
        self.assertEqual([step.stage for step in said][0], "Downloading · 1000 B of 3.9 KB")
        self.assertTrue(said[-1].stage.startswith("Downloading · 2 of 3.9 KB · about "), said[-1].stage)
        self.assertEqual((said[-1].done, said[-1].total), (2000, 4000))
        self.assertEqual(len(said), 2)                              # a look that found nothing new says nothing
        from sharever_connect.ark_studio import numbered
        shown = []
        numbered(shown.append, 3, 16)(said[-1])
        hosting = SimpleNamespace(web_progress=shown[0], web_kind="world.prepare", evidence=None)
        ctx = SimpleNamespace(hosting=hosting, client_mods=SimpleNamespace(title=lambda number: "S+"))
        step, words, done, total = current_step(ctx)
        self.assertTrue(words.startswith("Mod 3 of 16: Downloading · 2 of 3.9 KB"), words)
        self.assertTrue(words.endswith(" · S+"))
        self.assertEqual((done, total), (2000, 4000))

    def test_a_start_reads_the_mod_files_once_not_four_times(self):
        self.get(A)
        ark_workshop._VERIFIED.clear()                              # Connect was started again
        with patch.object(ark_workshop, "fingerprint", wraps=ark_workshop.fingerprint) as full:
            for _step in ("prepare", "apply", "start", "launch"):   # each makes its own engine
                self.assertIsNotNone(StudioEngine(self.tools).workshop.installed(A))
            self.assertEqual(full.call_count, 1)
            victim = self.mods_folder / A / "Dinos" / "big.umap"
            victim.write_bytes(b"other")
            self.assertIsNone(StudioEngine(self.tools).workshop.installed(A))   # a changed file is still noticed
            self.assertEqual(full.call_count, 2)

    def test_two_hosting_folders_never_share_what_was_checked(self):
        self.get(A)
        other = host_updates.HostWorkshop(self.root / "other")
        self.assertIsNot(other.verified, self.server.workshop.verified)
        self.assertIsNone(other.installed(A))

    def test_each_file_is_looked_at_once_for_the_quick_check(self):
        self.get(A)
        targets = self.server.workshop._targets(A)
        files = sum(path.is_file() for path in targets[0].rglob("*"))
        folders = sum(path.is_dir() for path in targets[0].rglob("*"))
        with patch.object(ark_workshop.os, "lstat", wraps=os.lstat) as look:
            ark_workshop.stat_signature(*targets)
        inside = [call for call in look.call_args_list if str(targets[0]) in str(call.args[0])
                  and str(call.args[0]) != str(targets[0])]
        self.assertEqual(len(inside), files + folders)
        with self.assertRaises(PrepareError):
            ark_workshop.stat_signature(self.root / "nowhere", targets[1])


class WordTests(ServerCase):
    def test_ready_states_say_nothing_about_copies(self):
        self.in_steam(A)
        self.get(A)
        state, = self.server.states((A,), {A: ModInfo(A, "", 1, "77" + A)})
        self.assertEqual(state.state, READY)
        self.assertEqual(WorldMods((state,)).copies, ())
