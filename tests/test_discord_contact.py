"""There is no Sharever Discord server yet (21 Dec), only my own Discord name. Nothing in Connect may open an
invite link, and every place that sends people to Discord says which name to message. The server itself waits
on the roadmap under Planned."""
import json
import pathlib
import re
import unittest

from sharever_connect import error_registry
from sharever_connect.assistant import allowed_link
from sharever_connect.views.welcome import DISCORD

ROOT = pathlib.Path(__file__).resolve().parents[1] / "sharever_connect"
INVITE = re.compile(r"discord(?:app)?\.(?:gg|com/invite|com/channels)|dsc\.gg", re.IGNORECASE)


def texts(node):
    """Every string inside a JSON value."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from texts(value)
    elif isinstance(node, list):
        for value in node:
            yield from texts(value)


class DiscordContactTests(unittest.TestCase):
    def test_no_discord_invite_link_anywhere_in_the_app(self):
        found = []
        for path in ROOT.rglob("*"):
            if path.suffix in (".py", ".json", ".tsv", ".md", ".txt") and "__pycache__" not in path.parts:
                for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
                    if INVITE.search(line):
                        found.append(f"{path.relative_to(ROOT)}:{number}")
        self.assertEqual(found, [])

    def test_a_help_answer_cannot_turn_a_discord_link_into_a_button(self):
        for url in ("https://discord.gg/sharever", "https://discord.com/invite/x"):
            self.assertFalse(allowed_link(url), url)
        self.assertTrue(allowed_link("https://sharever.app/help"))

    def test_every_help_line_that_sends_people_to_discord_names_who(self):
        doc = json.loads((ROOT / "assets" / "help-articles-v1.json").read_text("utf-8"))
        lines = [text for text in texts(doc) if "Discord" in text]
        self.assertTrue(lines)
        for text in lines:
            self.assertIn(DISCORD, text, text)

    def test_registry_rows_offer_no_open_discord_button(self):
        for code in error_registry.CODES:
            row = error_registry.entry(code, round_two=True)
            self.assertNotIn("Discord", row.button, code)
            if "Discord" in row.body:
                self.assertIn(DISCORD, row.body, code)

    def test_short_lines_name_the_discord_name(self):
        from sharever_connect.views import games, help_api
        self.assertIn(DISCORD, games.MORE)
        self.assertIn(DISCORD, help_api.FALLBACKS["monthly_limit"])

    def test_the_discord_server_is_planned_not_available(self):
        doc = json.loads((ROOT / "assets" / "roadmap.json").read_text("utf-8"))
        rows = [row for part in ("games", "features", "community") for row in doc.get(part, [])]
        server = [row for row in rows if row["title"] == "A Sharever Discord server"]
        self.assertNotIn("Discord", [row["title"] for row in rows])   # nothing under Works today pretends it is there
        self.assertEqual([row["status"] for row in server], ["planned"])
        for row in rows:
            if "Discord" in row["title"] + row.get("line", "") and row is not server[0]:
                self.assertIn(DISCORD, row.get("line", ""), row)
        self.assertIn(DISCORD, doc["footers"]["games"])


if __name__ == "__main__":
    unittest.main()
