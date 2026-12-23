"""Every action on the Friends page, clicked the way a mouse clicks it (build11: the "…" buttons did nothing).
A fake client only: each click must reach the right call, open the right menu or dialog, or copy the right text."""

import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton

from sharever_connect.popover import MenuRow
from sharever_connect.views import friends as friends_view
from tests.test_friends import ALEX, BEA, CARL, CREW, REQ1, ScreenTests, WORLD


def click(widget):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(widget.width() // 2, widget.height() // 2))


class FriendsClickTests(ScreenTests):
    locals().update({n: None for n in dir(ScreenTests) if n.startswith("test_")})

    def setUp(self):
        self.copied = []
        copy = patch.object(friends_view, "copy_text", side_effect=self.copied.append)
        copy.start()
        self.addCleanup(copy.stop)

    def page(self):
        window = self.make_window()
        window.resize(1360, 900)
        view = self.open_friends(window)
        self.app.processEvents()
        return window, view

    def wait(self, ready, seconds=3):
        ended = time.monotonic() + seconds
        while time.monotonic() < ended and not ready():
            self.app.processEvents()
            time.sleep(0.002)
        return ready()

    def opened(self, menu):
        """The menu is open (its unfold run to the end) and shows its rows."""
        self.assertTrue(self.wait(lambda: menu.is_open()), "the menu opened")
        menu.motion.finish()
        self.app.processEvents()
        return {row.action.text(): row for row in menu.list.findChildren(MenuRow) if row.isVisible()}

    def calls_after(self, run):
        before = len(self.fake.calls)
        run()
        self.settle()
        return self.fake.calls[before:]

    # The "…" menus ------------------------------------------------------------------------------------
    def test_the_dots_on_a_friend_card_open_its_menu_and_every_item_works(self):
        window, view = self.page()
        card = view.board.cards[BEA]
        click(card.more)
        rows = self.opened(card.menu)
        self.assertEqual(list(rows), ["Copy Friday crew invite code", "Remove friend…", "Block…"])
        time.sleep(0.35)   # a press within 0.3 s of opening is taken as part of a double click
        click(card.more)   # a second click closes it
        self.assertTrue(self.wait(lambda: not card.menu.is_open()))
        expected = {"Copy Friday crew invite code": ("parity", "crews/invite"),
                    "Remove friend…": ("parity", "social/friend-remove"),
                    "Block…": ("parity", "social/block")}
        for words, call in expected.items():
            with self.subTest(words), patch.object(type(view), "confirm", return_value=True):
                click(card.more)
                rows = self.opened(card.menu)
                calls = self.calls_after(lambda: click(rows[words]))
                self.assertIn(call, [c[:2] for c in calls])
                self.wait(lambda: not card.menu.is_open())
        self.assertEqual(self.copied, ["a" * 32], "the crew code was copied")

    def test_invite_to_a_world_opens_the_world_list_and_invites(self):
        window, view = self.page()
        from sharever_connect.views.common import WORLDS
        window.views[WORLDS].web.worlds = [{"worldId": WORLD, "name": "test5", "role": "owner"}]
        card = view.board.cards[BEA]
        click(card.more)
        rows = self.opened(card.menu)
        click(rows["Invite to a world"])
        self.assertTrue(self.wait(lambda: getattr(view, "world_menu", None) is not None))
        worlds = self.opened(view.world_menu)
        calls = self.calls_after(lambda: click(worlds["test5"]))
        self.assertIn(("invite", WORLD, BEA), calls)

    def test_the_crew_and_member_dots_open_their_menus(self):
        window, view = self.page()
        click(view.tabs.tabs["crews"])
        self.settle()
        self.app.processEvents()
        dots = [b for b in view.crews_panel.findChildren(QPushButton)
                if b.accessibleName().startswith("More for") and b.isVisibleTo(view)]
        # The owner's own crew has nothing in its "…" now that it doesn't link out to sharever.app (build12):
        # no "…" at all. A member's still opens.
        self.assertEqual([b.accessibleName() for b in dots], ["More for Alex"])
        member_dots, = dots
        click(member_dots)
        rows = self.opened(member_dots.menu_)
        with patch.object(type(view), "confirm", return_value=True):
            calls = self.calls_after(lambda: click(rows["Remove from crew…"]))
        self.assertIn(("parity", "crews/kick", {"crewId": CREW, "userId": ALEX}), calls)

    # Buttons on the page -------------------------------------------------------------------------------
    def test_join_add_friend_copy_username_and_the_tabs(self):
        window, view = self.page()
        alex = view.board.cards[ALEX]
        with patch.object(type(view), "join") as join:
            click(alex.join)
        join.assert_called_once()
        self.assertEqual(join.call_args.args[0].user_id, ALEX)
        click(view.copy_name)
        self.assertEqual(self.copied, ["me"])
        click(view.add)
        self.assertTrue(self.wait(lambda: getattr(view, "add_dialog", None) is not None and view.add_dialog.isVisible()))
        view.add_dialog.close()
        for key in ("requests", "crews", "blocked", "friends"):
            with self.subTest(key):
                click(view.tabs.tabs[key])
                self.settle()
                self.assertEqual(view.tab, key)

    def test_requests_accept_decline_and_cancel(self):
        window, view = self.page()
        click(view.tabs.tabs["requests"])
        self.settle()
        panel = view.requests_panel
        calls = self.calls_after(lambda: click(self.buttons(panel, "Decline")[0]))
        self.assertIn(("respond", REQ1, False), calls)
        self.settle()
        click(view.tabs.tabs["requests"])
        self.settle()
        calls = self.calls_after(lambda: click(self.buttons(view.requests_panel, "Accept")[0]))
        self.assertIn(("respond", REQ1, True), calls)
        self.settle()
        calls = self.calls_after(lambda: click(self.buttons(view.requests_panel, "Cancel request")[0]))
        self.assertIn(("parity", "social/friend-remove"), [c[:2] for c in calls])

    def test_crews_copy_code_start_join_and_the_can_host_switch(self):
        window, view = self.page()
        click(view.tabs.tabs["crews"])
        self.settle()
        panel = view.crews_panel
        self.calls_after(lambda: click(self.buttons(panel, "Copy invite code")[0]))
        self.assertEqual(self.copied, ["a" * 32])
        cards = {card.accessibleName(): card for card in panel.findChildren(friends_view.ActionCard)}

        def type_and_accept(text):
            def run(dialog):
                dialog.findChild(QLineEdit).setText(text)
                return friends_view.Dialog.DialogCode.Accepted
            return run

        with patch.object(friends_view.Dialog, "exec", type_and_accept("Night")):
            calls = self.calls_after(lambda: click(cards["Start a crew"]))
        self.assertIn(("parity", "crews/create", {"name": "Night"}), calls)
        click(view.tabs.tabs["crews"])
        self.settle()
        cards = {card.accessibleName(): card for card in view.crews_panel.findChildren(friends_view.ActionCard)}
        with patch.object(friends_view.JoinCrewDialog, "exec", type_and_accept("A" * 32)):
            calls = self.calls_after(lambda: click(cards["Join with a code"]))
        self.assertIn(("join_crew", "a" * 32), calls)
        click(view.tabs.tabs["crews"])
        self.settle()
        switch = view.host_switch
        was = switch.isChecked()
        calls = self.calls_after(lambda: click(switch))
        self.assertEqual(view.host_switch.isChecked(), not was)   # the panel is built again after the change
        self.assertIn(("set_host_opt_out", was), calls)

    def test_unblock(self):
        window, view = self.page()
        click(view.tabs.tabs["blocked"])
        self.settle()
        calls = self.calls_after(lambda: click(self.buttons(view.blocked_panel, "Unblock")[0]))
        self.assertIn(("parity", "social/unblock", {"userId": CARL}), calls)

    def test_the_request_toast_buttons_and_the_bell(self):
        from PySide6.QtWidgets import QWidget
        from sharever_connect.components import ToastHost
        window, view = self.page()
        area = QWidget()
        area.resize(1200, 800)
        area.show()
        self.addCleanup(area.close)
        host = ToastHost(area)
        window.ctx.toast = lambda *args, **kwargs: host.show(*args, **kwargs)
        for words, accept in (("Decline", False), ("Accept", True)):
            with self.subTest(words):
                toast = friends_view.request_toast(window.ctx, self.feed, self.feed.friends.incoming[0])
                button_ = [b for b in toast.actions if b.text() == words][0]
                calls = self.calls_after(lambda: click(button_))
                self.assertIn(("respond", REQ1, accept), calls)
        window.show()
        self.app.processEvents()
        click(window.bell)
        self.assertTrue(self.wait(lambda: window.notes_panel.menu.is_open()), "the bell opens its panel")


if __name__ == "__main__":
    unittest.main()
