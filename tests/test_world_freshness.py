"""Nothing about a world goes stale since build23 stopped the minute worlds/get (22 Dec review).

build22 read every world's details (worlds/get) about every minute: worlds/list's updatedAt was part of the
stamp, and sharever.app moves updatedAt on every row update, heartbeats included. build23's stamp is
(revision, modsCount, modlistId, modlistRevision, modlistSync, crewId), with a timed read every 10 minutes.
These tests run the app's models against a fake sharever.app that keeps the server's revision rules, and
show each kind of change still arrives, by its own path, and that the app recovers from sleep, a lost
network, missed updates and a restart."""

import inspect
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import client_mods_qt, mod_sync
from sharever_connect.client_mods_qt import ClientModsModel, world_stamp
from tests.test_client_mods import FakeEngine

ME, OTHER_PC, THIRD_PC = "pc-me", "pc-bence", "pc-anna"
W1 = "11111111-1111-4111-8111-111111111111"
W2 = "22222222-2222-4222-8222-222222222222"
LIST_ID = "33333333-3333-4333-8333-333333333333"
S_PLUS, SPYGLASS, STRUCT = "731604991", "793605978", "1999447172"
DOWN = "Couldn’t reach Sharever. Check your internet connection."

# sharever.app bumps revision by exactly 1 on a change to these (and on a Game Studio catalog upgrade);
# status, saves and heartbeats leave it alone.
REVISED = ("settings", "iniOverrides", "gameIniOverrides", "mods", "launch", "mapId", "name", "preset", "privacy",
           "hostDeviceId")


class FakeWorldsServer:
    """sharever.app's worlds/list, worlds/get and worlds/snapshots, with its revision rules."""

    def __init__(self):
        self.worlds = {}
        self.beat = 0
        self.down = False          # no network: every call fails
        self.fail_get = set()      # world ids whose worlds/get fails (the list still answers)
        self.old_release = False   # True: the release before the modlist link fields (none of them sent)

    def add(self, world_id, name, mods, **extra):
        self.worlds[world_id] = dict(
            worldId=world_id, name=name, revision=1, mods=[{"id": m, "enabled": True} for m in mods],
            settings={}, iniOverrides=None, gameIniOverrides=None, launch={"branch": "public"}, mapId="TheIsland",
            preset=None, privacy="crew", hostDeviceId=OTHER_PC, hostName="Bence", status="stopped", crewId="c1",
            crewName="Crew", modlistId=None, modlistRevision=None, modlistSync=None, snapshots=[],
            updatedAt=self.stamp(), role="player")
        self.worlds[world_id].update(extra)

    def stamp(self):
        self.beat += 1
        return f"2026-12-22T10:{self.beat // 60:02d}:{self.beat % 60:02d}Z"

    def edit(self, world_id, **changes):
        """An edit from another PC (or the website): revision + 1 when a revised field changes."""
        world = self.worlds[world_id]
        if "mods" in changes:
            changes["mods"] = [{"id": m, "enabled": True} for m in changes["mods"]]
        bump = any(key in REVISED and world.get(key) != value for key, value in changes.items())
        world.update(changes, updatedAt=self.stamp())
        if bump:
            world["revision"] += 1

    def catalog_upgrade(self, world_id):
        world = self.worlds[world_id]
        world.update(revision=world["revision"] + 1, updatedAt=self.stamp())

    def heartbeat(self, world_id, **changes):
        """Status, saves, players and the host's heartbeat: the row moves, revision doesn't."""
        assert not set(changes) & set(REVISED), changes
        self.worlds[world_id].update(changes, updatedAt=self.stamp())

    def save(self, world_id, sha, epoch, when):
        self.heartbeat(world_id)
        self.worlds[world_id]["snapshots"].append({"snapshotId": sha[:6], "role": "source", "sha256": sha,
                                                   "sizeBytes": 5, "hostEpoch": epoch, "createdAt": when})

    def row(self, world):
        out = {key: world[key] for key in ("worldId", "name", "status", "role", "privacy", "crewId", "crewName",
                                           "hostDeviceId", "hostName", "revision", "mapId", "updatedAt",
                                           "modlistId", "modlistRevision", "modlistSync")}
        if "modlistLatestRevision" in world:   # sharever.app sends the link fields from its 22 Dec release
            out["modlistLatestRevision"] = world["modlistLatestRevision"]
        elif self.old_release:
            for key in ("modlistId", "modlistRevision", "modlistSync"):
                out.pop(key)
        out.update(hostIsThisDevice=world["hostDeviceId"] == ME, modsCount=len(world["mods"]))
        return out

    def answer(self, path, body):
        """(reply, error) for one call, as it would be answered now."""
        if self.down:
            return None, DOWN
        if path == "worlds/list":
            return {"worlds": [self.row(world) for world in self.worlds.values()]}, None
        world = self.worlds.get(body.get("worldId"))
        if world is None:
            return None, "That world isn’t there any more."
        if path == "worlds/get":
            if world["worldId"] in self.fail_get:
                return None, DOWN
            return {key: world[key] for key in ("worldId", "name", "revision", "mapId", "privacy", "crewId", "preset",
                                                "settings", "mods", "launch", "role", "iniOverrides",
                                                "gameIniOverrides")} | {"canEdit": False}, None
        if path == "worlds/snapshots":
            return {"snapshots": list(world["snapshots"])}, None
        return None, "not_found"


class FakeSocial:
    """SocialModel's call() against the fake server. ``held``: answers wait for deliver(), as on a real link
    (each answer is what the server said when the call went out)."""

    parity = available = True

    def __init__(self, server, held=False):
        self.server = server
        self.held = held
        self.linked = True
        self.calls = []
        self.waiting = []

    def call(self, path, body, callback, action="do that"):
        if not self.linked:
            return False
        self.calls.append((path, dict(body)))
        reply, error = self.server.answer(path, body)
        if self.held:
            self.waiting.append((callback, reply, error))
        else:
            callback(reply, error, None if error is None else "network")
        return True

    def deliver(self):
        waiting, self.waiting = self.waiting, []
        for callback, reply, error in waiting:
            callback(reply, error, None if error is None else "network")

    def gets(self, world_id=None):
        return [body["worldId"] for path, body in self.calls if path == "worlds/get"
                and (world_id is None or body["worldId"] == world_id)]

    def paths(self):
        return [path for path, _body in self.calls]


class Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.server = FakeWorldsServer()
        self.server.add(W1, "Bence’s Ragnarok", [S_PLUS, SPYGLASS])
        self.server.add(W2, "Anna’s Island", [STRUCT], hostDeviceId=THIRD_PC, hostName="Anna")
        self.clock = [1000.0]
        self.social = FakeSocial(self.server)
        self.model = self.make()

    def make(self):
        model = ClientModsModel(self.social, "C:/tools", find_game=lambda: Path("C:/Games/ARK"),
                                details=lambda numbers: {}, now=lambda: self.clock[0],
                                engine=lambda tools, root: FakeEngine())
        self.addCleanup(model.close)
        return model

    def rows(self):
        reply, error = self.server.answer("worlds/list", {})
        self.assertIsNone(error)
        return reply["worlds"]

    def track(self, model=None, rows=None):
        """What Worlds does with every worlds/list it gets (WorldsView.refresh)."""
        model = model or self.model
        rows = self.rows() if rows is None else rows
        hosted = {w.get("worldId") for w in rows if w.get("hostIsThisDevice")}
        model.track([(w.get("worldId"), w.get("name") or "This world", world_stamp(w)) for w in rows
                     if (w.get("modsCount") or 0) > 0 or w.get("worldId") in getattr(model, "lists", {})], hosted)
        return rows

    def mods(self, world_id, model=None):
        read = (model or self.model).lists.get(world_id)
        return read[0] if read is not None else None

    def wait(self, seconds):
        self.clock[0] += seconds


class ServerRuleTests(Case):
    """The fake keeps sharever.app's rules, so the tests below mean something."""

    def test_revision_moves_by_one_on_each_revised_field_and_a_catalog_upgrade(self):
        changes = {"settings": {"XPMultiplier": 2}, "iniOverrides": "[x]", "gameIniOverrides": "[y]",
                   "mods": [S_PLUS], "launch": {"branch": "public", "flags": ["-NoBattlEye"]}, "mapId": "Ragnarok",
                   "name": "New name", "preset": "pvp", "privacy": "friends", "hostDeviceId": THIRD_PC}
        self.assertEqual(set(changes), set(REVISED))
        for key, value in changes.items():
            before = self.server.worlds[W1]["revision"]
            self.server.edit(W1, **{key: value})
            self.assertEqual(self.server.worlds[W1]["revision"], before + 1, key)
        before = self.server.worlds[W1]["revision"]
        self.server.catalog_upgrade(W1)
        self.assertEqual(self.server.worlds[W1]["revision"], before + 1)

    def test_status_saves_and_heartbeats_leave_revision_alone(self):
        before = self.server.worlds[W1]["revision"]
        self.server.heartbeat(W1)
        self.server.heartbeat(W1, status="running")
        self.server.save(W1, "ab" * 32, 2, "2026-12-22T11:00:00Z")
        self.assertEqual(self.server.worlds[W1]["revision"], before)
        self.assertNotEqual(self.rows()[0]["updatedAt"], "2026-12-22T10:00:01Z", "updatedAt moved every time")
        with self.assertRaises(AssertionError):
            self.server.heartbeat(W1, mods=[])   # a heartbeat can't carry a revised field

    def test_the_stamp_ignores_what_a_heartbeat_moves(self):
        row = self.rows()[0]
        for change in ({"updatedAt": "2026-12-22T12:00:00Z"}, {"status": "running"}, {"hostName": "B2"},
                       {"hostIsThisDevice": True}):
            with self.subTest(change=change):
                self.assertEqual(world_stamp(dict(row, **change)), world_stamp(row))
        for change in ({"revision": 9}, {"modsCount": 9}, {"modlistId": "l"}, {"modlistRevision": 2},
                       {"modlistSync": "pinned"}, {"crewId": "c2"}):
            with self.subTest(change=change):
                self.assertNotEqual(world_stamp(dict(row, **change)), world_stamp(row))

    def test_worlds_builds_its_track_items_with_world_stamp(self):
        from sharever_connect.views.worlds import WorldsView
        self.assertIn("world_stamp(w)", inspect.getsource(WorldsView.refresh))


class ChangeTests(Case):
    def setUp(self):
        super().setUp()
        self.track()
        self.assertEqual(sorted(self.social.gets()), sorted([W1, W2]), "first track: every world read")
        self.base = len(self.social.gets())
        self.wait(20)

    def new_gets(self):
        return self.social.gets()[self.base:]

    def test_an_edit_on_another_pc_is_read_at_once(self):
        self.server.edit(W1, mods=[S_PLUS, SPYGLASS, STRUCT])
        self.track()
        self.assertEqual(self.new_gets(), [W1])
        self.assertEqual(self.mods(W1), (S_PLUS, SPYGLASS, STRUCT))
        self.server.edit(W1, mods=[STRUCT, S_PLUS, SPYGLASS])   # order alone
        self.track()
        self.assertEqual(self.new_gets(), [W1, W1])
        self.assertEqual(self.mods(W1), (STRUCT, S_PLUS, SPYGLASS))
        self.server.edit(W1, settings={"XPMultiplier": 3})    # not the mods, still a new revision
        self.track()
        self.assertEqual(self.new_gets(), [W1, W1, W1])
        self.track()
        self.assertEqual(self.new_gets(), [W1, W1, W1], "read once per change")

    def test_a_new_host_is_a_new_revision_and_worlds_list_says_who_hosts(self):
        self.server.edit(W1, hostDeviceId=ME, hostName="Me")
        rows = self.track()
        self.assertEqual(self.new_gets(), [W1], "hostDeviceId is covered by revision")
        row = next(r for r in rows if r["worldId"] == W1)
        self.assertEqual((row["hostIsThisDevice"], row["hostName"]), (True, "Me"))
        self.assertIn(W1, self.model.hosted, "this PC hosts it now: its server mods are checked, from the list")

    def test_crew_change_reads_again(self):
        self.server.worlds[W1].update(crewId="c2", crewName="New crew")   # not a revised field on the server
        self.track()
        self.assertEqual(self.new_gets(), [W1])

    def test_linked_list_new_revision_and_sync_mode_each_read_again(self):
        for change in ({"modlistId": LIST_ID, "modlistRevision": 1, "modlistSync": "follow"},
                       {"modlistRevision": 2}, {"modlistSync": "pinned"}, {"modlistId": None}):
            with self.subTest(change=change):
                before = len(self.new_gets())
                self.server.worlds[W1].update(change)
                self.track()
                self.assertEqual(self.new_gets()[before:], [W1])

    def test_heartbeats_status_and_saves_read_nothing_for_an_hour_but_the_ten_minute_read(self):
        for tick in range(360):   # Worlds on screen: a worlds/list every 10 s
            self.server.heartbeat(W1, status="running" if tick % 30 < 15 else "stopped")
            if tick % 60 == 0:
                self.server.save(W1, f"{tick:064x}", tick, "2026-12-22T11:00:00Z")
            self.wait(10)
            self.track()
        per_world = {world: self.new_gets().count(world) for world in (W1, W2)}
        self.assertEqual(per_world, {W1: 6, W2: 6}, "only the 10-minute read: 6 an hour, not 60")


class UnstampedCallerTests(Case):
    """WorldsView.refresh runs Friends' crew worlds card first (CrewWorldsCard.refresh, views/network.py), whose
    track() has no stamp, then its own stamped track (22 Dec review: the unstamped call wiped the stamp, so a
    revision bump was never seen and the crew worlds were read every minute)."""

    def refresh(self):
        self.model.track([(w["worldId"], w["name"]) for w in self.rows()])   # the crew worlds card
        self.track()                                                           # then Worlds' own rows

    def test_a_revision_bump_reads_once_and_idle_minutes_read_at_most_once(self):
        self.refresh()
        self.wait(20)
        self.refresh()
        gets = len(self.social.gets(W1))
        self.server.edit(W1, mods=[S_PLUS])
        self.refresh()
        self.assertEqual(len(self.social.gets(W1)), gets + 1, "the bump is read once")
        self.assertEqual(self.mods(W1), (S_PLUS,))
        gets = len(self.social.gets(W1))
        for _ in range(60):   # 10 idle minutes, a refresh every 10 s
            self.wait(10)
            self.server.heartbeat(W1)
            self.refresh()
        self.assertLessEqual(len(self.social.gets(W1)), gets + 1, "no minute read: the 10-minute one at most")

    def test_the_unstamped_call_keeps_the_stamp(self):
        self.refresh()
        stamp = self.model.stamps[W1]
        self.model.track([(W1, "W")])
        self.assertEqual(self.model.seen[W1], stamp)
        self.assertEqual(self.model.stamps[W1], stamp)


class RecoveryTests(Case):
    def setUp(self):
        super().setUp()
        self.track()
        self.wait(20)

    def test_a_failed_read_keeps_the_old_stamp_and_is_tried_again_soon(self):
        """22 Dec review: the stamp was stored before worlds/get answered; a failed read left a changed world
        old until the 10-minute read."""
        self.server.edit(W1, mods=[S_PLUS])
        self.server.fail_get.add(W1)
        self.track()
        self.assertEqual(self.mods(W1), (S_PLUS, SPYGLASS), "the read failed: the old list stays")
        self.assertNotEqual(self.model.stamps[W1], world_stamp(self.rows()[0]), "and so does the old stamp")
        gets = len(self.social.gets(W1))
        self.wait(10)
        self.track()
        self.assertEqual(len(self.social.gets(W1)), gets, "not on every list: after RETRY")
        self.server.fail_get.clear()
        self.wait(client_mods_qt.RETRY)
        self.track()
        self.assertEqual(len(self.social.gets(W1)), gets + 1)
        self.assertEqual(self.mods(W1), (S_PLUS,), "read within RETRY, not 10 minutes")
        self.assertEqual(self.model.stamps[W1], world_stamp(self.rows()[0]))
        self.assertNotIn(W1, self.model.failed)

    def test_failures_back_off_up_to_ten_minutes(self):
        self.server.fail_get.add(W1)
        self.model.forget()
        self.track()
        times = []
        for _ in range(2400):   # 4 hours of lists every 6 s
            self.wait(6)
            before = len(self.social.gets(W1))
            self.track()
            if len(self.social.gets(W1)) > before:
                times.append(self.clock[0])
        gaps = [round(b - a) for a, b in zip(times, times[1:])]
        self.assertEqual(gaps[:4], [60, 120, 240, 480])
        self.assertTrue(all(gap <= client_mods_qt.STAMPED_REFRESH + 6 for gap in gaps), gaps)
        self.assertGreater(len(times), 20, "a world that fails is never given up on")

    def test_a_call_that_could_not_be_sent_counts_as_failed(self):
        self.server.edit(W1, mods=[S_PLUS])
        self.social.linked = False
        self.track()
        self.assertIn(W1, self.model.failed)
        self.social.linked = True
        self.wait(client_mods_qt.RETRY)
        self.track()
        self.assertEqual(self.mods(W1), (S_PLUS,))

    def test_a_download_waiting_for_a_read_that_failed_goes_by_the_list_here(self):
        downloads = []
        self.model.download = lambda world_id, kind=client_mods_qt.GAME, fresh_first=True: downloads.append(
            (world_id, fresh_first))
        self.server.down = True
        self.model.reread(W1, client_mods_qt.GAME)
        self.assertEqual(downloads, [(W1, False)])

    def test_an_answer_that_never_comes_is_asked_again(self):
        self.social.held = True
        self.server.edit(W1, mods=[S_PLUS])
        self.track()
        self.track()
        self.assertEqual(len(self.social.gets(W1)), 2, "one read on its way, not one per list")
        self.social.waiting.clear()   # lost
        self.wait(client_mods_qt.ANSWER_DEADLINE)
        self.track()
        self.assertEqual(len(self.social.gets(W1)), 3)
        self.social.deliver()
        self.assertEqual(self.mods(W1), (S_PLUS,))

    def test_a_change_while_a_read_is_on_its_way_is_read_when_it_is_in(self):
        self.social.held = True
        self.server.edit(W1, mods=[S_PLUS])
        self.track()
        self.server.edit(W1, mods=[STRUCT])   # a second edit before the first answer
        self.track()
        self.social.deliver()
        self.assertEqual(self.mods(W1), (S_PLUS,), "the first answer was from before the second edit")
        self.social.deliver()
        self.assertEqual(self.mods(W1), (STRUCT,), "asked again at once: the list had moved on")
        self.assertEqual(len(self.social.gets(W1)), 3)

    def test_two_changes_while_offline_are_one_read_once_back(self):
        self.server.down = True
        self.server.edit(W1, mods=[S_PLUS])
        self.server.edit(W1, mods=[STRUCT, SPYGLASS])
        self.wait(300)   # no list arrives while offline: nothing to track
        self.server.down = False
        gets = len(self.social.gets(W1))
        self.track()
        self.assertEqual(len(self.social.gets(W1)), gets + 1)
        self.assertEqual(self.mods(W1), (STRUCT, SPYGLASS))

    def test_a_change_back_while_offline_still_reads(self):
        """revision only goes up: a value changed and changed back is still a new stamp."""
        self.server.down = True
        self.server.edit(W1, mods=[S_PLUS])
        self.server.edit(W1, mods=[S_PLUS, SPYGLASS])
        self.server.down = False
        gets = len(self.social.gets(W1))
        self.track()
        self.assertEqual(len(self.social.gets(W1)), gets + 1)

    def test_after_sleep_a_big_clock_jump_reads_everything(self):
        gets = len(self.social.gets())
        self.wait(8 * 3600)
        self.track()
        self.assertEqual(len(self.social.gets()), gets + 2)

    def test_resume_reads_everything_at_once_without_waiting_for_a_list(self):
        gets = len(self.social.gets())
        self.assertEqual(self.model.catch_up(0), 2)
        self.assertEqual(len(self.social.gets()), gets + 2)
        source = (Path(client_mods_qt.__file__).parent / "__main__.py").read_text(encoding="utf-8")
        self.assertIn("mods.catch_up(0)", source, "keep_awake.watch's resumed() calls it")

    def test_window_activation_reads_only_lists_older_than_five_minutes(self):
        from sharever_connect.window import MainWindow
        host = SimpleNamespace(ctx=SimpleNamespace(client_mods=self.model))
        gets = len(self.social.gets())
        MainWindow.client_mods_active(host, Qt.ApplicationState.ApplicationActive)
        self.assertEqual(len(self.social.gets()), gets, "read 20 s ago: nothing")
        self.wait(client_mods_qt.CATCH_UP)
        MainWindow.client_mods_active(host, Qt.ApplicationState.ApplicationInactive)
        self.assertEqual(len(self.social.gets()), gets, "only coming to the front")
        MainWindow.client_mods_active(host, Qt.ApplicationState.ApplicationActive)
        self.assertEqual(len(self.social.gets()), gets + 2)
        MainWindow.client_mods_active(host, Qt.ApplicationState.ApplicationActive)
        self.assertEqual(len(self.social.gets()), gets + 2, "once")

    def test_after_a_restart_the_first_track_reads_everything(self):
        fresh = self.make()
        self.assertEqual(fresh.stamps, {})
        social_gets = len(self.social.gets())
        self.track(fresh)
        self.assertEqual(len(self.social.gets()), social_gets + 2)
        self.assertEqual(self.mods(W1, fresh), (S_PLUS, SPYGLASS))

    def test_a_world_read_before_its_stamp_was_known_reads_once_more(self):
        fresh = self.make()
        fresh.reread(W1)   # Join before Worlds had a list
        self.server.edit(W1, mods=[S_PLUS])
        self.track(fresh)
        self.assertEqual(self.mods(W1, fresh), (S_PLUS,))


class OwnPathTests(Case):
    """Status, running state, who hosts and the newest save never need worlds/get."""

    def web(self, crew=None):
        from sharever_connect.views.web_worlds import WebWorlds
        host = QWidget()
        self.addCleanup(host.deleteLater)
        ctx = SimpleNamespace(social=self.social, client_mods=self.model, crew=crew, hosting=None, preparation=None,
                              device=None)
        return WebWorlds(ctx, host)

    def test_status_running_and_host_come_from_worlds_list(self):
        web = self.web()
        web.load()
        self.server.heartbeat(W1, status="running")
        self.server.edit(W2, hostDeviceId=OTHER_PC, hostName="Bence")
        web.load()
        shown = web.by_id()
        self.assertEqual(shown[W1]["status"], "running")
        self.assertEqual(shown[W2]["hostName"], "Bence")
        self.assertEqual(self.social.paths(), ["worlds/list", "worlds/list"], "no worlds/get for any of it")

    def test_the_newest_save_comes_from_worlds_snapshots(self):
        remembered = []

        class Crew:
            available = can_pull = True
            starting = None

            def has_save(self, world_id, sha256):
                return False

            def remember(self, world_id, latest, *rest, **more):
                remembered.append((world_id, latest and latest["sha256"]))

            def fetch_latest(self, world_id, latest, done, **how):
                done(None, "no_peer")
                return True

        web = self.web(Crew())
        web.load()
        self.server.save(W1, "cd" * 32, 4, "2026-12-22T11:00:00Z")
        web.sync_copies()
        self.assertIn((W1, "cd" * 32), remembered)
        self.assertNotIn("worlds/get", self.social.paths())
        from sharever_connect.views import worlds
        self.assertLessEqual(worlds.SYNC_GAP, 120, "the newest save is looked for every 2 minutes")

    def test_sharever_answering_again_catches_up(self):
        self.track()
        web = self.web()
        self.server.down = True
        web.load()
        self.assertTrue(web.error)
        self.server.down = False
        self.wait(client_mods_qt.CATCH_UP)
        gets = len(self.social.gets())
        web.load()
        self.assertEqual(len(self.social.gets()), gets + 2, "lists over 5 minutes old are read again")
        self.assertEqual(web.error, "")

    def test_the_hosts_report_is_read_on_its_own_and_never_goes_stale(self):
        """worlds/host-mods (what the host runs) rode on the minute worlds/get until build23."""
        asked = []
        sync = SimpleNamespace(host_asked={}, now=lambda: self.clock[0], scan_work=lambda *args: None,
                               scanned=lambda scan: None, extras=lambda world_id: (), adjust=lambda world_id, states: states)

        def listed(world_id, force=False):   # as SmartSync.listed: at most every HOST_REFRESH
            at = sync.host_asked.get(world_id)
            if not force and at is not None and self.clock[0] - at < mod_sync.HOST_REFRESH:
                return False
            asked.append((world_id, self.clock[0]))
            sync.host_asked[world_id] = self.clock[0]
            return True

        sync.listed = listed
        self.model.sync = sync
        self.assertLess(client_mods_qt.HOST_REPORT_EVERY, mod_sync.HOST_STALE)
        for _ in range(60):   # an hour, Worlds off screen: a worlds/list every 2 minutes at most
            self.track()
            self.wait(60)
        times = [when for world, when in asked if world == W1]
        gaps = [b - a for a, b in zip(times, times[1:])]
        self.assertTrue(gaps and max(gaps) < mod_sync.HOST_STALE, gaps)
        self.assertLessEqual(len(times), 13, "every 5 minutes, not every minute")


class ModlistLinkTests(ChangeTests):
    """22 Dec (website thread): linking a list doesn't bump the world's revision and a list's new revision
    doesn't touch the world row; worlds/list carries the link and the list's newest revision from the next
    release. With the fields: one read for each list change. Without them: unknown, the 10-minute read."""

    def link(self, **fields):
        self.server.worlds[W1].update(fields)   # no revision bump, no updatedAt: the world row itself is untouched

    def test_with_the_fields_a_followed_list_moving_on_reads_the_world_once(self):
        self.link(modlistId=LIST_ID, modlistRevision=3, modlistSync="follow", modlistLatestRevision=3)
        self.track()
        before = len(self.new_gets())
        self.link(modlistLatestRevision=4)      # the list got a new revision, the world row didn't change
        self.track()
        self.assertEqual(self.new_gets()[before:], [W1])
        self.wait(60)
        self.track()
        self.assertEqual(self.new_gets()[before:], [W1], "and only once")

    def test_with_the_fields_link_unlink_and_pin_each_read_once(self):
        self.link(modlistLatestRevision=None)
        self.track()
        for change in ({"modlistId": LIST_ID, "modlistRevision": 3, "modlistSync": "follow",
                        "modlistLatestRevision": 3}, {"modlistSync": "pinned"},
                       {"modlistId": None, "modlistRevision": None, "modlistSync": None,
                        "modlistLatestRevision": None}):
            with self.subTest(change=change):
                before = len(self.new_gets())
                self.link(**change)
                self.track()
                self.assertEqual(self.new_gets()[before:], [W1])

    def test_without_the_fields_a_list_change_waits_for_the_ten_minute_read(self):
        self.server.old_release = True
        self.assertNotIn("modlistId", self.rows()[0], "the old release sends none of them")
        self.track()
        before = len(self.new_gets())
        self.server.worlds[W1]["mods"].append({"id": STRUCT, "enabled": True})   # a list sync, unseen in the row
        self.server.worlds[W1]["mods"].pop(0)
        self.wait(60)
        self.track()
        self.assertEqual(self.new_gets()[before:], [], "unknown: no read on a stamp that can't move")
        self.wait(client_mods_qt.STAMPED_REFRESH)
        self.track()
        self.assertEqual(self.new_gets()[before:].count(W1), 1, "the 10-minute read brings it")
        self.assertEqual(self.mods(W1), (SPYGLASS, STRUCT))

    def test_the_link_fields_pass_the_pinned_reply_schema_and_absent_is_fine(self):
        """The pinned 2.13 contract has them (WorldModlistLink): the fake's rows fit the site's own field schemas
        and Connect's reply schema; a wrong type is refused; a row without them still fits."""
        import json
        from jsonschema import Draft202012Validator, validate
        from sharever_connect import parity
        site = json.loads((Path(__file__).resolve().parents[1] / "contracts" / "connect-contract.v2.json")
                          .read_text(encoding="utf-8"))["schemas"]["AppParityResponse_worlds_list"]
        fields = site["properties"]["worlds"]["items"]["properties"]
        keys = ("modlistId", "modlistRevision", "modlistSync", "modlistLatestRevision")
        self.link(modlistId=LIST_ID, modlistRevision=3, modlistSync="follow", modlistLatestRevision=4)
        row = self.rows()[0]
        validate(row, parity.WORLD_SUMMARY)
        for key in keys:
            self.assertEqual(list(Draft202012Validator(fields[key]).iter_errors(row[key])), [], key)
        for bad in ({"modlistSync": "other"}, {"modlistId": "list-1"}, {"modlistLatestRevision": "4"}):
            self.assertFalse(Draft202012Validator(parity.WORLD_SUMMARY).is_valid({**row, **bad}), bad)
        self.server.old_release = True
        self.link(modlistLatestRevision=None)
        del self.server.worlds[W1]["modlistLatestRevision"]
        row = self.rows()[0]
        self.assertFalse(set(keys) & set(row), "the old release sends none of them")
        validate(row, parity.WORLD_SUMMARY)


class IdleTests(Case):
    def test_catch_up_is_event_driven(self):
        source = inspect.getsource(ClientModsModel)
        self.assertNotIn("QTimer", source, "no timer of its own")


if __name__ == "__main__":
    unittest.main()
