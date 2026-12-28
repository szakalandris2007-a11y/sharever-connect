"""Rotating restore points (Part B): automatic copies keep the newest KEEP_AUTOMATIC, the newest of each of the last
KEEP_HOURLY_HOURS UTC hours and, with pre-stop ones, the newest of each of the last KEEP_DAILY_DAYS UTC days. Held
copies never count, the newest good copy always stays and the disk cap still wins. 28 Dec: fewer than before (12 newest,
10 others, held ones for good), as a world played for four days had 39."""

import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sharever_connect import world_saves
from sharever_connect.ark_worlds import World, own_world_directory

UTC = timezone.utc
NOW = datetime(2026, 12, 23, 18, 40, tzinfo=UTC)


def fake(seq, reason, created, size=1, held=False):
    return world_saves.Snapshot(seq, seq - 1 or None, created.isoformat().replace("+00:00", "Z"), reason,
                                "TheIsland", None, size, (), Path("x"), held=held)


def every_five_minutes(hours, reason="automatic", start_seq=1, size=1):
    """Timed saves every 5 minutes for ``hours`` hours up to NOW, oldest first."""
    count = hours * 12
    return [fake(start_seq + index, reason, NOW - timedelta(minutes=5 * (count - 1 - index)), size)
            for index in range(count)]


def hour_of(item):
    created = datetime.fromisoformat(item.created_at.replace("Z", "+00:00"))
    return created.replace(minute=0, second=0, microsecond=0)


class RotatingRestorePointTests(unittest.TestCase):
    def test_the_settings(self):
        self.assertEqual(world_saves.KEEP_AUTOMATIC, 6)
        self.assertEqual(world_saves.KEEP_OTHER, 3)
        self.assertEqual((world_saves.HELD_KEPT, world_saves.HELD_DAYS), (3, 2))
        self.assertEqual(world_saves.KEEP_HOURLY_HOURS, 24)
        self.assertEqual(world_saves.KEEP_DAILY_DAYS, 7)

    def test_two_days_of_five_minute_saves_keep_one_per_hour_for_a_day(self):
        items = every_five_minutes(48)
        kept = world_saves.keep(items, NOW)
        by_seq = {item.seq: item for item in items}
        self.assertTrue({item.seq for item in items[-6:]} <= kept, "the newest half hour")
        this_hour = NOW.replace(minute=0)
        for back in range(24):
            hour = this_hour - timedelta(hours=back)
            newest = max(item.seq for item in items if hour_of(item) == hour)
            self.assertIn(newest, kept, f"the newest of the hour {back} h back")
        # Older than a day: only the newest of each UTC day remains.
        old = [by_seq[seq] for seq in kept if hour_of(by_seq[seq]) < this_hour - timedelta(hours=23)]
        for item in old:
            self.assertTrue(self.daily(item, items), f"{item.created_at} is the newest of its day")
        self.assertLessEqual(len(kept), 6 + 24 + 3)

    @staticmethod
    def daily(item, items):
        day = datetime.fromisoformat(item.created_at.replace("Z", "+00:00")).date()
        return item.seq == max(other.seq for other in items
                               if datetime.fromisoformat(other.created_at.replace("Z", "+00:00")).date() == day)

    def test_an_hour_with_no_saves_keeps_nothing_extra_and_older_hours_still_count(self):
        items = [fake(1, "automatic", NOW - timedelta(hours=23, minutes=50)),   # this hour 23 h back
                 fake(2, "automatic", NOW - timedelta(hours=23, minutes=45)),   # same hour, newer: kept
                 fake(3, "automatic", NOW - timedelta(hours=10, minutes=1)),
                 fake(4, "automatic", NOW - timedelta(hours=10, minutes=5))]    # seq order wins, not time order
        items += [fake(seq, "automatic", NOW - timedelta(seconds=seq)) for seq in range(5, 17)]   # 12 newest
        kept = world_saves.keep(items, NOW)
        self.assertIn(2, kept)
        self.assertNotIn(1, kept)
        self.assertIn(4, kept)
        self.assertNotIn(3, kept)

    def test_hour_buckets_are_utc_hours_and_stop_after_24(self):
        this_hour = NOW.replace(minute=0)                                         # 18:00 on Dec 23
        outside = fake(1, "automatic", this_hour - timedelta(hours=24, minutes=-59))   # 18:59 Dec 22: 24 h back
        inside = fake(2, "automatic", this_hour - timedelta(hours=23, minutes=-1))     # 19:01 Dec 22: 23 h back
        day = fake(3, "automatic", this_hour - timedelta(hours=18, minutes=-30))       # 00:30 Dec 23
        late = fake(4, "automatic", datetime(2026, 12, 22, 23, 30, tzinfo=UTC))        # Dec 22's newest
        newer = [fake(seq, "automatic", NOW - timedelta(seconds=seq)) for seq in range(5, 17)]
        kept = world_saves.keep([outside, inside, day, late, *newer], NOW)
        self.assertIn(2, kept, "the oldest of the 24 hours (this one and the 23 before it)")
        self.assertIn(4, kept)
        self.assertNotIn(1, kept, "the hour 24 h back is no longer an hourly point, nor its day's newest")

    def test_a_future_time_is_no_restore_point(self):
        items = [fake(1, "automatic", NOW + timedelta(hours=2))]
        items += [fake(seq, "automatic", NOW - timedelta(seconds=seq)) for seq in range(2, 14)]
        self.assertNotIn(1, world_saves.keep(items, NOW))

    def test_autosaves_count_with_timed_saves_and_other_kinds_keep_their_rules(self):
        items = every_five_minutes(30, "autosave")
        last = items[-1].seq
        items.append(fake(last + 1, "pre-stop", NOW - timedelta(days=3)))
        items.append(fake(last + 2, "manual", NOW - timedelta(days=40)))
        kept = world_saves.keep(items, NOW)
        self.assertIn(last + 1, kept)
        self.assertIn(last + 2, kept, "the newest of its kind")
        self.assertGreaterEqual(len([seq for seq in kept if seq <= last]), 24)


class FewerSavesTests(unittest.TestCase):
    """A real world on 28 Dec 2026: 39 saves after four days of play, too many to look through."""

    HIS = ((4, 24, "20:26:45", "manual"), (13, 24, "20:58:06", "held"), (14, 24, "21:02:40", "held"),
           (46, 24, "23:10:47", "pre-stop"), (48, 24, "23:42:31", "pre-stop"), (49, 24, "23:57:56", "automatic"),
           (69, 25, "01:15:15", "pre-stop"), (74, 25, "15:11:17", "handoff"), (80, 25, "16:25:27", "pre-stop"),
           (81, 25, "20:10:16", "manual"), (138, 25, "23:57:09", "automatic"), (158, 26, "01:09:09", "manual"),
           (167, 26, "01:40:04", "manual"), (168, 26, "01:45:12", "held"), (172, 26, "01:56:52", "pre-stop"),
           (204, 26, "17:15:16", "pre-stop"), (275, 26, "23:55:43", "automatic"), (278, 27, "00:07:28", "manual"),
           (288, 27, "00:43:21", "automatic"), (289, 27, "00:46:51", "pre-stop"), (440, 28, "00:15:29", "handoff"),
           (442, 28, "00:28:56", "manual"), (450, 28, "00:59:41", "automatic"), (465, 28, "01:56:04", "automatic"),
           (480, 28, "02:57:34", "automatic"), (496, 28, "03:59:06", "automatic"), (508, 28, "04:45:16", "automatic"),
           (509, 28, "04:50:25", "automatic"), (510, 28, "04:51:38", "autosave"), (511, 28, "04:55:32", "automatic"),
           (512, 28, "05:00:39", "automatic"), (513, 28, "05:05:47", "automatic"), (514, 28, "05:06:37", "autosave"),
           (515, 28, "05:10:54", "automatic"), (516, 28, "05:16:02", "automatic"), (517, 28, "05:21:11", "automatic"),
           (518, 28, "05:21:36", "autosave"), (519, 28, "05:26:18", "automatic"), (520, 28, "05:30:26", "pre-stop"))

    def his(self):
        return [fake(seq, "automatic" if why == "held" else why,
                     datetime.fromisoformat(f"2026-12-{day}T{at}+00:00"), held=why == "held")
                for seq, day, at, why in self.HIS]

    def test_his_39_become_23_with_all_his_own_and_a_point_for_every_day(self):
        items = self.his()
        kept = world_saves.keep(items, datetime(2026, 12, 28, 11, tzinfo=UTC))
        self.assertEqual((len(items), len(kept)), (39, 23))
        self.assertTrue({item.seq for item in items if item.reason == "manual"} <= kept, "every save of his own")
        self.assertTrue({49, 138, 275, 289, 520} <= kept, "a point for every UTC day")
        self.assertTrue({450, 465, 480, 496, 511, 519} <= kept, "and for every hour played today")
        self.assertFalse({13, 14, 168} & kept, "damaged ones over two days old")
        self.assertFalse({513, 517} & kept, "ARK's own autosave came seconds after them")

    def test_a_save_and_stop_is_its_days_point_and_older_ones_go(self):
        items = [fake(1, "automatic", NOW - timedelta(days=3, hours=2)), fake(2, "pre-stop", NOW - timedelta(days=3))]
        items += [fake(3, "pre-stop", NOW - timedelta(days=2, hours=1)), fake(4, "pre-stop", NOW - timedelta(days=2))]
        items += [fake(seq, "automatic", NOW - timedelta(minutes=5 * (12 - seq))) for seq in range(5, 13)]
        items += [fake(seq, "pre-stop", NOW - timedelta(minutes=20 - seq)) for seq in range(13, 16)]
        kept = world_saves.keep(items, NOW)
        self.assertEqual({1, 2, 3, 4} & kept, {2, 4}, "one a day, the day's newest")

    def test_two_saves_seconds_apart_count_as_one_but_never_at_once(self):
        pair = [fake(1, "automatic", NOW - timedelta(minutes=5, seconds=25)), fake(2, "autosave", NOW - timedelta(minutes=5))]
        self.assertEqual(world_saves.keep(pair, NOW - timedelta(minutes=5)), {1, 2})
        self.assertEqual(world_saves.keep([*pair, fake(3, "automatic", NOW)], NOW), {2, 3})

    def test_a_damaged_one_waits_two_days_and_for_good_without_a_newer_good_one(self):
        good, held = fake(1, "automatic", NOW - timedelta(days=5)), fake(2, "automatic", NOW - timedelta(days=3), held=True)
        self.assertIn(2, world_saves.keep([good, held], NOW), "nothing newer: it may be all there is of that evening")
        newer = fake(3, "automatic", NOW)
        self.assertNotIn(2, world_saves.keep([good, held, newer], NOW))
        self.assertIn(2, world_saves.keep([good, held, newer], NOW - timedelta(days=1, minutes=1)), "under two days")


class HeldInterplayTests(unittest.TestCase):
    def test_held_copies_dont_take_an_hourly_point(self):
        this_hour = NOW.replace(minute=0)
        good = fake(1, "automatic", this_hour - timedelta(hours=5, minutes=-10))
        held = fake(2, "automatic", this_hour - timedelta(hours=5, minutes=-50), held=True)   # same hour, newer
        newer = [fake(seq, "automatic", NOW - timedelta(seconds=seq)) for seq in range(3, 15)]
        kept = world_saves.keep([good, held, *newer], NOW)
        self.assertIn(1, kept, "the good one is that hour's point")
        self.assertIn(2, kept, "held ones wait for their owner (HELD_KEPT)")

    def test_many_held_copies_never_push_out_good_hourly_points(self):
        good = every_five_minutes(24)
        start = good[-1].seq + 1
        held = [fake(start + index, "automatic", NOW - timedelta(seconds=index), held=True) for index in range(20)]
        kept = world_saves.keep(good + held, NOW)
        self.assertTrue({item.seq for item in good[-6:]} <= kept)
        hours = {hour_of(item) for item in good if item.seq in kept}
        self.assertEqual(len(hours), 24)
        self.assertEqual(len([item for item in held if item.seq in kept]), world_saves.HELD_KEPT)

    def test_the_newest_good_copy_stays_behind_newer_held_ones_even_over_the_cap(self):
        cap = world_saves.DISK_CAP_BYTES
        items = [fake(1, "automatic", NOW - timedelta(hours=30), cap),
                 fake(2, "automatic", NOW - timedelta(hours=3), cap),
                 fake(3, "automatic", NOW, 1, held=True)]
        kept = world_saves.keep(items, NOW)
        self.assertTrue({2, 3} <= kept)
        self.assertNotIn(1, kept)


class DiskCapTests(unittest.TestCase):
    def test_the_cap_still_wins_over_hourly_points(self):
        size = 400 * 1024**2   # 8 copies = 3.2 GB
        items = every_five_minutes(24, size=size)
        kept = world_saves.keep(items, NOW)
        total = sum(item.size_bytes for item in items if item.seq in kept)
        self.assertLessEqual(total, max(world_saves.MIN_CAP_BYTES, world_saves.CAP_SAVES * size))
        self.assertEqual(total, world_saves.disk_cap(items) // size * size)
        self.assertIn(items[-1].seq, kept, "never the newest")
        points = sorted(world_saves.keep(every_five_minutes(24), NOW))   # what stays when the saves are small
        self.assertEqual(sorted(kept), points[-len(kept):], "the oldest go first")

    def test_the_cap_is_unchanged(self):
        size = 4 * 1024**3
        self.assertEqual(world_saves.disk_cap([fake(1, "automatic", NOW, size)]), world_saves.DISK_CAP_BYTES)
        self.assertEqual(world_saves.disk_cap([fake(1, "automatic", NOW, 1)]), world_saves.MIN_CAP_BYTES)
        self.assertEqual(world_saves.disk_cap([fake(1, "automatic", NOW, 500 * 1024**2)]),
                         world_saves.CAP_SAVES * 500 * 1024**2)

    def test_small_saves_keep_every_restore_point(self):
        items = every_five_minutes(24, size=1024**2)
        kept = world_saves.keep(items, NOW)
        this_hour = NOW.replace(minute=0)
        hourly = {max(item.seq for item in items if hour_of(item) == hour)
                  for hour in (this_hour - timedelta(hours=back) for back in range(24))}
        self.assertEqual(len(hourly), 24)
        self.assertEqual(kept, hourly | {item.seq for item in items[-6:]} | {max(
            item.seq for item in items if hour_of(item).day == 22)}, "24 hourly points, the newest 6 and yesterday's last")


class ManualCopyTests(unittest.TestCase):
    """0.4.6 kept every Save now copy up to 20 GB; the first save after the update to 0.5.0 deleted 13 of 14."""

    def upgraded(self, size):
        """A world as 0.4.6 left it: 14 Save now copies over two months, 20 stops, a few automatic ones."""
        items, seq = [], 0
        for days in range(60, 4, -4):
            seq += 1
            items.append(fake(seq, "manual", NOW - timedelta(days=days), size))
        for days in range(40, 0, -2):
            seq += 1
            items.append(fake(seq, "pre-stop", NOW - timedelta(days=days), size))
        for hours in (30, 20, 5):
            seq += 1
            items.append(fake(seq, "automatic", NOW - timedelta(hours=hours), size))
        return items

    def test_every_save_now_copy_outlives_the_update(self):
        for size in (1024**2, 400 * 1024**2):      # small, and far over the 8-copy limit of this world
            with self.subTest(size=size):
                items = self.upgraded(size)
                manual = {item.seq for item in items if item.reason == "manual"}
                kept = world_saves.keep(items, NOW)
                self.assertTrue(manual <= kept)
                self.assertIn(items[-1].seq, kept)
                rest = sum(item.size_bytes for item in items if item.seq in kept - manual)
                self.assertLessEqual(rest, world_saves.disk_cap(items), "the limit still holds for the others")
                self.assertGreaterEqual(len(kept - manual), 5, "and Save now copies don't push those out")

    def test_the_first_save_after_the_update_deletes_none_on_disk(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        world = World("d" * 32, "TheIsland", "The Island", str(root / "install"))
        own_world_directory(world, allow_create=True)
        manual = set()
        for index in range(14):
            (world.directory / "TheIsland.ark").write_bytes(b"m" * (100 + index))
            snapshot, _ = world_saves.take(world, "manual", now=NOW - timedelta(days=30 - index), thin=False)
            manual.add(snapshot.seq)
        (world.directory / "TheIsland.ark").write_bytes(b"m" * 200)
        newest, _ = world_saves.take(world, "automatic", now=NOW)
        left = {item.seq for item in world_saves.snapshots(world)}
        self.assertEqual(left, manual | {newest.seq})

    def test_the_update_takes_no_save_and_stop_copy_either_and_the_new_rule_is_for_new_ones(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        world = World("d" * 32, "TheIsland", "The Island", str(root / "install"))
        own_world_directory(world, allow_create=True)

        def stop(index, thin, days):
            (world.directory / "TheIsland.ark").write_bytes(b"m" * (100 + index))
            return world_saves.take(world, "pre-stop", now=NOW - timedelta(days=days), thin=thin)[0].seq

        old = {stop(index, False, 90 - index) for index in range(25)}      # as 0.4.6 left them
        with self.assertNoLogs("sharever_connect.world_saves"):
            new = [stop(25, True, 40)]                                     # the first Save and stop of 0.5.0
        self.assertEqual({item.seq for item in world_saves.snapshots(world)}, old | set(new))
        with self.assertLogs("sharever_connect.world_saves", "INFO") as logged:
            new += [stop(26 + index, True, 39 - index) for index in range(14)]
        left = {item.seq for item in world_saves.snapshots(world)}
        self.assertTrue(old <= left)
        self.assertEqual(left - old, set(new[-world_saves.KEEP_OTHER:]))
        self.assertEqual(len(logged.output), 15 - world_saves.KEEP_OTHER, "every copy removed leaves a line")
        self.assertIn("Save copy removed: pre-stop from ", logged.output[0])
        self.assertNotIn("Island", " ".join(logged.output))

    def test_old_big_copies_are_not_under_the_new_smaller_limit(self):
        size = 1024**3                                  # 8 copies = 8 GB; 15 GB are here from before
        items = [fake(seq, "pre-stop", NOW - timedelta(days=60 - seq), size) for seq in range(1, 16)]
        items.append(fake(16, "automatic", NOW, size))
        self.assertEqual(world_saves.keep(items, NOW, before=15), set(range(1, 17)))
        self.assertLess(len(world_saves.keep(items, NOW)), 16)

    def test_only_the_20_gb_limit_drops_them_oldest_first(self):
        size = 3 * 1024**3
        items = [fake(seq, "manual", NOW - timedelta(days=20 - seq), size) for seq in range(1, 10)]
        self.assertEqual(world_saves.keep(items, NOW), {4, 5, 6, 7, 8, 9})
        alone = [fake(1, "manual", NOW, 50 * 1024**3)]
        self.assertEqual(world_saves.keep(alone, NOW), {1}, "the only copy stays, whatever its size")


class TidyTests(unittest.TestCase):
    def test_clean_up_keeps_its_meaning(self):
        items = every_five_minutes(24)
        last = items[-1].seq
        items += [fake(last + 1, "pre-stop", NOW - timedelta(hours=2)), fake(last + 2, "manual", NOW - timedelta(hours=1))]
        kept = world_saves.keep(items, NOW, tidy=True)
        automatic = [item.seq for item in items if item.reason == "automatic"]
        self.assertEqual(kept, {*automatic[-world_saves.TIDY_AUTOMATIC:], last + 1, last + 2})


class OnDiskTests(unittest.TestCase):
    def test_prune_on_disk_follows_the_hourly_points(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        world = World("d" * 32, "TheIsland", "The Island", str(root / "install"))
        own_world_directory(world, allow_create=True)
        (world.directory / "76561198000000001.arkprofile").write_bytes(b"p" * 10)
        made = []
        for index in range(30):   # one save every 20 minutes for 10 hours
            (world.directory / "TheIsland.ark").write_bytes(b"m" * (100 + index))
            snapshot, _ = world_saves.take(world, "automatic", now=NOW - timedelta(minutes=20 * (29 - index)),
                                           thin=False)
            made.append(snapshot)
        world_saves.prune(world, NOW)
        left = {item.seq for item in world_saves.snapshots(world)}
        self.assertTrue({item.seq for item in made[-6:]} <= left)
        for item in made:
            newest_of_hour = item.seq == max(other.seq for other in made if hour_of(other) == hour_of(item))
            if newest_of_hour:
                self.assertIn(item.seq, left)


if __name__ == "__main__":
    unittest.main()
