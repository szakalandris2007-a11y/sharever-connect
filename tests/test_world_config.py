import unittest
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_studio import StudioEngine
from sharever_connect.ark_studio_config import decode_ini
from sharever_connect.ark_worlds import World
from sharever_connect.preparation_io import PrepareError
from sharever_connect.world_config import BACKUPS_KEPT, SHARED, STUDIO, WorldConfigs, local_owner, web_owner
from tests.test_ark_studio import PREPARED, WORLD, configuration, request

LEGACY = b"[ServerSettings]\r\nXPMultiplier=2\r\n; the owner's own settings\r\n"
LOCAL_A, LOCAL_B = "a" * 32, "b" * 32
WEB = web_owner(WORLD)


class SharedInstallTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.engine = StudioEngine(self.root)
        self.engine.config.mkdir(parents=True)
        self.settings = self.engine.config / "GameUserSettings.ini"
        self.game = self.engine.config / "Game.ini"
        self.settings.write_bytes(LEGACY)
        self.configs = WorldConfigs(self.root)
        self.cancel, self.report = Event(), lambda _: None
        self.enterContext(patch("sharever_connect.ark_studio.check_install", return_value=self.root / "ARK.exe"))
        self.enterContext(patch("sharever_connect.ark_studio.prepared_build", return_value=PREPARED))
        self.enterContext(patch("sharever_connect.ark_studio.install_lock", side_effect=lambda _: nullcontext()))
        self.enterContext(patch("sharever_connect.ark_studio.uses_executable", return_value=False))
        self.enterContext(patch("sharever_connect.ark_studio._require_space"))

    def apply_studio(self, config):
        self.engine.prepare(config.preparation, self.cancel, self.report)
        self.engine.apply(config, self.cancel, self.report)

    def text(self):
        return decode_ini(self.settings.read_bytes())[0]

    def test_studio_local_studio_round_trip_leaks_no_settings(self):
        studio = configuration(settings={"XPMultiplier": 3}, game="[/script/shootergame.shootergamemode]\nbUseSingleplayerSettings=True\n")
        self.apply_studio(studio)
        # The Studio world is configured on its own files, not merged onto the owner's settings.
        self.assertNotIn("the owner's own settings", self.text())
        self.assertIn("XPMultiplier=3", self.text())
        self.assertEqual(self.configs.owner(), WEB)
        studio_files = (self.settings.read_bytes(), self.game.read_bytes())

        self.assertTrue(self.configs.activate(local_owner(LOCAL_A)))
        self.assertEqual(self.settings.read_bytes(), LEGACY)
        self.assertFalse(self.game.exists())
        self.settings.write_bytes(LEGACY + b"; changed while world A ran\r\n")

        self.assertTrue(self.configs.activate(WEB))
        self.assertEqual((self.settings.read_bytes(), self.game.read_bytes()), studio_files)
        self.assertEqual(self.engine.require_start(request(studio)), ())

        self.assertTrue(self.configs.activate(local_owner(LOCAL_A)))
        self.assertIn("changed while world A ran", self.text())
        self.assertNotIn("XPMultiplier=3", self.text())
        self.assertFalse(self.game.exists())

        # A new local world starts from the install's original settings, not from world A's.
        self.assertTrue(self.configs.activate(local_owner(LOCAL_B)))
        self.assertEqual(self.settings.read_bytes(), LEGACY)
        self.assertFalse(self.configs.activate(local_owner(LOCAL_B)))

        # A new Studio revision is merged onto the Studio world's own copy only.
        self.apply_studio(configuration(2, settings={"XPMultiplier": 4}))
        self.assertIn("XPMultiplier=4", self.text())
        self.assertNotIn("the owner's own settings", self.text())
        self.assertEqual(self.engine.require_start(request(configuration(2, settings={"XPMultiplier": 4}))), ())

    def test_every_switch_keeps_a_bounded_backup_of_what_was_on_disk(self):
        for index in range(BACKUPS_KEPT + 3):
            self.configs.activate(local_owner(LOCAL_A if index % 2 else LOCAL_B))
            self.settings.write_bytes(LEGACY + f"; run {index}\r\n".encode())
        backups = sorted(self.configs.backups.iterdir())
        self.assertEqual(len(backups), BACKUPS_KEPT)
        newest = backups[-1] / "GameUserSettings.ini"
        self.assertIn(b"; run 11", newest.read_bytes())

    def test_studio_start_without_its_copy_is_refused_and_changes_nothing(self):
        self.configs.activate(local_owner(LOCAL_A))
        with self.assertRaisesRegex(PrepareError, "aren’t on this PC yet"):
            self.configs.activate(WEB)
        self.assertEqual(self.settings.read_bytes(), LEGACY)
        self.assertEqual(self.configs.owner(), local_owner(LOCAL_A))

    def test_interrupted_switch_is_completed_from_the_staged_copy(self):
        self.apply_studio(configuration(settings={"XPMultiplier": 3}))
        studio = self.settings.read_bytes()
        self.configs.activate(local_owner(LOCAL_A))
        with patch.object(WorldConfigs, "_finish", side_effect=OSError("power cut")):
            with self.assertRaises(OSError):
                self.configs.activate(WEB)
        self.assertTrue(self.configs.switch_path.exists())
        self.assertEqual(self.configs.owner(), local_owner(LOCAL_A))
        self.assertFalse(self.configs.activate(WEB))
        self.assertEqual(self.settings.read_bytes(), studio)
        self.assertFalse(self.configs.switch_path.exists())

    def test_pending_studio_apply_blocks_a_switch(self):
        self.engine.state.mkdir()
        self.engine.pending.write_bytes(b"{}")
        with self.assertRaisesRegex(PrepareError, "interrupted while setting up"):
            self.configs.activate(local_owner(LOCAL_A))
        self.assertEqual(self.settings.read_bytes(), LEGACY)

    def test_older_installs_are_attributed_from_the_studio_fingerprints(self):
        self.assertEqual(self.configs.owner(), SHARED)
        self.apply_studio(configuration(settings={"XPMultiplier": 3}))
        self.configs.active_path.unlink()
        self.assertEqual(self.configs.owner(), WEB)
        self.settings.write_bytes(self.settings.read_bytes() + b"; edited\r\n")
        self.assertEqual(self.configs.owner(), SHARED)

    def test_tampered_copy_is_never_put_on_disk(self):
        self.configs.activate(local_owner(LOCAL_A))
        self.configs.activate(local_owner(LOCAL_B))
        (self.configs.root / local_owner(LOCAL_A) / "GameUserSettings.ini").write_bytes(b"tampered")
        before = self.settings.read_bytes()
        with self.assertRaisesRegex(PrepareError, "is damaged"):
            self.configs.activate(local_owner(LOCAL_A))
        self.assertEqual(self.settings.read_bytes(), before)

    def test_owner_names_are_strict(self):
        for bad in ("../x", "local-ABC", SHARED, STUDIO, "web-" + "a" * 31, "local-" + "a" * 31):
            with self.assertRaises(PrepareError):
                self.configs.activate(bad)


class LocalStartTests(unittest.TestCase):
    def test_local_start_switches_to_its_own_settings_instead_of_refusing(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        install = root / "install"
        engine = StudioEngine(install)
        engine.config.mkdir(parents=True)
        engine.state.mkdir()
        (engine.config / "GameUserSettings.ini").write_bytes(b"[ServerSettings]\r\nActiveMods=1404697612\r\n")
        (engine.state / "applied.json").write_bytes(b"{}")
        WorldConfigs(install)._set_active(STUDIO)
        host = ArkHosting(root / "host.json", lambda _: None)
        world = World(LOCAL_A, "TheIsland", "The Island", str(install))
        host.worlds[world.key] = world
        launched = []
        with (patch("sharever_connect.ark_hosting.windows_supported", return_value=True),
              patch("sharever_connect.ark_hosting.check_install", return_value=install / "ARK.exe"),
              patch("sharever_connect.ark_hosting.install_lock", side_effect=lambda _: nullcontext()),
              patch("sharever_connect.ark_hosting.uses_executable", return_value=False),
              patch("sharever_connect.ark_hosting.build_note", return_value=""),
              patch.object(ArkHosting, "_launch", side_effect=lambda world, exe: launched.append(world.key)),
              patch.object(ArkHosting, "observe")):
            host.start(install, LOCAL_A)
        self.assertEqual(launched, [LOCAL_A])
        configs = WorldConfigs(install)
        self.assertEqual(configs.owner(), local_owner(LOCAL_A))
        self.assertFalse((engine.config / "GameUserSettings.ini").exists())
        self.assertIn(b"ActiveMods=1404697612", (configs.root / STUDIO / "GameUserSettings.ini").read_bytes())


if __name__ == "__main__":
    unittest.main()
