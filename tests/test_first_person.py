"""Sharever is made by one person: anything about who builds, supports or fixes it says "I" or "me", never
"we", "us", "our" or "the team". "We" with the players ("We're building this together.") is fine."""
import ast
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORD = re.compile(r"\b(we|we['’](?:ll|re|ve|d)|us|our|ours|ourselves|team)\b", re.IGNORECASE)
# "we" that means the maker together with the players, and words players type to search Help
ALLOWED = ("We're building this together.", "help us")


def strings(path):
    """Every string literal in ``path`` except docstrings (those are for the code, not the screen)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    docs = {id(node.body[0].value) for node in ast.walk(tree)
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            yield node.lineno, node.value
        elif isinstance(node, ast.JoinedStr):
            yield node.lineno, "".join(v.value for v in node.values if isinstance(v, ast.Constant))


def offending(text):
    for allowed in ALLOWED:
        text = text.replace(allowed, "")
    return WORD.search(text)


class FirstPersonTests(unittest.TestCase):
    def test_app_text_speaks_as_one_maker(self):
        found = []
        for path in sorted((ROOT / "sharever_connect").rglob("*.py")):
            for line, text in strings(path):
                if offending(text):
                    found.append(f"{path.relative_to(ROOT)}:{line}: {text[:120]!r}")
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_shipped_words_speak_as_one_maker(self):
        found = []
        files = [ROOT / "CHANGELOG.md", ROOT / "README.md", *sorted((ROOT / "sharever_connect" / "assets").rglob("*"))]
        for path in files:
            if path.suffix.lower() not in (".md", ".json", ".txt", ".html"):
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if offending(line):
                    found.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()[:120]!r}")
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_scan_catches_a_team_voice(self):
        self.assertTrue(offending("Our team will fix this soon."))
        self.assertTrue(offending("Contact us"))
        self.assertTrue(offending("We’ll look into it."))
        self.assertFalse(offending("Message me on Discord. We're building this together."))
        self.assertFalse(offending("Sharever couldn’t reach this world. Check status and users."))


if __name__ == "__main__":
    unittest.main()
