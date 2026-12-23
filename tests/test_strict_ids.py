"""0.5.0 security: a Workshop id is ASCII digits and nothing else, also no trailing line break (jsonschema's
"pattern" is a search, and "$" matches before a final "\\n"). Every place an id becomes part of a file name or a web
address checks it as a whole."""

import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

from sharever_connect.mods_api import workshop_id

APP = QApplication.instance() or QApplication([])
BAD = ("731604991\n", "731604991 ", " 731604991", "７３１６０４９９１", "731604991\x00", "../731604991", "1234",
       "1234567890123", "", None, 731604991)


class StrictIds(unittest.TestCase):
    def test_only_a_whole_ascii_id_is_an_id(self):
        self.assertEqual(workshop_id("731604991"), "731604991")
        for bad in BAD:
            with self.subTest(bad=bad):
                self.assertIsNone(workshop_id(bad))

    def test_parity_calls_check_ids_whole(self):
        # The pinned contract's pattern is a search ("$" passes "731604991\n"): the client checks ids whole.
        from sharever_connect.social import SocialClient, SocialError
        client = SocialClient("https://sharever.test", lambda: "t")
        sent = []
        reply = {"worldId": "w", "mods": [{"id": "731604991\n", "enabled": True}, {"id": "839162288", "enabled": True}]}
        client._post = lambda path, body: sent.append(body) or reply
        doc = client.parity("worlds/get", {"worldId": "w"})
        self.assertEqual([item["id"] for item in doc["mods"]], ["839162288"])
        with self.assertRaises(SocialError):
            client.parity("worlds/update", {"worldId": "w", "expectedRevision": 1,
                                            "mods": [{"id": "731604991\n", "enabled": True}]})
        self.assertEqual(len(sent), 1, "an odd id is never sent")

    def test_paths_and_links_never_take_an_odd_id(self):
        from sharever_connect.views import mod_sheet, mods_host, world_mods, worlds
        engine = SimpleNamespace(folder="C:/nowhere", receipt=lambda mod_id: None)
        client = SimpleNamespace(_engine=lambda: engine, details={})
        self.assertIsNotNone(mod_sheet.installed_here(client, "731604991"))
        self.assertIsNone(mod_sheet.installed_here(client, "731604991\n"))
        self.assertIsNone(mod_sheet.installed_here(client, "..\\..\\x"))
        opened = []
        with mock.patch.object(mods_host.QDesktopServices, "openUrl", opened.append):
            mods_host.WhatChanged.open_notes("731604991\n")
            mods_host.WhatChanged.open_notes("731604991")
        self.assertEqual([url.toString() for url in opened][-1:],
                         ["https://steamcommunity.com/sharedfiles/filedetails/changelog/731604991"])
        self.assertTrue(all("\n" not in url.toString() and "%0A" not in url.toString() for url in opened))
        sheet = SimpleNamespace(item=SimpleNamespace(id="731604991\n"))
        with mock.patch.object(mod_sheet.QDesktopServices, "openUrl", opened.append):
            before = len(opened)
            mod_sheet.ModSheet.open_steam(sheet)
            self.assertEqual(len(opened), before)
        self.assertIsNone(world_mods.WorldModsTab.open_details(SimpleNamespace(call=None), "731604991\n", "x"))
        holder = QWidget()
        box = QVBoxLayout(holder)
        worlds.mod_links(box, [("731604991\n", "A"), ("²", "B"), ("731604991", "C")])
        self.assertEqual(box.count(), 1)
        holder.deleteLater()


if __name__ == "__main__":
    unittest.main()
