"""An error without words of its own says what happened, never a guess (26 Dec: "Check free space" with 180 GB free).

preparation_io.trouble names free space only for a full drive, a program in the way for a locked file, a missing
folder or drive for one that isn't there, and asks for a report for the rest. These are the places that used to say
"Check free space" or "Check that your storage drive is connected" for anything at all.
"""

import errno
import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect import crew_hosting, replication, world_handoff
from sharever_connect.preparation_io import PrepareError, trouble

SPACE, IN_USE, AWAY, REPORT = "Check free space", "Another program", "isn’t there", "press F8"


def windows(code):
    error = OSError("x")
    error.winerror = code
    return error


class TroubleTests(unittest.TestCase):
    def test_each_kind_of_error_has_its_own_words(self):
        for error, part in ((OSError(errno.ENOSPC, "full"), SPACE), (windows(112), SPACE), (windows(39), SPACE),
                            (PermissionError(13, "denied"), IN_USE), (windows(32), IN_USE), (windows(5), IN_USE),
                            (FileNotFoundError(2, "gone"), AWAY), (NotADirectoryError(20, "gone"), AWAY),
                            (windows(3), AWAY), (windows(21), AWAY), (windows(15), AWAY),
                            (OSError("odd"), REPORT), (ValueError("odd"), REPORT), (KeyError("x"), REPORT)):
            words = trouble(error, "Connect couldn’t finish that.")
            self.assertTrue(words.startswith("Connect couldn’t finish that. "), words)
            self.assertIn(part, words)
            self.assertEqual(sum(part in words for part in (SPACE, IN_USE, AWAY, REPORT)), 1, words)
        self.assertEqual(trouble(PrepareError("Its own words."), "Connect couldn’t finish that."), "Its own words.")

    def test_a_path_or_an_error_number_never_shows(self):
        error = FileNotFoundError(2, "No such file or directory", r"C:\Users\Anna\Sharever Connect Servers\.prepare.lock")
        for words in (trouble(error, "Connect couldn’t finish that."), replication.pack_error_text(error),
                      crew_hosting.not_placed(SimpleNamespace(kind=None), error)):
            self.assertNotIn("Anna", words)
            self.assertNotIn("Errno", words)

    def test_a_save_that_could_not_be_packed(self):
        self.assertIn(SPACE, replication.pack_error_text(OSError(errno.ENOSPC, "full")))
        self.assertIn(IN_USE, replication.pack_error_text(PermissionError(13, "denied")))
        self.assertNotIn(SPACE, replication.pack_error_text(OSError("odd")))
        self.assertEqual(replication.pack_error_text(PrepareError("This world has no save yet.")),
                         "This world has no save yet.")

    def test_a_host_whose_save_did_not_come_in(self):
        save, checkpoint = SimpleNamespace(kind=None), SimpleNamespace(kind="checkpoint")
        start = crew_hosting.COPY_NOT_PLACED
        self.assertEqual(crew_hosting.not_placed(save, None), start + " Start it again.")
        self.assertEqual(crew_hosting.not_placed(save, OSError(errno.ENOSPC, "full")),
                         start + " Check free space and try again.")
        refused = PrepareError("Connect couldn’t check the world’s folder.")
        self.assertEqual(crew_hosting.not_placed(save, refused), f"{start} {refused}", "the refusal's own words stay")
        self.assertEqual(crew_hosting.not_placed(save, world_handoff.HandoffError("This world copy is for a different map.")),
                         start + " This world copy is for a different map.")
        self.assertTrue(crew_hosting.not_placed(checkpoint, KeyError("x")).startswith(crew_hosting.CHECKPOINT_NOT_PLACED))
        self.assertIn(REPORT, crew_hosting.not_placed(checkpoint, KeyError("x")))

    def test_no_place_guesses_at_free_space_or_a_drive_any_more(self):
        """The sentences that stood for any error at all. Each is gone from the code, so a new one is noticed."""
        source = Path(crew_hosting.__file__).parent
        gone = ("Check that your storage drive is connected", "Check that both drives are connected",
                "Connect couldn’t pack your world. Check free space", "Connect couldn’t import the world. Check free space",
                "Connect couldn’t keep the save. Check free space", "bring its save in. Check free space",
                "Connect couldn’t read or write the save. Check free space", "Connect couldn’t use the save. Check free space",
                "Connect couldn’t check the server files. Check free space", "didn’t download. Check free space",
                "finish the download. Check free space")
        text = " ".join(" ".join(path.read_text(encoding="utf-8").split())
                        for path in (*source.glob("*.py"), *(source / "views").glob("*.py")))
        text = text.replace('" "', "")   # a sentence written over two lines
        for words in gone:
            self.assertFalse(words in text, words)   # never assertNotIn: it would print the whole source


if __name__ == "__main__":
    unittest.main()
