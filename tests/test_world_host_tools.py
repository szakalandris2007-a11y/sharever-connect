"""Host tools for a world running on a friend's PC (build13 feedback): owners and admins save it now or
message everyone through sharever.app; nobody else sees them, nor the PC that runs the world."""
import unittest

from PySide6.QtWidgets import QApplication

from sharever_connect.views.world_host import RemoteHostTools, running_elsewhere
from tests.test_world_settings_tab import WORLD, FakeSocial


class SaveSocial(FakeSocial):
    def __init__(self):
        super().__init__({})
        self.saves = []

    def request_world(self, world_id, action, callback):
        self.saves.append((world_id, action))
        callback("cmd", None)
        return True


class HostToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_who_sees_them(self):
        world = {"worldId": WORLD, "status": "running", "role": "admin"}
        self.assertTrue(running_elsewhere(("web", world), False))
        self.assertFalse(running_elsewhere(("web", world), True), "the host PC has its Live tab")
        self.assertFalse(running_elsewhere(("web", dict(world, role="player")), False))
        self.assertFalse(running_elsewhere(("web", dict(world, status="stopped")), False))
        self.assertFalse(running_elsewhere(("local", object()), False))
        self.assertFalse(running_elsewhere(None, False))

    def test_save_now_and_broadcast(self):
        social, toasts = SaveSocial(), []
        tools = RemoteHostTools(("web", {"worldId": WORLD, "status": "running", "role": "owner",
                                         "hostName": "Bea's PC"}), social, social.call, lambda *a: toasts.append(a))
        self.addCleanup(tools.close)
        tools.save.click()
        self.assertEqual(social.saves, [(WORLD, "save")])
        self.assertEqual(toasts[-1][0], "Saving the world")
        tools.message.setText("  Server   restarts soon  ")
        tools.send.click()
        path, body = social.calls[-1]
        self.assertEqual(path, "worlds/admin")
        self.assertEqual((body["action"], body["message"]), ("broadcast", "Server restarts soon"))
        self.assertGreaterEqual(len(body["idempotencyKey"]), 16)
        self.assertEqual(tools.message.text(), "")
        tools.send.click()
        self.assertEqual(len(social.calls), 1, "an empty message isn't sent")


    def test_a_message_is_sent_once_however_often_enter_is_pressed(self):
        social, toasts, held = SaveSocial(), [], []
        tools = RemoteHostTools(("web", {"worldId": WORLD, "status": "running", "role": "owner"}), social,
                                lambda path, body, then, action: held.append((path, body, then)) or True,
                                lambda *a: toasts.append(a))
        self.addCleanup(tools.close)
        tools.message.setText("Restart in five")
        tools.message.returnPressed.emit()
        tools.message.returnPressed.emit()
        tools.send.click()
        self.assertEqual(len(held), 1, "one broadcast while the first is on its way")
        held[0][2]({"ok": True}, None, None)
        self.assertEqual(toasts[-1][0], "Message sent")
        self.assertTrue(tools.send.isEnabled())

    def test_a_reply_after_the_page_was_rebuilt_is_left_alone(self):
        import shiboken6
        social, toasts, held = SaveSocial(), [], []
        tools = RemoteHostTools(("web", {"worldId": WORLD, "status": "running", "role": "owner"}), social,
                                lambda path, body, then, action: held.append(then) or True,
                                lambda *a: toasts.append(a))
        tools.message.setText("Hello")
        tools.send.click()
        shiboken6.delete(tools)
        held[0]({"ok": True}, None, None)   # no RuntimeError from a deleted button


class LocalPlayersTests(unittest.TestCase):
    """The Live tab's Message everyone, on the PC that runs the world."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_message_is_sent_once_however_often_it_is_sent(self):
        from types import SimpleNamespace
        from sharever_connect.views.hosting import PlayersCard
        sent = []
        hosting = SimpleNamespace(admin=lambda command, done: sent.append(done) or True)
        card = PlayersCard(SimpleNamespace(hosting=hosting, toast=lambda *a: None))
        self.addCleanup(card.close)
        card.message.setText("Saving in a minute")
        card.message.returnPressed.emit()
        card.send.click()
        self.assertEqual(len(sent), 1, "one broadcast while the first is on its way")
        self.assertFalse(card.send.isEnabled())
        sent[0](None, None)
        self.assertTrue(card.send.isEnabled())
        self.assertEqual(card.message.text(), "")


if __name__ == "__main__":
    unittest.main()
