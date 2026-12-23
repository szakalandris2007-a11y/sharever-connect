"""Load order (build26): "Top loads first". The list as shown is the order that is saved (modlists/save), the
order a world gets (worlds/update), and the order ARK's ActiveMods line holds on the host: first row = first in
ActiveMods = highest priority. Each test moves Primal Fear to the top and to the bottom and follows it through."""

import re
import unittest
from unittest import mock

from sharever_connect import ark_profiles, mods_ai, mods_api, mods_follow
from sharever_connect.ark_local_protocol import parse_mod_rules
from sharever_connect.ark_studio_config import Configuration, Preparation, Scope, render
from sharever_connect.client_mods import mod_ids
from sharever_connect.mods_api import ModEntry
from sharever_connect.preparation_io import PrepareError
from sharever_connect.views import mods_page
from tests.test_mods_lists_boards import Boards
from tests.test_mods_page import ETERNAL, PRIMAL, S_PLUS, SPYGLASS, WORLD

COMMON = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 1}
START = (S_PLUS, ETERNAL, PRIMAL, SPYGLASS)   # Primal Fear third


def ids(entries):
    return [entry["id"] if isinstance(entry, dict) else entry.id for entry in entries]


def host_configuration(world_mods):
    """What sharever.app sends the host for a world with ``world_mods`` (worlds/update's entries): the list as
    saved, and the enabled ones in the same order."""
    return Configuration.parse(Scope(WORLD, 1, 1), COMMON | {
        "catalogVersion": 2, "launch": {"branch": "public", "flags": []}, "settings": {},
        "iniOverrides": "", "gameIniOverrides": "", "mods": [dict(entry) for entry in world_mods],
        "activeMods": [entry["id"] for entry in world_mods if entry.get("enabled", True)]})


def active_line(gus):
    """The ids of the one ActiveMods line in a GameUserSettings.ini text, in order."""
    lines = re.findall(r"(?mi)^ActiveMods=(.*)$", gus)
    assert len(lines) == 1, lines
    return lines[0].strip().split(",")


class Shown(Boards):
    """The list's screen: its rows, the save payload, the world's mods and the host's ActiveMods line."""

    def setUp(self):
        super().setUp()
        self.sent = []
        real = mods_api.ModsApi._post

        def post(api, route, body, *args, **kwargs):
            self.sent.append((route, body))
            return real(api, route, body, *args, **kwargs)

        patcher = mock.patch.object(mods_api.ModsApi, "_post", post)
        patcher.start()
        self.addCleanup(patcher.stop)

    def rows(self, screen):
        """The mod ids of the rows from the top, as the card holds them."""
        box = screen.list_box
        return [box.itemAt(index).widget().entry.id for index in range(box.count())
                if box.itemAt(index).widget() is not None and not box.itemAt(index).widget().isHidden()]

    def places(self, screen):
        return {row.entry.id: row.place.text() for row in screen.rows.values()}

    def save(self, screen):
        self.sent.clear()
        screen.save.click()
        saves = [body for route, body in self.sent if route == "modlists/save"]
        self.assertEqual(len(saves), 1)
        return saves[0]

    def to_world(self, screen):
        self.site.calls.clear()
        done, failed = [], []
        self.assertTrue(self.view.model.use_in_world(WORLD, screen.full, "follow", done.append, failed.append))
        self.assertEqual(failed, [])
        updates = [body for path, body in self.site.calls if path == "worlds/update"]
        self.assertEqual(len(updates), 1)
        return updates[0]["mods"]

    def follow_through(self, screen, expected):
        """Rows -> modlists/save -> the saved list -> worlds/update -> the host's ActiveMods line."""
        self.assertEqual(self.rows(screen), expected, "the rows as shown")
        self.assertEqual(self.places(screen), {mod_id: str(index + 1) for index, mod_id in enumerate(expected)})
        body = self.save(screen)
        self.assertEqual(ids(body["mods"]), expected, "modlists/save carries the rows' order")
        self.assertEqual(ids(self.server.lists[screen.full.id]["mods"]), expected)
        self.assertEqual(ids(screen.full.mods), expected, "and the answer is read back in that order")
        self.assertEqual(self.rows(screen), expected)
        world = self.to_world(screen)
        self.assertEqual(ids(world), expected, "worlds/update carries it to the world")
        config = host_configuration(world)
        self.assertEqual(list(config.preparation.active_mods), expected)
        self.assertEqual(active_line(config.documents[0]), expected, "first row = first in ActiveMods")
        return config

    def test_the_order_as_opened_goes_through_unchanged(self):
        made, screen = self.open_mine(mods=START)
        screen.switch(SPYGLASS.id, False)   # something to save
        expected = ids(START)
        body = self.save(screen)
        self.assertEqual(ids(body["mods"]), expected)
        world = self.to_world(screen)
        self.assertEqual(ids(world), expected)
        self.assertEqual(active_line(host_configuration(world).documents[0]), expected[:-1],
                         "a mod that is off keeps its place in the list and is left out of ActiveMods")

    def test_primal_fear_moved_to_the_top_is_first_everywhere(self):
        made, screen = self.open_mine(mods=START)
        self.assertEqual(screen.order.text(), "Top loads first. Drag a row to change the order.")
        self.assertTrue(screen.move_to(PRIMAL.id, 0))   # a drag's drop at the very top
        self.follow_through(screen, [PRIMAL.id, S_PLUS.id, ETERNAL.id, SPYGLASS.id])

    def test_primal_fear_moved_to_the_bottom_is_last_everywhere(self):
        made, screen = self.open_mine(mods=START)
        self.assertTrue(screen.move_to(PRIMAL.id, len(screen.draft)))
        self.follow_through(screen, [S_PLUS.id, ETERNAL.id, SPYGLASS.id, PRIMAL.id])

    def test_the_up_and_down_buttons_do_the_same(self):
        made, screen = self.open_mine(mods=START)
        row = screen.rows[PRIMAL.id]
        row.up.click()
        row.up.click()
        self.assertFalse(row.up.isEnabled(), "at the top")
        self.follow_through(screen, [PRIMAL.id, S_PLUS.id, ETERNAL.id, SPYGLASS.id])
        for _ in range(3):
            screen.rows[PRIMAL.id].down.click()
        self.assertFalse(screen.rows[PRIMAL.id].down.isEnabled(), "at the bottom")
        self.follow_through(screen, [S_PLUS.id, ETERNAL.id, SPYGLASS.id, PRIMAL.id])

    def test_top_then_bottom_then_reopened_from_the_server(self):
        made, screen = self.open_mine(mods=START)
        screen.move_to(PRIMAL.id, 0)
        self.follow_through(screen, [PRIMAL.id, S_PLUS.id, ETERNAL.id, SPYGLASS.id])
        screen.move_to(PRIMAL.id, len(screen.draft))
        self.follow_through(screen, [S_PLUS.id, ETERNAL.id, SPYGLASS.id, PRIMAL.id])
        screen.load()   # modlists/get again
        self.assertEqual(self.rows(screen), [S_PLUS.id, ETERNAL.id, SPYGLASS.id, PRIMAL.id])

    def test_the_read_on_this_pc_never_reorders_the_rows(self):
        made, screen = self.open_mine(mods=(SPYGLASS, PRIMAL, S_PLUS))   # not sorted by id or by name
        self.assertEqual(self.engine.asked[-1], (SPYGLASS.id, PRIMAL.id, S_PLUS.id))
        self.assertEqual(self.rows(screen), [SPYGLASS.id, PRIMAL.id, S_PLUS.id])
        screen.move_to(PRIMAL.id, 0)
        screen.read_on_pc(force=True)
        self.assertEqual(self.rows(screen), [PRIMAL.id, SPYGLASS.id, S_PLUS.id])

    def test_a_world_profile_and_a_followed_lists_new_revision_use_the_same_order(self):
        made, screen = self.open_mine(mods=START)
        screen.move_to(PRIMAL.id, 0)
        self.save(screen)
        expected = [PRIMAL.id, S_PLUS.id, ETERNAL.id, SPYGLASS.id]
        self.assertEqual(ids(mods_follow.world_mods(screen.full)), expected)
        self.assertIs(mods_page.world_mods, mods_follow.world_mods, "one builder for worlds/update's mods")


class Host(unittest.TestCase):
    """The host's side: the configuration sharever.app sends, and the ActiveMods line Connect writes."""

    def entries(self, *mods, off=()):
        return [{"id": mod.id, "label": mod.label, "enabled": mod.id not in off} for mod in mods]

    def test_active_mods_is_the_list_from_the_top(self):
        for order in ((PRIMAL, S_PLUS, ETERNAL), (S_PLUS, ETERNAL, PRIMAL)):   # Primal Fear first, then last
            config = host_configuration(self.entries(*order))
            self.assertEqual(active_line(config.documents[0]), ids(order))
            self.assertEqual(list(config.preparation.active_mods), ids(order))
            self.assertEqual(list(config.desired_ids), ids(order))

    def test_a_mod_that_is_off_is_left_out_and_the_others_keep_their_order(self):
        config = host_configuration(self.entries(PRIMAL, S_PLUS, ETERNAL, off=(S_PLUS.id,)))
        self.assertEqual(active_line(config.documents[0]), [PRIMAL.id, ETERNAL.id])

    def test_an_active_order_that_disagrees_with_the_list_is_refused(self):
        entries = self.entries(PRIMAL, S_PLUS, ETERNAL)
        with self.assertRaises(PrepareError):
            Configuration.parse(Scope(WORLD, 1, 1), COMMON | {
                "catalogVersion": 2, "launch": {"branch": "public", "flags": []}, "settings": {},
                "iniOverrides": "", "gameIniOverrides": "", "mods": entries,
                "activeMods": sorted(entry["id"] for entry in entries)})

    def test_render_writes_the_order_it_is_given_over_an_older_line(self):
        old = f"[ServerSettings]\nActiveMods={S_PLUS.id},{PRIMAL.id}\nXPMultiplier=2\n"
        for order in ([PRIMAL.id, S_PLUS.id, ETERNAL.id], [S_PLUS.id, ETERNAL.id, PRIMAL.id]):
            gus, _game = render(old, "", {}, order)
            self.assertEqual(active_line(gus), order)
            self.assertIn("XPMultiplier=2", gus)

    def test_the_preparation_and_the_start_keep_the_order(self):
        for order in ([PRIMAL.id, S_PLUS.id], [S_PLUS.id, PRIMAL.id]):
            prep = Preparation.parse(Scope(WORLD, 1, 1), COMMON | {"branch": "public", "mods": list(order)})
            self.assertEqual(list(prep.active_mods), order)

    def test_what_ark_says_it_loaded_is_read_in_its_own_order(self):
        def rules(order):
            fields = [(b"HASACTIVEMODS_I", b"1")] + [(f"MOD{index}_s".encode(), mod_id.encode())
                                                     for index, mod_id in enumerate(order)]
            fields.reverse()   # however the packet lists them, the MODn index decides
            body = b"".join(key + b"\0" + value + b"\0" for key, value in fields)
            return b"\xff\xff\xff\xffE" + len(fields).to_bytes(2, "little") + body

        for order in ((PRIMAL.id, S_PLUS.id, ETERNAL.id), (S_PLUS.id, ETERNAL.id, PRIMAL.id)):
            self.assertEqual(parse_mod_rules(rules(order)), order)


class Helpers(unittest.TestCase):
    """The small builders on the way: none of them sorts or goes through a set."""

    def test_the_save_body_is_the_entries_in_order(self):
        seen = []
        api = mods_api.ModsApi(lambda *args, **kwargs: seen.append(args) or {})
        for order in ((PRIMAL, S_PLUS, ETERNAL), (S_PLUS, ETERNAL, PRIMAL)):
            seen.clear()
            try:
                api.save(name="Pack", mods=order)
            except mods_api.ModsError:
                pass   # the empty answer of this stand-in: the body is what is looked at
            body = next(arg for args in seen for arg in args if isinstance(arg, dict) and "mods" in arg)
            self.assertEqual(ids(body["mods"]), ids(order))

    def test_reading_a_list_keeps_the_servers_order(self):
        docs = [entry.to_json() for entry in (SPYGLASS, PRIMAL, S_PLUS)]
        self.assertEqual(ids(mods_api._entries(docs)), [SPYGLASS.id, PRIMAL.id, S_PLUS.id])

    def test_world_mods_for_a_joining_pc_keep_the_order_too(self):
        self.assertEqual(mod_ids([{"id": PRIMAL.id}, {"id": S_PLUS.id, "enabled": True}, {"id": ETERNAL.id}]),
                         (PRIMAL.id, S_PLUS.id, ETERNAL.id))

    def test_an_active_mods_line_is_read_and_written_in_its_order(self):
        for order in ([PRIMAL.id, S_PLUS.id, ETERNAL.id], [S_PLUS.id, ETERNAL.id, PRIMAL.id]):
            line = "ActiveMods=" + ",".join(order)
            self.assertEqual(ark_profiles.workshop_ids(line), order)
            profile = ark_profiles.read_ini(f"[ServerSettings]\n{line}\n")
            self.assertEqual([mod[0] for mod in profile.mods], order)
            written = [text for _section, text in ark_profiles.section_lines(profile)[ark_profiles.GUS]
                       if text.startswith("ActiveMods=")]
            self.assertEqual(written, [line])

    def test_adding_a_needed_mod_puts_it_above_the_mod_that_needs_it_and_moves_nothing_else(self):
        extinction = ModEntry("1681125667", "Primal Fear Extinction Expansion")
        after = mods_page.needs_first((S_PLUS, extinction, SPYGLASS), (PRIMAL,), {extinction.id: (PRIMAL.id,)})
        self.assertEqual(ids(after), [S_PLUS.id, PRIMAL.id, extinction.id, SPYGLASS.id])

    def test_the_doctors_order_fix_moves_only_the_named_mods(self):
        mods = (S_PLUS, ETERNAL, PRIMAL, SPYGLASS)
        fix = mods_api.Fix("reorder", (PRIMAL.id, ETERNAL.id))
        after = mods_ai.apply_fix(mods, fix)
        self.assertEqual(ids(after), [S_PLUS.id, PRIMAL.id, ETERNAL.id, SPYGLASS.id])


if __name__ == "__main__":
    unittest.main()
