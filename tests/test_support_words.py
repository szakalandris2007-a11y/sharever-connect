"""The support figures file (build13): one local file in the shape the server will send, nothing made up."""
import json
import tempfile
import unittest
from pathlib import Path

from sharever_connect import support_data
from sharever_connect.views import support


class SupportDataTests(unittest.TestCase):
    def test_the_bundled_file_has_no_invented_figures(self):
        raw = json.loads(support_data.BUNDLED.read_text(encoding="utf-8"))
        self.assertEqual(raw["schema"], 1)
        data = support_data.load()
        self.assertFalse(data.reported)
        self.assertIsNone(data.received)
        self.assertIsNone(data.costs_total, "amounts still to come")
        self.assertEqual([c.name for c in data.costs][:4], ["Claude Max", "ChatGPT Plus", "Lovable", "Relay server"])
        self.assertTrue(all(c.monthly is None for c in data.costs))
        self.assertEqual(data.supporters, ())
        self.assertEqual(sorted(raw), ["costs", "currency", "schema", "supporters", "totals"],
                         "all support keeps Sharever running (19 Dec): no share set aside, no receipts")

    def test_malformed_parts_are_left_out_not_guessed(self):
        data = support_data.parse({"currency": 5, "totals": {"received": "lots", "this_month": -3},
                                   "costs": [{"name": ""}, "x", {"name": "Relay", "monthly": True}],
                                   "supporters": [{"name": "  "}, {"name": "Ana"}]})
        self.assertIsNone(data.currency)
        self.assertIsNone(data.received)
        self.assertIsNone(data.this_month)
        self.assertEqual([(c.name, c.monthly) for c in data.costs], [("Relay", None)])
        self.assertEqual(data.supporters, ("Ana",))
        self.assertEqual(support_data.parse(None), support_data.SupportData())

    def test_an_unreadable_file_gives_an_empty_page_not_a_crash(self):
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "support.json"
            broken.write_text("{nope", encoding="utf-8")
            self.assertEqual(support_data.load(broken), support_data.SupportData())
            self.assertEqual(support_data.load(Path(folder) / "missing.json"), support_data.SupportData())

    def test_money_and_totals(self):
        data = support_data.parse({"currency": "EUR", "costs": [{"name": "A", "monthly": 100},
                                                                {"name": "B", "monthly": 12.5}]})
        self.assertEqual(data.costs_total, 112.5)
        self.assertIsNone(data.covered, "nothing in this month yet")
        self.assertEqual(support_data.parse({"costs": [{"name": "A", "monthly": 100}],
                                             "totals": {"this_month": 150}}).covered, 1.0)
        self.assertEqual(data.money(112.5), "112.5 EUR")
        self.assertEqual(data.money(1200), "1,200 EUR")
        self.assertIsNone(data.money(None))

    def test_the_payment_and_source_links_are_unchanged(self):
        self.assertEqual(support.SUPPORT_LINKS["patreon"], "https://www.patreon.com/cw/sharever")
        self.assertEqual(support.SUPPORT_LINKS["coffee"], "https://buymeacoffee.com/sharever")
        self.assertEqual(support.SOURCE_URL, "https://github.com/szakalandris2007-a11y/sharever-connect")


if __name__ == "__main__":
    unittest.main()
