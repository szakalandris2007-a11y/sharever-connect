"""0.5.6: another world's mods, with their settings, into this one in one step."""

import unittest
from types import SimpleNamespace as NS

from PySide6.QtWidgets import QApplication, QDialog

from sharever_connect.views import copy_mods
from sharever_connect.views.copy_mods import CopyFromWorld, add_sections, lacking, mod_sections
from sharever_connect.views.world_mods import STALE, WorldModsTab
from tests.test_world_mods_tab import EDITABLE
from tests.test_world_settings_tab import WORLD, FakeSocial

OTHER = "7a2a1b4c-5d6e-4f70-8192-a3b4c5d6e7f8"
INI = ("[ServerSettings]\nXPMultiplier=2\n[StructuresPlus]\nPullRange=5\n; a note\nList=1\nList=2\n"
       "[/script/engine.gamesession]\nMaxPlayers=20\n[Ark Eternal]\nBoss=True\n")
SOURCE = {"worldId": OTHER, "revision": 9, "mods": [{"id": "880871931", "label": "Primal", "enabled": True},
                                                    {"id": "731604991", "label": "Structures Plus", "enabled": False},
                                                    {"id": "899987403", "label": "Off one", "enabled": False}],
          "iniOverrides": INI}


class SectionTests(unittest.TestCase):
    def test_only_the_mods_sections_and_every_line_as_it_is(self):
        self.assertEqual(mod_sections(INI), [("StructuresPlus", ("PullRange=5", "; a note", "List=1", "List=2")),
                                             ("Ark Eternal", ("Boss=True",))])
        self.assertEqual(mod_sections(None), [])

    def test_a_section_the_world_has_stays_as_it_is(self):
        mine = "[structuresplus]\nPullRange=1\n"
        self.assertEqual(lacking(mine, mod_sections(INI)), ("Ark Eternal",))
        self.assertEqual(add_sections(mine, mod_sections(INI)),
                         "[structuresplus]\nPullRange=1\n\n[Ark Eternal]\nBoss=True\n")
        self.assertEqual(add_sections("", mod_sections(INI)[1:]), "[Ark Eternal]\nBoss=True\n")
        self.assertEqual(add_sections(mine, ()), mine)


class CopyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, target=None, update=({"revision": 6}, None, None), source=SOURCE):
        target = dict(EDITABLE, iniOverrides="[StructuresPlus]\nPullRange=1\n") if target is None else target
        self.social = FakeSocial({"worlds/get": (target, None, None), "worlds/update": update})
        self.toasts = []
        web = NS(worlds=[{"worldId": WORLD, "name": "Here"}, {"worldId": OTHER, "name": "There"}])
        call = self.social.call
        menu = NS(ctx=NS(window=NS(views=[None, NS(web=web)]), social=NS(features=NS(overrides=True))))

        class Menu:
            ctx = menu.ctx

            def call(self, path, body, *rest):
                if body.get("worldId") == OTHER:
                    rest[0](source, None if source else "no", None)
                    return True
                return call(path, body, *rest)
        self.menu = Menu()
        tab = WorldModsTab(("web", {"worldId": WORLD}), self.menu.call, lambda *a: self.toasts.append(a),
                           lookup=lambda ids: {})
        self.addCleanup(tab.close)

        def accept(dialog):
            self.dialog = dialog
            self.assertFalse(dialog.confirm_button.isEnabled())
            dialog.rows[OTHER].click()
            return QDialog.DialogCode.Accepted if dialog.confirm_button.isEnabled() else QDialog.DialogCode.Rejected
        tab.ask = accept
        return tab

    def test_mods_and_settings_come_in_one_save_and_nothing_here_is_changed(self):
        tab = self.tab()
        self.assertFalse(tab.copy_mods.isHidden())
        self.assertTrue(tab.copy_from_world())
        self.assertNotIn(OTHER.lower(), [w.lower() for w in (WORLD,)])
        self.assertEqual(list(self.dialog.rows), [OTHER], "this world itself isn't offered")
        self.assertIn("Copies 2 mods and their settings. 1 mod already here stays as set.", self.dialog.what.text())
        self.assertEqual([path for path, _body in self.social.calls if path == "worlds/update"], [])
        tab.save.click()
        path, body = self.social.calls[-1]
        self.assertEqual(path, "worlds/update")
        self.assertEqual([(m["id"], m["enabled"]) for m in body["mods"]],
                         [("731604991", True), ("1404697612", False), ("880871931", True), ("899987403", False)])
        self.assertEqual(body["iniOverrides"], "[StructuresPlus]\nPullRange=1\n\n[Ark Eternal]\nBoss=True\n")
        self.assertFalse(tab.changed())
        self.assertEqual(tab.ini, body["iniOverrides"])

    def test_discard_leaves_the_settings_too(self):
        tab = self.tab()
        tab.copy_from_world()
        tab.discard_changes()
        self.assertFalse(tab.changed())
        tab.picker.toggle("1404697612", True)
        tab.save.click()
        self.assertNotIn("iniOverrides", self.social.calls[-1][1])

    def test_a_world_changed_meanwhile_keeps_its_own_newest_lines(self):
        tab = self.tab(update=(None, "stale", "stale_revision"))
        tab.copy_from_world()
        newest = "[Ark Eternal]\nBoss=False\n"
        self.social.replies["worlds/get"] = [(dict(EDITABLE, revision=8, iniOverrides=newest), None, None)]
        tab.save.click()
        self.assertEqual((tab.status.text(), len(tab.picker.value())), (STALE, 4))
        tab.save.click()
        self.assertEqual(self.social.calls[-2][1]["iniOverrides"] if self.social.calls[-1][0] == "worlds/get"
                         else self.social.calls[-1][1]["iniOverrides"], newest)

    def test_nothing_to_copy_and_a_world_that_cant_be_read(self):
        same = dict(EDITABLE, worldId=OTHER)
        self.assertFalse(self.tab(source=same).copy_from_world())
        self.assertEqual(self.dialog.what.text(), copy_mods.ALL_HERE)
        self.assertFalse(self.tab(source=None).copy_from_world())
        self.assertEqual(self.dialog.note.text.text(), copy_mods.CANT_READ)

    def test_never_more_than_a_world_can_have(self):
        many = dict(SOURCE, mods=[{"id": str(100000 + n), "enabled": True} for n in range(199)])
        self.assertFalse(self.tab(source=many).copy_from_world())
        self.assertIn("more than a world can have", self.dialog.note.text.text())

    def test_only_the_owner_sees_it(self):
        self.assertTrue(self.tab(target=dict(EDITABLE, role="admin", canEdit=False)).copy_mods.isHidden())


if __name__ == "__main__":
    unittest.main()
