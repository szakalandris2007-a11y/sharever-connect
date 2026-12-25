"""Mods part D: Smart Mod Sync on the world card (board 17) and the old-files dialog (board 20).

A fake sharever.app (tests/fake_mods_server.py) answers worlds/host-mods; a fake Steam makes each "download" on
the spot, and the real staging, swap, receipts and old-version store do the rest, in temp folders. Nothing runs
SteamCMD and nothing touches a real ARK folder."""

import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from sharever_connect import mod_store, mod_sync
from sharever_connect.client_mods import (ARK_OPEN, BY_CONNECT, BY_GAME, BY_OTHER, BY_STEAM, MISSING, READY, UPDATE,
                                          ClientMods, ModInfo, ModState)
from sharever_connect.client_mods_qt import ClientModsModel
from sharever_connect.components import COLORS, Dialog, apply_theme
from sharever_connect.mod_sync import (GET, HELD, RESTART, SWITCH, Local, Readiness, Room, Scan, Step, adjusted,
                                       plan_mods, shortage)
from sharever_connect.mod_sync import READY as SAME
from sharever_connect.mod_sync import UPDATE as NEWER
from sharever_connect.mods_api import HostMod, HostMods, WorldLink
from sharever_connect.preparation_io import PrepareCancelled
from sharever_connect.views.mods_ready import (CANCEL, CHECK, CHOOSE, CONTINUE, GET_READY, ReadyLine, StoreRoom,
                                               card_words, names_text)
from tests.fake_mods_server import FakeModsServer
from tests.test_client_mods import make_game
from tests.test_mod_store import workshop_item

WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"
LIST = "5a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
PRIMAL, STRUCT = "839162288", "731604991"
TITLES = {PRIMAL: "Primal Fear", STRUCT: "Super Structures"}
SIZES = {PRIMAL: 1400 * 1024**2, STRUCT: 300 * 1024**2}
GB = 1024**3


def host(*mods, current=True, status="running", list_id=None, sync=None):
    return HostMods(WORLD, status, current, 3, "1", "2026-12-21T12:00:00Z",
                    tuple(HostMod(number, "active", version) for number, version in mods), WorldLink(list_id, 1, sync))


def state(number, kind=READY, source=BY_CONNECT):
    return ModState(number, TITLES.get(number, ""), SIZES.get(number), kind, source)


class PlanTests(unittest.TestCase):
    """What Get mods ready would do with each mod, against the host's running versions."""

    def plan(self, kind, source, mine, wanted, steam, kept=()):
        report = host((PRIMAL, wanted)) if wanted else None
        details = {PRIMAL: ModInfo(PRIMAL, "Primal Fear", 10, steam)} if steam else {}
        local = {PRIMAL: Local(source, mine)} if source else {}
        return plan_mods([state(PRIMAL, kind, source)], report, local, details, kept)[0].action

    def test_the_matrix(self):
        self.assertEqual(self.plan(READY, BY_CONNECT, "1", "1", "1"), SAME)
        self.assertEqual(self.plan(UPDATE, BY_CONNECT, "1", "1", "2"), HELD)       # Steam's newer one waits
        self.assertEqual(self.plan(UPDATE, BY_CONNECT, "1", "2", "2"), NEWER)      # the host restarted with it
        self.assertEqual(self.plan(READY, BY_CONNECT, "2", "1", "2"), RESTART)     # this PC is ahead of the host
        self.assertEqual(self.plan(READY, BY_CONNECT, "2", "1", "2", kept={(PRIMAL, "1")}), SWITCH)
        self.assertEqual(self.plan(MISSING, None, None, "1", "1"), GET)
        self.assertEqual(self.plan(MISSING, None, None, "1", "2", kept={(PRIMAL, "1")}), SWITCH)
        self.assertEqual(self.plan(READY, BY_STEAM, "1", "1", "1"), SAME)
        self.assertEqual(self.plan(READY, BY_STEAM, "2", "1", "2"), RESTART)       # Steam's copy is ahead
        self.assertEqual(self.plan(READY, BY_STEAM, "1", "2", "2"), SAME)          # Steam updates its own copy
        self.assertEqual(self.plan(READY, BY_OTHER, None, "1", "1"), SAME)         # the player's own: left alone
        self.assertEqual(self.plan(UPDATE, BY_CONNECT, "1", "2", None), NEWER)     # Steam unknown: get the newest

    def test_a_world_that_isnt_running_goes_by_steam(self):
        self.assertEqual(self.plan(UPDATE, BY_CONNECT, "1", None, "2"), NEWER)
        self.assertEqual(self.plan(MISSING, None, None, None, "2"), GET)
        self.assertEqual(self.plan(READY, BY_CONNECT, "2", None, "2"), SAME)
        stopped = host((PRIMAL, "1"), current=False, status="stopped")
        steps = plan_mods([state(PRIMAL, UPDATE)], stopped, {PRIMAL: Local(BY_CONNECT, "1")},
                          {PRIMAL: ModInfo(PRIMAL, "Primal Fear", 10, "2")})
        self.assertEqual(steps[0].action, NEWER)    # its next start uses Steam's newest

    def test_built_in_mods_are_always_ready(self):
        steps = plan_mods([ModState("111111111", "Primitive+", None, READY, BY_GAME)], host(("111111111", "5")))
        self.assertEqual(steps[0].action, SAME)

    def test_the_rest_of_connect_sees_held_and_restart_as_nothing_to_do(self):
        states = [state(PRIMAL, UPDATE), state(STRUCT, READY)]
        steps = (Step(PRIMAL, "Primal Fear", 1, HELD), Step(STRUCT, "Super Structures", 1, SWITCH))
        self.assertEqual([item.state for item in adjusted(states, steps)], [READY, UPDATE])
        steps = (Step(PRIMAL, "Primal Fear", 1, RESTART), Step(STRUCT, "Super Structures", 1, GET))
        self.assertEqual([item.state for item in adjusted(states, steps)], [READY, MISSING])

    def test_space_needs_room_for_the_download_and_the_mods(self):
        todo = (Step(PRIMAL, "Primal Fear", 4 * GB, GET), Step(STRUCT, "S", None, SWITCH))
        plenty = Scan({}, {}, ark_drive="D:", ark_free=100 * GB, tools_drive="C:", tools_free=100 * GB)
        self.assertIsNone(shortage(todo, plenty))
        ark = Scan({}, {}, ark_drive="D:", ark_free=2 * GB, tools_drive="C:", tools_free=100 * GB)
        short = shortage(todo, ark)
        self.assertEqual((short.drive, short.downloads, short.free), ("D:", False, 2 * GB))
        tools = Scan({}, {}, ark_drive="D:", ark_free=100 * GB, tools_drive="C:", tools_free=GB)
        self.assertEqual((shortage(todo, tools).drive, shortage(todo, tools).downloads), ("C:", True))
        same = Scan({}, {}, ark_drive="C:", ark_free=5 * GB, tools_drive="c:", tools_free=5 * GB)
        self.assertEqual(shortage(todo, same).need, 4 * GB + mod_sync.ARK_ROOM + 4 * GB + mod_sync.TOOLS_ROOM)
        failed = shortage(todo, plenty, failed_drive="D:")   # it ran out there anyway: the unpacked estimate
        self.assertEqual((failed.drive, failed.about), ("D:", True))
        self.assertIsNone(shortage((Step(PRIMAL, "P", None, GET),), ark))   # size unknown: no guess

    def test_names(self):
        self.assertEqual(names_text(["A"]), "A")
        self.assertEqual(names_text(["A", "B"]), "A and B")
        self.assertEqual(names_text(["A", "B", "C", "D"]), "A, B and 2 more")


class Social:
    """worlds/get from a dict; sharever.app's mods routes from the fake server."""

    parity = True

    def __init__(self, server, lists):
        self.client = SimpleNamespace(mods_post=server.post)
        self.features = SimpleNamespace(has=lambda name: name == "modlists")
        self.lists = lists
        self.calls = []

    def call(self, path, body, callback, action="do that"):
        self.calls.append((path, body))
        callback({"mods": [{"id": number, "enabled": True} for number in self.lists[body["worldId"]]]}, None, None)
        return True


class FakeSteam(ClientMods):
    """ClientMods whose download is a Workshop item made on the spot (no SteamCMD); the real staging, swap,
    receipts and old-version store do the rest."""

    def __init__(self, tools, game, steam, ark_open):
        super().__init__(tools, game, ark_open=ark_open)
        self.steam = steam
        self.fetched = []
        self.gate = None
        self.during = None

    def prefetch(self, *_args, **_kwargs):
        return ()   # no session of Steam's tool here: install() makes each mod

    def install(self, number, cancel, report, progress=None, keep=True):
        self.guard()
        self.workshop.guard = self.guard
        self.workshop.keep_old = keep
        self.workshop.state.mkdir(parents=True, exist_ok=True)
        try:
            self.tidy()
            if self.during is not None:
                self.during()
            if self.gate is not None:
                self.gate.wait(5)
            if cancel.is_set():
                raise PrepareCancelled("Download cancelled.")
            self.guard()
            version = self.steam[number]
            self.fetched.append((number, version))
            source = workshop_item(self.tools / "dl" / uuid.uuid4().hex, f"{number}@{version}".encode())
            return self.workshop._publish(number, version, source, cancel)
        finally:
            self.workshop.keep_old = True
            self.clean()


class SyncCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game = make_game(self.root / "lib")
        self.tools = self.root / "tools"
        self.open = False
        self.steam = {PRIMAL: "100", STRUCT: "7"}
        self.engine = FakeSteam(self.tools, self.game, self.steam, lambda: self.open)
        self.server = FakeModsServer()
        self.report(PRIMAL, "100", STRUCT, "7")
        self.free = {"ark": 500 * GB, "tools": 500 * GB}
        self.drives = {"ark": "D:", "tools": "C:"}

        def free_space(path):
            where = "tools" if str(Path(path)).startswith(str(self.tools)) else "ark"
            return self.drives[where], self.free[where]

        patcher = patch.object(mod_sync, "free_space", side_effect=free_space)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.social = Social(self.server, {WORLD: [PRIMAL, STRUCT]})
        details = lambda numbers: {number: ModInfo(number, TITLES[number], SIZES[number], self.steam[number])  # noqa
                                   for number in numbers}
        self.made = []    # the folders an engine was made for
        self.model = ClientModsModel(self.social, self.tools, find_game=lambda: self.game, details=details,
                                     engine=lambda tools, root: (self.made.append(Path(tools)), self.engine)[1])
        self.addCleanup(self.model.close)
        self.sync = self.model.sync
        self.heard = []   # host reports that arrived (the clock can tick too coarsely to tell them apart)
        read = self.sync._host_read
        self.sync._host_read = lambda answer: (read(answer), self.heard.append(answer))
        self.world = {"worldId": WORLD, "name": "Bence’s Ragnarok", "status": "running", "hostName": "Bence"}
        self.ctx = SimpleNamespace(client_mods=self.model, hosting=SimpleNamespace(ark_client_open=False), window=None)
        self.addCleanup(self.drain)

    def report(self, *pairs, status="running", current=True, **link):
        mods = [{"id": pairs[index], "state": "active", "version": pairs[index + 1]}
                for index in range(0, len(pairs), 2)]
        self.server.worlds[WORLD] = {"modlistId": link.get("list_id"), "modlistRevision": 1,
                                     "modlistSync": link.get("sync"),
                                     "host": {"status": status, "current": current, "hostEpoch": 3, "mods": mods}}

    def settle(self, until, timeout=8):
        deadline = time.monotonic() + timeout
        while not until() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertTrue(until(), "the mods work did not finish")

    def start(self):
        self.model.track([(WORLD, "Bence’s Ragnarok")])
        self.settle(lambda: self.model.world(WORLD) is not None and self.sync.scan is not None
                    and self.sync.host(WORLD) is not None)
        return self.line()

    def line(self):
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        line = ReadyLine(self.ctx, WORLD, "Bence’s Ragnarok", lambda: self.world)
        line.setParent(holder)
        self.model.changed.connect(line.refresh)
        line.refresh()
        return line

    def look(self, line):
        """(pill, sentence, the action shown) after a fresh look at this PC."""
        line.refresh()
        shown = [key for key, control in line.buttons.items() if not control.isHidden()]
        return line.pill.text.text(), line.words.text(), shown[0] if shown else ""

    def recheck(self, details=True):
        """Read the host's report and look at this PC again, and wait for both (and anything queued before)."""
        heard = len(self.heard)
        self.sync.listed(WORLD, force=True)
        looked = []
        self.model.check(refresh_details=details, then=lambda: looked.append(True))
        self.settle(lambda: looked and len(self.heard) > heard and not self.model.job)

    def get_ready(self, line, action=GET_READY):
        line.buttons[action].click()
        self.settle(lambda: self.model.job is None and not self.model.queue)
        self.recheck(details=False)

    def drain(self):
        """No download may still run when the temp folders go."""
        if self.engine.gate is not None:
            self.engine.gate.set()
        if self.model.job is not None:
            self.model.cancel()
        deadline = time.monotonic() + 8
        while self.model.job is not None and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)

    def installed(self, number):
        return (self.engine.folder / number / "Content" / "Test.uasset").read_bytes().decode()


class CardTests(SyncCase):
    def test_missing_mods_then_one_click_and_the_card_says_ready(self):
        line = self.start()
        pill, words, action = self.look(line)
        self.assertEqual(pill, "2 mods to get")
        self.assertEqual(words, "1.7 GB. Get them now and joining takes one click later.")
        self.assertEqual(action, GET_READY)
        self.assertTrue(line.blocked.isHidden())
        self.get_ready(line)
        self.assertEqual(self.engine.fetched, [(PRIMAL, "100"), (STRUCT, "7")])
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        self.assertEqual(self.look(line), ("Ready to join", "The mods on this PC match Bence’s PC.", ""))
        self.assertIn(("worlds/host-mods", {"worldId": WORLD}), self.server.calls)

    def test_a_newer_version_on_steam_waits_for_the_hosts_restart(self):
        line = self.start()
        self.get_ready(line)
        self.steam[PRIMAL] = "200"                 # Primal Fear updated on Steam while Bence's world runs
        self.recheck()
        self.assertEqual(self.look(line), ("Ready to join",
                                           "Primal Fear stays on Bence’s version until the world restarts.", ""))
        self.assertEqual(self.model.world(WORLD).needed, ())   # nothing offers the update now
        from sharever_connect.views import mods as view
        from sharever_connect.views import mods_ready
        with patch.object(mods_ready, "Dialog", side_effect=AssertionError("no question before Join")):
            self.assertTrue(view.check_before_join(self.ctx, WORLD, "Bence’s Ragnarok", None))
        self.assertEqual(self.engine.fetched, [(PRIMAL, "100"), (STRUCT, "7")])

    def test_after_the_restart_it_updates_and_keeps_the_old_files_then_switches_back_without_a_download(self):
        line = self.start()
        self.get_ready(line)
        self.steam[PRIMAL] = "200"
        self.report(PRIMAL, "200", STRUCT, "7")    # Bence restarted: his world runs the new one now
        self.recheck()
        self.assertEqual(self.look(line)[:2],
                         ("1 mod to get", "1.4 GB. Get them now and joining takes one click later."))
        self.get_ready(line)
        self.assertEqual(self.engine.fetched[-1], (PRIMAL, "200"))
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertEqual([(kept.id, kept.version) for kept in self.engine.workshop.store.entries()], [(PRIMAL, "100")])
        self.assertEqual(self.look(line)[0], "Ready to join")
        self.report(PRIMAL, "100", STRUCT, "7")    # another host still runs the old one
        self.recheck()
        pill, words, action = self.look(line)
        self.assertEqual(pill, "1 mod to get")
        self.assertTrue(words.startswith("No download needed"))
        fetched = list(self.engine.fetched)
        self.get_ready(line)
        self.assertEqual(self.engine.fetched, fetched)      # switched, not downloaded
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")
        self.assertEqual([(kept.id, kept.version) for kept in self.engine.workshop.store.entries()], [(PRIMAL, "200")])
        self.assertEqual(self.look(line)[0], "Ready to join")

    def test_ahead_of_the_host_without_a_kept_copy_the_host_has_to_restart(self):
        self.steam[PRIMAL] = "200"
        line = self.start()
        self.report(PRIMAL, "200", STRUCT, "7")
        self.recheck()
        self.get_ready(line)                       # this PC gets 200 while the report said 200
        self.report(PRIMAL, "100", STRUCT, "7")    # but the running world turns out to be on 100
        self.engine.workshop.store.clear()
        self.recheck()
        pill, words, action = self.look(line)
        self.assertEqual(pill, "Host has to restart")
        self.assertEqual(words, "Primal Fear was updated on Steam after this world started. Joining works again "
                                "after Bence restarts it.")
        self.assertEqual(action, "")
        self.assertEqual(self.model.world(WORLD).needed, ())
        self.assertEqual(line.words.styleSheet(), f"color: {COLORS['warning']};")
        from sharever_connect.views import mods as view
        from sharever_connect.views import mods_ready
        asked = []

        def answer(press):
            def exec_(box):
                asked.append((box.heading.text(), box.detail.text(),
                              {"confirm": box.confirm_button.text(), "cancel": box.cancel_button.text()}))
                getattr(box, press).click()
                return box.result()
            return patch.object(Dialog, "exec", exec_)

        for press in ("close_x", "confirm_button"):
            with answer(press):
                self.assertFalse(view.check_before_join(self.ctx, WORLD, "Bence’s Ragnarok", None))
        self.assertEqual(asked[0], ("The world has to restart first",
                                    "Primal Fear was updated on Steam after Bence’s Ragnarok started, so this PC has "
                                    "a newer version than the server. ARK can’t join until the host restarts the "
                                    "world.",
                                    {"confirm": "Wait", "cancel": "Join anyway"}))
        with answer("cancel_button"):
            self.assertTrue(view.check_before_join(self.ctx, WORLD, "Bence’s Ragnarok", None))

    def test_ark_open_turns_get_mods_ready_off_and_says_why(self):
        line = self.start()
        self.ctx.hosting.ark_client_open = True
        line.refresh()
        self.assertFalse(line.buttons[GET_READY].isEnabled())
        self.assertEqual(line.blocked.text(), ARK_OPEN)
        self.assertFalse(line.blocked.isHidden())
        line.act(GET_READY)
        self.assertIsNone(self.model.job)
        self.assertEqual(self.engine.fetched, [])

    def test_cancel_stops_and_continue_carries_on(self):
        line = self.start()
        self.engine.gate = threading.Event()
        inside = threading.Event()
        self.engine.during = inside.set
        line.buttons[GET_READY].click()
        self.settle(lambda: self.model.job is not None and inside.is_set())
        self.engine.during = None
        pill, words, action = self.look(line)
        self.assertEqual((pill, action), ("Getting mods", CANCEL))
        self.assertTrue(words.startswith("Downloading · 1 of 2 · "), words)
        self.assertFalse(line.meter.isHidden())
        line.buttons[CANCEL].click()
        self.engine.gate.set()
        self.settle(lambda: self.model.job is None)
        self.recheck(details=False)
        self.assertEqual(self.look(line), ("Download stopped", "0 of 2 mods are ready. The rest carries on from here.",
                                           CONTINUE))
        self.engine.gate = None
        self.get_ready(line, CONTINUE)
        self.assertEqual(self.look(line)[0], "Ready to join")

    def test_ark_opening_during_the_download_stops_it_before_files_move(self):
        line = self.start()
        self.engine.during = lambda: setattr(self, "open", True)
        line.buttons[GET_READY].click()
        self.settle(lambda: self.model.job is None and PRIMAL not in [n for n, _ in self.engine.fetched]
                    and self.sync.stopped.get(WORLD) is not None)
        self.open = False
        self.engine.during = None
        self.recheck(details=False)
        pill, words, action = self.look(line)
        self.assertEqual((pill, action), ("Download stopped", CONTINUE))
        self.assertEqual(line.detail.text(), "ARK was opened, so Connect stopped.")
        self.assertFalse((self.engine.folder / PRIMAL).exists())

    def test_a_full_download_drive_offers_another_folder(self):
        self.free["tools"] = GB // 2
        line = self.start()
        pill, words, action = self.look(line)
        self.assertEqual(pill, "Not enough space")
        self.assertEqual(words, "Needs 2.4 GB, and C: has 512 MB free.")
        self.assertEqual(action, CHOOSE)
        chosen = self.root / "Big drive"
        chosen.mkdir()
        with patch.object(ReadyLine, "pick_folder", return_value=str(chosen)), \
                patch.object(mod_sync, "check_folder", wraps=lambda folder, need: _made(folder)):
            line.buttons[CHOOSE].click()
            self.settle(lambda: self.model.tools == chosen / mod_sync.DOWNLOADS)
        self.assertEqual(self.made[-1], chosen / mod_sync.DOWNLOADS)   # Steam's tool moves with it
        note = (self.tools / mod_sync.LOCATION).read_text(encoding="utf-8")
        self.assertIn("Big drive", note)
        self.assertEqual(mod_sync.downloads_folder(self.tools), chosen / mod_sync.DOWNLOADS)
        later = []   # Connect's next start: the chosen folder again, read off the UI thread
        model = ClientModsModel(self.social, self.tools, find_game=lambda: self.game, details=lambda numbers: {},
                                engine=lambda tools, root: (later.append(Path(tools)), self.engine)[1])
        self.addCleanup(model.close)
        self.assertEqual(model.tools, self.tools)
        model.track([(WORLD, "Bence’s Ragnarok")])
        self.settle(lambda: later)
        self.assertEqual(later, [chosen / mod_sync.DOWNLOADS])

    def test_a_full_ark_drive_says_so_and_checks_again(self):
        self.free["ark"] = GB
        line = self.start()
        pill, words, action = self.look(line)
        self.assertEqual((pill, action), ("Not enough space", CHECK))
        self.assertEqual(words, "Needs 2.2 GB, and D: has 1.0 GB free.")
        self.assertEqual(line.detail.text(), "Free up 1.2 GB on D: for ARK’s Mods folder, then check again.")
        self.free["ark"] = 100 * GB
        line.buttons[CHECK].click()
        self.settle(lambda: self.look(line)[0] == "2 mods to get")

    def test_a_world_that_isnt_running(self):
        line = self.start()
        self.get_ready(line)
        self.world["status"] = "stopped"
        self.report(PRIMAL, "100", STRUCT, "7", status="stopped", current=False)
        self.recheck()
        pill, words, action = self.look(line)
        self.assertEqual((pill, action), ("Mods ready", ""))
        self.assertRegex(words, r"^Ready for the mods the world used last\. Checked today \d\d:\d\d, and again when it "
                                r"starts\.$")
        self.assertTrue(line.detail.isHidden())

    def test_a_followed_list_that_is_gone(self):
        self.report(PRIMAL, "100", STRUCT, "7", list_id=LIST, sync="follow")
        line = self.start()
        self.settle(lambda: self.sync.gone.get(WORLD) is True)
        line.refresh()
        self.assertFalse(line.note.isHidden())
        self.assertEqual(line.note.text(), "Followed list: No longer shared. The world keeps its own mods.")

    def test_without_sharever_apps_mods_routes_the_old_line_stays(self):
        plain = SimpleNamespace(parity=True, call=lambda *args, **kwargs: True)
        model = ClientModsModel(plain, self.tools, find_game=lambda: self.game, details=lambda numbers: {},
                                engine=lambda tools, root: self.engine)
        self.addCleanup(model.close)
        self.assertIsNone(model.sync)

    def test_the_worlds_page_uses_the_ready_line(self):
        from sharever_connect.views.mods import ModsLine
        from sharever_connect.views.world_overview import ModsNeeds
        needs = ModsNeeds(self.ctx, WORLD, "Bence’s Ragnarok", lambda: self.world, False)
        self.addCleanup(needs.deleteLater)
        self.assertIsInstance(needs.play, ReadyLine)
        self.assertEqual(needs.play.world(), self.world)
        self.assertIsNone(needs.server, "a friend’s world: only what joining needs")
        self.model.sync = None
        needs = ModsNeeds(self.ctx, WORLD, "Bence’s Ragnarok", lambda: self.world, True)
        self.addCleanup(needs.deleteLater)
        self.assertIsInstance(needs.play, ModsLine)
        self.assertIsNotNone(needs.server)


def _made(folder):
    target = Path(folder) / mod_sync.DOWNLOADS
    target.mkdir(parents=True, exist_ok=True)
    return target


class RoomTests(SyncCase):
    def updated_on_the_host(self, line):
        self.get_ready(line)
        self.steam[PRIMAL] = "200"
        self.report(PRIMAL, "200", STRUCT, "7")
        self.recheck()

    def test_over_the_limit_asks_first_and_not_now_changes_nothing(self):
        line = self.start()
        with patch.object(mod_store, "LIMIT", 10):
            self.updated_on_the_host(line)
            room = self.sync.room(WORLD)
            self.assertEqual(room.titles, ("Primal Fear",))
            self.assertGreater(room.needed, room.limit)
            with patch.object(ReadyLine, "ask_room", return_value=None) as asked:
                line.buttons[GET_READY].click()
            asked.assert_called_once()
            self.app.processEvents()
            self.assertIsNone(self.model.job)
            self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@100")

    def test_the_limit_offered_never_passes_the_most_connect_accepts(self):
        line = self.start()
        with patch.object(mod_store, "LIMIT", 10):
            self.updated_on_the_host(line)
            with patch.object(mod_sync, "projected", return_value=mod_store.MOST * 3):
                room = self.sync.room(WORLD)
        self.assertEqual(room.raise_to, mod_store.MOST)   # set_limit refuses more: Get mods ready would stall

    def test_update_without_keeping(self):
        line = self.start()
        with patch.object(mod_store, "LIMIT", 10):
            self.updated_on_the_host(line)
            with patch.object(ReadyLine, "ask_room", return_value="skip"):
                self.get_ready(line)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")
        self.assertEqual(self.engine.workshop.store.entries(), [])

    def test_raise_the_limit_then_keep(self):
        line = self.start()
        with patch.object(mod_store, "LIMIT", 10):
            self.updated_on_the_host(line)
            with patch.object(ReadyLine, "ask_room", return_value="raise"):
                line.buttons[GET_READY].click()
                self.settle(lambda: self.engine.workshop.store.entries() != [])
            self.assertEqual(self.engine.workshop.store.limit, 10 + 5 * GB)
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")

    def test_a_protected_version_is_kept_and_only_the_rest_is_asked_about(self):
        scan = Scan({PRIMAL: Local(BY_CONNECT, "100", 5), STRUCT: Local(BY_CONNECT, "6", 5)},
                    {(PRIMAL, "90"): 8}, limit=10, protected=frozenset({(PRIMAL, "90"), (PRIMAL, "100")}))
        self.assertEqual(mod_sync.projected(scan.kept, [(PRIMAL, "100", 5)], (), scan.protected), 13,
                         "a protected version is never replaced")
        steps = (Step(PRIMAL, "Primal Fear", 1, NEWER, "100", "200", "200", BY_CONNECT),
                 Step(STRUCT, "Super Structures", 1, NEWER, "6", "7", "7", BY_CONNECT))
        sync = SimpleNamespace(scan=scan, steps=lambda world: steps)
        room = mod_sync.SmartSync.room(sync, WORLD)
        self.assertEqual((room.needed, room.titles, room.kept_anyway),
                         (18, ("Primal Fear", "Super Structures"), ("Primal Fear",)))
        sync.steps = lambda world: steps[:1]
        self.assertIsNone(mod_sync.SmartSync.room(sync, WORLD), "only protected ones: kept anyway, nothing to ask")

    def test_the_store_never_goes_over_its_limit_by_itself(self):
        line = self.start()
        with patch.object(mod_store, "LIMIT", 10):
            self.updated_on_the_host(line)
            self.model.download(WORLD)          # e.g. Join's "Download first": no dialog on the way
            self.settle(lambda: self.model.job is None and self.installed(PRIMAL) == f"{PRIMAL}@200")
        self.assertEqual(self.engine.workshop.store.entries(), [])


class StoreRowTests(SyncCase):
    def test_settings_shows_the_old_files_and_clears_them_only_on_the_players_click(self):
        from PySide6.QtWidgets import QDialog

        from sharever_connect.views import mods_ready
        from sharever_connect.views.mods import ModsSection
        line = self.start()
        self.get_ready(line)
        self.steam[PRIMAL] = "200"
        self.report(PRIMAL, "200", STRUCT, "7")
        self.recheck()
        self.get_ready(line)                        # Primal Fear 100 is kept now
        kept = self.engine.workshop.store.used()
        self.assertGreater(kept, 0)
        section = ModsSection(self.ctx)
        row = section.store
        self.assertIs(section.rows[1], row)
        self.assertTrue(row.isHidden())             # nothing to say before it is read
        section.load()
        self.settle(lambda: row.used is not None)
        self.assertEqual(row.detail.text(), "under 1 MB of 10 GB on this PC. Installed mods don’t count.")
        self.assertFalse(row.isHidden())
        self.assertTrue(row.clear_button.isEnabled())
        self.assertEqual(row.clear_button.focusPolicy(), Qt.FocusPolicy.NoFocus)
        with patch.object(mods_ready, "Dialog") as asked:
            asked.return_value.exec.return_value = QDialog.DialogCode.Rejected
            row.clear_button.click()
        self.assertEqual(asked.call_args.kwargs, {"confirm": "Clear", "destructive": True})
        self.assertEqual(self.engine.workshop.store.used(), kept)   # not cleared without a yes
        with patch.object(mods_ready, "Dialog") as asked:
            asked.return_value.exec.return_value = QDialog.DialogCode.Accepted
            row.clear_button.click()
            self.settle(lambda: row.used == 0)
        self.assertEqual(self.engine.workshop.store.entries(), [])
        self.assertEqual(row.detail.text(), "0 MB of 10 GB on this PC. Installed mods don’t count.")
        self.assertFalse(row.clear_button.isEnabled())
        self.assertEqual(self.installed(PRIMAL), f"{PRIMAL}@200")   # the installed mods stay as they are

    def test_it_waits_for_ark_s_folder_and_never_clears_during_a_download(self):
        from sharever_connect.views import mods_ready
        from sharever_connect.views.mods import ModsSection
        section = ModsSection(self.ctx)
        section.load()                              # Settings opened before ARK's folder was looked for
        self.assertTrue(section.store.isHidden())
        self.start()
        self.settle(lambda: section.store.used is not None)
        self.assertEqual(section.store.detail.text(), "0 MB of 10 GB on this PC. Installed mods don’t count.")
        section.store.used = 5
        self.model.queue.append((WORLD, (PRIMAL,), "game"))
        with patch.object(mods_ready, "Dialog", side_effect=AssertionError("no question while a download runs")):
            section.store.clear_button.setEnabled(True)
            section.store.clear_button.click()
        self.model.queue.clear()
        self.assertEqual(section.store.detail.text(), "Wait until the mod download finishes, then clear.")


class StoreDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def dialog(self):
        box = StoreRoom(None, Room(int(11.9 * GB), 10 * GB, ("Primal Fear", "Super Structures"), 15 * GB, "D:",
                                   212 * GB))
        self.addCleanup(box.deleteLater)
        return box

    def test_update_without_keeping_says_what_stays(self):
        box = StoreRoom(None, Room(int(11.9 * GB), 10 * GB, ("Primal Fear", "Super Structures"), 15 * GB, "D:",
                                   212 * GB, ("Primal Fear",)))
        self.addCleanup(box.deleteLater)
        self.assertEqual([row.title.text() for row in box.rows],
                         ["Raise the limit on this PC", "Update without keeping old files", "Not now"])
        self.assertEqual(box.rows[1].line.text(), "No roll back for Super Structures. The files a world last ran "
                                                  "well with stay: Primal Fear.")

    def test_the_tip_says_what_the_store_does(self):
        from sharever_connect.views import mods_ready
        self.assertNotIn("oldest go first", mods_ready.STORE_TIP)
        self.assertIn("asks first", mods_ready.STORE_TIP)

    def test_three_equal_rows_and_no_default(self):
        box = self.dialog()
        self.assertEqual(box.heading.text(), "The old mod files need more room")
        self.assertEqual(box.detail.text(), "Updating Primal Fear and Super Structures and keeping their old files "
                                            "needs 11.9 GB. The limit on this PC is 10 GB. Nothing has been changed.")
        rows = [(row.title.text(), row.line.text()) for row in box.rows]
        self.assertEqual(rows, [("Raise the limit on this PC", "To 15 GB. D: has 212 GB free."),
                                ("Update without keeping old files",
                                 "No roll back for Primal Fear and Super Structures."),
                                ("Not now", "Nothing updates. The mods on this PC stay as they are.")])
        self.assertEqual(len({type(row) for row in box.rows}), 1)
        visible = [button for button in box.findChildren(QPushButton) if button.isVisibleTo(box)]
        self.assertEqual([button.toolTip() for button in visible], ["Close"])   # only the ×: no default button
        self.assertFalse(any(button.isDefault() for button in box.findChildren(QPushButton)))
        self.assertTrue(all(row.focusPolicy() == Qt.FocusPolicy.NoFocus for row in box.rows))
        box.fit()   # as tall as its content: each row as tall as its words, nothing in between
        self.assertEqual(box.width(), box.MAX_WIDTH)
        heights = {row.heightForWidth(row.width() or box.MAX_WIDTH - 44) for row in box.rows}
        self.assertLess(max(heights), 100)
        self.assertLess(box.height(), 470)

    def test_each_row_answers_and_closing_is_not_now(self):
        for index, expected in enumerate(("raise", "skip", None)):
            box = self.dialog()
            box.rows[index].click()
            self.assertEqual(box.choice, expected)
            self.assertEqual(box.result(), Dialog.DialogCode.Accepted)
        box = self.dialog()
        box.close_x.click()
        self.assertIsNone(box.choice)


class WordsTests(unittest.TestCase):
    def test_who_restarts(self):
        steps = (Step(PRIMAL, "Primal Fear", 1, RESTART), Step(STRUCT, "Super Structures", 1, RESTART))
        ready = Readiness("restart", steps=steps, running=True, total=2)
        self.assertEqual(card_words(ready, {"hostName": "Laptop"})[2],
                         "Primal Fear and Super Structures were updated on Steam after this world started. Joining "
                         "works again after the host restarts it.")
        self.assertTrue(card_words(ready, {"hostIsThisDevice": True})[2].endswith("after you restart it."))

    def test_held_on_this_pcs_own_server(self):
        ready = Readiness("held", steps=(Step(PRIMAL, "Primal Fear", 1, HELD),), running=True, total=1)
        self.assertEqual(card_words(ready, {"hostIsThisDevice": True})[2],
                         "Primal Fear stays on the server’s version until the world restarts.")


if __name__ == "__main__":
    unittest.main()
