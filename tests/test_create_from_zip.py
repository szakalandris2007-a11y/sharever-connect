"""A world made from an imported ZIP (build22: "sharever.app didn't accept that… (invalid_request)", and the
request never left the PC).

The ZIP is a real one a player made with an AI helper for Ragnarok with 16 mods (tests/fixtures/ragnarok_pf16):
GameUserSettings.ini with five mod sections, Game.ini with the indexed keys PerLevelStatsMultiplier_Player[7] and
PerLevelStatsMultiplier_DinoTamed[7] and ten resource rows, and ModID-k.txt. Connect's own request check refused
the indexed keys, and a mod without a known name went without the label the site requires. Here the whole way:
import, the create body, Connect's check, and the site's own rules (tests/fake_parity_server.py)."""

import tempfile
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

from sharever_connect import ark_profiles, social
from sharever_connect.social import SocialClient
from sharever_connect.views.create_world import Draft, draft_from_profile, request_body
from tests.fake_parity_server import FakeParityServer

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "ragnarok_pf16"
CREW = "7a2d4f9e-0000-4000-8000-000000000002"
INDEXED = ("PerLevelStatsMultiplier_Player[7]", "PerLevelStatsMultiplier_DinoTamed[7]")
SECTIONS = ("PrimalFearExtinctionExpansion", "AwesomeSpyGlass", "DinoStorage2", "AutoEngrams", "AwesomeTeleporters")
NAMED = 5   # of the 16 mods; the other 11 have no name yet


def imported():
    """The fixture as the ZIP a player picks, read the way the app reads it."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "ragnarok_pf16.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in ("GameUserSettings.ini", "Game.ini", "ModID-k.txt"):
                archive.write(FIXTURE / name, name)
        return ark_profiles.read(path.name, path.read_bytes())


def crew_draft(profile):
    draft = draft_from_profile(Draft(name="Ragnarok PF", who="crew", crew_id=CREW), profile)
    mods = tuple((mod_id, f"Mod {place}" if place < NAMED else "", on)
                 for place, (mod_id, _title, on) in enumerate(draft.mods))
    return replace(draft, map_name="Ragnarok", mods=mods)


class CreateFromZipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ids = (FIXTURE / "ModID-k.txt").read_text(encoding="utf-8").strip().split(",")
        cls.profile = imported()
        cls.draft = crew_draft(cls.profile)
        cls.body = request_body(cls.draft, CREW)

    def test_the_import_reads_everything_in_the_zip(self):
        self.assertEqual(len(self.ids), 16)
        self.assertEqual([mod_id for mod_id, _title, _on in self.profile.mods], self.ids)
        for key in INDEXED:
            self.assertIn(key, self.profile.values)
        self.assertEqual([name for name, _pairs in self.profile.sections], list(SECTIONS))
        self.assertEqual(len(self.profile.resources), 10)

    def test_the_create_body_passes_connects_own_check(self):
        self.assertEqual(sum(1 for _id, title, _on in self.draft.mods if not title), 11)
        self.assertEqual(social.request_problem(social._REQUESTS["worlds/create"], self.body), None)
        self.assertTrue(social._REQUESTS["worlds/create"].is_valid(self.body))
        self.assertEqual((self.body["privacy"], self.body["crewId"], self.body["mapId"]), ("crew", CREW, "Ragnarok"))
        for key, value in zip(INDEXED, (3.0, 2.0)):
            self.assertEqual(self.body["settings"][key], value)
        # every mod goes with a label: its name, or "Workshop mod <id>" while the name isn't known
        self.assertEqual([mod["label"] for mod in self.body["mods"]],
                         [f"Mod {place}" for place in range(NAMED)]
                         + [f"Workshop mod {mod_id}" for mod_id in self.ids[NAMED:]])

    def test_the_site_accepts_it_whole(self):
        server = FakeParityServer(crews={CREW: "Night Raiders"})
        client = SocialClient("https://sharever.app", lambda: "device-token", server)
        reply = client.parity("worlds/create", self.body)
        world = server.worlds[reply["worldId"]]
        self.assertEqual(reply["revision"], 1)
        self.assertEqual((world["privacy"], world["crewId"], world["mapId"]), ("crew", CREW, "Ragnarok"))
        self.assertEqual([mod["id"] for mod in world["mods"]], self.ids)           # all 16, in load order
        self.assertTrue(all(mod["enabled"] and mod["label"] for mod in world["mods"]))
        for key, value in zip(INDEXED, (3.0, 2.0)):
            self.assertEqual(world["settings"][key], value)
        for section in SECTIONS:
            self.assertIn(f"[{section}]", world["iniOverrides"])
        self.assertIn("MaxTeleportersPerTribe=10", world["iniOverrides"])
        self.assertEqual(world["gameIniOverrides"].count("HarvestResourceItemAmountClassMultipliers="), 10)
        self.assertNotIn("ActiveMods", world["iniOverrides"])                      # mods travel as mods
        # and it reads back through Connect's reply check
        self.assertEqual(len(client.parity("worlds/get", {"worldId": reply["worldId"]})["mods"]), 16)

    def test_build22s_body_is_what_the_site_refused(self):
        """Without a label the site says which mod: the words name it, not "invalid_request"."""
        server = FakeParityServer(crews={CREW: "Night Raiders"})
        body = {**self.body, "mods": [dict(mod) for mod in self.body["mods"]]}
        del body["mods"][5]["label"]
        self.assertEqual(social.request_problem(social._REQUESTS["worlds/create"], body),
                         ("mods.5.label", "required", ()))
        with self.assertRaises(Exception) as caught:
            server(_request("worlds/create", body))
        self.assertEqual(caught.exception.code, 400)


def _request(path, body):
    import json
    import urllib.request
    return urllib.request.Request(f"https://sharever.app/api/public/connect/v1/{path}",
                                  data=json.dumps(body).encode(), method="POST")


if __name__ == "__main__":
    unittest.main()
