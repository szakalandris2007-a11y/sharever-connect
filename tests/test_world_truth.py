"""One place says what a world is (24 Dec: a world renamed on sharever.app kept its old name on its own page, also
after a restart, and said "Mods: None" with 21 on): sharever.app for its worlds, this PC's record for the rest."""

import json
import os
import threading
import time
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sharever_connect import ark_hosting
from sharever_connect.ark_hosting import ArkHosting, Evidence, Phase
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World
from sharever_connect.client_mods_qt import world_stamp
from sharever_connect.world_access import Access
from sharever_connect.world_truth import WorldTruth, facts_sent, made_at, named, shown_map, site_name
from tests import test_idle_polls
from tests.test_world_access import Mirror

WEB = "313dd61d-1683-4022-a691-4919f2d121f2"
KEY = uuid.UUID(WEB).hex
SITE = {"worldId": WEB, "name": "New Name", "mapId": "Ragnarok", "modsCount": 3, "maxPlayers": 24, "pve": True,
        "passwordProtected": True, "revision": 7, "createdAt": "2026-11-02T10:00:00Z"}
OLD = World(KEY, "TheIsland", "Old Name", "C:/x", True, studio=True, managed_epoch=1)
UNREADABLE = (None, "", " ", "soon", "02 Nov 2026", 1793613600, 1793613600.5, True, [], {}, "2026-11-02",
              "2026-11-02T10:00:00", "0001-01-01T00:00:00Z", "0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59Z",
              "9999-12-31T23:59:59-12:00", "2026-13-40T10:00:00Z", "1999-01-01T00:00:00Z")
HERE = World("a" * 32, "TheIsland", "Only Here", "C:/x", True)


def lists(numbers, summary=SITE, names=None):
    return SimpleNamespace(lists={WEB: (tuple(numbers), 0.0)}, stamps={WEB: world_stamp(summary)},
                           title=lambda number: (names or {}).get(number, ""))


def hosting(**more):
    """This PC, with an old value for everything."""
    return SimpleNamespace(**{"world_mods": lambda world: [("111111", "Old Mod")],
                              "play_style": lambda world: (False, True, True), "web_max_players": lambda world: 5,
                              "world_access": lambda world: Access(max_players=9), "evidence": None, **more})


class TruthTests(unittest.TestCase):
    def test_sharever_app_says_what_its_world_is(self):
        truth = WorldTruth(OLD, SITE, hosting(), lists(("731604991", "793605978"), names={"731604991": "S+"}),
                           {"created": 1.0})
        self.assertEqual((truth.name, truth.map, truth.mods, truth.players, truth.password),
                         ("New Name", "Ragnarok", 2, 24, True))
        self.assertEqual(truth.mod_list, (("731604991", "S+"), ("793605978", None)))
        self.assertEqual(truth.style, (True, None, None))
        self.assertEqual(time.gmtime(truth.created)[:3], (2026, 11, 2))

    def test_nothing_on_this_pc_is_read_for_what_sharever_app_said(self):
        disk = MagicMock()
        truth = WorldTruth(OLD, SITE, SimpleNamespace(world_mods=disk, play_style=disk, web_max_players=disk))
        self.assertEqual((truth.mods, truth.style[0], truth.players), (3, True, 24))
        disk.assert_not_called()

    def test_a_list_read_before_the_last_change_isnt_used(self):
        truth = WorldTruth(OLD, {**SITE, "revision": 8}, hosting(), lists(("731604991",)))
        self.assertEqual((truth.mods, truth.mod_list), (3, None), "how many is known, which ones isn't")
        self.assertEqual(WorldTruth(OLD, {**SITE, "modsCount": 0, "revision": 8}, hosting()).mod_list, ())

    def test_without_sharever_app_this_pcs_record_stands_in(self):
        truth = WorldTruth(OLD, None, hosting(), None, {"created": 1.0})
        self.assertEqual((truth.name, truth.map, truth.mods, truth.players, truth.password, truth.style),
                         ("Old Name", "TheIsland", 1, 5, False, (False, True, True)))
        self.assertIsNone(truth.created, "the folder's date isn't the world's")
        self.assertIsNone(WorldTruth(OLD, None, hosting(world_mods=lambda world: [])).mods, "not known, never none")

    def test_a_world_made_here_has_only_its_own_record(self):
        truth = WorldTruth(HERE, SITE, hosting(), lists(("731604991",)), {"created": 1.0})
        self.assertEqual((truth.name, truth.map, truth.mods, truth.mod_list, truth.players, truth.password,
                          truth.created), ("Only Here", "TheIsland", 0, (), 9, False, 1.0))

    def test_a_missing_field_falls_back_alone(self):
        for field, name, value in (("mapId", "map", "TheIsland"), ("maxPlayers", "players", 5),
                                   ("name", "name", "Old Name"), ("passwordProtected", "password", False),
                                   ("pve", "style", (False, True, True))):
            with self.subTest(field):
                said = {key: item for key, item in SITE.items() if key != field}
                self.assertEqual(getattr(WorldTruth(OLD, said, hosting()), name), value)
        self.assertIsNone(WorldTruth(OLD, {**SITE, "createdAt": "soon"}, hosting()).created)

    def test_a_password_set_here_counts_until_sharever_app_hears_of_it(self):
        off = {**SITE, "passwordProtected": False}
        unsent = hosting(world_access=lambda world: Access("Raptor-42", password_unsent=True))
        self.assertTrue(WorldTruth(OLD, off, unsent).password)
        self.assertFalse(WorldTruth(OLD, off, hosting(world_access=lambda world: Access("Raptor-42"))).password)
        runs = hosting(evidence=SimpleNamespace(process_running=True, world=KEY), running_with_password=lambda: True)
        self.assertTrue(WorldTruth(OLD, off, runs).password, "it runs here with one")

    def test_a_name_fits_this_pcs_record(self):
        self.assertEqual(site_name({"name": " New\u202e  Name\n"}), "New Name")
        self.assertEqual(len(site_name({"name": "W" * 120})), 64)
        for name in (None, 7, "", " \n"):
            self.assertIsNone(site_name({"name": name}))
        self.assertIs(named(OLD, {"name": ""}), OLD)
        self.assertEqual(named(OLD, SITE), replace(OLD, title="New Name"), "its map stays: it finds the save")
        self.assertIs(named(HERE, SITE), HERE)
        self.assertEqual((shown_map(SITE, "x"), shown_map({}, "x"), shown_map(None)), ("Ragnarok", "x", ""))

    def test_what_a_save_changed_shows_before_the_next_list(self):
        self.assertEqual(facts_sent({"worldId": WEB, "expectedRevision": 7, "name": "N"}, {"revision": 8}),
                         {"name": "N", "revision": 8})
        mods = [{"id": "1", "enabled": True}, {"id": "2", "enabled": False}, {"id": "3"}]
        self.assertEqual(facts_sent({"mods": mods}, {}), {"modsCount": 2})
        for limit, pve in ((12, False), ("12", "False")):
            self.assertEqual(facts_sent({"settings": {"MaxPlayers": limit, "serverPVE": pve}}, None),
                             {"maxPlayers": 12, "pve": False})
        self.assertEqual(facts_sent({"settings": {"MaxPlayers": None, "serverPVE": None, "XPMultiplier": 2}}, None), {})

    def test_the_reply_check_lets_the_created_date_through(self):
        from tests.test_social import client
        listed = {**SITE, "status": "stopped", "role": "owner"}
        full = {"worldId": WEB, "name": "N", "revision": 7, "canEdit": True}
        for made in (SITE["createdAt"], None, "soon", 5, {"at": 1}):   # whatever it is, the answer itself is taken
            for path, sent, reply in (("worlds/list", {}, {"worlds": [{**listed, "createdAt": made}]}),
                                      ("worlds/get", {"worldId": WEB}, {**full, "createdAt": made})):
                with self.subTest(path, made=made):
                    social, _ = client({path: reply})
                    got = social.parity(path, sent)
                    self.assertEqual((got["worlds"][0] if "worlds" in got else got)["createdAt"], made)

    def test_only_a_believable_moment_is_a_created_date(self):
        for text in UNREADABLE:
            with self.subTest(text):
                self.assertIsNone(made_at(text))
                truth = WorldTruth(OLD, {**SITE, "createdAt": text}, hosting(), None, {"created": 1.0})
                self.assertEqual((truth.created, truth.created_day), (None, ""))
        self.assertIsNone(made_at((datetime.now(timezone.utc) + timedelta(days=3)).isoformat()), "not made yet")
        for text in ("2026-11-02T10:00:00Z", "2026-11-02T10:00:00+00:00", "2026-11-02T12:00:00.000+02:00",
                     "2026-11-02 10:00:00+00"):
            with self.subTest(text):
                self.assertEqual(made_at(text), datetime(2026, 11, 2, 10, tzinfo=timezone.utc).timestamp())

    def test_the_day_is_this_pcs_day_close_to_midnight(self):
        for hour, minute, hours in ((0, 10, -2), (23, 50, 2)):   # the text itself says the 2nd, or the 4th
            here = datetime(2026, 11, 3, hour, minute).astimezone()
            text = here.astimezone(timezone(here.utcoffset() + timedelta(hours=hours))).isoformat()
            with self.subTest(text):
                self.assertNotIn("2026-11-03", text)
                self.assertEqual(WorldTruth(None, {"createdAt": text}).created_day, "03 Nov 2026")

    def test_the_details_leave_the_line_out_when_the_day_isnt_known(self):
        from sharever_connect.views.worlds import details_lines
        lines = dict(details_lines(OLD, {"created": 1.0}, WorldTruth(OLD, SITE, hosting(), None, {"created": 1.0})))
        self.assertEqual(lines["Created"], "02 Nov 2026")   # the date only
        for made in UNREADABLE:
            truth = WorldTruth(OLD, {**SITE, "createdAt": made}, hosting(), None, {"created": 1.0})
            self.assertNotIn("Created", dict(details_lines(OLD, {"created": 1.0}, truth)))
        here = dict(details_lines(HERE, {"created": 1.0}, WorldTruth(HERE, None, hosting(), None, {"created": 1.0})))
        self.assertIn("1970", here["Created"], "a world made on this PC keeps its own")


class RecordTests(unittest.TestCase):
    """The engine's record of the worlds on this PC (ark-local-worlds.json)."""

    def host(self, *worlds):
        folder = Path(self.enterContext(TemporaryDirectory()))
        host = ArkHosting(folder / "host.json", lambda _: None, protection=Mirror())
        host.worlds = {world.key: replace(world, install=str(folder)) for world in worlds}
        host._write(run=None)
        return host

    def kept(self, host):
        return {world["key"]: world["title"] for world in json.loads(host.path.read_text(encoding="utf-8"))["worlds"]}

    def test_the_new_name_is_written_down_and_nothing_else(self):
        host = self.host(OLD, HERE)
        host.take_names({KEY: "New Name", HERE.key: "Not This", "b" * 32: "Nor This"})
        self.assertEqual(self.kept(host), {KEY: "New Name", HERE.key: "Only Here"})
        self.assertEqual(host.worlds[KEY].map, "TheIsland")
        again = ArkHosting(host.path, lambda _: None, protection=Mirror())
        again.restore()
        self.assertEqual(again.worlds[KEY].title, "New Name", "a restart keeps it")

    def test_nothing_is_written_when_nothing_changed(self):
        host = self.host(OLD)
        with patch.object(ark_hosting, "write_record") as written:
            for names in ({KEY: "Old Name"}, {KEY: ""}, {KEY: "W" * 65}, {}):
                host.take_names(names)
        written.assert_not_called()

    def test_a_write_that_fails_changes_nothing(self):
        host = self.host(OLD)
        with patch.object(ark_hosting, "write_record", side_effect=OSError), self.assertRaises(OSError):
            host.take_names({KEY: "New Name"})
        self.assertEqual(host.worlds[KEY].title, "Old Name")

    def test_a_running_world_is_found_by_its_run_whatever_its_name(self):
        host = self.host(replace(OLD, session_name="Old Name"))
        run = ark_hosting.Run(KEY, uuid.uuid4().hex, ark_hosting.Ports(21000, 22100, 24100), 1.0, "x",
                              studio_scope=Scope(WEB, 1, 1), session_name="Old Name")
        host.run = run
        before = run.arguments(host.worlds[KEY], "admin", "")
        host.take_names({KEY: "New Name"})
        self.assertEqual(host.worlds[KEY].title, "New Name")
        self.assertEqual(run.arguments(host.worlds[KEY], "admin", ""), before)
        self.assertIn("SessionName=Old Name", " ".join(before))
        self.assertIs(host.run, run)

    @unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
    def test_a_save_sent_after_a_rename_carries_the_new_name(self):
        from sharever_connect import world_handoff, world_saves
        from tests.test_handover import WORLD_ID, write_saves
        key = uuid.UUID(WORLD_ID).hex
        host = self.host(replace(OLD, key=key))
        write_saves(host.worlds[key], b"save")
        snapshot = world_saves.take(host.worlds[key], "autosave")[0]
        host.take_names({key: "New Name"})
        package = world_handoff.export_package(host.worlds[key], snapshot, host.path.parent / "out", world_id=WORLD_ID,
                                               host_epoch=1)
        self.assertEqual(world_handoff.read_package(package.path).title, "New Name")

    def test_joining_goes_by_address_whatever_name_the_host_still_runs_under(self):
        from sharever_connect.ark_join import JoinTarget
        before, after = (JoinTarget(WEB, name, "TheIsland", 21000, 24100, remote=True) for name in ("Old Name", "New Name"))
        self.assertEqual(before.remote_ports, after.remote_ports)
        self.assertEqual(after.listed_name, "New Name [Sharever]")

    def test_the_join_text_names_the_world_as_ark_lists_it_now(self):
        """0.5.4: renamed while it runs. sharever.app's optional runningName is the name it was started under."""
        from sharever_connect.ark_join import JoinStage
        from sharever_connect.hosting_panel import crew_worlds
        from sharever_connect.views.state import _crew_world
        row = {"worldId": "313dd61d-1683-4022-a691-4919f2d121f2", "name": "New name", "running": True,
               "ports": {"game": 7777, "query": 27015}, "map": "TheIsland"}
        for given, listed in (("Old name", "Old name"), (None, "New name"), ("", "New name"), (5, "New name"),
                              ("x" * 81, "New name")):
            with self.subTest(given):
                world = _crew_world(crew_worlds([{**row, "runningName": given}])[0])
                target = world.target()
                self.assertEqual((target.session, target.listed_name), ("New name", f"{listed} [Sharever]"))
                self.assertIn(f"“{listed} [Sharever]”", JoinStage.IN_GAME.text(world.target()))
        self.assertEqual(_crew_world(crew_worlds([row])[0]).target().listed_name, "New name [Sharever]")

    def start(self, host):
        """The command line of the world's next start."""
        launched = []

        class Stop(Exception):
            pass

        def popen(arguments, **_more):
            launched.extend(arguments)
            raise Stop

        world = host.worlds[KEY]
        prepared = SimpleNamespace(scope=Scope(WEB, 1, 1), active_mods=())
        with patch.multiple(ark_hosting, take_ports=MagicMock(return_value=(MagicMock(), 21000, 22100, 24100)),
                            check_disk=MagicMock(), save_stamp=MagicMock(return_value=()),
                            current_map_file=MagicMock(), own_world_directory=MagicMock(), StudioEngine=MagicMock(),
                            web_max_players=MagicMock(return_value=None)), \
                patch.object(ark_hosting.firewall, "ensure_rules"), \
                patch.object(ark_hosting.subprocess, "Popen", side_effect=popen), self.assertRaises(Stop):
            host._launch(world, Path(world.install) / "server.exe",
                         studio=SimpleNamespace(preparation=prepared, flags=()))
        return " ".join(map(str, launched))

    def test_the_next_start_gives_ark_the_new_name(self):
        host = self.host(replace(OLD, session_name="Old Name"))
        host.take_names({KEY: "New Name"})
        line = self.start(host)
        self.assertIn("SessionName=New Name", line)
        self.assertNotIn("Old Name", line)
        self.assertEqual(host.run.session_name, "New Name")

    def test_the_start_tells_sharever_app_of_the_password_from_then_on(self):
        host = self.host(OLD)
        host.access.set(KEY, Access("Raptor-42", password_unsent=True))
        self.assertTrue(host.access.get(KEY).password_unsent)
        self.start(host)
        self.assertEqual((host.access.get(KEY).password, host.access.get(KEY).password_unsent), ("Raptor-42", False))


class HostingNamesTests(test_idle_polls.HostingPollTests):
    """HostingJobs hands the names on: to the screen at once, to the record on its worker."""
    locals().update({n: None for n in dir(test_idle_polls.HostingPollTests) if n.startswith("test_")})

    def jobs(self):
        jobs = self.make()
        jobs.engine.worlds = {world.key: replace(world, install=str(jobs.state_dir)) for world in (OLD, HERE)}
        self.poll(jobs)
        self.assertEqual([world.title for world in jobs.web_worlds], ["Old Name"])
        self.changes.clear()
        return jobs

    def settle(self, jobs):
        self.assertTrue(test_idle_polls.wait_until(self.app, lambda: jobs._naming is None or jobs._naming.done()))
        self.app.processEvents()

    def test_a_new_name_shows_at_once_and_is_kept(self):
        jobs = self.jobs()
        jobs.note_names([SITE])
        self.assertEqual([world.title for world in jobs.web_worlds], ["New Name"])
        self.assertEqual(jobs.world_named(KEY).title, "New Name")
        self.assertTrue(self.changes)
        self.settle(jobs)
        self.assertEqual(jobs.engine.worlds[KEY].title, "New Name")
        self.poll(jobs)
        self.assertEqual([world.title for world in jobs.web_worlds], ["New Name"])
        self.changes.clear()
        with patch.object(jobs.engine, "take_names") as written:
            jobs.note_names([SITE])
            self.settle(jobs)
        written.assert_not_called()
        self.assertEqual(self.changes, [], "the same list changes nothing")

    def test_it_waits_for_a_step_under_way_and_shows_meanwhile(self):
        jobs, go = self.jobs(), threading.Event()
        self.addCleanup(go.set)
        jobs.submit(lambda: go.wait(10), action=True)
        jobs.note_names([SITE])
        jobs.note_names([{**SITE, "name": "Newest"}])
        self.assertEqual(jobs.engine.worlds[KEY].title, "Old Name", "nothing is written during a step")
        self.assertEqual((jobs.web_worlds[0].title, jobs.world_named(KEY).title), ("Newest", "Newest"))
        go.set()
        self.settle(jobs)
        self.assertTrue(test_idle_polls.wait_until(self.app, lambda: not jobs.pending))
        self.assertEqual((jobs.engine.worlds[KEY].title, jobs.web_worlds[0].title), ("Newest", "Newest"))

    def test_a_name_that_cant_be_written_still_shows_and_is_tried_again(self):
        jobs = self.jobs()
        with patch.object(ark_hosting, "write_record", side_effect=OSError):
            jobs.note_names([SITE])
            self.settle(jobs)
        self.assertEqual((jobs.engine.worlds[KEY].title, jobs.web_worlds[0].title), ("Old Name", "New Name"))
        jobs.note_names([SITE])
        self.settle(jobs)
        self.assertEqual(jobs.engine.worlds[KEY].title, "New Name")

    def test_a_password_added_or_removed_here_is_marked_until_the_next_start(self):
        jobs = self.jobs()
        jobs.engine.access.protection = Mirror()
        jobs.set_world_access(OLD, Access("Raptor-42"))
        self.assertTrue(jobs.world_access(OLD).password_unsent)
        jobs.engine.access.set(KEY, Access("Raptor-42"))
        jobs.set_world_access(OLD, Access("Other-42"))
        self.assertFalse(jobs.world_access(OLD).password_unsent, "Sharever knows it has one")
        jobs.set_world_access(HERE, Access("Raptor-42"))
        self.assertFalse(jobs.world_access(HERE).password_unsent)

    def test_what_runs_here_shows_the_name_and_map_of_now(self):
        from sharever_connect.views.state import HandoffModel, HostingView
        jobs = self.jobs()
        jobs.note_names([SITE])
        jobs.evidence = Evidence(phase=Phase.READY, process_running=True, world=KEY, map="TheIsland")
        view = HostingView(jobs, None)
        self.assertEqual((view.world_title(), view.world_map()), ("New Name", "Ragnarok"))
        self.assertEqual(jobs.engine.worlds[KEY].map, "TheIsland")
        self.assertEqual(HandoffModel(jobs).world_name(WEB), "New Name")


if __name__ == "__main__":
    unittest.main()
