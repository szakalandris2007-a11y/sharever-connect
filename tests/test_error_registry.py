"""Help plan steps 1-2: the error registry is the one source of the words Connect shows for an error, and Help's
articles are one data file. Moved onto it so far: sign-in (SV-AUTH)."""
import ast
import importlib.util
import logging
import re
import unittest

from sharever_connect import error_codes_data, error_registry, help_articles
from sharever_connect.error_registry import CODES, MissingValue, RoundTwo
from sharever_connect.signin_errors import WORDS, error_for
from tests.test_first_person import ROOT, strings

CODE = re.compile(r"SV-[A-Z]+-\d{3}")
MOVED_AREAS = ("AUTH",)                      # areas whose words now come only from the registry
REGISTRY_FILE = "error_codes_data.py"
# Lines that only go to the log, never to a screen, may repeat a registry title (none so far).
LOG_ONLY = ()


def generator():
    spec = importlib.util.spec_from_file_location("gen_error_registry", ROOT / "scripts" / "gen_error_registry.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def app_files():
    return sorted((ROOT / "sharever_connect").rglob("*.py"))


class RegistryTests(unittest.TestCase):
    def test_the_module_matches_the_tsv(self):
        expected = generator().generated()
        actual = (ROOT / "sharever_connect" / REGISTRY_FILE).read_text(encoding="utf-8")
        self.assertEqual(actual.replace("\r\n", "\n"), expected,
                         "run scripts/gen_error_registry.py after changing the TSV")

    def test_no_code_twice_and_every_code_has_a_title_and_a_topic(self):
        rows = generator().read_codes(ROOT / "sharever_connect" / "assets" / "error-codes-v1.tsv")
        self.assertEqual(len(rows), 280)
        for code, (area, weight, round_, topic, _when, title, *_rest) in CODES.items():
            self.assertRegex(code, CODE, code)
            self.assertEqual(code.split("-")[1], area, code)
            self.assertTrue(title.strip(), f"{code} has no title")
            self.assertTrue(topic.strip(), f"{code} has no topic")
            self.assertIn(weight, ("line", "banner", "dialog"), code)
            self.assertIn(round_, ("1", "1 only", "2"), code)

    def test_a_duplicate_code_is_refused(self):
        gen = generator()
        path = ROOT / "sharever_connect" / "assets" / "error-codes-v1.tsv"
        lines = path.read_text(encoding="utf-8").splitlines()
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as folder:
            twice = pathlib.Path(folder) / "codes.tsv"
            twice.write_text("\n".join(lines + [lines[1]]), encoding="utf-8")
            with self.assertRaises(gen.RegistryError):
                gen.read_codes(twice)

    def test_placeholders_are_declared_and_filled_at_runtime(self):
        for code in CODES:
            row = error_registry.entry(code, round_two=True)
            used = set().union(*(error_registry.fields(text) for text in (row.title, row.body, row.button)))
            self.assertEqual(used, set(row.placeholders), code)
            values = {name: f"<{name}>" for name in row.placeholders}
            shown = error_registry.show(code, round_two=True, **values)
            self.assertNotRegex(shown.text + shown.button, r"[{}]", code)
            if row.placeholders:
                with self.assertRaises(MissingValue):
                    error_registry.show(code, round_two=True)

    def test_round_two_rows_wait_for_the_flag(self):
        second = [code for code in CODES if error_registry.entry(code, round_two=True).round_two]
        self.assertTrue(second)
        with self.assertRaises(RoundTwo):
            error_registry.entry(second[0])
        self.assertEqual(error_registry.entry(second[0], round_two=True).code, second[0])

    def test_the_code_shows_only_when_it_came_from_outside(self):
        shown = error_registry.show("SV-AUTH-007")
        self.assertTrue(shown.line().endswith("(SV‑AUTH‑007)"))
        with self.assertLogs("sharever_connect.error_registry", logging.INFO) as logs:
            own = error_registry.show("SV-AUTH-007", own_check=True)
        self.assertEqual((own.code, own.line()), ("", own.text))
        self.assertIn("SV-AUTH-007", logs.output[0], "the log keeps the code")

    def test_the_operation_id_is_its_first_eight_hex_and_the_bug_is_logged(self):
        self.assertEqual(error_registry.short_op("7F3A9C21-0B4D-4E8F-9A1B-2C3D4E5F6A7B"), "7f3a9c21")
        with self.assertLogs("sharever_connect.error_registry", logging.ERROR) as logs:
            shown = error_registry.bug("worlds", "7f3a9c210b4d4e8f", version="0.5.0", date="15 Dec 2026")
        self.assertEqual(shown.code, "SV-APP-999")
        self.assertIn("Operation 7f3a9c21", shown.body)
        self.assertIn("BUG", logs.output[0])
        self.assertIn("7f3a9c210b4d4e8f", logs.output[0], "the log has the whole id")

    def test_old_short_codes_point_at_real_codes(self):
        for old, (new, _note) in error_codes_data.LEGACY.items():
            codes = [part.strip() for part in new.split(",")]
            self.assertTrue(new in ("log only", "false hit", "not a code", "no code") or all(c in CODES for c in codes),
                            f"{old} -> {new}")
        self.assertEqual(error_registry.legacy("C10"), "SV-SAVE-008")

    def test_every_code_in_the_app_is_in_the_registry(self):
        for path in app_files():
            for line, text in strings(path):
                for code in CODE.findall(text):
                    self.assertIn(code, CODES, f"{path.relative_to(ROOT)}:{line}")

    def test_moved_areas_say_their_words_only_through_the_registry(self):
        """A moved area's error title typed again in its own files would drift from the TSV. (Other areas may
        share a plain phrase like "A world is running on this PC." until they move too.)"""
        def plain(words):
            return words.replace("’", "'").rstrip(".")
        texts = {plain(row[5]) for row in CODES.values() if row[0] in MOVED_AREAS and len(row[5]) >= 20
                 and "{" not in row[5]}
        found = []
        for path in app_files():
            if path.name == REGISTRY_FILE or not any(area in path.read_text(encoding="utf-8")
                                                      for area in (f"SV-{a}-" for a in MOVED_AREAS)):
                continue
            for line, text in strings(path):
                if any(part in plain(text) for part in texts) and text not in LOG_ONLY:
                    found.append(f"{path.relative_to(ROOT)}:{line}: {text[:70]!r}")
        self.assertEqual(found, [], "\n" + "\n".join(found))


class SignInOnTheRegistryTests(unittest.TestCase):
    def test_every_sign_in_code_takes_its_words_from_the_registry(self):
        for code, (text, action, _field) in WORDS.items():
            row = error_registry.entry(code, round_two=True)
            self.assertEqual(text, " ".join(p for p in (row.title, row.body) if p), code)
            self.assertEqual(action, row.button, code)

    def test_the_unexpected_answer_shows_a_short_id_and_keeps_the_whole_one(self):
        odd = error_for("bad_answer", "sign_in", "0123456789abcdef0123456789abcdef")
        self.assertNotIn("Operation", odd.text, "registry v1 (15 Dec): the id is for Details, not the words")
        self.assertEqual(odd.op, "0123456789abcdef0123456789abcdef")
        fresh = error_for("unknown", "sign_in")
        self.assertRegex(fresh.op, r"^[0-9a-f]{8,}$", "a missing id gets a fresh one, never a blank")


class HelpArticlesTests(unittest.TestCase):
    def setUp(self):
        self.library = help_articles.library()

    def test_the_data_file_loads(self):
        self.assertEqual(self.library.version, 1)
        self.assertEqual(len(self.library.articles), 76)
        self.assertEqual(len(self.library.groups()), 10)
        for article in self.library.articles.values():
            self.assertTrue(article.title and article.short, article.slug)
            self.assertLessEqual(len(article.steps), help_articles.MAX_STEPS, article.slug)

    def test_every_code_and_every_topic_has_an_article(self):
        for code in CODES:
            self.assertIsNotNone(self.library.for_code(code), code)
        for topic in {row[3] for row in CODES.values()}:
            self.assertIsNotNone(self.library.for_topic(topic), topic)

    def test_a_broken_file_shows_nothing_half(self):
        library = help_articles.parse({"version": 1, "articles": [{"slug": "a"}, "x", {"slug": "b", "title": "B",
                                       "steps": ["1", "2", "3", "4", "5", "6"]}], "codeArticle": {"SV-X-001": "a"}})
        self.assertEqual(list(library.articles), ["b"])
        self.assertEqual(len(library.article("b").steps), 5)
        self.assertIsNone(library.for_code("SV-X-001"))
        self.assertEqual(help_articles.parse([]).articles, {})


if __name__ == "__main__":
    unittest.main()
