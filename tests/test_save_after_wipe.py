"""A save that is much smaller because only wild creatures are gone is a good save (24 Dec: a wipe in a young world took
its map file from 41 to 2 MB and Connect held the copy as damaged). A cut, zeroed, reset or emptied one is still held."""

import shutil
import struct
from unittest.mock import patch

from sharever_connect import creature_count, world_saves
from tests.save_builder import Save
from tests.test_damaged_save import PROFILE, TRIBE, Base, write

ME = "PlayerPawnTest_Male_C"
MINE = 1_000_000_123


def world(wild=400, *, bodies=2, tames=3, walls=20, items=20, clock=1915.0, number=0, kinds=("Dodo", "Raptor", "Coel")):
    """A save shaped like his: bodies with items, a weapon in the hand and effects, tames, structures, creatures.
    ``number`` makes every own name another one, as in a world ARK made new."""
    save = Save()
    save.name("None")
    for each in range(bodies):
        own = f"{ME}#{number + each}"
        save.creature(ME, own, team=MINE + each)
        save.holds(own, *["PrimalItem_Berry_C"] * (items // bodies))
        save.add("WeapFists_C", f"WeapFists_C#{number + each}", props=[("TargetingTeam", MINE + each)])
        save.add("Buff_Base_C", f"Buff_Base_C#{number + each}", props=[("TargetingTeam", MINE + each)])
    for each in range(tames):
        save.creature("Dodo_Character_BP_C", f"Dodo_Character_BP_C#{number + 90_000 + each}", team=MINE)
    for each in range(walls):
        save.add("Wall_Wood_C", f"Wall_Wood_C#{number + each}", props=[("TargetingTeam", MINE)])
    for each in range(wild):
        kind = f"{kinds[each % len(kinds)]}_Character_BP_C"
        save.creature(kind, f"{kind}#{number + each}", team=each % 7)
    save.add("InstancedFoliageActor", f"InstancedFoliageActor#{number}")
    return save.bytes(clock)


GOOD = world()
WIPED = world(10, clock=2002.0)


class SmallerSaveTests(Base):
    def setUp(self):
        super().setUp()
        write(self.world, "TheIsland.ark", GOOD)
        self.good, _ = world_saves.take(self.world, "manual")

    def codes(self, data):
        """(the rule before Start, whether a new automatic copy is held) for ``data`` as the world's map."""
        write(self.world, "TheIsland.ark", data)
        found = world_saves.check_live(self.world)
        return found[0] if found else "", world_saves.take(self.world, "automatic")[0].held

    def assertGood(self, data):
        self.assertLess(len(data), len(GOOD) / 2)
        self.assertEqual(self.codes(data), ("", False))

    def assertHeld(self, data):
        self.assertLess(len(data), len(GOOD) / 2)
        self.assertEqual(self.codes(data), (world_saves.MAP_SMALL, True))

    def test_a_wild_wipe_is_a_good_save(self):
        self.assertGood(WIPED)

    def test_many_kinds_switched_off_is_a_good_save(self):
        self.assertGood(world(60, kinds=("Dodo",), clock=9000.0))

    def test_playing_on_after_a_wipe_is_a_good_save(self):
        """One structure in ten, one of three tames and half of the items may be gone, and new ones don't matter."""
        self.assertGood(world(10, bodies=3, tames=2, walls=18, items=12, clock=2500.0))

    def test_a_file_cut_off_anywhere_is_held(self):
        for size in (1, 25, 26, 500, len(WIPED) // 4, len(WIPED) // 2, len(WIPED) - 200, len(WIPED) - 13,
                     len(WIPED) - 1):
            with self.subTest(size=size):
                self.assertHeld(WIPED[:size])

    def test_a_zeroed_part_is_held(self):
        for start, size in ((-64, 64), (-600, 600), (-3000, 512), (len(WIPED) // 2, 512), (0, 26), (40, 300)):
            with self.subTest(start=start):
                start %= len(WIPED)
                self.assertHeld(WIPED[:start] + bytes(size) + WIPED[start + size:])

    def test_an_empty_disk_sector_inside_a_large_object_is_held(self):
        """A power cut leaves those. Such an object still has its end mark, and real saves have no long run of zeros."""
        def large(middle):
            save = Save()
            save.name("None")
            save.add("InstancedFoliageActor", "Foliage#1", props=[("Count", 7)])
            save.properties = save.properties[:-12] + b"\x07" * 2000 + middle + b"\x07" * 2000 + save.properties[-12:]
            save.add("InstancedFoliageActor", "Foliage#2")
            return save.bytes(2002.0)
        write(self.world, "TheIsland.ark", world(bodies=0, tames=0, walls=0, items=0))
        world_saves.take(self.world, "manual")
        self.assertHeld(large(bytes(512)))
        self.assertGood(large(bytes(200)))

    def test_bytes_after_the_end_or_between_the_parts_are_held(self):
        self.assertHeld(WIPED + b"\xff" * 64)
        names_at, properties_at = struct.unpack_from("<ii", WIPED, 10)
        self.assertHeld(WIPED[:properties_at] + bytes(32) + WIPED[properties_at:])
        self.assertHeld(WIPED[:names_at] + b"\xff" * 4 + WIPED[names_at:])

    def test_a_world_ark_made_new_is_held(self):
        self.assertHeld(world(10, bodies=0, tames=0, walls=0, items=0, clock=30.0))
        self.assertHeld(world(10, number=500_000, clock=30.0))
        self.assertHeld(world(10, number=500_000, clock=99_999.0))   # and it ran longer than the old one since

    def test_a_young_world_with_nothing_of_a_player_goes_by_its_clock(self):
        bare = {"bodies": 0, "tames": 0, "walls": 0, "items": 0}
        write(self.world, "TheIsland.ark", world(**bare))
        world_saves.take(self.world, "manual")
        self.assertHeld(world(10, clock=1914.0, **bare))
        self.assertGood(world(10, clock=1916.0, **bare))

    def test_an_older_clock_is_held(self):
        self.assertHeld(world(10, clock=1914.0))
        self.assertHeld(world(10, clock=float("nan")))
        self.assertGood(world(10, clock=1915.0))

    def test_every_group_counts_by_itself(self):
        for change in ({"walls": 10}, {"walls": 17}, {"walls": 0}, {"tames": 0}, {"tames": 1}, {"bodies": 0, "items": 0},
                       {"items": 8}, {"walls": 0, "tames": 60}, {"tames": 0, "walls": 60}, {"walls": 10, "bodies": 9}):
            with self.subTest(change):
                self.assertHeld(world(10, clock=2002.0, **change))

    def test_a_base_taken_down_while_the_world_runs_is_a_good_save(self):
        """26 Dec, 02:45: a wipe, and 160 of 550 pieces taken down within five minutes: held for ten minutes, though a
        world only breaks when ARK loads it. Everything else is still asked for."""
        written = self.good.files[[name for name, *_ in self.good.files].index("TheIsland.ark")][3] / 1e9

        def held(since, **change):
            write(self.world, "TheIsland.ark", world(10, **{"clock": 2002.0, **change}))
            made, created = world_saves.take(self.world, "automatic", since=since)
            self.assertTrue(created)
            shutil.rmtree(made.path)
            return made.held
        for walls in (14, 10, 0):
            self.assertFalse(held(written - 60, walls=walls), "both written in this run")
            self.assertTrue(held(written + 60, walls=walls), "the good one is from before the world was loaded")
            self.assertTrue(held(None, walls=walls))
        for change in ({"tames": 0}, {"tames": 1}, {"bodies": 0, "items": 0}, {"items": 8}, {"clock": 1914.0}):
            self.assertTrue(held(written - 60, walls=10, **change), change)

    def test_with_no_player_and_no_tame_structures_still_count(self):
        written = self.good.files[[name for name, *_ in self.good.files].index("TheIsland.ark")][3] / 1e9
        write(self.world, "TheIsland.ark", world(bodies=0, tames=0, items=0, walls=20))
        world_saves.take(self.world, "manual")
        write(self.world, "TheIsland.ark", world(10, bodies=0, tames=0, items=0, walls=10, clock=2002.0))
        self.assertTrue(world_saves.take(self.world, "automatic", since=written - 60)[0].held)

    def test_a_good_copy_that_cant_be_read_proves_nothing(self):
        broken = GOOD[:-40] + bytes(40)
        write(self.world, "TheIsland.ark", broken)
        world_saves.take(self.world, "manual")
        self.assertHeld(WIPED)

    def test_a_read_that_takes_too_long_or_fails_is_held(self):
        with patch.object(creature_count.time, "monotonic", side_effect=[n * 60.0 for n in range(500)]), \
                patch.object(creature_count, "REST_EVERY", 8):
            self.assertHeld(WIPED)
        for error in (MemoryError(), creature_count.Unreadable("x")):
            with patch.object(creature_count, "count_bytes", side_effect=error):
                self.assertHeld(WIPED + bytes(4) * (len(str(error)) + 1))

    def test_the_other_rules_still_count_after_a_wipe(self):
        for name in ("76561198000000001.arkprofile", "1234.arktribe"):
            (self.world.directory / name).unlink()
        self.assertEqual(self.codes(WIPED), (world_saves.PLAYERS_GONE, True))
        write(self.world, "76561198000000001.arkprofile", PROFILE)
        write(self.world, "1234.arktribe", TRIBE)
        write(self.world, "TheIsland.ark", WIPED, mtime=self.good.files[0][3] - 10**12)
        self.assertEqual(world_saves.check_live(self.world)[0], world_saves.WENT_BACK)

    def test_files_of_a_normal_size_are_not_read(self):
        with patch.object(creature_count, "kept", side_effect=AssertionError("read for nothing")):
            self.assertEqual(self.codes(world(390, clock=1.0)), ("", False))

    def held_by_an_older_connect(self, data):
        write(self.world, "TheIsland.ark", data)
        with patch.object(world_saves, "only_creatures_gone", lambda *_: False, create=True):
            copy, _ = world_saves.take(self.world, "automatic")
        self.assertTrue(copy.held)
        return copy

    def test_a_copy_an_older_connect_held_is_shared_again(self):
        for reason in ("automatic", "pre-stop", "manual"):
            with self.subTest(reason):
                old = self.held_by_an_older_connect(WIPED)
                copy, created = world_saves.take(self.world, reason)
                self.assertEqual((copy.seq, created, copy.held), (old.seq, False, False))
                self.assertFalse(self.snapshots()[-1].held)
                write(self.world, "TheIsland.ark", GOOD)
                world_saves.take(self.world, "manual")

    def test_a_damaged_copy_stays_held(self):
        self.held_by_an_older_connect(WIPED[:-13])
        self.assertTrue(world_saves.take(self.world, "automatic")[0].held)

    def test_the_damaged_save_kept_before_going_back_stays_held(self):
        write(self.world, "TheIsland.ark", WIPED)
        kept, _ = world_saves.take(self.world, "pre-restore", held=True)
        self.assertTrue(kept.held)
        self.assertTrue(world_saves.take(self.world, "automatic")[0].held)


del Base   # its own tests run where it lives
