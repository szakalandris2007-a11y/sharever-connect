"""0.4.7: the save line opens Save copies, the panel says which side this PC is on, and the names match."""

import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from sharever_connect.handover_log import HandoverLog

WORLD_ID = "0b6f1c1e-1111-4222-8333-944455556666"
NO_COPY = "Saved on Test1’s PC · no copy for your crew yet"


def widgets(layout):
    return [layout.itemAt(i).widget() for i in range(layout.count()) if layout.itemAt(i).widget()]


class SaveLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def crew(self, text=NO_COPY):
        return SimpleNamespace(available=True, status=lambda world_id: text)

    def test_the_line_is_plain_words_that_open_nothing(self):
        """the owner (build12): the card's save line only says where the save is. No link look, no chevron, no
        hand; a click on it is a click on the card. The saves themselves are on the world page."""
        from sharever_connect.components import HintedText, LinkLine
        from sharever_connect.views.worlds import crew_line
        line, = widgets(crew_line(SimpleNamespace(crew=self.crew()), "W"))
        self.assertNotIsInstance(line, (LinkLine, HintedText))
        self.assertEqual(line.text(), NO_COPY)
        self.assertNotIn("›", line.text())
        self.assertNotEqual(line.cursor().shape(), Qt.CursorShape.PointingHandCursor)
        self.assertFalse(line.font().underline())
        self.assertTrue(line.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents), "the card takes the click")
        self.assertEqual(line.textInteractionFlags(), Qt.TextInteractionFlag.NoTextInteraction)

    def test_hover_underlines_the_words(self):
        from sharever_connect.components import LinkLine
        line = LinkLine(NO_COPY)
        self.assertFalse(line.font().underline())
        line.set_hovered(True)
        self.assertTrue(line.font().underline())
        line.set_hovered(False)
        self.assertFalse(line.font().underline())

    def test_no_separate_handover_button(self):
        from PySide6.QtWidgets import QAbstractButton
        from sharever_connect.views.worlds import crew_line
        layout = crew_line(SimpleNamespace(crew=self.crew()), "W")
        self.assertFalse([w for w in widgets(layout) if isinstance(w, QAbstractButton)])

    def test_the_whole_line_shows_when_there_is_room(self):
        from sharever_connect.components import LinkLine
        line = LinkLine(NO_COPY)
        line.resize(line.sizeHint())
        self.assertEqual(line.heightForWidth(line.sizeHint().width()), line.heightForWidth(2000),
                         "one line at its own width")


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, hosting, status="Your copy is from 11:02", host_name="Test1"):
        from sharever_connect.views.handover_panel import HandoverDialog
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        crew = SimpleNamespace(log=HandoverLog(root / "log.json"), sender=None, starting=None,
                               hosts=lambda world_id: hosting, status=lambda world_id: status)
        dialog = HandoverDialog(None, SimpleNamespace(crew=crew, toast=lambda *a: None), WORLD_ID, "Crew Island",
                                web=SimpleNamespace(worlds=[]), host_name=host_name)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_the_host_sends_the_save(self):
        dialog = self.dialog(True)
        self.assertEqual(dialog.heading.text(), "Save copies · Crew Island")
        self.assertEqual(dialog.side.text(), "Sending the save to your crew")
        self.assertTrue(dialog.send.isVisibleTo(dialog))
        self.assertEqual(dialog.send.text(), "Send save to…")
        self.assertFalse(dialog.fetch.isVisibleTo(dialog))
        dialog.done(0)

    def test_a_crew_pc_gets_the_latest_save(self):
        dialog = self.dialog(False)
        self.assertEqual(dialog.side.text(), "Getting the latest save from Test1’s PC")
        self.assertTrue(dialog.fetch.isVisibleTo(dialog))
        self.assertEqual(dialog.fetch.text(), "Get newest save")
        self.assertFalse(dialog.send.isVisibleTo(dialog))
        self.assertFalse(dialog.why.isVisibleTo(dialog))
        dialog.done(0)

    def test_no_copy_yet_is_explained_in_the_panel(self):
        from sharever_connect.crew_hosting import NO_CREW_COPY_TIP
        dialog = self.dialog(False, NO_COPY)
        self.assertTrue(dialog.why.isVisibleTo(dialog))
        self.assertEqual(dialog.why.text(), NO_CREW_COPY_TIP)
        dialog.done(0)

    def test_without_a_host_name(self):
        from sharever_connect.views.handover_panel import side_title
        self.assertEqual(side_title(False, None), "Getting the latest save")


class NamingTests(unittest.TestCase):
    def test_no_handover_words_left_on_screen(self):
        import sharever_connect.views.handover_panel as panel
        self.assertNotIn("andover", panel.HOW_IT_WORKS)
        self.assertTrue(panel.HOW_IT_WORKS.startswith("How save copies work"))

    def test_the_failure_notice_names_the_world(self):
        from sharever_connect.views.notify import Notifier
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        log = HandoverLog(root / "log.json")
        notes = []
        notifier = SimpleNamespace(ctx=SimpleNamespace(crew=SimpleNamespace(log=log)), handovers={},
                                   handover_failed={}, emit=notes.append)
        log.note(WORLD_ID, "failed", "The copy from Anna’s PC stopped at 45%.", title="Crew Island")
        Notifier.check_handover(notifier)
        self.assertEqual([note.title for note in notes], ["Copying the save of Crew Island stopped"])


class MenuTests(unittest.TestCase):
    def test_more_offers_save_copies_on_crew_worlds(self):
        source = Path(__file__).resolve().parents[1] / "sharever_connect" / "views" / "worlds.py"
        self.assertEqual(source.read_text(encoding="utf-8").count('menu.addAction("Save copies…")'), 2,
                         "on sharever.app crew worlds and on crew worlds kept on this PC")


class PanelLayoutTests(unittest.TestCase):
    """The panel is compact and tidy: sized to what it shows, nothing said twice, buttons together."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def shown(self, hosting, setup, status="Saved 11:02 · crew has a copy ✓"):
        from sharever_connect.views.handover_panel import HandoverDialog
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        log = HandoverLog(root / "log.json")
        setup(log)
        crew = SimpleNamespace(log=log, sender=None, starting=None, hosts=lambda world_id: hosting,
                               status=lambda world_id: status)
        dialog = HandoverDialog(None, SimpleNamespace(crew=crew, toast=lambda *a: None), WORLD_ID, "Test123",
                                web=SimpleNamespace(worlds=[]), host_name="Test1")
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        for _ in range(8):
            self.app.processEvents()
        self.addCleanup(dialog.done, 0)
        return dialog

    def texts(self, dialog):
        from PySide6.QtWidgets import QAbstractButton, QLabel
        from sharever_connect.components import HintedText
        words = [w.text() for w in dialog.findChildren(HintedText) if w.isVisible()]
        words += [w.text() for w in dialog.findChildren(QLabel) if w.isVisible() and w.text().strip()
                  and not isinstance(w.parentWidget(), HintedText) and w.text() != "?"]
        words += [b.text() for b in dialog.findChildren(QAbstractButton) if b.isVisible()]
        return [w for w in words if not w[:2].isdigit()]   # step times may repeat

    def check(self, dialog, rows):
        from PySide6.QtWidgets import QAbstractButton
        self.assertLessEqual(dialog.height(), 460, f"{dialog.height()} px tall with {rows} steps")
        self.assertEqual(dialog.width(), 500)
        self.assertEqual(dialog.height(), dialog.layout().totalHeightForWidth(500), "no empty band")
        words = self.texts(dialog)
        self.assertEqual(len(words), len(set(words)), f"said twice: {words}")
        buttons = [b for b in dialog.findChildren(QAbstractButton) if b.isVisible() and b.text()
                   and b is not dialog.learn]
        self.assertEqual(len({b.y() for b in buttons}), 1, "the buttons share one row")
        self.assertEqual(max(b.geometry().right() for b in buttons), dialog.confirm_button.geometry().right())
        self.assertGreater(min(b.y() for b in buttons), max([r.geometry().bottom() for r in dialog.step_rows
                                                              if r.isVisible()] or [0]))
        self.assertTrue(dialog.learn.isVisible())
        self.assertGreater(dialog.learn.x(), dialog.status.x(), "Learn more at the end of the status line")
        self.assertEqual([t.words.text() for t in dialog.tiles], ["Save", "Copy to crew PCs", "Check"])
        for text in self.texts(dialog):
            self.assertNotIn("Pack", text)

    def test_the_host_with_six_steps(self):
        def setup(log):
            for step in ("saved", "packaged", "reported", "offered", "confirmed"):
                log.note(WORLD_ID, step, "1.2 GB" if step in ("saved", "packaged") else "", side="host",
                         sha256="b" * 64)
        dialog = self.shown(True, setup)
        self.assertEqual([t.done for t in dialog.tiles], [True, True, True], "each picture has its check")
        self.assertFalse(dialog.more.isVisible(), "all done: the pictures say it, no step list")
        self.assertEqual(sum(t.check.isVisible() for t in dialog.tiles), 3)
        tip = dialog.toggle_more()
        self.assertTrue(tip.isVisible())
        self.assertTrue(tip.words.text().startswith("How save copies work"))
        tip.close()
        self.check(dialog, 5)

    def test_a_crew_pc_while_the_save_comes_over(self):
        from sharever_connect.handover_log import Live

        def setup(log):
            log.note(WORLD_ID, "receiving", "From Test1’s PC", side="crew", sha256="a" * 64)
            log.live[WORLD_ID] = Live(done=470, size=1200, speed=2_100_000, state="running")
        dialog = self.shown(False, setup, "Getting the latest save from Test1’s PC… 39%")
        self.assertTrue(dialog.status.text().startswith("39%"), "the numbers only: the role line says the rest")
        self.assertTrue(dialog.meter.isVisible())
        self.assertLess(dialog.meter.y() - (dialog.status.y() + dialog.status.height()), 12, "bar right under it")
        self.assertEqual([t.done for t in dialog.tiles], [True, False, False], "the host saved; it's coming")
        self.assertEqual([r.state for r in dialog.step_rows if r.isVisible()],
                         ["current", "waiting", "waiting", "waiting"])
        self.check(dialog, 4)

    def test_a_failure_ends_the_list(self):
        def setup(log):
            log.note(WORLD_ID, "receiving", "", side="crew", sha256="a" * 64)
            log.note(WORLD_ID, "failed", "The copy from Test1’s PC stopped at 45%.")
        dialog = self.shown(False, setup, NO_COPY)
        rows = [r for r in dialog.step_rows if r.isVisible()]
        self.assertEqual(rows[-1].state, "failed")
        self.assertTrue(dialog.retry.isVisible())
        self.check(dialog, 5)

    def test_nothing_yet(self):
        dialog = self.shown(False, lambda log: None, NO_COPY)
        self.assertTrue(dialog.why.isVisible())
        self.assertEqual([t.done for t in dialog.tiles], [False, False, False])
        self.check(dialog, 4)


if __name__ == "__main__":
    unittest.main()
