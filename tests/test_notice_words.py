"""Windows cuts a tray notice's title after 63 characters and its words after 255, in the middle of a word (the owner,
25 Dec: "The latest save of Ragnarok Primal Fear & Eternal APÁ is on thi"). A title is a few fixed words, names are in
the body, and what is still too long ends after a whole word."""

import ast
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import sharever_connect
from sharever_connect import window
from sharever_connect.ark_join import JoinStage
from sharever_connect.ark_worlds import SESSION_NAME_LIMIT
from sharever_connect.handover_log import HandoverLog
from sharever_connect.views.notify import BODY_MOST, NAME_MOST, TITLE_MOST, Note, Notifier, cut_at_word, named

LONG = "Ragnarok Primal Fear & Eternal APÁ with every friend we ever had"[:SESSION_NAME_LIMIT]
WORLD = "11111111-1111-1111-1111-111111111111"


def titles():
    """(file:line, the title's expression) of every notice Connect can show."""
    root = Path(sharever_connect.__file__).parent
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "Note" and len(node.args) > 1):
                yield f"{path.name}:{node.lineno}", node.args[1]


class CutAtWord(unittest.TestCase):
    def test_what_fits_stays_and_the_rest_ends_after_a_word(self):
        self.assertEqual(cut_at_word("World saved", TITLE_MOST), "World saved")
        old = f"The latest save of {LONG} is on this PC"
        self.assertEqual(cut_at_word(old, TITLE_MOST), "The latest save of Ragnarok Primal Fear & Eternal APÁ with…")
        self.assertEqual(cut_at_word("22\u00a0Dec", TITLE_MOST), "22\u00a0Dec")
        self.assertEqual(cut_at_word("", BODY_MOST), "")

    def test_an_endless_word_and_emoji_stay_within_windows_count(self):
        for text in ("x" * 90, "🦖" * 90, "a 🦖" * 40):
            cut = cut_at_word(text, TITLE_MOST)
            self.assertLessEqual(len(cut.encode("utf-16-le")) // 2, TITLE_MOST)
            self.assertTrue(cut.endswith("…"))


class EveryNotice(unittest.TestCase):
    def test_no_title_holds_a_name(self):
        found = dict(titles())
        self.assertGreater(len(found), 30)
        for where, title in found.items():
            with self.subTest(where):
                for part in ast.walk(title):
                    if isinstance(part, ast.FormattedValue):   # only the number of players, or fixed words
                        words = part.value.func.id if isinstance(part.value, ast.Call) else type(part.value).__name__
                        self.assertIn(words, ("players_word", "IfExp"))
                    if isinstance(part, ast.Constant) and isinstance(part.value, str):
                        self.assertLessEqual(len(part.value), 45)

    def notices(self):
        """The notices about a world, with the longest name there is."""
        notes = []
        view = SimpleNamespace(evidence=SimpleNamespace(join_target=None), world_title=lambda: LONG)
        hosting = SimpleNamespace(join_target=SimpleNamespace(session=LONG, remote=True), join_id=1, join_stage=None)
        for stage in (JoinStage.GAME_CLOSED, JoinStage.JOIN_UNCONFIRMED, JoinStage.CLIENT_INCOMPATIBLE):
            hosting.join_stage = stage
            fake = SimpleNamespace(ctx=SimpleNamespace(hosting=hosting, view=view), join_end=None, emit=notes.append)
            with patch.object(JoinStage, "text", lambda self, _target: self.message):
                Notifier.check_join(fake)
        for step in ("confirmed", "ready", "failed"):
            self.handover(step, notes)
        return notes

    def handover(self, step, notes):
        with TemporaryDirectory() as folder:
            log = HandoverLog(Path(folder) / "log.json")
            fake = SimpleNamespace(ctx=SimpleNamespace(crew=SimpleNamespace(log=log)), handovers={},
                                   handover_failed={}, emit=notes.append)
            log.note(WORLD, step, "The copy from Anna’s PC stopped at 45%.", title=LONG)
            Notifier.check_handover(fake)

    def test_with_the_longest_world_name_nothing_is_cut_by_windows(self):
        notes = self.notices()
        self.assertEqual(len(notes), 6)
        for note in notes:
            with self.subTest(note.kind, title=note.title):
                self.assertLessEqual(len(note.title), TITLE_MOST)
                self.assertLessEqual(len(note.body), BODY_MOST)
                self.assertIn(named(LONG), note.body)
        self.assertLessEqual(len(named(LONG)), NAME_MOST)

    def test_what_goes_to_windows_is_cut_after_a_word(self):
        shown = []
        fake = SimpleNamespace(
            toasts=object(), remember_note=lambda *_: None, in_front=lambda: False,
            ui=SimpleNamespace(notifications=True), tray_available=lambda: True, app_icon=None,
            tray=SimpleNamespace(show=lambda: None, showMessage=lambda *said: shown.append(said[:2])))
        with patch.object(window, "game_in_front", lambda: False):
            window.MainWindow.deliver(fake, Note("failed", f"The latest save of {LONG} is here", "An odd error. " * 40))
        (title, body), = shown
        self.assertLessEqual(len(title), TITLE_MOST)
        self.assertLessEqual(len(body), BODY_MOST)
        self.assertTrue(title.endswith("with…"), title)
        self.assertTrue(body.endswith(("odd…", "error…", "An…")), body)


if __name__ == "__main__":
    unittest.main()
