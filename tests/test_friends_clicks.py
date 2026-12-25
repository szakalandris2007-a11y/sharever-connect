"""Every action on the Friends page, clicked the way a mouse clicks it (build11: the "…" buttons did nothing).
A fake client only: each click must reach the right call, open the right menu or dialog, or copy the right text."""

import time
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QObject, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QWidget

from sharever_connect.popover import MenuRow
from sharever_connect.views import friends as friends_view
from sharever_connect.views.common import SETTINGS
from tests import test_friends   # by its module: a test class imported by name runs again here
from sharever_connect.views.undo import later
from tests.test_friends import ALEX, BEA, CARL, CREW, REQ1, WORLD


def click(widget):
    QTest.mouseClick(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(widget.width() // 2, widget.height() // 2))


class FriendsClickTests(test_friends.ScreenTests):
    locals().update({n: None for n in dir(test_friends.ScreenTests) if n.startswith("test_")})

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

    def undo_over(self, view):
        """The seconds of Undo are over: what waited is sent."""
        waiting = later(view.ctx)
        self.assertEqual(len(waiting.entries), 1, "one thing waits for its Undo")
        waiting.go(waiting.entries[0])

    def test_building_the_crews_never_opens_a_window_of_its_own(self):
        """A button shown before it had a place was a window for a moment, and that closed any open list or picker
        (found 25 Dec 2026: the world picture picker went away when the crews loaded)."""
        seen = []

        class Watch(QObject):
            def eventFilter(self, thing, event):
                if event.type() == QEvent.Type.Show and isinstance(thing, QWidget) and thing.isWindow():
                    seen.append(type(thing).__name__)
                return False

        window, view = self.page()
        watch = Watch()
        self.app.installEventFilter(watch)
        self.addCleanup(self.app.removeEventFilter, watch)
        view.show_tab("crews")
        view.redraw(force=True)
        self.app.processEvents()
        self.assertEqual(seen, [])

    # The "…" menus ------------------------------------------------------------------------------------
    def test_the_dots_on_a_friend_card_open_its_menu_and_every_item_works(self):
        window, view = self.page()
        card = view.board.cards[BEA]
        click(card.more)
        rows = self.opened(card.menu)
        self.assertEqual(list(rows), ["Copy Friday crew invite code", "Remove friend", "Block"])
        time.sleep(0.35)   # a press within 0.3 s of opening is taken as part of a double click
        click(card.more)   # a second click closes it
        self.assertTrue(self.wait(lambda: not card.menu.is_open()))
        expected = {"Copy Friday crew invite code": ("parity", "crews/invite"),
                    "Remove friend": ("parity", "social/friend-remove"),
                    "Block": ("parity", "social/block")}
        for words, call in expected.items():
            with self.subTest(words), patch.object(type(view), "confirm", side_effect=AssertionError("asked")):
                card = view.board.cards[BEA]
                click(card.more)
                rows = self.opened(card.menu)
                calls = self.calls_after(lambda: click(rows[words]))
                if words.startswith("Copy"):
                    self.assertIn(call, [c[:2] for c in calls])
                    self.wait(lambda: not card.menu.is_open())
                    continue
                self.assertEqual(calls, [], "nothing is sent while Undo can be pressed")
                self.assertNotIn(BEA, view.board.cards, "off the page at once")
                (_title, _body, _tone, actions, _ms), _more = self.toasts[-1]
                self.assertEqual([name for name, _run in actions], ["Undo"])
                actions[0][1]()                                          # Undo: back, and nothing was sent
                self.settle()
                self.assertIn(BEA, view.board.cards)
                self.assertNotIn(call, [c[:2] for c in self.fake.calls])
                card = view.board.cards[BEA]
                click(card.more)
                rows = self.opened(card.menu)
                click(rows[words])
                self.assertTrue(self.wait(lambda: later(view.ctx).entries))
                calls = self.calls_after(lambda: self.undo_over(view))
                self.assertIn(call, [c[:2] for c in calls])
                later(view.ctx).gone.clear()                             # the fake still lists them
                view.redraw(force=True)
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
        view.show_tab("crews")
        self.settle()
        self.app.processEvents()
        dots = [b for b in view.crews_panel.findChildren(QPushButton)
                if b.accessibleName().startswith("More for") and b.isVisibleTo(view)]
        # The members show once the crew is opened. The owner's own crew has Delete crew in its "…", nothing else.
        self.assertEqual([b.accessibleName() for b in dots], ["More for Friday crew"])
        crew = view.crew_cards[CREW]
        click(crew.crew_header)
        friends_view.Reveal.of(crew.crew_members).finish()
        crew_dots, member_dots = [b for b in view.crews_panel.findChildren(QPushButton)
                                  if b.accessibleName().startswith("More for") and b.isVisibleTo(view)]
        self.assertEqual(member_dots.accessibleName(), "More for Alex")
        click(crew_dots)
        rows = self.opened(crew_dots.menu_)
        self.assertEqual(list(rows), ["Delete crew"])
        with patch.object(type(view), "delete_crew") as delete:
            click(rows["Delete crew"])
            self.assertTrue(self.wait(lambda: delete.called))
        self.assertEqual(delete.call_args.args[0].crew_id, CREW)
        self.wait(lambda: not crew_dots.menu_.is_open())
        click(member_dots)
        rows = self.opened(member_dots.menu_)
        with patch.object(type(view), "confirm", side_effect=AssertionError("asked")):
            click(rows["Remove from crew"])
            self.assertTrue(self.wait(lambda: later(view.ctx).entries))
            calls = self.calls_after(lambda: self.undo_over(view))
        self.assertIn(("parity", "crews/kick", {"crewId": CREW, "userId": ALEX}), calls)

    # Buttons on the page -------------------------------------------------------------------------------
    def test_join_add_friend_copy_username_and_the_tabs(self):
        window, view = self.page()
        alex = view.board.cards[ALEX]
        with patch.object(type(view), "join") as join:
            click(alex.join)
        join.assert_called_once()
        self.assertEqual(join.call_args.args[0].user_id, ALEX)
        click(view.add)
        self.assertTrue(self.wait(lambda: getattr(view, "add_dialog", None) is not None and view.add_dialog.isVisible()))
        view.add_dialog.close()
        for key in ("requests", "crews", "friends"):
            with self.subTest(key):
                view.show_tab(key)
                self.settle()
                self.assertEqual(view.tab, key)

    def test_requests_accept_decline_and_cancel(self):
        window, view = self.page()
        self.assertEqual(self.calls_after(lambda: click(self.buttons(view.requests_panel, "No thanks")[0])), [])
        self.assertFalse(view.requests_panel.isVisibleTo(view))
        calls = self.calls_after(lambda: self.undo_over(view))
        self.assertIn(("respond", REQ1, False), calls)
        later(view.ctx).gone.clear()                             # the fake still lists it
        view.redraw(force=True)
        self.app.processEvents()
        calls = self.calls_after(lambda: click(self.buttons(view.requests_panel, "Accept")[0]))
        self.assertIn(("respond", REQ1, True), calls)
        self.settle()
        calls = self.calls_after(lambda: click(self.buttons(view.sent_panel, "Cancel")[0]))
        self.assertIn(("parity", "social/friend-remove"), [c[:2] for c in calls])

    def test_crews_copy_code_start_join_and_the_can_host_switch(self):
        window, view = self.page()
        view.show_tab("crews")
        self.settle()
        panel = view.crews_panel
        self.calls_after(lambda: click(self.buttons(panel, "Copy invite code")[0]))
        self.assertEqual(self.copied, ["a" * 32])

        def type_and_accept(text):
            def run(dialog):
                dialog.findChild(QLineEdit).setText(text)
                return friends_view.Dialog.DialogCode.Accepted
            return run

        with patch.object(friends_view.Dialog, "exec", type_and_accept("Night")):
            calls = self.calls_after(lambda: click(view.new_crew))
        self.assertIn(("parity", "crews/create", {"name": "Night"}), calls)
        view.show_tab("crews")
        self.settle()
        with patch.object(friends_view.JoinCrewDialog, "exec", type_and_accept("A" * 32)):
            calls = self.calls_after(lambda: click(view.join_code))
        self.assertIn(("join_crew", "a" * 32), calls)
        view.show_tab("crews")
        self.settle()
        switch = view.host_switch
        was = switch.isChecked()
        calls = self.calls_after(lambda: click(switch))
        self.assertEqual(view.host_switch.isChecked(), not was)   # the panel is built again after the change
        self.assertIn(("set_host_opt_out", was), calls)

    def test_settings_shows_the_same_switch_the_same_way_round(self):
        """24 Dec walk: Settings asked "Don’t host on my PCs" and Friends → Crews "Let my PCs host crew worlds":
        one setting, on in one place while off in the other."""
        window, view = self.page()
        view.show_tab("crews")
        self.settle()
        settings = window.views[SETTINGS]
        settings.refresh_crew_host()
        self.assertEqual(settings.crew_host.accessibleName(), view.host_switch.accessibleName())
        self.assertEqual(settings.crew_host_row.title.text(), settings.crew_host.accessibleName())
        was = view.host_switch.isChecked()
        self.assertEqual(settings.crew_host.isChecked(), was)
        calls = self.calls_after(lambda: settings.crew_host.click())
        self.assertIn(("set_host_opt_out", was), calls)
        self.assertEqual(settings.crew_host.isChecked(), not was)

    def test_unblock(self):
        window, view = self.page()
        blocked = test_friends.MenuAndRowTests.blocked_window(self, view)
        calls = self.calls_after(lambda: click(self.buttons(blocked, "Unblock")[0]))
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
        for words, accept in (("No thanks", False), ("Accept", True)):
            with self.subTest(words):
                toast = friends_view.request_toast(window.ctx, self.feed, self.feed.friends.incoming[0])
                button_ = [b for b in toast.actions if b.text() == words][0]
                calls = self.calls_after(lambda: click(button_))
                if not accept:
                    self.assertEqual(calls, [], "it waits for its Undo")
                    calls = self.calls_after(lambda: self.undo_over(view))
                self.assertIn(("respond", REQ1, accept), calls)
        window.show()
        self.app.processEvents()
        click(window.bell)
        self.assertTrue(self.wait(lambda: window.notes_panel.menu.is_open()), "the bell opens its panel")


if __name__ == "__main__":
    unittest.main()
