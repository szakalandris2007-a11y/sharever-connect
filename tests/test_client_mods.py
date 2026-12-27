"""Mods for friends' worlds: reading what a world needs, the Mods folder, downloads and the UI around them."""

import io
import json
import tempfile
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import client_mods, client_mods_qt
from sharever_connect.client_mods import (
    ARK_OPEN, BY_CONNECT, BY_GAME, BY_OTHER, BY_STEAM, MISSING, READY, UPDATE, ClientMods, ModInfo, ModState, fetch_details,
    folder_size, mod_ids, parse_details, steam_subscribed,
)
from sharever_connect.client_mods_qt import (ClientModsModel, Job, WorldMods, count_text, size_text, speed_text,
                                             time_text)
from sharever_connect.components import apply_theme
from sharever_connect.preparation_io import PrepareCancelled, PrepareError

WORLD = "3f2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"
OTHER = "9e8d7c6b-5a49-4382-9716-05f4e3d2c1b0"
S_PLUS, SPYGLASS, REUSABLE = "731604991", "1404697612", "693416678"


def details_doc(*items):
    return {"response": {"result": 1, "resultcount": len(items), "publishedfiledetails": list(items)}}


def item(number, title="Mod", size=1000, version="123", app="346110", result=1):
    return {"publishedfileid": number, "result": result, "title": title, "file_size": str(size),
            "hcontent_file": version, "time_updated": 1700000000, "consumer_app_id": app}


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def make_game(root):
    """A fake Steam library with ARK in it: <root>/steamapps/common/ARK."""
    game = Path(root) / "steamapps" / "common" / "ARK"
    (game / "ShooterGame" / "Content" / "Mods").mkdir(parents=True)
    (game / "ShooterGame" / "Saved").mkdir(parents=True)
    return game


def put_mod(game, number, size=10):
    folder = game / "ShooterGame" / "Content" / "Mods" / number
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "a.uasset").write_bytes(b"x" * size)
    (folder.parent / (number + ".mod")).write_bytes(b"m")


def subscribe(game, *numbers):
    workshop = game.parent.parent / "workshop"
    workshop.mkdir(parents=True, exist_ok=True)
    body = "".join(f'\t\t"{n}"\n\t\t{{\n\t\t\t"manifest"\t\t"1"\n\t\t}}\n' for n in numbers)
    (workshop / "appworkshop_346110.acf").write_text(
        f'"AppWorkshop"\n{{\n\t"appid"\t\t"346110"\n\t"WorkshopItemsInstalled"\n\t{{\n{body}\t}}\n}}\n', encoding="utf-8")


def receipt(game, number, version):
    state = game / "ShooterGame" / "Saved" / client_mods.STATE_FOLDER
    state.mkdir(parents=True, exist_ok=True)
    (state / f"mod-{number}.json").write_text(json.dumps({"id": number, "version": version, "sha": "0" * 64,
                                                          "job": "mod-txn-" + "0" * 32}), encoding="utf-8")


class ParsingTests(unittest.TestCase):
    def test_mod_ids_keeps_enabled_valid_ids_once(self):
        values = [{"id": S_PLUS, "enabled": True}, {"id": SPYGLASS, "enabled": False}, S_PLUS, 693416678,
                  "../1", {"id": "12"}, None, True]
        self.assertEqual(mod_ids(values), (S_PLUS, REUSABLE))

    def test_parse_details_reads_public_ark_mods_only(self):
        doc = details_doc(item(S_PLUS, "Structures Plus (S+)", 60998180, "2062549808985904415"),
                          item(SPYGLASS, app="440"), item(REUSABLE, result=9),
                          item("889745138", "Bad\x00name\n", version="../"))
        found = parse_details(doc)
        self.assertEqual(found[S_PLUS], ModInfo(S_PLUS, "Structures Plus (S+)", 60998180, "2062549808985904415",
                                                1700000000))
        self.assertNotIn(SPYGLASS, found)
        self.assertNotIn(REUSABLE, found)
        self.assertEqual(found["889745138"].title, "Bad name")
        self.assertIsNone(found["889745138"].version)
        self.assertEqual(parse_details({"response": "nope"}), {})
        self.assertEqual(parse_details([]), {})

    def test_fetch_details_posts_the_ids_to_steam(self):
        seen = {}

        def opener(request, timeout):
            seen["url"], seen["body"], seen["timeout"] = request.full_url, request.data, timeout
            return Reply(json.dumps(details_doc(item(S_PLUS))).encode())

        found = fetch_details([S_PLUS, "bad", S_PLUS], opener=opener)
        self.assertEqual(list(found), [S_PLUS])
        self.assertEqual(seen["url"], client_mods.DETAILS_URL)
        self.assertEqual(urllib.parse.parse_qs(seen["body"].decode()),
                         {"itemcount": ["1"], "publishedfileids[0]": [S_PLUS]})

    def test_fetch_details_gives_nothing_when_steam_fails(self):
        def broken(request, timeout):
            raise OSError("offline")

        self.assertEqual(fetch_details([S_PLUS], opener=broken), {})
        self.assertEqual(fetch_details([S_PLUS], opener=lambda r, timeout: Reply(b"not json")), {})
        huge = Reply(b" " * (client_mods.DETAILS_LIMIT + 1))
        self.assertEqual(fetch_details([S_PLUS], opener=lambda r, timeout: huge), {})
        self.assertEqual(fetch_details([], opener=broken), {})


class FolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.game = make_game(self.root / "lib")
        self.mods = ClientMods(self.root / "tools", self.game, ark_open=lambda: False)

    def tearDown(self):
        self.temp.cleanup()

    def test_states_say_who_installed_each_mod(self):
        put_mod(self.game, S_PLUS)
        put_mod(self.game, SPYGLASS)
        put_mod(self.game, "889745138")
        subscribe(self.game, S_PLUS)
        receipt(self.game, SPYGLASS, "5")
        details = {S_PLUS: ModInfo(S_PLUS, "S+", 100, "9"), SPYGLASS: ModInfo(SPYGLASS, "Spyglass", 10, "5"),
                   REUSABLE: ModInfo(REUSABLE, "Reusable", 5, "1")}
        states = self.mods.states([S_PLUS, SPYGLASS, "889745138", REUSABLE], details)
        self.assertEqual([(s.id, s.state, s.source) for s in states], [
            (S_PLUS, READY, BY_STEAM),            # Steam keeps it up to date itself
            (SPYGLASS, READY, BY_CONNECT),
            ("889745138", READY, BY_OTHER),
            (REUSABLE, MISSING, None)])
        self.assertEqual(states[3].size, 5)
        self.assertEqual(steam_subscribed(self.game), frozenset({S_PLUS}))

    def test_a_newer_version_on_steam_means_update(self):
        put_mod(self.game, SPYGLASS)
        receipt(self.game, SPYGLASS, "5")
        states = self.mods.states([SPYGLASS], {SPYGLASS: ModInfo(SPYGLASS, "Spyglass", 10, "6")})
        self.assertEqual(states[0].state, UPDATE)
        # Without word from Steam the mod counts as ready: Connect can't tell.
        self.assertEqual(self.mods.states([SPYGLASS], {})[0].state, READY)

    def test_a_folder_without_its_mod_file_is_missing(self):
        (self.game / "ShooterGame" / "Content" / "Mods" / S_PLUS).mkdir()
        self.assertEqual(self.mods.states([S_PLUS], {})[0].state, MISSING)

    def test_installed_lists_mods_with_their_size(self):
        put_mod(self.game, S_PLUS, size=300)
        subscribe(self.game, S_PLUS)
        (self.game / "ShooterGame" / "Content" / "Mods" / "TheCenter").mkdir()   # a DLC map, not a mod
        self.assertEqual(self.mods.installed(), [(S_PLUS, 300, BY_STEAM)])

    def test_primitive_plus_comes_with_ark(self):
        put_mod(self.game, "111111111", size=4)
        self.assertEqual(self.mods.installed(), [("111111111", 4, BY_GAME)])
        state = self.mods.states(["111111111"], {})[0]
        self.assertEqual((state.state, state.source, state.title), (READY, BY_GAME, "Primitive+"))

    def test_folder_size_counts_every_file(self):
        put_mod(self.game, S_PLUS, size=7)
        self.assertEqual(folder_size(self.game / "ShooterGame" / "Content" / "Mods"), 8)
        self.assertEqual(folder_size(self.root / "missing"), 0)

    def test_files_are_staged_next_to_the_game(self):
        workshop = self.mods.workshop
        self.assertEqual(workshop.content, self.game / "ShooterGame" / "Content" / "Mods")
        self.assertEqual(workshop.state, self.game / "ShooterGame" / "Saved" / ".sharever-mods")
        self.assertEqual(workshop.downloads, self.root / "tools" / "steamcmd" / "steamapps" / "workshop")


class InstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.game = make_game(self.root / "lib")
        self.open = False
        self.mods = ClientMods(self.root / "tools", self.game, ark_open=lambda: self.open)

    def tearDown(self):
        self.temp.cleanup()

    def test_nothing_is_written_while_ark_is_open(self):
        self.open = True
        with patch.object(self.mods.workshop, "acquire") as acquire:
            with self.assertRaises(PrepareError) as caught:
                self.mods.install(REUSABLE, threading.Event(), lambda step: None)
        self.assertEqual(str(caught.exception), ARK_OPEN)
        acquire.assert_not_called()

    def test_opening_ark_during_the_download_stops_before_the_move(self):
        calls = []

        def acquire(number, cancel, report):
            self.mods.workshop.on_activity()     # Steam is downloading
            self.open = True
            self.mods.workshop.on_activity()     # ARK opened meanwhile
            calls.append(number)

        with patch.object(self.mods.workshop, "acquire", side_effect=acquire):
            with self.assertRaises(PrepareError) as caught:
                self.mods.install(REUSABLE, threading.Event(), lambda step: None)
        self.assertEqual(str(caught.exception), ARK_OPEN)
        self.assertEqual(calls, [])
        with self.assertRaises(PrepareError):
            self.mods.workshop._publish(REUSABLE, "1", self.root, threading.Event())

    def test_a_first_failure_is_tried_once_more(self):
        results = [PrepareError("Steam couldn’t download mod"), {"id": REUSABLE, "version": "1"}]

        def acquire(number, cancel, report):
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        with patch.object(self.mods.workshop, "acquire", side_effect=acquire) as mocked:
            self.assertEqual(self.mods.install(REUSABLE, threading.Event(), lambda step: None)["version"], "1")
        self.assertEqual(mocked.call_count, 2)

    def test_cancel_is_not_retried_and_the_cache_is_kept(self):
        # build26 hotfix: a cancelled download keeps Steam's cache, so the next try continues where it stopped
        # (it was deleted before: a Cancel at "99%" threw a finished 3 GB download away).
        cache = self.mods.workshop.downloads / "content" / "346110" / REUSABLE
        cache.mkdir(parents=True)
        (cache / "big.z").write_bytes(b"z")
        with patch.object(self.mods.workshop, "acquire", side_effect=PrepareCancelled("stopped")) as mocked:
            with self.assertRaises(PrepareCancelled):
                self.mods.install(REUSABLE, threading.Event(), lambda step: None)
        self.assertEqual(mocked.call_count, 1)
        self.assertTrue((cache / "big.z").is_file())

    def test_progress_is_called_while_steam_downloads(self):
        ticks = []

        def acquire(number, cancel, report):
            self.mods.workshop.on_activity()
            return {"id": number, "version": "1"}

        with patch.object(self.mods.workshop, "acquire", side_effect=acquire):
            self.mods.install(REUSABLE, threading.Event(), lambda step: None, lambda: ticks.append(1))
        self.assertEqual(ticks, [1])
        self.assertIsNone(self.mods.workshop.on_activity)


class WordsTests(unittest.TestCase):
    def test_sizes_and_times(self):
        self.assertEqual(size_text(1288490189), "1.2 GB")
        self.assertEqual(size_text(60998180), "58 MB")
        self.assertEqual(size_text(1000), "under 1 MB")
        self.assertEqual(size_text(None), "")
        self.assertEqual(time_text(1288490189), "about 1–4 min")
        self.assertEqual(time_text(1000), "about under a minute")
        self.assertEqual(count_text(1), "1 mod")
        self.assertEqual(count_text(3), "3 mods")

    def test_status_lines(self):
        ready = WorldMods((ModState(S_PLUS, "S+", 10, READY, BY_STEAM),))
        self.assertEqual(ready.status(), "Mods ready to play ✓")
        self.assertTrue(ready.ready)
        gb = 1024**3
        needed = WorldMods((ModState(S_PLUS, "S+", gb, MISSING), ModState(SPYGLASS, "Spy", gb // 5, MISSING),
                            ModState(REUSABLE, "R", gb // 5, UPDATE), ModState("889745138", "T", 1, READY)))
        self.assertEqual(needed.status(), "2 mods missing · 1 mod to update · 1.4 GB")
        self.assertEqual(needed.offer("TesztiMeszti"),
                         "TesztiMeszti uses 2 mods you don’t have and 1 mod with an update (1.4 GB, about 1–5 min). "
                         "Get them ready now? Then ARK doesn’t have to download them when you join, which can take a long "
                         "time or fail.")
        unknown = WorldMods((ModState(S_PLUS, "", None, MISSING),))
        self.assertEqual(unknown.status(), "1 mod missing")
        self.assertEqual(unknown.offer("W"), "W uses 1 mod you don’t have. Get them ready now? Then ARK doesn’t have to "
                                             "download them when you join, which can take a long time or fail.")

    def test_progress_line(self):
        job = Job(WORLD, (S_PLUS, SPYGLASS), index=1, done=25, total=100, finished=25)
        busy = WorldMods((ModState(S_PLUS, "", 25, READY), ModState(SPYGLASS, "", 75, MISSING)), job)
        self.assertEqual(busy.status(), "Downloading · 2 of 2 · 50 of 100 B · Estimating…")
        job.total = None
        self.assertEqual(busy.status(), "Downloading · 2 of 2")

    def test_progress_never_goes_back_and_shows_the_speed(self):
        mb = 1024**2
        job = Job(WORLD, (S_PLUS, SPYGLASS), total=100 * mb)
        busy = WorldMods((ModState(S_PLUS, "", 50 * mb, MISSING), ModState(SPYGLASS, "", 50 * mb, MISSING)), job)
        job.next_mod(0, "Plus")
        job.advance(20 * mb, 50 * mb, now=0.0)
        job.advance(50 * mb, 50 * mb, now=5.0)
        self.assertEqual(busy.status(), "Downloading · 1 of 2 · 50 of 100 MB · 6.0 MB/s · Estimating…")
        job.advance(49 * mb, 50 * mb, now=6.0)   # Steam's folder shrank while it unpacked
        self.assertEqual(job.fraction, 0.5)
        job.complete(50 * mb)
        job.next_mod(1, "Spyglass")
        self.assertEqual(job.fraction, 0.5)
        job.advance(10 * mb, 50 * mb, now=7.0)
        self.assertEqual(int(job.fraction * 100), 60)
        self.assertEqual(speed_text(None), "")
        self.assertEqual(speed_text(300 * 1024), "300 KB/s")


class FakeSocial:
    parity = True

    def __init__(self, replies):
        self.replies = replies
        self.calls = []

    def call(self, path, body, callback, action="do that"):
        self.calls.append((path, body))
        reply = self.replies.get(body["worldId"])
        if isinstance(reply, str):
            callback(None, reply, "server_error")
        else:
            callback(reply, None, None)
        return True


class FakeEngine:
    def __init__(self, present=()):
        self.present = set(present)
        self.installs = []
        self.fail = None
        self.gate = None
        self.folder = Path("C:/Games/ARK/ShooterGame/Content/Mods")

    def states(self, numbers, details):
        return [ModState(n, (details.get(n) or ModInfo(n)).title, (details.get(n) or ModInfo(n)).size,
                         READY if n in self.present else MISSING, BY_CONNECT if n in self.present else None)
                for n in numbers]

    def downloaded_bytes(self):
        return 0

    def install(self, number, cancel, report, progress=None):
        if self.gate is not None:
            self.gate.wait(5)
        if cancel.is_set():
            raise PrepareCancelled("stopped")
        if self.fail:
            raise PrepareError(self.fail)
        if progress is not None:
            progress()
        self.installs.append(number)
        self.present.add(number)

    def installed(self):
        return [(n, 100, BY_CONNECT) for n in sorted(self.present)]


class QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def settle(self, until, timeout=5):
        deadline = time.monotonic() + timeout
        while not until() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.app.processEvents()
        self.assertTrue(until(), "the mods work did not finish")


class ModelTests(QtCase):
    def make(self, replies=None, present=(), details=None, game=Path("C:/Games/ARK")):
        self.clock = [1000.0]
        self.social = FakeSocial(replies if replies is not None else {WORLD: {"mods": [
            {"id": S_PLUS, "label": "", "enabled": True}, {"id": SPYGLASS, "label": "", "enabled": True}]}})
        self.engine = FakeEngine(present)
        self.fetched = []
        info = details if details is not None else {S_PLUS: ModInfo(S_PLUS, "S+", 600, "1"),
                                                    SPYGLASS: ModInfo(SPYGLASS, "Spyglass", 400, "2")}

        def fetch(numbers):
            self.fetched.append(tuple(numbers))
            return info

        model = ClientModsModel(self.social, "C:/tools", find_game=lambda: game, details=fetch,
                                now=lambda: self.clock[0], engine=lambda tools, root: self.engine)
        self.addCleanup(model.close)
        return model

    def test_reads_a_worlds_mods_and_checks_the_folder(self):
        model = self.make(present=(S_PLUS,))
        model.track([(WORLD, "TesztiMeszti")])
        self.settle(lambda: model.world(WORLD) is not None)
        self.assertEqual(self.social.calls, [("worlds/get", {"worldId": WORLD})])
        mods = model.world(WORLD)
        self.assertEqual([(s.id, s.state) for s in mods.states], [(S_PLUS, READY), (SPYGLASS, MISSING)])
        self.assertEqual(mods.size, 400)
        self.assertTrue(model.should_offer(WORLD))
        self.assertEqual(self.fetched, [tuple(sorted((S_PLUS, SPYGLASS)))])

    def test_asks_sharever_again_only_after_five_minutes(self):
        model = self.make()
        model.track([(WORLD, "W")])
        model.track([(WORLD, "W")])
        self.assertEqual(len(self.social.calls), 1)
        self.clock[0] += 301
        model.track([(WORLD, "W")])
        self.assertEqual(len(self.social.calls), 2)

    def test_a_world_with_a_known_stamp_is_polled_every_ten_minutes_not_every_minute(self):
        """worlds/list's stamp (revision, modsCount, updatedAt) asks at once when it changes: the timed read
        is only a safety net then (22 Dec review: every world every minute)."""
        model = self.make()
        stamp = (4, 2, "2026-12-22T10:00:00Z")
        model.track([(WORLD, "W", stamp), (OTHER, "O")])
        self.assertEqual(len(self.social.calls), 2)
        self.clock[0] += client_mods_qt.REFRESH + 1
        model.track([(WORLD, "W", stamp), (OTHER, "O")])
        self.assertEqual([body["worldId"] for _path, body in self.social.calls[2:]], [OTHER],
                         "without a stamp: still every minute")
        self.clock[0] += client_mods_qt.STAMPED_REFRESH
        model.track([(WORLD, "W", stamp)])
        self.assertEqual(self.social.calls[-1][1]["worldId"], WORLD, "with one: every ten minutes")
        calls = len(self.social.calls)
        model.track([(WORLD, "W", (5, 3, "2026-12-22T10:05:00Z"))])
        self.assertEqual(len(self.social.calls), calls + 1, "a changed stamp asks at once")

    def test_a_heartbeat_only_change_asks_nothing(self):
        """updatedAt, status and the host's state move on every heartbeat: none of it is a reason to read the
        world's mods again. A new revision, linked list revision or crew is."""
        row = {"worldId": WORLD, "revision": 4, "modsCount": 2, "crewId": None, "status": "stopped",
               "updatedAt": "2026-12-22T10:00:00Z"}
        model = self.make()
        model.track([(WORLD, "W", client_mods_qt.world_stamp(row))])
        calls = len(self.social.calls)
        for beat in range(5):
            moved = dict(row, updatedAt=f"2026-12-22T10:0{beat + 1}:00Z", status="online" if beat % 2 else "stopped")
            self.clock[0] += 60
            model.track([(WORLD, "W", client_mods_qt.world_stamp(moved))])
        self.assertEqual(len(self.social.calls), calls, "heartbeats: no worlds/get")
        for change in ({"revision": 5}, {"modlistRevision": 3}, {"modlistSync": "pinned"}, {"crewId": "c1"}):
            with self.subTest(change=change):
                row = dict(row, **change)
                model.track([(WORLD, "W", client_mods_qt.world_stamp(row))])
                self.assertEqual(len(self.social.calls), calls + 1, change)
                calls += 1

    def test_nothing_is_asked_without_the_website_calls(self):
        model = self.make()
        self.social.parity = False
        model.track([(WORLD, "W")])
        self.assertEqual(self.social.calls, [])

    def test_a_world_without_mods_or_a_failed_read_shows_nothing(self):
        model = self.make(replies={WORLD: {"mods": []}, OTHER: "Couldn’t read the world’s mods."})
        model.track([(WORLD, "W"), (OTHER, "O")])
        self.app.processEvents()
        self.assertIsNone(model.world(WORLD))
        self.assertIsNone(model.world(OTHER))

    def test_later_hides_the_offer_for_this_session(self):
        model = self.make()
        model.track([(WORLD, "W")])
        self.settle(lambda: model.world(WORLD) is not None)
        model.later(WORLD)
        self.assertFalse(model.should_offer(WORLD))
        self.assertTrue(model.world(WORLD).needed)

    def test_download_installs_what_is_missing(self):
        model = self.make(present=(S_PLUS,))
        model.track([(WORLD, "W")])
        self.settle(lambda: model.world(WORLD) is not None)
        self.assertTrue(model.download(WORLD))
        self.assertIsNotNone(model.world(WORLD).job)
        self.settle(lambda: model.job is None and model.world(WORLD).ready)
        self.assertEqual(self.engine.installs, [SPYGLASS])
        self.assertEqual(model.world(WORLD).status(), "Mods ready to play ✓")
        self.assertFalse(model.download(WORLD))   # nothing left to do

    def test_ark_opening_stops_the_download_with_a_plain_message(self):
        model = self.make()
        model.track([(WORLD, "TesztiMeszti")])
        self.settle(lambda: model.world(WORLD) is not None)
        self.engine.fail = ARK_OPEN
        model.download(WORLD)
        self.settle(lambda: model.job is None and model.world(WORLD).error)
        self.assertEqual(model.world(WORLD).error,
                         "ARK was opened, so Connect stopped adding mods. Close ARK, then press Get mods ready again.")
        self.assertFalse(model.should_offer(WORLD))

    def test_other_problems_name_the_world(self):
        model = self.make()
        model.track([(WORLD, "TesztiMeszti")])
        self.settle(lambda: model.world(WORLD) is not None)
        self.engine.fail = "Steam couldn’t download mod 1404697612. Check that it’s still public on the Steam " \
                           "Workshop, then try again."
        model.download(WORLD)
        self.settle(lambda: model.job is None and model.world(WORLD).error)
        self.assertTrue(model.world(WORLD).error.startswith("Not all mods for TesztiMeszti downloaded. Steam couldn’t"))

    def test_cancel_stops_and_a_second_world_waits_its_turn(self):
        model = self.make(replies={WORLD: {"mods": [{"id": S_PLUS, "enabled": True}]},
                                   OTHER: {"mods": [{"id": SPYGLASS, "enabled": True}]}})
        model.track([(WORLD, "W"), (OTHER, "O")])
        self.settle(lambda: model.world(WORLD) is not None and model.world(OTHER) is not None)
        self.engine.gate = threading.Event()
        model.download(WORLD)
        model.download(OTHER)
        self.assertTrue(model.queued(OTHER))
        self.assertFalse(model.should_offer(OTHER))
        model.cancel()
        self.assertFalse(model.queued(OTHER))
        self.engine.gate.set()
        self.settle(lambda: model.job is None)
        self.assertEqual(self.engine.installs, [])
        self.assertEqual(model.world(WORLD).error, "")

    def test_no_ark_means_no_mod_lines(self):
        model = self.make(game=None)
        model.track([(WORLD, "W")])
        self.settle(lambda: model.looked)
        self.app.processEvents()
        self.assertIsNone(model.world(WORLD))
        self.assertIsNone(model.folder())

    def test_settings_inventory_and_used_by(self):
        model = self.make(present=(S_PLUS,))
        model.track([(WORLD, "TesztiMeszti")])
        self.settle(lambda: model.world(WORLD) is not None)
        model.read_inventory()
        self.settle(lambda: model.inventory is not None)
        self.assertEqual(model.inventory, [(S_PLUS, 100, BY_CONNECT)])
        self.assertEqual(model.used_by(S_PLUS), ["TesztiMeszti"])
        self.assertEqual(model.title(S_PLUS), "S+")


class ViewTests(QtCase):
    def setUp(self):
        self.social = FakeSocial({WORLD: {"mods": [{"id": S_PLUS, "enabled": True}, {"id": SPYGLASS, "enabled": True}]}})
        self.engine = FakeEngine((S_PLUS,))
        self.model = ClientModsModel(self.social, "C:/tools", find_game=lambda: Path("C:/Games/ARK"),
                                     details=lambda numbers: {S_PLUS: ModInfo(S_PLUS, "S+", 600, "1"),
                                                              SPYGLASS: ModInfo(SPYGLASS, "Spyglass", 400, "2")},
                                     engine=lambda tools, root: self.engine)
        self.addCleanup(self.model.close)
        self.ctx = SimpleNamespace(client_mods=self.model, window=None)

    def test_line_offers_then_shows_ready(self):
        from PySide6.QtWidgets import QWidget
        from sharever_connect.views.mods import ModsLine
        line = ModsLine(self.ctx, WORLD, "TesztiMeszti")
        self.assertFalse(line.isVisible())   # never a window of its own before a layout takes it (no flash)
        holder = QWidget()
        line.setParent(holder)
        self.model.changed.connect(line.refresh)
        self.assertTrue(line.isHidden())
        self.model.track([(WORLD, "TesztiMeszti")])
        self.settle(lambda: self.model.world(WORLD) is not None)
        line.refresh()
        self.assertFalse(line.isHidden())
        self.assertEqual(line.status.text(), "1 mod missing · under 1 MB")
        self.assertTrue(line.offer.text().startswith("TesztiMeszti uses 1 mod you don’t have"))
        self.assertFalse(line.download.isHidden())
        self.assertFalse(line.later.isHidden())
        line.later.click()
        self.assertTrue(line.offer.isHidden())
        self.assertFalse(line.download.isHidden())   # still there before Join
        line.download.click()
        self.settle(lambda: self.model.job is None and self.model.world(WORLD).ready)
        line.refresh()
        self.assertEqual(line.status.text(), "Mods ready to play ✓")
        self.assertTrue(line.download.isHidden())
        self.assertTrue(line.tip.isHidden())
        self.assertIn("Spyglass: on this PC", line.status.toolTip())

    def test_a_mod_that_arrived_since_the_offer_is_only_checked(self):
        """0.4.8: Download ran Steam again for a mod a Start (or ARK) had put in place meanwhile."""
        self.model.track([(WORLD, "TesztiMeszti")])
        self.settle(lambda: self.model.world(WORLD) is not None)
        self.assertTrue(self.model.world(WORLD).needed)
        self.engine.present.add(SPYGLASS)          # ARK downloaded it itself when joining
        self.model.download(WORLD)
        self.settle(lambda: self.model.job is None and self.model.world(WORLD).ready)
        self.assertEqual(self.engine.installs, [])

    def test_join_asks_first_when_mods_are_missing(self):
        from sharever_connect.views import mods as view
        from sharever_connect.views import mods_ready
        self.model.track([(WORLD, "TesztiMeszti")])
        self.settle(lambda: self.model.world(WORLD) is not None)
        texts = []

        def ask(_parent, title, detail, first, _kind, _count):
            texts.append((title, detail, first))
            return "first"

        with patch.object(mods_ready, "ask_to_join", ask):
            self.assertFalse(view.check_before_join(self.ctx, WORLD, "TesztiMeszti", None))
            self.assertEqual(texts[0][0], "TesztiMeszti needs 1 mod (under 1 MB) you don’t have yet")
            self.assertEqual(texts[0][2], "Download first")
            self.settle(lambda: self.model.job is None and self.model.world(WORLD).ready)
            self.assertTrue(view.check_before_join(self.ctx, WORLD, "TesztiMeszti", None))
            self.assertEqual(len(texts), 1)   # ready: no question
        self.assertTrue(view.check_before_join(SimpleNamespace(), WORLD, "W", None))

    def test_join_anyway_goes_ahead_and_closing_the_question_does_nothing(self):
        from sharever_connect.views import mods as view
        from sharever_connect.views import mods_ready
        self.model.track([(WORLD, "W")])
        self.settle(lambda: self.model.world(WORLD) is not None)

        for answer in ("join", ""):
            with patch.object(mods_ready, "ask_to_join", lambda *_: answer):
                self.assertEqual(view.check_before_join(self.ctx, WORLD, "W", None), answer == "join")
            self.assertIsNone(self.model.job)

    def test_settings_section_lists_mods(self):
        from sharever_connect.views.mods import ModsSection
        self.model.track([(WORLD, "TesztiMeszti")])
        self.settle(lambda: self.model.world(WORLD) is not None)
        section = ModsSection(self.ctx)
        section.load()
        self.settle(lambda: self.model.inventory is not None)
        self.assertEqual(section.summary.detail.text(), "1 mod · under 1 MB on disk")
        rows = [section.list_layout.itemAt(i).widget() for i in range(section.list_layout.count())]
        self.assertEqual([(r.title.text(), r.detail.text()) for r in rows],
                         [("S+", "under 1 MB · Added by Connect · Used by TesztiMeszti")])
        self.assertTrue(section.open_button.isEnabled())

    def test_settings_names_every_mod_once_and_labels_primitive_plus(self):
        from sharever_connect.views.mods import ModsSection
        engine = FakeEngine()
        engine.installed = lambda: [("111111111", 2 * 1024**3, BY_GAME), (SPYGLASS, 7 * 1024**2, BY_STEAM)]
        asked = []

        def fetch(numbers):
            asked.append(tuple(numbers))
            return {SPYGLASS: ModInfo(SPYGLASS, "Awesome SpyGlass!", 3418407, "5")}

        model = ClientModsModel(self.social, "C:/tools", find_game=lambda: Path("C:/Games/ARK"), details=fetch,
                                engine=lambda tools, root: engine)
        self.addCleanup(model.close)
        section = ModsSection(SimpleNamespace(client_mods=model))
        section.load()
        self.settle(lambda: model.inventory is not None)
        rows = [section.list_layout.itemAt(i).widget() for i in range(section.list_layout.count())]
        self.assertEqual([(r.title.text(), r.detail.text()) for r in rows], [
            ("Primitive+ · comes with ARK", "2.0 GB"),
            ("Awesome SpyGlass!", "7 MB · From your Steam subscriptions · Not used by your worlds")])
        self.assertEqual(asked, [(SPYGLASS,)])   # the built-in mod isn't looked up on Steam
        model.inventory = None
        section.load()
        self.settle(lambda: model.inventory is not None)
        self.assertEqual(asked, [(SPYGLASS,)])   # names are cached

    def test_settings_without_ark(self):
        from sharever_connect.views.mods import NO_ARK, ModsSection
        model = ClientModsModel(self.social, "C:/tools", find_game=lambda: None, details=lambda numbers: {})
        self.addCleanup(model.close)
        section = ModsSection(SimpleNamespace(client_mods=model))
        section.load()
        self.settle(lambda: model.inventory is not None)
        self.assertEqual(section.summary.detail.text(), NO_ARK)
        self.assertFalse(section.open_button.isEnabled())


if __name__ == "__main__":
    unittest.main()


class ServerModsTests(unittest.TestCase):
    """Get ready now: the server's mods for a world this PC hosts, before its first Start."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.install = Path(self.temp.name) / "hosting"
        (self.install / "server" / "ShooterGame" / "Content" / "Mods").mkdir(parents=True)
        self.running = False
        self.mods = client_mods.ServerMods(self.install, server_running=lambda: self.running)

    def tearDown(self):
        self.temp.cleanup()

    def installed(self, number, version):
        mods = self.install / "server" / "ShooterGame" / "Content" / "Mods"
        (mods / number).mkdir()
        (mods / (number + ".mod")).write_bytes(b"m")
        (self.install / "studio").mkdir(exist_ok=True)
        (self.install / "studio" / f"mod-{number}.json").write_text(json.dumps(
            {"id": number, "version": version, "sha": "0" * 64, "job": "mod-txn-" + "0" * 32}), encoding="utf-8")

    def test_states_follow_the_servers_own_receipts(self):
        self.installed(S_PLUS, "1")
        self.installed(SPYGLASS, "1")
        details = {S_PLUS: ModInfo(S_PLUS, "S+", 10, "1"), SPYGLASS: ModInfo(SPYGLASS, "Spy", 5, "2")}
        states = self.mods.states([S_PLUS, SPYGLASS, REUSABLE, "111111111"], details)
        self.assertEqual([(s.id, s.state) for s in states],
                         [(S_PLUS, READY), (SPYGLASS, UPDATE), (REUSABLE, MISSING), ("111111111", READY)])
        self.assertEqual(self.mods.workshop.state, self.install / "studio")   # the same receipts Start uses

    def test_nothing_changes_while_the_world_runs(self):
        self.running = True
        with patch.object(self.mods.workshop, "acquire") as acquire:
            with self.assertRaises(PrepareError) as caught:
                self.mods.install(REUSABLE, threading.Event(), lambda step: None)
        self.assertEqual(str(caught.exception), client_mods.SERVER_RUNNING)
        acquire.assert_not_called()

    def test_install_uses_the_server_lock_and_retries_once(self):
        results = [PrepareError("Steam couldn’t download mod"), {"id": REUSABLE, "version": "1"}]

        def acquire(number, cancel, report):
            self.assertTrue((self.install / ".prepare.lock").exists())
            result = results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result

        with patch.object(self.mods.workshop, "acquire", side_effect=acquire) as mocked:
            self.assertEqual(self.mods.install(REUSABLE, threading.Event(), lambda step: None)["version"], "1")
        self.assertEqual(mocked.call_count, 2)


class HostModelTests(QtCase):
    def make(self, files_ready=True):
        self.social = FakeSocial({WORLD: {"mods": [{"id": S_PLUS, "enabled": True}, {"id": SPYGLASS, "enabled": True}]},
                                  OTHER: {"mods": [{"id": S_PLUS, "enabled": True}]}})
        self.game = FakeEngine((S_PLUS, SPYGLASS))
        self.server = FakeEngine((S_PLUS,))
        self.root = [Path("D:/Sharever/hosting") if files_ready else None]
        model = ClientModsModel(self.social, "C:/tools", find_game=lambda: Path("C:/Games/ARK"),
                                details=lambda numbers: {S_PLUS: ModInfo(S_PLUS, "S+", 600 * 1024**2, "1"),
                                                         SPYGLASS: ModInfo(SPYGLASS, "Spyglass", 400 * 1024**2, "2")},
                                engine=lambda tools, root: self.game, server_root=lambda: self.root[0],
                                server_engine=lambda root: self.server)
        self.addCleanup(model.close)
        model.track([(WORLD, "TesztiMeszti"), (OTHER, "Friend world")], hosted={WORLD})
        self.settle(lambda: model.world(WORLD) is not None and model.server(WORLD) is not None)
        return model

    def test_only_hosted_worlds_get_the_server_check(self):
        model = self.make()
        self.assertIsNone(model.server(OTHER))
        mods = model.server(WORLD)
        self.assertEqual([(s.id, s.state) for s in mods.needed], [(SPYGLASS, MISSING)])
        self.assertTrue(model.world(WORLD).ready)          # playing here: all there
        self.assertTrue(model.should_offer(WORLD, "server"))

    def test_get_ready_now_downloads_into_the_server(self):
        from sharever_connect.client_mods_qt import server_status
        model = self.make()
        self.server.gate = threading.Event()   # the line is read while the download runs, however fast this PC is
        self.assertTrue(model.download(WORLD, "server"))
        self.assertEqual(model.server(WORLD).job.kind, "server")
        line = server_status(model.server(WORLD))
        self.assertTrue(line.startswith("Downloading the server’s own copy… "), line)
        self.assertNotIn("Downloading mods", line)
        self.assertIsNone(model.world(WORLD).job)          # the playing line doesn't show the server's job
        self.server.gate.set()
        self.settle(lambda: model.job is None and model.server(WORLD).ready)
        self.assertEqual(self.server.installs, [SPYGLASS])
        self.assertEqual(self.game.installs, [])
        self.assertEqual(server_status(model.server(WORLD)), "Server mods ready ✓")

    def test_a_started_world_takes_over_the_download_silently(self):
        model = self.make()
        self.server.fail = client_mods.SERVER_RUNNING
        model.download(WORLD, "server")
        self.settle(lambda: model.job is None)
        self.assertFalse(model.server(WORLD).error)   # the Start took over: nothing went wrong, nothing to say
        self.assertTrue(model.server(WORLD).needed)    # what is still missing stays on offer

    def test_without_server_files_everything_is_still_to_download(self):
        from sharever_connect.client_mods_qt import server_offer
        model = self.make(files_ready=False)
        mods = model.server(WORLD)
        self.assertEqual(len(mods.needed), 2)
        self.assertFalse(model.server_files_ready())
        self.assertFalse(model.download(WORLD, "server"))   # the server files come first
        self.assertEqual(server_offer(mods, files_ready=False),
                         "Get ready now: download the ARK server files (about 36 GB) and 2 mods (1000 MB, about "
                         "1–3 min). Then the first Start is quick.")
        self.assertEqual(server_offer(model.server(WORLD)), "Get ready now: download 2 mods (1000 MB, about 1–3 min) "
                                                            "for the server. Then the first Start is quick.")

    def test_later_is_separate_for_playing_and_hosting(self):
        model = self.make()
        model.later(WORLD, "server")
        self.assertFalse(model.should_offer(WORLD, "server"))
        self.game.present.discard(SPYGLASS)
        model.check()
        self.settle(lambda: not model.world(WORLD).ready)
        self.assertTrue(model.should_offer(WORLD))

    def test_server_line_shows_the_offer_and_tip(self):
        from sharever_connect.views.mods import SERVER_TIP, ServerLine
        model = self.make()
        opened = []
        ctx = SimpleNamespace(client_mods=model, open_view=opened.append)
        line = ServerLine(ctx, WORLD, "TesztiMeszti")
        self.assertFalse(line.isVisible())   # not shown on its own before it has a parent
        from PySide6.QtWidgets import QWidget
        holder = QWidget()
        line.setParent(holder)
        line.refresh()
        self.assertFalse(line.isHidden())
        self.assertEqual(line.status.text(), "Server: 1 mod to download · 400 MB")
        self.assertTrue(line.offer.isHidden(), "said once: the line above has the number and the size")
        self.assertTrue(line.ready.toolTip().startswith("Get ready now: download 1 mod (400 MB"))
        self.assertEqual(line.tip.toolTip() or SERVER_TIP, SERVER_TIP)
        self.root[0] = None
        line.ready.click()
        self.assertEqual(opened, [2])                       # the server files first: the Hosting page
        self.root[0] = Path("D:/Sharever/hosting")
        line.ready.click()
        self.settle(lambda: model.job is None and model.server(WORLD).ready)
        line.refresh()
        self.assertEqual(line.status.text(), "Server mods ready ✓")
        self.assertTrue(line.ready.isHidden())
        self.assertIsNone(ServerLine(ctx, OTHER, "Friend world").model().server(OTHER))
