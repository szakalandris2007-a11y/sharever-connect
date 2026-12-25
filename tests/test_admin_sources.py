"""A web world's in-game admins on this PC: sharever.app's list and the ones its creator added here by hand
(admin_sources). Made-up people and files only, through the real admin command, engine and save package."""
import json
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import admin_sources, ingame_admins, world_handoff
from sharever_connect.ark_studio_config import Scope
from sharever_connect.command_execution import Lease, parse_payload
from sharever_connect.ingame_admins import ME, change
from sharever_connect.world_config import ADMINS, WorldConfigs, web_owner
from tests.test_world_sets import ALICE, BOB, CAROL, SetsCase, ids

DAVE = "76561198000000004"


class Case(SetsCase):
    """A is the creator's PC (ALICE is theirs), B a friend's. Who is signed in to Steam never matters by itself."""

    def setUp(self):
        super().setUp()
        self.note(self.a, "owner")
        self.note(self.b, "player")
        self.steam = int(ALICE)
        for place in ("ark_join", "hosting_panel"):
            self.enterContext(patch(f"sharever_connect.{place}.active_steam_account", lambda: self.steam))

    def note(self, pc, role):
        admin_sources.note_owned(pc.engine.path.parent, [{"worldId": self.world_id, "role": role}])

    def record(self, pc):
        return pc.engine.worlds[uuid.UUID(self.world_id).hex]

    def server_list(self, pc, *listed, epoch=1):
        """sharever.app's world.admins, sent ahead of a start."""
        world = self.record(pc)
        claim = SimpleNamespace(kind="world.admins", scope=Scope(self.world_id, 1, epoch), payload={
            "game": "ark_se", "mapId": world.map, "hostEpoch": epoch, "steamIds": list(listed), "beforeStart": True})
        lease = Lease()
        lease.renew(float("inf"))
        outcome = pc.execution.perform(claim, parse_payload(claim), lease)
        self.assertEqual(outcome.state, "succeeded", outcome.detail)
        for sid in (ALICE, BOB, CAROL, DAVE):
            self.assertNotIn(sid, outcome.detail)

    def admins(self, pc):
        return WorldConfigs(pc.install).read_access(web_owner(self.world_id), ADMINS) or b""

    def assertAdmins(self, pc, *wanted):
        self.assertEqual(sorted(self.admins(pc).decode().split()), sorted(wanted))


class CreatorsPcTests(Case):
    def setUp(self):
        super().setUp()
        self.play(self.a, self.world_id)

    def test_a_list_without_the_creator_doesnt_take_their_right(self):
        world = self.record(self.a)
        change(world, ME, True, int(ALICE))
        self.server_list(self.a, BOB)
        self.assertAdmins(self.a, ALICE, BOB)
        admin_sources.confirm(world, ALICE)      # the creator pressed the button on People
        self.server_list(self.a, ALICE, BOB)     # the server knows the creator now
        with self.assertLogs("sharever_connect.admin_sources", "WARNING") as logs:
            self.server_list(self.a, BOB)        # and forgets them again
        self.assertAdmins(self.a, ALICE, BOB)
        self.assertNotIn(ALICE, " ".join(logs.output))
        self.steam = int(DAVE)                   # someone else plays on this PC: that changes nothing
        self.server_list(self.a)
        self.assertAdmins(self.a, ALICE)

    def test_a_member_taken_off_is_gone_also_while_their_steam_account_is_open_here(self):
        """Two people share the creator's PC: whose Steam is open says nothing about whose world it is."""
        self.server_list(self.a, ALICE, BOB)
        self.steam = int(BOB)
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE)
        self.steam = None
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE)

    def test_the_account_signed_in_here_is_shown_and_can_be_removed_like_anyone(self):
        world = self.record(self.a)
        change(world, BOB, True, None)
        self.server_list(self.a, ALICE)
        for players, name in (((), ingame_admins.SIGNED_IN), ([(BOB, "Rex")], "Rex")):
            self.assertEqual([(row.name, row.ref) for row in ingame_admins.by_hand(world, players, int(BOB))], [(name, BOB)])
        change(world, BOB, False, None)
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE)

    def test_the_creators_new_steam_account_takes_the_old_ones_place(self):
        world = self.record(self.a)
        admin_sources.confirm(world, ALICE)
        self.server_list(self.a, ALICE)
        admin_sources.confirm(world, CAROL)
        self.server_list(self.a, CAROL)
        self.assertAdmins(self.a, CAROL)

    def test_a_confirmed_account_alone_changes_no_list(self):
        world = self.record(self.a)
        change(world, BOB, True, None)
        admin_sources.confirm(world, ALICE)
        self.assertAdmins(self.a, BOB)
        self.assertFalse(admin_sources.from_server(world))
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE, BOB)

    def test_someone_sharever_app_lists_isnt_also_added_here(self):
        self.server_list(self.a, ALICE, BOB)
        change(self.record(self.a), BOB, True, None)
        self.assertEqual(ingame_admins.by_hand(self.record(self.a), (), None), ())
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE)

    def test_who_was_added_here_stays_until_the_creator_takes_them_off(self):
        world = self.record(self.a)
        change(world, CAROL, True, None)
        self.assertEqual(ingame_admins.by_hand(world, (), None), (), "no list came yet: this PC's list is the list")
        self.server_list(self.a, ALICE, BOB)
        self.server_list(self.a, ALICE, BOB)
        self.assertAdmins(self.a, ALICE, BOB, CAROL)
        self.assertEqual([(row.name, row.ref) for row in ingame_admins.by_hand(world, [(CAROL, "Rex")], None)],
                         [("Rex", CAROL)])
        change(world, CAROL, False, None)
        self.assertEqual(ingame_admins.by_hand(world, (), None), ())
        self.server_list(self.a, ALICE, BOB)
        self.assertAdmins(self.a, ALICE, BOB)

    def test_a_member_taken_off_is_gone_also_when_they_were_added_here_first(self):
        change(self.record(self.a), BOB, True, None)
        self.server_list(self.a, ALICE, BOB)     # sharever.app has them: from now on it decides
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE)

    def test_another_world_never_gets_them(self):
        other = self.other()
        change(self.record(self.a), CAROL, True, None)
        self.server_list(self.a, ALICE)
        self.play(self.a, other)
        self.assertEqual(WorldConfigs(self.a.install).read_access(web_owner(other), ADMINS), None)

    def test_a_write_that_stops_in_between_loses_nobody(self):
        change(self.record(self.a), CAROL, True, None)
        with patch.object(WorldConfigs, "write_access", side_effect=OSError(28, "full")), self.assertRaises(OSError):
            admin_sources.take(self.record(self.a), [ALICE], mine=True)
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE, CAROL)

    def test_an_unreadable_note_counts_the_list_as_added_here(self):
        change(self.record(self.a), CAROL, True, None)
        self.server_list(self.a, ALICE)
        configs = WorldConfigs(self.a.install)
        admin_sources._path(configs, web_owner(self.world_id)).write_text("{")
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE, CAROL)

    def test_no_steam_id_in_a_repr(self):
        self.server_list(self.a, ALICE)
        self.assertNotIn("7656119", repr(admin_sources.read(WorldConfigs(self.a.install), web_owner(self.world_id))))


class OtherPcTests(Case):
    def test_a_host_who_isnt_the_creator_cant_add_themselves(self):
        self.play(self.b, self.world_id)
        self.steam = int(DAVE)
        change(self.record(self.b), DAVE, True, None)
        self.server_list(self.b, ALICE, BOB)
        self.assertAdmins(self.b, ALICE, BOB)

    def test_without_a_list_the_file_stays_as_it_is(self):
        self.play(self.b, self.world_id)
        change(self.record(self.b), DAVE, True, None)
        self.play(self.b, self.world_id)
        self.assertAdmins(self.b, DAVE)

    def test_an_unknown_owner_keeps_the_note_for_later(self):
        """The list of worlds wasn't read yet: nobody is added, and nothing is forgotten either."""
        self.play(self.a, self.world_id)
        change(self.record(self.a), CAROL, True, None)
        (self.a.engine.path.parent / admin_sources.OWNED).unlink()
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE)
        self.note(self.a, "owner")
        self.server_list(self.a, ALICE)
        self.assertAdmins(self.a, ALICE, CAROL)


class MovingTests(Case):
    def test_to_a_friends_pc_and_back(self):
        self.host(self.a, 1)
        change(self.record(self.a), CAROL, True, None)
        self.server_list(self.a, ALICE, BOB)
        epoch = self.move(self.a, self.b, 1)
        self.server_list(self.b, ALICE, BOB, DAVE, epoch=epoch)     # before its first start there
        self.assertAdmins(self.b, ALICE, BOB, DAVE)
        self.host(self.b, epoch)
        self.assertAdmins(self.b, ALICE, BOB, DAVE)
        epoch = self.move(self.b, self.a, epoch)
        self.assertEqual([row.ref for row in ingame_admins.by_hand(self.record(self.a), (), None)], [CAROL],
                         "shown before the next start too, which makes them an admin again")
        self.server_list(self.a, ALICE, BOB, epoch=epoch)           # DAVE was taken off meanwhile
        self.host(self.a, epoch)
        self.assertAdmins(self.a, ALICE, BOB, CAROL)

    def test_who_is_removed_before_the_next_start_stays_removed(self):
        self.host(self.a, 1)
        change(self.record(self.a), CAROL, True, None)
        self.server_list(self.a, ALICE)
        epoch = self.move(self.a, self.b, 1)
        self.server_list(self.b, ALICE, epoch=epoch)
        self.host(self.b, epoch)
        epoch = self.move(self.b, self.a, epoch)
        change(self.record(self.a), CAROL, False, None)
        self.assertEqual(ingame_admins.by_hand(self.record(self.a), (), None), ())
        self.server_list(self.a, ALICE, epoch=epoch)
        self.assertAdmins(self.a, ALICE)

    def test_a_right_taken_off_on_the_other_pc_doesnt_come_back(self):
        """No list from sharever.app there: the list that comes back is what was last chosen."""
        self.host(self.a, 1)
        change(self.record(self.a), CAROL, True, None)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        change(self.record(self.b), CAROL, False, None)
        epoch = self.move(self.b, self.a, epoch)
        self.server_list(self.a, ALICE, epoch=epoch)
        self.assertAdmins(self.a, ALICE)

    def test_nobody_becomes_added_here_through_a_save(self):
        self.host(self.a, 1)
        epoch = self.move(self.a, self.b, 1)
        self.host(self.b, epoch)
        change(self.record(self.b), DAVE, True, None)
        epoch = self.move(self.b, self.a, epoch)
        self.assertAdmins(self.a, DAVE)
        self.server_list(self.a, ALICE, epoch=epoch)
        self.assertAdmins(self.a, ALICE)

    def test_a_save_says_whose_list_it_carries(self):
        self.host(self.a, 1)
        self.move(self.a, self.b, 1)
        newest = lambda pc: max((pc.folder / "out").rglob("*.sharever-world"), key=lambda p: p.stat().st_mtime)
        self.assertIs(world_handoff.read_package(newest(self.a)).admins_from_site, False)
        self.server_list(self.b, ALICE, epoch=2)
        self.assertTrue(admin_sources.from_server(self.record(self.b)))


class OwnedTests(unittest.TestCase):
    def test_what_the_worlds_list_says_is_kept_and_updated(self):
        folder, mine, other = Path(self.enterContext(tempfile.TemporaryDirectory())), str(uuid.uuid4()), str(uuid.uuid4())
        self.assertFalse(admin_sources.is_owner(folder, mine))
        admin_sources.note_owned(folder, [{"worldId": mine.upper(), "role": "owner"}, {"worldId": other, "role": "admin"},
                                          {"worldId": "?"}, None])
        self.assertTrue(admin_sources.is_owner(folder, mine))
        self.assertFalse(admin_sources.is_owner(folder, other))
        admin_sources.note_owned(folder, [{"worldId": other, "role": "owner"}])
        self.assertTrue(admin_sources.is_owner(folder, mine), "missing from one list says nothing")
        admin_sources.note_owned(folder, [{"worldId": mine, "role": "player"}])   # another account signed in
        self.assertFalse(admin_sources.is_owner(folder, mine))
        (folder / admin_sources.OWNED).write_text(json.dumps([]))
        self.assertFalse(admin_sources.is_owner(folder, mine))


if __name__ == "__main__":
    unittest.main()
