"""The top bar's Refresh (refresh_all): one press reads the worlds, friends, requests, crews and the profile once,
it shows that it runs and how it ended, one at a time with a rest between, and it keeps to the pause sharever.app
asks for. Fakes only: nothing reaches the network."""

import time

from PySide6.QtWidgets import QApplication

from sharever_connect.device_session import Connection, ConnectionState
from sharever_connect.refresh_all import NO_LINK, REST_S, SIGNED_OUT
from sharever_connect.social import SocialError
from sharever_connect.social_qt import SocialModel
from sharever_connect.views import refresh_feedback
from sharever_connect.views.common import WORLDS
from tests import test_ui
from tests.test_friends import FakeSocialClient, session


class RefreshAllTests(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def window(self, state=ConnectionState.CONNECTED):
        self.fake = FakeSocialClient()
        self.social = SocialModel(self.fake, session(state=state))
        self.addCleanup(self.social.close)
        window = self.make(test_ui.IDLE, social=self.social)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.device_session.connection = Connection(state, "")
        self.wait(lambda: False, 0.4)   # what a start reads by itself
        window.friends_feed.stop()      # and nothing on a timer while a test counts
        self.clock = [5000.0]
        window.refreshing.now = lambda: self.clock[0]
        self.shown = []
        real = window.toasts.show
        window.toasts.show = lambda title, body="", *a, **k: (self.shown.append((title, body)), real(title, body, *a, **k))[1]
        self.fake.calls.clear()
        return window

    def wait(self, ready, seconds=4):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not ready():
            QApplication.processEvents()
            time.sleep(0.004)
        return ready()

    def names(self):
        return sorted(call[1] if call[0] == "parity" else call[0] for call in self.fake.calls)

    def done(self, window):
        self.assertTrue(self.wait(lambda: not window.refreshing.feedback.running), "it ended")

    def test_one_press_reads_each_thing_once_and_says_so(self):
        window = self.window()
        button = window.refresh_button
        checks = []
        window.device_session.check_now = lambda: checks.append(1)
        self.assertEqual((button.accessibleName(), button.toolTip()), ("Refresh", "Refresh (F5)"))
        button.click()
        self.assertEqual((button.accessibleName(), button.isEnabled()), ("Refreshing…", False))
        self.assertTrue(window.refreshing.feedback.spinner.isVisible())
        self.assertFalse(window.refresh_page(), "one at a time")
        self.done(window)
        self.assertEqual(self.names(), ["account/profile", "crews", "friends", "worlds/list"])
        self.assertEqual(checks, [1])
        self.assertEqual((button.accessibleName(), button.icon_name, button.isEnabled()),
                         ("Updated just now", "Check", True))
        self.assertFalse(window.refreshing.feedback.spinner.isVisible())
        self.assertEqual(self.shown, [])
        window.refreshing.feedback._step()
        self.assertEqual((button.accessibleName(), button.toolTip(), button.icon_name),
                         ("Refresh", "Refresh (F5)", "Refresh"))

    def test_a_press_in_the_rest_reads_nothing_and_one_after_it_does(self):
        window = self.window()
        window.refresh_button.click()
        self.done(window)
        before = len(self.fake.calls)
        window.refresh_button.click()
        self.assertEqual(window.refresh_button.accessibleName(), "Updated just now")
        self.wait(lambda: False, 0.1)
        self.assertEqual(len(self.fake.calls), before)
        self.clock[0] += REST_S + 1
        window.refresh_button.click()
        self.done(window)
        self.assertEqual(len(self.fake.calls), 2 * before)

    def test_a_failure_is_said_on_screen_with_the_usual_words(self):
        window = self.window()
        self.fake.fail["friends"] = SocialError("network")
        window.refresh_button.click()
        self.done(window)
        self.assertEqual(window.refresh_button.icon_name, "Alert")
        (title, body), = self.shown
        self.assertEqual(title, "Couldn’t refresh")
        self.assertIn("Check your internet connection", body)
        self.assertIn("worlds/list", self.names(), "the rest was read all the same")

    def test_after_too_many_requests_nothing_is_sent_until_the_pause_is_over(self):
        for name in ("friends", ("parity", "worlds/list")):
            with self.subTest(name):
                window = self.window()
                self.fake.fail[name] = SocialError("rate_limited", 429)
                window.refresh_button.click()
                self.done(window)
                self.fake.calls.clear()
                self.clock[0] += REST_S + 5
                self.assertFalse(window.refresh_page())
                self.assertEqual(self.fake.calls, [])
                self.assertIn("Too many requests", self.shown[-1][1])
                self.retire(window)

    def test_signed_out_or_without_a_link_it_says_what_is_missing(self):
        for state, words in ((ConnectionState.NOT_CONNECTED, SIGNED_OUT), (ConnectionState.LOST, NO_LINK)):
            with self.subTest(state):
                window = self.window(state)
                self.assertFalse(window.refresh_page())
                self.assertEqual((self.fake.calls, self.shown[-1][1]), ([], words))
                self.assertEqual(window.refresh_button.accessibleName(), "Refresh")
                self.retire(window)

    def test_no_answer_gives_the_button_back(self):
        window = self.window()
        self.social.worker.submit(time.sleep, 1.0)   # everything waits behind it
        window.refresh_button.click()
        feedback = window.refreshing.feedback
        feedback.clock = lambda: time.monotonic() + refresh_feedback.LIMIT_MS
        feedback._step()
        self.assertFalse(feedback.running)
        self.assertTrue(window.refresh_button.isEnabled())
        self.assertIn("didn’t answer in time", self.shown[-1][1])
        self.wait(lambda: not self.social.busy)
        self.assertEqual(window.refresh_button.icon_name, "Alert", "the late answers change nothing")

    def test_a_read_on_its_way_is_waited_for_not_sent_twice(self):
        window = self.window()
        feed = window.friends_feed
        feed.read_friends()
        window.views[WORLDS].web.load()
        window.refresh_button.click()
        self.done(window)
        self.assertEqual(self.names().count("worlds/list"), 1)
        self.assertFalse(feed.reading)
        self.assertEqual(window.refresh_button.icon_name, "Check")

    def test_it_fits_the_narrowest_window_on_every_page_and_hides_while_signing_in(self):
        window = self.window()
        for width in (800, 1136, 1360):
            window.resize(width, 600)
            self.wait(lambda: False, 0.05)
            row = [window.search_field, window.refresh_button, window.bell, window.more_button]
            edges = [w.mapTo(window, w.rect().topLeft()).x() for w in row]
            for left, right, widget in zip(edges, edges[1:], row):
                self.assertLessEqual(left + widget.width(), right)
            self.assertLessEqual(edges[-1] + row[-1].width(), width)
            self.assertGreater(edges[0], window.badge.mapTo(window, window.badge.rect().topRight()).x())
        for index in range(window.stack.count()):
            window.stack.setCurrentIndex(index)
            self.assertTrue(window.refresh_button.isVisible())
        window.set_app_controls(False)
        self.assertFalse(window.refresh_button.isVisible())
