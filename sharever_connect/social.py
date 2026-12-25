"""Friends and crews on sharever.app (Connect contract 2.4, ``social/*`` and ``worlds/invite|members``).

Blocking calls; the Qt side (social_qt) runs them on a worker thread. Every reply is checked against
the schemas in contracts/connect-wire.v2.json before Connect shows any of it. Handles,
names and ids are never logged: errors carry only a code and the HTTP status.
"""

import http.client
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request

from sharever_network.backend import open_without_redirects
from collections import deque
from dataclasses import dataclass, field

from jsonschema import Draft202012Validator

from .device_protocol import _CONTRACT, REQUESTS_MINOR  # noqa: F401  (REQUESTS_MINOR for social_qt)

SOCIAL_MINOR = 4  # the site answers social/* from contract 2.4 on
PRESENCE_MINOR = 5  # friends carry presence (online, activity, world) from contract 2.5 on
TIMEOUT = 15
MAX_REPLY = 1024 * 1024   # worlds/get with two INI texts of 200,000 characters, escaped, and 200 mods
ENDPOINTS = {
    "social/friends": "SocialFriendsResponse",
    "social/friend-request": "SocialRequestResponse",
    "social/friend-respond": "SocialOkResponse",
    "social/crews": "SocialCrewsResponse",
    "social/crew-join": "SocialCrewJoinResponse",
    "worlds/invite": "SocialOkResponse",
    "worlds/members": "SocialMembersResponse",
}
_SCHEMAS = {name: Draft202012Validator(_CONTRACT["schemas"][name]) for name in set(ENDPOINTS.values())}
_REQUESTS = {path: Draft202012Validator(_CONTRACT["schemas"][_CONTRACT["endpoints"][path][0]]) for path in ENDPOINTS}

# Contract 2.6 (not in the pinned v2.2 export): start, save or stop a world from Connect, and appear offline.
_WORLD_ID = {"type": "string", "pattern": "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"}
_V26 = {
    "worlds/request": (
        {"type": "object", "additionalProperties": False, "required": ["worldId", "action", "idempotencyKey"],
         "properties": {"worldId": _WORLD_ID, "action": {"enum": ["start", "stop", "save"]},
                        "idempotencyKey": {"type": "string", "pattern": "^[A-Za-z0-9_-]{16,128}$"}}},
        {"type": "object", "required": ["ok"],
         "properties": {"ok": {"const": True}, "playRunId": _WORLD_ID, "commandId": _WORLD_ID}}),
    "presence/set": (   # 2.6 appearOffline, 2.7 hostOptOut, 0.5.0 mode (presence.py): one of them per call
        {"type": "object", "additionalProperties": False, "minProperties": 1, "maxProperties": 1,
         "properties": {"appearOffline": {"type": "boolean"}, "hostOptOut": {"type": "boolean"},
                        "mode": {"enum": ["online", "invisible", "offline"]}}},
        {"type": "object", "properties": {"appearOffline": {"type": "boolean"}, "hostOptOut": {"type": "boolean"}}}),
    # 2.7 crew hosting: make this PC the host of a crew world (after its copy here is in place).
    "worlds/claimHost": (
        {"type": "object", "additionalProperties": False, "required": ["worldId", "idempotencyKey"],
         "properties": {"worldId": _WORLD_ID, "idempotencyKey": {"type": "string", "pattern": "^[A-Za-z0-9_-]{16,128}$"},
                        "continueFromLastSave": {"type": "boolean"},
                        # 2.12: the save this PC verified in place, so the site needn't wait for a heartbeat
                        "holds": {"type": "object", "additionalProperties": False, "required": ["sha256", "sizeBytes"],
                                  "properties": {"sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                                                 "sizeBytes": {"type": "integer", "minimum": 1,
                                                               "maximum": 68719476736}}}}},
        {"type": "object", "required": ["ok", "hostEpoch"],
         "properties": {"ok": {"const": True}, "hostEpoch": {"type": "integer", "minimum": 1, "maximum": 2**53 - 1},
                        "playRunId": _WORLD_ID}}),
}
from .parity import IN_GAME, SECRET_KEYS, TRASH, V28, mod_label, repeated_mod  # noqa: E402  contract 2.8, appParity
_V26 = {**_V26, **V28, **IN_GAME, **TRASH}
for _path, (_request, _reply) in _V26.items():
    _REQUESTS[_path] = Draft202012Validator(_request)
    _SCHEMAS[_path] = Draft202012Validator(_reply)
_LATEST = Draft202012Validator({
    "type": "object", "required": ["sha256", "sizeBytes", "hostEpoch"],
    "properties": {"sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                   "sizeBytes": {"type": "integer", "minimum": 1, "maximum": 68719476736},
                   "hostEpoch": {"type": "integer", "minimum": 1, "maximum": 2**53 - 1},
                   "savedAt": {"type": "string", "maxLength": 40}}})
WORLD_ACTIONS = ("start", "stop", "save")
log = logging.getLogger(__name__)
# Once per app run and endpoint, events.jsonl says whether sharever.app's replies carry the 2.13 fields, so the live
# shape can be read from an installed Connect's own log. Only "present" or "absent": never an id, name, value or count.
contract_log = logging.getLogger("sharever_connect.contract")
_MODLIST_FIELDS = ("modlistId", "modlistRevision", "modlistSync", "modlistLatestRevision")
_FIELDS_NOTED = set()
_FIELDS_LOCK = threading.Lock()
# Crew checkpoints (2.14): while sharever.app takes them, the same once-per-run line says whether worlds/list and
# worlds/get carry the optional "checkpoint" field. Before that nothing is logged about it.
_CHECKPOINT_WATCH = [False]


def watch_checkpoints(on):
    """Crew checkpoints are on (2.14): note_fields also says whether "checkpoint" came."""
    _CHECKPOINT_WATCH[0] = bool(on)


def note_once(key, words):
    """One line on the contract log, once per run for ``key``. ``words`` never hold a value from a reply: only
    a route's name and a fixed word (present, absent, ok, a status class)."""
    with _FIELDS_LOCK:
        if key in _FIELDS_NOTED:
            return False
        _FIELDS_NOTED.add(key)
    contract_log.info("%s", words)
    return True


def note_fields(path, doc):
    """Log once per run whether a worlds/list, worlds/get or devices/list reply carries its 2.13 fields. A reply
    with no entries tells nothing and waits for the next one."""
    if _CHECKPOINT_WATCH[0] and path in ("worlds/list", "worlds/get"):
        _note_checkpoint(path, doc)
    if path == "worlds/list":
        items, keys, words = (doc or {}).get("worlds"), _MODLIST_FIELDS, "worlds/list fields: modlist link"
    elif path == "worlds/get":
        items, keys, words = [doc], _MODLIST_FIELDS, "worlds/get fields: modlist link"
    elif path == "devices/list":
        items, keys, words = (doc or {}).get("devices"), ("linkedAt",), "devices/list: linkedAt"
    else:
        return
    items = [item for item in (items or ()) if isinstance(item, dict)]
    if not items:
        return
    with _FIELDS_LOCK:
        if path in _FIELDS_NOTED:
            return
        _FIELDS_NOTED.add(path)
    present = any(all(key in item for key in keys) for item in items)
    contract_log.info("%s %s", words, "present" if present else "absent")


def _note_checkpoint(path, doc):
    items = (doc or {}).get("worlds") if path == "worlds/list" else [doc]
    items = [item for item in (items or ()) if isinstance(item, dict)]
    if not items:
        return
    with _FIELDS_LOCK:
        if path + " checkpoint" in _FIELDS_NOTED:
            return
        _FIELDS_NOTED.add(path + " checkpoint")
    present = any("checkpoint" in item for item in items)
    contract_log.info("%s fields: checkpoint %s", path, "present" if present else "absent")
    if path == "worlds/get":   # 2.14: a continue from neither save is noted for the owner
        rollback = any("lastRollback" in item for item in items)
        contract_log.info("worlds/get fields: lastRollback %s", "present" if rollback else "absent")


_MINOR_NOTED = [False]


def note_minor(minor):
    """Once per run: the contractMinor the first heartbeat answered (a small number, nothing else)."""
    with _FIELDS_LOCK:
        if _MINOR_NOTED[0]:
            return
        _MINOR_NOTED[0] = True
    contract_log.info("heartbeat: contractMinor %s", minor if type(minor) is int and 0 <= minor < 1000 else "missing")


_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_INVITE_CODE = re.compile(r"[0-9a-fA-F]{32}")
_HANDLE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")


class SocialError(Exception):
    """A failed social call: ``code`` (the site's error word, "network" or "bad_answer") and the HTTP status."""

    def __init__(self, code, status=None, latest=None, reason=None, waiting_for=None, answer=None, *,
                 refused=None):
        super().__init__(code)
        self.code = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code) else "server_error"
        self.status = status if type(status) is int else None
        # invalid_request: what was refused, by name only. ``refused`` is Connect's own check before sending
        # (field, why, keys); a 400 from sharever.app may carry {field, reason, keys} (all optional).
        self.local = refused is not None
        raw = answer if isinstance(answer, dict) and refused is None else {}
        field, why, keys = refused if refused is not None else (raw.get("field"), raw.get("reason"), raw.get("keys"))
        self.field = field if isinstance(field, str) and _FIELD.fullmatch(field) else None
        self.why = why if isinstance(why, str) and re.fullmatch(r"[A-Za-z_]{1,40}", why) else None
        self.keys = tuple(key for key in (plain(key, SETTING_KEY_MAX) for key in keys[:REFUSED_KEYS_MAX]
                                          if isinstance(key, str) and len(key) <= SETTING_KEY_MAX) if key) \
            if isinstance(keys, (list, tuple)) else ()
        # needs_latest_save (2.7): the world's latest save {"sha256", "sizeBytes", "hostEpoch", "savedAt"}
        self.latest = latest if _LATEST.is_valid(latest) else None
        # conflict (2.9, additive): "busy" while another start or stop runs, "active" while it runs elsewhere
        # final_save_pending (2.12): the host that stopped is still sending its final save
        # stuck (2.13): a start that never finished holds the world (TEST2)
        # final_save_unconfirmed (older 2.13 shape): like stuck + detail final_save_unconfirmed
        self.reason = reason if reason in ("busy", "active", "final_save_pending", "stuck",
                                           "final_save_unconfirmed") else None
        waiting_for = waiting_for if isinstance(waiting_for, dict) else {}
        name, device_id = waiting_for.get("name"), waiting_for.get("deviceId")
        self.waiting_for = plain(name, 40) if isinstance(name, str) and name.strip() else None
        self.waiting_for_id = device_id if isinstance(device_id, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}",
                                                                                       device_id) else None
        # stuck (2.13): whose PC holds the world, whether it may be cleared, and why
        # (detail "final_save_unconfirmed": that PC's final save never reached sharever.app)
        answer = answer if isinstance(answer, dict) else {}
        self.answer = answer   # the site's whole error answer: mods_post reads its fields (retryAfterSec, limit…)
        since = answer.get("since")
        self.since = since if isinstance(since, str) and 0 < len(since) <= 40 else None
        device = answer.get("deviceName")
        self.device_name = (plain(device, 40) if isinstance(device, str) and device.strip() else None) or (
            self.waiting_for if self.reason == "final_save_unconfirmed" else None)
        self.clearable = answer.get("clearable") is True or self.reason == "final_save_unconfirmed"
        self.detail = ("final_save_unconfirmed" if self.reason == "final_save_unconfirmed" else
                       answer.get("detail") if answer.get("detail") in ("final_save_unconfirmed",) else None)


# A refused request, in plain words ---------------------------------------------------------------------------
_FIELD = re.compile(r"[A-Za-z0-9_.\[\]<>-]{1,120}")
SETTING_KEY_MAX = 160
REFUSED_KEYS_MAX = 20
SECRETS_STAY = "Passwords and RCON settings stay on this PC."
NO_URLS = "Settings ending in URL can’t be saved on Sharever."
NO_ADDRESSES = "Settings with a web address can’t be saved on Sharever."
KEYS_NAMED = 3   # of the settings an answer names, so many are said
_INI_FILES = {"iniOverrides": "GameUserSettings.ini", "gameIniOverrides": "Game.ini"}
_TOO_BIG = ("too_large", "too_big", "maxLength", "maxItems")
# field -> what the sentence names, after "sharever.app didn’t accept" or "Connect couldn’t send"
_REFUSED_THINGS = {
    "mapId": "that map. Pick another map.",
    "launch": "the launch options. Check them and try again.",
    "preset": "that play style. Pick another one.",
    "config": "this world’s settings. Check them and try again.",
    "name": "that name. Use 1 to 60 characters.",
    "confirmName": "that name. Type the world’s name as it is shown.",
    "crewId": "that crew. Pick a crew, or another way to play.",
    "privacy": "that choice of who can play. Pick another one.",
    "message": "that message. Keep it to one line, without the | character.",
    "expectedRevision": "that change. Refresh and try again.",
}


def setting_label(key):
    """The words Connect shows for a setting key (the catalog's label), or the key itself when it isn't known."""
    key = plain(key, SETTING_KEY_MAX)
    try:
        from .ark_catalog import catalog
        known = {name.casefold(): item for name, item in catalog().settings.items()}
    except (OSError, ValueError, KeyError):
        known = {}
    setting = known.get(key.casefold())
    return plain(getattr(setting, "label", None) or key, 80)


def _path_text(parts):
    """A JSON path for the log and the words: keys and places only, odd characters replaced."""
    return ".".join(re.sub(r"[^A-Za-z0-9_\[\]<>-]", "?", str(part))[:SETTING_KEY_MAX] for part in parts)[:120]


def request_problem(validator, body):
    """(field, schema keyword, keys) for the first thing in ``body`` that ``validator`` refuses, or None. Names
    only: the JSON path of what failed, the schema keyword it failed, and the setting keys involved; never a
    value."""
    errors = sorted(validator.iter_errors(body), key=lambda error: (-len(error.absolute_path),
                                                                    [str(part) for part in error.absolute_path]))
    if not errors:
        return None
    error = errors[0]
    parts, keyword, keys = list(error.absolute_path), str(error.validator), ()
    schema_path = [str(part) for part in error.absolute_schema_path]
    if "propertyNames" in schema_path:          # a key itself is refused: error.instance is that key, a name
        keys = (str(error.instance)[:SETTING_KEY_MAX],)
    elif keyword == "required" and isinstance(error.instance, dict):
        missing = [name for name in error.validator_value if name not in error.instance]
        parts += missing[:1]                     # mods.3.label, crewId: names from the schema
    elif keyword == "additionalProperties" and isinstance(error.instance, dict):
        known = error.schema.get("properties", {})
        parts += [name for name in error.instance if name not in known][:1]
    elif keyword == "not" and "else" in schema_path:
        parts += ["crewId"]                      # a crew named for a world that isn't a crew world
    if parts[:1] == ["settings"] and len(parts) > 1 and not keys:
        keys, parts = (str(parts[1])[:SETTING_KEY_MAX],), parts[:1]
    return _path_text(parts) or "body", keyword, keys


def _with_names(words, keys):
    """``words`` with the settings the answer names, by name only: "…stay on this PC: ServerPassword."."""
    names = [re.sub(r"[^\w .:\[\]/+-]", "", plain(key.split("=", 1)[0], 60)).strip()
             for key in keys or () if isinstance(key, str)]
    names = list(dict.fromkeys(filter(None, names)))
    if not names:
        return words
    more = f" and {len(names) - KEYS_NAMED} more" if len(names) > KEYS_NAMED else ""
    return f"{words[:-1]}: {', '.join(names[:KEYS_NAMED])}{more}."


def refusal_words(error):
    """Plain words for a request that was refused with a named field (by Connect before sending, or by
    sharever.app in a 400), or None: then the general line is said."""
    if getattr(error, "code", None) != "invalid_request":
        return None
    field, why, keys = getattr(error, "field", None), getattr(error, "why", None), getattr(error, "keys", ())
    if why == "forbidden_key":
        return _with_names(SECRETS_STAY, keys)
    if why == "remote_url":
        named = [key.split("=", 1)[0].strip().casefold() for key in keys or () if isinstance(key, str)]
        return _with_names(NO_URLS if all(key.endswith("url") for key in named) else NO_ADDRESSES, keys)
    if not field:
        return None
    who = "Connect couldn’t send" if getattr(error, "local", False) else "Sharever didn’t accept"
    parts = field.split(".")
    head = parts[0]
    if head == "settings":
        names = list(keys) or ([".".join(parts[1:])] if len(parts) > 1 else [])
        labels = list(dict.fromkeys(setting_label(name) for name in names))
        if not labels:
            return f"{who} this world’s settings. Check the values and try again."
        if len(labels) == 1:
            return f"{who} the setting ‘{labels[0]}’. Remove it or change it."
        shown = ", ".join(f"‘{name}’" for name in labels[:3])
        more = f" and {len(labels) - 3} more" if len(labels) > 3 else ""
        return f"{who} the settings {shown}{more}. Remove them or change them."
    if head == "mods":
        place = int(parts[1]) + 1 if len(parts) > 1 and parts[1].isdigit() and len(parts[1]) <= 3 else None
        part = parts[2] if len(parts) > 2 else ""
        if place and part == "label":
            return f"{who} the mod list: mod {place} has no name."
        if place and part == "id":
            return f"{who} the mod list: mod {place} has no Workshop ID."
        if place and why == "duplicate":
            return f"{who} the mod list: mod {place} is in it twice."
        if why in _TOO_BIG:
            return f"{who} the mod list: it has more than 200 mods."
        if place:
            return f"{who} the mod list: check mod {place}."
        return f"{who} the mod list. Check it and try again."
    if head in _INI_FILES:
        if why in _TOO_BIG:
            return f"The extra {_INI_FILES[head]} lines are too long to keep on Sharever."
        return f"{who} the extra {_INI_FILES[head]} lines. Check them and try again."
    if head == "mapId" and why == "unknown_map":
        return "Sharever doesn’t know that map. Pick another map."
    if head in _REFUSED_THINGS:
        return f"{who} {_REFUSED_THINGS[head]}"
    if getattr(error, "local", False):   # Connect's own check, and nothing above names it: never the general line
        return "Connect couldn’t send that. Updating Connect may help."
    return None


MESSAGES = {
    "unauthorized": "This PC is signed out of Sharever. Sign in again.",
    "already_friends": "You’re already friends.",
    "not_found": "Nobody on Sharever has that name.",
    "forbidden": "Choose your own name first, so friends can find you.",
    "conflict": "That changed on Sharever a moment ago. Refresh and try again.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
    "network": "Couldn’t reach Sharever. Check your internet connection.",
    "bad_answer": "Sharever sent an answer Connect couldn’t read. Updating Connect may help.",
    "invalid_request": "Sharever didn’t accept that. Check it and try again.",
    "too_big": "That’s too big for Sharever right now, so nothing changed.",
}


def drop_unreadable(schema, doc, where=""):
    """``doc`` without the list entries that don't match ``schema`` (one odd friend or crew member
    shouldn't hide the whole page). Nested lists are pruned first. Logs only how many were dropped."""
    if not isinstance(doc, dict) or not isinstance(schema, dict):
        return doc
    doc = dict(doc)
    for key, sub in (schema.get("properties") or {}).items():
        items = sub.get("items") if isinstance(sub, dict) and sub.get("type") == "array" else None
        if not isinstance(items, dict) or not isinstance(doc.get(key), list):
            continue
        check = Draft202012Validator(items)
        kept = []
        for item in doc[key]:
            item = drop_unreadable(items, item, f"{where}{key}.")
            if check.is_valid(item):
                kept.append(item)
        if len(kept) != len(doc[key]):
            log.warning("Dropped %d unreadable %s entries from a Sharever answer", len(doc[key]) - len(kept),
                        where + key)
        doc[key] = kept
    return doc


def _plain_mods(doc):
    """A worlds/get reply whose mods hold only what Connect knows: a field sharever.app adds later is left aside,
    never the mod itself (a save would drop it from the world)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("mods"), list):
        return doc
    mods = []
    for item in doc["mods"]:
        if isinstance(item, dict):
            item = {key: value for key, value in item.items() if key in ("id", "label", "enabled")}
            if isinstance(item.get("label"), str):
                item["label"] = item["label"][:80]
        mods.append(item)
    return {**doc, "mods": mods}


# What sharever.app says about a Steam collection's link, as its reason or its code (worlds/ and modlists/collection)
COLLECTION_REFUSED = {
    "not_a_public_collection": "That isn’t a public Steam collection. Open it in Steam, set it to public, then try "
                               "again.",
    "wrong_game": "That collection isn’t for ARK: Survival Evolved.",
    "steam_unavailable": "Steam didn’t answer, so the link couldn’t be checked. Try again in a few minutes."}


def collection_refused(error):
    """The words for a refused collection link (SocialError or mods_api.ModsError), or None."""
    return next((COLLECTION_REFUSED[word] for word in (getattr(error, "why", None), getattr(error, "reason", None),
                                                       getattr(error, "code", None)) if word in COLLECTION_REFUSED), None)


def message(error, action="", overrides=None):
    """What to tell the player about a SocialError (or any other failure). ``overrides`` maps codes
    whose meaning depends on the call (forbidden on an invite is not about handles)."""
    code = getattr(error, "code", "server_error")
    words = collection_refused(error) or refusal_words(error)   # one that names what was refused says so
    if words:
        return words
    if overrides and code in overrides:
        return overrides[code]
    if code in MESSAGES:
        return MESSAGES[code]
    status = getattr(error, "status", None)
    suffix = f" (error {status})" if status else ""
    return f"Sharever couldn’t {action or 'do that'} right now{suffix}. Try again in a moment."


def _odd_mod_ids(mods):
    """True when a list of mods names an id that isn't a whole Workshop id ("731604991\n" passes the contract's
    pattern, which is a search: 0.5.0 checks it whole)."""
    from .mods_api import workshop_id
    return isinstance(mods, list) and any(isinstance(item, dict) and "id" in item and workshop_id(item["id"]) is None
                                          for item in mods)


def _strict_mods(doc, depth=0):
    """``doc`` (a parity reply) with every "mods" entry whose id isn't a whole Workshop id left out."""
    if depth > 4:
        return doc
    if isinstance(doc, dict):
        for key, value in doc.items():
            if key == "mods" and _odd_mod_ids(value):
                from .mods_api import workshop_id
                log.info("A reply named a mod id that isn't one: left out")
                doc[key] = [item for item in value if not (isinstance(item, dict) and "id" in item
                                                           and workshop_id(item["id"]) is None)]
            else:
                _strict_mods(value, depth + 1)
    elif isinstance(doc, list):
        for item in doc:
            _strict_mods(item, depth + 1)
    return doc


def plain(value, limit=60):
    """Display text from the site: one line, no control or direction characters, at most ``limit``."""
    if not isinstance(value, str):
        return ""
    return _CONTROL.sub("", " ".join(value.split())).strip()[:limit]


def handle_text(value):
    """A handle typed by the player, without a leading @, or None when it can't be one."""
    if not isinstance(value, str):
        return None
    value = value.strip().removeprefix("@").strip()
    return value if _HANDLE.fullmatch(value) else None


ACTIVITY = {"idle": "Online", "preparing": "Getting their PC ready", "starting": "Starting a world",
            "hosting": "Hosting", "playing": "Playing", "connected": "Online"}


NOT_KNOWN = "Not known right now"


@dataclass(frozen=True)
class Presence:
    """What a friend is doing on Sharever right now (contract 2.5). Plain text only."""
    online: bool = False
    last_seen: str = ""
    activity: str = ""
    world_id: str = ""
    world_name: str = ""
    running: bool = False
    can_join: bool = False
    password: bool = False   # the world asks for a password in ARK; Connect never sees it
    known: bool = True       # False: sharever.app hasn't answered for a while (FriendsFeed.friends)

    @classmethod
    def read(cls, item):
        if not isinstance(item, dict):
            return None
        world = item.get("world") if isinstance(item.get("world"), dict) else {}
        activity = item.get("activity")
        if activity == "playing" and world and world.get("running") is not True:
            activity = "idle"   # nobody plays in a world that doesn't run: the site's word about it is an old one
        elif activity == "playing" and world.get("playing") is not True:
            activity = "connected"   # an open connection, which stays after ARK is closed: only their own PC knows more
        return cls(item.get("online") is True, plain(item.get("lastSeenAt"), 40),
                   activity if activity in ACTIVITY else "", (world.get("worldId") or "").lower(),
                   plain(world.get("name")), world.get("running") is True, world.get("canJoin") is True,
                   world.get("passwordProtected") is True)

    @property
    def seen_online(self):
        """True, False, or None while it isn't known: what the dot on a person's picture shows."""
        return self.online if self.known else None

    def text(self):
        """"Hosting Crew Ragnarok", "Playing in TestWorld", "Online", "Offline" or "Not known right now"."""
        if not self.known:
            return NOT_KNOWN
        if not self.online:
            return "Offline"
        words = ACTIVITY.get(self.activity, "Online")
        if self.world_name and self.activity in ("hosting", "starting"):
            return f"{words} {self.world_name}" if self.activity == "hosting" else f"Starting {self.world_name}"
        if self.world_name and self.activity == "playing":
            return f"Playing in {self.world_name}"
        if self.world_name and self.activity == "connected":
            return f"Connected to {self.world_name}"
        return words


@dataclass(frozen=True)
class Person:
    user_id: str
    name: str
    handle: str = ""
    role: str = ""
    can_host: bool = False
    request_id: str = ""
    created_at: str = ""
    presence: Presence | None = None

    @property
    def label(self):
        return self.name or (f"@{self.handle}" if self.handle else "Sharever player")

    @property
    def tag(self):
        return f"@{self.handle}" if self.handle else ""

    @classmethod
    def read(cls, item):
        return cls(item["userId"].lower(), plain(item.get("displayName")), plain(item.get("handle"), 40),
                   plain(item.get("role"), 20), item.get("canHost") is True,
                   (item.get("requestId") or "").lower(), plain(item.get("createdAt"), 40),
                   Presence.read(item.get("presence")))


@dataclass(frozen=True)
class Crew:
    crew_id: str
    name: str
    role: str
    members: tuple = ()
    worlds: tuple = ()   # (worldId, name)


class CrewList(tuple):
    """The crews of social/crews. ``whole``: False when a crew or a world in the answer couldn't be read and was left
    out: good enough to show, not to decide a leave on."""

    whole = True


class WorldList(dict):
    """The answer of worlds/list. ``whole``: False when a world in it couldn't be read and was left out: good enough
    to show, not to say that a world it doesn't name is gone."""

    whole = True


@dataclass(frozen=True)
class Friends:
    friends: tuple = ()
    incoming: tuple = ()
    outgoing: tuple = ()


@dataclass(frozen=True)
class Members:
    privacy: str = ""
    crew_id: str = ""
    crew_name: str = ""
    members: tuple = field(default_factory=tuple)


PRIVACY = {"private": "Only you", "crew": "Your crew", "friends": "Invited friends", "invite": "Invited friends",
           "invite_only": "Invited friends", "public": "Anyone with the link"}


def privacy_text(value):
    return PRIVACY.get(value, value.replace("_", " ").capitalize() if value else "Unknown")


def _reply_hint(raw):
    """What a probe reply was, for the log: a short JSON error word, or the first 60 characters of anything
    else (an HTML page means a wrong path). Never the request, never a token."""
    try:
        doc = json.loads(raw or b"{}")
    except ValueError:
        doc = None
    if isinstance(doc, dict):
        # The error word, and on a server error the step that failed and its database code (no IDs in them).
        words = [doc.get("error"), doc.get("reason")]
        words += [f"{key}={doc[key]}" for key in ("step", "code") if isinstance(doc.get(key), str)]
        words = [w for w in words if isinstance(w, str) and 0 < len(w) <= 40 and w.isprintable()]
        return " ".join(words) or "json"
    text = bytes(raw[:200]).decode("utf-8", "replace")
    return repr("".join(c if c.isprintable() else " " for c in text)[:60])


# Calls that only read: asked once more when the connection breaks, and allowed beside others (social_qt).
READS = frozenset({"social/friends", "social/crews", "social/blocked", "social/search", "account/profile", "worlds/list",
                   "worlds/get", "worlds/members", "worlds/snapshots", "worlds/deleted", "devices/list"})
RETRY_WITHIN = 3      # seconds: a read that took longer to fail isn't asked again (the player waits already)
# sharever.app counts these together, per PC and minute; every other call of the 2.8 table is in "parity".
SOCIAL_BUCKET = frozenset({"social/friends", "social/crews", "social/friend-request", "social/friend-respond",
                           "social/crew-join", "worlds/invite", "worlds/members"})
BUCKET_MAX = 30
BUCKET_KEPT = 10      # of those, kept free for what the player presses


class SocialClient:
    """``token()`` returns the device token or None; ``opener`` is urllib's (a fake in tests)."""

    def __init__(self, base_url, token, opener=open_without_redirects, timeout=TIMEOUT):
        self.base = base_url.rstrip("/") + "/api/public/connect/v1/"
        self.token, self.opener, self.timeout = token, opener, timeout
        self._mine = threading.local()   # .partial: this thread's last answer had entries that were left out
        self.sent = {"social": deque(maxlen=BUCKET_MAX), "parity": deque(maxlen=BUCKET_MAX)}   # when, per bucket

    def room(self, bucket):
        """Whether a read nobody pressed for may go now: it never uses up the calls the player's own next click
        needs ("Too many requests" after pressing Add friend)."""
        since = time.monotonic() - 60
        return sum(1 for at in tuple(self.sent[bucket]) if at > since) < BUCKET_MAX - BUCKET_KEPT

    def _open(self, request, path):
        """The answer; a read whose connection broke goes once more on a new one. A change never does: it may
        have arrived."""
        started = time.monotonic()
        self.sent["social" if path in SOCIAL_BUCKET else "parity"].append(started)
        try:
            return self.opener(request, timeout=self.timeout)
        except urllib.error.HTTPError:
            raise
        except (OSError, http.client.HTTPException):
            if path not in READS or time.monotonic() - started > RETRY_WITHIN:
                raise
            log.info("%s: the connection broke, asked once more", path)
            return self.opener(request, timeout=self.timeout)

    def _post(self, path, body):
        try:
            token = self.token()
        except Exception:
            token = None
        if not isinstance(token, str) or not token:
            raise SocialError("unauthorized")
        problem = request_problem(_REQUESTS[path], body)
        if problem is not None:
            # Never sent. The log names the place and the rule, never a value.
            log.info("%s not sent: %s fails %s%s", path, problem[0], problem[1],
                     f" ({', '.join(_path_text([key]) for key in problem[2])})" if problem[2] else "")
            raise SocialError("invalid_request", refused=problem)
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "Authorization": f"Device {token}"})
        try:
            with self._open(request, path) as response:
                status, raw = response.status, response.read(MAX_REPLY + 1)
        except urllib.error.HTTPError as error:
            try:
                doc = json.loads(error.read(4096) or b"{}")
                code = doc.get("error") if isinstance(doc, dict) else None
            except (ValueError, OSError):
                doc, code = None, None
            log.info("%s %s %s", path, error.code, code if isinstance(code, str) and len(code) <= 40 else "error")
            if error.code in (401, 429):   # whatever the reason given (revoked, unknown device, rate limit)
                code = "unauthorized" if error.code == 401 else "rate_limited"
            elif error.code == 413:   # the site says only invalid_request: the whole request was too long for it
                code = "too_big"
            # 410: a crew invite code older than 7 days (server batch, 20 Dec), with or without a body.
            refusal = SocialError(code or {403: "forbidden", 404: "not_found", 409: "conflict", 410: "expired"}.get(
                error.code, "server_error"), error.code, doc.get("latest") if isinstance(doc, dict) else None,
                doc.get("reason") if isinstance(doc, dict) else None,
                doc.get("waitingFor") if isinstance(doc, dict) else None,
                answer=doc if isinstance(doc, dict) else None)
            if refusal.code == "invalid_request" and (refusal.field or refusal.why):
                # what sharever.app refused, by name: the field, the reason and how many keys (never a value)
                log.info("%s refused: field %s, reason %s, keys %d", path, refusal.field or "-", refusal.why or "-",
                         len(refusal.keys))
            raise refusal from None
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            raise SocialError("network") from None
        log.info("%s %s ok", path, status)
        try:
            if len(raw) > MAX_REPLY:
                raise ValueError
            doc = json.loads(raw or b"{}")
        except ValueError:
            raise SocialError("bad_answer", status) from None
        if isinstance(doc, dict) and doc.get("error"):
            raise SocialError(str(doc["error"]), status, doc.get("latest"), doc.get("reason"), doc.get("waitingFor"),
                              answer=doc)
        sent = None
        if path == "worlds/get":
            doc = _plain_mods(doc)
            sent = doc.get("mods") if isinstance(doc, dict) else None
        schema = _SCHEMAS[ENDPOINTS.get(path, path)]   # 2.6 paths keep their reply schema under the path
        partial = self._mine.partial = not schema.is_valid(doc)
        if partial:
            doc = drop_unreadable(schema.schema, doc)
        if not schema.is_valid(doc):
            raise SocialError("bad_answer", status)
        if isinstance(sent, list) and (len(doc.get("mods") or ()) != len(sent) or _odd_mod_ids(sent)):
            # A list with a mod missing is no list: written back, that mod would be gone from the world.
            log.warning("A world's mods can't all be read: none are shown or changed")
            del doc["mods"]
        if path == "worlds/list":
            doc = WorldList(doc)
            doc.whole = not partial   # not self.partial: another thread's answer may have come in between
        return doc

    def friends(self):
        doc = self._post("social/friends", {})
        return Friends(*(tuple(Person.read(item) for item in doc[key]) for key in ("friends", "incoming", "outgoing")))

    def request_friend(self, handle):
        handle = handle_text(handle)
        if handle is None:
            raise SocialError("invalid_request")
        return self._post("social/friend-request", {"handle": handle})["requestId"].lower()

    def respond(self, request_id, accept):
        if not isinstance(request_id, str) or not _UUID.fullmatch(request_id):
            raise SocialError("invalid_request")
        self._post("social/friend-respond", {"requestId": request_id, "accept": bool(accept)})

    def crews(self):
        doc = self._post("social/crews", {})
        crews = CrewList(Crew(item["crewId"].lower(), plain(item["name"]), plain(item.get("role"), 20),
                              tuple(Person.read(member) for member in item["members"]),
                              tuple((world["worldId"].lower(), plain(world["name"])) for world in item["worlds"]))
                         for item in doc["crews"])
        crews.whole = not getattr(self._mine, "partial", False)
        return crews

    def join_crew(self, code):
        code = code.strip() if isinstance(code, str) else ""
        if not _INVITE_CODE.fullmatch(code):
            raise SocialError("invalid_request")
        doc = self._post("social/crew-join", {"inviteCode": code.lower()})
        return doc["crewId"].lower(), plain(doc["name"])

    def invite(self, world_id, user_id):
        if not all(isinstance(value, str) and _UUID.fullmatch(value) for value in (world_id, user_id)):
            raise SocialError("invalid_request")
        self._post("worlds/invite", {"worldId": world_id, "userId": user_id})

    def request_world(self, world_id, action, key):
        """Ask sharever.app to start, save or stop a world (2.6). Returns the playRunId or commandId.
        The same ``key`` again returns the same request instead of a second one."""
        if not isinstance(world_id, str) or not _UUID.fullmatch(world_id) or action not in WORLD_ACTIONS:
            raise SocialError("invalid_request")
        doc = self._post("worlds/request", {"worldId": world_id.lower(), "action": action, "idempotencyKey": key})
        return (doc.get("playRunId") or doc.get("commandId") or "").lower()

    def set_appear_offline(self, value):
        """Appear offline to friends (2.6), or not. Returns what sharever.app now has."""
        doc = self._post("presence/set", {"appearOffline": bool(value)})
        if type(doc.get("appearOffline")) is not bool:
            raise SocialError("bad_answer")
        return doc["appearOffline"]

    def set_presence_mode(self, mode):
        """Online, Invisible or Offline (0.5.0, presence.py): only while the heartbeat says the site has the
        modes. Returns the mode sharever.app now keeps."""
        from .mods_api import ModsError, presence_body, presence_mode
        try:
            body = presence_body(mode)
        except ModsError:
            raise SocialError("invalid_request") from None
        doc = self._post("presence/set", body)
        # the site answers a mode with the mode it keeps (0078): an answer with only appearOffline would show
        # Invisible as Online until the next heartbeat (22 Dec review)
        if doc.get("mode", doc.get("presenceMode")) is None:
            raise SocialError("bad_answer")
        kept = presence_mode(doc)
        if kept is None:
            raise SocialError("bad_answer")
        return kept

    def set_host_opt_out(self, value):
        """Keep crew worlds from being hosted on this player's PCs (2.7), or allow it again."""
        doc = self._post("presence/set", {"hostOptOut": bool(value)})
        return doc["hostOptOut"] if type(doc.get("hostOptOut")) is bool else bool(value)

    def claim_host(self, world_id, key, continue_from_last=False, holds=None):
        """Make this PC the host of a crew world (2.7). Returns the new host epoch. ``holds`` (2.12):
        {"sha256", "sizeBytes"} of the save this PC verified in place."""
        if not isinstance(world_id, str) or not _UUID.fullmatch(world_id):
            raise SocialError("invalid_request")
        body = {"worldId": world_id.lower(), "idempotencyKey": key}
        if continue_from_last:
            body["continueFromLastSave"] = True
        if holds:
            body["holds"] = {"sha256": str(holds["sha256"]).lower(), "sizeBytes": holds["sizeBytes"]}
        return self._post("worlds/claimHost", body)["hostEpoch"]

    def probe_features(self):
        """("yes", role) | ("no", None) | ("unknown", None): whether sharever.app has the reports/mods/INI
        override release (server batch, 20 Dec). reports/role with {} writes nothing: 404 before the release is
        published, 200 {"role": "player"|"admin"} after. Anything else is unknown: ask again later."""
        try:
            token = self.token()
        except Exception:
            token = None
        if not isinstance(token, str) or not token:
            return None, None   # not connected yet: nothing was asked (server_features asks again)
        request = urllib.request.Request(
            self.base + "reports/role", data=b"{}", method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "Authorization": f"Device {token}"})
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status, raw = response.status, response.read(4097)
        except urllib.error.HTTPError as error:
            try:
                body = error.read(4096)
            except OSError:
                body = b""
            log.info("reports/role answered %s %s", error.code, _reply_hint(body))
            return ("no", None) if error.code == 404 else ("unknown", None)
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as error:
            log.info("reports/role not reached: %s", type(error).__name__)
            return "unknown", None
        try:
            doc = json.loads(raw) if status == 200 and len(raw) <= 4096 else None
        except ValueError:
            doc = None
        role = doc.get("role") if isinstance(doc, dict) else None
        if role not in ("player", "admin"):
            log.info("reports/role answered %s without a role: %s", status, _reply_hint(raw))
            return "unknown", None
        return "yes", role

    # Routes of the 21 Dec release (mods/*, roadmap/*): each has its own probe, so one route's trouble on the
    # server (reports/role answered 500 for a day) never turns another off.
    # 0.5.0 (mods_api.ROUTES): shared mod lists, the world's list, Mod Doctor and the pack builder; probed by
    # reading this account's own lists (a read: nothing is created).
    from .mods_api import LIMITS_ROUTE as _LIMITS_ROUTE   # today's AI allowance (free; probed)
    from .mods_api import ADMIN_ROUTES as _MODERATION_ROUTES   # an admin's list review (0078 admin routes)
    from .mods_api import ROUTES as _MODS_ROUTES
    ROUTES = ("live/topic", "live/leave", "worlds/deleted", "mods/search", "mods/lookup", "roadmap/list", "roadmap/vote") + _MODS_ROUTES + _MODERATION_ROUTES \
        + (_LIMITS_ROUTE,)
    PROBES = {"mods": ("mods/lookup", {"gameId": "ark_se", "ids": ["839162288"]}), "roadmap": ("roadmap/list", {}),
              "modlists": ("modlists/list", {"scope": "mine", "gameId": "ark_se", "page": 1}),
              "trash": ("worlds/deleted", {})}   # 7 days to bring a deleted world back (0.5.6)
    SENT_LIMITS = {"modlists/save": 450_000, "modlists/picture": 170_000, "mods/doctor": 65_536, "mods/build": 65_536}
    SENT_LIMIT = 16_384
    # The AI routes wait on a model: an answer can take far longer than a social call (22 Dec review).
    SLOW_ROUTES = {"mods/doctor": 90, "mods/build": 90, "mods/research": 90, "mods/describe": 60}

    def route(self, path, body, limit=MAX_REPLY):
        """One call to a route in ROUTES: the reply as a dict, or SocialError with the site's error word and the
        HTTP status (a server error logs its step and database code, never anything else)."""
        if path not in self.ROUTES:
            raise SocialError("invalid_request")
        try:
            token = self.token()
        except Exception:
            token = None
        if not isinstance(token, str) or not token:
            raise SocialError("unauthorized")
        # UTF-8 as it is: escaping made every non-Latin letter six bytes, so a check in another alphabet hit
        # the size limit long before the server would have (22 Dec review)
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if len(data) > self.SENT_LIMITS.get(path, self.SENT_LIMIT):
            raise SocialError("payload_too_large")
        request = urllib.request.Request(
            self.base + path, data=data, method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "Authorization": f"Device {token}"})
        timeout = max(self.timeout, self.SLOW_ROUTES.get(path, 0)) if self.timeout else self.timeout
        try:
            with self.opener(request, timeout=timeout) as response:
                status, raw = response.status, response.read(limit + 1)
        except urllib.error.HTTPError as error:
            try:
                body = error.read(4096)
            except (OSError, http.client.HTTPException):
                body = b""
            log.info("%s answered %s %s", path, error.code, _reply_hint(body))
            try:
                doc = json.loads(body or b"{}")
            except ValueError:
                doc = None
            code = doc.get("error") if isinstance(doc, dict) else None
            if error.code in (401, 429):
                code = "unauthorized" if error.code == 401 else "rate_limited"
            elif error.code == 413 and code == "invalid_request":
                code = "payload_too_large"
            raise SocialError(code or {404: "not_found"}.get(error.code, "server_error"), error.code,
                              answer=doc if isinstance(doc, dict) else None) from None
        except (urllib.error.URLError, OSError, TimeoutError, ValueError, http.client.HTTPException):
            # HTTPException: a reply cut off half way (IncompleteRead) or garbled; never a stuck page
            raise SocialError("network") from None
        try:
            doc = json.loads(raw) if len(raw) <= limit else None
        except ValueError:
            doc = None
        if not isinstance(doc, dict) or doc.get("error"):
            raise SocialError("bad_answer", status)
        return doc

    def live_topic(self, hello=False):
        """Where the live line listens (live.py): {"topic", "url", "key"}. ``hello``: say hello through it."""
        return self.route("live/topic", {"hello": True} if hello else {})

    def live_leave(self):
        """Connect closes on this PC: friends see it at once."""
        self.route("live/leave", {})

    def mods_post(self, path, body, limit=MAX_REPLY):
        """mods_api.ModsApi's ``post``: route(), with its failures as ModsError (the site's fields kept)."""
        from .mods_api import ModsError
        try:
            return self.route(path, body, limit)
        except SocialError as error:
            if error.status is None:
                raise ModsError(error.code) from None
            answer = dict(error.answer or {})
            # the site's own word wins: a 429 can be daily_limit (the day's AI uses are spent), not only a pause
            if error.code == "unauthorized" or not isinstance(answer.get("error"), str):
                answer["error"] = error.code
            raise ModsError.from_answer(error.status, answer) from None

    def probe_route(self, name):
        """"yes" | "no" | "unknown" | None for one of PROBES: 200 is live, 404 is not there yet, anything else is
        asked again later; None when this PC isn't connected yet (nothing was asked)."""
        path, body = self.PROBES[name]
        try:
            self.route(path, body)
        except SocialError as error:
            if error.code == "unauthorized" and error.status is None:
                return None
            return "no" if error.status == 404 else "unknown"
        log.info("%s answered 200", path)
        return "yes"

    def parity(self, path, body=None):
        """One contract 2.8 call (parity.V28). ``body`` keys with None are left out; settings never carry a
        password or RCON key. Returns the checked reply."""
        if path not in V28 and path not in IN_GAME and path not in TRASH:
            raise SocialError("invalid_request")
        body = {key: value for key, value in (body or {}).items()
                if value is not None or (path, key) in (("worlds/steam-id", "steamId"),
                                                        ("worlds/collection", "collectionId"))}   # null clears it
        if isinstance(body.get("settings"), dict):
            body["settings"] = {key: value for key, value in body["settings"].items() if key not in SECRET_KEYS}
            # A null takes a stored key away (worlds/update only; anywhere else it is left out).
            gone = [key for key, value in body["settings"].items() if value is None]
            body["settings"] = {key: value for key, value in body["settings"].items() if value is not None}
            # The site takes typed values only, keys it knows only (build13: "True" as text was a 400).
            from .ark_catalog import catalog, typed_settings
            body["settings"], problems = typed_settings(body["settings"])
            if path == "worlds/update":
                known = {key.casefold(): key for key in catalog().settings}
                for key in gone:
                    real = known.get(str(key).casefold())
                    if real is None:
                        problems[key] = "Sharever doesn’t know this setting."
                    elif real not in body["settings"]:
                        body["settings"][real] = None
            if problems:
                names = sorted(str(key) for key in problems)
                log.info("%s not sent: settings fails catalog (%s)", path,
                         ", ".join(_path_text([key]) for key in names[:REFUSED_KEYS_MAX]))
                raise SocialError("invalid_request", refused=("settings", "unknown_or_out_of_range", names))
        if isinstance(body.get("worldId"), str):
            body["worldId"] = body["worldId"].lower()
        if isinstance(body.get("crewId"), str):
            body["crewId"] = body["crewId"].lower()
        if isinstance(body.get("mods"), list):
            # the site refuses a mod without a label: one whose name isn't known goes as "Workshop mod <id>"
            body["mods"] = [{**item, "label": mod_label(item["id"])}
                            if isinstance(item, dict) and isinstance(item.get("id"), str) and "label" not in item
                            else item for item in body["mods"]]
        if _odd_mod_ids(body.get("mods")):   # a Workshop id goes into paths and links: whole ASCII digits only
            place = next(index for index, item in enumerate(body["mods"]) if _odd_mod_ids([item]))
            log.info("%s not sent: mods.%d.id fails pattern", path, place)
            raise SocialError("invalid_request", refused=(f"mods.{place}.id", "pattern", ()))
        twice = repeated_mod(body.get("mods"))
        if twice is not None:                # the site wants each mod once (ParityMods)
            log.info("%s not sent: mods.%d fails unique ids", path, twice)
            raise SocialError("invalid_request", refused=(f"mods.{twice}", "duplicate", ()))
        try:
            doc = _strict_mods(self._post(path, body))
            note_fields(path, doc)
            return doc
        except SocialError as error:
            if error.code == "invalid_request":   # what was sent, by shape only: keys and value types, no values
                shape = {key: type(value).__name__ for key, value in body.items() if key != "settings"}
                kinds = sorted({type(value).__name__ for value in (body.get("settings") or {}).values()})
                log.info("%s refused: body %s, settings %d (%s)", path, shape, len(body.get("settings") or {}),
                         "/".join(kinds))
            raise

    def members(self, world_id):
        if not isinstance(world_id, str) or not _UUID.fullmatch(world_id):
            raise SocialError("invalid_request")
        doc = self._post("worlds/members", {"worldId": world_id})
        return Members(plain(doc.get("privacy"), 20), (doc.get("crewId") or "").lower(), plain(doc.get("crewName")),
                       tuple(Person.read(member) for member in doc["members"]))
