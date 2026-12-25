"""Host tools for a world running on a friend's PC (build13 feedback): owners and admins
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

    def test_broadcast(self):
        social, toasts = SaveSocial(), []
        tools = RemoteHostTools(("web", {"worldId": WORLD, "status": "running", "role": "owner",
                                         "hostName": "Bea's PC"}), social, social.call, lambda *a: toasts.append(a))
        self.addCleanup(tools.close)
        self.assertFalse(hasattr(tools, "save"), "sharever.app takes Save now only from the PC that runs it")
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
        hosting = SimpleNamespace(admin=lambda command, done: sent.append(done) or True,
                                  evidence=SimpleNamespace(world="island"),
                                  engine=SimpleNamespace(worlds={"island": SimpleNamespace(studio=False)}))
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


class LiveRightsTests(unittest.TestCase):
    """Kick, Ban and the message box on the Live tab: for a web world's owner and admins, as on its People tab."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def card(self, role, studio=True, problem=""):
        from types import SimpleNamespace
        from sharever_connect.ark_local_protocol import AdminAction
        from sharever_connect.views.common import WORLDS
        from sharever_connect.views.hosting import PlayersCard
        key = WORLD.replace("-", "")
        self.sent, self.toasts = [], []

        def admin(command, done):
            self.sent.append(command.action)
            listed = command.action is AdminAction.PLAYERS
            done([{"steamId": "76561190000000001", "name": "Anna"}] if listed else None, "" if listed else problem)
            return True

        self.summary = {"worldId": WORLD, **({"role": role} if role else {})}
        worlds = SimpleNamespace(web=SimpleNamespace(worlds=[self.summary]))
        ctx = SimpleNamespace(
            toast=lambda *a: self.toasts.append(a), window=SimpleNamespace(views={WORLDS: worlds}),
            hosting=SimpleNamespace(admin=admin, evidence=SimpleNamespace(world=key),
                                    engine=SimpleNamespace(worlds={key: SimpleNamespace(studio=studio)})))
        card = PlayersCard(ctx)
        self.addCleanup(card.close)
        card.set_running(True, 1)   # one plays: it asks who by itself
        return card

    @staticmethod
    def shown(card):
        from PySide6.QtWidgets import QPushButton
        return {b.text() for b in card.findChildren(QPushButton) if b.isVisibleTo(card)}

    def test_owner_admin_and_a_local_world_have_them_all(self):
        for role, studio in (("owner", True), ("admin", True), (None, False)):
            with self.subTest(role=role):
                card = self.card(role, studio)
                self.assertEqual(self.shown(card), {"Kick", "Ban", "Send"})
                self.assertFalse(card.why.isVisibleTo(card))

    def test_another_role_or_an_unknown_one_sees_who_plays_and_why_that_is_all(self):
        from sharever_connect.ark_local_protocol import AdminAction
        from sharever_connect.views.hosting import MANAGE_OTHER, MANAGE_UNKNOWN
        for role, why in (("player", MANAGE_OTHER), (None, MANAGE_UNKNOWN)):
            with self.subTest(role=role):
                card = self.card(role)
                self.assertEqual(self.shown(card), set())
                self.assertEqual((card.why.text(), card.why.isVisibleTo(card)), (why, True))
                self.assertEqual([p["name"] for p in card.players], ["Anna"])
                card.message.setText("Hello")
                card.broadcast()
                card.act({"steamId": "76561190000000001", "name": "Anna"}, AdminAction.BAN)
                self.assertEqual(self.sent, [AdminAction.PLAYERS])

    def test_the_buttons_come_once_the_role_is_known_and_the_list_stays(self):
        card = self.card(None)
        self.summary["role"] = "admin"
        card.set_running(True, 1)
        self.app.processEvents()
        self.assertEqual(self.shown(card), {"Kick", "Ban", "Send"})
        self.assertEqual([p["name"] for p in card.players], ["Anna"])

    def test_no_answer_says_so_and_keeps_the_message(self):
        from sharever_connect.ark_local_protocol import UNANSWERED
        card = self.card("owner", problem=UNANSWERED)
        card.message.setText("Hello")
        card.broadcast()
        self.assertEqual(self.toasts, [("No answer from ARK", UNANSWERED, "warning")])
        self.assertEqual((card.message.text(), card.send.isEnabled()), ("Hello", True))

    def test_a_ban_here_leaves_its_name_for_the_banned_list(self):
        from unittest.mock import MagicMock, patch
        from sharever_connect.ark_local_protocol import UNANSWERED, AdminAction
        from sharever_connect.views import hosting
        anna = {"steamId": "76561190000000001", "name": "Anna"}
        for problem, noted in (("", 1), (UNANSWERED, 1), ("The server is off.", 0)):
            card, history = self.card("owner", problem=problem), MagicMock()
            with self.subTest(problem), patch.object(hosting, "confirm", return_value=True), \
                    patch("sharever_connect.views.world_page.player_history", return_value=history):
                card.act(anna, AdminAction.BAN)
            self.assertEqual(history.banned.call_count, noted)


if __name__ == "__main__":
    unittest.main()
