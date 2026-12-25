"""The 21 Dec web cleanup: Connect opens only the website pages that are still there. /link approves a PC with
its code filled in (and has the account part), /reset-password is where a reset e-mail lands; nothing under the
old /app/ pages."""
import pathlib
import re
import unittest

from sharever_connect import SITE_ORIGIN, link_path

ROOT = pathlib.Path(__file__).resolve().parents[1] / "sharever_connect"


class WebLinkTests(unittest.TestCase):
    def test_no_old_app_pages_anywhere_in_the_app(self):
        found = []
        for path in ROOT.rglob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if re.search(r"""["'](https://sharever\.app)?/app/|sharever\.app/app/|["']/auth["'?#]""", code):
                    found.append(f"{path.relative_to(ROOT)}:{number}")
        self.assertEqual(found, [])

    def test_link_keeps_the_code_exactly_as_pair_start_gave_it(self):
        self.assertEqual(link_path("ABCD-2345"), "/link?code=ABCD-2345")
        self.assertEqual(link_path("7KQ9-XW2M"), "/link?code=7KQ9-XW2M")
        self.assertEqual(link_path(None), "/link")
        self.assertEqual(link_path(""), "/link")
        self.assertEqual(link_path("A B&C"), "/link?code=A%20B%26C", "anything odd is escaped, never cut")
        self.assertEqual(SITE_ORIGIN, "https://sharever.app")


if __name__ == "__main__":
    unittest.main()
