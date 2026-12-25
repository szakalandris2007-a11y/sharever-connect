import unittest

from sharever_connect.ark_studio_config import Ini, render
from sharever_connect.creature_rules import (COMMON, DEALS, OFF, SECTION, TAKES, TEXT_LIMIT, UNTAMEABLE, Rules, TooLong,
                                             read, write)
from sharever_connect.ini_safety import ini_problem

HEAD = f"[{SECTION}]\n"
REX, DODO = "Rex_Character_BP_C", "Dodo_Character_BP_C"


class ReadTests(unittest.TestCase):
    def test_every_kind_of_line(self):
        rules = read(HEAD + f'NPCReplacements=(FromClassName="{REX}",ToClassName="")\n'
                     f'NPCReplacements=( FromClassName = "{DODO}" , ToClassName = "Raptor_Character_BP_C" )\n'
                     "DinoSpawnWeightMultipliers=(DinoNameTag=Bronto,SpawnWeightMultiplier=2.5,"
                     "OverrideSpawnLimitPercentage=true,SpawnLimitPercentage=0.5)\n"
                     f'DinoClassDamageMultipliers=(ClassName="{REX}",Multiplier=0.5)\n'
                     f'DinoClassResistanceMultipliers=(Multiplier=3,ClassName={REX})\n'
                     f'PreventDinoTameClassNames="{DODO}"\nPreventDinoTameClassNames={REX}\n')
        rex, dodo = REX.casefold(), DODO.casefold()
        self.assertEqual(rules, Rules(frozenset({rex}), {dodo: "Raptor_Character_BP_C"}, {"bronto": 2.5}, {rex: 0.5},
                                      {rex: 3.0}, frozenset({rex, dodo})))

    def test_nothing_broken_and_other_sections(self):
        self.assertFalse(read(""))
        self.assertFalse(read(None))
        self.assertFalse(read(HEAD + 'NPCReplacements=(FromClassName="",ToClassName="")\nNPCReplacements=\n'
                              f'NPCReplacements=(FromClassName="{REX}")\nNPCReplacements=(FromClassName="{REX}",ToClassName=""\n'
                              "DinoSpawnWeightMultipliers=(DinoNameTag=Rex,SpawnWeightMultiplier=lots)\n"
                              "PreventDinoTameClassNames=\n;NPCReplacements=(FromClassName=\"A_C\",ToClassName=\"\")\n"
                              f'[Other]\nNPCReplacements=(FromClassName="{REX}",ToClassName="")\n'))

    def test_the_first_of_two_lines_counts(self):
        rules = read(HEAD + f'NPCReplacements=(FromClassName="{REX}",ToClassName="")\n'
                     f'NPCReplacements=(FromClassName="{REX.lower()}",ToClassName="{DODO}")\n'
                     f'DinoClassDamageMultipliers=(ClassName="{REX}",Multiplier=2)\n'
                     f'DinoClassDamageMultipliers=(ClassName="{REX}",Multiplier=3)\n')
        self.assertEqual((rules.off, rules.replaced, rules.deals), ({REX.casefold()}, {}, {REX.casefold(): 2.0}))


class WriteTests(unittest.TestCase):
    def test_into_an_empty_world(self):
        text = write("", {(OFF, REX): True, (COMMON, "Dodo"): 3, (COMMON, "Dire Wolf"): 0.25, (DEALS, REX): 0.5,
                          (TAKES, REX): 2.0, (UNTAMEABLE, DODO): True})
        self.assertEqual(text, HEAD + f'NPCReplacements=(FromClassName="{REX}",ToClassName="")\n'
                         "DinoSpawnWeightMultipliers=(DinoNameTag=Dodo,SpawnWeightMultiplier=3)\n"
                         'DinoSpawnWeightMultipliers=(DinoNameTag="Dire Wolf",SpawnWeightMultiplier=0.25)\n'
                         f'DinoClassDamageMultipliers=(ClassName="{REX}",Multiplier=0.5)\n'
                         f'DinoClassResistanceMultipliers=(ClassName="{REX}",Multiplier=2)\n'
                         f'PreventDinoTameClassNames="{DODO}"\n')

    def test_taking_everything_back_leaves_the_other_lines_as_they_were(self):
        before = (f"; mine\r\n[ServerSettings]\r\nA=1\r\n\r\n[{SECTION}]\r\nbUseCorpseLocator=True  \r\n"
                  "OverridePlayerLevelEngramPoints=8\r\nOverridePlayerLevelEngramPoints=9\r\n\r\n[Mod]\r\nx = 1\r\n")
        changes = {(OFF, REX): True, (OFF, DODO): True, (COMMON, "Rex"): 2, (DEALS, REX): 4, (UNTAMEABLE, REX): True}
        text = write(before, changes)
        self.assertEqual(text.count("\r\n"), text.count("\n"))
        self.assertLess(text.index("PreventDinoTame"), text.index("[Mod]"))
        self.assertEqual(write(text, {key: False if key[0] in (OFF, UNTAMEABLE) else 1 for key in changes}), before)

    def test_a_change_stays_in_its_line_and_keeps_what_connect_doesnt_offer(self):
        before = (HEAD + "A=1\nDinoSpawnWeightMultipliers=( DinoNameTag=Salmon, SpawnWeightMultiplier=1.0 , "
                  "OverrideSpawnLimitPercentage=true,SpawnLimitPercentage=0.3 )\nB=2\n")
        after = write(before, {(COMMON, "salmon"): 0.5})
        self.assertEqual(after, before.replace("Multiplier=1.0 ,", "Multiplier=0.5 ,"))
        self.assertEqual(write(after, {(COMMON, "Salmon"): None}), before.replace("Multiplier=1.0 ,", "Multiplier=1 ,"))

    def test_two_lines_about_one_creature_become_one(self):
        before = (HEAD + f'DinoClassDamageMultipliers=(ClassName="{REX}",Multiplier=2)\nA=1\n'
                  f'DinoClassDamageMultipliers=(ClassName="{REX}",Multiplier=3)\n')
        self.assertEqual(write(before, {(DEALS, REX): 5}),
                         HEAD + f'DinoClassDamageMultipliers=(ClassName="{REX}",Multiplier=5)\nA=1\n')
        self.assertEqual(write(before, {(DEALS, REX): 1}), HEAD + "A=1\n")

    def test_a_replacement_by_another_creature_is_never_touched(self):
        before = HEAD + f'NPCReplacements=(FromClassName="{REX}",ToClassName="{DODO}")\n'
        for value in (True, False):
            self.assertEqual(write(before, {(OFF, REX): value}), before)

    def test_no_change_is_no_change(self):
        text = HEAD + f'NPCReplacements=(FromClassName="{REX}",ToClassName="")'     # no line end at the end
        self.assertEqual(write(text, {}), text)
        self.assertEqual(write(text, {(OFF, REX): True}), text)
        self.assertEqual(write(text, {(OFF, DODO): False}), text)

    def test_names_and_numbers_ark_cant_take(self):
        for key, name in ((OFF, 'A"),(B="'), (OFF, "A\nB=1"), (OFF, ""), (OFF, "Dodó_C"), (OFF, "A B"), (DEALS, "A)"),
                          (COMMON, "A,B"), (COMMON, " A"), (COMMON, "x" * 201)):
            with self.subTest(name=name), self.assertRaises(ValueError):
                write("", {(key, name): 2 if key != OFF else True})
        for value in (-1, 101, float("nan"), float("inf"), "2", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                write("", {(DEALS, REX): value})

    def test_more_than_a_world_can_keep(self):
        changes = {(OFF, f"Creature_{number:05}_{'x' * 60}_C"): True for number in range(2000)}
        with self.assertRaises(TooLong):
            write("", changes)

    def test_seven_hundred_kinds_at_once_and_back(self):
        changes = {(OFF, f"Creature_{number}_C"): True for number in range(700)}
        text = write(HEAD + "A=1\n", changes)
        self.assertEqual(len(read(text).off), 700)
        self.assertEqual(write(text, dict.fromkeys(changes, False)), HEAD + "A=1\n")
        self.assertLess(len(text), TEXT_LIMIT)

    def test_the_same_line_in_another_section_doesnt_draw_the_new_ones_there(self):
        same = f'NPCReplacements=(FromClassName="{REX}",ToClassName="")'
        for text in (same + "\n", f"[Mod]\n{same}\n", f"[Mod]\n{same}\n{HEAD}A=1\n"):
            with self.subTest(text=text):
                rules = read(write(text, {(OFF, REX): True, (OFF, DODO): True, (UNTAMEABLE, REX): True}))
                self.assertEqual((rules.off, rules.untameable),
                                 ({REX.casefold(), DODO.casefold()}, {REX.casefold()}))

    def test_the_host_takes_what_connect_writes(self):
        text = write("", {(OFF, REX): True, (OFF, DODO): True, (COMMON, "Dire Wolf"): 0.25, (DEALS, REX): 0.0001,
                          (TAKES, REX): 100, (UNTAMEABLE, DODO): True, (UNTAMEABLE, REX): True})
        self.assertIsNone(ini_problem(text, False))
        self.assertEqual(read(render("", text, {}, [])[1]), read(text))
        self.assertEqual(Ini(text).text(), text)

    def test_a_taming_line_typed_before_0_5_5_goes_with_the_new_ones(self):
        """Up to 0.5.4 PreventDinoTameClassNames was one text setting: it is one more line now, once."""
        text = write("", {(UNTAMEABLE, DODO): True, (UNTAMEABLE, "Argent_Character_BP_C"): True})
        for typed, count in ((REX, 3), (f'"{REX}"', 3), (DODO, 2), (f'"{DODO.lower()}"', 2), ("", 2)):
            with self.subTest(typed=typed):
                game = render("", text, {"PreventDinoTameClassNames": typed}, [])[1]
                self.assertEqual(game.count("PreventDinoTameClassNames="), count)
                self.assertTrue(game.startswith(text))
        both = render("", "", {"PreventDinoTameClassNames": f"{REX}, {DODO};{REX.lower()}, é"}, [])[1]
        self.assertEqual(both, HEAD + f'PreventDinoTameClassNames="{REX}"\nPreventDinoTameClassNames="{DODO}"\n')
        alone = render("", "", {"PreventDinoTameClassNames": f'"{REX}"'}, [])[1]
        self.assertEqual(alone, HEAD + f'PreventDinoTameClassNames="{REX}"\n')


if __name__ == "__main__":
    unittest.main()
