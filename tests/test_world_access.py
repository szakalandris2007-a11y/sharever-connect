"""World passwords and player limits: kept on the host PC, given to ARK at start, never sent anywhere."""

import json
import tempfile
import time
import unittest
import uuid
from base64 import b64encode
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sharever_connect import ark_hosting
from sharever_connect.ark_hosting import ArkHosting, Evidence, Phase, Ports, Run
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World
from sharever_connect.world_truth import WorldTruth
from sharever_connect.world_access import (NEW_LOCAL_WORLD, Access, WorldAccess, play_settings, read_play,
                                           valid_password)

KEY = "c" * 32
WEB = "313dd61d-1683-4022-a691-4919f2d121f2"


class Mirror:
    """Stands in for DPAPI: reversible, and plainly not the original bytes."""

    def protect(self, data):
        return bytes(data)[::-1]

    def unprotect(self, data):
        return bytes(data)[::-1]


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "world-access.dpapi"
        self.store = WorldAccess(self.path, Mirror())

    def test_a_password_is_kept_encrypted_and_cleared_again(self):
        self.assertEqual(self.store.get(KEY), Access())
        self.store.set(KEY, Access("Raptor-42", 12))
        self.assertEqual(self.store.get(KEY), Access("Raptor-42", 12))
        self.assertNotIn(b"Raptor-42", self.path.read_bytes())
        self.store.set(KEY, Access())
        self.assertEqual(self.store.get(KEY), Access())

    def test_only_safe_passwords_and_limits(self):
        for bad in ("abc", "has space", "q?x=1", "x" * 33, "ékezet1"):
            self.assertFalse(valid_password(bad), bad)
            with self.assertRaises(ValueError):
                self.store.set(KEY, Access(bad))
        for players in (0, 101, True):
            with self.assertRaises(ValueError):
                self.store.set(KEY, Access("", players))

    def test_an_unreadable_file_stops_the_start_instead_of_dropping_the_password(self):
        self.path.write_bytes(b"garbage")
        with self.assertRaises(ValueError):
            self.store.get(KEY)
        self.store.set(KEY, Access("NewOne1"))           # setting it again repairs the file
        self.assertEqual(self.store.get(KEY).password, "NewOne1")
        # Any other world may have had a password in the lost file: it asks for one before it starts.
        other = "b" * 32
        self.assertTrue(self.store.get(other).needs_password)
        self.store.set(other, Access())                       # the player says: no password for this one
        self.assertEqual(self.store.get(other), Access())
        self.assertTrue(self.path.with_name(self.path.name + ".unreadable").exists())


class PlayStyleTests(unittest.TestCase):
    def test_switches_are_kept_and_only_set_ones_are_written(self):
        store = WorldAccess(Path(self.enterContext(tempfile.TemporaryDirectory())) / "a.dpapi", Mirror())
        store.set(KEY, NEW_LOCAL_WORLD)
        self.assertEqual(store.get(KEY), Access(pve=True, gamma=True, damage=True))
        self.assertEqual(play_settings(NEW_LOCAL_WORLD), {
            "ServerPVE": "True", "EnablePvPGamma": "True", "DisablePvEGamma": "False",
            "ShowFloatingDamageText": "True"})
        self.assertEqual(play_settings(Access("Raptor-42", 8)), {})          # worlds from before: untouched
        self.assertEqual(play_settings(Access(pve=False, gamma=False)),
                         {"ServerPVE": "False", "EnablePvPGamma": "False", "DisablePvEGamma": "True"})
        with self.assertRaises(ValueError):
            store.set(KEY, Access(pve="yes"))

    def test_the_ini_is_read_as_ark_reads_it(self):
        self.assertEqual(read_play(""), (False, False, False))                 # ARK's defaults: PvP, no gamma
        self.assertEqual(read_play("[ServerSettings]\r\nServerPVE=True\r\n"), (True, True, False))
        self.assertEqual(read_play("[ServerSettings]\nserverpve=true\nDisablePvEGamma=True\n"
                                   "ShowFloatingDamageText=True\n"), (True, False, True))
        self.assertEqual(read_play("[ServerSettings]\nEnablePvPGamma=True\n[Other]\nServerPVE=True\n"),
                         (False, True, False))
        self.assertIsNone(read_play(None))

    def test_the_row_and_details_say_how_it_plays(self):
        from sharever_connect.views.worlds import details_lines, play_text
        self.assertEqual(play_text((True, True, True)), "PvE · Gamma on")
        self.assertEqual(play_text((False, False, False)), "PvP · Gamma off")
        self.assertEqual(play_text(None), "")
        world = World(KEY, "TheIsland", "Island", "C:/x")
        hosting = SimpleNamespace(world_access=lambda _: Access("Raptor-42"), play_style=lambda _: (True, True, False))
        facts = {"created": None, "size": 2 * 1024**3, "backups": 3}
        lines = dict(details_lines(world, facts, WorldTruth(world, None, hosting, files=facts)))
        self.assertEqual(lines["Most players"], "4")
        self.assertEqual(lines["Password"], "On")
        self.assertEqual(lines["Play"], "PvE (together)")
        self.assertEqual(lines["Damage numbers"], "Hidden")
        self.assertEqual(lines["Size on disk"], "2.0 GB")
        self.assertEqual(lines["Mods"], "None")   # a world made on this PC runs without mods
        self.assertNotIn("Raptor-42", str(lines))


    def test_a_world_coming_back_keeps_this_pcs_password(self):
        from sharever_connect.world_access import arrived, travelling, valid_travelling
        play = travelling(Access("Raptor-42", 8, True, True, True))
        self.assertTrue(valid_travelling(play))
        self.assertNotIn("Raptor-42", json.dumps(play))
        self.assertEqual(arrived(Access("Raptor-42"), play), Access("Raptor-42", 8, True, True, True))
        self.assertEqual(arrived(Access(), play), Access("", 8, True, True, True, needs_password=True))
        self.assertFalse(arrived(Access(), travelling(Access())).needs_password)
        self.assertFalse(valid_travelling(play | {"password": "x"}))
        store = WorldAccess(Path(self.enterContext(tempfile.TemporaryDirectory())) / "a.dpapi", Mirror())
        store.set(KEY, Access(needs_password=True))
        self.assertTrue(store.get(KEY).needs_password)

class WebLimitTests(unittest.TestCase):
    def test_the_web_limit_is_read_from_the_worlds_ini(self):
        text = "[ServerSettings]\nServerPVE=True\n[/Script/Engine.GameSession]\nMaxPlayers=5\n"
        with patch.object(ark_hosting, "world_settings_text", return_value=text):
            self.assertEqual(ark_hosting.web_max_players(World(KEY, "TheIsland", "Web", "C:/x", studio=True)), 5)
        for text in ("[ServerSettings]\nMaxPlayers=5\n", "[/Script/Engine.GameSession]\nMaxPlayers=500\n", None):
            with patch.object(ark_hosting, "world_settings_text", return_value=text):
                self.assertIsNone(ark_hosting.web_max_players(World(KEY, "TheIsland", "Web", "C:/x", studio=True)))


class LaunchTests(unittest.TestCase):
    def run_for(self, studio=False, password="", players=None, web_players=False):
        key = b64encode(Mirror().protect(password.encode())).decode() if password else None
        return Run(KEY, uuid.uuid4().hex, Ports(21000, 22100, 24100), 1.0, "x",
                   studio_scope=Scope(WEB, 1, 1) if studio else None, server_key=key, max_players=players,
                   web_players=web_players)

    def test_the_command_line_carries_the_limit_and_the_password(self):
        world = World(KEY, "TheIsland", "Island", "C:/x")
        line = lambda run, pw="": run.arguments(world, "admin", pw)[0]  # noqa: E731
        self.assertIn("?MaxPlayers=4", line(self.run_for()))                     # local default as before
        self.assertIn("?MaxPlayers=12", line(self.run_for(players=12)))
        self.assertNotIn("MaxPlayers", line(self.run_for(studio=True)))          # Game Studio decides
        self.assertNotIn("MaxPlayers", line(self.run_for(studio=True, players=20)))   # a run from before 0.3.9
        # 0.3.9: the web's limit (read from the world's INI at launch) goes on the command line, which ARK
        # SE prefers over the INI. the owner set 5 on sharever.app and ARK still let 70 in.
        self.assertIn("?MaxPlayers=5", line(self.run_for(studio=True, players=5, web_players=True)))
        self.assertNotIn("MaxPlayers", line(self.run_for(studio=True, web_players=True)))   # none set: ARK's own
        self.assertTrue(line(self.run_for(password="Raptor-42"), "Raptor-42").endswith("?ServerPassword=Raptor-42"))
        self.assertNotIn("ServerPassword", line(self.run_for()))

    def test_the_running_server_is_recognised_with_its_password(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        host = ArkHosting(Path(temporary) / "host.json", lambda _: None, protection=Mirror())
        world = World(KEY, "TheIsland", "Island", temporary)
        run = self.run_for(password="Raptor-42")
        run = Run(**{**run.__dict__, "protected_key": b64encode(Mirror().protect(b"a" * 48)).decode()})
        with patch.object(ark_hosting, "owned_process", return_value="process") as owned:
            self.assertEqual(host._process(run, world), "process")
        self.assertTrue(owned.call_args.args[1][0].endswith("?ServerPassword=Raptor-42"))
        record = json.loads(json.dumps(asdict(run)))                            # as the hosting record keeps it
        self.assertEqual(Run.read(record), run)

    def test_a_new_run_takes_the_worlds_access_at_start(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        host = ArkHosting(Path(temporary) / "host.json", lambda _: None, protection=Mirror())
        world = World(KEY, "TheIsland", "Island", temporary)
        host.access.set(KEY, Access("Raptor-42", 8, pve=True, gamma=False))
        launched = {}
        settings = MagicMock()

        class Stop(Exception):
            pass

        def popen(arguments, **kwargs):
            launched["arguments"] = arguments
            raise Stop

        with patch.multiple(ark_hosting, take_ports=MagicMock(return_value=(MagicMock(), 21000, 22100, 24100)),
                            check_disk=MagicMock(), save_stamp=MagicMock(return_value=()),
                            own_world_directory=MagicMock(), edit_server_settings=settings), \
                patch.object(ark_hosting.firewall, "ensure_rules"), \
                patch.object(ark_hosting.subprocess, "Popen", side_effect=popen), \
                self.assertRaises(Stop):
            host._launch(world, Path(temporary) / "server.exe")
        self.assertIn("?MaxPlayers=8", launched["arguments"][1])
        self.assertTrue(launched["arguments"][1].endswith("?ServerPassword=Raptor-42"))
        self.assertIsNotNone(host.run.server_key)
        self.assertNotIn("Raptor-42", host.run.server_key)                     # the record holds it protected
        values = settings.call_args.args[1]
        self.assertEqual((values["ServerPVE"], values["EnablePvPGamma"], values["DisablePvEGamma"]),
                         ("True", "False", "True"))
        self.assertNotIn("ShowFloatingDamageText", values)                     # not chosen: the INI's own

    def test_the_server_window_setting_decides_how_ark_is_launched(self):
        import subprocess
        for shown, mode in ((False, subprocess.SW_HIDE), (True, ark_hosting.SW_SHOWNOACTIVATE)):
            with self.subTest(shown=shown):
                temporary = self.enterContext(tempfile.TemporaryDirectory())
                host = ArkHosting(Path(temporary) / "host.json", lambda _: None, protection=Mirror())
                host.window_shown = lambda: shown          # read at each launch, not when Connect started
                world = World(KEY, "TheIsland", "Island", temporary)
                launched = {}

                class Stop(Exception):
                    pass

                def popen(arguments, **kwargs):
                    launched.update(kwargs)
                    raise Stop

                with patch.multiple(ark_hosting, take_ports=MagicMock(return_value=(MagicMock(), 21000, 22100, 24100)),
                                    check_disk=MagicMock(), save_stamp=MagicMock(return_value=()),
                                    own_world_directory=MagicMock(), edit_server_settings=MagicMock()), \
                        patch.object(ark_hosting.firewall, "ensure_rules"), \
                        patch.object(ark_hosting.subprocess, "Popen", side_effect=popen), \
                        self.assertRaises(Stop):
                    host._launch(world, Path(temporary) / "server.exe")
                info = launched["startupinfo"]
                self.assertEqual(info.wShowWindow, mode)
                self.assertTrue(info.dwFlags & subprocess.STARTF_USESHOWWINDOW)
                self.assertTrue(launched["creationflags"] & subprocess.CREATE_NEW_CONSOLE)
                self.assertFalse(launched["creationflags"] & subprocess.CREATE_NO_WINDOW)
                if shown:   # the window prints ARK's log: its console keeps its own output
                    for stream in ("stdin", "stdout", "stderr"):
                        self.assertIsNone(launched.get(stream))
                    self.assertFalse(info.dwFlags & subprocess.STARTF_USESTDHANDLES)
                else:
                    for stream in ("stdin", "stdout", "stderr"):
                        self.assertEqual(launched[stream], subprocess.DEVNULL)
        self.assertEqual(ark_hosting.launch_report([], False, False, shown=True)["window"], "shown")


class HeartbeatTests(unittest.TestCase):
    def test_the_heartbeat_says_only_whether_there_is_a_password(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.command_qt import CommandJobs
        from sharever_connect.device_protocol import validate

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands-v2.sqlite3"
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.engine.web_deleted = lambda world: False
        hosting.web_progress, hosting.web_notice = None, ""
        device = MagicMock()
        device.command_identity = "device-1"
        jobs = CommandJobs(path, device, hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        jobs.fence_identity = "device-1"
        hosting.engine.run = SimpleNamespace(studio_scope=Scope(WEB, 3, 2), server_key="protected")
        hosting.evidence = Evidence(phase=Phase.PLAYING)
        device.site_minor = 4
        self.assertNotIn("passwordProtected", jobs.reported_worlds()[WEB])     # older site: not sent
        device.site_minor = 5
        worlds = jobs.reported_worlds()
        self.assertIs(worlds[WEB]["passwordProtected"], True)
        validate("Heartbeat", {"contract": 2, "agentVersion": "0.3.7", "reported": {"worlds": worlds}})
        hosting.engine.run = SimpleNamespace(studio_scope=Scope(WEB, 3, 2), server_key=None)
        self.assertIs(jobs.reported_worlds()[WEB]["passwordProtected"], False)


    def test_a_web_world_that_stops_here_is_reported_stopped_at_once(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect import command_qt
        from sharever_connect.command_qt import CommandJobs
        from sharever_connect.device_protocol import validate

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands-v2.sqlite3"
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.engine.web_deleted = lambda world: False
        hosting.web_progress, hosting.web_notice = None, ""
        device = MagicMock()
        device.command_identity = "device-1"
        device.site_minor = 5
        jobs = CommandJobs(path, device, hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        jobs.fence_identity = "device-1"
        hosting.engine.run = SimpleNamespace(studio_scope=Scope(WEB, 3, 2), server_key=None)
        hosting.evidence = Evidence(phase=Phase.PLAYING)
        jobs._report_changes()
        device.report_now.assert_not_called()                  # the first look only sets the baseline
        hosting.evidence = Evidence(phase=Phase.STOPPING)
        jobs._report_changes()
        self.assertEqual(jobs.reported_worlds()[WEB]["process"], "stopping")
        device.report_now.assert_called_once()
        hosting.engine.run = None                              # stopped from Connect
        hosting.evidence = Evidence(phase=Phase.STOPPED)
        jobs._report_changes()
        self.assertEqual(device.report_now.call_count, 2)
        worlds = jobs.reported_worlds()
        self.assertEqual(worlds[WEB], {"process": "stopped", "appliedRevision": 3})
        validate("Heartbeat", {"contract": 2, "agentVersion": "0.3.7", "reported": {"worlds": worlds}})
        hosting.evidence = Evidence(phase=Phase.CRASHED)
        self.assertEqual(jobs.reported_worlds()[WEB]["process"], "crashed")
        jobs.fences = {WEB: 4}                                 # another PC took it over: only it reports
        self.assertNotIn(WEB, jobs.reported_worlds())
        jobs.fences = {}
        with patch.object(command_qt.time, "monotonic", return_value=time.monotonic() + 601):
            self.assertNotIn(WEB, jobs.reported_worlds())      # the site has long known by then

    def test_every_idle_web_world_hosted_here_is_reported_stopped(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.command_qt import CommandJobs
        from sharever_connect.device_protocol import validate

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands-v2.sqlite3"
        other, gone, moved, fresh = (f"{n}1c2b3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d" for n in ("aa", "bb", "cc", "dd"))
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.engine.web_deleted = lambda world: world == gone
        hosting.web_progress, hosting.web_notice = None, ""
        hosting.web_worlds = tuple(World(uuid.UUID(world).hex, "TheIsland", "W", "C:/x", studio=True,
                                         managed_epoch=None if world == fresh else 2)
                                   for world in (WEB, other, gone, moved, fresh))
        device = MagicMock()
        device.command_identity = "device-1"
        device.site_minor = 6
        jobs = CommandJobs(path, device, hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        jobs.fence_identity = "device-1"
        jobs.fences = {moved: 3}
        hosting.engine.run = SimpleNamespace(studio_scope=Scope(WEB, 3, 2), server_key=None)
        hosting.evidence = Evidence(phase=Phase.PLAYING)
        worlds = jobs.reported_worlds()
        self.assertEqual(worlds[WEB]["process"], "running")
        self.assertEqual(worlds[other], {"process": "stopped"})
        for world in (gone, fresh):                        # deleted on the site; never started here
            self.assertNotIn(world, worlds)
        self.assertNotIn(moved, worlds)                    # another PC hosts it now: only it reports
        validate("Heartbeat", {"contract": 2, "agentVersion": "0.3.8", "reported": {"worlds": worlds}})
        jobs.fence_identity = "device-2"                   # relinked: nothing until the fences are read again
        self.assertNotIn(other, jobs.reported_worlds())
        jobs.fence_identity = "device-1"
        latest = {"sha256": "b" * 64, "sizeBytes": 5, "hostEpoch": 2, "savedAt": "2026-12-08T00:00:00Z"}
        jobs.replication.latest = {other: dict(latest), WEB: dict(latest, hostEpoch=1), moved: dict(latest)}
        device.crew_replicas = False
        self.assertNotIn("latestSave", jobs.reported_worlds()[other])   # not before the site asks (2.7)
        device.crew_replicas = True
        worlds = jobs.reported_worlds()
        self.assertEqual(worlds[other]["latestSave"], latest)
        self.assertNotIn("latestSave", worlds[WEB])        # packed at an older epoch than it runs at now
        self.assertNotIn(moved, worlds)
        validate("Heartbeat", {"contract": 2, "agentVersion": "0.3.8", "reported": {"worlds": worlds}})

class DialogTests(unittest.TestCase):
    def test_the_dialog_keeps_the_defaults_unless_changed(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.views.worlds import AccessDialog

        QApplication.instance() or QApplication([])
        local = World(KEY, "TheIsland", "Island", "C:/x")
        web = World(uuid.UUID(WEB).hex, "TheIsland", "Web", "C:/x", studio=True)
        dialog = AccessDialog(None, local, Access())
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.access(), Access())                     # 4 players is the local default
        dialog.password.setText("Raptor-42")
        dialog.players.setValue(10)
        changed = dialog.access()
        self.assertEqual(changed, Access("Raptor-42", 10, password_set_at=changed.password_set_at))
        self.assertGreater(changed.password_set_at, 0)     # when it was set: the newest wins on every crew PC
        dialog.password.setText("no spaces allowed")
        with patch.object(type(dialog).__mro__[1], "accept") as accepted:
            dialog.accept()
        accepted.assert_not_called()
        self.assertTrue(dialog.problem.isVisibleTo(dialog))
        studio = AccessDialog(None, web, Access())
        self.addCleanup(studio.deleteLater)
        self.assertEqual(studio.access(), Access())                     # Game Studio's number
        studio.players.setValue(25)                                      # not shown: Game Studio owns it
        self.assertEqual(studio.access(), Access())
        from sharever_connect.world_access import ini_max_players
        self.assertEqual(ini_max_players("[/Script/Engine.GameSession]\r\nMaxPlayers=6\r\n"), 6)
        self.assertIsNone(ini_max_players("[ServerSettings]\nMaxPlayers=6\n"))
        self.assertEqual(studio.switches, {})                           # web worlds: Game Studio decides
        played = AccessDialog(None, local, NEW_LOCAL_WORLD, style=(True, True, True))
        self.addCleanup(played.deleteLater)
        self.assertEqual(played.access(), NEW_LOCAL_WORLD)
        played.switches["pve"].setChecked(False)
        self.assertEqual(played.access(), Access(pve=False, gamma=True, damage=True))


    def test_details_open_with_mod_links(self):
        from PySide6.QtWidgets import QApplication, QLabel

        from sharever_connect.views.worlds import DetailsDialog

        QApplication.instance() or QApplication([])
        web = World(uuid.UUID(WEB).hex, "TheIsland", "Web", "C:/x", studio=True)
        hosting = SimpleNamespace(world_facts=lambda world: {"created": 1.7e9, "saved": None, "size": None, "backups": 0},
                                  world_access=lambda world: Access(),
                                  world_mods=lambda world: [("731604991", "<b>Structures</b>"), ("bad", "x")])
        dialog = DetailsDialog(None, SimpleNamespace(hosting=hosting), web)
        self.addCleanup(dialog.deleteLater)
        texts = [label.text() for label in dialog.findChildren(QLabel)]
        link = next(text for text in texts if "731604991" in text)
        self.assertIn("&lt;b&gt;Structures", link)                       # a mod's name is never markup
        self.assertIn("filedetails/?id=731604991", link)
        self.assertFalse(any("id=bad" in text for text in texts))
        self.assertIn("On its Settings tab", texts)
        hosting.web_max_players = lambda world: 3
        dialog = DetailsDialog(None, SimpleNamespace(hosting=hosting), web)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("3", [label.text() for label in dialog.findChildren(QLabel)])

if __name__ == "__main__":
    unittest.main()


class SharedConnectionsTests(unittest.TestCase):
    """Steam Family Sharing (AllowSharedConnections) is on unless someone turns it off (0.3.9)."""

    def test_the_web_value_lands_in_server_settings(self):
        from sharever_connect.ark_studio_config import render

        gus, _ = render("", "", {"AllowSharedConnections": True}, ())
        self.assertIn("[ServerSettings]", gus)
        self.assertIn("AllowSharedConnections=True", gus.split("[ServerSettings]", 1)[1])

    def test_this_pc_defaults_to_on_and_off_never_writes_false(self):
        temporary = Path(self.enterContext(tempfile.TemporaryDirectory()))
        host = ArkHosting(temporary / "host.json", lambda _: None, protection=Mirror())
        launched = []
        with (patch.object(ark_hosting, "windows_supported", return_value=True),
              patch.object(ark_hosting, "check_install", return_value=temporary / "server.exe"),
              patch.object(ark_hosting, "install_lock", MagicMock()),
              patch.object(ark_hosting, "uses_executable", return_value=False),
              patch.object(ark_hosting, "build_note", return_value=""),
              patch.object(ark_hosting.StudioEngine, "_recover_config"),
              patch.object(ark_hosting.WorldConfigs, "activate"),
              patch.object(host, "_launch", side_effect=lambda world, exe: launched.append(world)),
              patch.object(host, "observe")):
            host.start(temporary, None, "TheIsland")
        self.assertTrue(launched[0].allow_steam_family_sharing)       # a new world: on
        from sharever_connect.server_preparation import edit_server_settings
        server = temporary / "srv"
        (server / "ShooterGame/Saved/Config/WindowsServer").mkdir(parents=True)
        edit_server_settings(server, {"AllowSharedConnections": "True"})
        edit_server_settings(server, {"AllowSharedConnections": None})     # off: the key goes, no "False"
        text = (server / "ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini").read_bytes()
        self.assertNotIn(b"AllowSharedConnections", text)
