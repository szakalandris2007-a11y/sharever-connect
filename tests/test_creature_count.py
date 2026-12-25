import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import creature_count
from sharever_connect.creature_count import Kind, Unreadable, count, count_bytes
from tests.save_builder import Save


class CreatureCountTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "Ragnarok.ark"
        self.rests = []

    def read(self, save):
        self.path.write_bytes(save if isinstance(save, bytes) else save.bytes())
        return count(self.path, rest=self.rests.append)

    def test_wild_tamed_and_babies_per_class(self):
        save = Save()
        save.creature("Dodo_Character_BP_C", "Dodo#1")
        save.creature("Dodo_Character_BP_C", "Dodo#2", team=0)
        save.creature("Dodo_Character_BP_C", "Dodo#3", team=1_234_567_890, baby=False)
        save.creature("Dodo_Character_BP_C", "Dodo#4", team=50_000, baby=True)
        save.creature("Toxic_Rex_C", "Rex#1", team=5)
        living = self.read(save)
        self.assertEqual(living.kinds, {"Dodo_Character_BP_C": Kind(2, 2, 1), "Toxic_Rex_C": Kind(1, 0, 0)})
        self.assertEqual((living.total, living.wild), (5, 3))
        self.assertAlmostEqual(living.game_time, 1234.5)

    def test_players_structures_items_and_loose_components_dont_count(self):
        save = Save()
        save.creature("PlayerPawnTest_Male_C", "Player#1", team=1_000_000_000)
        save.add("StorageBox_Large_C", "Box#1")
        save.add("PrimalItem_Cryopod_C", "Pod#1", place=False)
        save.add("DinoCharacterStatusComponent_BP_C", "Status", "Gone#1", place=False)
        save.creature("Dodo_Character_BP_C", "Dodo#1")
        self.assertEqual(self.read(save).kinds, {"Dodo_Character_BP_C": Kind(1)})

    def test_one_creatures_team_is_never_taken_from_the_next_one(self):
        save = Save()
        save.creature("Dodo_Character_BP_C", "Dodo#1")
        save.creature("Dodo_Character_BP_C", "Dodo#2", team=60_000, baby=True)
        save.creature("Rex_Character_BP_C", "Rex#1")
        kinds = self.read(save).kinds
        self.assertEqual(kinds["Dodo_Character_BP_C"], Kind(1, 1, 1))
        self.assertEqual(kinds["Rex_Character_BP_C"], Kind(1))

    def test_the_same_name_with_another_number_is_another_creature(self):
        save = Save()
        save.add("Dodo_Character_BP_C", "Dodo#1")      # no status component of its own
        save.creature("Dodo_Character_BP_C", "Dodo#2")
        self.assertEqual(self.read(save).total, 1)

    def test_a_save_without_teams_or_babies_counts_as_wild(self):
        save = Save()
        save.creature("Dodo_Character_BP_C", "Dodo#1")
        self.assertNotIn("TargetingTeam", save.names)
        self.assertEqual(self.read(save).kinds["Dodo_Character_BP_C"], Kind(1))

    def test_names_that_arent_latin(self):
        save = Save()
        save.creature("Dodó_Ű_C", "Dodo#1")
        self.assertEqual(self.read(save).kinds, {"Dodó_Ű_C": Kind(1)})

    def test_an_empty_world(self):
        self.assertEqual(self.read(Save()).total, 0)

    def test_it_steps_aside_while_it_reads(self):
        save = Save()
        for number in range(creature_count.REST_EVERY):
            save.creature("Dodo_Character_BP_C", f"Dodo#{number}")
        self.read(save)
        self.assertEqual(self.rests, [creature_count.REST_FOR] * 3)    # twice over the objects, once over the count

    def test_every_shortened_save_says_unreadable_or_counts(self):
        save = Save()
        save.creature("Dodo_Character_BP_C", "Dodo#1", team=60_000, baby=True)
        save.creature("Rex_Character_BP_C", "Rex#1")
        whole = save.bytes()
        for size in range(len(whole)):
            try:
                living = count_bytes(whole[:size], rest=self.rests.append)
            except Unreadable:
                continue
            self.assertLessEqual(living.total, 2, size)

    def test_every_flipped_byte_says_unreadable_or_counts(self):
        save = Save()
        save.creature("Dodo_Character_BP_C", "Dodo#1", team=60_000, baby=True)
        whole = save.bytes()
        for place in range(len(whole)):
            for value in (0x00, 0x7F, 0xFF):
                changed = whole[:place] + bytes((value,)) + whole[place + 1:]
                try:
                    count_bytes(changed, rest=self.rests.append)
                except Unreadable:
                    pass

    def test_ark_can_replace_its_save_while_it_is_read(self):
        """ARK writes its save at any moment: reading must never keep it from renaming or deleting the file."""
        save = Save()
        save.creature("Dodo_Character_BP_C", "Dodo#1")
        self.path.write_bytes(save.bytes())
        with creature_count._open(self.path) as source:
            self.path.rename(self.path.with_suffix(".old"))
            self.path.write_bytes(b"new")
            self.path.unlink()
            self.assertEqual(count_bytes(source.read()).wild, 1)

    def test_a_read_asks_for_no_more_than_the_save(self):
        """Asking for the most a save may have made Python set 1 GB aside: 60-70 ms with the window standing still."""
        asked = []

        class Source(io.BytesIO):
            def read(self, size=-1):
                asked.append(size)
                return super().read(size)

            def fileno(self):
                return 3

        for grown in (0, 5, 3 << 20):   # a running world may write a longer one meanwhile
            asked.clear()
            data = bytes(1000) + bytes(grown)
            with patch.object(creature_count.os, "fstat", return_value=SimpleNamespace(st_size=1000)):
                self.assertEqual(creature_count._whole(Source(data)), data)
            self.assertLessEqual(max(asked), 1 << 20)

    def test_another_version_no_save_and_no_file(self):
        with self.assertRaisesRegex(Unreadable, "another version"):
            self.read(Save(version=12))
        with self.assertRaises(Unreadable):
            self.read(b"not a save")
        with self.assertRaises(Unreadable):
            self.read(b"")
        self.path.unlink()
        with self.assertRaisesRegex(Unreadable, "opened"):
            count(self.path)


if __name__ == "__main__":
    unittest.main()
