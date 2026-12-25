"""A mod list's or a world's Steam collection (views/collection_link.py): only its owner gets the button, only once
sharever.app stores the link (the reply has ``collectionId``), and what the collection lacks is said before saving."""
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import mods_api
from sharever_connect.components import Dialog
from sharever_connect.social import COLLECTION_REFUSED, _REQUESTS, SocialClient, SocialError, message
from sharever_connect.social_qt import PARITY_ERRORS
from sharever_connect.views import collection_link as link
from sharever_connect.views.world_mods import WorldModsTab
from tests.fake_parity_server import FakeParityServer
from tests.test_mods_lists_boards import Boards, Provider
from tests.test_mods_page import PRIMAL, S_PLUS, now
from tests.test_world_mods_tab import EDITABLE
from tests.test_world_settings_tab import WORLD, FakeSocial

COLLECTION = "900000001"
URL = "https://steamcommunity.com/sharedfiles/filedetails/?id=" + COLLECTION


class DialogTests(unittest.TestCase):
    MODS = (("731604991", "Structures Plus"), ("839162288", "Primal Fear"))

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.enterContext(mock.patch.object(link, "read_later", now))
        self.sent, self.error, self.saved = [], "", []

    def dialog(self, found, current=None):
        def send(number, done):
            self.sent.append(number)
            done(self.error)

        self.parent = QWidget()
        dialog = link.CollectionLink(self.parent, self.MODS, current, Provider(collections=found), send,
                                     self.saved.append)
        self.addCleanup(self.parent.deleteLater)
        return dialog

    def test_a_collection_with_every_mod_is_saved_at_once(self):
        dialog = self.dialog({COLLECTION: ["839162288", "731604991", "1404697612"]})
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.field.setText(URL)
        dialog.accept()
        self.assertEqual((self.sent, self.saved), ([COLLECTION], [COLLECTION]))
        self.assertEqual(dialog.result(), Dialog.DialogCode.Accepted.value)

    def test_missing_mods_are_named_and_saving_takes_a_second_press(self):
        dialog = self.dialog({COLLECTION: ["731604991"]})
        dialog.field.setText(URL)
        dialog.accept()
        self.assertEqual(self.sent, [])
        self.assertIn("1 mod isn’t in this collection: Primal Fear.", dialog.note.text.text())
        self.assertEqual(dialog.confirm_button.text(), "Save anyway")
        dialog.accept()
        self.assertEqual(self.sent, [COLLECTION])

    def test_another_link_is_checked_again(self):
        dialog = self.dialog({COLLECTION: ["731604991"], "900000002": ["731604991"]})
        dialog.field.setText(URL)
        dialog.accept()
        dialog.field.setText("900000002")
        self.assertEqual((dialog.note.text.text(), dialog.confirm_button.text()), ("", "Save link"))
        dialog.accept()
        self.assertEqual(self.sent, [], "the new link's missing mods are said first too")

    def test_what_is_no_collection_is_not_sent(self):
        dialog = self.dialog({})
        dialog.field.setText("my mods")
        dialog.accept()
        self.assertEqual((self.sent, dialog.note.text.text()), ([], link.NOT_A_COLLECTION))

    def test_a_collection_that_cannot_be_read_is_left_to_the_server(self):
        dialog = self.dialog({})
        dialog.field.setText(URL)
        dialog.accept()
        self.assertEqual(self.sent, [COLLECTION])

    def test_a_refusal_is_said_and_the_dialog_stays_usable(self):
        dialog = self.dialog({COLLECTION: ["731604991", "839162288"]})
        self.error = "Connect couldn’t reach Sharever."
        dialog.field.setText(URL)
        dialog.accept()
        self.assertEqual((self.saved, dialog.note.text.text()), ([], self.error))
        self.assertTrue(dialog.confirm_button.isEnabled() and dialog.field.isEnabled())

    def test_the_link_can_be_removed_only_when_there_is_one(self):
        self.assertTrue(self.dialog({}).remove.isHidden())
        dialog = self.dialog({}, current=COLLECTION)
        self.assertFalse(dialog.confirm_button.isEnabled(), "the same link is nothing to save")
        dialog.remove.click()
        self.assertEqual((self.sent, self.saved), ([None], [None]))


class ListTests(Boards):
    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(link, "read_later", now))
        self.enterContext(mock.patch("sharever_connect.workshop_search.provider", return_value=Provider(
            collections={COLLECTION: [S_PLUS.id, PRIMAL.id]})))
        self.server.collections[COLLECTION] = [S_PLUS.id, PRIMAL.id]

    def test_no_button_while_the_server_does_not_store_it(self):
        _made, screen = self.open_mine()
        self.assertNotIn(link.BUTTON, screen.tool_buttons)
        self.assertNotIn("modlists/collection", [path for path, _body in self.server.calls])

    def press(self, number):
        self.view.screen.tool_buttons[link.BUTTON].click()
        dialog = self.last(link.CollectionLink)
        if number:
            dialog.field.setText(number)
            dialog.accept()
        else:
            dialog.remove.click()
        return dialog

    def test_the_owner_saves_and_removes_the_link_and_no_new_revision_is_made(self):
        self.server.collections_live = True
        made, screen = self.open_mine()
        self.press(URL)
        self.assertEqual(self.server.calls[-1], ("modlists/collection", {"id": made.id, "collectionId": COLLECTION}))
        self.assertEqual((screen.full.collection_id, screen.full.revision), (COLLECTION, 1))
        self.press(None)
        self.assertIsNone(self.server.lists[made.id]["collectionId"])
        self.assertIsNone(screen.full.collection_id)

    def test_what_the_server_refuses_is_said_in_plain_words(self):
        self.server.collections_live = True
        made, screen = self.open_mine()
        self.assertEqual(self.press("900000002").note.text.text(), COLLECTION_REFUSED["not_a_public_collection"])
        self.server.steam_down = True
        self.assertEqual(self.press(URL).note.text.text(), COLLECTION_REFUSED["steam_unavailable"])
        self.assertIsNone(screen.full.collection_id)

    def test_only_your_own_list_has_the_button(self):
        self.server.collections_live = True
        _made, screen = self.open_mine()
        self.server.lists[screen.full.id]["owner"] = "friend"
        self.server.lists[screen.full.id]["visibility"] = "public"
        screen.loaded_list(self.api.get(screen.full.id))
        self.assertNotIn(link.BUTTON, screen.tool_buttons)


class WorldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, **extra):
        self.social = FakeSocial({"worlds/get": ({**EDITABLE, **extra}, None, None),
                                  "worlds/update": ({"revision": 6}, None, None)})
        tab = WorldModsTab(("web", {"worldId": WORLD}), self.social.call, lambda *a: None, lookup=lambda ids: {})
        self.addCleanup(tab.close)
        return tab

    def test_only_the_owner_of_a_world_whose_server_stores_it_gets_the_button(self):
        self.assertTrue(self.tab().link.isHidden())
        self.assertTrue(self.tab(collectionId=None, role="admin").link.isHidden())
        self.assertTrue(self.tab(collectionId=None, mods=[]).link.isHidden())
        self.assertFalse(self.tab(collectionId=None).link.isHidden())

    def test_the_link_goes_by_its_own_route(self):
        tab = self.tab(collectionId=None)

        def press(dialog):
            dialog.store(COLLECTION)
            return 1

        with mock.patch.object(Dialog, "exec", press):
            tab.link.click()
        self.assertEqual(self.social.calls[-1], ("worlds/collection", {"worldId": WORLD, "collectionId": COLLECTION}))
        self.assertEqual((tab.collection, tab.revision), (COLLECTION, 5))


class WireTests(unittest.TestCase):
    def client(self, **facts):
        site = FakeParityServer(later=True, **facts)
        site.worlds[WORLD] = {"worldId": WORLD}
        return site, SocialClient("https://site.example", lambda: "t" * 40, opener=site)

    def test_a_null_reaches_worlds_collection(self):
        site, client = self.client()
        client.parity("worlds/collection", {"worldId": WORLD, "collectionId": COLLECTION})
        self.assertEqual(site.worlds[WORLD]["collectionId"], COLLECTION)
        client.parity("worlds/collection", {"worldId": WORLD, "collectionId": None})
        self.assertIsNone(site.worlds[WORLD]["collectionId"])

    def test_a_refused_link_is_said_in_plain_words(self):
        _site, client = self.client()
        with self.assertRaises(SocialError) as refused:
            client.parity("worlds/collection", {"worldId": WORLD, "collectionId": "900000002"})
        self.assertEqual(message(refused.exception, "save it", PARITY_ERRORS),
                         COLLECTION_REFUSED["not_a_public_collection"])
        for error in (SocialError("invalid_request", 400, answer={"reason": "wrong_game"}),
                      SocialError("steam_unavailable", 503)):
            self.assertIn(message(error, "save it", PARITY_ERRORS), COLLECTION_REFUSED.values())

    def test_the_requests_take_digits_or_null_only(self):
        for good in (COLLECTION, None):
            self.assertTrue(_REQUESTS["worlds/collection"].is_valid({"worldId": WORLD, "collectionId": good}))
            self.assertTrue(mods_api.valid_request("modlists/collection", {"id": WORLD, "collectionId": good}))
        for bad in (URL, "12", 900000001, "9" * 13):
            self.assertFalse(_REQUESTS["worlds/collection"].is_valid({"worldId": WORLD, "collectionId": bad}))
            self.assertFalse(mods_api.valid_request("modlists/collection", {"id": WORLD, "collectionId": bad}))


if __name__ == "__main__":
    unittest.main()
