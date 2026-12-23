"""A list's version number is the code's own business: no text on screen says "Revision 8", "revision 7, you saw
6" or "rev 8" (23 Dec: the owner didn't understand the card "This list · Revision 8 · Saved today 11:59").

On screen a list says when it was saved ("Saved today 11:59 · 8 saves"), History's rows say when and by whom, with
"Latest" on the newest, and a version is mentioned only where it matters, in plain words ("This world uses an older
version of this list"). The numbers stay in the code, the data and the log."""
import ast
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORD = re.compile(r"\b(revisions?|rev)\b", re.IGNORECASE)
# A field name, a contract key or a route, never words for the screen: "revision", "modlists/revision"
KEY = re.compile(r"[a-z_/.:-]+")
LOG_CALLS = {"debug", "info", "warning", "error", "exception", "critical", "log"}
# Not for the screen either: the command journal's own SQL (its column is named revision)
ALLOWED = (("command_journal.py", "CREATE TABLE commands"),
           ("command_journal.py", "INSERT INTO commands(device,id,world,epoch,revision,"),
           ("command_journal.py", "SELECT epoch,revision,superseded FROM fences"))


def strings(path, source=None):
    """Every string literal in ``path`` that can reach the screen: not a docstring, not a log line's words."""
    tree = ast.parse(path.read_text(encoding="utf-8") if source is None else source)
    skipped = {id(node.body[0].value) for node in ast.walk(tree)
               if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
               and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in LOG_CALLS
                and node.args):
            skipped.update(id(inner) for inner in ast.walk(node.args[0]))   # the log line, not what it is given
    for node in ast.walk(tree):
        if id(node) in skipped:
            continue
        if isinstance(node, ast.JoinedStr):
            skipped.update(id(value) for value in node.values)
            yield node.lineno, "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value


def offending(path, text):
    if KEY.fullmatch(text.strip()) or any(path.name == name and start in text for name, start in ALLOWED):
        return None
    return WORD.search(text)


def found_in(path, source=None):
    return [f"{path.name}:{line}: {text[:120]!r}" for line, text in strings(path, source) if offending(path, text)]


class NoRevisionWordsTests(unittest.TestCase):
    def test_no_text_for_the_screen_says_revision(self):
        found = []
        for path in sorted((ROOT / "sharever_connect").rglob("*.py")):
            found.extend(found_in(path))
        self.assertEqual(found, [], "\n" + "\n".join(found))

    def test_the_scan_finds_a_planted_revision(self):
        view = ROOT / "sharever_connect" / "views" / "mods_list.py"
        planted = ('def words(full, log):\n'
                   '    """A revision in a docstring is the code\'s own."""\n'
                   '    log.info("A followed list\'s new revision waits (code M71): %s", full)\n'
                   '    body = {"revision": full.revision, "route": "modlists/revision", "why": "stale_revision"}\n'
                   '    title = f"Revision {full.revision}"\n'
                   '    line = "This world uses revision " + str(full.revision)\n'
                   '    toast = f"{full.name}, rev {full.revision}"\n'
                   '    return body, title, line, toast, "Revisions"\n')
        found = found_in(view, planted)
        self.assertEqual(len(found), 4, found)
        self.assertIn("mods_list.py:5: 'Revision {}'", found)
        self.assertIn("mods_list.py:6: 'This world uses revision '", found)
        self.assertIn("mods_list.py:7: '{}, rev {}'", found)
        self.assertIn("mods_list.py:8: 'Revisions'", found)

    def test_the_allowlist_is_used(self):
        journal = (ROOT / "sharever_connect" / "command_journal.py")
        texts = [text for _line, text in strings(journal)]
        for name, start in ALLOWED:
            self.assertTrue(any(start in text for text in texts), f"{name}: {start!r} is gone, drop it here")
        # the same words anywhere else are caught
        self.assertTrue(offending(ROOT / "sharever_connect" / "views" / "mods_list.py",
                                  "SELECT epoch,revision,superseded FROM fences WHERE device=?"))


if __name__ == "__main__":
    unittest.main()
