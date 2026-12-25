import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from sharever_connect.ark_client_settings import LAN, preset_filter, settings_path, with_search_type
from sharever_connect.game_discovery import ASE_CLIENT, Installation

ORIGINAL = ("[/Script/ShooterGame.ShooterGameUserSettings]\r\nLastServerSort=2\r\nLastServerSearchType=0\r\n"
            "LastAutoFavorite=True\r\n[ServerSettings]\r\nLastServerSearchType=9\r\n")


class SearchTypeTests(unittest.TestCase):
    def test_changes_only_the_filter_in_arks_own_section(self):
        updated = with_search_type(ORIGINAL, LAN)
        self.assertEqual(updated, ORIGINAL.replace("LastServerSearchType=0", f"LastServerSearchType={LAN}"))
        self.assertIn("[ServerSettings]\r\nLastServerSearchType=9", updated)

    def test_adds_the_filter_when_missing_and_refuses_files_without_the_section(self):
        self.assertEqual(with_search_type("[/Script/ShooterGame.ShooterGameUserSettings]\nA=1\n", 5),
                         "[/Script/ShooterGame.ShooterGameUserSettings]\nLastServerSearchType=5\nA=1\n")
        self.assertIsNone(with_search_type("[ServerSettings]\nLastServerSearchType=0\n", 5))


class PresetTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.client = Installation("ARK", self.folder / "ARK", self.folder / "ARK/x.exe", "client", ASE_CLIENT)
        self.state = self.folder / "state"
        self.state.mkdir()
        self.ini = settings_path(self.client)

    def test_sets_lan_once_and_keeps_the_original_copy(self):
        self.ini.parent.mkdir(parents=True)
        self.ini.write_bytes(ORIGINAL.encode("utf-8"))
        self.assertTrue(preset_filter((self.client,), LAN, self.state))
        self.assertIn(f"LastServerSearchType={LAN}\r\n".encode(), self.ini.read_bytes())
        backups = list(self.state.iterdir())
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), ORIGINAL.encode("utf-8"))
        self.assertFalse(preset_filter((self.client,), LAN, self.state))  # already set
        self.ini.write_bytes(ORIGINAL.encode("utf-8"))
        self.assertTrue(preset_filter((self.client,), LAN, self.state))
        self.assertEqual(list(self.state.iterdir()), backups)  # the first original is kept
        self.assertEqual([path.name for path in self.ini.parent.iterdir()], ["GameUserSettings.ini"])

    def test_a_file_ark_wrote_as_utf_16_stays_one(self):
        """ARK writes it so when a value has a letter outside plain English."""
        self.ini.parent.mkdir(parents=True)
        text = ORIGINAL.replace("LastAutoFavorite=True", "PlayerName=\u00c1rv\u00edz")
        for mark, name in ((b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"), (b"\xef\xbb\xbf", "utf-8")):
            self.ini.write_bytes(mark + text.encode(name))
            self.assertTrue(preset_filter((self.client,), LAN, self.state), name)
            wanted = text.replace("LastServerSearchType=0", f"LastServerSearchType={LAN}")
            self.assertEqual(self.ini.read_bytes(), mark + wanted.encode(name))
            self.assertFalse(preset_filter((self.client,), LAN, self.state), name)

    def test_never_creates_settings_or_touches_other_games(self):
        server = Installation("Server", self.folder / "ARK", self.folder / "ARK/s.exe", "existing server", "376030")
        self.assertFalse(preset_filter((self.client, server), LAN, self.state))
        self.assertFalse(self.ini.exists())
        self.ini.parent.mkdir(parents=True)
        self.ini.write_bytes(ORIGINAL.encode("utf-8"))
        self.assertFalse(preset_filter((server,), LAN, self.state))
        self.assertEqual(self.ini.read_bytes(), ORIGINAL.encode("utf-8"))
        self.ini.write_bytes(b"\xff\xfe[")  # cut in half: left alone
        self.assertFalse(preset_filter((self.client,), LAN, self.state))


if __name__ == "__main__":
    unittest.main()
