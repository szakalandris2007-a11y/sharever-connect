"""creature_files: small packages built here, laid out like ARK's own, and damaged ones."""

import json
import random
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sharever_connect import ark_worlds
from sharever_connect import creature_files as cf
from sharever_connect.creatures import LIVES, NEVER, OTHER_MAPS, UNSURE


HERE = "Ragnarok"
LEVEL = ark_worlds.MAPS[HERE][1]          # "Mods/Ragnarok/Ragnarok.umap": where the map's main level is


def text(value, wide=False):
    if wide:
        return struct.pack("<i", -len(value) - 1) + (value + "\0").encode("utf-16-le")
    return struct.pack("<i", len(value) + 1) + value.encode("latin-1") + b"\0"


def swaps(*lists):
    return ("GlobalNPCRandomSpawnClassWeights", "structs", [
        [("FromClass", "object", source), ("ToClasses", "objects", targets), ("Weights", "numbers", weights)]
        for source, targets, weights in lists])


class Builder:
    """One package with one class. parent and objects are "/Package/Path.Class_C". ``level``: a map's file instead,
    with the version numbers of a level before its header size, and world settings that hold the values."""

    def __init__(self, package, class_name, parent, values=(), version=405, uses=(), level=False):
        self.names, self.imports, self.places, self.version = [], [], {}, version
        self.name("None"), self.name(package)
        kind = self.object("/Script/Engine.BlueprintGeneratedClass", "Class")
        above = self.object(parent)
        data = self.values(values)
        for path in uses:
            self.object(path)
        custom = [b"\1" * 16 + struct.pack("<i", 1) + text(name) for name in ("One", "Another")] if level else []
        settings = self.object("/Script/ShooterGame.PrimalWorldSettings", "Class") if level else 0
        form = "<3i2iI" + ("qq" if version >= 405 else "ii")
        width = 76 if version >= 405 else 68
        records = [(kind, above, 0, *self.name(class_name), 9), (1, 0, 0, *self.name("Default__" + class_name), 25)]
        if level:
            records = [(kind, 0, 0, *self.name("Other"), 9), (settings, 0, 0, *self.name("PrimalWorldSettings"), 9)]
        names = b"".join(text(name) for name in self.names)
        start = 24 + sum(map(len, custom)) + 4 + 5 + 4 + 24 + 64
        imports_at = start + len(names)
        exports_at = imports_at + 28 * len(self.imports)
        self.header = exports_at + width * 2
        body = b"\0" * 20 + data
        exports = b""
        for record, size, offset in ((records[0], 20, 0), (records[1], len(data), 20)):
            exports += struct.pack(form, *record, size, self.header + offset).ljust(width, b"\0")
        head = struct.pack("<I5i", cf.MAGIC, -3, 864, version, 10, len(custom)) + b"".join(custom)
        head += struct.pack("<i", self.header) + text("None")
        head += struct.pack("<I6i", 0x80000000, len(self.names), start, 2, exports_at, len(self.imports), imports_at)
        self.data = head.ljust(start, b"\0") + names + b"".join(self.imports) + exports + body

    def name(self, value):
        if value not in self.names:
            self.names.append(value)
        return self.names.index(value), 0

    def add(self, class_package, kind, outer, name):
        self.imports.append(struct.pack("<2i2ii2i", *self.name(class_package), *self.name(kind), outer,
                                        *self.name(name)))
        return -len(self.imports)

    def object(self, path, kind=None):
        if path is None:
            return 0
        if path not in self.places:
            package, name = path.rsplit(".", 1)
            kind = kind or ("Class" if package.startswith("/Script/") else "BlueprintGeneratedClass")
            outer = self.add("/Script/CoreUObject", "Package", 0, package)
            self.places[path] = self.add("/Script/Engine", kind, outer, name)
        return self.places[path]

    def values(self, values):
        out = b""
        for name, kind, value in values:
            inner = b""
            if kind == "bool":
                kind, raw, size = "BoolProperty", bytes([value]), 0
            elif kind == "name":
                kind, raw = "NameProperty", struct.pack("<2i", *self.name(value))
            elif kind == "text":
                kind, raw = "StrProperty", value if isinstance(value, bytes) else text(value)
            elif kind == "object":
                kind, raw = "ObjectProperty", struct.pack("<i", self.object(value))
            elif kind == "objects":
                kind, inner = "ArrayProperty", struct.pack("<2i", *self.name("ObjectProperty"))
                raw = struct.pack(f"<{len(value) + 1}i", len(value), *(self.object(item) for item in value))
            elif kind == "numbers":
                kind, inner = "ArrayProperty", struct.pack("<2i", *self.name("FloatProperty"))
                raw = struct.pack(f"<i{len(value)}f", len(value), *value)
            elif kind == "texts":
                kind, inner = "ArrayProperty", struct.pack("<2i", *self.name("StrProperty"))
                raw = struct.pack("<i", len(value)) + b"".join(text(item) for item in value)
            elif kind == "structs":
                kind, inner = "ArrayProperty", struct.pack("<2i", *self.name("StructProperty"))
                raw = struct.pack("<i", len(value)) + b"".join(self.values(item) for item in value)
            elif kind == "vector":
                kind, inner, raw = "StructProperty", struct.pack("<2i", *self.name("Vector")), b"\1" * 12
            size = 0 if kind == "BoolProperty" else len(raw)
            out += struct.pack("<4i2i", *self.name(name), *self.name(kind), size, 0) + inner + raw
        return out + struct.pack("<2i", *self.name("None"))


DINO = "/Script/ShooterGame.PrimalDinoCharacter"
BASE = "/Game/PrimalEarth/CoreBlueprints/Dino_Character_BP.Dino_Character_BP_C"
REX = "/Game/PrimalEarth/Dinos/Rex/Rex_Character_BP.Rex_Character_BP_C"
MOD_REX = "/Game/Mods/BigMod/Dinos/Rex/Rex_Character_BP_Big.Rex_Character_BP_Big_C"


class WorldFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.install = Path(folder.name)
        self.content = self.install / "server/ShooterGame/Content"
        self.kept = cf.Kept(self.install / "kept")
        self.versions = {"0": "build 1", "123": "7", "456": "1"}
        self.put(BASE, DINO, [("RequiredTameAffinity", "vector", None)])
        self.put(REX, BASE, [("Size", "vector", None), ("DescriptiveName", "text", "Rex"),
                             ("DinoNameTag", "name", "Rex"), ("bIsBossDino", "bool", False)])
        self.put("/Game/PrimalEarth/Dinos/Rex/Rex_Boss.Rex_Boss_C", REX,
                 [("bIsBossDino", "bool", True), ("bCanBeTamed", "bool", False)])
        self.put("/Game/PrimalEarth/Items/Egg.Egg_C", "/Script/ShooterGame.PrimalItem",
                 [("DescriptiveName", "text", "Egg")])
        self.put("/Game/PrimalEarth/Spawners/Beach.Beach_C", "/Script/ShooterGame.NPCSpawnEntriesContainer",
                 [("NPCSpawnEntries", "structs", [[("AnEntryName", "text", "Rexes"), ("NPCsToSpawn", "objects", [REX])]])])
        self.put(MOD_REX, REX, [("DinoNameTag", "name", "BigRex")], mod="123", version=404)

    def level(self, file, uses, *values):
        """One .umap of a map."""
        path = self.content / file
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(Builder("/Game/" + file[:-5], "Level", None, values, uses=uses, level=True).data)
        return path

    def put(self, path, parent, values=(), mod="", version=405, uses=()):
        package, class_name = path.rsplit(".", 1)
        tail = package.split("/", 4)[4] if mod else package[len("/Game/"):]
        file = self.content / (f"Mods/{mod}/{tail}.uasset" if mod else f"{tail}.uasset")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(Builder(package, class_name, parent, values, version, uses).data)
        return file

    def read(self, *mods, **how):
        return cf.read(self.install, mods or ("123",), **{"known_versions": self.versions, **how})

    def by_name(self, result):
        return {item.cls: item for item in result}


class ReadingTests(WorldFiles):
    def test_creatures_with_what_their_parents_say(self):
        files = []
        self.assertEqual(self.read(progress=files.append), (
            cf.Creature("Rex_Boss_C", "Rex", "Rex", "", True, False, "Rex_Character_BP_C", False, (), NEVER),
            cf.Creature("Rex_Character_BP_C", "Rex", "Rex", "", False, True, "", True, (), picked=True),
            # across a mod, and in the older file layout; the base class without a name is left out
            cf.Creature("Rex_Character_BP_Big_C", "Rex", "BigRex", "123", False, True, "Rex_Character_BP_C", False, (),
                        UNSURE)))
        self.assertEqual(files[-1], 6)

    def test_the_parent_is_one_of_arks_own(self):
        bigger = "/Game/Mods/BigMod/Bigger.Bigger_C"
        self.put(bigger, MOD_REX, [("DescriptiveName", "text", "Bigger Rex")], mod="123")
        self.assertEqual(self.by_name(self.read())["Bigger_C"].parent, "Rex_Character_BP_C")

    def test_only_the_worlds_mods(self):
        self.assertEqual({item.mod for item in self.read("..", "0", "124", "x")}, {""})

    def data(self, name, mod, *values):
        self.put(f"/Game/Mods/{name}/Data.Data_C", "/Script/ShooterGame.PrimalGameData", values, mod=mod)

    def test_what_stands_in_for_what(self):
        self.data("BigMod", "123", swaps(
            (REX, [REX, MOD_REX, None], [1.0, 3.0, 5.0]), (None, [REX], []), (BASE, [REX, MOD_REX], [float("nan"), -1.0])))
        found = self.by_name(self.read())
        self.assertEqual(found["Rex_Character_BP_Big_C"].stands_in, (("Rex_Character_BP_C", 0.75),))
        self.assertEqual(found["Rex_Character_BP_C"].stands_in, (("Rex_Character_BP_C", 0.25),))
        self.assertFalse(found["Rex_Character_BP_Big_C"].zones)            # only by way of the Rex

    def test_the_first_mods_list_counts_and_arks_own_last(self):
        boss = "/Game/PrimalEarth/Dinos/Rex/Rex_Boss.Rex_Boss_C"
        self.data("BigMod", "123", swaps((REX, [MOD_REX], [1.0])))
        self.data("Other", "456", swaps((REX, [REX], [1.0]), (boss, [REX], [2.0])))
        self.put("/Game/PrimalEarth/Data.Data_C", "/Script/ShooterGame.PrimalGameData",
                 [swaps((REX, [boss], [1.0]), (boss, [boss], [1.0]))])
        for order, big, rex, bosses in ((("123", "456"), "Rex_Character_BP_C", ("Rex_Boss_C",), ()),
                                        (("456", "123"), "", ("Rex_Boss_C", "Rex_Character_BP_C"), ()),
                                        (("123",), "Rex_Character_BP_C", (), ("Rex_Boss_C",))):
            with self.subTest(order):
                found = self.by_name(self.read(*order))
                sources = {name: tuple(source for source, _ in item.stands_in) for name, item in found.items()}
                self.assertEqual(sources, {"Rex_Character_BP_Big_C": (big,) if big else (), "Rex_Character_BP_C": rex,
                                           "Rex_Boss_C": bosses})

    def test_a_mods_own_spawn_entries_by_reference_or_path(self):
        for entry in (("NPCsToSpawn", "objects", [None, MOD_REX]),
                      ("NPCsToSpawnStrings", "texts", ["", "Blueprint'" + MOD_REX + "'"]),
                      ("NPCsToSpawnStrings", "texts", ["nonsense", MOD_REX[:-2]])):
            with self.subTest(entry):
                self.data("BigMod", "123", ("TheNPCSpawnEntriesContainerAdditions", "structs", [
                    [("AdditionalNPCSpawnEntries", "structs", [[("AnEntryName", "text", "Big"), entry]])]]))
                self.assertTrue(self.by_name(self.read())["Rex_Character_BP_Big_C"].zones)

    def test_a_name_is_one_line_of_plain_text(self):
        wide = text("R\xe9\tx \u202e\n big", wide=True)
        self.put("/Game/PrimalEarth/Dinos/Odd.Odd_C", BASE, [("DescriptiveName", "text", wide)])
        self.assertEqual(self.by_name(self.read())["Odd_C"].name, "R\xe9 x big")

    def test_a_ring_of_parents_ends(self):
        self.put("/Game/A.A_C", "/Game/B.B_C"), self.put("/Game/B.B_C", "/Game/A.A_C")
        self.assertEqual(len(self.read()), 3)

    def test_the_installed_versions_come_from_connects_own_receipts(self):
        (self.install / "studio").mkdir()
        (self.install / "studio/mod-123.json").write_text('{"version": "42"}', "utf-8")
        (self.install / "verified-build.json").write_text('{"buildId": "99"}', "utf-8")
        self.assertEqual(cf.versions(self.install, ["123", "456"]), {"0": "99", "123": "42", "456": ""})


class PlacesTests(WorldFiles):
    """Creature.lives: can it live on this map? All of it from the files."""
    BEACH = "/Game/PrimalEarth/Spawners/Beach.Beach_C"

    def setUp(self):
        super().setUp()
        self.zone = 0
        self.wyvern = self.dino("Wyvern")
        self.cave = self.list("Cave", self.wyvern)
        self.level(LEVEL, [])
        self.level(str(Path(LEVEL).parent / "Beach_Part.umap").replace("\\", "/"), [self.BEACH])

    def dino(self, name, mod=""):
        path = f"/Game/{'Mods/BigMod' if mod else 'PrimalEarth'}/Dinos/{name}.{name}_C"
        self.put(path, BASE, [("DescriptiveName", "text", name)], mod=mod)
        return path

    def list(self, name, *creatures, parent="/Script/ShooterGame.NPCSpawnEntriesContainer", swap=(), mod=""):
        path = f"/Game/{'Mods/BigMod' if mod else 'PrimalEarth'}/Spawners/{name}.{name}_C"
        self.put(path, parent, [self.entries(creatures, swap)] if creatures else [], mod=mod)
        return path

    @staticmethod
    def entries(creatures, swap=(), field="NPCSpawnEntries"):
        return field, "structs", [[("NPCsToSpawn", "objects", list(creatures)), *(
            [("NPCRandomSpawnClassWeights", "structs", [
                [("FromClass", "object", source), ("ToClasses", "objects", [target]), ("Weights", "numbers", [1.0])]
                for source, target in swap])] if swap else [])]]

    def data(self, *values, uses=()):
        self.put("/Game/Mods/BigMod/Data.Data_C", "/Script/ShooterGame.PrimalGameData", values, mod="123")

    def lives(self, name, map_id=HERE):
        return self.by_name(self.read(map_id=map_id))[f"{name}_C"].lives

    def test_a_list_that_one_of_the_maps_levels_uses(self):
        """The level that uses it isn't named by the main one: most maps are like that."""
        self.assertEqual([self.lives(name) for name in ("Rex_Character_BP", "Wyvern", "Rex_Boss",
                                                        "Rex_Character_BP_Big")], [LIVES, OTHER_MAPS, NEVER, UNSURE])

    def test_the_maps_own_swaps_bring_arks_alphas(self):
        alpha = self.dino("Alpha")
        self.level(LEVEL, [], ("NPCRandomSpawnClassWeights", "structs", [
            [("FromClass", "object", REX), ("ToClasses", "objects", [REX, alpha]), ("Weights", "numbers", [0.9, 0.1])]]))
        self.assertEqual(self.lives("Alpha"), LIVES)
        found = self.by_name(self.read(map_id=HERE))
        self.assertEqual([(found[name].picked, found[name].turns_from) for name in (
            "Alpha_C", "Rex_Character_BP_C", "Wyvern_C")], [(False, ("Rex_Character_BP_C",)), (True, ()), (False, ())])

    def test_a_mod_adds_to_a_list_by_reference_or_by_path(self):
        for number, (target, answer) in enumerate((
                (("SpawnEntriesContainerClass", "object", self.BEACH), LIVES),
                (("SpawnEntriesContainerClassString", "text", "Blueprint'" + self.BEACH[:-2] + "'"), LIVES),
                (("SpawnEntriesContainerClass", "object", self.cave), OTHER_MAPS))):
            for field in ("TheNPCSpawnEntriesContainerAdditions", "CoreNPCSpawnEntriesContainerAdditions"):
                with self.subTest(number=number, field=field):
                    self.data((field, "structs", [
                        [target, self.entries([MOD_REX], field="AdditionalNPCSpawnEntries")]]))
                    self.assertEqual(self.lives("Rex_Character_BP_Big"), answer)

    def test_a_mods_swaps_and_replacements_go_on_from_what_lives_here(self):
        apex, prime = self.dino("Apex", "123"), self.dino("Prime", "123")
        self.data(("GlobalNPCRandomSpawnClassWeights", "structs", [
            [("FromClass", "object", REX), ("ToClasses", "objects", [apex]), ("Weights", "numbers", [1.0])],
            [("FromClass", "object", self.wyvern), ("ToClasses", "objects", [MOD_REX]), ("Weights", "numbers", [1.0])]]),
                  ("Remap_NPC", "structs", [[("FromClass", "object", apex), ("ToClass", "object", prime)]]))
        self.assertEqual([self.lives(name) for name in ("Apex", "Prime", "Rex_Character_BP_Big")],
                         [LIVES, LIVES, OTHER_MAPS])

    def test_only_the_swap_list_that_counts_brings_a_creature(self):
        """Two mods swap the same animal: the second one's never come (25 Dec: 240 kinds listed that can't live here)."""
        apex, other = self.dino("Apex", "123"), self.dino("Other", "456")
        self.data(swaps((REX, [apex], [1.0])))
        self.put("/Game/Mods/Other/Data.Data_C", "/Script/ShooterGame.PrimalGameData",
                 [swaps((REX, [other], [1.0]))], mod="456")
        for order, lives in ((("123", "456"), ("Apex_C", "Other_C")), (("456", "123"), ("Other_C", "Apex_C"))):
            with self.subTest(order):
                found = self.by_name(self.read(*order, map_id=HERE))
                self.assertEqual([found[name].lives for name in lives], [LIVES, UNSURE])

    def test_an_entrys_own_swap(self):
        rare = self.dino("Rare")
        self.list("Beach", REX, swap=[(REX, rare)])
        self.assertEqual(self.lives("Rare"), LIVES)

    def test_a_list_put_in_the_place_of_another(self):
        new = self.list("NewBeach", MOD_REX, mod="123")
        self.data(("Remap_NPCSpawnEntries", "structs", [
            [("FromClass", "object", self.BEACH), ("ToClass", "object", new)]]))
        self.assertEqual((self.lives("Rex_Character_BP_Big"), self.lives("Rex_Character_BP")), (LIVES, OTHER_MAPS))

    def test_a_list_without_entries_has_its_parents(self):
        child = self.list("Child", parent=self.cave)
        self.level(LEVEL, [child])
        self.assertEqual(self.lives("Wyvern"), LIVES)

    def test_what_a_mods_own_world_actor_brings(self):
        boss = "/Game/Mods/BigMod/Dinos/Boss.Boss_C"
        self.put(boss, BASE, [("DescriptiveName", "text", "Boss"), ("bIsBossDino", "bool", True)], mod="123")
        actor = "/Game/Mods/BigMod/Keeper.Keeper_C"
        self.put(actor, "/Script/Engine.Actor", mod="123", uses=[MOD_REX, boss])
        self.data(("ServerExtraWorldSingletonActorClasses", "objects", [actor]))
        self.assertEqual((self.lives("Rex_Character_BP_Big"), self.lives("Boss")), (LIVES, UNSURE))
        placed = lambda: {name for name, item in self.by_name(self.read(map_id=HERE)).items() if item.placed}
        self.assertEqual(placed(), {"Rex_Character_BP_Big_C"}, "a switch may do nothing for it")
        self.list("Beach", REX, MOD_REX)
        self.assertEqual(placed(), set(), "a list of this map names it too")

    def test_a_map_that_cant_be_read_never_empties_the_page(self):
        """Then what lives on any map counts."""
        for spoil in (lambda path: path.write_bytes(b"\0" * 100), lambda path: path.write_bytes(path.read_bytes()[:200]),
                      Path.unlink):
            for path in (self.content / LEVEL).parent.glob("*.umap"):
                spoil(path)
            self.assertEqual([self.lives(name) for name in ("Rex_Character_BP", "Wyvern", "Rex_Boss")],
                             [LIVES, LIVES, NEVER])
            self.level(LEVEL, [self.BEACH])
        self.assertEqual(self.lives("Wyvern", "NoSuchMap"), LIVES)
        self.assertEqual(self.lives("Wyvern"), OTHER_MAPS)

    def test_no_damage_to_a_level_gets_out(self):
        rng = random.Random(25)
        path = self.level(LEVEL, [self.BEACH], ("NPCRandomSpawnClassWeights", "structs", [
            [("FromClass", "object", REX), ("ToClasses", "objects", [REX]), ("Weights", "numbers", [1.0])]]))
        whole, lists = path.read_bytes(), {self.BEACH.lower()}
        self.assertEqual(cf.map_facts(path, lists)["used"], sorted(lists))
        for _ in range(800):
            data = bytearray(whole)
            for _ in range(rng.randint(1, 4)):
                at = rng.randrange(4, len(data) - 4)
                data[at:at + 4] = struct.pack("<i", rng.choice((-1, 0, 1, 255, 2**31 - 1, -2**31, rng.getrandbits(31))))
            path.write_bytes(bytes(data[:rng.choice((len(data), rng.randrange(len(data))))]))
            says = cf.map_facts(path, lists)
            self.assertTrue(cf._sound(says) and set(says["used"]) <= lists)

    def test_the_map_is_kept_with_arks_part(self):
        first = self.read(kept=self.kept, map_id=HERE)
        with patch.object(cf, "read_package", side_effect=AssertionError("read again")):
            self.assertEqual(self.read(kept=self.kept, map_id=HERE), first)


class DamageTests(WorldFiles):
    def test_a_broken_file_is_skipped_and_counted(self):
        path = self.put("/Game/PrimalEarth/Dinos/Bad.Bad_C", BASE, [("DescriptiveName", "text", "Bad")])
        whole = path.read_bytes()
        huge = whole[:24] + struct.pack("<i", cf.MAX_HEADER + 1) + whole[28:]
        for data, skipped in ((whole[:300], 1), (b"", 0), (huge, 1)):
            path.write_bytes(data)
            self.assertEqual(cf.scan_folder(self.content, path.parent, "0")[2], skipped)
            self.assertEqual(len(self.read()), 3)

    def test_no_damage_gets_out(self):
        """Any bytes give a result or BadPackage, never another error."""
        rng, seen = random.Random(24), 0
        path = self.put("/Game/Mods/BigMod/Data.Data_C", "/Script/ShooterGame.PrimalGameData", [
            ("GlobalNPCRandomSpawnClassWeights", "structs", [
                [("FromClass", "object", REX), ("ToClasses", "objects", [REX, MOD_REX]),
                 ("Weights", "numbers", [1.0, 3.0])]]),
            ("TheNPCSpawnEntriesContainerAdditions", "structs", [[("AdditionalNPCSpawnEntries", "structs", [
                [("NPCsToSpawn", "objects", [REX]), ("NPCsToSpawnStrings", "texts", [REX, MOD_REX])]])]]),
            ("DescriptiveName", "text", "Name"), ("DinoNameTag", "name", "Tag")], mod="123")
        whole = path.read_bytes()
        found = cf.Found("k", "p", "Data_C", "/Game/Mods/BigMod/Data", "123", str(path))
        odd = (-1, 0, 1, 2, 255, 65535, 2**31 - 1, -2**31)
        for _ in range(1500):
            data = bytearray(whole)
            for _ in range(rng.randint(1, 4)):
                at = rng.randrange(4, len(data) - 4)
                data[at:at + 4] = struct.pack("<i", rng.choice((*odd, rng.getrandbits(31))))
            path.write_bytes(bytes(data[:rng.choice((len(data), rng.randrange(len(data))))]))
            cf.scan_folder(self.content, self.content / "Mods/123", "123")
            for root in (cf.GAME_DATA, cf.CREATURE, cf.SPAWN_LIST):
                try:
                    cf._facts(found, root)
                except cf.BadPackage:
                    seen += 1
        self.assertGreater(seen, 300)

    def test_links_are_not_followed(self):
        entry = lambda **what: type("Entry", (), {"name": "x.uasset", "path": "x.uasset", **{
            key: (lambda self, value=value, **_: value) for key, value in
            {"is_symlink": False, "is_junction": False, "is_dir": False, **what}.items()}})()
        for what, count in (({}, 1), ({"is_symlink": True}, 0), ({"is_junction": True, "is_dir": True}, 0)):
            with patch.object(cf.os, "scandir", return_value=[entry(**what)]):
                self.assertEqual(len(list(cf.files_in("folder"))), count)

    def test_it_can_be_stopped_and_keeps_nothing_half_read(self):
        for after in (0, 1, 3):
            asked = []
            with patch.object(cf.Pauses, "WORK", 0), patch.object(cf.Pauses, "PAUSE", 0), self.assertRaises(cf.Stopped):
                self.read(kept=self.kept, stop=lambda: asked.append(1) or len(asked) > after)
            self.assertFalse(self.kept.folder.exists())

    def test_the_window_gets_its_turn(self):
        now, slept = [0.0], []
        with patch.object(cf.time, "monotonic", lambda: now[0]), patch.object(cf.time, "sleep", slept.append):
            rest = cf.Pauses(lambda: False)
            for now[0] in (0.001, 0.007, 0.009, 0.012, 0.018):
                rest()
        self.assertEqual(slept, [cf.Pauses.PAUSE] * 2)


class KeptTests(WorldFiles):
    def test_only_a_changed_mod_is_read_again(self):
        first = self.read(kept=self.kept)
        with patch.object(cf, "read_package", side_effect=AssertionError("read again")):
            self.assertEqual(self.read(kept=self.kept), first)
        self.put(MOD_REX, REX, [("DescriptiveName", "text", "Huge Rex")], mod="123")
        self.assertEqual(self.read(kept=self.kept), first)                 # the same version
        opened, real = [], cf.read_package
        with patch.object(cf, "read_package", side_effect=lambda path: opened.append(Path(path).name) or real(path)):
            again = self.read(kept=self.kept, known_versions={**self.versions, "123": "8"})
        self.assertEqual(set(opened), {"Rex_Character_BP_Big.uasset"})
        self.assertEqual(self.by_name(again)["Rex_Character_BP_Big_C"].name, "Huge Rex")

    def test_a_mod_without_a_known_version_is_not_kept(self):
        self.read(kept=self.kept, known_versions={"0": "build 1", "123": ""})
        self.assertEqual([path.name for path in self.kept.folder.iterdir()], ["creatures-0.json"])

    def test_a_damaged_kept_file_is_read_anew(self):
        first = self.read(kept=self.kept)
        path = self.kept.folder / "creatures-123.json"
        good = json.loads(path.read_text("utf-8"))
        key = next(iter(good["facts"]))
        for bad in ("", "[]", "{", json.dumps({**good, "classes": [["a", "b", "c", "../../x.uasset"]]}),
                    json.dumps({**good, "classes": 5}), json.dumps({**good, "facts": {key: {"DinoNameTag": 5}}}),
                    json.dumps({**good, "facts": {key: {"swaps": [[1, 2]]}}}),
                    json.dumps({**good, "facts": {key: {"entries": [["a"]]}}}),
                    json.dumps({**good, "facts": {key: {"entries": [["a"], [5]]}}}),
                    json.dumps({**good, "facts": {key: {"adds": [["a", ["b"]]]}}}),
                    json.dumps({**good, "facts": {key: {"lists": [["a"]]}}}),
                    json.dumps({**good, "facts": {key: {"actors": [5]}}}), json.dumps({**good, "format": 0})):
            path.write_text(bad, "utf-8")
            self.assertEqual(self.read(kept=self.kept), first)

    def test_arks_own_part_comes_with_connect_for_one_build(self):
        first = self.read(kept=self.kept)
        shipped = self.install / "shipped.json"
        shipped.write_bytes((self.kept.folder / "creatures-0.json").read_bytes())
        opened, real = [], cf.scan_folder
        note = lambda content, folder, mod_id, *how: opened.append(mod_id) or real(content, folder, mod_id, *how)
        with patch.object(cf, "SHIPPED", shipped), patch.object(cf, "scan_folder", note):
            self.assertEqual(self.read(), first)
            self.assertEqual(set(opened), {"123"})
            self.assertEqual(self.read(known_versions={**self.versions, "0": "build 2"}), first)
            self.assertEqual(set(opened), {"0", "123"})                    # another build: read here

    def test_the_shipped_list_is_whole(self):
        """Every class in it leads to the game's own code, and it knows ARK's usual creatures."""
        data = json.loads(cf.SHIPPED.read_text("utf-8"))
        self.assertRegex(data["version"], r"^\d{6,12}$")
        known = cf._from_file(cf.SHIPPED, self.content, "0", data["version"])
        self.assertIsNotNone(known)
        classes, facts, files, skipped = known
        maps = {key: says for key, says in facts.items() if key.startswith(cf.A_MAP)}
        self.assertEqual((skipped, {item.key for item in classes}), (0, set(facts) - set(maps)))
        self.assertEqual({key[len(cf.A_MAP):] for key in maps}, set(ark_worlds.MAPS))
        self.assertTrue(all(says["used"] for says in maps.values()))
        self.assertGreater(files, 100_000)
        with patch.object(cf, "read_package", side_effect=AssertionError("reads a file")):
            found = {item.cls: item for item in cf.creatures(classes, facts, [], map_id="TheIsland")[0]}
            burnt = {item.cls: item for item in cf.creatures(classes, facts, [], map_id="ScorchedEarth_P")[0]}
        self.assertGreater(len(found), 1000)
        rex, boss = found["Rex_Character_BP_C"], found["Dragon_Character_BP_Boss_Easy_C"]
        self.assertEqual((rex.name, rex.tag, rex.mod, rex.boss, rex.tameable, rex.zones),
                         ("Rex", "Rex", "", False, True, True))
        self.assertEqual((boss.boss, boss.tameable, boss.lives), (True, False, NEVER))
        self.assertEqual([each["Wyvern_Character_BP_Fire_C"].lives for each in (found, burnt)], [OTHER_MAPS, LIVES])
        self.assertEqual([each["MegaRex_Character_BP_C"].lives for each in (found, burnt)], [LIVES, OTHER_MAPS])
        self.assertEqual([(each["Rex_Character_BP_C"].picked, each["MegaRex_Character_BP_C"].picked)
                          for each in (found, burnt)], [(True, False), (True, False)])
        self.assertEqual(found["MegaRex_Character_BP_C"].turns_from, ("Rex_Character_BP_C",))

    def test_a_full_drive_is_no_error(self):
        with patch.object(cf.os, "replace", side_effect=OSError(28, "full")):
            self.assertEqual(len(self.read(kept=self.kept)), 3)
        self.assertEqual(list(self.kept.folder.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
