"""A world's Mods tab (build13 feedback): add by ID or link, reorder, turn off, remove, up to 200, warnings,
and Save changes that sends the whole list at the world's revision; owners and admins only."""
import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect.views.mod_picker import MOD_LIMIT
from sharever_connect.views.world_mods import READ_ONLY, STALE, WorldModsTab, warnings
from sharever_connect.social_qt import PARITY_ERRORS
from tests.test_world_settings_tab import WORLD, FakeSocial

EDITABLE = {"worldId": WORLD, "revision": 5, "role": "owner", "canEdit": True,
            "mods": [{"id": "731604991", "label": "Structures Plus", "enabled": True},
                     {"id": "1404697612", "enabled": False}]}


class WorldModsTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, editable=EDITABLE, update=({"revision": 6}, None, None)):
        self.social = FakeSocial({"worlds/get": (dict(editable), None, None), "worlds/update": update})
        self.toasts = []
        tab = WorldModsTab(("web", {"worldId": WORLD}), self.social.call, lambda *a: self.toasts.append(a),
                           lookup=lambda ids: {i: f"Mod named {i}" for i in ids})
        self.addCleanup(tab.close)
        return tab

    def test_the_worlds_list_in_load_order_and_names_filled_in(self):
        tab = self.tab()
        self.assertEqual(tab.picker.value(), (("731604991", "Structures Plus", True),
                                              ("1404697612", "Mod named 1404697612", False)))
        self.assertFalse(tab.save.isEnabled(), "a name arriving is no change")

    def test_add_by_link_reorder_and_save_the_whole_list(self):
        tab = self.tab()
        tab.picker.field.setText("https://steamcommunity.com/sharedfiles/filedetails/?id=880871931")
        tab.picker.add_pasted()
        tab.picker.move("880871931", -1)
        tab.picker.toggle("1404697612", True)
        self.assertTrue(tab.save.isEnabled())
        tab.save.click()
        path, body = self.social.calls[-1]
        self.assertEqual(path, "worlds/update")
        self.assertEqual(body["expectedRevision"], 5)
        self.assertEqual([(m["id"], m["enabled"]) for m in body["mods"]],
                         [("731604991", True), ("880871931", True), ("1404697612", True)])
        self.assertEqual(tab.revision, 6)
        self.assertFalse(tab.save.isEnabled())
        self.assertEqual(self.toasts[-1][0], "Mods saved")

    def test_at_most_two_hundred(self):
        tab = self.tab(editable=dict(EDITABLE, mods=[]))
        tab.picker.field.setText(" ".join(str(10000 + i) for i in range(MOD_LIMIT + 5)))
        tab.picker.add_pasted()
        self.assertEqual(len(tab.picker.value()), MOD_LIMIT)
        self.assertIn("most a world can have", tab.warning.text())

    def test_warnings(self):
        self.assertEqual(warnings(()), [])
        self.assertIn("plain ARK", warnings((("1" * 6, "", False),))[0])
        self.assertIn("longer to start", warnings(tuple((str(10000 + i), "", True) for i in range(30)))[0])

    def test_stale_keeps_the_list(self):
        tab = self.tab(update=(None, PARITY_ERRORS["stale_revision"], "stale_revision"))
        self.social.replies["worlds/get"] = [(dict(EDITABLE, revision=8), None, None)]
        tab.picker.remove("731604991")
        tab.save.click()
        self.assertEqual(len(tab.picker.value()), 1)
        self.assertEqual(tab.revision, 8)
        self.assertEqual(tab.status.text(), STALE)

    def test_save_is_held_while_it_goes(self):
        held = []
        tab = self.tab()

        def slow(path, body, then, action):
            self.social.calls.append((path, dict(body)))
            held.append(then)
            return True
        tab.call = slow
        tab.picker.remove("731604991")
        tab.save.click()
        self.assertFalse(tab.save.isEnabled())
        tab.picker.changed.emit(tab.picker.value())   # an edit meanwhile
        self.assertFalse(tab.save.isEnabled(), "no second save while one is on its way")
        tab.save_changes()
        self.assertEqual(len(held), 1)
        held[0]({"revision": 6}, None, None)
        self.assertEqual(tab.revision, 6)

    def test_a_player_sees_the_list_only(self):
        tab = self.tab(editable=dict(EDITABLE, role="player", canEdit=False))
        self.assertEqual(tab.status.text(), READ_ONLY)
        self.assertFalse(tab.picker.isEnabled())
        self.assertFalse(tab.bar.isVisibleTo(tab))


if __name__ == "__main__":
    unittest.main()


class ModNamesTests(unittest.TestCase):
    """Mod names come from Steam on a thread, up to 20 s later: the list may be gone by then."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def run_lookup(self, fetch, delete_first):
        from unittest import mock
        import shiboken6
        from sharever_connect.views.mod_picker import ModPicker
        picker = ModPicker()
        errors = []

        class Now:   # the thread, run right here
            def __init__(self, target, **_kw):
                self.target = target

            def start(self):
                if delete_first:
                    shiboken6.delete(picker)
                try:
                    self.target()
                except Exception as error:   # what a real thread would print and lose
                    errors.append(error)

        with mock.patch("sharever_connect.views.mod_picker.threading.Thread", Now), \
                mock.patch("sharever_connect.client_mods.fetch_details", fetch):
            picker.ask_names(["731604991"])
        return errors

    def test_names_that_come_after_the_list_went_away_are_dropped_quietly(self):
        from types import SimpleNamespace
        found = lambda ids: {"731604991": SimpleNamespace(title="Structures Plus")}
        self.assertEqual(self.run_lookup(found, delete_first=True), [])

    def test_steam_failing_leaves_the_ids_unnamed_without_an_error(self):
        def down(ids):
            raise OSError("no network")
        self.assertEqual(self.run_lookup(down, delete_first=False), [])
