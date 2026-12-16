"""build13: worlds/create came back 400 invalid_request. sharever.app's checkValue takes typed settings only:
booleans true/false, numbers as JSON numbers inside the game's range, one line of text up to 500 characters,
and keys the catalog knows. Connect types and checks every settings object the same way before it goes out."""
import json
import unittest
from unittest.mock import patch

from sharever_connect import ark_catalog
from sharever_connect.ark_catalog import catalog, typed_settings, typed_value
from sharever_connect.social import SocialClient, SocialError
from sharever_connect.views.create_world import Draft, request_body


def site_check_value(setting, value):
    """The site's rule, as the server code states it, for the test: what it accepts unchanged."""
    if setting.type == "boolean":
        return isinstance(value, bool)
    if setting.type in ("float", "integer"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        if setting.type == "integer" and value != int(value):
            return False
        low, high = setting.engine_range or (None, None)
        return (low is None or value >= low) and (high is None or value <= high)
    return isinstance(value, str) and "\n" not in value and len(value) <= 500


class SiteValueTests(unittest.TestCase):
    def test_every_new_world_body_passes_the_sites_check(self):
        current = catalog()
        known = {key.casefold() for key in current.settings}
        for style in ("custom", "relaxed", "boosted"):
            for pve in (True, False):
                body = request_body(Draft(name="Island", style=style, pve=pve, family=not pve))
                json.dumps(body)
                for key, value in body["settings"].items():
                    self.assertIn(key.casefold(), known, key)
                    self.assertTrue(site_check_value(current.setting(key), value), (style, key, value))

    def test_text_values_are_typed_and_refusals_have_reasons(self):
        current = catalog()
        boolean, number = current.setting("serverPVE"), current.setting("XPMultiplier")
        self.assertIs(typed_value(boolean, "True"), True)
        self.assertIs(typed_value(boolean, "false"), False)
        self.assertEqual(typed_value(number, "2"), 2.0)
        with self.assertRaisesRegex(ValueError, "On or Off"):
            typed_value(boolean, "maybe")
        with self.assertRaisesRegex(ValueError, "number"):
            typed_value(number, "lots")
        with self.assertRaisesRegex(ValueError, "number"):
            typed_value(number, True)
        typed, problems = typed_settings({"xpmultiplier": "3", "NoSuchSetting": 1, "serverPVE": "x"})
        self.assertEqual(typed, {"XPMultiplier": 3.0})
        self.assertEqual(set(problems), {"NoSuchSetting", "serverPVE"})

    def test_a_number_outside_the_games_range_is_refused(self):
        ranged = next((s for s in catalog().settings.values()
                       if s.type in ("float", "integer") and s.engine_range and s.engine_range[1] is not None), None)
        if ranged is None:
            self.skipTest("no ranged setting in this catalog")
        with self.assertRaisesRegex(ValueError, "Keep it"):
            typed_value(ranged, ranged.engine_range[1] + 1)

    def test_text_is_one_line_of_at_most_500(self):
        text = next((s for s in catalog().settings.values() if s.type == "text"), None)
        if text is None:
            self.skipTest("no text setting")
        self.assertEqual(typed_value(text, "hi"), "hi")
        with self.assertRaises(ValueError):
            typed_value(text, "a\nb")
        with self.assertRaises(ValueError):
            typed_value(text, "x" * 501)

    def test_nothing_the_site_would_refuse_leaves_connect(self):
        client = SocialClient.__new__(SocialClient)
        sent = []
        with patch.object(SocialClient, "_post", lambda self, path, body: sent.append(body) or {"ok": True}):
            with self.assertRaises(SocialError):
                client.parity("worlds/update", {"worldId": "A", "expectedRevision": 1,
                                                "settings": {"XPMultiplier": "lots"}})
            self.assertEqual(sent, [])
            client.parity("worlds/update", {"worldId": "A", "expectedRevision": 1,
                                            "settings": {"XPMultiplier": "2", "serverPVE": "True"}})
        self.assertEqual(sent[0]["settings"], {"XPMultiplier": 2.0, "serverPVE": True})


if __name__ == "__main__":
    unittest.main()
