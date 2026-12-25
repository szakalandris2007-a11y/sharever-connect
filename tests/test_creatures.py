import unittest
from dataclasses import replace

from sharever_connect.creature_count import Kind, Living
from sharever_connect.creature_rules import COMMON, DEALS, OFF, UNTAMEABLE, Rules, read, write
from sharever_connect.creatures import (NEVER, NONE, ON, OTHER_MAPS, SOME, STOPPED, THERE, UNSURE, Creature, Variety,
                                        choices, comes_with, common, damage, matches, on_its_own, readable, set_common, set_damage,
                                        set_tamed, shares_tag, shown, species, state, summary, switch, tamed)

PF, AE = "839162288", "893735676"
REX = Creature("Rex_Character_BP_C", "Rex", "Rex", zones=True)
ALPHA = Creature("MegaRex_Character_BP_C", "Alpha T-Rex", "MegaRex", tameable=False, parent=REX.cls, zones=True)
AE_REX = Creature("Rex_Character_BP_AE_C", "Rex", "Rex", AE, parent=REX.cls, stands_in=((REX.cls, 0.88),))
TOXIC = Creature("Toxic_Rex_C", "Toxic Rex", "ToxicRex", PF, parent=REX.cls, stands_in=((REX.cls, 0.1),))
PRIME = Creature("Prime_Rex_C", "Prime Rex", "PrimeRex", AE, stands_in=((REX.cls, 0.05),))
DODO = Creature("Dodo_Character_BP_C", "Dodo", "Dodo", zones=True)
GUARD = Creature("Boss_Rex_C", "Rex of the Arena", "RexBoss", PF, boss=True, parent=REX.cls, lives=NEVER)
LIVING = Living({"Rex_Character_BP_C": Kind(3, 2), "Toxic_Rex_C": Kind(7), "Mega_Dragolf_Character_BP_C": Kind(4)})


def classes(kinds):
    return tuple(item for kind in kinds for item in kind.classes)


def kind(*items):
    return Variety(items)


class SpeciesTests(unittest.TestCase):
    def setUp(self):
        self.found = species((TOXIC, REX, DODO, PRIME, AE_REX, ALPHA, GUARD), LIVING)
        self.rex = next(item for item in self.found if item.title == "Rex")

    def test_a_species_holds_its_plain_and_modded_kinds(self):
        self.assertEqual([item.title for item in self.found], ["Dodo", "Mega Dragolf", "Rex"])
        self.assertEqual(classes(self.rex.own), (ALPHA, REX, AE_REX))         # Eternal's plain copy is a plain Rex
        self.assertEqual(classes(self.rex.mods), (PRIME, GUARD, TOXIC))

    def test_only_wild_ones_count(self):
        self.assertEqual((self.rex.wild_mods, self.rex.wild), (7, 10))

    def test_a_class_no_file_describes_still_shows(self):
        dragolf = self.found[1]
        self.assertEqual((dragolf.wild, dragolf.own, dragolf.mods[0].classes[0].cls),
                         (4, (), "Mega_Dragolf_Character_BP_C"))
        self.assertEqual(readable("BabyTuso_C"), "Baby Tuso")
        self.assertEqual(readable("_C"), "_C")

    def test_no_save_yet(self):
        self.assertEqual([item.wild for item in species((REX, DODO))], [0, 0])
        self.assertEqual(species(()), [])

    def test_two_classes_of_one_name_are_one_species(self):
        found = species((Creature("Coel_C", "Coelacanth", "Coel", zones=True),
                         Creature("Coel_Ocean_C", "Coelacanth", "CoelOcean", zones=True)))
        self.assertEqual([(item.title, len(item.kinds), len(classes(item.kinds))) for item in found],
                         [("Coelacanth", 1, 2)], "and one kind: one row, one switch")

    def test_where_a_mods_creature_belongs(self):
        bear = Creature("Direbear_C", "Dire Bear", "Direbear")
        raptor = Creature("Raptor_C", "Raptor", "Raptor")
        wolf = Creature("Direwolf_C", "Direwolf", "Direwolf")
        cases = {
            "by its name, over what it is built on": (Creature("A_C", "Eternal Dire Bear", "A", AE, parent="Raptor_C"),
                                                      "Dire Bear"),
            "never only by the place it takes": (
                Creature("B_C", "Fenrir", "B", PF, parent="Raptor_C",
                         stands_in=(("Raptor_C", 0.01), ("Direwolf_C", 0.2))), "Fenrir"),
            "never only by what it is built on": (Creature("D_C", "Indominus", "D", PF, parent="Raptor_C"), "Indominus"),
            "with a word after its name": (Creature("F_C", "Alpha Raptor Minion", "F", PF), "Raptor"),
            "with a bracket after its name": (Creature("G_C", "Alpha Raptor (Hard Mode)", "G", PF), "Raptor"),
            "with a number after its name": (Creature("H_C", "Omni Raptor Lvl 2", "H", PF), "Raptor"),
            "written as one word": (Creature("I_C", "Ancient Direbear", "I", PF), "Dire Bear"),
            "not by a part of a word": (Creature("J_C", "Megaraptor", "J", PF, parent="Raptor_C"), "Megaraptor"),
            "on its own": (Creature("E_C", "Dragolf", "Dragolf", PF, parent="Gone_C"), "Dragolf"),
        }
        for why, (item, title) in cases.items():
            with self.subTest(why):
                found = [each for each in species((bear, raptor, wolf, item)) if item in classes(each.mods)]
                self.assertEqual([each.title for each in found], [title])

    def titles(self, *creatures):
        return {item.title: sorted(each.name for each in classes(item.kinds)) for item in species(creatures)}

    def test_all_ways_to_write_a_name_are_one_species(self):
        found = species((Creature("Mosa_C", "Mosasaurus", "Mosa"), Creature("Mosa_Cave_C", "Mosasaur", "MosaCave"),
                         Creature("Allo_C", "Allosaurus", "Allo"),
                         Creature("AlloX_C", "X-Allosaurus", "AlloX", parent="Allo_C"),
                         Creature("Rhino_C", "Woolly Rhino", "Rhino"),
                         Creature("R_C", "Dark Woolly Rhinoceros", "R", PF),
                         Creature("Yuty_C", "Yutyrannus", "Yuty"), Creature("Y_C", "Dark Yuty", "Y", PF)))
        self.assertEqual([(item.key, len(classes(item.own)), len(item.mods)) for item in found],
                         [("allosaur", 2, 0), ("mosasaur", 2, 0), ("woollyrhino", 1, 1), ("yutyrannus", 1, 1)])

    def test_a_short_name_players_use(self):
        ankylo, owl = Creature("Ankylo_C", "Ankylosaurus", "Ankylo"), Creature("Owl_C", "Snow Owl", "Owl")
        self.assertEqual(self.titles(ankylo, owl, Creature("A_C", "Eternal Ankylo", "A", AE),
                                     Creature("B_C", "Fire Owl", "B", PF)),
                         {"Ankylosaurus": ["Ankylosaurus", "Eternal Ankylo"], "Snow Owl": ["Fire Owl", "Snow Owl"]})
        # Two species it could be short for: then it stands on its own.
        self.assertIn("Fire Owl", self.titles(owl, Creature("Owl2_C", "Barn Owl", "Owl2"),
                                              Creature("B_C", "Fire Owl", "B", PF)))

    def test_giga_is_the_giganotosaurus(self):
        giga, ape = Creature("Gigant_C", "Giganotosaurus", "Gigant"), Creature("BigFoot_C", "Gigantopithecus", "Bigfoot")
        self.assertEqual(self.titles(giga, ape, Creature("A_C", "Bionic Giga (Boss Version)", "A", PF)),
                         {"Giganotosaurus": ["Bionic Giga (Boss Version)", "Giganotosaurus"],
                          "Gigantopithecus": ["Gigantopithecus"]})

    def test_a_missing_tag_makes_no_family(self):
        flyer = Creature("Flyer_C", "Dino Flyer")
        self.assertEqual(sorted(self.titles(flyer, Creature("Ptera_C", "Pteranodon", parent="Flyer_C"),
                                            Creature("Moth_C", "Lymantria", parent="Flyer_C"))),
                         ["Dino Flyer", "Lymantria", "Pteranodon"])

    def test_two_species_never_show_one_name(self):
        self.assertEqual(self.titles(REX, Creature("X_C", "Alpha Abyssal T-Rex", "Abyssal"),
                                     Creature("Y_C", "Rift Abyssal Rex", "Abyssal", parent="X_C")),
                         {"Rex": ["Alpha Abyssal T-Rex", "Rex", "Rift Abyssal Rex"]})

    def test_a_mods_own_species(self):
        owned = (Creature("S1_C", "Styracosaurus", "Styra", PF), Creature("S2_C", "Alpha Styracosaurus", "Styra2", PF))
        self.assertEqual(self.titles(DODO, *owned), {"Dodo": ["Dodo"],
                                                     "Styracosaurus": ["Alpha Styracosaurus", "Styracosaurus"]})
        # Without a plain one: together when the last word and the tag are the same.
        fire, ice = Creature("T1_C", "Loot Turtle", "Loot", PF), Creature("T2_C", "Gold Turtle", "Loot", PF)
        minion = Creature("T3_C", "Loot Dodo Minion", "Loot", PF)
        self.assertEqual(self.titles(DODO, fire, ice, minion),
                         {"Dodo": ["Dodo", "Loot Dodo Minion"], "Carbonemys": ["Gold Turtle", "Loot Turtle"]})
        self.assertEqual(self.titles(fire, Creature("T4_C", "Gold Turtle", "Other", PF)),
                         {"Carbonemys": ["Gold Turtle", "Loot Turtle"]})

    def test_a_family_is_called_what_most_of_its_names_say(self):
        reapers = [Creature(f"Reaper{who}_C", f"Reaper {who}", "Reaper", parent="N_C") for who in ("King", "Queen",
                                                                                                "Prince")]
        self.assertEqual(list(self.titles(*reapers, Creature("N_C", "Nameless Queen", "Reaper"))),
                         ["Reaper"])
        # A plain creature that spawns by itself keeps its name, whatever more of its family share.
        bears = [Creature(f"Bear{n}_C", name, "Direbear", parent="Bear_C") for n, name in enumerate((
            "Polar Bear", "Rubble Bear", "Grizzly Bear"))]
        for zones, title in ((True, "Dire Bear"), (False, "Dire Bear")):
            base = Creature("Bear_C", "Dire Bear", "Direbear", zones=zones)
            self.assertEqual(list(self.titles(base, *bears)), [title])
        self.assertEqual(list(self.titles(Creature("P1_C", "Fizz Panda Minion", "Fizz", PF),
                                          Creature("P2_C", "Eternal Fizz Panda", "Fizz", PF))), ["Fizz Panda"])

    def test_the_order_of_the_files_changes_nothing(self):
        kinds = [TOXIC, REX, DODO, PRIME, AE_REX, ALPHA, GUARD]
        self.assertEqual(species(kinds), species(kinds[::-1]))

    def test_a_variant_of_ark_with_another_name_and_tag_is_its_own_species(self):
        found = species((Creature("Shark_C", "Megalodon", "Mega"), Creature("Dolphin_C", "Ichthyosaurus", "Dolphin",
                                                                           parent="Shark_C")))
        self.assertEqual([item.title for item in found], ["Ichthyosaurus", "Megalodon"])

    def test_base_classes_without_a_name_are_left_out(self):
        self.assertEqual(species((Creature("Dino_Character_BP_C", ""),)), [])

    def test_the_two_switches(self):
        rules = Rules()
        self.assertEqual((state(self.rex.own, rules), state(self.rex.mods, rules)), (ON, ON))
        text = write("", switch(self.rex.own, rules, False))
        rules = read(text)
        self.assertEqual((state(self.rex.own, rules), state(self.rex.mods, rules)), (STOPPED, ON))
        self.assertEqual(summary(shown(self.rex, True), rules), "3 of 5 off", "the arena boss isn't there")
        self.assertEqual(write(text, switch(self.rex.kinds, rules, True)), "[/script/shootergame.shootergamemode]\n")

    def test_a_switch_changes_only_what_it_must(self):
        rules = Rules(off=frozenset({TOXIC.key}))
        self.assertEqual(state(self.rex.mods, rules), SOME)
        self.assertEqual(switch(self.rex.mods, rules, False), {(OFF, PRIME.cls): True})
        self.assertEqual(switch(self.rex.mods, rules, True), {(OFF, TOXIC.cls): False})

    def test_bosses_and_replaced_ones_stay(self):
        self.assertEqual(state((kind(GUARD),), Rules()), NONE)
        self.assertEqual(switch((kind(GUARD),), Rules(), False), {})
        rules = Rules(replaced={REX.key: "Dodo_Character_BP_C"})
        self.assertEqual(state((kind(REX),), rules), NONE)
        self.assertEqual(switch((kind(REX),), rules, False), {})
        self.assertIn("Replaced", summary(self.rex.kinds, rules))

    def test_a_boss_that_is_off_can_be_turned_on_again(self):
        rules = Rules(off=frozenset({GUARD.key}))
        self.assertEqual(state((kind(GUARD),), rules), STOPPED)
        self.assertEqual(switch((kind(GUARD),), rules, True), {(OFF, GUARD.cls): False})
        self.assertEqual(state((kind(GUARD),), Rules()), NONE)

    def test_a_name_ark_cant_take_gets_no_switch(self):
        odd = Creature("Dragón_Character_C", "Dragon", "Fire'Dragon", PF, zones=True)
        self.assertEqual((state((kind(odd),), Rules()), switch((kind(odd),), Rules(), False)), (NONE, {}))

    def test_two_mods_own_dragons_are_one_species_with_one_key(self):
        found = species((Creature("A_Dragon_C", "Dragon", "MegaDragon", PF),
                         Creature("B_Dragon_C", "Dragon", "FireDragon", AE),
                         Creature("C_Dragon_C", "Alpha Dragon", "FireDragon", AE)))
        self.assertEqual([(item.key, len(item.mods)) for item in found], [("dragon", 3)])

    def test_what_the_list_shows(self):
        rex, dodo = self.rex, self.found[0]
        self.assertTrue(matches(dodo, dodo.kinds, "", None))
        self.assertTrue(matches(rex, rex.kinds, "toxic r", None))
        self.assertFalse(matches(rex, rex.own, "toxic r", None), "only what it shows")
        self.assertFalse(matches(rex, rex.kinds, "toxic dodo", None))
        self.assertTrue(matches(rex, rex.kinds, "", AE))
        self.assertFalse(matches(dodo, dodo.kinds, "", AE))

    def test_a_weight_is_a_choice_about_what_a_spawn_list_names(self):
        rules = read(write("", {(COMMON, "Rex"): 5}))
        self.assertEqual(choices(rules), frozenset(), "only with the classes that go by the tag")
        self.assertEqual(choices(Rules(off=frozenset({"a"})), Rules(deals={"b": 2.0}, untameable=frozenset({"c"}))),
                         {"a", "b", "c"})
        self.assertEqual(choices(rules, tagged={"rex": {REX.key}, "dodo": {DODO.key}}), {REX.key})


class CommonTests(unittest.TestCase):
    """How common: only what a spawn list of the map names, and all that goes by one tag together."""
    BASE = Creature("Wyvern_C", "Wyvern", "Wyvern", lives=NEVER)
    FIRE = Creature("Fire_Wyvern_C", "Fire Wyvern", "Wyvern", parent=BASE.cls, zones=True, picked=True)
    ICE = Creature("Ice_Wyvern_C", "Ice Wyvern", "Wyvern", parent=BASE.cls, zones=True, picked=True)
    ALPHA = Creature("Mega_Fire_Wyvern_C", "Alpha Fire Wyvern", "Wyvern", parent=FIRE.cls)
    REX = replace(REX, picked=True)
    ELITE = Creature("MegaRex_C", "Alpha T-Rex", "Elite Rex", parent=REX.cls, turns_from=(REX.cls,))
    MODDED = Creature("Toxic_Rex_C", "Toxic Rex", "ToxicRex", PF, stands_in=((REX.cls, 0.1),))

    def setUp(self):
        self.all = species((self.BASE, self.FIRE, self.ICE, self.ALPHA, self.REX, self.ELITE, self.MODDED))
        self.kinds = {kind.name: kind for item in self.all for kind in item.kinds if kind.here}

    def names(self, kinds):
        return [kind.name for kind in kinds]

    def test_which_have_a_number_of_their_own(self):
        self.assertEqual({name: kind.tags for name, kind in self.kinds.items()}, {
            "Fire Wyvern": ("Wyvern",), "Ice Wyvern": ("Wyvern",), "Alpha Fire Wyvern": (), "Rex": ("Rex",),
            "Alpha T-Rex": (), "Toxic Rex": ()})
        self.assertEqual(kind(replace(self.REX, tag="")).tags, ())
        self.assertEqual(kind(replace(self.REX, tag="Räx")).tags, (), "ARK's lines can't hold it")
        self.assertEqual(kind(replace(self.REX, boss=True)).tags, ())

    def test_one_line_for_the_tag_and_away_again(self):
        fire, ice = self.kinds["Fire Wyvern"], self.kinds["Ice Wyvern"]
        text = write("", set_common(fire, 2.5))
        self.assertIn("DinoSpawnWeightMultipliers=(DinoNameTag=Wyvern,SpawnWeightMultiplier=2.5)", text)
        self.assertEqual([common(each, read(text)) for each in (fire, ice, self.kinds["Rex"])], [2.5, 2.5, 1])
        self.assertNotIn("Wyvern", write(text, set_common(ice, 1)))
        self.assertEqual(self.names(shares_tag(fire, self.all)), ["Ice Wyvern"])

    def test_what_the_others_come_with(self):
        self.assertEqual({name: self.names(comes_with(kind, self.all)) for name, kind in self.kinds.items()}, {
            "Fire Wyvern": [], "Ice Wyvern": [], "Alpha Fire Wyvern": [], "Rex": [], "Alpha T-Rex": ["Rex"],
            "Toxic Rex": ["Rex"]})

    def test_what_stays_while_a_kind_is_off(self):
        wyvern = next(item for item in self.all if item.title == "Wyvern")
        fire = self.kinds["Fire Wyvern"]
        self.assertEqual(self.names(on_its_own(fire, wyvern, Rules(frozenset({self.FIRE.key})))), ["Alpha Fire Wyvern"])
        self.assertEqual(on_its_own(fire, wyvern, Rules(frozenset({self.FIRE.key, self.ALPHA.key}))), [])

    def test_the_rows_words(self):
        fire, ice, rex = (self.kinds[name] for name in ("Fire Wyvern", "Ice Wyvern", "Rex"))
        self.assertEqual([summary((fire, ice), read(write("", set_common(fire, value)))) for value in (5, 0.1, 1)],
                         ["More common", "Rarer", "2 kinds"])
        self.assertEqual(summary((fire, rex), read(write("", set_common(fire, 5)))), "Mixed")
        self.assertEqual([summary(kinds, Rules()) for kinds in ((fire,), (fire, ice, rex))], ["", "3 kinds"])


class VarietyTests(unittest.TestCase):
    """One row per name and source (his 25 Dec picture: eight rows "Pteranodon / ARK", each with its own switch)."""

    def setUp(self):
        self.classes = [Creature("Ptero_C", "Pteranodon", "Ptera"),
                        Creature("Ptero_Rag_C", "Pteranodon", "Ptera", parent="Ptero_C"),
                        Creature("Ptero_Gen_C", "pteranodon ", "Ptera", parent="Ptero_C", lives=OTHER_MAPS),
                        Creature("Ptero_Race_C", "Pteranodon", "Ptera", parent="Ptero_C", lives=NEVER),
                        Creature("Ptero_Arena_C", "Pteranodon", "Ptera", boss=True, parent="Ptero_C", lives=NEVER),
                        Creature("Ptero_AE_C", "Pteranodon", "Ptera", AE, parent="Ptero_C"),
                        Creature("Robot_Ptero_C", "Robot Pteranodon", "R", AE, lives=OTHER_MAPS),
                        Creature("Odd_Ptero_C", "Odd Pteranodon", "O", AE, lives=UNSURE)]
        self.living = Living({"Ptero_C": Kind(5), "Ptero_Rag_C": Kind(7, 1), "Ptero_AE_C": Kind(2)})
        self.item, = species(self.classes, self.living)

    def test_one_row_for_a_name_and_its_source(self):
        self.assertEqual([(each.name, each.mod, each.boss, len(each.classes), each.wild) for each in self.item.kinds],
                         [("Pteranodon", "", False, 4, 12), ("Pteranodon", "", True, 1, 0),
                          ("Pteranodon", AE, False, 1, 2), ("Odd Pteranodon", AE, False, 1, 0),
                          ("Robot Pteranodon", AE, False, 1, 0)])
        self.assertEqual(self.item.wild, sum(kind.wild for kind in self.living.kinds.values()))

    def test_first_what_can_live_here_then_the_rest_and_never_a_boss_that_isnt_wild(self):
        def names(everything, chosen=frozenset()):
            return [(each.name, each.mod) for each in shown(self.item, everything, chosen)]
        here = [("Pteranodon", ""), ("Pteranodon", AE)]
        self.assertEqual(names(False), here)
        self.assertEqual(names(True), here + [("Odd Pteranodon", AE), ("Robot Pteranodon", AE)])
        self.assertEqual(names(False, frozenset({"robot_ptero_c"})), here + [("Robot Pteranodon", AE)], "chosen here")
        self.assertEqual(len(names(True, frozenset({"ptero_arena_c"}))), 5)

    def test_one_switch_turns_every_class_that_can_be_wild(self):
        plain = self.item.kinds[0]
        off = switch((plain,), Rules(), False)
        self.assertEqual(off, {(OFF, cls): True for cls in ("Ptero_C", "Ptero_Rag_C", "Ptero_Gen_C")})
        rules = read(write("", off))
        self.assertEqual((state((plain,), rules), summary(shown(self.item, False), rules)), (STOPPED, "1 of 2 off"))
        self.assertEqual(switch((plain,), rules, True), dict.fromkeys(off, False))

    def test_a_worlds_own_lines_for_some_of_the_classes(self):
        plain = self.item.kinds[0]
        self.assertEqual(state((plain,), Rules(off=frozenset({"ptero_c"}))), SOME)
        self.assertEqual(state((plain,), Rules(off=frozenset({"ptero_c", "ptero_rag_c"}))), STOPPED,
                         "what is left on lives on other maps only")
        self.assertEqual(state((plain,), Rules(off=frozenset({"ptero_race_c"}))), SOME)
        self.assertEqual(switch((plain,), Rules(off=frozenset({"ptero_race_c"})), True), {(OFF, "Ptero_Race_C"): False})

    def test_bosses(self):
        wild = Creature("Primal_C", "Primal Carno", mod=PF, boss=True)
        arena = Creature("Arena_C", "Arena Carno", mod=PF, boss=True, lives=UNSURE)
        found = species((wild, arena), Living({}))
        self.assertEqual([[each.name for each in shown(item, True)] for item in found if shown(item, True)],
                         [["Primal Carno"]])
        self.assertEqual(switch((kind(wild),), Rules(), False), {(OFF, "Primal_C"): True}, "a spawn list names it")
        alive = {each.name: each for item in species((wild, arena), Living({"Arena_C": Kind(3)})) for each in item.kinds}
        self.assertEqual((alive["Arena Carno"].lives, alive["Arena Carno"].here), (THERE, True), "it is there: shown")
        self.assertEqual(state((alive["Arena Carno"],), Rules()), NONE, "but nothing promises that a switch works")

    def test_what_lives_in_the_world_can_live_there(self):
        item, = species((Creature("A_C", "Alpha Indominus", mod=PF, lives=UNSURE),
                         Creature("B_C", "Indominus", mod=PF, lives=UNSURE)), Living({"A_C": Kind(4)}))
        self.assertEqual([each.name for each in shown(item, False)], ["Alpha Indominus"])

    def test_a_mods_copy_of_a_boss_isnt_arks_own(self):
        """ARK's Megapithecus is only a boss: the wild one comes from a mod."""
        item, = species((Creature("Gorilla_C", "Megapithecus", boss=True, lives=NEVER),
                         Creature("Wild_Gorilla_C", "Megapithecus", mod=PF, parent="Gorilla_C")))
        self.assertEqual([[each.mod for each in side] for side in (item.own, item.mods)], [[""], [PF]])

    def test_damage_and_taming_go_for_every_class_of_a_kind(self):
        plain = self.item.kinds[0]
        text = write("", set_damage(plain, Rules(), 2))
        rules = read(text)
        self.assertEqual((sorted(rules.deals), damage(plain, rules)), (["ptero_c", "ptero_gen_c", "ptero_rag_c"], 2.0))
        self.assertEqual(write(text, set_damage(plain, rules, 1)), "[/script/shootergame.shootergamemode]\n")
        off = set_tamed(plain, Rules(), False)
        self.assertEqual(sorted(off), [(UNTAMEABLE, cls) for cls in ("Ptero_C", "Ptero_Gen_C", "Ptero_Rag_C")])
        rules = read(write("", off))
        self.assertEqual((tamed(plain, rules), set_tamed(plain, rules, False)), (False, {}))
        self.assertEqual(set_tamed(plain, rules, True), dict.fromkeys(off, False))
        old = Rules(deals={"ptero_race_c": 3.0})          # a line from a file, for a class that is never wild
        self.assertEqual((damage(plain, old), set_damage(plain, old, 1)[DEALS, "Ptero_Race_C"]), (3.0, 1))


class OneAnimalOneRow(unittest.TestCase):
    """The same animal under two titles, as found in his mods."""

    def titles(self, *creatures):
        return {item.title: sorted({each.name for each in item.kinds}) for item in species(creatures)}

    def test_another_spelling_of_the_animal_it_stands_in_for(self):
        boa = Creature("Boa_C", "Titanoboa", "Boa", zones=True)
        self.assertEqual(self.titles(boa, Creature("A_C", "Alpha Titanboa", "A", PF, stands_in=(("Boa_C", 0.2),))),
                         {"Titanoboa": ["Alpha Titanboa", "Titanoboa"]})
        for why, other in (("nothing links them", Creature("A_C", "Alpha Titanbua", "A", PF)),
                           ("another animal", Creature("A_C", "Dragolf", "A", PF, parent="Boa_C"))):
            with self.subTest(why):
                self.assertEqual(len(self.titles(boa, other)), 2)
        crab, ovis = Creature("Crab_C", "Karkin", "C", zones=True), Creature("K_C", "Karkor", "K", PF, parent="Crab_C")
        self.assertEqual(len(self.titles(crab, ovis)), 2, "a short name is too easy to mistake")

    def test_a_mods_own_family_by_its_name_and_its_class(self):
        def raptor(what, mod=PF, cls="Microraptor"):
            return Creature(f"{what}{cls}_Character_BP_C", f"{what} Megaraptor", what, mod)
        self.assertEqual(list(self.titles(raptor("Ice"), raptor("Fire"), raptor("Dark"))), ["Megaraptor"])
        self.assertEqual(list(self.titles(raptor("Ice"), raptor("Fire", AE))), ["Megaraptor"], "of two mods too")
        self.assertEqual(len(self.titles(Creature("Nova_Character_BP_C", "Nova's Revenge", "A", PF),
                                         Creature("Pikkon_Character_BP_C", "Pikkon's Revenge", "B", PF))), 2,
                         "one word in the names alone says nothing")

    def test_one_animal_is_one_card(self):
        """25 Dec: "not Fire Wyvern but Wyvern, and its kinds under it". Names as they are in ARK and his mods."""
        def made(*names):
            return [Creature(f"C{n}_C", name, f"T{n}", PF if n % 2 else "", zones=True) for n, name in enumerate(names)]
        for names, titles in (
                (("Fire Wyvern", "Celestial Ice Wyvern", "Zombie Fire Wyvern", "Alpha Blood Crystal Wyvern",
                  "Resurrected Wyvern"), ["Wyvern"]),
                (("Rex", "Resurrected Rex", "Skeletal Rex", "Alpha T-Rex", "Malfunctioned Tek Rex"), ["Rex"]),
                (("Rex", "Alpha Indominus Rex", "Celestial Indominus Rex Emperor", "Apex Indominus Rex"),
                 ["Indominus Rex", "Rex"]),
                (("Stegosaurus", "Eternal Stego", "Skeletal Stego"), ["Stegosaurus"]),
                (("Rock Elemental", "Rubble Golem", "Ice Golem"), ["Golem"]),
                (("Reaper Queen", "Eternal Reaper King", "Nameless", "DodoReaper"), ["DodoReaper", "Reaper"]),
                (("Rex", "DodoRex", "Dodo", "Dodo Wyvern", "Fire Wyvern"),
                 ["Dodo", "DodoRex", "DodoWyvern", "Rex", "Wyvern"]),
                (("Rex", "Ancient Loot Boss", "Dodo", "Mastercraft Loot Boss"), ["Dodo", "Loot Boss", "Rex"]),
                (("Broodmother Lysrix (Gamma)",), ["Broodmother Lysrix"])):
            with self.subTest(names[0]):
                self.assertEqual(sorted(self.titles(*made(*names))), titles)

    def test_a_base_class_named_like_a_file(self):
        self.assertEqual(self.titles(Creature("D_C", "Dimorphodon", "D", zones=True),
                                     Creature("X_C", "Dimorphodon_Base_AE", "X", AE)),
                         {"Dimorphodon": ["Dimorphodon", "Dimorphodon_Base_AE"]})


if __name__ == "__main__":
    unittest.main()
