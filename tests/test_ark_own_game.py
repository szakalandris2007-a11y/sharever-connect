import codecs
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sharever_connect import ark_own_game as own
from sharever_connect.ark_client_settings import settings_path
from sharever_connect.ark_join import ClientState
from sharever_connect.game_discovery import ASE_CLIENT, Installation

ORIGINAL = ("[ServerSettings]\r\nbCameraViewBob=False\r\n\r\n[/Script/ShooterGame.ShooterGameUserSettings]\r\n"
            "MasterAudioVolume=1.000000\r\nCameraShakeScale=0.65\r\nbCameraViewBob=True\r\nSomeNewKey=a=b  \r\n"
            "LastJoinedSessionPerCategory=\" \"\r\nLastJoinedSessionPerCategory=\" \"\r\n"
            "DisableDefaultCharacterItems=False\r\n\r\n[ScalabilityGroups]\r\nsg.ViewDistanceQuality=3\r\n")


def closed():
    return ClientState.CLOSED


class OwnGameTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.game = Installation("ARK", self.folder / "ARK", self.folder / "ARK/x.exe", "client", ASE_CLIENT)
        self.state = self.folder / "state"
        self.ini = settings_path(self.game)
        self.ini.parent.mkdir(parents=True)
        self.ini.write_bytes(ORIGINAL.encode())

    def save(self, values, state=closed):
        return own.save(self.game, values, self.state, client_state=state)

    def text(self):
        return self.ini.read_bytes().decode()

    def test_reads_in_the_screens_sense(self):
        values = own.read(self.game)
        self.assertEqual(set(values), set(own.BY_KEY))
        self.assertIs(values["DisableDefaultCharacterItems"], True)    # skins come
        self.assertIs(values["bCameraViewBob"], True)                  # not [ServerSettings]' line
        self.assertEqual(values["CameraShakeScale"], 0.65)
        self.assertIs(values["bMotionBlur"], False)                    # not in the file: ARK's usual

    def test_skins_off_changes_one_line(self):
        self.assertIs(self.save({"DisableDefaultCharacterItems": False}), own.Saved.DONE)
        self.assertEqual(self.text(), ORIGINAL.replace("CharacterItems=False", "CharacterItems=True"))
        self.assertIs(own.read(self.game)["DisableDefaultCharacterItems"], False)
        self.assertEqual([path.name for path in self.ini.parent.iterdir()], ["GameUserSettings.ini"])
        self.assertIs(self.save({"DisableDefaultCharacterItems": False}), own.Saved.SAME)

    def test_a_missing_key_goes_into_arks_section(self):
        self.assertIs(self.save({"bNoTooltipDelay": False}), own.Saved.DONE)
        head = "[/Script/ShooterGame.ShooterGameUserSettings]\r\n"
        self.assertEqual(self.text(), ORIGINAL.replace(head, head + "bNoTooltipDelay=True\r\n"))

    def test_same_number_written_otherwise_is_left_alone(self):
        self.assertIs(self.save({"CameraShakeScale": 0.65}), own.Saved.SAME)

    def test_every_line_of_a_repeated_key_changes(self):
        self.ini.write_bytes(ORIGINAL.replace("SomeNewKey", "bcameraviewbob=True\r\nSomeNewKey").encode())
        self.save({"bCameraViewBob": False})
        self.assertEqual(self.text().count("bCameraViewBob=False"), 3)
        self.assertNotIn("bcameraviewbob", self.text())

    def test_nothing_is_written_while_ark_runs(self):
        for state in (ClientState.OPEN, ClientState.STARTING):
            self.assertIs(self.save(own.SMOOTH, lambda state=state: state), own.Saved.ARK_OPEN)
        states = iter((ClientState.CLOSED, ClientState.STARTING))      # opened between the look and the swap
        self.assertIs(self.save(own.SMOOTH, lambda: next(states)), own.Saved.ARK_OPEN)
        self.assertEqual(self.text(), ORIGINAL)
        self.assertEqual([path.name for path in self.ini.parent.iterdir()], ["GameUserSettings.ini"])

    def test_a_file_changed_meanwhile_is_not_overwritten(self):
        newer = ORIGINAL.replace("1.000000", "0.500000").encode()
        calls = []

        def state():
            calls.append(1)
            if len(calls) == 2:
                self.ini.write_bytes(newer)
            return ClientState.CLOSED
        self.assertIs(self.save(own.SMOOTH, state), own.Saved.FAILED)
        self.assertEqual(self.ini.read_bytes(), newer)

    def test_smooth_and_put_back_keep_what_changed_since(self):
        self.assertFalse(own.can_put_back(self.game, self.state))
        self.assertIs(own.put_back(self.game, self.state, client_state=closed), own.Saved.SAME)
        self.assertIs(self.save(own.SMOOTH), own.Saved.DONE)
        values = own.read(self.game)
        self.assertEqual({key: values[key] for key in own.SMOOTH}, own.SMOOTH)
        self.ini.write_bytes(self.ini.read_bytes().replace(b"MasterAudioVolume=1.0", b"MasterAudioVolume=0.3"))
        self.assertTrue(own.can_put_back(self.game, self.state))
        self.assertIs(own.put_back(self.game, self.state, client_state=closed), own.Saved.DONE)
        self.assertIs(own.read(self.game)["DisableDefaultCharacterItems"], True)
        self.assertEqual(own.read(self.game)["CameraShakeScale"], 0.65)
        self.assertIn("MasterAudioVolume=0.3", self.text())
        self.assertEqual(next(self.state.iterdir()).read_bytes(), ORIGINAL.encode())

    def test_a_value_outside_the_slider_comes_back_as_it_was(self):
        self.ini.write_bytes(ORIGINAL.replace("Scale=0.65", "Scale=2.5").encode())
        self.assertEqual(own.read(self.game)["CameraShakeScale"], 1.0)
        self.save({"CameraShakeScale": 0.0})
        own.put_back(self.game, self.state, client_state=closed)
        self.assertIn("CameraShakeScale=2.5\r\n", self.text())

    def test_utf16_stays_utf16(self):
        accented = ORIGINAL.replace("SomeNewKey=a=b", "SomeNewKey=Ágnes")
        self.ini.write_bytes(codecs.BOM_UTF16_LE + accented.encode("utf-16-le"))
        self.assertIs(self.save({"bCameraViewBob": False}), own.Saved.DONE)
        data = self.ini.read_bytes()
        self.assertTrue(data.startswith(codecs.BOM_UTF16_LE))
        self.assertIn("SomeNewKey=Ágnes", data[2:].decode("utf-16-le"))

    def test_says_why_it_cannot(self):
        with patch("sharever_connect.ark_own_game.os.access", return_value=False):
            self.assertIs(self.save(own.SMOOTH), own.Saved.READ_ONLY)
        with patch("sharever_connect.ark_own_game.os.replace", side_effect=PermissionError):
            self.assertIs(self.save(own.SMOOTH), own.Saved.FAILED)
        self.assertEqual(self.text(), ORIGINAL)
        for data in (b"\xff\xff\xff", b"[ServerSettings]\nA=1\n", b""):
            self.ini.write_bytes(data)
            self.assertIs(self.save(own.SMOOTH), own.Saved.UNREADABLE)
            self.assertEqual(self.ini.read_bytes(), data)
        os.unlink(self.ini)
        self.assertIs(own.read(self.game), own.Saved.NO_FILE)
        self.assertIs(self.save(own.SMOOTH), own.Saved.NO_FILE)
        self.assertFalse(self.ini.exists())

    def test_wrong_values_are_refused(self):
        for values in ({"Nope": True}, {"bCameraViewBob": 1}, {"CameraShakeScale": True}, {"CameraShakeScale": 9},
                       {"CameraShakeScale": float("nan")}):
            with self.assertRaises(ValueError):
                self.save(values)
        self.assertEqual(self.text(), ORIGINAL)

    def test_only_the_ark_game_counts(self):
        server = Installation("Server", self.folder, self.folder / "s.exe", "existing server", "376030")
        self.assertEqual(own.games((server, self.game)), [self.game])


if __name__ == "__main__":
    unittest.main()
