"""Smoke: every page and every Settings group opens at three window sizes with normal, empty and odd data, with
no Python error anywhere (slots, timers, paint) and no Qt warning. After the build9 Settings crash, which only
real data showed."""

import unittest
from dataclasses import replace

from PySide6.QtCore import QtMsgType, qInstallMessageHandler

from sharever_connect import crash_guard
from sharever_connect.views.common import DIAGNOSTICS, FRIENDS, HELP, HOME, HOSTING, SETTINGS, SUPPORT, WORLDS
from tests import test_ui
from tests.test_settings_crash import Base

ODD = "Ünïcödé 🦖 " + "A very long world name that goes on " * 6 + "W" * 120
ODD_WORLDS = (test_ui.World("odd", "", ODD, "x", True), test_ui.World("", "SomeUnknownMap_WP", "", "x"),
              test_ui.World("emoji", "Ragnarok", "🦖🦕" * 30, "x"))
DATA = {
    "normal": dict(evidence=test_ui.LIVE),
    "empty": dict(evidence=test_ui.IDLE, worlds=()),
    "odd": dict(evidence=replace(test_ui.LIVE, world="odd", map="", players=None), worlds=ODD_WORLDS),
}
SIZES = ((800, 600), (1360, 900), (2560, 1440))   # 800 x 600: the smallest window (v7 art check)
PAGES = (HOME, WORLDS, HOSTING, SETTINGS, DIAGNOSTICS, SUPPORT, HELP, FRIENDS)
QUIET = ("propagateSizeHints", "QFont::setPointSize", "Unable to set geometry",   # Windows-only noise, not ours
         "This plugin does not support raise()", "This plugin does not support grabbing the keyboard")   # offscreen only


class SmokeTests(Base):
    def setUp(self):
        self.guard = crash_guard.CrashGuard().install()
        self.addCleanup(self.guard.uninstall)
        self.warnings = []
        previous = qInstallMessageHandler(self.qt)
        self.addCleanup(qInstallMessageHandler, previous)

    def qt(self, kind, _context, message):
        if kind in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
            if not any(part in message for part in QUIET):
                self.warnings.append(message)

    def open(self, data):
        from sharever_connect.social import Friends, Person
        from sharever_connect.social_qt import SocialModel
        from tests.test_friends import FakeSocialClient, session
        fake = FakeSocialClient()
        social = SocialModel(fake, session())
        self.addCleanup(social.close)
        window = self.make(data["evidence"], worlds=data.get("worlds", test_ui.WORLD_LIST), social=social)
        window.guide.close_guide()
        # Friends with normal, no and odd people (held as if read; the fake answers any later read the same).
        feed = window.friends_feed
        feed.stop()
        if data.get("worlds") == ():
            fake.state, fake.crew_list = Friends(), ()
        elif data.get("worlds") is ODD_WORLDS:
            fake.state = Friends(tuple(Person(person.user_id, ODD, ODD[:40], presence=person.presence)
                                       for person in fake.state.friends), fake.state.incoming, fake.state.outgoing)
        feed._took_friends(fake.state)
        social.crews = fake.crew_list
        feed.profile = dict(fake.answers["account/profile"])
        return window

    def test_every_page_and_group_opens_cleanly(self):
        for name, data in DATA.items():
            for size in SIZES:
                with self.subTest(data=name, size=size):
                    window = self.open(data)
                    window.resize(*size)
                    self.pump(4)
                    for index in PAGES:
                        window.open_view(index)
                        window.page_enter.tween.finish()
                        self.pump(4)
                        scroll = window.stack.currentWidget()
                        self.assertLessEqual(scroll.widget().width(), scroll.viewport().width() + 1, f"page {index}")
                        window.grab()   # paints every visible part
                    settings = window.views[SETTINGS]
                    window.open_view(SETTINGS)
                    for group in settings.groups.values():
                        group.set_expanded(True)
                        self.pump(2)
                    self.pump(8)
                    window.grab()
                    for group in settings.groups.values():
                        group.set_expanded(False)
                    self.pump(8)
                    window.hide()
                    self.assertEqual(self.guard.errors, 0, "a Python error happened (see the log above)")
                    self.assertEqual(self.warnings, [], "Qt warned")

    def popups(self, window):
        """Every popup in the window: the top bar's, the status pill's, every world's ⋯ and every select."""
        from PySide6.QtWidgets import QPushButton
        from sharever_connect.theme import Select
        found = [window.more_menu, window.account_menu, window.bell_menu,
                 lambda: window.views[HOME].connection.open_panel()]
        for page in (WORLDS, SETTINGS):
            for control in window.views[page].findChildren(QPushButton):
                if getattr(control, "popup_menu", None) is not None:
                    found.append(control.popup_menu)
            for select in window.views[page].findChildren(Select):
                found.append(select)
        return found

    def picker(self, window):
        """The world picture picker, opened under the first world's picture (when this window keeps pictures)."""
        from sharever_connect.views.picture_picker import open_picker
        from sharever_connect.components import Emblem
        worlds = window.views[WORLDS]
        for emblem in worlds.findChildren(Emblem):
            if emblem.world:
                return open_picker(window, emblem.world, emblem)
        return None

    def test_every_popup_and_menu_opens_and_closes_cleanly(self):
        from sharever_connect.theme import Select
        for name, data in DATA.items():
            for size in SIZES:
                with self.subTest(data=name, size=size):
                    window = self.open(data)
                    window.resize(*size)
                    self.pump(4)
                    for index in (WORLDS, SETTINGS):
                        window.open_view(index)
                        window.page_enter.tween.finish()
                        self.pump(3)
                    for item in self.popups(window):
                        if isinstance(item, Select):
                            item.showPopup()
                            popup = item.popup_list()
                        elif callable(item) and not hasattr(item, "open"):
                            popup = item()
                        else:
                            popup = item
                            popup.open()
                        popup.motion.finish()
                        self.pump(1)
                        window.grab()
                        self.assertTrue(window.rect().contains(popup.geometry()), popup.objectName())
                        popup.close_popup()
                        popup.motion.finish()
                        self.assertEqual(popup.state, "closed")
                    picker = self.picker(window)
                    if picker is not None:
                        self.pump(2)
                        window.grab()
                        picker.close()
                        self.pump(2)
                    window.hide()
                    self.assertEqual(self.guard.errors, 0, "a Python error happened (see the log above)")
                    self.assertEqual(self.warnings, [], "Qt warned")


if __name__ == "__main__":
    unittest.main()
