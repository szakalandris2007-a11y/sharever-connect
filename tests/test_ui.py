"""Screen behavior with fake runtime objects. Runs offscreen on any OS."""

import threading
import time
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from sharever_connect.ark_hosting import Evidence, Phase
from sharever_connect.ark_join import JoinStage, JoinTarget
from sharever_connect.ark_worlds import World
from sharever_connect.components import Activity, apply_theme
from sharever_connect.estimates import Estimate
from sharever_connect.device_session import Connection, ConnectionState
from sharever_connect.game_discovery import Discovery, Installation
from sharever_connect.local import Diagnostics, Event, Paths, PreferencesStore
from sharever_connect.network_link import NetworkMember, NetworkStatus, WorldNetwork
from sharever_connect.server_preparation import RECEIPT, Progress
from sharever_connect.views import diagnostics as diagnostics_view
from sharever_connect.views.common import HOME, HOSTING, WORLDS
from sharever_connect.window import MainWindow
from tests import isolation


def NAVIGATION_PAGES(window):
    from sharever_connect.window import NAVIGATION
    return [item for item in NAVIGATION if item[0] in window.nav]


class Session:
    def __init__(self, state=ConnectionState.CONNECTED, account=None):
        self.connection = Connection(state, "Linked.")
        self.on_change = lambda connection: None
        self.device_name = "TEST-PC"
        self.account_display_name = account
        self.begin_pairing = MagicMock()
        self.cancel_pairing = MagicMock()


class Preparation(QObject):
    discovered = Signal(int, object)
    updated = Signal(object)
    finished = Signal(object, str)
    stored = Signal(bool, str)
    availability_changed = Signal()

    def __init__(self, root, ready):
        super().__init__()
        self.root = root
        root.mkdir(parents=True, exist_ok=True)
        if ready:
            (root / RECEIPT).write_text("{}")
        self.manual = []
        self.allow_steam_family_sharing = False
        self.inventory = Discovery((), (), (Installation("ARK: Survival Evolved", root, root / "a.exe", "client"),))
        self.busy = False
        self.can_prepare = lambda: True
        self.generation = 0
        self.cancel = threading.Event()

    def refresh(self):
        pass

    def save_paths(self):
        pass


class Hosting(QObject):
    changed = Signal()
    completed = Signal(object, str, bool)

    def __init__(self, evidence, worlds):
        super().__init__()
        self.evidence = evidence
        self.worlds = worlds
        self.busy = False
        self.ended_start = False
        self.joining = False
        self.join_stage = None
        self.join_target = None
        self.join_started = None
        self.web_progress = None
        self.web_notice = ""
        self.engine = MagicMock()
        self.engine.available_maps.return_value = ("TheIsland",)
        self.save = MagicMock()
        self.start = MagicMock(return_value=True)
        self.request_join = MagicMock()
        self.cancel_join = MagicMock()
        self.emergency_stop = MagicMock()
        self.snapshots = MagicMock(return_value=[])
        self.restore = MagicMock(return_value=True)
        self.go_back = MagicMock(return_value=True)
        self.players, self.poll = [], MagicMock()   # who plays, as ARK said at the last look
        self.allow_network_firewall = MagicMock(return_value=True)
        self.leave_friend = MagicMock()
        self.request_join_friend = MagicMock(return_value=True)

    def active(self):
        return bool(self.evidence.process_running)

    def players_here(self):
        return list(self.players) if self.evidence.players is not None else None


WORLD_LIST = (World("island", "TheIsland", "Island Crew", "x", True), World("duo", "ScorchedEarth_P", "Scorched Duo", "x"))
LIVE = Evidence(phase=Phase.PLAYING, process_running=True, world="island", map="TheIsland", players=3,
                query_verified=True, saved_at=time.time() - 240,
                reachability={"loopback": "ok", "lan": "ok", "tailscale": "unknown"},
                join_target=JoinTarget("island", "Island Crew", "TheIsland", 7777, 27015))
IDLE = Evidence(phase=Phase.STOPPED, process_running=False)

ANNA = NetworkMember("Anna", "connected", "direct", 38, 0, "good")
BEN = NetworkMember("Ben", "connected", "relay", 92, 0, "ok", ("relay",))
CARA = NetworkMember("Cara", "connected", "direct", 61, 2, "poor", ("packet_loss",))
FRIEND_WORLD = "6f1c3f8e-0000-4000-8000-000000000002"
OWN_WORLD = "6f1c3f8e-0000-4000-8000-000000000001"
FRIEND = JoinTarget(FRIEND_WORLD, "Bob's Ragnarok", "Ragnarok", 7777, 27015, remote=True)


def network(*worlds, firewall="ok", problem="", state="running"):
    return NetworkStatus(state=state, worlds=worlds, members=tuple(m for w in worlds for m in w.members),
                         problem=problem, firewall=firewall)


def hosted(*members, problem="", sessions=0, traffic="on"):
    return WorldNetwork("6f1c3f8e-0000-4000-8000-000000000001", "host", members, traffic, sessions, problem,
                        sum(m.state == "connected" for m in members))


def visited(*members, traffic="on", sessions=1):
    return WorldNetwork(FRIEND_WORLD, "guest", members, traffic, sessions, "",
                        sum(m.state == "connected" for m in members))


def with_network(evidence, status):
    return replace(evidence, network=status)


CREW_WORLDS = [
    ("6f1c3f8e-0000-4000-8000-000000000002", "Bob's Ragnarok", "Bob", True, "Ragnarok", (7777, 27015)),
    {"worldId": "6f1c3f8e-0000-4000-8000-000000000003", "name": "Anna's Island", "hostName": "Anna",
     "running": False, "map": "TheIsland", "ports": {"game": 7779, "query": 27016}},
]


def starting():
    return Evidence(phase=Phase.STARTING, process_running=True, world="island", map="TheIsland",
                    started_at=time.time() - 45, expected_start=Estimate(60, 120, False))


def settle_reads(app, longest=2.0):
    """Wait until the reads Connect does on threads (background.read_later) have arrived and been shown."""
    import time
    from sharever_connect import background, frame_clock
    end = time.monotonic() + longest
    while time.monotonic() < end:
        app.processEvents()
        if not background._running and not frame_clock.clock().waiting:
            app.processEvents()
            return
        time.sleep(0.005)


class ScreenTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def tearDown(self):
        # Widgets a test dropped are collected between tests (once its windows are closed: isolation.collect_after),
        # not by a garbage collection that happens to run inside Qt's event loop while one of them is getting an
        # event: about one full run in four ended in an access violation that way (0.4.9).
        isolation.collect_after()
        super().tearDown()

    def make(self, evidence, ready=True, state=ConnectionState.CONNECTED, account=None, folder=None, worlds=WORLD_LIST,
             social=None):
        folder = folder or Path(self.enterContext(TemporaryDirectory()))
        self.folder = folder
        # These screens are checked with Windows' animations on. A CI runner has them off (Windows then asks
        # for less motion, and moving bars stand still), so the PC's own setting never decides a test here.
        from unittest.mock import patch
        self.enterContext(patch("sharever_connect.platform.system_reduces_motion", return_value=False))
        # Nor does this PC's free memory: Start asks first when it is low (memory_precheck, tested on its own).
        self.enterContext(patch("sharever_connect.ark_hosting.memory_precheck", return_value=None))
        paths = Paths(folder)
        paths.create()
        self.log = Diagnostics(paths.logs / "connect.jsonl")
        self.addCleanup(self.log.close)
        self.hosting = Hosting(evidence, worlds)
        self.prep = Preparation(folder / "hosting", ready)
        tops_before = set(self.app.topLevelWidgets())   # see dispose: what this window adds on its own
        window = MainWindow(PreferencesStore(paths.state / "p.json"), self.log, device_session=Session(state, account),
                            preparation=self.prep, hosting=self.hosting, social=social)
        window._tops_before = tops_before
        self.addCleanup(self.retire, window, last=True)
        window.show()
        self.app.processEvents()
        self.notes = []
        window.ctx.notifier.noted.connect(self.notes.append)
        return window

    def retire(self, window, last=False):
        """Hide the window and its tray icon, then delete it (dispose). Runs once per window, at the test's end,
        or earlier when a test that makes many windows is done with one: a window kept until the end kept
        its timers, pages and models alive for nothing while the next ones were made and measured. ``last``: at
        the test's end, where one collection after all its clean-up frees everything (isolation.collect_after)."""
        import shiboken6
        if getattr(window, "_retired", False) or not shiboken6.isValid(window):
            return
        window._retired = True
        window.hide()
        window.tray.hide()
        self.dispose(window)
        if last:
            isolation.collect_after()
        else:
            isolation.give_back_heap()

    def dispose(self, window):
        """Delete the window, not only hide it: a full run made hundreds of windows whose timers kept firing
        into models and folders other tests had closed, and about one run in four ended in an access
        violation (0.4.9)."""
        from PySide6.QtCore import QEvent, QTimer
        # One-off timers already due (QTimer.singleShot(0, widget, work)) run first: one whose widget is deleted
        # before it fires never lets go of its work, and that work (a bound method, a lambda) held the whole
        # window alive for the rest of the run. Every later test's garbage collection walked all of them.
        self.app.processEvents()
        self.app.processEvents()
        for timer in window.findChildren(QTimer):
            timer.stop()
        # Its menus and popups have no parent until they open (popover.py), so deleting the window left them:
        # a full run kept 2300 of them, 12000 widgets in all, by the time the frame tests measured.
        before = getattr(window, "_tops_before", None)
        if before is not None:
            import shiboken6
            for widget in self.app.topLevelWidgets():
                if widget is not window and widget not in before and shiboken6.isValid(widget) \
                        and widget.parent() is None:
                    widget.deleteLater()
        window.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.app.processEvents()

    def kinds(self):
        return [note.kind for note in self.notes]

    def observe(self, evidence, times=2):
        self.hosting.evidence = evidence
        for _ in range(times):  # every poll repeats the same evidence
            self.hosting.changed.emit()
        self.app.processEvents()

    def buttons(self, widget, text):
        # A world card's "…" button has no words, only its name ("More for …", Mossort step 4).
        return [item for item in widget.findChildren(QPushButton) if item.text() == text
                or (text == "More" and not item.text() and item.accessibleName().startswith("More for "))]

    def offer_update(self, window, state="available", popup=False):
        from sharever_connect.updates import Update

        updates = window.ctx.updates
        if not popup:      # the windows here are shown: a real popup would wait for a click forever
            window.change_preference("update_later", "9.0.0")
        updates.update = Update("9.0.0", "https://sharever.app/x.msi", 1, "a" * 64)
        updates.state = state
        updates.file = self.folder / "x.msi" if state == "ready" else None
        updates.changed.emit()
        return updates

    def test_players_card_lists_kicks_and_messages_everyone(self):
        from sharever_connect.ark_local_protocol import AdminAction
        from sharever_connect.components import Dialog

        window = self.make(LIVE)
        sent = []

        def admin(command, callback):
            sent.append((command.action, command.argument))
            callback(None, "")
            return True

        self.hosting.admin, self.hosting.players = admin, [{"steamId": "76561198000000001", "name": "Anna"}]
        self.hosting.engine.worlds = {world.key: world for world in WORLD_LIST}   # a world of this PC's own
        self.observe(LIVE)
        card = window.views[HOSTING].roster
        window.open_view(HOSTING)
        self.app.processEvents()
        self.assertTrue(card.isVisibleTo(window.views[HOSTING]))
        self.assertEqual([player["name"] for player in card.players], ["Anna"], "who plays comes by itself")
        kick, = self.buttons(card, "Kick")
        with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Accepted):
            kick.click()
        self.assertIn((AdminAction.KICK, "76561198000000001"), sent)
        card.message.setText("  Server restarts   in 5 minutes ")
        card.send.click()
        self.assertEqual(sent[-1], (AdminAction.BROADCAST, "Server restarts in 5 minutes"))
        self.observe(IDLE)
        self.assertEqual(card.players, [])
        until = time.monotonic() + 3
        while card.isVisibleTo(window.views[HOSTING]) and time.monotonic() < until:
            self.app.processEvents()
        self.assertFalse(card.isVisibleTo(window.views[HOSTING]), "it folds away")

    def test_an_update_waits_until_the_world_is_stopped(self):
        from sharever_connect.components import Dialog

        window = self.make(LIVE)
        updates = self.offer_update(window)
        settings = window.views[3]
        self.assertIn("Update available (9.0.0)", settings.version.detail.text())
        update = self.buttons(settings, "Update now")
        self.assertEqual(len(update), 1)
        with patch.object(Dialog, "exec") as shown, patch.object(updates, "start_download") as download:
            update[0].click()
        download.assert_not_called()
        shown.assert_called_once()
        self.assertIn("Save and stop your world first", window.update_blocked())

    def test_an_updates_news_are_never_cut_in_a_small_window(self):
        """24 Dec walk: "Sharever Connect 0.5.3 · Update avail…" beside Update now and Check for updates."""
        window = self.make(IDLE)
        window.setMinimumSize(700, 350)
        window.resize(966, 527)
        window.open_view(3)
        settings = window.views[3]
        line = settings.version.detail
        for state in ("available", "downloading", "failed", "ready"):
            with self.subTest(state):
                self.offer_update(window, state)
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(line.isVisible())
                self.assertIn("9.0.0", line.text())
                self.assertGreaterEqual(line.width(), line.fontMetrics().horizontalAdvance(line.text()))

    def test_settings_always_offer_check_for_updates(self):
        window = self.make(IDLE)
        settings = window.views[3]
        updates = window.ctx.updates
        check = self.buttons(settings, "Check for updates")
        self.assertEqual(len(check), 1)
        self.assertTrue(check[0].isVisibleTo(settings))
        with patch.object(updates, "check", return_value=True) as asked:
            check[0].click()
        asked.assert_called_once()
        updates._checked_as("current")
        self.assertEqual(settings.version.detail.text(), "Up to date")
        updates._checked_as("checking")
        self.assertFalse(check[0].isEnabled())
        updates._checked_as("unpublished")
        self.assertTrue(check[0].isEnabled())
        self.offer_update(window)
        self.assertTrue(check[0].isVisibleTo(settings))   # round 2: it stays

    def test_an_update_closes_connect_and_installs(self):
        window = self.make(IDLE)
        updates = self.offer_update(window)
        with patch.object(updates, "start_download", return_value=True) as download:
            self.assertTrue(window.start_update())
        download.assert_called_once()
        with patch("sharever_connect.window.install_after_exit", return_value=True) as install, \
                patch.object(window, "finish_exit") as finish:
            self.offer_update(window, "ready")              # the download finished and checked out
        install.assert_called_once_with(self.folder / "x.msi", "a" * 64)
        finish.assert_called_once()
        self.assertFalse(window.update_requested)

    def test_a_new_version_asks_once_and_promises_nothing_is_lost(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.components import Dialog

        window = self.make(IDLE)
        window.show()
        shown = []

        def answer(dialog, result):
            def exec_(self_):
                shown.append((self_.heading.text(), self_.detail.text()))
                return result
            return exec_

        with patch.object(Dialog, "exec", answer(None, Dialog.DialogCode.Rejected)):
            self.offer_update(window, popup=True)
            QApplication.processEvents()
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0][0], "Sharever Connect 9.0.0 is ready")
        self.assertIn("settings stay", shown[0][1])
        self.assertEqual(window.preferences.update_later, "9.0.0")     # "Later": not asked again
        window.update_told = None
        with patch.object(Dialog, "exec", answer(None, Dialog.DialogCode.Accepted)):
            self.offer_update(window, popup=True)
            QApplication.processEvents()
        self.assertEqual(len(shown), 1)
        window.update_told = None
        window.change_preference("update_later", None)
        with patch.object(Dialog, "exec", answer(None, Dialog.DialogCode.Accepted)), \
                patch.object(window, "start_update") as start:
            self.offer_update(window, popup=True)
            QApplication.processEvents()
        start.assert_called_once()

    def test_live_world_is_summarized_everywhere(self):
        window = self.make(LIVE)
        home = window.views[0]
        self.assertEqual(home.world_title.text(), "Island Crew is running")   # design review: one line
        self.assertEqual(home.pill.text.text(), "Running")   # the facts line says who is playing
        self.assertTrue(home.world_meta.text().startswith("The Island · 3 playing · saved "))
        self.assertIn("Hosting Island Crew · 3 players", window.tray_status.text())
        self.assertEqual(window.nav[WORLDS].tag_text(), "Live")   # Worlds wears "Live" (no Hosting item: Mossort plan)
        self.assertNotIn(HOSTING, window.nav)
        hosting = window.views[HOSTING]
        self.assertRegex(hosting.glance.players.value.text(), r"^3( of \d+)? playing$")
        self.assertEqual(hosting.detail_values["Game port"].text(), "7777 UDP")
        self.assertEqual(hosting.detail_values["Listening on"].text().replace("\u00a0", " "),
                         "This PC ✓ · Home network ✓")   # no third-party network names
        self.assertIn("may still block them", hosting.detail_values["Listening on"].toolTip())
        host = self.buttons(window.views[WORLDS], "Start")
        self.assertEqual(len(host), 1)
        self.assertFalse(host[0].isEnabled())
        self.assertIn("One world can run at a time", host[0].toolTip())

    def test_stop_asks_first(self):
        window = self.make(LIVE)
        with patch("sharever_connect.views.hosting.confirm", return_value=False):
            window.views[HOSTING].stop.click()
        self.hosting.save.assert_not_called()
        with patch("sharever_connect.views.hosting.confirm", return_value=True):
            window.views[HOSTING].stop.click()
        self.hosting.save.assert_called_once_with(stop=True)

    def test_idle_world_can_be_hosted_from_worlds(self):
        window = self.make(IDLE)
        host = self.buttons(window.views[WORLDS], "Start")
        self.assertEqual(len(host), 2)
        self.assertTrue(host[0].isEnabled())
        host[0].click()
        self.hosting.start.assert_called_once_with("island", None, allow_steam_family_sharing=False)
        self.assertEqual(window.stack.currentIndex(), HOSTING)

    def test_unprepared_pc_points_to_server_files(self):
        window = self.make(IDLE, ready=False)
        home = window.views[0]
        self.assertEqual(home.primary.text(), "Get this PC ready")
        home.primary.click()
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        self.assertTrue(window.views[HOSTING].prepare.isVisibleTo(window.views[HOSTING]))
        for button in self.buttons(window.views[WORLDS], "Start"):
            self.assertFalse(button.isEnabled())

    def test_hiding_the_setup_card_folds_it_away(self):
        from PySide6.QtTest import QTest
        from sharever_connect.components import CLOSE_MS
        window = self.make(IDLE, state=ConnectionState.NOT_CONNECTED)
        window.guide.hide()
        window.show()
        home = window.views[0]
        self.app.processEvents()
        with patch("sharever_connect.components.reduces_motion", return_value=False):
            home.setup.hide_button.click()
            home.refresh()  # a refresh mid-fold doesn't snap it shut
            self.assertFalse(home.setup.isHidden())
            self.assertTrue(home.setup._reveal.running)
            self.assertTrue(home.link_card.isVisibleTo(home))  # the pairing card doesn't wait for it
            QTest.qWait(CLOSE_MS + 150)
        self.assertTrue(home.setup.isHidden())
        self.assertEqual(home.setup.maximumHeight(), 16_777_215)

    def test_unlinked_pc_shows_pairing_on_home(self):
        window = self.make(IDLE, state=ConnectionState.NOT_CONNECTED)
        home = window.views[0]
        # The setup card's first step covers linking; the big pairing card returns once it is hidden.
        self.assertTrue(home.setup.isVisibleTo(home))
        self.assertFalse(home.link_card.isVisibleTo(home))
        home.setup.hide_button.click()
        home.refresh()
        self.assertTrue(home.link_card.isVisibleTo(home))
        self.assertEqual(home.connection.text.text(), "Not signed in")   # the link's state: Home's header pill
        self.assertEqual(window.account_detail.text(), "Offline")
        home.link_card.link.click()
        window.ctx.device.session.begin_pairing.assert_called_once()

    def test_linked_account_name_is_shown_as_plain_text(self):
        window = self.make(IDLE, account="Zoë")
        self.assertEqual(window.account_title.text(), "Zoë")
        self.assertIn("Signed in as Zoë", window.views[0].account.detail.text())
        self.assertIn("Signed in as Zoë", window.views[0].link_card.detail.text())
        plain = self.make(IDLE)
        self.assertEqual(plain.account_title.text(), "Sharever account")   # never the PC's name (Mossort plan)
        self.assertNotIn("Signed in", plain.views[0].account.detail.text())

    def test_sidebar_and_pages_draw_cleanly(self):
        window = self.make(IDLE, account="Tester")
        # The top bar's ☰ button (Mossort step 4: the menu Help's words point to as "☰").
        self.assertEqual(window.more_button.accessibleName(), "Menu")
        # The account chip has room for both lines, so the name and the status never overlap.
        self.assertGreaterEqual(window.account.minimumHeight(),
                                window.account_title.sizeHint().height() + window.account_detail.sizeHint().height())
        # 240 Hz scrolling (the owner, 16 Dec): every page is opaque plain canvas, the same colour the backdrop
        # paints under the page stack, so Qt scrolls it by moving pixels and no seam or streak shows.
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QColor, QPalette
        canvas = QColor("#09090B")
        for index in range(window.stack.count()):
            page = window.stack.widget(index).widget()
            self.assertTrue(page.autoFillBackground(), index)
            self.assertEqual(page.palette().color(QPalette.ColorRole.Window), canvas, index)
        root = window.root
        picture = root.render_background().toImage()
        ratio = picture.devicePixelRatio()
        inside = window.stack.mapTo(root, QPoint(window.stack.width() // 2, window.stack.height() // 2))
        self.assertEqual(picture.pixelColor(round(inside.x() * ratio), round(inside.y() * ratio)), canvas)
        # One surface since 20 Dec (the owner, maximized: the sidebar was another colour than the pages): the
        # sidebar is the canvas too, to the pixel. This line used to want a glow there, and passed only on the
        # dither's noise in a canvas-to-canvas gradient.
        corner = window.sidebar.mapTo(root, QPoint(4, 4))
        self.assertEqual(picture.pixelColor(round(corner.x() * ratio), round(corner.y() * ratio)), canvas,
                         "one surface: the sidebar is the canvas")

    def test_the_sidebar_order_is_home_worlds_mods_friends_games(self):
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication
        from sharever_connect.window import NAV_NAMES
        window = self.make(IDLE, account="Tester")
        window.guide.close_guide()
        window.show()
        QApplication.processEvents()
        shown = sorted((control.mapTo(window, QPoint(0, 0)).y(), NAV_NAMES[page])
                       for page, control in window.nav.items() if control.isVisible() and page in NAV_NAMES)
        # where you play first (the 0.5.0 design note), then Settings in the lower group
        self.assertEqual([name for _y, name in shown], ["Home", "Worlds", "Mods", "Friends", "Settings"])

    def test_a_clicked_button_never_keeps_focus(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QAbstractButton, QApplication
        window = self.make(IDLE, account="Tester")
        window.guide.close_guide()
        window.show()
        QApplication.processEvents()
        buttons = [window.nav[page] for page, _ in NAVIGATION_PAGES(window)] + [window.account]
        for control in buttons:
            QTest.mouseClick(control, Qt.MouseButton.LeftButton)
            QApplication.processEvents()
            self.assertNotIsInstance(QApplication.focusWidget(), QAbstractButton, control.text())
            self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus)
            if window.account_menu.isVisible():
                window.account_menu.close()
        for view in window.views:
            for control in view.findChildren(QAbstractButton):
                self.assertEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus, control.text())
        window.close()

    def test_every_question_mark_opens_a_short_card(self):
        from PySide6.QtTest import QTest
        from sharever_connect.components import Hint
        window = self.make(IDLE, account="Tester")
        window.guide.close_guide()
        window.show()
        QApplication.processEvents()
        marks = [mark for view in window.views for mark in view.findChildren(Hint)]
        self.assertTrue(marks)
        waiting = [mark for mark in marks if not mark.tip_text.strip()]      # filled when their part has something to say
        shown = [(mark.parentWidget().objectName(), type(mark.parentWidget()).__name__, getattr(mark.parentWidget(), "words", "")) for mark in waiting if not mark.isHidden()]
        self.assertEqual(shown, [], "a ? without words is never shown")
        marks = [mark for mark in marks if mark not in waiting]
        for mark in marks:
            tip = mark.open_tip(popup=True)
            self.assertEqual(tip.words.text(), mark.tip_text)
            self.assertLessEqual(tip.words.maximumWidth(), 280)
            QTest.keyClick(tip, Qt.Key.Key_Escape)           # Esc closes it
            QApplication.processEvents()
            self.assertIsNone(mark.tip)
        mark = marks[0]
        QTest.mouseClick(mark, Qt.MouseButton.LeftButton)     # a click opens it as well
        self.assertIsNotNone(mark.tip)
        self.assertTrue(mark.tip.popup)
        mark.close_tip()
        window.close()

    def test_diagnostics_reads_only_allowlisted_events(self):
        window = self.make(IDLE)
        self.log.record(Event.DEVICE_CONNECTED)
        self.log.sink.flush()
        events = diagnostics_view.recent_events(Path(self.log.sink.baseFilename))
        self.assertTrue(events[0][1].startswith("This PC connected to Sharever"))   # repeats collapse to ×N
        view = window.views[4]
        view.refresh()
        self.assertIn("This PC connected to Sharever", " ".join(row.words.text() for row in view.event_rows))
        view.copy_report()
        report = QApplication.clipboard().text()
        self.assertIn("Sharever Connect", report)
        self.assertNotIn(str(self.prep.root), report)

    def test_a_start_under_way_never_shows_the_review_note_or_attention(self):
        from sharever_connect.command_worker import NEEDS_REVIEW
        window = self.make(starting())
        self.hosting.web_notice = NEEDS_REVIEW          # the last web command's end is unknown yet
        window.open_view(HOSTING)
        self.app.processEvents()
        hosting = window.views[HOSTING]
        hosting.refresh()
        self.assertEqual(hosting.message.text(), "", "the steps above say it")
        self.no_steps_above(hosting)
        self.assertNotIn("couldn’t confirm", hosting.message.text())
        self.assertIn("Loading", hosting.message.text())

    def no_steps_above(self, hosting):
        """Live on its own: while a start's steps stand above it, they say how it goes."""
        self.assertTrue(hosting.bar_above)
        self.assertFalse(hosting.activity.isVisible() or hosting.eta.text())
        hosting.set_bar_above(False)

    def test_with_windows_animations_off_the_bar_stands_still(self):
        from unittest.mock import patch
        window = self.make(starting())
        with patch("sharever_connect.platform.system_reduces_motion", return_value=True):
            window.open_view(HOSTING)
            self.app.processEvents()
            hosting = window.views[HOSTING]
            self.no_steps_above(hosting)
            self.app.processEvents()
        self.assertTrue(hosting.activity.isVisible())
        self.assertFalse(hosting.activity.timer.isActive())   # reduced motion: no animation timer
        self.assertIn("Usually ready in 1–2 min", hosting.eta.text())

    def test_starting_world_shows_eta_and_moving_bar(self):
        window = self.make(starting())
        window.open_view(HOSTING)
        self.app.processEvents()
        hosting = window.views[HOSTING]
        self.no_steps_above(hosting)
        text = hosting.eta.text()
        self.assertIn("Usually ready in 1–2 min", text)
        self.assertRegex(text, r"0:4[456] elapsed")
        self.assertTrue(hosting.activity.isVisible())
        self.assertTrue(hosting.activity.timer.isActive())
        self.assertTrue(hosting.tick.isActive())
        window.open_view(HOME)
        self.app.processEvents()
        self.assertFalse(hosting.tick.isActive())
        self.assertFalse(hosting.activity.timer.isActive())
        home = window.views[HOME]
        self.assertIn("Usually ready in", home.eta.text())
        self.assertTrue(home.tick.isActive())
        window.hide()
        self.app.processEvents()
        self.assertFalse(any(bar.timer.isActive() for bar in window.findChildren(Activity)))
        self.assertFalse(home.tick.isActive())

    def test_join_in_progress_counts_up(self):
        window = self.make(LIVE)
        self.hosting.joining = True
        self.hosting.join_stage = JoinStage.IN_GAME
        self.hosting.join_target = LIVE.join_target
        self.hosting.join_started = time.monotonic() - 30
        window.open_view(HOSTING)
        self.hosting.changed.emit()
        self.app.processEvents()
        hosting = window.views[HOSTING]
        self.assertTrue(hosting.way.isVisible(), "what to press in ARK, on pictures")
        self.assertRegex(hosting.join_elapsed.text(), r"0:(29|30|31) since you pressed Join world")
        self.assertFalse(hosting.activity.isVisible(), "the step under way moves by itself")

    def test_open_ark_is_now_join_world(self):
        window = self.make(LIVE)
        self.assertEqual(window.views[HOME].primary.text(), "Join world")
        self.assertIn("Opens ARK", window.views[HOME].primary.toolTip())
        self.assertEqual(len(self.buttons(window.views[HOSTING], "Join world")), 1)
        self.assertFalse(self.buttons(window, "Open ARK"))

    def test_idle_activity_is_hidden_and_first_start_is_estimated(self):
        window = self.make(IDLE)
        self.assertFalse(window.views[HOSTING].activity.isVisibleTo(window.views[HOSTING]))
        home = window.views[HOME]
        with patch("sharever_connect.views.state._hardware", (16 * 2**30, 8)):
            home.first_start = None
            home.refresh()
        self.assertEqual(home.hint.text(), "Usually 1–3 min on this PC. The first start takes longer while its mods "
                                           "download.")

    def test_download_shows_speed_or_a_moving_bar(self):
        window = self.make(IDLE, ready=False)
        window.open_view(HOSTING)
        model = window.ctx.preparation
        self.prep.busy = True
        model.progress = Progress("Downloading server files", 2 * 2**30, 8 * 2**30)
        model.transfer = (12.4 * 1024**2, 500)
        model.changed.emit()
        self.app.processEvents()
        card = window.views[HOSTING].prepare
        # The ring says the part, the track the step, the line the rest; the why is behind an (i).
        self.assertEqual(card.title.text(), "Downloading server files")
        self.assertEqual(card.text.text(), "2.0 of 8.0 GB · 12.4 MB/s · about 8–10 min left")
        self.assertAlmostEqual(card.ring.share, 0.25)
        self.assertTrue(card.why.isVisible())
        model.progress = Progress("Downloading the ARK server", 5 * 2**30, 8 * 2**30)
        model.changed.emit()
        self.app.processEvents()
        self.assertEqual(card.title.text(), "Downloading the ARK server")
        self.assertEqual(card.text.text(), "5.0 of 8.0 GB · 12.4 MB/s · about 8–10 min left")
        self.assertEqual(card.track.at(), 1)
        self.assertFalse(card.bar.isHidden())
        self.assertIn("12.4 MB/s", window.views[HOME].files.detail.text())
        model.progress = Progress("Checking storage")
        model.transfer = None
        model.changed.emit()
        self.app.processEvents()
        self.assertTrue(card.bar.isHidden())
        self.assertIsNone(card.ring.share, "no part is drawn while it isn't known")
        self.assertEqual(card.text.text(), "Step 1 of 5", "no time shown that isn't measured")
        self.prep.busy = False

    # Notifications ---------------------------------------------------------------------------
    def test_notifier_speaks_once_per_transition(self):
        window = self.make(starting())
        self.observe(starting())
        self.assertEqual(self.notes, [])
        self.observe(LIVE)
        self.assertEqual(self.kinds(), ["ready"])
        self.assertEqual(self.notes[0].title, "Your world is ready")
        self.assertEqual(self.notes[0].action, "Join world")
        self.notes.clear()
        self.observe(starting())   # the server answered slowly for a moment
        self.observe(LIVE)
        self.assertEqual(self.notes, [])   # still the same run: said once
        self.observe(replace(LIVE, players=4))
        self.observe(replace(LIVE, players=4))
        self.assertEqual(self.kinds(), ["players"])
        self.assertEqual(self.notes[0].title, "A player joined · 4 online")
        self.observe(replace(LIVE, players=2))
        self.assertEqual(self.notes[-1].title, "A player left · 2 online")
        self.assertTrue(window.ui.invited)  # a friend has played here

    def test_player_notices_and_all_notices_can_be_turned_off(self):
        window = self.make(LIVE)
        window.ui.set(notify_players=False)
        self.observe(replace(LIVE, players=5))
        self.assertEqual(self.notes, [])
        window.ui.set(notifications=False)
        self.observe(IDLE)
        self.assertEqual(self.notes, [])

    def test_unexpected_stop_is_reported_but_save_and_stop_is_not(self):
        window = self.make(LIVE)
        self.observe(replace(IDLE, phase=Phase.CRASHED, message="ARK closed."))
        self.assertEqual(self.kinds(), ["crashed"])
        self.assertEqual(self.notes[0].page, 4)
        self.assertEqual(self.notes[0].body, "ARK closed.")
        self.notes.clear()
        self.observe(LIVE)
        with patch("sharever_connect.views.hosting.confirm", return_value=True):
            window.views[HOSTING].stop.click()   # Save and stop lives on the world's Live tab (Mossort review)
        self.hosting.save.assert_called_once_with(stop=True)
        self.observe(IDLE)
        self.assertNotIn("crashed", self.kinds())

    def test_save_now_shows_saving_then_saved(self):
        window = self.make(LIVE)
        window.views[HOSTING].save.click()
        self.assertEqual(self.kinds(), ["saving"])
        self.hosting.completed.emit(WORLD_LIST, "", True)
        self.hosting.completed.emit(WORLD_LIST, "", True)
        self.assertEqual(self.kinds(), ["saving", "saved"])
        self.assertEqual(self.notes[-1].title, "World saved")
        window.views[HOSTING].save.click()
        self.hosting.completed.emit(WORLD_LIST, "No space left.", True)
        self.assertEqual(self.notes[-1].kind, "save_failed")
        self.assertEqual(self.notes[-1].tone, "error")

    def test_save_feedback_ignores_the_switch_but_events_do_not(self):
        window = self.make(LIVE)
        window.ui.set(notifications=False)
        window.views[HOSTING].save.click()
        self.hosting.completed.emit(WORLD_LIST, "", True)
        self.assertEqual(self.kinds(), ["saving", "saved"])

    def test_download_finished_is_announced_once(self):
        window = self.make(IDLE, ready=False)
        model = window.ctx.preparation
        self.prep.busy = True
        model.changed.emit()
        self.prep.busy = False
        (self.prep.root / RECEIPT).write_text("{}")
        model.changed.emit()
        model.changed.emit()
        self.assertEqual(self.kinds(), ["files_ready"])

    def test_delivery_uses_toast_in_front_and_tray_behind(self):
        window = self.make(starting())
        window.tray.showMessage = MagicMock()
        with patch.object(window, "in_front", return_value=True):
            self.observe(LIVE)
        self.assertEqual(len(window.toasts.toasts), 1)
        self.assertEqual(window.toasts.toasts[0].title.text(), "Your world is ready")
        window.tray.showMessage.assert_not_called()
        with patch.object(window, "in_front", return_value=False), \
                patch.object(window, "tray_available", return_value=True), \
                patch("sharever_connect.window.game_in_front", return_value=False):
            self.observe(replace(IDLE, phase=Phase.CRASHED))
        window.tray.showMessage.assert_called_once()
        self.assertEqual(window.tray.showMessage.call_args[0][0], "Server stopped unexpectedly")
        window.open_view(HOME)
        window.tray_message_clicked()
        self.assertEqual(window.stack.currentIndex(), 4)

    def test_toasts_stack_two_and_reduced_motion_skips_animation(self):
        window = self.make(IDLE)
        self.app.setProperty("reduceMotion", True)
        self.addCleanup(self.app.setProperty, "reduceMotion", False)
        for index in range(5):
            window.toasts.show(f"Notice {index}")
        self.assertEqual([toast.title.text() for toast in window.toasts.toasts], ["Notice 3", "Notice 4"])   # at most two (build13 feedback)
        self.assertTrue(all(toast.animation is None for toast in window.toasts.toasts))
        newest = window.toasts.toasts[-1]
        self.assertGreater(newest.y(), window.toasts.toasts[0].y())
        newest.enterEvent(None)
        self.assertFalse(newest.timer.isActive())  # hover keeps it open
        newest.leaveEvent(None)
        self.assertTrue(newest.timer.isActive())

    def test_notification_switches_in_settings_persist(self):
        window = self.make(IDLE)
        settings = window.views[3]
        settings.notifications.click()
        self.assertFalse(window.ui.notifications)
        self.assertFalse(settings.players.isEnabled())
        settings.notifications.click()
        settings.players.click()
        saved = PreferencesStore(window.store.path).load()
        self.assertTrue(saved.notifications)
        self.assertFalse(saved.notify_players)

    # Setup guide -----------------------------------------------------------------------------
    def fresh(self, **kwargs):
        window = self.make(IDLE, ready=False, state=ConnectionState.NOT_CONNECTED, worlds=(), **kwargs)
        self.app.processEvents()
        # Since build13 the first launch opens the Sharever tour; the setup guide opens from Home's Get ready
        # card while setup isn't finished, as it used to open on launch.
        from sharever_connect.views.guide import SetupProgress
        if not window.ui.guide_closed and SetupProgress(window.ctx, window.ui).next_open(0) is not None:
            window.open_guide()
        return window

    def test_guide_opens_on_first_launch_and_skips_done_steps(self):
        window = self.fresh()
        guide = window.guide
        self.assertTrue(guide.isVisible())
        self.assertEqual(guide.key, "welcome")
        guide.primary.click()
        self.assertTrue(window.ui.welcomed)
        self.assertEqual(guide.key, "link")
        guide.primary.click()
        window.ctx.device.session.begin_pairing.assert_called_once()
        guide.skip.click()
        self.assertEqual(guide.key, "files")  # ARK is already found, so its step is skipped
        guide.go_back()
        self.assertEqual(guide.key, "ark")
        self.assertTrue(guide.check.isVisibleTo(guide))

    def test_guide_auto_advances_when_a_step_completes(self):
        window = self.fresh()
        guide = window.guide
        guide.primary.click()
        session = window.ctx.device.session
        session.connection = Connection(ConnectionState.CONNECTED, "Linked.")
        session.on_change(session.connection)
        self.app.processEvents()
        self.assertTrue(guide.pending.isActive())
        guide.auto_advance()
        self.assertEqual(guide.key, "files")

    def test_guide_progress_persists_and_resumes(self):
        window = self.fresh()
        window.guide.primary.click()
        window.guide.skip.click()
        window.guide.close_guide()
        self.assertFalse(window.guide.isVisible())
        self.assertEqual(window.ui.guide_step, 3)
        again = self.fresh(folder=self.folder)
        self.assertTrue(again.guide.isVisible())
        self.assertEqual(again.guide.key, "files")
        again.guide.finish()
        self.assertTrue(again.ui.guide_closed)
        third = self.fresh(folder=self.folder)
        self.assertFalse(third.guide.isVisible())

    def test_guide_animates_only_without_reduced_motion(self):
        window = self.fresh()
        guide = window.guide
        with patch("sharever_connect.views.guide.reduces_motion", return_value=True):
            guide.go_to(3)
            self.assertIsNone(guide.transition)
            self.prep.busy = True
            window.ctx.preparation.changed.emit()
            self.app.processEvents()
            self.assertIsNone(guide.pulse)
        with patch("sharever_connect.views.guide.reduces_motion", return_value=False):
            guide.go_to(4)
            self.assertIsNotNone(guide.transition)
            guide.go_to(3)
            self.assertIsNotNone(guide.pulse)  # waiting for the download in the background
            self.assertEqual(guide.primary.text(), "Continue in background")
        self.prep.busy = False

    def test_invite_step_copies_text_and_counts_as_done(self):
        window = self.fresh()
        guide = window.guide
        guide.go_to(5)
        guide.primary.click()
        self.assertIn("Come play ARK", QApplication.clipboard().text())
        self.assertTrue(window.ui.invited)
        self.assertEqual(guide.primary.text(), "Finish")
        guide.primary.click()
        self.assertFalse(guide.isVisible())
        self.assertTrue(window.ui.guide_closed)

    def test_home_setup_card_counts_steps_and_hides_for_good(self):
        window = self.fresh()
        window.guide.close_guide()
        home = window.views[HOME]
        home.refresh()
        self.assertTrue(home.setup.isVisibleTo(home))
        self.assertEqual(home.setup.title.text(), "Get ready to play")
        done = sum(1 for *_, finished in home.setup.checklist() if finished)
        self.assertEqual(home.setup.count.text(), f"{done} of 4 done")
        self.assertLess(done, 4)
        home.setup.resume.click()
        self.assertTrue(window.guide.isVisible())
        self.assertEqual(window.guide.key, "welcome")
        window.guide.close_guide()
        home.setup.hide_button.click()
        again = self.fresh(folder=self.folder)
        again.guide.close_guide()
        again.views[HOME].refresh()
        self.assertFalse(again.views[HOME].setup.isVisibleTo(again.views[HOME]))
        self.assertTrue(again.views[HOME].link_card.isVisibleTo(again.views[HOME]))

    def test_setup_card_disappears_when_everything_is_done(self):
        window = self.make(LIVE)
        window.ui.set(invited=True)
        window.views[HOME].refresh()
        self.assertFalse(window.views[HOME].setup.isVisibleTo(window.views[HOME]))

    # Support ---------------------------------------------------------------------------------
    def test_support_page_is_reachable_without_renumbering(self):
        from sharever_connect.views import common, support
        self.assertEqual((common.HOME, common.WORLDS, common.HOSTING, common.SETTINGS, common.DIAGNOSTICS,
                          common.SUPPORT), (0, 1, 2, 3, 4, 5))
        self.assertEqual(support.SUPPORT_LINKS, {"patreon": "https://www.patreon.com/cw/sharever",
                                                 "coffee": "https://buymeacoffee.com/sharever",
                                                 "github": "https://github.com/sponsors/szakalandris2007-a11y"})
        window = self.make(IDLE)
        window.guide.close_guide()
        window.nav[common.SUPPORT].click()   # the sidebar's Support Sharever (the ☰ menu has no Support any more)
        self.assertEqual(window.stack.currentIndex(), common.SUPPORT)
        self.assertTrue(window.nav[common.SUPPORT].isChecked())   # Support has its own sidebar item now
        self.assertEqual([key for key, control in window.nav.items() if control.isChecked()], [common.SUPPORT])
        window.open_view(HOSTING)
        self.assertFalse(window.nav[common.SUPPORT].isChecked())

    def test_support_buttons_open_the_right_pages(self):
        window = self.make(IDLE)
        page = window.views[5]
        with patch("sharever_connect.views.support.QDesktopServices.openUrl", return_value=True) as opened:
            page.options["patreon"].click()
            page.options["coffee"].click()
        self.assertEqual([call.args[0].toString() for call in opened.call_args_list],
                         ["https://www.patreon.com/cw/sharever", "https://buymeacoffee.com/sharever"])
        self.assertFalse(hasattr(page, "source_button"))   # the open-source line is in ☰ → About now

    def test_behind_the_machine_moves_only_when_allowed_and_visible(self):
        from sharever_connect.views.support import BehindTheMachine
        window = self.make(IDLE)
        window.guide.close_guide()
        self.assertFalse(hasattr(window.views[5], "orbit"))   # Mossort review: it lives in ☰ → About now
        self.app.setProperty("reduceMotion", True)
        self.addCleanup(self.app.setProperty, "reduceMotion", False)
        behind = BehindTheMachine()
        self.addCleanup(behind.deleteLater)
        behind.show()
        self.app.processEvents()
        self.assertFalse(behind.orbit.timer.isActive())
        behind.hide()
        self.app.setProperty("reduceMotion", False)
        with patch("sharever_connect.components.reduces_motion", return_value=False), \
                patch("sharever_connect.views.support.reduces_motion", return_value=False):
            behind.show()
            self.app.processEvents()
            self.assertTrue(behind.orbit.timer.isActive())
            behind.hide()
            self.app.processEvents()
            self.assertFalse(behind.orbit.timer.isActive())

    # Idle tracking ---------------------------------------------------------------------------
    def tracker(self, evidence, folder=None, now=(1000.0, 1_700_000_000.0)):
        window = self.make(evidence, folder=folder)
        clock = {"mono": now[0], "wall": now[1]}
        tracker = window.idle
        tracker.clock, tracker.wall = (lambda: clock["mono"]), (lambda: clock["wall"])
        if tracker.since is not None:  # started on the real clock while the window was built
            tracker.since = clock["mono"]
        return window, tracker, clock

    def test_idle_time_counts_from_the_last_player_leaving(self):
        window, tracker, clock = self.tracker(LIVE)
        self.assertIsNone(tracker.idle_seconds())
        self.observe(replace(LIVE, players=0))
        clock["mono"] += 300
        clock["wall"] += 300
        self.observe(replace(LIVE, players=0))  # repeated polls don't restart the count
        self.assertEqual(tracker.idle_seconds(), 300)
        self.observe(replace(LIVE, players=None))  # an unanswered poll is not evidence either way
        self.assertEqual(tracker.idle_seconds(), 300)
        self.observe(replace(LIVE, players=1))
        self.assertIsNone(tracker.idle_seconds())
        self.assertIsNone(window.ui.idle_since)
        self.observe(replace(LIVE, players=0))
        clock["mono"] += 60
        self.assertEqual(tracker.idle_seconds(), 60)
        self.observe(IDLE)
        self.assertIsNone(tracker.idle_seconds())

    def test_idle_start_survives_a_restart_of_connect(self):
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        self.assertEqual(window.ui.idle_world, "island")
        started = window.ui.idle_since
        _, again, clock2 = self.tracker(Evidence(process_running=None), folder=self.folder,
                                        now=(50.0, started + 900))
        self.assertIsNone(again.idle_seconds())  # still checking
        self.observe(replace(LIVE, players=0))
        self.assertEqual(again.idle_seconds(), 900)

    def test_an_older_runs_wait_never_counts(self):
        began = 1_700_000_000.0
        window, tracker, clock = self.tracker(replace(LIVE, players=0, started_at=began - 60))
        self.assertIsNotNone(window.ui.idle_since)
        clock["mono"] += 800
        clock["wall"] += 800
        self.observe(replace(LIVE, players=0, started_at=clock["wall"]))   # started again, the stop wasn't seen
        self.assertEqual(tracker.idle_seconds(), 0)

    def test_nothing_counts_while_ark_is_open_here_or_a_friend_is_joining(self):
        for name in ("ark_may_be_open", "friend_here"):
            with self.subTest(name):
                window, tracker, clock = self.tracker(replace(LIVE, players=0))
                window.ui.set(auto_stop=True, auto_stop_minutes=15, auto_shutdown_pc=True)
                clock["mono"] += 10 * 60
                setattr(self.hosting, name, True)
                window.auto_stop.tick()
                self.assertIsNone(tracker.idle_seconds())
                self.assertIsNone(window.ui.idle_since)
                clock["mono"] += 3600
                window.auto_stop.tick()
                self.hosting.save.assert_not_called()
                setattr(self.hosting, name, False)
                window.auto_stop.tick()                  # the full time again
                clock["mono"] += 14 * 60
                window.auto_stop.tick()
                self.hosting.save.assert_not_called()
                clock["mono"] += 60
                window.auto_stop.tick()
                self.hosting.save.assert_called_once_with(stop=True)

    def test_a_game_that_loads_longer_than_the_wait_keeps_its_world(self):
        """24 Dec: ready, ARK opened 3.5 minutes later and still loading 21 mods when the 15 minutes were over."""
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        window.ui.set(auto_stop=True, auto_stop_minutes=15, auto_shutdown_pc=True)
        for second in range(0, 30 * 60, 15):
            self.hosting.ark_may_be_open = second >= 210
            clock["mono"] += 15
            window.auto_stop.tick()
        self.hosting.save.assert_not_called()
        self.assertNotIn("idle_warning", self.kinds())

    # Auto-stop -------------------------------------------------------------------------------
    def test_auto_stop_is_off_by_default(self):
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        clock["mono"] += 5 * 3600
        window.auto_stop.check()
        self.hosting.save.assert_not_called()
        self.assertNotIn("idle_warning", self.kinds())

    def test_auto_stop_warns_then_saves_and_stops_once(self):
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        window.ui.set(auto_stop=True, auto_stop_minutes=30)
        clock["mono"] += 28 * 60 + 10
        window.auto_stop.check()
        window.auto_stop.check()
        self.assertEqual(self.kinds(), ["idle_warning"])
        self.assertEqual(self.notes[0].title, "Nobody’s playing. Stopping in 2 minutes")
        self.assertEqual(self.notes[0].action, "Keep running")
        self.hosting.save.assert_not_called()
        clock["mono"] += 120
        window.auto_stop.check()
        window.auto_stop.check()
        self.hosting.save.assert_called_once_with(stop=True)  # the one Save and stop path
        self.hosting.emergency_stop.assert_not_called()

    def test_keep_running_restarts_the_wait(self):
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        window.ui.set(auto_stop=True, auto_stop_minutes=15)
        clock["mono"] += 14 * 60
        window.auto_stop.check()
        self.notes[-1].run()  # "Keep running"
        self.assertEqual(tracker.idle_seconds(), 0)
        clock["mono"] += 5 * 60
        window.auto_stop.check()
        self.hosting.save.assert_not_called()

    def test_failed_auto_stop_keeps_running_and_reports(self):
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        window.ui.set(auto_stop=True, auto_stop_minutes=15)
        clock["mono"] += 16 * 60
        window.auto_stop.check()
        self.hosting.save.assert_called_once_with(stop=True)
        self.hosting.completed.emit(WORLD_LIST, "ARK didn’t confirm the save.", True)
        self.assertEqual(self.notes[-1].kind, "stop_failed")
        self.assertIn("keeps running", self.notes[-1].body)
        self.assertEqual(tracker.idle_seconds(), 0)  # waits a full period before trying again
        window.auto_stop.check()
        self.assertEqual(self.hosting.save.call_count, 1)

    def test_auto_stop_waits_while_busy(self):
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        window.ui.set(auto_stop=True)
        self.hosting.busy = True
        clock["mono"] += 3600
        window.auto_stop.check()
        self.hosting.save.assert_not_called()
        self.hosting.busy = False

    def test_auto_stop_settings_persist(self):
        window = self.make(IDLE)
        settings = window.views[3]
        self.assertFalse(settings.auto_stop.isChecked())
        self.assertFalse(settings.auto_stop_time.isEnabled())
        self.assertEqual(settings.auto_stop_time.currentData(), 30)
        settings.auto_stop.click()
        settings.auto_stop_time.setCurrentIndex(2)
        saved = PreferencesStore(window.store.path).load()
        self.assertTrue(saved.auto_stop)
        self.assertEqual(saved.auto_stop_minutes, 60)

    # Sections that open and close ----------------------------------------------------------
    def test_every_section_on_every_page_opens_and_closes_on_its_own(self):
        from sharever_connect.components import UNLIMITED, Collapsible
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        window = self.make(IDLE)
        window.resize(1100, 800)
        window.show()
        self.addCleanup(window.close)
        checked = 0
        for index, view in enumerate(window.views):
            window.stack.setCurrentIndex(index)
            self.app.processEvents()
            sections = view.findChildren(Collapsible)
            for section in sections:
                others = [s for s in sections if s is not section]
                before = [(s.expanded, s.body.isHidden()) for s in others]
                for _ in range(2):
                    section.header.click()
                    section.motion.finish()
                    self.app.processEvents()
                    self.assertEqual([(s.expanded, s.body.isHidden()) for s in others], before)
                    self.assertEqual(section.body.isHidden(), not section.expanded)
                    self.assertEqual(section.body.maximumHeight(), UNLIMITED)
                    if section.expanded and section.isVisible():
                        QTest.qWait(20)
                        self.assertGreaterEqual(section.body.height(), section.body.minimumSizeHint().height(),
                                                (section.header.text(), index))
                    effects = [w for w in section.findChildren(QGraphicsOpacityEffect)]
                    self.assertEqual(effects, [], section.header.text())
                checked += 1
        self.assertGreaterEqual(checked, 2)   # Diagnostics' two are cards that fold now (test_fold_close)

    # Shut down after auto-stop ---------------------------------------------------------------
    def test_shutdown_switch_waits_for_the_auto_stop(self):
        window = self.make(IDLE)
        settings = window.views[3]
        self.assertFalse(settings.shutdown_pc.isChecked())          # off by default
        self.assertFalse(settings.shutdown_row.isEnabled())
        self.assertTrue(settings.shutdown_row.property("dimmed"))
        self.assertIsNone(settings.shutdown_row.graphicsEffect())    # no opacity effect inside a section
        self.assertEqual(settings.shutdown_row.toolTip(), "Turn on “Stop when nobody’s playing” first.")
        self.assertIn("60-second warning you can cancel", settings.shutdown_row.mark.tip_text)   # behind "?"
        settings.auto_stop.click()
        self.assertTrue(settings.shutdown_row.isEnabled())
        self.assertFalse(settings.shutdown_row.property("dimmed"))
        self.assertEqual(settings.shutdown_row.toolTip(), "")
        settings.shutdown_pc.click()
        self.assertTrue(window.ui.auto_shutdown_pc)
        settings.auto_stop.click()
        self.assertFalse(settings.shutdown_row.isEnabled())
        self.assertTrue(window.ui.auto_shutdown_pc)   # kept for when the auto-stop comes back on

    def test_auto_stop_warning_says_the_pc_shuts_down(self):
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        window.ui.set(auto_stop=True, auto_stop_minutes=30, auto_shutdown_pc=True)
        clock["mono"] += 28 * 60 + 10
        window.auto_stop.check()
        note = self.notes[-1]
        self.assertEqual(note.kind, "idle_warning")
        self.assertEqual(f"{note.title}. {note.body}",
                         "Stopping in 2 minutes, then this PC shuts down. Nobody is playing.")
        self.assertEqual(note.action, "Keep running")

    def test_why_the_pc_stayed_on_is_in_the_bell_and_said_again_in_the_window(self):
        from PySide6.QtCore import QEvent
        window = self.make(IDLE)
        why = "This PC stays on because something was running full screen."
        with patch.object(window, "in_front", return_value=False), \
                patch.object(window, "tray_available", return_value=False):
            window.shutdown_ui.adapter.shutdown_skipped.emit(why)
        note, saved = self.notes[-1], "Your world is saved and stopped"
        self.assertEqual((note.kind, note.title, note.body), ("shutdown_skipped", saved, why))
        self.assertEqual(len(window.toasts.toasts), 0)
        for _ in range(2):                                       # back at Connect: said once
            self.app.sendEvent(window, QEvent(QEvent.Type.WindowActivate))
            self.assertEqual([toast.title.text() for toast in window.toasts.toasts], [saved])

    def test_auto_stop_leaves_the_shutdown_to_the_engine(self):
        window, tracker, clock = self.tracker(replace(LIVE, players=0))
        self.hosting.schedule_shutdown = MagicMock()
        window.ui.set(auto_stop=True, auto_stop_minutes=15, auto_shutdown_pc=True)
        clock["mono"] += 16 * 60
        window.auto_stop.check()
        self.hosting.completed.emit(WORLD_LIST, "", True)
        self.hosting.schedule_shutdown.assert_not_called()
        self.assertIsNone(window.shutdown_ui.countdown)          # no engine signal: nothing happens
        self.assertNotIn("shutdown_unavailable", self.kinds())

    def test_long_wrapped_setting_rows_never_overlap(self):
        from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget
        from sharever_connect.components import SettingRow, Toggle, group
        holder = QWidget()
        self.addCleanup(holder.deleteLater)
        layout = QVBoxLayout(holder)
        combo = QComboBox()
        combo.addItem("after 120 min")
        row = SettingRow("A setting title long enough that it has to wrap onto a second and maybe a third line "
                         "at this width of the window",
                         "And a helper text that is long enough to wrap onto a second line as well, at this "
                         "window width, surely it does", combo)
        row.add(Toggle("Switch"))
        layout.addWidget(group("Group", [row]))
        holder.resize(820, 100)   # shorter than the words need: the row must still fit them
        holder.show()
        for _ in range(5):
            self.app.processEvents()
        self.assertGreater(row.title.height(), row.title.fontMetrics().height() * 1.5)   # it really wraps
        self.assertGreaterEqual(row.title.height(), row.title.heightForWidth(row.title.width()))
        self.assertGreaterEqual(row.detail.height(), row.detail.heightForWidth(row.detail.width()))
        self.assertGreaterEqual(row.detail.geometry().top(), row.title.geometry().bottom())
        holder.hide()

    def test_auto_stop_row_reads_short(self):
        window = self.make(IDLE)
        settings = window.views[3]
        self.assertEqual(settings.auto_stop.parentWidget().title.text(), "Stop when nobody’s playing")
        self.assertEqual([settings.auto_stop_time.itemText(i) for i in range(settings.auto_stop_time.count())],
                         ["after 15 min", "after 30 min", "after 60 min", "after 120 min"])

    # Backups ---------------------------------------------------------------------------------
    def backups(self):
        from sharever_connect.world_saves import Snapshot
        return [Snapshot(7, 6, "2026-12-04T10:00:00Z", "pre-stop", "TheIsland", None, 3 * 1024**2, (), Path("x")),
                Snapshot(6, 5, "2026-12-03T10:00:00Z", "manual", "TheIsland", None, 2 * 1024**2, (), Path("y"))]

    def test_backups_dialog_lists_and_restores_after_confirming(self):
        from sharever_connect.views.worlds import BackupsDialog
        window = self.make(IDLE)
        self.hosting.snapshots.return_value = self.backups()
        dialog = BackupsDialog(window, window.ctx, WORLD_LIST[0])
        self.addCleanup(dialog.deleteLater)
        texts = [item.text() for item in dialog.findChildren(QLabel)]
        self.assertIn("Loading backups…", texts, "the copies are read off the UI thread")
        self.assertEqual(dialog.restores, [])
        settle_reads(self.app)
        texts = [item.text() for item in dialog.findChildren(QLabel) if item.isVisibleTo(dialog)]
        self.assertNotIn("Loading backups…", texts)
        self.assertTrue(any(text.endswith(" · Before stop") for text in texts))
        self.assertTrue(any(text.endswith(" · Manual save") for text in texts))
        self.assertTrue(any(text.endswith(" · 3 MB") for text in texts))
        self.assertTrue(all(button.isEnabled() for button in dialog.restores))
        self.assertEqual([button.text() for button in dialog.restores], ["Go back to this save"] * 2)
        with patch("sharever_connect.views.worlds.confirm", return_value=False) as asked:
            dialog.restores[1].click()
            settle_reads(self.app)   # the backup's mods are compared off the UI thread first
        self.assertIn("kept as a backup first", asked.call_args[0][2])
        self.assertTrue(asked.call_args[0][1].startswith("Go back to "))
        self.assertEqual(asked.call_args[0][3], "Go back")
        self.hosting.go_back.assert_not_called()
        with patch("sharever_connect.views.worlds.confirm", return_value=True):
            dialog.restores[1].click()
            settle_reads(self.app)
        self.hosting.go_back.assert_called_once_with("island", 6)
        self.hosting.restore.assert_not_called()

    def test_backups_cannot_be_restored_while_hosting(self):
        from sharever_connect.views.worlds import BackupsDialog
        window = self.make(LIVE)
        self.hosting.snapshots.return_value = self.backups()
        dialog = BackupsDialog(window, window.ctx, WORLD_LIST[0])
        self.addCleanup(dialog.deleteLater)
        settle_reads(self.app)
        self.assertEqual(dialog.restores, [], "no Go back button while the world runs")
        stops = [item for item in dialog.findChildren(QLabel) if item.text() == "Stop the world to go back."]
        self.assertEqual(len(stops), 2, "each row says why instead")
        self.assertTrue(all(item.isVisibleTo(dialog) for item in stops))
        dialog.restore(6)
        self.hosting.restore.assert_not_called()
        self.hosting.go_back.assert_not_called()
        menus = [button.popup_menu for button in self.buttons(window.views[WORLDS], "More")]
        self.assertEqual(len(menus), 2)
        for menu in menus:
            self.assertIn("Backups…", [action.text() for action in menu.actions()])

    def test_tests_never_send_real_windows_notifications(self):
        # A native test run once put "A player left · Island Crew" on the desktop, sent by "Python".
        from PySide6.QtWidgets import QSystemTrayIcon

        from sharever_connect.views.notify import Note
        from tests import SYSTEM_NOTIFICATIONS

        window = self.make(IDLE)
        window.hide()
        before = len(SYSTEM_NOTIFICATIONS)
        # Not over a full-screen game: this PC's own state (a game or presentation in front) stays out of it.
        with patch.object(window, "tray_available", return_value=True), \
                patch("sharever_connect.window.game_in_front", return_value=False):
            window.deliver(Note("left", "A player left", "Island Crew", "info"))
        self.assertEqual(QSystemTrayIcon.showMessage.__name__, "_recorded")
        self.assertEqual(SYSTEM_NOTIFICATIONS[before:], [("A player left", "Island Crew")])

    def worlds_with(self, window, **extra):
        for name, value in extra.items():
            setattr(self.hosting, name, value)
        view = window.views[WORLDS]
        view.completed((), "", True)  # a finished job re-reads the lists
        from PySide6.QtCore import QEvent

        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)  # the rows it replaced
        self.app.processEvents()
        settle_reads(self.app)   # Recently deleted is read on a thread
        return view

    def test_a_stopped_world_is_deleted_from_its_menu_with_undo(self):
        from sharever_connect.views.undo import later
        from sharever_connect.views.worlds import DeleteWorldDialog

        window = self.make(IDLE)
        view = self.worlds_with(window, delete_world=MagicMock(return_value=True),
                                deleted_worlds=MagicMock(return_value=[]), restore_deleted=MagicMock())
        menu = self.buttons(view, "More")[1].popup_menu
        delete = next(action for action in menu.actions() if action.text() == "Delete world")
        self.assertTrue(delete.isEnabled())
        waiting = later(window.ctx)
        name, names = WORLD_LIST[1].title, lambda: [w.text() for w in view.findChildren(QLabel) if w.isVisibleTo(view)]
        with patch.object(DeleteWorldDialog, "exec", side_effect=AssertionError("asked")):
            delete.trigger()
            self.assertNotIn(name, names(), "off the page at once")
            waiting.undo(waiting.entries[0])
            self.assertIn(name, names())
            self.hosting.delete_world.assert_not_called()
            view.delete_world(WORLD_LIST[1])
        waiting.go(waiting.entries[0])
        self.hosting.delete_world.assert_called_once_with("duo")
        dialog = DeleteWorldDialog(window, WORLD_LIST[1])
        self.addCleanup(dialog.deleteLater)
        self.assertIn("backup", dialog.detail.text())
        self.assertIsNone(dialog.web)

    def test_the_running_world_cannot_be_deleted(self):
        window = self.make(LIVE)
        view = self.worlds_with(window, delete_world=MagicMock(), deleted_worlds=MagicMock(return_value=[]))
        menu = self.buttons(view, "More")[0].popup_menu
        delete = next(action for action in menu.actions() if action.text() == "Delete world")
        self.assertFalse(delete.isEnabled())
        self.assertIn("Stop this world first", delete.property("why"))   # on the line under its words (0.5.3)

    def test_deleting_a_web_world_explains_what_happens_on_sharever(self):
        from sharever_connect.views.worlds import DeleteWorldDialog

        window = self.make(IDLE)
        web = World("d" * 32, "Ragnarok", "Crew Ragnarok", "x", studio=True, managed_epoch=2)
        dialog = DeleteWorldDialog(window, web)
        self.addCleanup(dialog.deleteLater)
        self.assertIn("stays on Sharever", dialog.web.text())
        # 21 Dec: one line and two rows; "the world in your account", never "Website world".
        self.assertEqual(dialog.heading.text(), "Delete Crew Ragnarok from this PC?")
        self.assertEqual((dialog.here.words.text(), dialog.here.pill.text.text()), ("This PC’s copy", "Deleted"))
        self.assertEqual((dialog.web.words.text(), dialog.web.pill.text.text()), ("The world in your account", "Stays"))
        self.assertEqual(dialog.confirm_button.text(), "Delete")

    def test_the_only_newest_save_gets_a_safe_way_and_delete_is_never_blocked(self):
        # build27 (the owner): deleting is never refused over the newest save. The dialog says this PC has it and
        # offers the safe way first (Send the save first, or Keep a copy on this PC) beside Delete anyway.
        from types import SimpleNamespace
        from sharever_connect.components import Dialog
        from sharever_connect.views import save_menu
        from sharever_connect.views.worlds import DeleteWorldDialog

        window = self.make(IDLE)
        web = World("d" * 32, "Ragnarok", "Crew Ragnarok", "x", studio=True, managed_epoch=2)
        dialog = DeleteWorldDialog(window, web, only_here=True, ctx=SimpleNamespace(crew=None))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.heading.text(), "Delete Crew Ragnarok from this PC?")
        self.assertEqual(dialog.confirm_button.text(), "Delete anyway")
        self.assertEqual(dialog.guard.warning.text(), "This PC has the newest save of Crew Ragnarok.")
        self.assertEqual(dialog.here.pill.text.text(), "Deleted")
        self.assertIn("Recently deleted", dialog.detail.text())
        self.app.processEvents()   # nobody is online (no crew here): Keep a copy on this PC
        texts = [b.text() for b in dialog.findChildren(QPushButton)]
        self.assertIn("Keep a copy on this PC", texts)
        self.assertIn("Delete anyway", texts)

        world_id = "dddddddd-dddd-dddd-dddd-dddddddddddd"
        sha = "a" * 64

        class Log:
            def __init__(self, confirmed):
                self.worlds = {world_id: {"sha256": sha}}
                self.confirmed = confirmed

            def steps(self, _world_id):
                return [{"step": "offered"}] + ([{"step": "confirmed"}] if self.confirmed else [])

        sender = SimpleNamespace(latest={world_id: {"sha256": sha}}, package_for=lambda w, s: object())
        self.assertTrue(save_menu.only_newest_here(SimpleNamespace(sender=sender, log=Log(False)), world_id))
        self.assertFalse(save_menu.only_newest_here(SimpleNamespace(sender=sender, log=Log(True)), world_id))
        self.assertFalse(save_menu.only_newest_here(SimpleNamespace(sender=None, log=Log(False)), world_id))

        view = self.worlds_with(window, web_worlds=(web,), delete_world=MagicMock(return_value=True),
                                world_mods=MagicMock(return_value=[]), deleted_worlds=MagicMock(return_value=[]))
        window.ctx.crew = SimpleNamespace(sender=sender, log=Log(False))
        with patch.object(DeleteWorldDialog, "exec", return_value=Dialog.DialogCode.Rejected):
            view.delete_world(web)
        self.hosting.delete_world.assert_not_called()
        with patch.object(DeleteWorldDialog, "exec", return_value=Dialog.DialogCode.Accepted):
            view.delete_world(web)   # Delete anyway: a backup is still kept under Recently deleted
        self.hosting.delete_world.assert_called_once_with(web.key)
        del window.ctx.crew

    def test_web_worlds_show_before_their_first_start_with_their_mods(self):
        window = self.make(IDLE)
        fresh = World("d" * 32, "Ragnarok", "Crew Ragnarok", "x", studio=True)
        mods = MagicMock(return_value=[("731604991", "Structures Plus"), ("123456", None)])
        view = self.worlds_with(window, web_worlds=(fresh,), world_mods=mods,
                                deleted_worlds=MagicMock(return_value=[]))
        texts = [item.text() for item in view.findChildren(QLabel)]
        self.assertIn("Crew Ragnarok", texts)
        from sharever_connect.views.card_facts import INFO, CardLine
        row = view.rows_by_key()[("local", fresh.key)]
        said = row.line.findChild(CardLine)
        self.assertEqual(said.said[INFO][0][0], "Ragnarok")
        self.assertEqual(row.line.facts.said(), ("No save yet", "2 mods"))   # said once, on the picture (0.5.6)
        self.assertEqual(self.buttons(view, "Start on website"), [])
        starts = self.buttons(view, "Start")
        self.assertEqual(len(starts), 3)
        self.assertEqual([start.isEnabled() for start in starts].count(False), 1)  # waits for sharever.app

    def test_a_world_deleted_on_sharever_stays_as_a_local_copy(self):
        from sharever_connect.views.worlds import DeleteWorldDialog

        window = self.make(IDLE)
        gone = World("d" * 32, "Ragnarok", "Crew Ragnarok", "x", studio=True, managed_epoch=2)
        view = self.worlds_with(window, web_worlds=(gone,), world_mods=MagicMock(return_value=[]),
                                deleted_worlds=MagicMock(return_value=[]),
                                web_deleted=lambda world: world.key == gone.key)
        line = next(item.text() for item in view.findChildren(QLabel) if "deleted on Sharever" in item.text())
        self.assertNotIn("From Sharever", line)
        self.assertEqual(self.buttons(view, "Start on website"), [])
        self.assertEqual(len(self.buttons(view, "Backups")), 1)
        menu = self.buttons(view, "More")[-1].popup_menu
        self.assertNotIn("Invite friends…", [action.text() for action in menu.actions()])
        dialog = DeleteWorldDialog(window, gone, True)
        self.addCleanup(dialog.deleteLater)
        self.assertIsNone(dialog.web)          # nothing left on sharever.app to explain
        del self.hosting.web_deleted

    def test_a_deleted_world_can_be_brought_back(self):
        window = self.make(IDLE)
        gone = World("e" * 32, "TheIsland", "Old Island", "x")
        view = self.worlds_with(window, deleted_worlds=MagicMock(return_value=[(gone, "2026-12-07T10:00:00Z", 4)]),
                                restore_deleted=MagicMock(return_value=True))
        self.assertTrue(view.deleted_card.isVisibleTo(view))
        back = self.buttons(view, "Bring back")
        self.assertEqual(len(back), 1)
        back[0].click()
        self.hosting.restore_deleted.assert_called_once_with(gone)

    def test_a_deleted_world_can_be_deleted_forever_after_a_clear_warning(self):
        window = self.make(IDLE)
        gone = World("e" * 32, "TheIsland", "Old Island", "x")
        view = self.worlds_with(window, deleted_worlds=MagicMock(return_value=[(gone, "2026-12-07T10:00:00Z", 4)]),
                                restore_deleted=MagicMock(), purge_deleted=MagicMock(return_value=True))
        forever, = self.buttons(view, "Delete forever")
        with patch("sharever_connect.views.worlds.confirm", return_value=False) as asked:
            forever.click()
        self.hosting.purge_deleted.assert_not_called()
        self.assertIn("You can’t bring Old Island back", asked.call_args.args[2])
        self.assertTrue(asked.call_args.kwargs["destructive"])
        with patch("sharever_connect.views.worlds.confirm", return_value=True):
            forever.click()
        self.hosting.purge_deleted.assert_called_once_with(gone)

    def test_delete_forever_says_when_it_is_the_last_copy(self):
        """25 Dec review: "Copies on other PCs stay as they are" was said without looking."""
        window = self.make(IDLE)
        gone = World("e" * 32, "TheIsland", "Old Island", "x", studio=True)
        view = self.worlds_with(window, deleted_worlds=MagicMock(return_value=[(gone, "2026-12-07T10:00:00Z", 4)]),
                                restore_deleted=MagicMock(), purge_deleted=MagicMock(return_value=True))
        with patch("sharever_connect.views.save_menu.only_newest_here", return_value=True) as looked:
            words = view.forever_words(gone)
        self.assertEqual(looked.call_args.args[1], "eeeeeeee-eeee-eeee-eeee-eeeeeeeeeeee")
        self.assertEqual(words, "No other PC has the newest save of Old Island. This deletes its last copy, and it "
                                "can’t be brought back.")
        for known in (False, RuntimeError("unreadable")):
            with patch("sharever_connect.views.save_menu.only_newest_here", side_effect=[known]):
                self.assertIn("Copies on other PCs stay.", view.forever_words(gone))
        with patch("sharever_connect.views.save_menu.only_newest_here", return_value=True) as looked:
            self.assertIn("Copies on other PCs", view.forever_words(World("f" * 32, "TheIsland", "Mine", "x")))
        looked.assert_not_called()   # a world only this PC has

    def test_host_page_names_the_server_process_and_opens_its_log(self):
        window = self.make(LIVE)
        self.hosting.server_log = MagicMock(return_value="LogInit: ServerAdminPassword=••••\nLoading map")
        page = window.views[HOSTING]
        page.refresh()
        self.assertIn("ShooterGameServer.exe", page.detail_values["In Task Manager"].text())
        self.assertEqual(page.console.text(), "Server log")
        with patch("sharever_connect.views.hosting.ServerLogDialog.exec", return_value=0):
            page.console.click()
        self.hosting.server_log.assert_called()

    def test_a_loading_world_offers_stop_starting_instead_of_save_and_stop(self):
        from dataclasses import replace as changed

        window = self.make(changed(LIVE, phase=Phase.RUNNING, players=0, query_verified=False, join_target=None))
        self.hosting.stop_starting = MagicMock()
        page = window.views[HOSTING]
        page.refresh()
        self.assertTrue(page.stop_start.isVisibleTo(page))
        self.assertFalse(page.stop.isVisibleTo(page))
        with patch("sharever_connect.views.hosting.confirm", return_value=True) as asked:
            page.stop_start.click()
        self.assertIn("last save stays as it is", asked.call_args.args[2])
        self.hosting.stop_starting.assert_called_once_with()

    def test_the_server_log_dialog_shows_the_log_and_any_reason_it_cant(self):
        from sharever_connect.views.hosting import ServerLogDialog

        hosting = MagicMock()
        hosting.server_log.return_value = "Loading map"
        dialog = ServerLogDialog(None, hosting)
        self.assertEqual(dialog.text.toPlainText(), "Loading map")
        from sharever_connect.preparation_io import PrepareError

        hosting.server_log.side_effect = PrepareError("No world is running here.")
        dialog.reload()
        self.assertEqual(dialog.text.toPlainText(), "No world is running here.")
        dialog.timer.stop()
        dialog.deleteLater()

    def test_checkboxes_are_clearly_visible(self):
        sheet = self.app.styleSheet()
        self.assertIn("QCheckBox::indicator", sheet)
        self.assertIn("check.svg", sheet)

    def test_hidden_buttons_do_not_stay_hovered(self):
        from PySide6.QtCore import Qt

        window = self.make(IDLE)
        control = self.buttons(window.views[WORLDS], "New world")[0]
        control.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, True)
        control.hide()
        self.app.processEvents()
        self.assertFalse(control.testAttribute(Qt.WidgetAttribute.WA_UnderMouse))

    # Sharever Network ------------------------------------------------------------------------
    def firewall(self, window):
        return window.ctx.firewall.dialog

    def test_firewall_dialog_shows_once_and_not_now_is_remembered(self):
        window = self.make(with_network(LIVE, network(firewall="unknown")))
        self.assertIsNone(self.firewall(window))
        self.observe(with_network(LIVE, network(firewall="needs_permission")))
        dialog = self.firewall(window)
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.confirm_button.text(), "Allow")
        self.assertEqual(dialog.cancel_button.text(), "Not now")
        self.assertIn("doesn’t open your PC to the internet", dialog.detail.text())
        self.observe(with_network(LIVE, network(firewall="needs_permission")), times=3)
        self.assertIs(self.firewall(window), dialog)  # polls don't stack dialogs
        dialog.cancel_button.click()
        self.app.processEvents()
        self.assertIsNone(self.firewall(window))
        self.observe(with_network(LIVE, network(firewall="unknown")))
        self.observe(with_network(LIVE, network(firewall="needs_permission")))
        self.assertIsNone(self.firewall(window))  # "Not now" holds for this app session
        self.hosting.allow_network_firewall.assert_not_called()
        row = window.views[HOSTING].firewall_row
        self.assertFalse(row.isHidden())
        row.setup.click()
        self.assertTrue(self.firewall(window).isVisible())

    def test_allow_waits_for_windows_then_declined_retry_and_ok(self):
        window = self.make(with_network(LIVE, network(firewall="needs_permission")))
        self.app.processEvents()
        dialog = self.firewall(window)
        dialog.confirm_button.click()
        self.hosting.allow_network_firewall.assert_called_once_with()
        self.assertFalse(dialog.waiting.isHidden())
        self.assertEqual(dialog.waiting.text(), "Waiting for you to answer the Windows prompt…")
        self.assertEqual(dialog.ring.tone, "warning", "the ring turns while Windows asks")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.observe(with_network(LIVE, network(firewall="asking")))
        self.assertTrue(dialog.isVisible())
        self.observe(with_network(LIVE, network(firewall="declined")))
        self.assertFalse(dialog.declined.isHidden())
        self.assertIn("slightly higher ping", dialog.declined_text.text())
        self.assertTrue(dialog.waiting.isHidden())
        self.assertIn("permission is off", window.views[HOSTING].firewall_row.text.text())
        dialog.retry.click()
        self.assertEqual(self.hosting.allow_network_firewall.call_count, 2)
        self.observe(with_network(LIVE, network(firewall="asking")))
        with patch.object(window.toasts, "show") as toast:
            self.observe(with_network(LIVE, network(firewall="ok")))
        self.assertIsNone(self.firewall(window))
        toast.assert_called_once()
        self.assertEqual(toast.call_args[0][0], "Network permission set. Direct connections are on.")
        self.assertTrue(window.views[HOSTING].firewall_row.isHidden())

    def test_allow_with_nothing_to_ask_says_so(self):
        window = self.make(with_network(LIVE, network(firewall="needs_permission")))
        self.app.processEvents()
        self.hosting.allow_network_firewall.return_value = False
        dialog = self.firewall(window)
        dialog.confirm_button.click()
        self.assertTrue(dialog.waiting.isHidden())
        self.assertIn("Windows didn’t ask", dialog.note.text())

    def test_crew_rows_show_path_ping_and_loss(self):
        window = self.make(with_network(LIVE, network(hosted(ANNA, BEN, CARA, sessions=3))))
        crew = window.views[HOSTING].crew
        self.assertFalse(crew.isHidden())
        self.assertEqual(crew.summary.text(), "", "everybody is in: nothing to say")
        self.assertTrue(crew.empty.isHidden())
        anna, ben, cara = crew.members
        self.assertEqual((anna.name.text(), anna.path.text.text(), anna.ping.text()), ("Anna", "Direct", "38 ms"))
        self.assertEqual(anna.path.property("tone"), "success")
        self.assertTrue(anna.loss.isHidden())
        self.assertTrue(anna.warning.isHidden())
        self.assertEqual(ben.path.text.text(), "Relay")
        self.assertIn("Sharever Relay", ben.path.toolTip())
        self.assertTrue(ben.warning.isHidden())  # the badge already says relay
        self.assertEqual(cara.loss.text(), "2% loss")
        self.assertFalse(cara.warning.isHidden())
        self.assertIn("getting lost", cara.toolTip())
        details = window.views[HOSTING].detail_values
        self.assertEqual(details["Network game sessions"].text(), "3")
        self.assertEqual(details["Network game traffic"].text(), "On")

    def test_crew_empty_state_and_problem_banner(self):
        window = self.make(with_network(LIVE, network(hosted(problem="Can’t reach Sharever right now."))))
        crew = window.views[HOSTING].crew
        self.assertFalse(crew.empty.isHidden())
        self.assertIn("No one’s here yet", crew.empty.text())
        self.assertTrue(crew.fold.expanded, "it opens by itself when something is wrong")
        self.assertFalse(crew.problem_box.isHidden())
        self.assertIn("Can’t reach Sharever", crew.problem.text())
        self.observe(LIVE)
        self.assertTrue(crew.isHidden())

    def test_visiting_while_hosting_shows_both_and_leaves_only_the_visit(self):
        window = self.make(LIVE)
        self.hosting.join_target = FRIEND
        self.observe(with_network(LIVE, network(hosted(ANNA), visited(BEN))))
        home = window.views[HOME]
        self.assertFalse(home.again.isHidden(), "the world that runs here, on its own big card")
        self.assertEqual(home.again.card.title.text(), "Island Crew")
        self.assertTrue(home.hero.isHidden(), "said once")
        line = home.again.visit
        self.assertFalse(line.isHidden())
        self.assertTrue(home.now_box.isHidden(), "no big card on Home (the owner, 25 Dec)")
        self.assertEqual(line.title.text(), "Bob's Ragnarok")
        self.assertEqual(line.pill.text.text(), "Playing")
        self.assertEqual(line.meta.text(), "1 PC connected")
        self.assertIn("also visiting Bob's Ragnarok", home.summary.text())
        self.assertEqual(window.tray_status.text(), "Hosting Island Crew · Visiting Bob's Ragnarok")
        page = window.views[HOSTING]
        self.assertFalse(page.visit.isHidden())
        self.assertEqual(page.visit.title.text(), "Visiting Bob's Ragnarok")
        self.assertEqual((page.visit.path.text.text(), page.visit.ping.text()), ("Relay", "92 ms"))
        self.assertFalse(page.crew.isHidden())
        with patch("sharever_connect.views.network.confirm", return_value=False) as asked:
            line.go.click()
        self.assertEqual(asked.call_args[0][1:3], ("Leave Bob's Ragnarok?", "Your own world keeps running."))
        self.hosting.leave_friend.assert_not_called()
        with patch("sharever_connect.views.network.confirm", return_value=True):
            page.visit.leave.click()
        self.hosting.leave_friend.assert_called_once_with()
        self.hosting.save.assert_not_called()

    def test_visiting_alone_leaves_without_asking(self):
        window = self.make(IDLE)
        self.hosting.join_target = FRIEND
        self.observe(with_network(IDLE, network(visited(ANNA, traffic="waiting_for_host", sessions=0))))
        home = window.views[HOME]
        self.assertEqual(home.again.visit.pill.text.text(), "Connected")
        self.assertTrue(home.again.card.isHidden(), "one line: where he is now")
        self.assertEqual(home.summary.text(), "You’re visiting Bob's Ragnarok.")
        self.assertEqual(window.tray_status.text(), "Visiting Bob's Ragnarok")
        with patch("sharever_connect.views.network.confirm") as asked:
            home.again.visit.go.click()
        asked.assert_not_called()
        self.hosting.leave_friend.assert_called_once_with()
        self.observe(with_network(IDLE, network()))
        self.assertTrue(home.again.visit.isHidden())
        self.assertFalse(home.again.card.isHidden())
        self.assertEqual(window.tray_status.text(), "No world running")

    def test_network_notices_speak_once_per_transition(self):
        window = self.make(with_network(LIVE, network(hosted(ANNA))))
        clock = [10_000.0]
        window.ctx.notifier.clock = lambda: clock[0]
        window.ctx.notifier.started_at = None
        self.observe(with_network(LIVE, network(hosted(ANNA))))
        self.assertEqual(self.notes, [])
        self.observe(with_network(LIVE, network(hosted(ANNA, CARA))), times=3)
        self.assertEqual(self.kinds(), ["crew_joined"])
        self.assertEqual((self.notes[0].title, self.notes[0].body), ("A friend is in your world", "Cara"))
        self.notes.clear()
        relay = replace(ANNA, path="relay")
        self.observe(with_network(LIVE, network(hosted(relay, CARA))), times=3)
        self.assertEqual([n.title for n in self.notes], ["Connected through the Sharever Relay"])
        self.notes.clear()
        self.observe(with_network(LIVE, network(hosted(replace(relay, state="reconnecting"), CARA))))
        self.observe(with_network(LIVE, network(hosted(relay, CARA))))
        self.assertEqual(self.notes, [])  # reconnecting is not leaving
        self.observe(with_network(LIVE, network(hosted(relay))), times=1)
        self.assertEqual(self.notes, [])   # one read without Cara isn't enough
        self.observe(with_network(LIVE, network(hosted(relay))), times=1)
        self.assertEqual([(n.title, n.body) for n in self.notes], [("A friend left your world", "Cara")])
        self.notes.clear()
        clock[0] += 1000   # long after the world started
        broken = with_network(LIVE, network(hosted(relay), problem="Sharever Network stopped. Reconnecting, "
                                                                   "usually within a few seconds…"))
        self.observe(broken, times=3)
        self.assertEqual(self.notes, [])   # a short hiccup isn't announced
        clock[0] += 60
        self.observe(broken, times=3)
        self.assertEqual(self.kinds(), ["network_problem"])
        self.assertIn("Reconnecting", self.notes[0].body)
        self.observe(with_network(LIVE, network(hosted(relay))), times=3)
        self.assertEqual(self.kinds(), ["network_problem", "network_ok"])

    def test_network_problems_wait_until_the_world_has_started(self):
        window = self.make(with_network(starting(), network(hosted(ANNA))))
        clock = [500.0]
        window.ctx.notifier.clock = lambda: clock[0]
        window.ctx.notifier.started_at = None
        broken = network(hosted(ANNA), problem="Sharever Network is starting.")
        self.observe(with_network(starting(), broken), times=3)
        clock[0] += 120
        self.observe(with_network(starting(), broken), times=3)
        self.assertNotIn("network_problem", self.kinds())   # still starting: nothing to reach yet
        self.observe(with_network(LIVE, broken), times=2)
        clock[0] += 120
        self.observe(with_network(LIVE, broken), times=2)
        self.assertNotIn("network_problem", self.kinds())   # within 3 minutes of the start
        clock[0] += 200
        self.observe(with_network(LIVE, broken), times=2)
        self.assertIn("network_problem", self.kinds())

    def test_joining_a_world_its_host_still_starts_isnt_announced_as_a_problem(self):
        from sharever_connect.network_link import PROBLEMS
        window = self.make(with_network(IDLE, network()))
        clock = [500.0]
        window.ctx.notifier.clock = lambda: clock[0]
        window.ctx.notifier.started_at = None
        self.observe(with_network(IDLE, network()), times=1)
        refused = replace(visited(), problem=PROBLEMS["forbidden"], backend_error="forbidden")
        self.observe(with_network(IDLE, network(refused)), times=2)
        clock[0] += 120     # the host's world is still starting: sharever.app refuses guests for a while
        self.observe(with_network(IDLE, network(refused)), times=2)
        self.assertNotIn("network_problem", self.kinds())
        clock[0] += 100     # past three minutes it's worth a look
        self.observe(with_network(IDLE, network(refused)), times=2)
        self.assertIn("network_problem", self.kinds())

    def test_a_friends_world_that_isnt_running_yet_never_makes_a_notice(self):
        from sharever_connect.network_link import PROBLEMS
        window = self.make(with_network(IDLE, network()))
        clock = [500.0]
        window.ctx.notifier.clock = lambda: clock[0]
        window.ctx.notifier.started_at = None
        self.observe(with_network(IDLE, network()), times=1)
        waiting = replace(visited(), problem=PROBLEMS["not_running"], backend_error="not_running")
        for _ in range(3):
            clock[0] += 200
            self.observe(with_network(IDLE, network(waiting, problem=PROBLEMS["not_running"])), times=2)
        self.assertNotIn("network_problem", self.kinds())

    def test_members_dropping_as_the_world_stops_are_not_announced(self):
        window = self.make(with_network(LIVE, network(hosted(ANNA, CARA))))
        self.observe(with_network(LIVE, network(hosted(ANNA, CARA))))
        window.ctx.notifier.expect_stop()
        self.observe(with_network(LIVE, network(hosted())), times=3)
        self.assertNotIn("crew_left", self.kinds())

    def test_members_are_kept_while_the_network_read_fails(self):
        window = self.make(with_network(LIVE, network(hosted(ANNA, CARA))))
        self.observe(with_network(LIVE, network(hosted(ANNA, CARA))))
        self.observe(with_network(LIVE, network(hosted(), problem="Sharever Network stopped.")), times=4)
        self.observe(with_network(LIVE, network(hosted(ANNA, CARA))), times=2)
        self.assertNotIn("crew_left", self.kinds())

    def test_network_notices_respect_the_switches(self):
        window = self.make(with_network(LIVE, network(hosted(ANNA))))
        window.ui.set(notify_players=False)
        self.observe(with_network(LIVE, network(hosted(ANNA, BEN))))
        self.assertEqual(self.notes, [])
        window.ui.set(notifications=False)
        self.observe(with_network(LIVE, network(hosted(replace(ANNA, path="relay"), BEN), problem="Oops")))
        self.assertEqual(self.notes, [])

    def test_home_says_a_visit_on_one_line_and_its_page_has_the_steps(self):
        """The owner, 25 Dec, of the big card with the steps, the ping and the technical details on Home: "ezt a home
        page-en nem kéne írnia"."""
        from sharever_connect.views.network import VisitCard
        window = self.make(IDLE)
        home, line = window.views[HOME], window.views[HOME].again.visit
        self.assertEqual(home.findChildren(VisitCard), [])
        self.assertTrue(line.isHidden())
        height = None
        self.hosting.join_target = FRIEND
        for stage, joining, state in ((JoinStage.CHECKING, True, IDLE),
                                      (JoinStage.IN_GAME, True, with_network(IDLE, network(visited(BEN, sessions=1)))),
                                      (JoinStage.CONNECTED, False, with_network(IDLE, network(visited(BEN, sessions=1))))):
            self.hosting.join_stage, self.hosting.joining = stage, joining
            self.observe(state)
            self.assertEqual((line.isHidden(), line.title.text()), (False, "Bob's Ragnarok"))
            self.assertIn(line.sizeHint().height(), (height, line.sizeHint().height()) if height is None else (height,))
            height = line.sizeHint().height()
            if stage is JoinStage.CHECKING:
                self.assertEqual((line.pill.text.text(), line.go.text()), ("Joining…", "Cancel"))
            elif stage is JoinStage.IN_GAME:
                self.assertEqual(line.meta.text(), "In ARK: Join ARK › Bob's Ragnarok [Sharever]")
            else:
                self.assertEqual((line.pill.text.text(), line.go.text()), ("Playing", "Leave world"))
        window.open_view(HOME)
        line.click()
        self.assertEqual(window.stack.currentIndex(), HOSTING)
        self.assertFalse(window.views[HOSTING].visit.isHidden(), "the steps and the connection")

    def test_leave_is_coming_soon_without_an_engine_method(self):
        window = self.make(IDLE)
        del self.hosting.leave_friend
        self.observe(with_network(IDLE, network(visited(ANNA))))
        leave = window.views[HOSTING].visit.leave
        self.assertFalse(leave.isEnabled())
        self.assertEqual(leave.toolTip(), "Coming soon")


    # Crew worlds and handoffs ----------------------------------------------------------------
    def crew(self, window, items=CREW_WORLDS):
        from sharever_connect.views.state import CrewWorldsModel
        window.ctx.crew_worlds = CrewWorldsModel(self.hosting, source=lambda: items)
        self.observe(self.hosting.evidence)

    def test_crew_worlds_model_is_empty_until_the_engine_lists_them(self):
        from sharever_connect.views.state import CrewWorldsModel
        self.assertEqual(CrewWorldsModel(self.make(IDLE).ctx.hosting).worlds(), [])
        self.hosting.crew_worlds = [{"worldId": "w", "name": "N", "hostName": "H", "running": True,
                                     "ports": [7777, 27015], "map": "TheIsland"}, {"bad": 1}]
        self.hosting.refresh_crew_worlds = MagicMock()
        model = CrewWorldsModel(self.hosting)
        model.refresh()
        self.hosting.refresh_crew_worlds.assert_called_once_with()
        (world,) = model.worlds()
        self.assertEqual((world.name, world.host_name, world.running), ("N", "H", True))
        self.assertTrue(world.target().remote)

    def test_crew_worlds_empty_state_has_no_link_out(self):
        window = self.make(IDLE)
        card = window.views[WORLDS].friends
        self.assertFalse(card.empty.isHidden())
        self.assertIn("Nothing shared with you yet", card.empty_text.text())
        self.assertFalse(hasattr(card, "web"), "21 Dec web cleanup: no sharever.app/app/worlds link")

    def test_join_a_running_friend_world_and_see_the_visit(self):
        window = self.make(IDLE)
        self.crew(window)
        card = window.views[WORLDS].friends
        self.assertTrue(card.empty.isHidden())
        bob, anna = card.joins.values()
        self.assertTrue(bob.isEnabled())
        self.assertFalse(anna.isEnabled())
        self.assertEqual(anna.toolTip(), "Anna isn’t hosting right now.")
        texts = [item.text() for item in card.findChildren(QLabel)]
        self.assertIn("hosted by Bob · Ragnarok", texts)
        self.assertIn("Online", texts)
        self.assertIn("Offline", texts)

        def join(target):
            self.hosting.join_target, self.hosting.joining = target, True
            self.hosting.join_stage = JoinStage.CHECKING
            return True
        self.hosting.request_join_friend.side_effect = join
        bob.click()
        self.app.processEvents()
        target = self.hosting.request_join_friend.call_args[0][0]
        self.assertEqual((target.world, target.session, target.remote), (FRIEND_WORLD, "Bob's Ragnarok", True))
        self.assertEqual(window.stack.currentIndex(), HOSTING, "what to pick in ARK is in sight at once")
        visit = window.views[HOSTING].visit
        self.assertFalse(visit.isHidden())
        self.assertEqual(visit.title.text(), "Joining Bob's Ragnarok")
        self.assertEqual(visit.leave.text(), "Cancel")
        self.assertFalse(bob.isEnabled())  # one join at a time
        visit.leave.click()
        self.hosting.cancel_join.assert_called_once_with()
        self.hosting.joining = False
        self.observe(with_network(IDLE, network(visited(BEN))))
        self.assertEqual(visit.title.text(), "Visiting Bob's Ragnarok")
        self.assertEqual(visit.leave.text(), "Leave world")
        self.assertEqual(len(card.joins), 2)


    def test_join_with_ark_open_shows_the_steps_once_the_world_answers(self):
        """0.5.2: ARK was open, Join was off, and the friend looked for the world in ARK in vain."""
        from unittest.mock import patch
        from sharever_connect.views.network import OpenArkDialog
        window = self.make(IDLE)
        self.hosting.ark_client_open = True
        self.crew(window)
        bob = next(iter(window.views[WORLDS].friends.joins.values()))
        self.assertTrue(bob.isEnabled())

        def stage(value):
            self.hosting.join_stage = value
            self.hosting.joining = value in (JoinStage.CHECKING, JoinStage.OPEN_CONNECTING)
            self.observe(self.hosting.evidence)

        def join(target):
            self.hosting.join_target, self.hosting.joining = target, True
            self.hosting.join_stage = JoinStage.CHECKING
            return True
        self.hosting.request_join_friend.side_effect = join
        bob.click()
        self.app.processEvents()
        (dialog,) = window.findChildren(OpenArkDialog)
        self.assertEqual(dialog.heading.text(), "Joining Bob's Ragnarok")
        self.assertFalse(dialog.confirm_button.isEnabled())
        stage(JoinStage.OPEN_CONNECTING)
        self.assertFalse(dialog.confirm_button.isEnabled())   # ARK couldn't find it yet
        self.assertNotIn("Refresh", dialog.detail.text())
        self.hosting.evidence = with_network(IDLE, network(visited(BEN, sessions=1)))
        stage(JoinStage.IN_OPEN_ARK)
        self.assertEqual(dialog.heading.text(), "Bob's Ragnarok is ready in ARK")
        self.assertEqual(dialog.presses.shown, ("Main menu", "Join ARK", "Session Filter: LAN", "Refresh",
                                                "Bob's Ragnarok [Sharever]"))
        self.assertFalse(dialog.presses.isHidden())
        with patch("sharever_connect.views.network.show_ark", return_value=False):
            dialog.confirm_button.click()
        self.assertTrue(dialog.isVisible())
        self.assertIn("Switch to ARK yourself", dialog.detail.text())
        with patch("sharever_connect.views.network.show_ark", return_value=True) as shown:
            dialog.confirm_button.click()
        shown.assert_called_once_with()
        self.assertFalse(dialog.isVisible())
        visit = window.views[HOSTING].visit   # the steps stay on the card until the player is in
        self.assertFalse(visit.steps.isHidden())
        self.assertIn("Session Filter: LAN", visit.steps.presses.shown)
        self.assertEqual(visit.pill.text.text(), "Connected")   # a Refresh opens a session too: not "Playing" yet
        stage(JoinStage.CONNECTED)
        self.assertTrue(visit.steps.isHidden())
        self.assertEqual(visit.pill.text.text(), "Playing")

    def test_the_visit_card_keeps_the_way_in_until_the_player_is_in(self):
        """23 Dec: once the friend's world showed up on the network, the card dropped what to pick in ARK and said
        "Playing" after one Refresh of ARK's list."""
        from sharever_connect.views import way_in
        window = self.make(IDLE)
        visit = window.views[HOSTING].visit
        self.hosting.join_target = FRIEND
        self.hosting.evidence = with_network(IDLE, network(visited(BEN, sessions=1)))
        for stage in (JoinStage.IN_GAME, JoinStage.STILL_LOADING):
            self.hosting.join_stage, self.hosting.joining = stage, True
            self.observe(self.hosting.evidence)
            self.assertFalse(visit.steps.isHidden())
            self.assertEqual(visit.steps.presses.text(), "Join ARK › Bob's Ragnarok [Sharever]")
            self.assertEqual(visit.steps.track.at(), way_in.PICK)
            self.assertEqual(visit.pill.text.text(), "Connected")
        self.hosting.join_stage, self.hosting.joining = JoinStage.CONNECTED, False
        self.observe(self.hosting.evidence)
        self.assertTrue(visit.steps.isHidden())
        self.assertEqual(visit.pill.text.text(), "Playing")

    def test_a_friends_join_that_ends_is_said_on_a_pc_that_hosts_nothing(self):
        from unittest.mock import patch
        window = self.make(IDLE)
        self.hosting.join_target, self.hosting.join_stage = FRIEND, JoinStage.IN_GAME
        self.observe(IDLE)
        with patch.object(type(window), "in_front", return_value=True), \
                patch.object(window.toasts, "show") as shown:
            self.hosting.join_stage = JoinStage.GAME_CLOSED
            self.observe(IDLE)
        shown.assert_called_once()
        self.assertEqual(shown.call_args[0][:2], ("Couldn’t join",
                                                   f"Bob's Ragnarok: {JoinStage.GAME_CLOSED.message}"))

    def test_the_open_ark_window_says_why_when_it_cant_work_and_goes_when_the_join_ends(self):
        from sharever_connect.views.network import OpenArkDialog, guide_open_ark
        window = self.make(IDLE)
        self.hosting.join_target, self.hosting.join_stage = FRIEND, JoinStage.CHECKING
        guide_open_ark(window.ctx, FRIEND)
        dialog = guide_open_ark(window.ctx, FRIEND)   # Join pressed again: one window, never two
        self.app.processEvents()
        self.assertEqual(window.findChildren(OpenArkDialog), [dialog])
        self.assertFalse(dialog.isModal())
        self.assertIsNone(dialog.scrim)               # the rest of Connect stays bright and usable
        self.hosting.join_stage = JoinStage.NO_LAN_PORT
        self.observe(IDLE)
        self.assertEqual(dialog.heading.text(), "Couldn’t join Bob's Ragnarok")
        self.assertIn("Close ARK, then press Join.", dialog.detail.text())
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.reject()
        self.app.processEvents()
        self.hosting.cancel_join.assert_not_called()    # closing it ends neither the join nor the visit
        self.hosting.leave_friend.assert_not_called()
        self.hosting.join_stage = JoinStage.IN_OPEN_ARK
        guide_open_ark(window.ctx, FRIEND)
        self.hosting.join_stage = JoinStage.CANCELLED   # ARK closed, or Leave world
        self.observe(IDLE)
        self.assertEqual(window.findChildren(OpenArkDialog), [])

    def crew_cards(self, window):
        return {"Worlds": window.views[WORLDS].friends}   # Home no longer lists crew worlds (0.3.9)

    def test_offline_crew_worlds_never_offer_join(self):
        # Regression (0.3.0 live test): Join was on for an offline world. A string "false" read as running,
        # and a world listed twice (old host and new host) left one row's Join at its enabled default.
        def entry(world, host, running=..., ports=(7777, 27015)):
            item = {"worldId": world, "name": f"{host}'s world", "hostName": host, "map": "TheIsland", "ports": ports}
            if running is not ...:
                item["running"] = running
            return item

        cases = {"False": [entry(FRIEND_WORLD, "Bob", False)],
                 "string false": [entry(FRIEND_WORLD, "Bob", "false")],
                 "missing": [entry(FRIEND_WORLD, "Bob")],
                 "tuple string false": [(FRIEND_WORLD, "Bob's world", "Bob", "false", "TheIsland", (7777, 27015))],
                 "listed twice, both offline": [entry(FRIEND_WORLD, "Bob", False), entry(FRIEND_WORLD, "Ann", "false")]}
        for case, items in cases.items():
            window = self.make(IDLE)
            self.crew(window, items)
            for page, card in self.crew_cards(window).items():
                with self.subTest(case=case, page=page):
                    joins = [item for item in card.findChildren(QPushButton) if item.accessibleName().startswith("Join ")]
                    self.assertEqual(len(joins), 1)
                    self.assertFalse(joins[0].isEnabled())
                    self.assertEqual(joins[0].toolTip(), "Bob isn’t hosting right now.")
                    texts = [item.text() for item in card.findChildren(QLabel)]
                    self.assertIn("Not running right now", texts)
                    self.assertIn("Offline", texts)

    def test_crew_world_listed_twice_keeps_the_joinable_entry(self):
        items = [{"worldId": FRIEND_WORLD, "name": "Bob's world", "hostName": "Bob", "running": False,
                  "ports": None, "map": "TheIsland"},
                 {"worldId": FRIEND_WORLD, "name": "Bob's world", "hostName": "Ann", "running": True,
                  "ports": (7777, 27015), "map": "TheIsland"}]
        window = self.make(IDLE)
        self.crew(window, items)
        for page, card in self.crew_cards(window).items():
            with self.subTest(page=page):
                joins = [item for item in card.findChildren(QPushButton) if item.accessibleName().startswith("Join ")]
                self.assertEqual(len(joins), 1)
                self.assertTrue(joins[0].isEnabled())
                self.assertNotIn("Not running right now", [item.text() for item in card.findChildren(QLabel)])

    def test_running_crew_world_without_ports_cannot_be_joined(self):
        window = self.make(IDLE)
        self.crew(window, [{"worldId": FRIEND_WORLD, "name": "Bob's world", "hostName": "Bob", "running": True,
                            "ports": None, "map": "TheIsland"}])
        for page, card in self.crew_cards(window).items():
            with self.subTest(page=page):
                join = card.joins[FRIEND_WORLD]
                self.assertFalse(join.isEnabled())
                self.assertEqual(join.toolTip(), "Connect can’t reach this world yet. Try again in a few seconds.")
                self.assertNotIn("Not running right now", [item.text() for item in card.findChildren(QLabel)])

    def test_visit_card_prefers_the_network_names_when_they_exist(self):
        window = self.make(IDLE)
        guest = replace(visited(ANNA, replace(BEN, path="relay", ping_ms=90)), world_name="Ragnarok Nights",
                        host_name="Bob", self_path="direct", self_ping_ms=24)
        self.observe(with_network(IDLE, network(guest)))
        visit = window.views[HOSTING].visit
        self.assertEqual(visit.title.text(), "Visiting Ragnarok Nights")
        self.assertIn("Hosted by Bob", visit.meta.text())
        self.assertEqual((visit.path.text.text(), visit.ping.text()), ("Direct", "24 ms"))

    def test_handoff_states(self):
        from sharever_connect.views.state import Handoff, HandoffModel
        window = self.make(LIVE)
        page, home = window.views[HOSTING].handoff, window.views[HOME].handoff
        self.assertTrue(page.isHidden())
        current = [Handoff("handing_off", "Island Crew", step="Saving the world…")]
        window.ctx.handoff = HandoffModel(self.hosting, source=lambda: current[0])
        self.hosting.retry_handoff = MagicMock()
        self.observe(LIVE)
        self.assertEqual(page.title.text(), "Changing host…")
        self.assertEqual(page.detail.text(), "Saving the world…")
        self.assertFalse(page.activity.isHidden())
        self.assertFalse(home.isHidden())
        current[0] = Handoff("progress", "Island Crew", done=0.42, seconds_left=190)
        self.observe(LIVE)
        self.assertEqual(page.detail.text(), "42% · about 3 min left")
        self.assertFalse(page.meter.isHidden())
        self.assertAlmostEqual(page.meter.value, 0.42)
        current[0] = Handoff("ready", "Island Crew")
        self.observe(LIVE)
        self.assertEqual(page.title.text(), "Ready. This PC can host it now")
        self.assertFalse(page.eyebrow.isHidden())
        self.assertIn("The adventure didn", home.eyebrow.text())
        self.assertFalse(hasattr(page, "open"), "21 Dec web cleanup: no sharever.app/app/worlds link")
        current[0] = Handoff("superseded", "Island Crew")
        self.observe(LIVE)
        self.assertEqual(page.title.text(), "Someone else took over this world. Nothing was lost.")
        self.assertFalse(hasattr(page, "open"))
        current[0] = Handoff("failed", "Island Crew", error="Couldn’t upload the save.")
        self.observe(LIVE)
        self.assertFalse(page.retry.isHidden())
        page.retry.click()
        self.hosting.retry_handoff.assert_called_once_with()


    # Handovers from the engine ---------------------------------------------------------------
    def handovers(self, window, *statuses, safe=False, sent=None, targets=()):
        self.hosting.retry_handoff = getattr(self.hosting, "retry_handoff", None) or MagicMock(return_value=True)
        self.observe(replace(self.hosting.evidence, handovers=tuple(statuses), safe_to_shutdown=safe,
                             replica_last_sent=sent, replica_targets=targets))

    def test_handovers_drive_the_card_through_every_stage(self):
        from sharever_connect.handover import HandoverStatus
        window = self.make(LIVE)
        self.hosting.worlds = WORLD_LIST + (World(uuid.UUID(OWN_WORLD).hex, "TheIsland", "Island Crew", "x"),)
        page, home = window.views[HOSTING].handoff, window.views[HOME].handoff
        self.assertTrue(page.isHidden())
        self.handovers(window, HandoverStatus("h1", OWN_WORLD, "source", "packing",
                                              message="Packing your world for its new host…"))
        self.assertEqual(page.title.text(), "Changing host…")
        self.assertEqual(page.detail.text(), "Packing your world for its new host…")
        self.assertFalse(page.activity.isHidden())
        self.assertFalse(home.isHidden())
        self.handovers(window, HandoverStatus("h1", OWN_WORLD, "source", "sending", 0.42,
                                              "Sending your world to its new host…"))
        self.assertEqual(page.title.text(), "Sending Island Crew to its new host")
        self.assertEqual(page.detail.text(), "42% · Sending your world to its new host…")
        self.assertFalse(page.meter.isHidden())
        self.assertAlmostEqual(page.meter.value, 0.42)
        self.handovers(window, HandoverStatus("h1", OWN_WORLD, "target", "ready", message="Ready"))
        self.assertEqual(page.title.text(), "Ready. This PC can host it now")
        self.assertFalse(hasattr(page, "open"))   # no links out to sharever.app (build12, the owner)
        self.handovers(window, HandoverStatus("h1", OWN_WORLD, "source", "failed", error="Couldn’t send the world."))
        self.assertEqual(page.title.text(), "The host change didn’t finish")
        self.assertEqual(page.detail.text(), "Couldn’t send the world.")
        self.assertTrue(page.retry.isEnabled())
        page.retry.click()
        self.hosting.retry_handoff.assert_called_once_with()

    def test_retrying_handover_shows_activity_and_keeps_retry_disabled(self):
        from sharever_connect.handover import HandoverStatus
        window = self.make(LIVE)
        page, home = window.views[HOSTING].handoff, window.views[HOME].handoff
        self.handovers(window, HandoverStatus("h1", OWN_WORLD, "source", "failed", message="Sending…",
                                              error="Can’t reach Sharever right now. Connect keeps trying.",
                                              retrying=True))
        for card in (page, home):
            self.assertEqual(card.title.text(), "Retrying…")
            self.assertIn("Connect keeps trying", card.detail.text())
            self.assertFalse(card.activity.isHidden())
            self.assertFalse(card.retry.isHidden())
            self.assertFalse(card.retry.isEnabled())

    def test_several_handovers_stack_as_rows(self):
        from sharever_connect.handover import HandoverStatus
        window = self.make(IDLE)
        self.hosting.crew_worlds = [{"worldId": FRIEND_WORLD, "name": "Bob's Ragnarok", "hostName": "Bob",
                                     "running": False, "ports": None, "map": "Ragnarok"}]
        page = window.views[HOSTING].handoff
        self.handovers(window, HandoverStatus("h0", OWN_WORLD, "source", "superseded",
                                              message="Your world moved to another PC."),
                       HandoverStatus("h1", FRIEND_WORLD, "target", "fetching", 0.5, "Downloading the world…"))
        shown = [row for row in page.rows if not row.isHidden()]
        self.assertEqual([row.title.text() for row in shown],
                         ["Someone else took over this world. Nothing was lost.", "Receiving Bob's Ragnarok"])
        self.handovers(window, HandoverStatus("h1", FRIEND_WORLD, "target", "importing", message="Checking…"))
        self.assertEqual([row.title.text() for row in page.rows if not row.isHidden()], ["Changing host…"])

    def test_safe_to_shutdown_pill_and_one_toast(self):
        from sharever_connect.handover import HandoverStatus
        window = self.make(IDLE)
        page, home = window.views[HOSTING].handoff, window.views[HOME].handoff
        delivered = HandoverStatus("h1", OWN_WORLD, "source", "delivered", message="Your world is with its new host.")
        self.handovers(window, delivered, safe=False)
        self.assertTrue(page.safe.isHidden())
        self.handovers(window, delivered, safe=True)
        self.handovers(window, delivered, safe=True)
        for card in (page, home):
            self.assertFalse(card.isHidden())
            self.assertFalse(card.safe.isHidden())
            self.assertEqual(card.safe.text.text(), "Safe to turn off your PC")
        self.assertEqual(page.title.text(), "Your world is with its new host")
        self.assertFalse(hasattr(page, "open"))
        self.assertEqual(self.kinds().count("safe_to_shutdown"), 1)
        note = next(note for note in self.notes if note.kind == "safe_to_shutdown")
        self.assertEqual(f"{note.title} {note.body}", "Your world is safe with your crew. You can turn off your PC.")

    def test_safe_to_shutdown_toast_respects_the_switch(self):
        window = self.make(IDLE)
        window.ui.set(notifications=False)
        self.handovers(window, safe=True)
        self.assertNotIn("safe_to_shutdown", self.kinds())
        self.assertFalse(window.views[HOME].handoff.safe.isHidden())

    def test_crew_copies_in_technical_details(self):
        window = self.make(LIVE)
        details = window.views[HOSTING].detail_values
        self.assertEqual(details["Crew copies"].text(), "—")
        self.handovers(window, sent=time.time() - 300, targets=("d1", "d2"))
        self.assertEqual(details["Crew copies"].text(), "Last copy sent 5 min ago to 2 crew PCs")
        self.handovers(window, sent=time.time() - 10, targets=("d1",))
        self.assertEqual(details["Crew copies"].text(), "Last copy sent just now to 1 crew PC")

    # Crew worlds from the engine -------------------------------------------------------------
    def test_crew_worlds_read_the_engine_list_and_keep_it_on_error(self):
        window = self.make(IDLE)
        self.hosting.crew_worlds = [
            {"worldId": FRIEND_WORLD, "name": "Bob's Ragnarok", "hostName": "Bob", "hostDeviceId": "d1",
             "running": True, "ports": (7777, 27015), "map": "Ragnarok"},
            {"worldId": OWN_WORLD, "name": "Anna's Island", "hostName": "Anna", "hostDeviceId": "d2",
             "running": True, "ports": None, "map": "TheIsland"}]
        self.hosting.crew_error = ""
        self.hosting.refresh_crew_worlds = MagicMock(return_value=False)
        self.observe(IDLE)
        card = window.views[WORLDS].friends
        self.assertTrue(self.hosting.refresh_crew_worlds.called)  # asked on the normal poll; throttled there
        bob, anna = card.joins[FRIEND_WORLD], card.joins[OWN_WORLD]
        self.assertTrue(bob.isEnabled())
        self.assertFalse(anna.isEnabled())
        self.assertEqual(anna.toolTip(), "Connect can’t reach this world yet. Try again in a few seconds.")
        self.assertTrue(card.error.isHidden())
        self.hosting.crew_error = "Sharever didn’t answer."
        self.observe(IDLE)
        self.assertFalse(card.error.isHidden())
        self.assertEqual(card.error.text(), "Couldn’t refresh your crew’s worlds. Sharever didn’t answer.")
        self.assertEqual(len(card.joins), 2)  # the old list stays
        self.hosting.crew_error = "Couldn’t load your crew’s worlds. Connect tries again."
        self.observe(IDLE)
        self.assertEqual(card.error.text(), "Couldn’t load your crew’s worlds. Connect tries again.")
        bob.click()
        target = self.hosting.request_join_friend.call_args[0][0]
        self.assertEqual((target.game_port, target.query_port, target.remote), (7777, 27015, True))

    def test_crew_worlds_refresh_when_the_page_shows(self):
        window = self.make(IDLE)
        self.hosting.refresh_crew_worlds = MagicMock(return_value=False)
        window.open_view(WORLDS)
        self.app.processEvents()
        self.assertTrue(self.hosting.refresh_crew_worlds.called)

    def test_host_member_gets_a_host_pill(self):
        window = self.make(LIVE)
        self.observe(with_network(LIVE, network(hosted(ANNA, replace(BEN, is_host=True, device_id="d2")))))
        rows = window.views[HOSTING].crew.members
        self.assertEqual([row.host.isHidden() for row in rows], [True, False])
        self.assertEqual(rows[1].host.text.text(), "Host")
        self.assertIn("Host", rows[1].accessibleName())


    # World copies (Sharever Network transfers) ------------------------------------------------
    def copies(self, *items, evidence=None, network_status=None):
        evidence = evidence or self.hosting.evidence
        if network_status is not None:
            evidence = replace(evidence, network=network_status)
        self.observe(replace(evidence, transfers=tuple(items)))

    def test_transfer_rows_word_every_state(self):
        window = self.make(LIVE)
        page = window.views[HOSTING]
        page.technical.set_expanded(True, animate=False)
        clock = [100.0]
        window.ctx.transfers.clock = lambda: clock[0]
        self.assertTrue(page.copy_list.isHidden())
        expected = {"offered": "Waiting…", "waiting": "Waiting…", "running": "Copying", "verifying": "Checking",
                    "done": "Done", "failed": "Failed", "cancelled": "Cancelled"}
        for state, word in expected.items():
            self.copies(copy(state=state, error="Couldn’t move the world file. Connect tries again."
                             if state == "failed" else ""))
            [row] = page.copy_list.rows.values()
            self.assertEqual(row.state.text(), word)
            self.assertEqual(row.title.text(), "Sending world copy")
            self.assertEqual(row.icon.accessibleName(), "Upload")
            self.assertEqual(row.error.isHidden(), state != "failed")
        self.assertEqual(row.error.text(), "")
        self.copies(copy(direction="receive", state="failed", error="Couldn’t move the world file. Connect tries again."))
        [row] = page.copy_list.rows.values()
        self.assertEqual(row.title.text(), "Receiving world copy")
        self.assertEqual(row.icon.accessibleName(), "Download")
        self.assertEqual(row.error.text(), "Couldn’t move the world file. Connect tries again.")
        self.assertEqual(row.toolTip(), "copy " + SHA[:6])
        texts = " ".join(label.text() + label.toolTip() for label in page.findChildren(QLabel))
        self.assertNotIn(SHA, texts + row.accessibleName())

    def test_transfer_formatting(self):
        from sharever_connect.views.state import amount_text, running_transfers_text, seconds_left_text, transfer_detail
        self.assertEqual(seconds_left_text(None), "")
        self.assertEqual(seconds_left_text(0), "less than a minute left")
        self.assertEqual(seconds_left_text(59), "less than a minute left")
        self.assertEqual(seconds_left_text(60), "about 1 min left")
        self.assertEqual(seconds_left_text(190), "about 3 min left")
        self.assertEqual(seconds_left_text(True), "")
        self.assertEqual(amount_text(0, 0), "")
        self.assertEqual(amount_text(120 * 1024**2, 800 * 1024**2), "120 of 800 MB · 15%")
        self.assertEqual(amount_text(int(1.2 * 1024**3), int(3.4 * 1024**3)), "1.2 of 3.4 GB · 35%")
        item = dict(copy(), bytes=300 * 1024**2, size=600 * 1024**2, seconds_left=150)
        self.assertEqual(transfer_detail(item), "300 of 600 MB · 50% · about 2 min left")
        self.assertEqual(transfer_detail(dict(item, seconds_left=None)), "300 of 600 MB · 50%")
        self.assertEqual(transfer_detail(dict(item, state="done", bytes=item["size"])), "600 of 600 MB · 100%")
        self.assertEqual(running_transfers_text([item]), "Sending world copy · 50% · about 2 min left")
        self.assertEqual(running_transfers_text([item, item]), "2 world copies in progress")
        self.assertEqual(running_transfers_text([]), "")

    def test_finished_copies_leave_after_thirty_seconds(self):
        window = self.make(LIVE)
        page = window.views[HOSTING]
        clock = [100.0]
        window.ctx.transfers.clock = lambda: clock[0]
        failed = copy(transfer="b" * 64, state="failed", error="Couldn’t move the world file. Connect tries again.")
        self.copies(copy(state="running"), failed)
        self.assertEqual(len(page.copy_list.rows), 2)
        self.assertFalse(page.copy_list.hide_timer.isActive())
        self.copies(copy(state="done", bytes=SIZE), failed)
        self.assertEqual(len(page.copy_list.rows), 2)
        self.assertTrue(page.copy_list.hide_timer.isActive())
        self.assertAlmostEqual(window.ctx.transfers.next_hide(), 30)
        clock[0] += 29
        self.copies(copy(state="done", bytes=SIZE), failed)
        self.assertEqual(len(page.copy_list.rows), 2)
        clock[0] += 1
        page.copy_list.hide_timer.timeout.emit()
        self.assertEqual(list(page.copy_list.rows), [("b" * 64, "send")])  # failed copies stay
        self.copies(copy(state="done", bytes=SIZE), copy(transfer="c" * 64, state="cancelled"))
        self.assertEqual(list(page.copy_list.rows), [("c" * 64, "send")])
        clock[0] += 31
        self.copies(copy(state="done", bytes=SIZE), copy(transfer="c" * 64, state="cancelled"))
        self.assertTrue(page.copy_list.isHidden())
        self.assertTrue(page.copies.isHidden())

    def test_running_copy_shows_on_the_state_card_and_in_technical_details(self):
        window = self.make(LIVE)
        page = window.views[HOSTING]
        self.copies(copy(state="running", bytes=SIZE // 4, seconds_left=200))
        self.assertFalse(page.copying.isHidden())
        self.assertEqual(page.copying.text(), "Sending world copy · 25% · about 3 min left")
        page.technical.set_expanded(True, animate=False)
        self.assertFalse(page.copies.isHidden())
        [row] = page.copy_list.rows.values()
        self.assertAlmostEqual(row.meter.value, 0.25)
        self.assertEqual(row.detail.text(), "200 of 800 MB · 25% · about 3 min left")
        self.assertTrue(page.copy_list.note.isHidden())
        relay = network(hosted(replace(BEN, path="relay")))
        self.copies(copy(state="running", world=OWN_WORLD), network_status=relay)
        self.assertFalse(page.copy_list.note.isHidden())
        self.assertEqual(page.copy_list.note.text(), "World copies sent through the Sharever Relay go more slowly, so your game stays smooth.")
        self.copies(copy(state="done", bytes=SIZE))
        self.assertTrue(page.copying.isHidden())

    def test_handoff_card_lists_its_copies_and_time_left(self):
        from sharever_connect.handover import HandoverStatus
        window = self.make(LIVE)
        self.hosting.worlds = WORLD_LIST + (World(uuid.UUID(OWN_WORLD).hex, "TheIsland", "Island Crew", "x"),)
        page, home = window.views[HOSTING], window.views[HOME].handoff
        self.hosting.retry_handoff = MagicMock(return_value=True)
        sending = HandoverStatus("h1", OWN_WORLD, "source", "sending", 0.25, "Sending your world to its new host…")
        other = copy(transfer="d" * 64, world=FRIEND_WORLD, direction="receive", state="running")
        self.observe(replace(LIVE, handovers=(sending,), transfers=(
            copy(world=OWN_WORLD, state="running", bytes=SIZE // 4, seconds_left=40), other)))
        self.assertEqual(page.handoff.detail.text(),
                         "25% · Sending your world to its new host… · less than a minute left")
        self.assertEqual(list(page.handoff.transfers.rows), [(SHA, "send")])  # only this handover's world
        self.assertFalse(page.handoff.transfers.isHidden())
        self.assertFalse(home.transfers.isHidden())
        self.assertTrue(page.copies.isHidden())       # not twice on the page
        self.assertTrue(page.copying.isHidden())
        self.observe(replace(LIVE, handovers=(sending,), transfers=(
            copy(world=OWN_WORLD, state="running", bytes=SIZE // 4, seconds_left=None),)))
        self.assertEqual(page.handoff.detail.text(), "25% · Sending your world to its new host…")
        self.observe(replace(LIVE, handovers=(), transfers=(copy(world=OWN_WORLD, state="running"),)))
        self.assertTrue(page.handoff.isHidden())
        page.technical.set_expanded(True, animate=False)
        self.assertFalse(page.copies.isHidden())

    def test_copy_toasts_fire_once_and_respect_the_switch(self):
        window = self.make(LIVE)
        self.hosting.worlds = WORLD_LIST + (World(uuid.UUID(OWN_WORLD).hex, "TheIsland", "Island Crew", "x"),)
        error = "Couldn’t move the world file. Connect tries again."
        self.copies(copy(transfer="e" * 64, state="done", direction="receive"))  # never seen moving: quiet
        self.copies(copy(transfer="7" * 64, state="failed", error="x"))
        self.copies(copy(direction="receive", world=OWN_WORLD, state="running"))
        self.assertEqual(self.kinds(), [])
        for _ in range(3):
            self.copies(copy(direction="receive", world=OWN_WORLD, state="done", bytes=SIZE))
        self.assertEqual(self.kinds(), ["copy_received"])
        self.assertEqual((self.notes[0].title, self.notes[0].body), ("World copy received", "Island Crew"))
        self.copies(copy(transfer="f" * 64, state="running"))
        self.copies(copy(transfer="f" * 64, state="done"))           # a finished send says nothing
        self.assertEqual(self.kinds(), ["copy_received"])
        self.copies(copy(transfer="f" * 64, state="running"))       # sent again, to another PC
        self.assertEqual(self.kinds(), ["copy_received"])
        for _ in range(3):
            self.copies(copy(transfer="f" * 64, state="failed", error=error))
        self.assertEqual(self.kinds(), ["copy_received", "copy_failed"])
        self.assertEqual((self.notes[1].title, self.notes[1].body, self.notes[1].tone),
                         ("World copy failed", error, "error"))
        self.copies(copy(transfer="f" * 64, state="running"))       # Connect tried again...
        self.copies(copy(transfer="f" * 64, state="failed", error=error))
        self.assertEqual(self.kinds(), ["copy_received", "copy_failed", "copy_failed"])
        window.ui.set(notifications=False)
        self.copies(copy(transfer="9" * 64, direction="receive", state="running"))
        self.copies(copy(transfer="9" * 64, direction="receive", state="done"))
        self.copies(copy(transfer="8" * 64, state="running"))
        self.copies(copy(transfer="8" * 64, state="failed", error=error))
        self.assertEqual(len(self.notes), 3)

    def test_visit_card_shows_the_mirrored_ports(self):
        from sharever_connect.views.network import port_lines
        window = self.make(IDLE)
        self.hosting.join_target = FRIEND
        guest = replace(visited(BEN), local_ports=((17777, 7777), (37015, 27015)))
        self.observe(with_network(IDLE, network(guest)))
        visit = window.views[HOSTING].visit
        self.assertFalse(visit.technical.isHidden())
        self.assertEqual(visit.ports.text(), "Game port 17777 → 7777\nQuery port 37015 → 27015")
        self.assertEqual(port_lines(replace(guest, local_ports=((7787, 7787),))), ["Port 7787 → 7787"])
        self.observe(with_network(IDLE, network(visited(BEN))))
        self.assertTrue(visit.technical.isHidden())


SHA = "a" * 64
SIZE = 800 * 1024**2


def copy(transfer=SHA, world=OWN_WORLD, direction="send", state="running", bytes=0, size=SIZE, error="",
         seconds_left=None):
    return {"transfer": transfer, "world": world, "direction": direction, "state": state, "bytes": bytes,
            "size": size, "error": error, "seconds_left": seconds_left}


if __name__ == "__main__":
    unittest.main()
