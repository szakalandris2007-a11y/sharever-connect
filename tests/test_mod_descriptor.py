"""The mod settings files (mod_descriptor), their checker and the line editor (mod_lines): a made-up version 2 file
with every type, several sections, both files and broken entries, and the files Connect ships."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from sharever_connect import ark_profiles, mod_descriptor, mod_lines
from sharever_connect.mod_descriptor import GAME, GUS
from sharever_connect.mod_lines import ModLines, edited, edited_texts, shown, written

ONE, TWO, NOTHING, IN_GAME, UNKNOWN = "100000001", "100000002", "100000003", "100000004", "999999991"
SOURCE = {"sources": ["page"]}


def setting(key, kind, label, hint="It does something.", **more):
    return {"key": key, "type": kind, "label": label, "hint": hint, **SOURCE, **more}


def document():
    """A made-up version 2 file with everything the format has, nothing wrong with it."""
    return {
        "schema": "sharever.ark-mod-settings", "version": 2,
        "sources": {"page": {"url": "https://example.com/mod", "what": "A made-up page"}},
        "mods": {
            ONE: {"name": "Made-up Mod", "section": "MadeUp", "inGameNote": "Pick the colors in its menu.", "settings": [
                setting("DisableFlying", "bool", "Flying", invert=True,
                        default={"value": False, "source": "page", "status": "documented"}),
                setting("Speed", "float", "Flying speed", range={"min": 0.1, "max": 20, "softMax": 10}, unit="times",
                        alsoWrite=[{"section": "MadeUpOld"}], dependsOn=[{"key": "DisableFlying", "is": False}],
                        default={"value": 5, "source": "page", "status": "author_block"}),
                setting("Slots", "int", "Slots", range={"min": 0, "softMax": 300, "zeroMeans": "no limit"}),
                setting("Mode", "choice", "Who can fly",
                        choices=[{"value": "Tribe", "label": "Own tribe"}, {"value": "All", "label": "Everyone"}]),
                setting("Digits", "bool", "Digits", write={"true": "1", "false": "0"}, tier="more"),
                setting("Title", "text", "Title", write={"quoted": True}, tier="more"),
                setting("Names", "list", "Names", file=GAME, section="MadeUpGame", tier="more"),
                setting("Shared", "int", "Shared number", section="Common", tier="more"),
            ]},
            TWO: {"name": "Second Mod", "section": "SecondMod", "settings": [
                setting("Own", "bool", "Own switch"),
                setting("Shared", "int", "Shared number", section="Common")]},
            NOTHING: {"name": "Third Mod", "noSettings": True, "settingsIn": ONE,
                      "noSettingsReason": "It has no settings of its own. It follows Made-up Mod."},
            IN_GAME: {"name": "Fourth Mod", "inGameNote": ["Open its menu.", "Pick a color."]},
        }}


class MadeUpFile(unittest.TestCase):
    """Runs with the made-up file as the only one Connect ships."""

    def use(self, *documents):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        paths = []
        for number, doc in enumerate(documents or (document(),), 1):
            path = Path(folder.name) / f"ark-mod-settings-v{number}.json"
            path.write_text(json.dumps(doc), encoding="utf-8")
            paths.append(path)
        patcher = mock.patch.object(mod_descriptor, "files", lambda: paths)
        patcher.start()
        mod_descriptor.forget()
        self.addCleanup(mod_descriptor.forget)
        self.addCleanup(patcher.stop)

    def setUp(self):
        self.use()

    def info(self, mod_id=ONE):
        return mod_descriptor.described()[mod_id]

    def field(self, key, mod_id=ONE):
        return next(field for field in self.info(mod_id).fields if field.key == key)


class Reading(MadeUpFile):
    def test_every_type_section_file_and_tier_is_read(self):
        fields = {field.key: field for field in self.info().fields}
        self.assertEqual([field.type for field in fields.values()],
                         ["bool", "float", "int", "choice", "bool", "text", "list", "int"])
        self.assertEqual((fields["Names"].file, fields["Names"].section), (GAME, "MadeUpGame"))
        self.assertEqual((fields["Speed"].low, fields["Speed"].high, fields["Speed"].soft_high), (0.1, 20, 10))
        self.assertEqual([key for key, field in fields.items() if field.tier == "more"],
                         ["Digits", "Title", "Names", "Shared"])
        self.assertEqual(fields["Speed"].lines, ((GUS, "MadeUp", "Speed"), (GUS, "MadeUpOld", "Speed")))
        self.assertEqual(self.info(NOTHING).no_settings, "It has no settings of its own. It follows Made-up Mod.")
        self.assertEqual(self.info(NOTHING).settings_in, ONE)
        self.assertEqual(self.info(IN_GAME).steps, ("Open its menu.", "Pick a color."))
        self.assertNotIn(UNKNOWN, mod_descriptor.described())

    def test_a_broken_setting_is_left_out_alone_and_named_without_its_value(self):
        doc = document()
        good = len(doc["mods"][ONE]["settings"])
        doc["mods"][ONE]["settings"] += [
            setting("Future", "colour", "A type of tomorrow", default={"value": "hunter2", "source": "page"}),
            setting("ServerPassword", "text", "Password"), setting("bad key=1", "bool", "Bad key"),
            setting("Backwards", "int", "Backwards", range={"min": 5, "max": 1}),
            setting("OneChoice", "choice", "One", choices=[{"value": "A"}]), setting("speed", "float", "Twice"),
            setting("Elsewhere", "bool", "Elsewhere", file="Other.ini"), "hunter2", None,
            setting("XPMultiplier", "float", "The game's own", section="ServerSettings"),
            setting("Odd", "int", "Odd", range={"min": "hunter2"})]
        doc["mods"]["1"] = {"name": "No number"}
        doc["mods"]["100000009"] = "hunter2"
        self.use(doc)
        with self.assertLogs("sharever_connect.mod_descriptor", "WARNING") as logged:
            self.assertEqual(len(self.info().fields), good)
        self.assertEqual(len(mod_descriptor.described()), 4)
        said = "\n".join(logged.output)
        for key in ("Future", "ServerPassword", "Backwards", "OneChoice", "speed", "Elsewhere", "XPMultiplier", "Odd"):
            self.assertIn(f"{ONE} {key} was left out", said)
        self.assertNotIn("hunter2", said)

    def test_a_file_that_cant_be_read_leaves_the_others(self):
        self.use(document(), {"schema": "x", "version": 3, "mods": {ONE: {"name": "From tomorrow"}}})
        with self.assertLogs("sharever_connect.mod_descriptor", "WARNING"):
            self.assertEqual(self.info().name, "Made-up Mod")

    def test_a_later_file_takes_the_settings_and_leaves_the_rest(self):
        first = {"version": 1, "mods": {ONE: {"name": "Old name", "section": "MadeUp", "modSave": {"file": "a/b.sav"},
                                              "settings": [{"key": "Old", "label": "Old"}]}}}
        self.use(first, document())
        self.assertEqual(self.info().name, "Made-up Mod")
        self.assertNotIn("Old", [field.key for field in self.info().fields])
        self.assertEqual(mod_descriptor.mods()[ONE]["modSave"], {"file": "a/b.sav"})

    def test_whose_a_line_is(self):
        def whose(*line):
            return [info.workshop_id for info in mod_descriptor.line_infos(*line)]
        self.assertEqual(whose(GUS, "madeup", "SPEED"), [ONE])
        self.assertEqual(whose(GUS, "MadeUpOld", "Speed"), [ONE])
        self.assertEqual(whose(GUS, "MadeUp", "Nobody"), [ONE])
        self.assertEqual(whose(GUS, "Common", "Shared"), [ONE, TWO])
        self.assertEqual(whose(GAME, "MadeUp", "Speed"), [])
        self.assertEqual(whose(GUS, "ServerSettings", "Whatever"), [])


class Checker(MadeUpFile):
    def test_the_made_up_file_is_right(self):
        self.assertEqual(mod_descriptor.check(document()), [])

    def test_everything_wrong_is_named_at_once(self):
        doc = document()
        first = doc["mods"][ONE]["settings"]
        first[0].update(label="L" * 60, hint="One. Two. Three. Four.", sources=["nowhere"])
        first[1].update(default={"value": 99, "source": "page"}, tier="hard", alsoWrite=[{"key": "Speed"}])
        first[2].update(hint="No end", default={"value": 5, "source": "gone"})
        first[3]["choices"][1]["label"] = "own Tribe"
        first[4].update(type="toggle")
        first[5].update(sources=[], hint="x" * 120 + ".")
        first[6].update(label=first[2]["label"], dependsOn=[{"key": "Missing", "is": True}])
        doc["mods"][TWO]["settings"][1]["type"] = "bool"
        doc["mods"][NOTHING]["settingsIn"] = "123456789"
        found = "\n".join(mod_descriptor.check(doc))
        for words in ("DisableFlying: the label isn't", "DisableFlying: the hint isn't", "DisableFlying: a source isn't",
                      "Speed: alsoWrite names the same line", "Slots: the hint isn't", "Slots: the default has no known",
                      "Mode: two choices have the same label", "Digits: the type isn't known", "Title: no source",
                      "Title: the hint isn't", "Names: another setting of this mod has the same label",
                      "Names: dependsOn isn't", f"{TWO} Shared: mod {ONE} describes the same line another way",
                      f"{NOTHING}: settingsIn isn't"):
            self.assertIn(words, found)
        doc = document()
        doc["mods"][ONE]["settings"][1].update(default={"value": 99, "source": "page"}, tier="hard")
        found = "\n".join(mod_descriptor.check(doc))
        self.assertIn("Speed: the tier isn't known", found)
        self.assertIn("Speed: the default isn't a value this setting can have", found)

    def test_from_the_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "new.json"
            path.write_text(json.dumps(document()), encoding="utf-8")
            with mock.patch("builtins.print") as said:
                self.assertEqual(mod_descriptor.main([path]), 0)
                path.write_text('{"mods": {}, "mods": {}}', encoding="utf-8")
                self.assertEqual(mod_descriptor.main([path]), 1)
            self.assertIn("mods is written twice", str(said.call_args_list))


class ShippedFiles(unittest.TestCase):
    def test_nothing_is_wrong_with_them(self):
        for path in mod_descriptor.files():
            with self.subTest(path.name):
                self.assertEqual(mod_descriptor.check_file(path), [])

    def test_every_kind_primal_fear_can_breed_has_its_switch(self):
        fear, fey = mod_descriptor.described()["839162288"], mod_descriptor.described()["3530809979"]
        switches = [item for item in fear.fields if item.key.endswith("Breeding")]
        self.assertEqual([item.key for item in switches], [f"Allow{kind}Breeding" for kind in (
            "Demonic", "Celestial", "Chaos", "Spirit", "Fey")])
        self.assertEqual({(item.type, item.section, item.file) for item in switches},
                         {("bool", "PrimalFear", "GameUserSettings.ini")})
        self.assertEqual((fey.fields, fey.settings_in), ((), "839162288"), "the Fey Expansion's page points there")

    def test_the_god_shrine_has_its_speed(self):
        """29 Dec: a round took an hour in a real world."""
        eternal = mod_descriptor.described()["893735676"]
        speed = next(item for item in eternal.fields if item.key == "GodShrineCraftSpeed")
        self.assertEqual((speed.type, speed.section, speed.file), ("int", "Eternal", "GameUserSettings.ini"))
        self.assertIsNone(speed.default, "the mod's page says 10 minutes a round without this line; measured: an hour")
        before = ("[Eternal]\nPFDeathSpawn=True\n", "")
        lines = ModLines.of_texts(*before)
        self.assertIsNone(lines.get(speed))
        after = edited_texts(before, lines.changes(speed, 10))
        self.assertEqual(after, ("[Eternal]\nPFDeathSpawn=True\nGodShrineCraftSpeed=10\n", ""))
        self.assertEqual(ModLines.of_texts(*after).get(speed), "10", "also a line somebody pasted shows in the form")

    def test_the_example_in_how_to_read_is_right(self):
        doc = json.loads(mod_descriptor.files()[-1].read_text(encoding="utf-8"))
        example = doc["howToRead"]["example"]
        self.assertEqual(mod_descriptor.check(example), [])
        kinds = {item["type"] for mod in example["mods"].values() for item in mod.get("settings", ())}
        self.assertEqual(kinds, set(mod_descriptor.TYPES))

    def test_the_reviewed_mods_are_all_there(self):
        doc = json.loads(mod_descriptor.files()[-1].read_text(encoding="utf-8"))
        self.assertEqual((len(doc["mods"]), sum(len(mod.get("settings", ())) for mod in doc["mods"].values())),
                         (22, 159))
        described = mod_descriptor.described()
        self.assertEqual(sum(len(described[mod_id].fields) for mod_id in doc["mods"]), 159)
        self.assertFalse(any(field.baseline for info in described.values() for field in info.fields))
        self.assertIn("modSave", mod_descriptor.mods()["1404697612"], "kept from version 1")
        limits = [field for field in described["893735676"].fields if field.section == "EternalTierLimits"]
        self.assertEqual(len(limits), 7)
        for field in limits:
            self.assertEqual(field.also, ((GUS, "TierLimits", field.key),))
            self.assertEqual(field.depends_on, (("DisableDinoLimits", False),))

    def test_no_mod_calls_the_other_ones_lines_unknown(self):
        lines = ModLines.of_texts("[Eternal]\nAESmithySlots=80\nOnDeathSpawnChance=5\nOldKey=1\n")
        for mod_id in ("893735676", "1515475686"):
            self.assertEqual([row[2] for row in lines.unknown(mod_descriptor.described()[mod_id])], ["OldKey"])


class Lines(MadeUpFile):
    def test_a_line_keeps_its_form(self):
        cases = (("DisableFlying", False, "false", "true"), ("DisableFlying", False, "FALSE", "TRUE"),
                 ("DisableFlying", False, "0", "1"), ("Digits", True, "False", "True"), ("Slots", 7, "5.000000", "7.000000"),
                 ("Speed", 2.5, "1.000000", "2.500000"), ("Speed", 2.25, "1", "2.25"), ("Speed", 1.0, "1", "1"),
                 ("Title", "New", "Old", "New"), ("Title", "New", '"Old"', '"New"'), ("Names", "c,d", "a, b", "c, d"),
                 ("Mode", "All", "tribe", "All"))
        for key, value, old, new in cases:
            with self.subTest(key=key, old=old):
                self.assertEqual(written(self.field(key), value, old), new)
        for key, value, new in (("DisableFlying", True, "False"), ("Digits", True, "1"), ("Speed", 2, "2.0"),
                                ("Title", "A", '"A"'), ("Names", "a, b", "a,b")):
            self.assertEqual(written(self.field(key), value), new, key)

    def test_what_a_control_shows_is_written_back_the_same(self):
        for key, texts in (("DisableFlying", ("True", "false", "1", "yes")), ("Speed", ("1", "0.50", "2.000000")),
                           ("Slots", ("0", "10.0")), ("Mode", ("Tribe", "ALL")), ("Title", ('"A b"', "A")),
                           ("Names", ("a,b", "a, b", "", "a,,b"))):
            field = self.field(key)
            for text in texts:
                self.assertEqual(written(field, shown(field, text), text), text, key)

    def test_typed_words_add_no_line_section_or_comment(self):
        for bad in ("a\nEvil=1", "a\r[ServerSettings]", "a;b", "a#b", "a // b", "a\\", '"a', "{a", "a|b",
                    "https://example.com/x", "a\u2028b", "x" * 600, "a\x00b", "-NoBattlEye", "Hi -log", "?Port=7777",
                    "a ?listen", "What?ServerPassword=x", "RCONPassword=x", "token: x", "10.0.0.7:7777"):
            for key in ("Title", "Names"):
                with self.subTest(key=key, bad=bad[:20]), self.assertRaises(ValueError):
                    written(self.field(key), bad)

    def test_plain_words_are_fine(self):
        for good in ("Rex_Character_BP_C", "Welcome, survivors!", "Tek Rex (Alpha) - boss", "1.5.2", "Ready? Go", "a/b"):
            self.assertEqual(written(self.field("Title"), good), f'"{good}"')

    def test_numbers_outside_the_limits_are_refused_in_words(self):
        for value, words in ((0, "Keep it between 0.1 and 20."), (21, "Keep it between 0.1 and 20.")):
            with self.assertRaisesRegex(ValueError, words):
                written(self.field("Speed"), value)
        self.assertEqual(written(self.field("Speed"), 15), "15.0", "past the slider's end, inside the mod's own limit")
        self.assertEqual(written(self.field("Slots"), 5000), "5000")

    TEXT = ("; mine\r\n[ServerSettings]\r\nXPMultiplier=2.0\r\n\r\n[madeup]\r\nspeed = 1.000000\r\n"
            "Speed=3.000000\r\nOdd line\r\nUnknown=Kept  \r\n; note\r\n\r\n[Other]\r\na=1\r\n")

    def test_only_the_changed_line_changes(self):
        lines = ModLines.of_texts(self.TEXT)
        field = self.field("Speed")
        self.assertEqual(lines.get(field), "3.000000", "the last one is the one the game reads")
        self.assertEqual(lines.changes(field, 3.0), {}, "the same value is no change")
        changes = {line: text for line, text in lines.changes(field, 4.5).items() if line[1] == "MadeUp"}
        text, _game = edited_texts((self.TEXT, ""), changes)
        self.assertEqual(text, self.TEXT.replace("speed = 1.000000\r\n", "").replace("Speed=3.000000", "Speed=4.500000"))
        self.assertEqual([row[2] for row in lines.unknown(self.info())], ["Unknown"])

    def test_adding_and_taking_out_gives_the_text_from_before(self):
        texts = ("", "[A]\nb=1\n", "[A]\nb=1", "[A]\r\nb=1\r\n\r\n", "\ufeff[A]\nb=1\n", "[madeup]\nOther=1",
                 "[MadeUp]\nOther=1\n\n[B]\nc=2\n", "; only a comment")
        for text in texts:
            for key, value in (("Speed", 2.5), ("Slots", 4), ("Names", "a,b")):
                with self.subTest(text=text, key=key):
                    before = (text, text)
                    field = self.field(key)
                    after = edited_texts(before, ModLines.of_texts(*before).changes(field, value))
                    now = ModLines.of_texts(*after)
                    self.assertEqual(now.get(field), written(field, value))
                    self.assertEqual(edited_texts(after, now.changes(field, None)), before)

    def test_two_lines_of_one_setting_move_together_once_it_is_changed(self):
        text = "[MadeUp]\nSpeed=2.0\n\n[MadeUpOld]\nSpeed=9.000\n"
        lines, field = ModLines.of_texts(text), self.field("Speed")
        self.assertEqual(lines.get(field), "2.0")
        self.assertEqual(lines.changes(field, 2.0), {}, "they differ, and nobody touched it")
        self.assertEqual(edited_texts((text, ""), lines.changes(field, 4.0))[0],
                         "[MadeUp]\nSpeed=4.0\n\n[MadeUpOld]\nSpeed=4.000\n")
        gone = edited_texts((text, ""), lines.changes(field, None))[0]
        self.assertNotIn("Speed", gone)
        self.assertEqual(lines.count(self.info()), 1, "one setting")

    def test_nothing_changed_is_the_same_text(self):
        self.assertEqual(edited(self.TEXT, {}), self.TEXT)
        self.assertEqual(edited_texts((self.TEXT, "x\r\n\n y"), {}), (self.TEXT, "x\r\n\n y"))


class InProfiles(MadeUpFile):
    TEXT = "[MadeUp]\nSpeed=2.0\nSpare=1\n\n[Common]\nShared=3\n"

    def test_changes_go_into_a_profile_without_a_second_line(self):
        profile = ark_profiles.read("GameUserSettings.ini", self.TEXT.encode())
        lines = ModLines.of_parts(profile.sections, profile.other)
        changes = {**lines.changes(self.field("Speed"), 4.0), **lines.changes(self.field("Names"), "a,b"),
                   **lines.changes(self.field("Shared"), None)}
        after = ark_profiles.with_changes(profile, changes)
        self.assertEqual(dict(after.sections)["MadeUp"], (("Speed", "4.0"), ("Spare", "1")))
        self.assertNotIn("Common", dict(after.sections))
        self.assertEqual([line for line in after.other if line[0] == GAME], [(GAME, "MadeUpGame", "Names", "a,b")])
        again = ark_profiles.with_changes(after, ModLines.of_parts(after.sections, after.other).changes(
            self.field("Names"), None))
        self.assertFalse([line for line in again.other if line[0] == GAME])

    def test_a_line_two_mods_use_stays_while_one_of_them_is_in_the_world(self):
        from sharever_connect.views import create_world
        draft = create_world.Draft(mods=((ONE, "", True), (TWO, "", True)), sections=(
            ("MadeUp", (("Speed", "2.0"),)), ("Common", (("Shared", "3"),)), ("Nobody", (("x", "1"),))),
            other=((GAME, "MadeUpGame", "Names", "a"), (GAME, "", "Loose", "1")))
        left = create_world.without_mods_lines(draft, [ONE])
        self.assertEqual(dict(left.sections), {"Common": (("Shared", "3"),), "Nobody": (("x", "1"),)})
        self.assertEqual(left.other, ((GAME, "", "Loose", "1"),))
        alone = replace(draft, mods=((TWO, "", True),))
        sections, other = create_world.world_lines(alone)
        self.assertEqual((dict(sections), other), (dict(left.sections), left.other))
        self.assertEqual([info.workshop_id for info in create_world.parked_infos(alone)], [ONE])
        self.assertEqual(create_world.brought(draft), {"mod settings": 3, "extra lines": 2})


if __name__ == "__main__":
    unittest.main()
