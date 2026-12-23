"""Sign-in step 9: Connect talks about signing in, not linking. No user-facing string (docstrings and comments
are for the code) still says "Link this PC", "link it again", "Not linked", "unlinked" or "this PC's link"."""
import re
import unittest

from tests.test_first_person import ROOT, strings

OLD = re.compile(r"\blink this pc\b|\blink (?:it|this pc) again\b|\blink again\b|\bnot linked\b|\blinked again\b|"
                 r"\bunlinked\b|\bthis pc[’']s (?:saved |new )?link\b|\bpress link\b", re.IGNORECASE)
# Registry v1 as sent on 15 Dec: no row says "link" any more, so nothing is allowed. Only the "when" column (the
# planning side's own note on when a row shows, never on screen) may still describe it.
WHEN_COLUMN = ("Refresh cannot start because this PC is not linked",)


def sentence(text):
    """Words a person reads: a space in it (codes like "unlinked" are for the program)."""
    return " " in text.strip()


class SignInWordingTests(unittest.TestCase):
    def test_no_old_link_wording_is_left(self):
        found = []
        for path in sorted((ROOT / "sharever_connect").rglob("*.py")):
            for line, text in strings(path):
                if not sentence(text) or (path.name == "error_codes_data.py" and text in WHEN_COLUMN):
                    continue
                if OLD.search(text):
                    found.append(f"{path.relative_to(ROOT)}:{line}: {text!r}")
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_check_catches_the_old_wording(self):
        for text in ("Link this PC to your Sharever account.", "Press Link this PC again in Settings.",
                     "This PC’s link to sharever.app ran out.", "Not linked", "Link it again in Settings."):
            self.assertTrue(OLD.search(text), text)
        for text in ("Sign in again.", "Link opened", "Copy link", "Send a new link"):
            self.assertFalse(OLD.search(text), text)


if __name__ == "__main__":
    unittest.main()
