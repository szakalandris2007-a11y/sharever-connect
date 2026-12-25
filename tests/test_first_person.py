"""Sharever is made by one person: anything about who builds, supports or fixes it says "I" or "me", never
"we", "us", "our" or "the team".

The app itself never says "I" (Mossort step 4 review): it is "Connect", and the person using it is "you". "I" is
only the owner, in his own texts: the welcome, the holiday note, the Support Sharever page, Help's answers, the Discord
line in Report a problem and the invite a player sends to friends."""
import ast
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORD = re.compile(r"\b(we|we['’](?:ll|re|ve|d)|us|our|ours|ourselves|team)\b", re.IGNORECASE)
# "we" that means the maker together with the players, words players type to search Help, and a team of players
# in ARK's own setting help (the PvP respawn settings); the patterns that read a player's message to the Builder
# (pack_keeper.py), whole, so no sentence of the app's fits them
ALLOWED = ("We're building this together.", "help us", "killed by a team",
           "should i|should we|why", "(?:you|we)", "my our your this", "\n    we want wanted would", "for me us ki le")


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


APP_I = re.compile(r"(?<![\w’'])(I|I’m|I'm|I’ll|I'll|I’ve|I've|I’d|I'd|me)(?![\w’'])")
# the owner's own texts, where "I" and "me" are him
OWNER_FILES = {"welcome.py", "holiday.py", "support.py", "help.py"}
OWNER_TEXTS = ("Come play ARK: Survival Evolved with me", "For example: I pressed Join",
                "For quicker help, message me on Discord.",   # Report a problem: the owner answers there himself
                "…and a lot more to come, as you and I build it together")   # roadmap, his words (same on the website)
# Words in the user's own voice (a tab they pick), not the app's
USER_TEXTS = ("Shared with me", "Me and ", "Only me", "Take me there",   # New world: who plays, in the player's words
              "Make me an admin in ARK")   # New world: the player's own switch
UI_FILES = ("views", "window.py", "overlays.py", "components.py", "pages.py", "title_bar.py")


def app_says_i(path, text):
    if path.name in OWNER_FILES or any(text.startswith(own) for own in OWNER_TEXTS + USER_TEXTS):
        return None
    return APP_I.search(text)


class FirstPersonTests(unittest.TestCase):
    def test_the_app_never_speaks_as_i(self):
        found = []
        base = ROOT / "sharever_connect"
        paths = sorted({path for name in UI_FILES
                        for path in ((base / name).glob("*.py") if (base / name).is_dir() else [base / name])})
        for path in paths:
            for line, text in strings(path):
                if app_says_i(path, text):
                    found.append(f"{path.relative_to(ROOT)}:{line}: {text[:120]!r}")
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_scan_tells_the_app_from_the_owner(self):
        view = ROOT / "sharever_connect" / "views" / "settings.py"
        self.assertTrue(app_says_i(view, "How I run on this computer"))
        self.assertTrue(app_says_i(view, "closing the window keeps me in the notification area"))
        self.assertFalse(app_says_i(view, "How Connect runs on this computer"))
        self.assertFalse(app_says_i(view, "ARK: Survival Evolved found in Steam"))   # no "I" in a word
        self.assertFalse(app_says_i(ROOT / "sharever_connect" / "views" / "welcome.py", "message me on Discord"))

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

    def test_us_and_our_are_caught_as_whole_words_only(self):
        """23 Dec: a toast in a screenshot ended in "…of us". Every string of the app (the error codes' data
        too) goes through ``offending`` above; "us" and "our" inside other words never count."""
        for text in ("Only 2 of us", "One of us is hosting", "Tell us what happened", "US", "Join our world",
                     "Ours is newer", "Saved for us.", "(our copy)"):
            self.assertTrue(offending(text), text)
        for text in ("Status", "A bonus for every tame", "Use this list", "Focus", "Your hours", "Four tours",
                     "Previous", "Courier", "Museum", "Just a moment", "outsource", "USB", "use_status"):
            self.assertFalse(offending(text), text)
        data = ROOT / "sharever_connect" / "error_codes_data.py"
        self.assertTrue(data.is_file())
        self.assertIn(data, list((ROOT / "sharever_connect").rglob("*.py")))   # the scan above reads it


if __name__ == "__main__":
    unittest.main()
