"""Write the mods of assets/ark-mod-settings-v2.json from a reviewed table (one line per setting). The file's own
howToRead stays; its sources and mods are replaced. Nothing is corrected on the way: a line that can't be read stops
the script, and mod_descriptor.check names what is wrong with the result.

    python scripts/import_mod_settings.py path/to/table.txt

The table, fields separated by |, in the order the form shows them:
    @workshop id|name|section|in:mod whose settings page holds its settings
    -why the mod has no settings
    [section of the lines below]
    tier+type+! | key | value | d or a | min..max~softMax unit | label | hint | source ids | n or p
        tier e easy, m more; type b bool, i int, f float; ! the switch shows the opposite of the key; value: d the
        mod's documented default, a what its author uses, both empty: no source is right about it; n the
        meaning follows from the key's name, p partly
    =tier|key    the setting as version 1 has it, with this tier
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
ASSETS = ROOT / "sharever_connect" / "assets"
OUTPUT = ASSETS / "ark-mod-settings-v2.json"
TIERS, TYPES = {"e": "easy", "m": "more"}, {"b": "bool", "i": "int", "f": "float"}
MEANING = {"": "source", "n": "inferred", "p": "partly"}
SPAN = re.compile(r"(?P<min>[\d.]*?)\.\.(?P<max>\d[\d.]*)?(?:~(?P<softMax>[\d.]+))?(?: (?P<unit>\S+))?")
SOURCES = {name: {"url": url, "what": what} for name, url, what in (
    ("ae-ini", "https://steamcommunity.com/workshop/filedetails/discussion/893735676/1620599015881309765/",
     "Ark Eternal author's INI thread"),
    ("ae-wiki", "https://ark.wiki.gg/wiki/Mod:Ark_Eternal/Ini_settings", "Ark Eternal INI wiki page"),
    ("pf-wiki", "https://primalfear.wiki.gg/wiki/Gus.ini_Settings",
     "Primal Fear wiki, \"All values given below are default values\""),
    ("pf-sheet", "https://docs.google.com/spreadsheets/d/1Wrb15jy7l2AD6q0RfvIQZL1Yju8EYZma0DXw3ywMvB4/htmlview",
     "Primal Fear authors' settings spreadsheet, page \"GUS ini Config\""),
    ("ss-sheet", "https://docs.google.com/spreadsheets/d/11hjsBIekPFJtEWnMHTAi2UCQIMCl66dIfoa7buMj77Q/edit",
     "Super Structures authors' config sheet"),
    ("ds-guide", "https://steamcommunity.com/sharedfiles/filedetails/?id=1822824970", "Dino Storage v2 author's guide"),
    ("upgrade-wiki", "https://linode.ghazlawl.com/upgrade-station/ini-settings/", "Upgrade Station author's INI page"),
    ("ckf-page", "https://steamcommunity.com/sharedfiles/filedetails/?id=1814953878", "Castles page"),
    ("cf-page", "https://steamcommunity.com/sharedfiles/filedetails/?id=1591643730", "Creature Finder page"),
    ("sx-ini", "https://steamcommunity.com/workshop/filedetails/discussion/1515475686/1733217528128579697/",
     "Structures Expansion INI thread"))}
# The table's "us-wiki": Connect's files have no "us" in them (tests/test_first_person.py)
CALLED = {"us-wiki": "upgrade-wiki"}
NOTES = {
    "1609138312": "Automation settings only allow the option. Then open the Soul Terminal in the game and switch it on "
                  "there too.",
    "1404697612": "After the first start this mod keeps its settings in its own save. Change this in the game, in the "
                  "SpyGlass admin settings."}
# Some creatures only respect one of the two sections, says Ark Eternal's author; the limits count while the mod
# keeps limits at all.
IN_SECTION = {"EternalTierLimits": {"alsoWrite": [{"section": "TierLimits"}],
                                    "dependsOn": [{"key": "DisableDinoLimits", "is": False}]}}


def number(text, kind):
    return int(text) if kind == "int" else float(text)


def setting(line, section, main):
    """One setting line as its entry."""
    head, key, value, status, span, label, hint, sources, basis = line.split("|")
    kind, sources = TYPES[head[1]], [CALLED.get(name, name) for name in sources.split(",")]
    entry = {"key": key}
    if section != main:
        entry["section"] = section
    entry.update(type=kind, tier=TIERS[head[0]], label=label, hint=hint)
    if head[2:] not in ("", "!"):
        raise ValueError(f"not read: {line}")
    if kind == "bool":
        entry["write"] = {"true": "True", "false": "False"}
        if head[2:]:
            entry["invert"] = True
        typed = {"true": True, "false": False}[value.casefold()]
    else:
        typed = number(value, kind) if value else None
        found = SPAN.fullmatch(span)
        if found is None:
            raise ValueError(f"not read: {line}")
        parts = {name: number(found[name], kind) for name in ("min", "max", "softMax") if found[name]}
        entry["range"] = parts
        if found["unit"]:
            entry["unit"] = found["unit"]
    if typed is not None:
        entry["default"] = {"value": typed, "written": value, "baseline": False, "source": sources[0],
                            "status": {"d": "documented", "a": "author_block"}[status]}
    entry.update(IN_SECTION.get(section, {}))
    entry["sources"] = sources
    entry["checked"] = {"meaning": MEANING[basis]}
    return entry


def convert(text, old):
    """(sources, mods) of the table; ``old``: the version 1 file."""
    mods, sources, mod, section = {}, {}, None, ""
    for line in text.splitlines():
        if line.startswith("@"):
            mod_id, name, main, *rest = line[1:].split("|")
            mod, section = {"workshopId": mod_id, "name": name}, main
            if main:
                mod["section"] = main
            for part in rest:
                if not part.startswith("in:"):
                    raise ValueError(f"not read: {line}")
                mod["settingsIn"] = part[3:]
            if mod_id in NOTES:
                mod["inGameNote"] = NOTES[mod_id]
            if mod_id in mods:
                raise ValueError(f"twice: {line}")
            mods[mod_id] = mod
        elif line.startswith("-"):
            mod.update(noSettings=True, noSettingsReason=line[1:])
        elif line.startswith("["):
            section = line[1:-1]
        elif line.startswith("="):
            tier, key = line[1:].split("|")
            was = next(item for item in old["mods"][mod["workshopId"]]["settings"] if item["key"] == key)
            mod.setdefault("settings", []).append({**was, "tier": TIERS[tier]})
        elif line:
            entry = setting(line, section, mod.get("section"))
            was = next((item for item in old["mods"].get(mod["workshopId"], {}).get("settings", ())
                        if item["key"] == entry["key"]), {})
            if "takesEffect" in was:   # described anew; when it counts stays as version 1 has it
                entry["takesEffect"] = was["takesEffect"]
            mod.setdefault("settings", []).append(entry)
    known = {**old["sources"], **SOURCES}
    for item in (item for one in mods.values() for item in one.get("settings", ())):
        default = item.get("default") or {}
        for name in (*item["sources"], default.get("source"), default.get("secondWitness")):
            if name:
                sources[name] = known[name]
    return sources, mods


def main():
    from sharever_connect.mod_descriptor import check
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("table", type=Path)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    old = json.loads((ASSETS / "ark-mod-settings-v1.json").read_text(encoding="utf-8"))
    doc = json.loads(OUTPUT.read_text(encoding="utf-8"))
    doc["sources"], doc["mods"] = convert(args.table.read_text(encoding="utf-8"), old)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    wrong = check(doc)
    print(f"{len(doc['mods'])} mods, {sum(len(mod.get('settings', ())) for mod in doc['mods'].values())} settings"
          f" -> {args.output.name}; {len(wrong)} to fix")
    for line in wrong:
        print("  " + line)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
