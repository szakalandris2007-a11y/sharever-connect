"""The launch shows no stray windows (0.4.8): building the main window must not open any of its parts as a
window of its own (a parentless label shown early flashed white at ~1 s on the real desktop)."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from sharever_connect.components import show_if


class Watch(QObject):
    def __init__(self):
        super().__init__()
        self.windows = []

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
            self.windows.append(type(obj).__name__)
        return False


class LaunchWindows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_show_if_never_opens_a_parentless_widget_as_a_window(self):
        watch = Watch()
        self.app.installEventFilter(watch)
        try:
            alone = QLabel("words")
            show_if(alone, True)
            self.assertFalse(alone.isVisible())
            holder = QWidget()
            alone.setParent(holder)
            holder.show()
            self.assertTrue(alone.isVisible())
            show_if(alone, False)
            self.assertFalse(alone.isVisible())
            show_if(alone, True)
            self.assertTrue(alone.isVisible())
            later = QLabel("hidden, then wanted, before it has a window")
            show_if(later, False)
            show_if(later, True)
            from PySide6.QtWidgets import QVBoxLayout
            holder.setLayout(QVBoxLayout())
            holder.layout().addWidget(later)
            self.app.processEvents()
            self.assertTrue(later.isVisible())
            self.assertEqual(watch.windows, ["QWidget"])
            holder.close()
        finally:
            self.app.removeEventFilter(watch)

    def test_building_the_main_window_shows_no_other_window(self):
        from pathlib import Path

        from sharever_connect.local import Diagnostics, Paths, PreferencesStore
        from sharever_connect.window import MainWindow

        paths = Paths(Path(tempfile.mkdtemp(prefix="sc-launch-")))
        paths.create()
        log = Diagnostics(paths.logs / "test.jsonl")
        self.addCleanup(log.close)
        watch = Watch()
        self.app.installEventFilter(watch)
        try:
            window = MainWindow(PreferencesStore(paths.state / "preferences.json"), log)
            self.app.processEvents()
            self.assertEqual(watch.windows, [], "parts of the main window opened as windows of their own")
        finally:
            self.app.removeEventFilter(watch)
        window.close()
        window.deleteLater()
    def test_the_guard_keeps_stray_parts_off_the_screen_but_not_real_windows(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QDialog, QVBoxLayout

        from sharever_connect.components import StrayWindowGuard

        guard = StrayWindowGuard()
        self.app.installEventFilter(guard)
        try:
            stray = QLabel("shown before it has a window")
            stray.setVisible(True)
            self.assertFalse(stray.windowHandle().isVisible(), "a stray part reached the screen")
            holder = QWidget()
            holder.setWindowTitle("Sharever Connect")
            QVBoxLayout(holder).addWidget(stray)
            holder.show()
            self.app.processEvents()
            self.assertTrue(holder.windowHandle().isVisible())
            self.assertTrue(stray.isVisible())
            self.assertFalse(stray.testAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen))
            dialog = QDialog()
            dialog.show()
            self.assertTrue(dialog.windowHandle().isVisible())
            dialog.close()
            holder.close()
        finally:
            self.app.removeEventFilter(guard)

    def test_refreshing_a_network_card_opens_no_windows(self):
        from sharever_connect.views import network

        self.assertIn("show_if", network.__dict__)
        source = Path(network.__file__).read_text(encoding="utf-8")
        self.assertNotRegex(source, r"\n\s+self\.\w+\.setVisible\(", "MemberRow parts must use show_if")


if __name__ == "__main__":
    unittest.main()


class CrewRowsInPlace(unittest.TestCase):
    """A ping that changes every few seconds updates the crew rows where they are, no rebuild (0.4.8)."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_new_ping_keeps_the_same_rows(self):
        from types import SimpleNamespace

        from sharever_connect.network_link import NetworkMember, WorldNetwork
        from sharever_connect.views.network import CrewCard

        def evidence(ping):
            members = (NetworkMember("Anna", "connected", "direct", ping), NetworkMember("Ben", "connected", "relay", 40))
            host = WorldNetwork("w1", "host", members)
            net = SimpleNamespace(host=host, problem="", firewall="ok")
            return SimpleNamespace(network=net)

        ctx = SimpleNamespace(hosting=SimpleNamespace(evidence=evidence(20)))
        card = CrewCard(ctx)
        card.refresh()
        rows = list(card.members)
        self.assertEqual(len(rows), 2)
        ctx.hosting.evidence = evidence(35)
        card.refresh()
        self.assertEqual([id(row) for row in card.members], [id(row) for row in rows])
        self.assertEqual(card.members[0].ping.text(), "35 ms")
        card.deleteLater()


class QuietSync(unittest.TestCase):
    def test_times_stamped_on_each_answer_do_not_rebuild_rows(self):
        from sharever_connect.views.worlds import steady

        first = [{"worldId": "w1", "status": "ready", "updatedAt": "2026-12-10T13:00:00Z"}]
        later = [{"worldId": "w1", "status": "ready", "updatedAt": "2026-12-10T13:00:30Z"}]
        self.assertEqual(steady(first), steady(later))
        self.assertNotEqual(steady(first), steady([{**first[0], "status": "running"}]))
