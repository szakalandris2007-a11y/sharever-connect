"""0.4.8 two-phase takeover: "Get ready to host" makes a ready-ticket; Start uses it while it's fresh."""

import tempfile
import unittest
from pathlib import Path

WORLD = "0b6f1f9e-6f7c-4f43-9d55-1b2a3c4d5e6f"
SHA, NEWER = "a" * 64, "b" * 64
NOW = 1_800_000_000.0


class TicketTests(unittest.TestCase):
    def setUp(self):
        self.install = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, **extra):
        from sharever_connect import ready
        values = {"sha256": SHA, "epoch": 4, "revision": 7, "mods": {"1404697612": "123"},
                  "saved_at": "2026-12-09T21:14:00Z", "now": NOW} | extra
        ready.write_ticket(self.install, WORLD, **values)

    def test_a_ticket_round_trips_and_is_fresh(self):
        from sharever_connect import ready
        self.write()
        ticket = ready.read_ticket(self.install, WORLD)
        self.assertEqual((ticket["sha256"], ticket["epoch"], ticket["revision"]), (SHA, 4, 7))
        self.assertEqual(ticket["mods"], {"1404697612": "123"})
        self.assertIsNone(ready.stale_reason(ticket, latest_sha=SHA, revision=7, now=NOW + 60))

    def test_what_makes_a_ticket_stale(self):
        from sharever_connect import ready
        self.write()
        ticket = ready.read_ticket(self.install, WORLD)
        self.assertEqual(ready.stale_reason(ticket, latest_sha=NEWER, revision=7, now=NOW), ready.NEW_SAVE)
        self.assertEqual(ready.stale_reason(ticket, latest_sha=SHA, revision=8, now=NOW), ready.NEW_SETTINGS)
        self.assertEqual(ready.stale_reason(ticket, latest_sha=SHA, revision=7, now=NOW + 31 * 60), ready.OLD_CHECK)
        self.assertEqual(ready.stale_reason(None, latest_sha=SHA, revision=7, now=NOW), ready.NO_TICKET)

    def test_a_broken_or_foreign_ticket_reads_as_none(self):
        from sharever_connect import ready
        path = ready.ticket_path(self.install, WORLD)
        path.parent.mkdir(parents=True)
        path.write_text("{not json", encoding="utf-8")
        self.assertIsNone(ready.read_ticket(self.install, WORLD))
        path.write_text('{"version": 1, "worldId": "x", "sha256": "zz"}', encoding="utf-8")
        self.assertIsNone(ready.read_ticket(self.install, WORLD))

    def test_fresh_mods_only_from_a_fresh_ticket(self):
        from sharever_connect import ready
        self.write()
        self.assertEqual(ready.fresh_mods(self.install, WORLD, now=NOW + 60), {"1404697612": "123"})
        self.assertEqual(ready.fresh_mods(self.install, WORLD, now=NOW + 31 * 60), {})
        self.assertEqual(ready.fresh_mods(self.install, "1c7a2b3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d", now=NOW), {})

    def test_the_row_text(self):
        from sharever_connect import ready
        self.write()
        text = ready.ready_text(ready.read_ticket(self.install, WORLD), local=lambda _: (2026, 12, 9, 22, 14))
        self.assertEqual(text, "Ready to host ✓ · save from 22:14")
        self.write(saved_at=None)
        self.assertEqual(ready.ready_text(ready.read_ticket(self.install, WORLD)), "Ready to host ✓")


class PrepareUsesTheTicketTests(unittest.TestCase):
    """Start after Get ready: the web's prepare finds the mods checked minutes ago and skips Steam."""

    def setUp(self):
        from contextlib import nullcontext
        from threading import Event
        from unittest.mock import patch

        from sharever_connect.ark_studio import StudioEngine
        from sharever_connect.server_preparation import SteamBuild

        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = StudioEngine(self.root)
        self.cancel = Event()
        self.now = [NOW]
        build = SteamBuild("21291776", "1100426918788335118", 0, 0)
        self.enterContext(patch("sharever_connect.ark_studio.check_install", return_value=self.root / "ARK.exe"))
        self.enterContext(patch("sharever_connect.ark_studio.prepared_build", return_value=build))
        self.enterContext(patch("sharever_connect.ark_studio.install_lock", side_effect=lambda _: nullcontext()))
        self.enterContext(patch("sharever_connect.ark_studio.uses_executable", return_value=False))
        self.enterContext(patch("sharever_connect.ark_studio._require_space"))
        self.enterContext(patch("sharever_connect.ark_studio.time.time", side_effect=lambda: self.now[0]))
        self.installed = {"1404697612": {"id": "1404697612", "version": "123", "sha": "f" * 64, "job": "x"}}
        self.acquire = self.enterContext(patch.object(
            self.engine.workshop, "acquire", side_effect=lambda number, *_: {"id": number, "version": "999"}))
        self.enterContext(patch.object(self.engine.workshop, "installed",
                                       side_effect=lambda number, *_: self.installed.get(number)))

    def preparation(self):
        from sharever_connect.ark_studio_config import Configuration, Scope
        mods = ("1404697612",)
        return Configuration.parse(Scope(WORLD, 7, 5), {
            "game": "ark_se", "mapId": "TheIsland", "hostEpoch": 5, "catalogVersion": 2,
            "launch": {"branch": "public", "flags": []}, "settings": {}, "iniOverrides": "",
            "gameIniOverrides": "", "activeMods": list(mods),
            "mods": [{"id": number, "enabled": True} for number in mods]}).preparation

    def ticket(self, version="123"):
        from sharever_connect import ready
        ready.write_ticket(self.root, WORLD, sha256=SHA, epoch=4, revision=7, mods={"1404697612": version},
                           saved_at=None, now=NOW)

    def test_a_fresh_ticket_skips_steam_for_its_mods(self):
        self.ticket()
        self.now[0] += 300
        receipt = self.engine.prepare(self.preparation(), self.cancel, lambda _: None, reuse_verified=True)
        self.acquire.assert_not_called()
        self.assertEqual(receipt["mods"], [self.installed["1404697612"]])

    def test_a_stale_ticket_or_another_version_asks_steam(self):
        self.ticket()
        self.now[0] += 31 * 60
        self.engine.prepare(self.preparation(), self.cancel, lambda _: None, reuse_verified=True)
        self.assertEqual(self.acquire.call_count, 1)
        self.ticket(version="122")
        self.engine.prepare(self.preparation(), self.cancel, lambda _: None, reuse_verified=True)
        self.assertEqual(self.acquire.call_count, 2)


from tests import test_social as _social  # noqa: E402

QtCase = _social.QtCase

LATEST = {"sha256": SHA, "sizeBytes": 1234, "hostEpoch": 4, "savedAt": "2026-12-09T21:14:00Z", "snapshotId": "s1"}
WORLD_SUMMARY = {"worldId": WORLD, "name": "Ragnarok crew", "revision": 7, "modsCount": 1, "crewName": "Crew",
                 "hostDeviceId": "other", "status": "stopped", "hostName": "Anna"}


class FakeSocial:
    def __init__(self, reply=None, error=None):
        self.reply = {"snapshots": [dict(LATEST, role="source")]} if reply is None else reply
        self.error, self.calls = error, []

    def call(self, path, body, done, what):
        self.calls.append(path)
        done(None if self.error else self.reply, self.error, None)
        return True


class FakeCrew:
    def __init__(self, install):
        self.root = install
        self.here, self.placed, self.fetched = False, [], []
        self.fetch_error = self.place_error = None
        self.known = {}

    def install(self):
        return self.root

    def remember(self, world_id, latest, host=None, saved=None, online=None):
        self.known[world_id] = latest

    def has_save(self, world_id, sha256):
        return self.here

    def fetch_latest(self, world_id, latest, callback):
        self.fetched.append(latest["sha256"])
        if self.fetch_error:
            callback(self.fetch_error, "no_peer")
        else:
            self.here = True
            callback(None, "fetched")
        return True

    def put_in_place(self, world_id, latest, callback):
        self.placed.append(latest["sha256"])
        callback(None if self.place_error else object(), self.place_error)
        return True


class FakeMods:
    """client_mods for the server side: WorldMods-like answers, download on request."""

    def __init__(self, ready=True):
        from sharever_connect.client_mods import MISSING, READY, ModState
        self.states = {True: (ModState("1404697612", "Structures Plus", 10, READY),),
                       False: (ModState("1404697612", "Structures Plus", 10, MISSING),)}
        self.ready, self.downloads, self.hosted, self.error = ready, [], set(), ""

    def track(self, worlds, hosted=None):
        self.hosted |= set(hosted or ())

    def server(self, world_id):
        from sharever_connect.client_mods_qt import WorldMods
        if world_id not in self.hosted:
            return None
        return WorldMods(self.states[self.ready], None, self.error)

    def download(self, world_id, kind=None):
        self.downloads.append(world_id)
        return True

    def server_versions(self, world_id):
        return {"1404697612": "123"} if self.ready else {}


def ReadyToHostFor(test, clock):
    from sharever_connect.views.ready_host import ReadyToHost
    return ReadyToHost(test.ctx, test.folder / "ready-state-2.json", blocked=lambda: test.blocked,
                       needs_password=lambda world_id: test.password_needed, now=lambda: clock[0])


class ReadyToHostTests(QtCase):
    def setUp(self):
        from types import SimpleNamespace
        from sharever_connect.views.ready_host import ReadyToHost

        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.install = self.folder / "server"
        self.crew = FakeCrew(self.install)
        self.mods = FakeMods()
        self.social = FakeSocial()
        self.blocked = ""
        self.password_needed = False
        self.ctx = SimpleNamespace(social=self.social, crew=self.crew, client_mods=self.mods)
        self.make = lambda: ReadyToHost(self.ctx, self.folder / "ready-state.json", blocked=lambda: self.blocked,
                                        needs_password=lambda world_id: self.password_needed, now=lambda: NOW)
        self.ready = self.make()

    def run_world(self, world=WORLD_SUMMARY):
        self.assertTrue(self.ready.begin(world))
        for _ in range(5):
            self.ready.tick()
        return self.ready.state(WORLD)

    def test_every_step_passes_and_a_ticket_is_written(self):
        from sharever_connect import ready
        state = self.run_world()
        self.assertEqual(state["state"], "ready")
        self.assertEqual(self.crew.fetched, [SHA])
        self.assertEqual(self.crew.placed, [SHA])
        ticket = ready.read_ticket(self.install, WORLD)
        self.assertEqual((ticket["sha256"], ticket["epoch"], ticket["revision"]), (SHA, 4, 7))
        self.assertEqual(ticket["mods"], {"1404697612": "123"})
        self.assertTrue(self.ready.row_text(WORLD_SUMMARY).startswith("Ready to host ✓"))

    def test_missing_mods_are_downloaded_then_the_steps_go_on(self):
        self.mods.ready = False
        self.ready.begin(WORLD_SUMMARY)
        self.ready.tick()
        self.assertEqual(self.ready.state(WORLD)["state"], "working")
        self.assertEqual(self.ready.state(WORLD)["step"], self.ready.MODS)
        self.assertEqual(self.mods.downloads, [WORLD])
        self.mods.ready = True
        self.ready.tick()
        self.assertEqual(self.ready.state(WORLD)["state"], "ready")

    def test_mods_that_never_come_end_the_steps_with_a_reason(self):
        # 0.4.8 sweep: "Getting ready" waited for good when a world's mods were never known, or when their
        # download ended without being ready or failing.
        from sharever_connect.views import ready_host
        clock = [NOW]
        self.ready = ReadyToHostFor(self, clock)
        self.mods.server = lambda world_id: None             # sharever.app never says which mods
        self.ready.begin(WORLD_SUMMARY)
        self.ready.tick()
        self.assertEqual(self.ready.state(WORLD)["state"], "working")
        clock[0] += ready_host.MODS_UNKNOWN_LIMIT + 1
        self.ready.tick()
        state = self.ready.state(WORLD)
        self.assertEqual((state["state"], state["step"]), ("failed", self.ready.MODS))

        self.mods = FakeMods(ready=False)
        self.ctx.client_mods = self.mods
        self.ready = ReadyToHostFor(self, clock)
        self.ready.begin(WORLD_SUMMARY)
        self.ready.tick()                                      # asks for the download; it ends, not ready
        self.ready.tick()
        self.assertEqual(self.ready.state(WORLD)["state"], "working")
        clock[0] += ready_host.MODS_IDLE_LIMIT + 1
        self.ready.tick()
        self.assertEqual(self.ready.state(WORLD)["state"], "failed")
        self.assertIn("stopped before it finished", self.ready.state(WORLD)["reason"])

    def test_a_failed_copy_stops_at_copied_with_the_reason(self):
        self.crew.fetch_error = "Anna’s PC is offline."
        state = self.run_world()
        self.assertEqual((state["state"], state["step"]), ("failed", self.ready.COPIED))
        self.assertIn("offline", state["reason"])
        self.assertEqual(self.ready.row_text(WORLD_SUMMARY), "")

    def test_a_save_already_here_isnt_copied_again(self):
        self.crew.here = True
        self.assertEqual(self.run_world()["state"], "ready")
        self.assertEqual(self.crew.fetched, [])

    def test_no_save_yet_skips_the_save_steps(self):
        self.social.reply = {"snapshots": []}
        self.assertEqual(self.run_world()["state"], "ready")
        self.assertEqual(self.crew.placed, [])

    def test_this_pc_blocked_or_password_missing_fail_with_the_reason(self):
        self.blocked = "Save and stop the world running on this PC first."
        state = self.run_world()
        self.assertEqual((state["state"], state["step"]), ("failed", self.ready.CAN_HOST))
        self.assertEqual(state["reason"], self.blocked)
        self.blocked = ""
        self.password_needed = True
        state = self.run_world()
        self.assertEqual((state["state"], state["step"]), ("failed", self.ready.PASSWORD))

    def test_a_run_cut_short_by_quitting_reads_as_interrupted(self):
        self.mods.ready = False
        self.ready.begin(WORLD_SUMMARY)
        self.ready.tick()
        again = self.make()
        state = again.state(WORLD)
        self.assertEqual(state["state"], "failed")
        self.assertIn("closed", state["reason"])

    def test_a_newer_save_or_new_settings_make_the_row_text_go(self):
        self.run_world()
        self.crew.known[WORLD] = dict(LATEST, sha256=NEWER)
        self.assertEqual(self.ready.row_text(WORLD_SUMMARY), "")
        self.crew.known[WORLD] = LATEST
        self.assertEqual(self.ready.row_text(dict(WORLD_SUMMARY, revision=8)), "")
        self.assertTrue(self.ready.row_text(WORLD_SUMMARY))


from tests import test_client_mods as _mods  # noqa: E402


class ServerModsForReadyTests(_mods.QtCase):
    """Get ready to host checks the server mods of a world this PC doesn't host yet."""

    def make(self):
        from sharever_connect.client_mods import ModInfo
        from sharever_connect.client_mods_qt import ClientModsModel
        from tests.test_client_mods import OTHER, S_PLUS, SPYGLASS, WORLD as MW, FakeEngine
        from tests.test_client_mods import FakeSocial as ModsSocial

        self.world, self.other, self.ids = MW, OTHER, (S_PLUS, SPYGLASS)
        social = ModsSocial({MW: {"mods": [{"id": S_PLUS, "enabled": True}, {"id": SPYGLASS, "enabled": True}]},
                             OTHER: {"mods": [{"id": S_PLUS, "enabled": True}]}})
        self.server = FakeEngine((S_PLUS, SPYGLASS))
        self.server.receipt = lambda number: {"id": number, "version": {S_PLUS: "11", SPYGLASS: "22"}[number]}
        model = ClientModsModel(social, "C:/tools", find_game=lambda: Path("C:/Games/ARK"),
                                details=lambda numbers: {n: ModInfo(n, n, 1, None) for n in numbers},
                                engine=lambda tools, root: FakeEngine(), server_root=lambda: Path("D:/hosting"),
                                server_engine=lambda root: self.server)
        self.addCleanup(model.close)
        return model

    def test_a_world_being_got_ready_stays_hosted_through_refreshes(self):
        model = self.make()
        model.host_too(self.world)
        model.track([(self.world, "W"), (self.other, "O")], hosted=set())   # Worlds' own refresh
        self.settle(lambda: model.server(self.world) is not None)
        self.assertTrue(model.server(self.world).ready)
        self.assertIsNone(model.server(self.other))
        self.assertEqual(model.server_versions(self.world), {self.ids[0]: "11", self.ids[1]: "22"})
        model.host_too(self.world, False)
        model.track([(self.world, "W")], hosted=set())
        self.assertIsNone(model.server(self.world))


from tests.test_handover import WORLD_ID  # noqa: E402
from tests import test_takeover_048 as _takeover  # noqa: E402


class PutInPlaceTests(_takeover.C1OwnSaveTests):
    """Phase 1's Verified and In place: the latest save is checked and becomes this PC's copy, no claim."""

    def test_the_latest_save_is_put_in_place_without_claiming(self):
        got = []
        self.assertTrue(self.crew.put_in_place(WORLD_ID, self.latest, lambda package, error: got.append((package, error))))
        self.assertIsNone(got[0][1])
        self.assertEqual(got[0][0].sha256, self.latest["sha256"])
        self.assert_startable_at_new_epoch()
        self.assertEqual(self.social.calls, [])

    def test_a_save_that_isnt_here_fails_plainly(self):
        got = []
        self.crew.put_in_place(WORLD_ID, dict(self.latest, sha256="d" * 64), lambda package, error: got.append(error))
        self.assertIn("isn’t on this PC", str(got[0]))



from tests.test_web_start import FRESH, ClaimingClient  # noqa: E402



class ReadyCardTests(QtCase):
    make = _social.ScreenTests.make
    drain = _social.ScreenTests.drain
    parity_window = _social.ScreenTests.parity_window

    def view(self):
        from unittest.mock import MagicMock
        stopped = {**FRESH, "name": "Test123", "status": "stopped", "hostDeviceId": "pc-2", "hostName": "Test1",
                   "role": "member", "crewName": "Test123"}
        self.world = stopped
        window = self.parity_window()
        crew = MagicMock(available=True, can_pull=True, starting=None, pulling=None)
        crew.copy_for.return_value = None
        crew.status.return_value = "Saved on Test1’s PC · no copy for your crew yet"
        crew.install.return_value = None
        crew.known = {}
        window.ctx.crew = crew
        self.fake.__class__ = ClaimingClient
        self.fake.claim_error = None
        self.fake.answers = {"worlds/list": {"worlds": [stopped]}}
        view = self.screens.worlds_with(window)
        view.web.load()
        self.settle(self.model)
        self.drain()
        return view

    def menu_texts(self, view):
        from PySide6.QtWidgets import QPushButton
        return [action.text() for button in view.findChildren(QPushButton)
                for action in getattr(getattr(button, "popup_menu", None), "actions", lambda: [])()]

    def test_the_menu_offers_get_ready_to_host(self):
        view = self.view()
        texts = self.menu_texts(view)
        self.assertIn("Get ready to host", texts)
        self.assertNotIn("Get latest save", texts)

    def test_the_checklist_card_shows_the_step_and_a_failure_can_be_closed(self):
        from sharever_connect.views.ready_host import COPIED, MODS
        view = self.view()
        ready = view.ready_host
        ready.runs[self.world["worldId"].lower()] = {"world": self.world, "latest": None, "mods_asked": False}
        ready._set(self.world["worldId"].lower(), "working", MODS)
        view.refresh()
        card = view.ready_steps
        self.assertFalse(card.widget.isHidden())
        self.assertEqual(card.title.text(), "Getting Test123 ready to host")
        self.assertEqual(card.states[MODS].text(), "In progress")
        self.assertEqual(card.states[COPIED].text(), "Done")
        ready.runs.clear()
        ready._fail(self.world["worldId"].lower(), COPIED, "Test1’s PC is offline.")
        view.refresh()
        self.assertEqual(card.title.text(), "Test123 isn’t ready to host yet")
        self.assertEqual(card.states[COPIED].text(), "Didn’t finish")
        self.assertIn("offline", card.detail.text())
        self.assertFalse(card.close.isHidden())
        card.close.click()
        self.assertTrue(card.widget.isHidden())
        self.assertIsNone(ready.state(self.world["worldId"]))

    def test_a_ready_world_says_so_on_its_row(self):
        from PySide6.QtWidgets import QLabel
        view = self.view()
        view.ready_host.row_text = lambda world: "Ready to host ✓ · save from 22:14"
        view.signature = None
        view.refresh()
        from PySide6.QtCore import QEvent
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)   # the rows drawn before
        texts = [item.text() for item in view.findChildren(QLabel) if item.isVisibleTo(view)]
        self.assertIn("Ready to host ✓ · save from 22:14", texts)
        self.assertNotIn("Get ready to host", self.menu_texts(view))
