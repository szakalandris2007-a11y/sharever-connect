"""What travels with a save besides its files (0.4.8): the mod versions and the ARK server build it ran with.

The host packs both into the package (world_handoff, "mods" and "serverBuild"). The PC that continues the
world keeps them next to its server files (``studio/travelled-<world id>.json``) when the save arrives:

- a save made with a newer server build than this PC has asks for a server update before the next start
  (``studio/server-update.json``, honoured by world.prepare);
- mods whose Workshop version differs from the one the save was made with are named on the start card
  and in the world's history, so a change after a takeover is never silent.
"""

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from .ini_safety import SECRET_KEY

log = logging.getLogger("sharever_connect.travel")

MAX_MODS = 256
UPDATE = "server-update.json"


def _state(install):
    return Path(install) / "studio"


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(path.name + ".tmp")
    staged.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    os.replace(staged, path)


def _read(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def clean_mods(items):
    """[{"id": int, "version": str}] from a prepared receipt or a package, or None when unreadable."""
    if not isinstance(items, (list, tuple)):
        return None
    out = []
    for item in items[:MAX_MODS]:
        if isinstance(item, dict):
            number, version = item.get("id"), item.get("version")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            number, version = item
        else:
            return None
        if type(number) is not int or not 0 < number < 2**63 or not isinstance(version, str) or len(version) > 40:
            return None
        out.append({"id": number, "version": version})
    return out


def world_mods(install, world_id):
    """The mods (id, Workshop version) this PC last prepared for ``world_id``, or None."""
    record = _read(_state(install) / f"prepared-{str(world_id).lower()}.json")
    return clean_mods(record.get("mods")) if record is not None else None


def _number(build):
    return int(build) if isinstance(build, str) and build.isdigit() else None


def arrived(install, package, *, local_build=None):
    """A save of ``package`` is this PC's now: keep what travelled with it, and ask for a server update when
    it was made with a newer build than this PC's server files."""
    try:
        state = _state(install)
        mods = [{"id": number, "version": version} for number, version in (package.mods or ())]
        _write(state / f"travelled-{package.world_id}.json",
               {"serverBuild": package.server_build, "mods": mods if package.mods is not None else None,
                "hostEpoch": package.host_epoch, "seq": package.seq, "sha256": package.sha256,
                "iniLines": getattr(package, "ini_lines", None),
                "files": [[name, size, digest] for name, size, digest, _ in package.files]})
        wanted, here = _number(package.server_build), _number(local_build)
        if wanted is not None and here is not None and wanted > here:
            current = _read(state / UPDATE)
            if current is None or (_number(current.get("build")) or 0) < wanted:
                _write(state / UPDATE, {"build": package.server_build})
    except OSError:
        log.warning("What travelled with a save couldn’t be kept")


def update_wanted(install, *, current):
    """The server build a save needs when it is newer than ``current``, else None (and the request goes)."""
    path = _state(install) / UPDATE
    record = _read(path)
    wanted = _number(record.get("build")) if record is not None else None
    if wanted is None:
        return None
    here = _number(current)
    if here is not None and here >= wanted:
        path.unlink(missing_ok=True)
        return None
    return record["build"]


def changed_mods(install, world_id, mods):
    """Ids of ``mods`` (as prepared now) whose version differs from the one the arrived save was made with."""
    record = _read(_state(install) / f"travelled-{str(world_id).lower()}.json")
    travelled = clean_mods(record.get("mods")) if record is not None else None
    now = clean_mods(mods)
    if not travelled or now is None:
        return []
    before = {item["id"]: item["version"] for item in travelled}
    return [item["id"] for item in now if item["id"] in before and before[item["id"]] != item["version"]]


def changed_words(changed):
    """The start card's line for mods whose Workshop version moved on since the save was made, or "". Steam's
    download tool can't fetch an older version, so this informs and never blocks Start."""
    if not changed:
        return ""
    shown = ", ".join(map(str, changed[:6])) + (f" and {len(changed) - 6} more" if len(changed) > 6 else "")
    count = f"{len(changed)} mod" + ("" if len(changed) == 1 else "s")
    return f"{count} updated on the Workshop since the last session: {shown}"


def prove(world):
    """Right before the first start after a save arrived (inside the install lock): the world's files must be
    exactly that save's. Logged to the world's history either way. True when proven, False when there is
    nothing to prove (the world never travelled, or it has run here since); PrepareError when they differ."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from . import world_handoff
    from .preparation_io import PrepareError

    if getattr(world, "managed_epoch", None) is not None:
        return False
    world_id = __import__("uuid").UUID(hex=world.key)
    record = _read(_state(world.install) / f"travelled-{world_id}.json")
    files = record.get("files") if record is not None else None
    if not isinstance(files, list) or not files:
        return False
    try:
        expected = SimpleNamespace(files=tuple((str(name), int(size), str(digest), 0) for name, size, digest in files))
    except (TypeError, ValueError):
        return False
    ok = world_handoff.holds(world, expected)
    history = Path(world.install) / "worlds" / world.key / "history.jsonl"
    try:
        with history.open("a", encoding="utf-8") as log_file:
            log_file.write(json.dumps({"event": "pre-start-proof", "ok": ok, "sha256": record.get("sha256"),
                                       "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")},
                                      separators=(",", ":")) + "\n")
    except OSError:
        log.warning("The pre-start check couldn’t be written to the world’s history")
    if not ok:
        raise PrepareError("The save in place isn’t the one Connect checked. Nothing was started: press Start "
                           "again so Connect brings the latest save in once more.")
    return True


# INI lines that travel as a cross-check (handover safety, 20 Dec) ------------------------------------------
# sharever.app holds a world's settings and raw INI overrides, and every host writes its INIs from them. What a
# save carries besides is a cross-check, never a second source: the mod sections and per-class rows the host
# last applied. The next host compares them with what it applied itself, and Diagnostics says whether they
# matched. Lines the host had that sharever.app never sent (kept from an INI that was on that PC before) are
# named too: they don't move with the world, and nobody should find that out by losing them.
ARK_SECTIONS = {"serversettings", "sessionsettings", "/script/shootergame.shootergameusersettings",
                "/script/engine.gamesession", "scalabilitygroups", "messageoftheday",
                "/script/shootergame.shootergamemode", "/script/engine.gamenetworkmanager", "startupactions",
                "/game/primalearth/coreblueprints/testgamemode.testgamemode_c"}
# One secret-key pattern for every way out (0.5.0): passwords, RCON, web addresses, tokens, API/licence keys...
SECRET = SECRET_KEY
MAX_INI_LINES = 2000
INI_CHECK = "handover-check-{}.json"


def carried_lines(text):
    """The travelling lines of one INI text: every entry in a mod's own section, and per-class rows
    (ClassName=…) anywhere. "[section] key=value", in file order. Secrets never."""
    from .ark_studio_config import Ini, row_class

    out = []
    for line in Ini(text or "").lines:
        if not line.key or SECRET.search(line.key):
            continue
        if line.section.casefold() not in ARK_SECTIONS or row_class(line.value) is not None:
            out.append(f"[{line.section}] {line.key.strip()}={line.value.strip()}"[:1000])
            if len(out) >= MAX_INI_LINES:
                break
    return out


def applied_texts(install, world_id):
    """([GameUserSettings text, Game text], server identities): the INIs Connect last applied for ``world_id``
    on this install (studio/applied.json and its staged copy), whole, or (None, set()) when there is none."""
    from .ark_studio_config import decode_ini

    state = _state(install)
    record = _read(state / "applied.json")
    try:
        scope = record["plan"]["scope"] if record is not None else None
        if not scope or str(scope[0]).lower() != str(world_id).lower():
            return None, set()
        job = str(record["job"])
        if not __import__("re").fullmatch(r"ini-txn-[a-f0-9]{32}", job):
            return None, set()
        texts = [decode_ini((state / job / f"after-{index}").read_bytes())[0] for index in (0, 1)]
        owned = {(str(section).casefold(), str(key).casefold())
                 for entries in record.get("changes") or () for section, key, *_ in entries}
    except (OSError, KeyError, TypeError, ValueError, IndexError):
        return None, set()
    return texts, owned


def applied_lines(install, world_id):
    """({"gus": [...], "game": [...]}, server identities) from the INIs Connect last applied for ``world_id``
    on this install (studio/applied.json and its staged copy), or (None, set()) when there is none."""
    texts, owned = applied_texts(install, world_id)
    if texts is None:
        return None, set()
    return {"gus": carried_lines(texts[0]), "game": carried_lines(texts[1])}, owned


def local_only(install, world_id):
    """Applied lines that sharever.app never sent: they stay on this PC when the world moves."""
    lines, owned = applied_lines(install, world_id)
    if lines is None:
        return []
    out = []
    for line in lines["gus"] + lines["game"]:
        section, _, rest = line[1:].partition("] ")
        if (section.casefold(), rest.partition("=")[0].casefold()) not in owned:
            out.append(line)
    return out


def clean_ini_lines(value):
    """{"gus": [...], "game": [...]} from a package, or None when absent or unreadable."""
    if not isinstance(value, dict) or set(value) != {"gus", "game"}:
        return None
    if not all(isinstance(lines, list) and len(lines) <= MAX_INI_LINES
               and all(isinstance(line, str) and 0 < len(line) <= 1000 and line.startswith("[") for line in lines)
               for lines in value.values()):
        return None
    return {"gus": list(value["gus"]), "game": list(value["game"])}


def ini_check(install, world_id):
    """After this PC applied a world's settings for its first start after a save arrived: do the travelling
    lines match the last host's? Kept for Diagnostics; returns {"matched", "missing", "different"} or None."""
    record = _read(_state(install) / f"travelled-{str(world_id).lower()}.json")
    before = clean_ini_lines(record.get("iniLines")) if record is not None else None
    now, _owned = applied_lines(install, world_id)
    if before is None or now is None:
        return None

    def keyed(lines):
        result = {}
        for line in lines:
            from .ark_studio_config import row_class
            head, _, value = line.partition("=")
            kind = row_class(value)
            result.setdefault((head.casefold(), kind), []).append(value)
        return result

    had, has = keyed(before["gus"] + before["game"]), keyed(now["gus"] + now["game"])
    missing = sorted(f"{key[0]}" for key in had if key not in has)
    different = sorted(f"{key[0]}" for key in had if key in has and had[key] != has[key])
    result = {"matched": not missing and not different, "missing": missing[:20], "different": different[:20],
              "sha256": record.get("sha256")}
    try:
        _write(_state(install) / INI_CHECK.format(str(world_id).lower()), result)
    except OSError:
        log.warning("The handover check couldn’t be kept")
    if not result["matched"]:
        log.warning("After a handover %d travelling INI line(s) are missing and %d differ", len(missing),
                    len(different))
    return result


def last_ini_check(install):
    """The newest handover check on this install, or None."""
    try:
        found = sorted(_state(install).glob(INI_CHECK.format("*")), key=lambda path: path.stat().st_mtime)
    except OSError:
        return None
    return _read(found[-1]) if found else None


def ini_check_words(result):
    """("Last handover: everything matched", "success") or what didn't, for Diagnostics."""
    if not result:
        return None
    if result.get("matched"):
        return "Last handover: the world’s settings matched the last host’s", "success"
    parts = []
    if result.get("different"):
        parts.append(f"{len(result['different'])} differ")
    if result.get("missing"):
        parts.append(f"{len(result['missing'])} missing")
    names = ", ".join((result.get("different") or []) + (result.get("missing") or []))[:200]
    return f"Last handover: some settings didn’t match the last host’s ({', '.join(parts)}): {names}", "warning"


def local_only_words(install):
    """("16 lines in GameUserSettings.ini live only on this PC\n…", "warning") for the world last applied on
    this install, or None (nothing local-only, or the owner chose to keep exactly these lines here)."""
    report = local_lines(install)
    if report is None or report.silenced:
        return None
    return local_lines_words(report), "warning"


# Lines that live only on this PC (22 Dec, the owner: "what exactly, and how do I fix it?") ----------------------
# The row says how many lines, in which file, what kind of settings they are and what a friend's host would do
# without them. The owner can keep them with the world (they join the world's iniOverrides/gameIniOverrides on
# sharever.app, and from then on every host applies them) or leave them on this PC (Diagnostics stops warning
# about exactly these lines; a change warns again).
INI_FILES = ("GameUserSettings.ini", "Game.ini")
OVERRIDE_FIELDS = ("iniOverrides", "gameIniOverrides")    # the same order as INI_FILES
LOCAL_STATE = "local-lines-{}.json"
MAX_FIELD = 200_000                                        # sharever.app's limit per override field
SERVER_REFUSED = frozenset(("serverpassword", "serveradminpassword", "spectatorpassword", "rconenabled", "rconport"))
GENERIC = "these settings aren’t used"
# key (folded): (friendly words, what a host without them does)
KINDS = {
    "configoverridesupplycrateitems": ("loot tables", "crates use normal loot"),
    "configoverrideitemmaxquantity": ("stack sizes", "items stack to the normal amounts"),
    "configoverridenpcspawnentriescontainer": ("creature spawns", "creatures spawn as normal"),
    "configaddnpcspawnentriescontainer": ("added creature spawns", "the added creatures don’t spawn"),
    "configsubtractnpcspawnentriescontainer": ("removed creature spawns", "the removed creatures spawn again"),
    "configoverrideitemcraftingcosts": ("crafting costs", "items cost the normal amounts to craft"),
    "harvestresourceitemamountclassmultipliers": ("resource multipliers", "resources gather at the normal rates"),
    "overridenamedengramentries": ("engram overrides", "engrams use their normal levels and points"),
    "overrideengramentries": ("engram overrides", "engrams use their normal levels and points"),
    "engramentryautounlocks": ("engram auto-unlocks", "those engrams aren’t unlocked by themselves"),
    "npcreplacements": ("creature replacements", "those creatures aren’t replaced"),
    "dinospawnweightmultipliers": ("spawn weights", "creatures spawn as often as normal"),
    "dinoclassdamagemultipliers": ("creature damage", "creatures deal normal damage"),
    "dinoclassresistancemultipliers": ("creature resistance", "creatures take normal damage"),
    "tameddinoclassdamagemultipliers": ("tamed creature damage", "tames deal normal damage"),
    "tameddinoclassresistancemultipliers": ("tamed creature resistance", "tames take normal damage"),
    "levelexperiencerampoverrides": ("level ramps", "levels need the normal experience"),
    "overrideplayerlevelengrampoints": ("engram points per level", "levels give the normal engram points"),
    "itemstatclamps": ("item stat limits", "item stats aren’t limited"),
}
# A loot table's crate, by its class: supply crates, creature drops, fishing, beaver dams, everything else.
CRATES = (("supplycrate", "supply crate"), ("dinodropinventorycomponent", "creature drop"),
          ("fishing", "fishing"), ("beaver", "beaver dam"))
CRATE = __import__("re").compile(r'SupplyCrateClassString\s*=\s*"?([^",)]*)', __import__("re").I)


@dataclass(frozen=True)
class LocalLines:
    """The applied lines sharever.app never sent for one world, whole (never cut): ``entries`` are
    (file index, section, key, value) in file order."""
    world_id: str
    entries: tuple
    fingerprint: str
    silenced: bool = False
    secrets: tuple = ()   # names (never values) of the secret keys that stay on this PC whatever is chosen

    @property
    def count(self):
        return len(self.entries)

    @property
    def files(self):
        return tuple(INI_FILES[index] for index in (0, 1) if any(entry[0] == index for entry in self.entries))

    def lines(self):
        """"[section] key=value" for each line, in file order."""
        return [f"[{section}] {key}={value}" for _, section, key, value in self.entries]

    def size(self):
        """Bytes the lines take in their INI (UTF-8, one line each)."""
        return sum(len(f"{key}={value}\n".encode("utf-8")) for _, _section, key, value in self.entries)


def local_entries(texts, owned):
    """(file index, section, key, value) of every line in ``texts`` that travels (carried_lines' rule) and that
    sharever.app never sent (not in ``owned``): whole values, in file order. Secrets never."""
    from .ark_studio_config import Ini, row_class

    out = []
    for index, text in enumerate(texts):
        for line in Ini(text or "").lines:
            if not line.key or SECRET.search(line.key):
                continue
            key = line.key.strip()
            if line.section.casefold() in ARK_SECTIONS and row_class(line.value) is None:
                continue
            if (line.section.casefold(), key.casefold()) in owned:
                continue
            out.append((index, line.section, key, line.value.strip()))
            if len(out) >= MAX_INI_LINES:
                return out
    return out


def fingerprint(entries):
    """A hash of exactly these lines (the order in the file doesn't count)."""
    import hashlib
    rows = sorted(f"{index}\x1f{section.casefold()}\x1f{key.casefold()}\x1f{value}"
                  for index, section, key, value in entries)
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


def applied_world(install):
    """The world id Connect last applied INIs for on this install, or None."""
    record = _read(_state(install) / "applied.json")
    try:
        found = str(record["plan"]["scope"][0]).lower() if record is not None else None
    except (KeyError, TypeError, IndexError):
        return None
    return found if found is not None and world_id_ok(found) else None


# A world id becomes part of a file name: only a canonical UUID ever does (as mod_store._WORLD).
_WORLD_ID = __import__("re").compile(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}")


def world_id_ok(world_id):
    return isinstance(world_id, str) and _WORLD_ID.fullmatch(world_id.lower()) is not None


def _local_state(install, world_id):
    if not world_id_ok(str(world_id)):
        raise ValueError("not a world id")
    return _state(install) / LOCAL_STATE.format(str(world_id).lower())


def local_lines(install, world_id=None):
    """LocalLines for ``world_id`` (default: the world last applied here), or None when every applied line came
    from sharever.app. Reads the INIs: call it off the UI thread."""
    world_id = str(world_id).lower() if world_id else applied_world(install)
    if not world_id or not world_id_ok(world_id):
        return None
    texts, owned = applied_texts(install, world_id)
    if texts is None:
        return None
    entries = tuple(local_entries(texts, owned))
    if not entries:
        return None
    mark = fingerprint(entries)
    record = _read(_local_state(install, world_id))
    from .ini_safety import secret_names
    return LocalLines(world_id, entries, mark, silenced=record is not None and record.get("fingerprint") == mark,
                      secrets=tuple(secret_names(texts)[:50]))


def settle_local(install, world_id, mark, how):
    """Stop warning about exactly the lines whose fingerprint is ``mark``: ``how`` is "left" (they stay on this
    PC on purpose) or "kept" (sent to sharever.app, which owns them from the next apply). A change warns again."""
    if how not in ("left", "kept") or not isinstance(mark, str) or len(mark) != 64:
        raise ValueError("unknown choice")
    from datetime import datetime, timezone
    _write(_local_state(install, world_id), {"fingerprint": mark, "how": how,
                                             "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")})


def _plural(count, one, many=None):
    return f"{count} {one if count == 1 else (many or one + 's')}"


def crate_kinds(values):
    """"9 supply crates, 6 creature drops, 1 fishing" for loot table values, by their SupplyCrateClassString."""
    counts = {}
    for value in values:
        found = CRATE.search(value or "")
        name = (found[1] if found else "").casefold()
        kind = next((words for part, words in CRATES if part in name), "other")
        counts[kind] = counts.get(kind, 0) + 1
    order = [words for _, words in CRATES] + ["other"]
    return ", ".join(f"{counts[kind]} {kind}" if kind in ("fishing", "other") else _plural(counts[kind], kind)
                     for kind in order if kind in counts)


def local_groups(entries):
    """[(count, words, consequence)] for the lines, biggest group first: by key for ARK's own sections (with a
    friendly name for the common ones), by section for a mod's own section."""
    groups = {}
    for index, section, key, value in entries:
        if section.casefold() in ARK_SECTIONS:
            group = groups.setdefault(("key", key.lstrip("+-.!").casefold()), {"name": key.lstrip("+-.!"),
                                                                               "values": []})
        else:
            group = groups.setdefault(("section", section.casefold()), {"name": section, "values": []})
        group["values"].append(value)
    out = []
    for (kind, folded), group in groups.items():
        count, values = len(group["values"]), group["values"]
        if kind == "section":
            out.append((count, f"{count} × {group['name']} mod settings", "the mod uses its own defaults"))
            continue
        friendly, consequence = KINDS.get(folded, (None, GENERIC))
        words = f"{count} × {friendly} ({group['name']})" if friendly else f"{count} × {group['name']}"
        if folded == "configoverridesupplycrateitems":
            words += f": {crate_kinds(values)}"
        out.append((count, words, consequence))
    out.sort(key=lambda group: -group[0])
    return out


def local_lines_words(report):
    """The row's words: how many lines in which file, what they are, and what a friend's host does without
    them. Three short lines (a fourth names how many more kinds there are)."""
    files = report.files
    where = " and ".join(files)
    head = f"{_plural(report.count, 'line')} in {where} " + ("lives" if report.count == 1 else "live") + \
        " only on this PC"
    groups = local_groups(report.entries)
    shown = [words for _, words, _ in groups[:3]]
    if len(groups) > 3:
        shown.append(f"and {_plural(len(groups) - 3, 'more kind')}")
    consequences = list(dict.fromkeys(consequence for _, _, consequence in groups))
    if len(consequences) > 2 or GENERIC in consequences:
        consequences = [GENERIC]
    they = "this line isn’t" if report.count == 1 else "these lines aren’t"
    means = f"If a friend hosts this world, {they} there, so {' and '.join(consequences)}."
    return "\n".join([head, *shown, means])


def line_problem(index, section, key, value):
    """Why sharever.app (or Connect applying it on the next host) would refuse this line, or None."""
    from .ark_studio_config import Ini, _validate_raw
    from .preparation_io import PrepareError

    plain = key.lstrip("+-.!").strip().casefold()
    if plain in SERVER_REFUSED:
        return "passwords and RCON settings never go to sharever.app"
    if SECRET.search(plain) and not plain.endswith("url"):
        return "passwords, keys and tokens never leave this PC"
    if plain.endswith("url"):
        return "settings that hold a web address never go to sharever.app"
    if __import__("re").match(r"\s*https?://", value, __import__("re").I):
        return "it holds a web address"
    try:
        _validate_raw(Ini(f"[{section}]\n{key}={value}\n"), settings_file=index == 0)
    except PrepareError as error:
        text = str(error)
        if "web address" in text:
            return "it holds a web address"
        if "host-owned" in text:
            return "the host sets it itself"
        return "its value isn’t complete"
    return None


def keep_plan(entries, current, limit=MAX_FIELD):
    """What "Keep with the world" sends: {"fields": {field: merged text}, "kept": [...], "left_out":
    [(entry, why)], "already": n}. ``current`` is (iniOverrides, gameIniOverrides) as sharever.app holds them
    now; each line joins its own section there, a line already there isn't added twice, and every field stays
    within ``limit`` characters. A field with nothing to add isn't sent."""
    from .ark_studio_config import Ini, render
    from .preparation_io import PrepareError

    docs = [Ini(str(text or "")) for text in current]
    bound = [len(doc.text()) for doc in docs]   # never below the real length: measured again only near the limit
    kept, left_out, already, touched = [], [], 0, set()
    for entry in entries:
        index, section, key, value = entry
        why = line_problem(index, section, key, value)
        if why is not None:
            left_out.append((entry, why))
            continue
        doc = docs[index]
        identity = (section.casefold(), key.casefold())
        if any(line.identity == identity and line.value.strip() == value for line in doc.lines):
            already += 1
            continue
        before = list(doc.lines)
        doc.put(section, key, value, raw=f"{key}={value}")
        bound[index] += len(section) + len(key) + len(value) + 10   # the line, its end, maybe its section
        if bound[index] > limit:
            bound[index] = len(doc.text())
        if bound[index] > limit:
            doc.lines = before
            bound[index] = len(doc.text())
            left_out.append((entry, f"{INI_FILES[index]}’s lines on sharever.app would be over "
                                    f"{limit:,} characters"))
            continue
        kept.append(entry)
        touched.add(index)
    texts = [doc.text() for doc in docs]
    try:
        render(texts[0], texts[1], {}, [])   # the next host applies exactly this: it must be appliable
    except PrepareError:
        return {"fields": {}, "kept": [], "left_out": [(entry, "Connect couldn’t merge it with the world’s lines")
                                                      for entry in kept] + left_out, "already": already}
    return {"fields": {OVERRIDE_FIELDS[index]: texts[index] for index in sorted(touched)}, "kept": kept,
            "left_out": left_out, "already": already}


def size_words(size):
    """"10.5 KB" / "870 bytes"."""
    return f"{size} bytes" if size < 1024 else f"{size / 1024:.1f} KB"
