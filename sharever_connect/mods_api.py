"""The Mods 0.5.0 device routes on sharever.app (migration 0078): shared lists (modlists/*), a world's list
link (worlds/modlist), what the running host has installed (worlds/host-mods), Mod Doctor (mods/doctor),
Modpack Builder (mods/build) and source research (mods/research).

Blocking calls through one ``post(path, body, limit)`` function, which returns the reply as a dict or raises
ModsError (the app passes SocialClient.route; tests pass a fake server). Every request is checked against the
contract's shape before it goes out, and every reply is read leniently: an entry Connect can't read is dropped,
never shown half. Names, list contents and share codes are never logged.

Which of these routes the server answers is decided by capability probes (server_features); nothing here is
shown before the probe says the route is live.
"""

import json
import logging
import re
import uuid
from dataclasses import dataclass, field

from jsonschema import Draft202012Validator

GAME = "ark_se"
SHARE_CODE = re.compile(r"[A-HJ-NP-Z2-9]{10}")
WORKSHOP_ID = re.compile(r"[0-9]{5,12}", re.ASCII)   # never other alphabets' digits


def workshop_id(value):
    """``value`` when it is a Workshop id as a whole (ASCII digits only, nothing before or after, not even a line
    break), else None. Use it wherever an id becomes part of a file name or a web address."""
    return value if isinstance(value, str) and WORKSHOP_ID.fullmatch(value) else None
# The server's one tag list (21 Dec fix, after the next Publish). Until sharever.app confirms it is live,
# Connect offers only the 8 the old contract and the database both took. Switch on when confirmed.
ALL_TAGS = ("qol", "pve", "pvp", "hardcore", "relaxed", "building", "creatures", "maps", "overhaul", "visuals",
            "performance", "economy")
SHARED_TAGS = ("pve", "pvp", "qol", "building", "creatures", "maps", "hardcore", "performance")
ALL_TAGS_LIVE = False
TAGS = ALL_TAGS if ALL_TAGS_LIVE else SHARED_TAGS
KINDS = ("mods", "settings", "world")
VISIBILITIES = ("private", "friends", "link", "public")
SCOPES = ("mine", "following", "friends", "community")
SYNC = ("follow", "pinned")
LABELS = ("verified_issue", "documented_conflict", "likely_issue", "possible_issue", "no_known_issues", "unknown")
FIX_KINDS = ("add", "remove", "disable", "reorder", "redownload", "none")
STYLES = ("relaxed", "balanced", "hardcore")
MAX_MODS = 200
SAVE_LIMIT = 450_000          # modlists/save may carry two 200 KB INI texts
REPLY_LIMIT = 1024 * 1024     # a list with both INI texts, or a Doctor answer for 200 mods
INI_MAX = 204_800             # bytes (UTF-8) of each of a profile's two INI texts
# What a world's iniOverrides / gameIniOverrides each hold on sharever.app, in characters (contract ParityIni, DB
# worlds_ini_size; parity.py's worlds/get schema says the same).
WORLD_INI_MAX = 200_000
# INI keys a shared profile may never carry (the server refuses them too): the host PC keeps them itself.
FORBIDDEN_KEYS = ("ServerPassword", "ServerAdminPassword", "SpectatorPassword", "RCONEnabled", "RCONPort")
SETTINGS_KEYS = ("ini", "gameIni", "mapId")
LOG_MAX = 8192
# Where an AI answer's cited sources may lead (mods/doctor, mods/build, mods/research): exactly the server's
# research domains (22 Dec: Steam Community, the two ARK wikis, the official ARK site, CurseForge, GitHub and
# Reddit, where mod authors keep change notes), plus sharever.app (with its subdomains) for the app's own links.
# The host must match exactly (www. allowed); any other source is never a link.
SOURCE_HOSTS = {"steamcommunity.com": ("/",), "ark.wiki.gg": ("/",), "ark.fandom.com": ("/",),
                "survivetheark.com": ("/",), "curseforge.com": ("/",), "github.com": ("/",),
                "reddit.com": ("/",), "sharever.app": ("/",)}


def source_allowed(host, path):
    """True for a host on SOURCE_HOSTS (a sharever.app subdomain too) and a path under one of its prefixes."""
    host = (host or "").lower().rstrip(".")
    host = host[4:] if host.startswith("www.") else host
    prefixes = SOURCE_HOSTS.get(host)
    if prefixes is None and host.endswith(".sharever.app"):
        prefixes = SOURCE_HOSTS["sharever.app"]
    path = path or "/"
    return bool(prefixes) and ".." not in path and any(path.startswith(prefix) for prefix in prefixes)
ROUTES = ("modlists/list", "modlists/get", "modlists/save", "modlists/delete", "modlists/share", "modlists/follow",
          "modlists/unfollow", "modlists/seen", "modlists/revision", "modlists/publish", "modlists/unpublish",
          "modlists/report", "modlists/review", "worlds/modlist", "worlds/host-mods", "mods/doctor", "mods/build",
          "mods/research", "modlists/history", "mods/describe")
# The admin's moderation routes (0078, admin account only): shown only once a capability probe says the server
# answers them.
HISTORY_LIMIT = 20     # modlists/history: at most this many revisions (10 when not asked)
ADMIN_ROUTES = ("modlists/admin-reported", "modlists/admin-action", "modlists/admin-block", "modlists/admin-ignore")
ADMIN_ACTIONS = ("hide", "keep_hidden", "restore")
HIDE_REASONS = ("reports", "rules", "spam")   # what the server takes as a Hide's reason
ADMIN_PAGE = 50                                # items per admin-reported page
# Today's AI allowance (free, no AI call; on sharever.app after the 22 Dec publish): asked behind a probe, and
# until it answers the app goes by the `left` in each Doctor, Builder and research answer.
LIMITS_ROUTE = "mods/limits"
# A mod's description as a short AI summary (website a72fa68): asked only for the mod open in Details, at most
# DESCRIBE_MAX ids a call; a summary the server already has is free.
DESCRIBE_ROUTE = "mods/describe"
DESCRIBE_MAX = 5
DESCRIBE_AI = ("used", "cached", "unavailable", "skipped")
DESCRIBE_REASONS = ("not_found", "no_description", "daily_limit", "monthly_limit", "rate_limited", "busy", "error",
                    "unavailable")
SECTIONS_MAX, SECTION_HEADING_MAX, SECTION_TEXT_MAX = 5, 40, 500
# A Builder conversation: mods/build takes at most HISTORY_MAX history entries (the request schema's maxItems),
# each one role's text, so one turn (the player's message and its answer) is two entries and the server sees
# the last 6 turns. A conversation ends for good after MAX_TURNS of the player's messages (board M16: "Message 3
# of 12"); its picks stay and can still be saved.
HISTORY_MAX = 12
MAX_TURNS = 12
# The month's shared AI budget used up (confirmed live answers, 22 Dec): mods/doctor answers 200 with ai
# "unavailable" and aiReason MONTHLY; mods/build and mods/research answer 503 {"error": "ai_unavailable", "reason":
# MONTHLY}; mods/limits says available false. Other ai_unavailable reasons (not_configured, incomplete, error) are
# not the cap. ``resumesAt`` (an ISO date) comes with each once the website publishes it; until then it is absent.
MONTHLY = "monthly_limit"
AI_UNAVAILABLE = "ai_unavailable"
# mods/build: history + message + brief at most this many characters, else 413 payload_too_large field "history".
BUILD_BUDGET = 16_384
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def resume_date(value):
    """The date AI comes back ("2027-01-01") from an ISO date or time the server sent, else None."""
    if isinstance(value, str) and _DATE.match(value):
        from datetime import date
        try:
            date.fromisoformat(value[:10])
        except ValueError:
            return None
        return value[:10]
    return None


class ModsError(Exception):
    """A failed call: ``code`` is the site's error word ("network" and "bad_answer" are Connect's own), with
    the HTTP status and the optional fields every 0.5.0 error may carry."""

    def __init__(self, code, status=None, *, field=None, reason=None, retry_after=None, limit=None, revision=None,
                 mod_ids=(), resumes_at=None, left=None, keys=()):
        super().__init__(code)
        # invalid_request (23 Dec): the names of the settings the site refused, never their values
        self.keys = tuple(key for key in keys if isinstance(key, str) and 0 < len(key) <= 160
                          and key.isprintable())[:20] if isinstance(keys, (list, tuple)) else ()
        self.resumes_at = resume_date(resumes_at)   # a monthly_limit's date AI comes back, when the server says
        self.left = left if type(left) is int and left >= 0 else None   # an ai_unavailable's uses left today
        self.code = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code) else "server_error"
        self.status = status if type(status) is int else None
        self.field = field if isinstance(field, str) and re.fullmatch(r"[A-Za-z0-9_.]{1,60}", field) else None
        self.reason = reason if isinstance(reason, str) and re.fullmatch(r"[a-z_]{1,40}", reason) else None
        self.retry_after = retry_after if type(retry_after) is int and 0 < retry_after <= 7 * 86400 else None
        self.limit = limit if type(limit) is int and limit >= 0 else None
        self.revision = revision if type(revision) is int and revision > 0 else None   # 409 conflict on save
        self.mod_ids = tuple(item for item in mod_ids if isinstance(item, str) and WORKSHOP_ID.fullmatch(item))[:MAX_MODS]
        self.key = None   # the INI key a profile was refused for, when Connect's own check found it

    @classmethod
    def from_answer(cls, status, doc):
        """The error from an HTTP error answer ``{error, field?, reason?, retryAfterSec?, limit?}``."""
        doc = doc if isinstance(doc, dict) else {}
        code = doc.get("error")
        if status == 401:
            code = "unauthorized"
        elif status == 429 and code not in ("daily_limit", "rate_limited"):
            code = "rate_limited"
        elif not isinstance(code, str):
            code = {404: "not_found", 409: "conflict", 413: "payload_too_large"}.get(status, "server_error")
        ids = doc.get("modIds")
        return cls(code, status, field=doc.get("field"), reason=doc.get("reason"),
                   retry_after=doc.get("retryAfterSec"), limit=doc.get("limit"), revision=doc.get("revision"),
                   mod_ids=ids if isinstance(ids, list) else (), resumes_at=doc.get("resumesAt"),
                   left=doc.get("left"), keys=doc.get("keys") or ())


# Request shapes (contract-mods.ts) --------------------------------------------------------------------------
_ID = {"type": "string", "pattern": "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"}
_WORKSHOP = {"type": "string", "pattern": r"^\d{5,12}$"}
_CODE = {"type": "string", "pattern": "^[A-HJ-NP-Z2-9]{10}$"}
_GAME = {"type": "string", "pattern": "^[a-z0-9_]{1,32}$"}
_MAP = {"type": "string", "pattern": "^[A-Za-z0-9_]{1,64}$"}
_REV = {"type": "integer", "minimum": 1}
_ENTRY = {"type": "object", "additionalProperties": False, "required": ["id", "label", "enabled"],
          "properties": {"id": _WORKSHOP, "label": {"type": "string", "maxLength": 120},
                         "enabled": {"type": "boolean"}}}
_SETTINGS = {"type": "object", "additionalProperties": False,
             "properties": {"ini": {"type": "string", "maxLength": INI_MAX},
                            "gameIni": {"type": "string", "maxLength": INI_MAX}, "mapId": _MAP}}
_TEXT = {"type": "string", "minLength": 1, "maxLength": 300, "pattern": r"\S"}
_ONE_OF_ID_OR_CODE = {"oneOf": [{"required": ["id"], "not": {"required": ["shareCode"]}},
                                {"required": ["shareCode"], "not": {"required": ["id"]}}]}


def _strict(properties, required=(), **extra):
    return {"type": "object", "additionalProperties": False, "required": list(required), "properties": properties,
            **extra}


REQUESTS = {
    "modlists/list": _strict({
        "scope": {"enum": list(SCOPES)}, "q": {"type": "string", "maxLength": 80}, "gameId": _GAME,
        "tag": {"enum": list(TAGS)}, "kind": {"enum": list(KINDS)}, "sort": {"enum": ["newest", "followers"]},
        "page": {"type": "integer", "minimum": 1, "maximum": 50}}, ["scope"]),
    "modlists/get": _strict({"id": _ID, "shareCode": _CODE, "revision": _REV}, **_ONE_OF_ID_OR_CODE),
    "modlists/save": _strict({
        "id": _ID, "kind": {"enum": list(KINDS)},
        "name": {"type": "string", "minLength": 1, "maxLength": 80, "pattern": r"\S"},
        "description": {"type": "string", "maxLength": 600}, "gameId": _GAME,
        "mods": {"type": "array", "maxItems": MAX_MODS, "items": _ENTRY}, "settings": _SETTINGS,
        "tags": {"type": "array", "maxItems": 5, "items": {"enum": list(TAGS)}, "uniqueItems": True},
        "visibility": {"enum": ["private", "friends", "link"]}, "expectedRevision": _REV, "forkedFrom": _ID},
        ["name", "gameId"],
        dependentRequired={"id": ["expectedRevision"]}),
    "modlists/delete": _strict({"id": _ID}, ["id"]),
    "modlists/unfollow": _strict({"id": _ID}, ["id"]),
    "modlists/publish": _strict({"id": _ID}, ["id"]),
    "modlists/unpublish": _strict({"id": _ID}, ["id"]),
    "modlists/share": _strict({"id": _ID, "rotate": {"type": "boolean"}}, ["id"]),
    "modlists/follow": _strict({"id": _ID, "shareCode": _CODE}, **_ONE_OF_ID_OR_CODE),
    "modlists/seen": _strict({"id": _ID, "revision": _REV}, ["id", "revision"]),
    "modlists/revision": _strict({"id": _ID, "revision": _REV}, ["id", "revision"]),
    # website 2c1e4e9: a list's last revisions with what each changed, in one call (same access and rate limit as
    # get; 404 not_found when the caller can't read the list, or on a server without the route)
    "modlists/history": _strict({"id": _ID, "limit": {"type": "integer", "minimum": 1,
                                                      "maximum": HISTORY_LIMIT}}, ["id"]),
    "modlists/report": _strict({"id": _ID, "reason": _TEXT}, ["id", "reason"]),
    "modlists/review": _strict({"id": _ID, "note": _TEXT}, ["id", "note"]),
    "modlists/admin-reported": _strict({"page": {"type": "integer", "minimum": 1, "maximum": 50}}),
    "modlists/admin-action": _strict({"id": _ID, "action": {"enum": list(ADMIN_ACTIONS)},
                                      "reason": {"type": "string", "minLength": 1, "maxLength": 300}},
                                     ["id", "action"]),
    "modlists/admin-block": _strict({"userId": _ID, "on": {"type": "boolean"},
                                     "reason": {"type": "string", "minLength": 1, "maxLength": 300}},
                                    ["userId", "on"]),
    "modlists/admin-ignore": _strict({"userId": _ID, "on": {"type": "boolean"}}, ["userId", "on"]),
    LIMITS_ROUTE: _strict({}),
    "mods/describe": _strict({"gameId": _GAME, "ids": {"type": "array", "minItems": 1, "maxItems": 5,
                                                       "items": _WORKSHOP, "uniqueItems": True}},
                             ["gameId", "ids"]),
    "worlds/modlist": _strict({"worldId": _ID, "modlistId": {"anyOf": [_ID, {"type": "null"}]},
                               "modlistRevision": _REV, "modlistSync": {"enum": list(SYNC)}},
                              ["worldId", "modlistId"]),
    "worlds/host-mods": _strict({"worldId": _ID}, ["worldId"]),
    "mods/doctor": _strict({
        "gameId": _GAME, "mapId": _MAP, "mods": {"type": "array", "minItems": 1, "maxItems": MAX_MODS, "items": _ENTRY},
        "ai": {"type": "boolean"}, "deep": {"type": "boolean"}, "log": {"type": "string", "maxLength": LOG_MAX},
        # web bd1345c: skip the stored answer and run the check again (uses one check of the day)
        "fresh": {"type": "boolean"}},
        ["gameId", "mods"]),
    "mods/build": _strict({
        "gameId": _GAME, "conversationId": _ID,
        "brief": _strict({
            "mapId": _MAP, "players": {"type": "integer", "minimum": 1, "maximum": 100},
            "style": {"enum": list(STYLES)}, "wants": {"type": "string", "maxLength": 500},
            "avoid": {"type": "string", "maxLength": 300},
            "mustHave": {"type": "array", "maxItems": 10, "items": _WORKSHOP},
            "maxMods": {"type": "integer", "minimum": 5, "maximum": 30}}),
        "currentPack": {"type": "array", "maxItems": 60, "items": _ENTRY},
        "history": {"type": "array", "maxItems": HISTORY_MAX, "items": _strict(
            {"role": {"enum": ["user", "assistant"]}, "text": {"type": "string", "maxLength": 2000}},
            ["role", "text"])},
        "message": {"type": "string", "minLength": 1, "maxLength": 1000, "pattern": r"\S"},
        "research": {"type": "boolean"}}, ["gameId", "conversationId", "brief", "message"]),
    "mods/research": _strict({"gameId": _GAME, "modIds": {"type": "array", "minItems": 1, "maxItems": 2,
                                                          "items": _WORKSHOP, "uniqueItems": True},
                              "mapId": _MAP}, ["gameId", "modIds"]),
}
_CHECK = {path: Draft202012Validator(schema) for path, schema in REQUESTS.items()}
assert set(_CHECK) == set(ROUTES) | set(ADMIN_ROUTES) | {LIMITS_ROUTE}


def valid_request(path, body):
    return path in _CHECK and _CHECK[path].is_valid(body)


# Reading replies ---------------------------------------------------------------------------------------------
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069]")


def _text(value, limit, default=""):
    """Plain text from a reply: control and direction characters removed, cut to ``limit``."""
    if not isinstance(value, str):
        return default
    return _CONTROL.sub("", value)[:limit]


def _opt_text(value, limit):
    return _text(value, limit) if isinstance(value, str) else None


def _int(value, default=None, minimum=0):
    return value if type(value) is int and value >= minimum else default


def _uuid(value):
    return value.lower() if isinstance(value, str) and re.fullmatch(_ID["pattern"], value.lower()) else None


def _ids(values, limit=MAX_MODS):
    if not isinstance(values, list):
        return ()
    seen = []
    for value in values:
        if isinstance(value, str) and WORKSHOP_ID.fullmatch(value) and value not in seen:
            seen.append(value)
    return tuple(seen[:limit])


@dataclass(frozen=True)
class ModEntry:
    id: str
    label: str
    enabled: bool = True

    def to_json(self):
        return {"id": self.id, "label": self.label[:120], "enabled": self.enabled}

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or not WORKSHOP_ID.fullmatch(doc["id"]):
            return None
        return cls(doc["id"], _text(doc.get("label"), 120), doc.get("enabled") is not False)


def _entries(values):
    entries, seen = [], set()
    for value in values if isinstance(values, list) else ():
        entry = ModEntry.read(value)
        if entry and entry.id not in seen:
            seen.add(entry.id)
            entries.append(entry)
    return tuple(entries[:MAX_MODS])


@dataclass(frozen=True)
class Hidden:
    reason: str | None
    at: str
    review_asked: bool


@dataclass(frozen=True)
class ListSummary:
    id: str
    kind: str
    name: str
    game_id: str
    mod_count: int
    revision: int
    visibility: str
    share_code: str | None      # the owner's only
    owner: str | None
    mine: bool
    following: bool
    changed: bool               # a followed list has a revision newer than the one marked seen
    followers: int | None
    tags: tuple
    updated_at: str
    published_at: str | None
    hidden: Hidden | None
    # The revision a follower last marked seen ("seenRevision", additive): what "What changed" compares against.
    # None when the server doesn't send it (an older server) or the list isn't followed.
    seen_revision: int | None = None
    # The mods' total size on disk ("sizeBytes", additive: modlists/list since website 644e04b, modlists/get and
    # modlists/revision since 2c1e4e9): an integer >= 0 is kept, anything else (null, absent, not an integer) is
    # None. 0 for an empty list; None when the server doesn't know it (a mod's size unknown, Steam failed).
    size_bytes: int | None = None
    # Connect's own: a followed list its owner deleted (sharever.app answers not_found or forbidden). Shown from
    # what this PC kept of it, never from the server.
    gone: bool = False

    @classmethod
    def fields_from(cls, doc):
        if not isinstance(doc, dict):
            return None
        list_id, revision = _uuid(doc.get("id")), _int(doc.get("revision"), minimum=1)
        name = _text(doc.get("name"), 80).strip()
        if not list_id or revision is None or not name or doc.get("kind") not in KINDS \
                or doc.get("visibility") not in VISIBILITIES:
            return None
        code = doc.get("shareCode")
        hidden = doc.get("hidden")
        if isinstance(hidden, dict) and isinstance(hidden.get("at"), str):
            hidden = Hidden(_opt_text(hidden.get("reason"), 300), _text(hidden["at"], 40),
                            hidden.get("reviewAsked") is True)
        else:
            hidden = None
        return dict(
            id=list_id, kind=doc["kind"], name=name, game_id=_text(doc.get("gameId"), 32) or GAME,
            mod_count=_int(doc.get("modCount"), 0), revision=revision, visibility=doc["visibility"],
            share_code=code if isinstance(code, str) and SHARE_CODE.fullmatch(code) else None,
            owner=_opt_text(doc.get("owner"), 40), mine=doc.get("mine") is True,
            following=doc.get("following") is True, changed=doc.get("changed") is True,
            followers=_int(doc.get("followers")),
            tags=tuple(tag for tag in doc.get("tags", ()) if tag in TAGS)[:5] if isinstance(doc.get("tags"), list) else (),
            updated_at=_text(doc.get("updatedAt"), 40), published_at=_opt_text(doc.get("publishedAt"), 40),
            hidden=hidden, seen_revision=_int(doc.get("seenRevision"), minimum=1),
            size_bytes=_int(doc.get("sizeBytes")))

    @classmethod
    def read(cls, doc):
        values = cls.fields_from(doc)
        return cls(**values) if values else None


@dataclass(frozen=True)
class Settings:
    ini: str | None = None
    game_ini: str | None = None
    map_id: str | None = None

    def to_json(self):
        doc = {}
        if self.ini is not None:
            doc["ini"] = self.ini
        if self.game_ini is not None:
            doc["gameIni"] = self.game_ini
        if self.map_id is not None:
            doc["mapId"] = self.map_id
        return doc

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict):
            return None
        ini, game_ini, map_id = doc.get("ini"), doc.get("gameIni"), doc.get("mapId")
        return cls(ini if isinstance(ini, str) and len(ini) <= INI_MAX else None,
                   game_ini if isinstance(game_ini, str) and len(game_ini) <= INI_MAX else None,
                   map_id if isinstance(map_id, str) and re.fullmatch(_MAP["pattern"], map_id) else None)


def ini_pairs(text):
    """(key, value) of each ``Key=Value`` line of INI text, the key without +-.! prefixes. Sections, comments and
    other lines are skipped."""
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith((";", "#", "[")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        yield key.strip().lstrip("+-.!").strip(), value.strip()


def settings_problem(kind, mods, settings):
    """Why sharever.app would refuse a profile's content, checked on this PC first: (field, reason, key) or
    None. ``reason``: kind, empty, too_many, missing, not_allowed, too_big, secret, remote_url, host_owned,
    malformed, repeated, engram or map; ``key`` the INI key (or the malformed line) at fault, else None. The server's
    rules (modlists/save, 0078), and the host's own (ini_safety.ini_problem)."""
    if kind not in KINDS:
        return "kind", "kind", None
    if len(mods) > MAX_MODS:
        return "mods", "too_many", None
    if kind == "mods":
        if not mods:
            return "mods", "empty", None
        if settings is not None:
            return "settings", "not_allowed", None
        return None
    if settings is None:
        return "settings", "missing", None
    for name, text in (("ini", settings.ini), ("gameIni", settings.game_ini)):
        if text is None:
            continue
        where = f"settings.{name}"
        if len(text.encode("utf-8")) > INI_MAX:
            return where, "too_big", None
        for key, value in ini_pairs(text):
            if key.casefold() in {forbidden.casefold() for forbidden in FORBIDDEN_KEYS}:
                return where, "secret", key
        # 0.5.0: exactly what the host would refuse when it writes the world's INIs (ark_studio_config._validate_raw)
        # and the one secret-key pattern (ini_safety.SECRET_KEY): a shared profile can't stop a world from starting.
        from .ini_safety import ini_problem
        found = ini_problem(text, name == "ini")
        if found is not None:
            return where, found[0], found[1]
    if settings.map_id is not None and not re.fullmatch(_MAP["pattern"], settings.map_id):
        return "settings.mapId", "map", None
    return None


@dataclass(frozen=True)
class ModList(ListSummary):
    description: str = ""
    mods: tuple = ()
    settings: Settings | None = None
    forked_from: str | None = None
    # Who saved this revision and when ("savedBy", "savedAt", additive): None while the server doesn't send them.
    saved_by: str | None = None
    saved_at: str | None = None

    @classmethod
    def read(cls, doc):
        values = ListSummary.fields_from(doc)
        if not values:
            return None
        saved_by = _opt_text(doc.get("savedBy"), 40)
        return cls(**values, description=_text(doc.get("description"), 600), mods=_entries(doc.get("mods")),
                   settings=Settings.read(doc.get("settings")), forked_from=_uuid(doc.get("forkedFrom")),
                   saved_by=saved_by.strip() or None if saved_by else None,
                   saved_at=_opt_text(doc.get("savedAt"), 40))


@dataclass(frozen=True)
class RevisionChange:
    """One revision in modlists/history: when and by whom it was saved (None when not sent) and its counts
    against the revision just before. Revision 1 counts every mod as added. ``moved``, ``toggled`` and
    ``settings_changed`` are None when the revision before isn't kept any more."""
    revision: int
    saved_at: str | None
    saved_by: str | None
    added: int | None
    removed: int | None
    moved: int | None
    toggled: int | None
    settings_changed: bool | None

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict):
            return None
        revision = _int(doc.get("revision"), minimum=1)
        if revision is None:
            return None
        saved_by = _opt_text(doc.get("savedBy"), 40)
        changed = doc.get("settingsChanged")
        return cls(revision, _opt_text(doc.get("savedAt"), 40), saved_by.strip() or None if saved_by else None,
                   _int(doc.get("added")), _int(doc.get("removed")), _int(doc.get("moved")),
                   _int(doc.get("toggled")), changed if type(changed) is bool else None)


@dataclass(frozen=True)
class RevisionHistory:
    """modlists/history: the list's newest revision and its last revisions, newest first."""
    latest_revision: int
    revisions: tuple

    @classmethod
    def read(cls, doc):
        latest = _int(doc.get("latestRevision"), minimum=1) if isinstance(doc, dict) else None
        if latest is None or not isinstance(doc.get("revisions"), list):
            return None
        found = {}
        for entry in map(RevisionChange.read, doc["revisions"][:HISTORY_LIMIT]):
            if entry is not None and entry.revision <= latest:
                found.setdefault(entry.revision, entry)
        return cls(latest, tuple(sorted(found.values(), key=lambda entry: entry.revision, reverse=True)))


@dataclass(frozen=True)
class ListPage:
    lists: tuple
    next_page: int | None


@dataclass(frozen=True)
class WorldLink:
    modlist_id: str | None
    revision: int | None
    sync: str | None


@dataclass(frozen=True)
class HostMod:
    id: str
    state: str
    version: str | None


@dataclass(frozen=True)
class HostMods:
    world_id: str
    status: str
    current: bool               # true only for the current host while the world starts or runs
    host_epoch: int | None
    build_id: str | None
    reported_at: str | None
    mods: tuple
    link: WorldLink


@dataclass(frozen=True)
class Source:
    title: str | None
    url: str
    tier: int                   # 1 the author's Workshop page … 5 community
    quote: str

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict) or not isinstance(doc.get("url"), str) or not doc["url"].startswith("https://"):
            return None
        tier = _int(doc.get("tier"), minimum=1)
        if tier is None or tier > 5:
            return None
        return cls(_opt_text(doc.get("title"), 200), _text(doc["url"], 500), tier,
                   " ".join(_text(doc.get("quote"), 600).split()))

    @property
    def quoted(self):
        """The source carries a verbatim quote: only then may a claim on it be stronger than a possible issue."""
        return bool(self.quote)


def _sources(values):
    """The readable sources, each URL once (the first one wins), at most 10."""
    found, seen = [], set()
    for source in map(Source.read, values if isinstance(values, list) else ()):
        if source is not None and source.url not in seen:
            seen.add(source.url)
            found.append(source)
    return tuple(found[:10])


_URL = re.compile(r"https?://[^\s<>\"')\]]+")
# Labels an AI claim may carry only with a quoted source; without one it shows at most possible_issue.
NEEDS_QUOTE = ("verified_issue", "documented_conflict", "likely_issue")


def only_returned(text, sources):
    """``text`` with every web address taken out that isn't one of ``sources``' own URLs (the ones the tool
    returned): an AI answer can't send the player to a page nobody looked at."""
    urls = {source.url for source in sources}
    cleaned = _URL.sub(lambda match: match.group(0) if match.group(0).rstrip(".,;:") in urls else "", text)
    return re.sub(r"[ \t]{2,}", " ", cleaned).strip() if cleaned != text else text


# build26 (website main 982b85b): which of Mod Doctor's checks a finding came from, and what the answer was based
# on. All optional on the wire: an older server sends none of it.
FINDING_SOURCES = ("rules", "quick", "deep", "research", "log")
CHECKS = ("rules", "quick", "deep", "research")   # web 51c82d0: plain ISO strings ({at} still read)
NOT_ENOUGH = "not enough info to judge"   # how the summary of an "unknown" answer with too little input starts


def _count(value):
    """A count or a yes/no from the wire: an int >= 0, True, False, or None when it is neither."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and 0 <= value <= 100_000:
        return value
    return None


@dataclass(frozen=True)
class Basis:
    """What a Doctor answer was based on (mods/doctor's ``basis``): how many mods, how many of them with a
    description to read, and whether (or how many) were researched and a server log was read."""

    mods: int | None
    with_text: int | None
    researched: bool | int | None
    log: bool | int | None

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict):
            return None
        mods, with_text = _count(doc.get("mods")), _count(doc.get("withText"))
        basis = cls(None if isinstance(mods, bool) else mods, None if isinstance(with_text, bool) else with_text,
                    _count(doc.get("researched")), _count(doc.get("log")))
        return None if basis == cls(None, None, None, None) else basis


def _checks(doc):
    """{check: ISO time} from mods/doctor's optional ``checks``: each of rules, quick and deep either a time or
    an object with ``at``. Anything else is left out."""
    found = {}
    for check in CHECKS if isinstance(doc, dict) else ():
        value = doc.get(check)
        if isinstance(value, dict):
            value = value.get("at")
        if isinstance(value, str) and 0 < len(value) <= 40:
            found[check] = _text(value, 40)
    return found


@dataclass(frozen=True)
class Fix:
    kind: str
    mod_ids: tuple


@dataclass(frozen=True)
class Finding:
    label: str
    origin: str                 # "rules" (server checks on Steam data) or "ai" (inference; never verified_issue)
    mod_ids: tuple
    title: str
    detail: str
    fix: Fix | None
    sources: tuple
    source: str | None = None   # rules | quick | deep | research | log as the server says; "" for a value this
                                # build doesn't know (no label); None when it sent none (an older server)

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict) or doc.get("label") not in LABELS or doc.get("origin") not in ("rules", "ai"):
            return None
        if doc["origin"] == "ai" and doc["label"] == "verified_issue":
            return None   # the contract never lets inference claim a verified issue
        fix = doc.get("fix")
        fix = Fix(fix["kind"], _ids(fix.get("modIds"))) if isinstance(fix, dict) and fix.get("kind") in FIX_KINDS else None
        title = _text(doc.get("title"), 200).strip()
        if not title:
            return None
        sources = _sources(doc.get("sources"))
        label = doc["label"]
        if doc["origin"] == "ai" and label in NEEDS_QUOTE and not any(source.quoted for source in sources):
            label = "possible_issue"   # no verbatim quote behind it: never more than a possible issue
        source = doc.get("source")
        if source is not None:
            source = source if isinstance(source, str) and source in FINDING_SOURCES else ""
            if source == "rules" and doc["origin"] != "rules":
                source = ""   # an AI answer is never labelled Rules
        return cls(label, doc["origin"], _ids(doc.get("modIds")), only_returned(title, sources),
                   only_returned(_text(doc.get("detail"), 2000), sources), fix, sources, source)


@dataclass(frozen=True)
class ModFacts:
    id: str
    title: str | None
    found: bool
    app_matches: bool
    banned: bool
    updated_at: str | None
    requires: tuple


@dataclass(frozen=True)
class DoctorResult:
    checked_at: str
    ai: str                     # used | cached | unavailable | skipped
    ai_reason: str | None
    label: str
    summary: str | None
    findings: tuple
    mods: tuple
    left: int | None            # Doctor uses left today, when AI ran
    resumes_at: str | None = None   # with aiReason monthly_limit: the date AI comes back, when the server says
    basis: Basis | None = None  # what the answer was based on, when the server says
    checks: tuple = ()          # ((check, ISO time), ...) of rules, quick and deep, where the server says when
    asked: str = "rules"        # the check this answer was asked for: "rules", "quick" or "deep"
    # web bd1345c: True when the answer is a stored one (ai "cached"), False when it isn't, None when the server
    # didn't say (an older one). ``checked_at`` is the reply's time: when the AI really ran is in ``checks``.
    from_cache: bool | None = None


@dataclass(frozen=True)
class Pick:
    id: str
    title: str | None
    reason: str
    size_bytes: int | None
    sources: tuple

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) or not WORKSHOP_ID.fullmatch(doc["id"]):
            return None
        size = doc.get("sizeBytes")
        sources = _sources(doc.get("sources"))
        return cls(doc["id"], _opt_text(doc.get("title"), 200), only_returned(_text(doc.get("reason"), 600), sources),
                   int(size) if isinstance(size, (int, float)) and not isinstance(size, bool) and size >= 0 else None,
                   sources)


@dataclass(frozen=True)
class Pack:
    name: str
    core: tuple
    optional: tuple


# The Builder's answer in parts (build26, website dd2b93f). mods/build's reply has a structured shape, every field
# optional and English only: summary (at most 2 sentences), points (up to 6 one-line strings), loadOrder (every
# core and optional id in load order) and warningItems ([{kind: compat | performance | server | outdated |
# balance, title, text, modIds}]), and each optional pick has its reason. The old fields stay as the fallback:
# reply (the summary and "• " lines) and warnings (strings, "title: text"). All of it is read in one place,
# read_answer, so a renamed field changes only that function.
WARNING_KINDS = ("compatibility", "performance", "server", "outdated", "balance", "other")
WIRE_KINDS = {"compat": "compatibility", "compatibility": "compatibility", "performance": "performance",
              "server": "server", "outdated": "outdated", "balance": "balance"}   # anything else: other
SUMMARY_MAX = 300
POINTS_MAX, POINT_MAX = 6, 240
ORDER_MAX = 60                      # a pack holds at most 30 core and 30 optional picks
WARNINGS_MAX, WARNING_TITLE_MAX, WARNING_TEXT_MAX, WARNING_MODS_MAX = 12, 60, 240, 10
BLOCKS_MAX, BLOCK_MAX = 40, 1000    # an older reply's paragraphs and bullet lines
SUMMARY_LINE = 160                  # an older reply's first paragraph is the summary only when this short
_SEEN_MAX = 200                     # items of a list looked at, however many came


@dataclass(frozen=True)
class PackWarning:
    kind: str                   # one of WARNING_KINDS; anything else on the wire is "other"
    title: str
    text: str
    mods: tuple = ()            # Workshop ids it is about


@dataclass(frozen=True)
class Answer:
    summary: str
    blocks: tuple               # ("point", words) and, from an older reply, ("text", a paragraph), in order
    load_order: tuple           # mod ids, first loaded first
    warnings: tuple             # PackWarning
    structured: bool            # the reply carried the structured fields (False: split from its text)

    @property
    def points(self):
        return tuple(words for kind, words in self.blocks if kind == "point")

    @property
    def paragraphs(self):
        return tuple(words for kind, words in self.blocks if kind == "text")


def _line(value, limit):
    """One line of plain text: ``_text`` with every run of spaces and line breaks as one space. "" for anything
    that isn't a string."""
    if not isinstance(value, str):
        return ""
    return " ".join(_text(value[:limit * 8], limit * 8).split())[:limit].strip()


def _items(value):
    return value[:_SEEN_MAX] if isinstance(value, list) else []


def split_reply(text):
    """An older reply's text in parts: (blocks, warnings). Blank lines part paragraphs; a line starting "-",
    "*" or "•" is a point; a line starting "Warning:" is a warning of kind other."""
    blocks, warnings, paragraph = [], [], []

    def close():
        if paragraph:
            blocks.append(("text", " ".join(paragraph)[:BLOCK_MAX]))
            paragraph.clear()

    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            close()
        elif line[:8].lower() == "warning:":
            close()
            if line[8:].strip():
                warnings.append(_said_warning(line[8:].strip()))
        elif line[0] == "•" or (line[0] in "-*" and line[1:2] == " "):
            close()
            if line[1:].strip():
                blocks.append(("point", line[1:].strip()[:BLOCK_MAX]))
        else:
            paragraph.append(line)
    close()
    return blocks[:BLOCKS_MAX], warnings


def _said_warning(words):
    """An older warning ("title: text", or a text alone) as a card of kind other."""
    title, colon, rest = words.partition(": ")
    if colon and title.strip() and rest.strip() and len(title) <= WARNING_TITLE_MAX:
        return PackWarning("other", title.strip(), rest.strip()[:WARNING_TEXT_MAX])
    return PackWarning("other", "", words[:WARNING_TEXT_MAX])


def _warning(item, clean):
    if not isinstance(item, dict):
        return None
    kind = item.get("kind")
    kind = WIRE_KINDS.get(kind.strip().lower(), "other") if isinstance(kind, str) and len(kind) <= 40 else "other"
    title, words = clean(item.get("title"), WARNING_TITLE_MAX), clean(item.get("text"), WARNING_TEXT_MAX)
    if not title and not words:
        return None
    return PackWarning(kind, title, words, _ids(_items(item.get("modIds")), WARNING_MODS_MAX))


def read_answer(doc, text="", pack=None):
    """mods/build's answer in parts, from the structured fields when the reply has them, else split from its
    ``text``. Strict types (anything else is left out), every length capped, plain text only: a web address
    stays only when it is one of the pack's own sources."""
    sources = [source for pick in ((pack.core + pack.optional) if pack is not None else ()) for source in pick.sources]

    def clean(value, limit):
        return only_returned(_line(value, limit), sources)

    summary = clean(doc.get("summary"), SUMMARY_MAX)
    points = [words for words in (clean(item, POINT_MAX) for item in _items(doc.get("points"))) if words]
    blocks = [("point", words) for words in points[:POINTS_MAX]]
    warnings = [found for found in (_warning(item, clean) for item in _items(doc.get("warningItems"))) if found]
    if not warnings:   # the old field, only when the new one gave nothing: the same warnings never show twice
        said = [clean(item, WARNING_TITLE_MAX + WARNING_TEXT_MAX + 2) for item in _items(doc.get("warnings"))]
        warnings = [_said_warning(words) for words in said if words]
    structured = bool(summary or blocks)
    if not structured:
        blocks, said = split_reply(text)
        warnings += said
        if blocks and blocks[0][0] == "text" and len(blocks[0][1]) <= SUMMARY_LINE and len(blocks) > 1:
            summary, blocks = blocks[0][1], blocks[1:]
    kept, seen = [], set()
    for warning in warnings:   # each once, grouped by kind in WARNING_KINDS' order
        key = (warning.kind, warning.title.casefold(), warning.text.casefold())
        if key not in seen:
            seen.add(key)
            kept.append(warning)
    kept = sorted(kept[:WARNINGS_MAX], key=lambda warning: WARNING_KINDS.index(warning.kind))
    return Answer(summary, tuple(blocks), _ids(_items(doc.get("loadOrder")), ORDER_MAX), tuple(kept), structured)


def answer_words(answer):
    """A structured answer as the one text the conversation's history carries."""
    return "\n".join(filter(None, [answer.summary] + [f"- {words}" for words in answer.points]))


@dataclass(frozen=True)
class BuildReply:
    reply: str
    questions: tuple
    pack: Pack | None
    warnings: tuple
    researched: tuple
    # research.notResearched as a list of ids (web b814270): mods/build never starts research itself any more;
    # with research on it attaches what is stored and lists the other picks here, for mods/research to look up.
    not_researched: tuple
    left: int | None
    # research.notResearched was true (a server before b814270): nothing in the pack was researched. Both are read.
    none_researched: bool = False
    answer: Answer | None = None    # the reply in parts (read_answer): what the chat and the pack's notes show


@dataclass(frozen=True)
class Claim:
    text: str
    sources: tuple

    @property
    def quoted(self):
        """A source of it carries a verbatim quote; without one the claim shows as a possible issue at most."""
        return any(source.quoted for source in self.sources)


@dataclass(frozen=True)
class Research:
    scope: str                  # mod | pair | map
    claims: tuple
    no_sources: bool
    checked_at: str
    cached: bool
    left: int | None


@dataclass
class Conversation:
    """One Modpack Builder conversation: the app makes its id (the server keeps nothing between turns) and
    sends the last HISTORY_MAX entries with each message: one entry per role, so a turn (the player's message
    and its answer) is two entries and the last 6 turns go along. After MAX_TURNS of the player's messages it is
    full: the Builder takes no more in it."""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    history: list = field(default_factory=list)
    turns: int = 0              # the player's messages that got an answer

    def add(self, role, text):
        if role == "user":
            self.turns += 1
        self.history.append({"role": role, "text": text[:2000]})
        del self.history[:-HISTORY_MAX]

    @property
    def full(self):
        return self.turns >= MAX_TURNS


# Admin moderation (proposed routes) -------------------------------------------------------------------------
@dataclass(frozen=True)
class Report:
    """One pending report on a list (admin-reported): the reason, who sent it and whether it counts."""
    reason: str
    reporter: str | None
    reporter_id: str | None     # what Ignore this reporter sends (admin-ignore takes the account)
    at: str
    counted: bool               # counts toward hiding (a 7+ day old account that isn't ignored)
    ignored: bool
    # When the reporter's account was made ("reporterCreatedAt", website 644e04b), for "account 12 days old";
    # None when the server doesn't send it.
    reporter_created_at: str | None = None

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict):
            return None
        reason = _text(doc.get("reason"), 300).strip()
        if not reason:
            return None
        created = doc.get("reporterCreatedAt")
        created = created if isinstance(created, str) and re.match(r"\d{4}-\d{2}-\d{2}T", created) else None
        return cls(reason, _opt_text(doc.get("reporter"), 40), _uuid(doc.get("reporterId")),
                   _text(doc.get("at"), 40), doc.get("counted") is True, doc.get("ignored") is True,
                   _text(created, 40) if created else None)


@dataclass(frozen=True)
class AdminCase:
    """A list in the admin's Reported lists: public or shared, and hidden or with reports waiting."""
    list: ModList
    reports: tuple              # the pending ones, newest first
    review_note: str | None     # what the owner wrote when asking for a review
    owner_blocked: bool         # the owner may not publish
    owner_id: str | None        # admin-block needs it; None while the server doesn't send it

    @property
    def report_count(self):
        """Reports that count toward hiding."""
        return sum(1 for report in self.reports if report.counted and not report.ignored)

    @property
    def waiting(self):
        """Needs a decision: reports waiting, or the owner asked for a review."""
        return bool(self.reports) or (self.list.hidden is not None and self.list.hidden.review_asked)

    @classmethod
    def read(cls, doc):
        """An admin-reported item: the list's own fields flat (no revision or share code), hidden as a flag with
        hiddenReason and hiddenAt, and its pending reports."""
        if not isinstance(doc, dict):
            return None
        mods = doc.get("mods") if isinstance(doc.get("mods"), list) else []
        hidden_at = doc.get("hiddenAt")
        hidden = ({"reason": doc.get("hiddenReason"), "at": hidden_at,
                   "reviewAsked": isinstance(doc.get("reviewAskedAt"), str)}
                  if doc.get("hidden") is True and isinstance(hidden_at, str) else None)
        found = ModList.read({**{key: doc.get(key) for key in ("id", "kind", "name", "gameId", "visibility", "owner",
                                                               "tags", "description", "mods")},
                              "revision": 1, "modCount": len(mods), "hidden": hidden,
                              "publishedAt": doc.get("publishedAt")})
        if found is None:
            return None
        reports = tuple(item for item in map(Report.read, doc.get("reports") if isinstance(doc.get("reports"), list)
                                             else ()) if item)[:100]
        return cls(found, reports, _opt_text(doc.get("reviewNote"), 300), doc.get("ownerBlocked") is True,
                   _uuid(doc.get("ownerId")))


@dataclass(frozen=True)
class AdminPage:
    cases: tuple
    next_page: int | None

    @property
    def open(self):
        return sum(1 for case in self.cases if case.waiting)


@dataclass(frozen=True)
class Limit:
    left: int
    limit: int


@dataclass(frozen=True)
class Described:
    """One mod's answer from mods/describe. ``sections`` ((heading, text), ...) is the AI summary, () when there
    is none; ``reason`` says why not (one of DESCRIBE_REASONS) or is None."""
    id: str
    sections: tuple = ()
    ai: str = "unavailable"
    reason: str | None = None

    @property
    def paused(self):
        """Today's or this month's AI summaries are used up."""
        return not self.sections and self.reason in ("daily_limit", "monthly_limit")

    @classmethod
    def read(cls, doc):
        """Strict: a wrong type, an unknown word, a heading over 40 or a text over 500 letters, more than five
        sections or an empty one, and the whole item is None (the sheet then shows only the original)."""
        if not isinstance(doc, dict) or not isinstance(doc.get("id"), str) \
                or not re.fullmatch(_WORKSHOP["pattern"], doc["id"]):
            return None
        ai, reason, raw = doc.get("ai"), doc.get("aiReason"), doc.get("sections")
        if ai not in DESCRIBE_AI or not (reason is None or reason in DESCRIBE_REASONS):
            return None
        if raw is None:
            return cls(doc["id"], (), ai, reason)
        if not isinstance(raw, list) or not 1 <= len(raw) <= SECTIONS_MAX or ai not in ("used", "cached"):
            return None
        sections = []
        for part in raw:
            if not isinstance(part, dict) or set(part) - {"heading", "text"}:
                return None
            heading, text = part.get("heading"), part.get("text")
            if not isinstance(heading, str) or not isinstance(text, str) \
                    or len(heading) > SECTION_HEADING_MAX or len(text) > SECTION_TEXT_MAX:
                return None
            heading = " ".join(_text(heading, SECTION_HEADING_MAX).split())
            text = re.sub(r"\n{3,}", "\n\n", _text(text, SECTION_TEXT_MAX).replace("\r", "")).strip()
            if not heading or not text:
                return None
            sections.append((heading, text))
        return cls(doc["id"], tuple(sections), ai, reason)


@dataclass(frozen=True)
class Limits:
    """mods/limits: today's AI allowance. ``available`` False: the month's shared AI budget is used up."""
    available: bool
    resets_in: int              # seconds until the daily counts start again
    kinds: dict                 # "doctor" | "deep" | "builder" | "research" -> Limit
    conversations_left: int | None = None
    conversations_limit: int | None = None
    resumes_at: str | None = None   # with available false: the date AI comes back, when the server says
    describe: Limit | None = None   # AI summaries left today; None from a server without mods/describe

    @classmethod
    def read(cls, doc):
        if not isinstance(doc, dict) or type(doc.get("available")) is not bool:
            return None
        kinds = {}
        for kind in ("doctor", "deep", "builder", "research"):
            part = doc.get(kind)
            left = _int(part.get("left")) if isinstance(part, dict) else None
            limit = _int(part.get("limit"), minimum=1) if isinstance(part, dict) else None
            if left is None or limit is None:
                return None
            kinds[kind] = Limit(min(left, limit), limit)
        builder = doc["builder"]
        part = doc.get("describe")   # optional: a server before mods/describe sends none
        left = _int(part.get("left")) if isinstance(part, dict) else None
        limit = _int(part.get("limit"), minimum=1) if isinstance(part, dict) else None
        describe = Limit(min(left, limit), limit) if left is not None and limit is not None else None
        return cls(doc["available"], _int(doc.get("resetsInSec"), 0), kinds,
                   _int(builder.get("conversationsLeft")), _int(builder.get("conversationsLimit"), minimum=1),
                   resume_date(doc.get("resumesAt")) if not doc["available"] else None, describe)


# The client ------------------------------------------------------------------------------------------------
class ModsApi:
    def __init__(self, post):
        self._post_raw = post

    def _post(self, path, body, limit=REPLY_LIMIT):
        if not valid_request(path, body):
            raise ModsError("invalid_request")
        try:
            doc = self._post_raw(path, body, limit)
        except ModsError:
            raise
        except Exception as error:   # noqa: BLE001 - whatever the transport throws, the page gets a ModsError
            # (every Mods page catches ModsError only: anything else left its spinner turning, 22 Dec review)
            logging.getLogger(__name__).info("%s failed: %s", path, type(error).__name__)
            raise ModsError("network") from None
        if not isinstance(doc, dict) or "error" in doc:
            raise ModsError("bad_answer")
        return doc

    # Lists
    def lists(self, scope, *, q=None, tag=None, kind=None, sort=None, page=1, game=GAME):
        body = {"scope": scope, "gameId": game, "page": page}
        for key, value in (("q", q.strip()[:80] if isinstance(q, str) else None), ("tag", tag), ("kind", kind),
                           ("sort", sort)):
            if value:
                body[key] = value
        doc = self._post("modlists/list", body)
        if not isinstance(doc.get("lists"), list):
            raise ModsError("bad_answer")
        lists = tuple(item for item in map(ListSummary.read, doc["lists"]) if item)
        return ListPage(lists, _int(doc.get("nextPage"), minimum=1))

    def get(self, list_id=None, *, share_code=None, revision=None):
        body = {"id": list_id} if list_id else {"shareCode": normalize_code(share_code)}
        if revision:
            body["revision"] = revision
        return self._list(self._post("modlists/get", body))

    def revision(self, list_id, revision):
        return self._list(self._post("modlists/revision", {"id": list_id, "revision": revision}))

    def history(self, list_id, limit=None):
        """modlists/history: the list's last ``limit`` revisions (1-20; the server's 10 when None) with what each
        changed. ModsError not_found when the list can't be read, or on a server without the route."""
        body = {"id": list_id}
        if limit is not None:
            body["limit"] = max(1, min(HISTORY_LIMIT, int(limit)))
        found = RevisionHistory.read(self._post("modlists/history", body))
        if found is None:
            raise ModsError("bad_answer")
        return found

    def save(self, *, name, mods=(), list_id=None, expected_revision=None, kind="mods", description="",
             settings=None, tags=None, visibility=None, forked_from=None, game=GAME):
        """Create (no ``list_id``) or update a list. A stale ``expected_revision`` raises ModsError("conflict")
        with the list's current ``revision``. Returns the saved list. A "mods" list needs at least one mod and no
        settings; a "settings" or "world" profile needs settings (the server's rules, 0078), checked here first:
        a refused profile never leaves the PC (ModsError invalid_request with field, reason and ``key``)."""
        problem = settings_problem(kind, tuple(mods), settings)
        if problem is not None and problem[1] != "malformed":   # a body too big says that first, then the line
            error = ModsError("invalid_request", 400, field=problem[0], reason=problem[1])
            error.key = problem[2]
            raise error
        body = {"kind": kind, "name": name.strip(), "description": description, "gameId": game,
                "mods": [entry.to_json() for entry in mods]}
        if list_id:
            body["id"], body["expectedRevision"] = list_id, expected_revision
        if settings is not None:
            body["settings"] = settings.to_json()
        if tags is not None:
            body["tags"] = list(dict.fromkeys(tags))
        if visibility:
            body["visibility"] = visibility
        if forked_from:
            body["forkedFrom"] = forked_from
        if len(json.dumps(body, ensure_ascii=False).encode()) > SAVE_LIMIT:   # the server's body limit (~450 KB): refused here, not sent
            raise ModsError("payload_too_large", 413)
        if problem is not None:
            error = ModsError("invalid_request", 400, field=problem[0], reason=problem[1])
            error.key = problem[2]
            raise error
        return self._list(self._post("modlists/save", body, REPLY_LIMIT))

    def delete(self, list_id):
        self._ok("modlists/delete", {"id": list_id})

    def share(self, list_id, *, rotate=False):
        """The list's share code (made on first use, a new one with ``rotate``) and its visibility now."""
        doc = self._post("modlists/share", {"id": list_id, "rotate": True} if rotate else {"id": list_id})
        code = doc.get("shareCode")
        if not isinstance(code, str) or not SHARE_CODE.fullmatch(code) or doc.get("visibility") not in VISIBILITIES:
            raise ModsError("bad_answer")
        return code, doc["visibility"]

    def follow(self, list_id=None, *, share_code=None):
        """Follow a list by id or by a typed share code; returns the followed list's id."""
        doc = self._post("modlists/follow", {"id": list_id} if list_id else {"shareCode": normalize_code(share_code)})
        followed = _uuid(doc.get("id")) or (list_id if doc.get("ok") is True and list_id else None)
        if doc.get("ok") is not True or not followed:
            raise ModsError("bad_answer")
        return followed

    def unfollow(self, list_id):
        self._ok("modlists/unfollow", {"id": list_id})

    def seen(self, list_id, revision):
        self._ok("modlists/seen", {"id": list_id, "revision": revision})

    def publish(self, list_id):
        """To the community. ModsError("not_verified", mod_ids=…) names mods Steam couldn't confirm."""
        return self._list(self._post("modlists/publish", {"id": list_id}), allow_ok=True)

    def unpublish(self, list_id):
        return self._list(self._post("modlists/unpublish", {"id": list_id}), allow_ok=True)

    def report(self, list_id, reason):
        self._ok("modlists/report", {"id": list_id, "reason": reason.strip()[:300]})

    def ask_review(self, list_id, note):
        self._ok("modlists/review", {"id": list_id, "note": note.strip()[:300]})

    # Admin moderation (admin account only; behind their capability probe)
    def admin_reported(self, page=1):
        doc = self._post("modlists/admin-reported", {"page": page})
        if not isinstance(doc.get("items"), list):
            raise ModsError("bad_answer")
        cases = tuple(item for item in map(AdminCase.read, doc["items"][:ADMIN_PAGE]) if item)
        full = len(doc["items"]) >= ADMIN_PAGE and page < 50
        return AdminPage(cases, page + 1 if full else None)

    def admin_action(self, list_id, action, reason=None):
        """hide (``reason`` one of HIDE_REASONS), keep_hidden or restore."""
        body = {"id": list_id, "action": action}
        if reason:
            body["reason"] = reason
        self._ok("modlists/admin-action", body)

    def admin_block(self, user_id, on=True, reason=None):
        body = {"userId": user_id, "on": bool(on)}
        if reason:
            body["reason"] = reason.strip()[:300]
        self._ok("modlists/admin-block", body)

    def admin_ignore(self, user_id, on=True):
        self._ok("modlists/admin-ignore", {"userId": user_id, "on": bool(on)})

    # Today's AI allowance (free)
    def describe(self, ids, game=GAME):
        """{id: Described} for at most DESCRIBE_MAX Workshop ids. An item the reply gets wrong is left out; a
        reply without a list of items is ModsError("bad_answer")."""
        ids = list(dict.fromkeys(str(i) for i in ids))[:DESCRIBE_MAX]
        doc = self._post(DESCRIBE_ROUTE, {"gameId": game, "ids": ids})
        items = doc.get("items")
        if not isinstance(items, list) or len(items) > DESCRIBE_MAX:
            raise ModsError("bad_answer")
        found = {}
        for raw in items:
            item = Described.read(raw)
            if item is not None and item.id in ids:
                found[item.id] = item
        return found

    def limits(self):
        found = Limits.read(self._post(LIMITS_ROUTE, {}))
        if found is None:
            raise ModsError("bad_answer")
        return found

    # Worlds
    def link_world(self, world_id, list_id, *, revision=None, sync=None):
        """Link a world to a list (``list_id`` None unlinks; the world keeps its own mods either way)."""
        body = {"worldId": world_id.lower(), "modlistId": list_id}
        if list_id and revision:
            body["modlistRevision"] = revision
        if list_id and sync:
            body["modlistSync"] = sync
        doc = self._post("worlds/modlist", body)
        if doc.get("ok") is not True:
            raise ModsError("bad_answer")
        return WorldLink(_uuid(doc.get("modlistId")), _int(doc.get("modlistRevision"), minimum=1),
                         doc.get("modlistSync") if doc.get("modlistSync") in SYNC else None)

    def host_mods(self, world_id):
        doc = self._post("worlds/host-mods", {"worldId": world_id.lower()})
        world = _uuid(doc.get("worldId"))
        if not world or not isinstance(doc.get("mods"), list):
            raise ModsError("bad_answer")
        mods = []
        for item in doc["mods"]:
            if isinstance(item, dict) and isinstance(item.get("id"), str) and WORKSHOP_ID.fullmatch(item["id"]):
                mods.append(HostMod(item["id"], _text(item.get("state"), 20), _opt_text(item.get("version"), 40)))
        return HostMods(world, _text(doc.get("status"), 40), doc.get("current") is True,
                        _int(doc.get("hostEpoch"), minimum=1), _opt_text(doc.get("buildId"), 40),
                        _opt_text(doc.get("reportedAt"), 40), tuple(mods[:MAX_MODS]),
                        WorldLink(_uuid(doc.get("modlistId")), _int(doc.get("modlistRevision"), minimum=1),
                                  doc.get("modlistSync") if doc.get("modlistSync") in SYNC else None))

    # AI and rules
    def doctor(self, mods, *, ai=True, deep=False, map_id=None, log=None, game=GAME, fresh=False):
        """Mod Doctor. ``ai=False`` runs the server's rules only (free, uses nothing from today's allowance).
        ``log`` must already be cleaned (no paths, addresses, names or ids). ``fresh`` skips the server's stored
        answer and runs the AI again, which uses one check of the day; it is only sent when asked for, so a
        server before it never sees the field."""
        body = {"gameId": game, "mods": [entry.to_json() for entry in mods], "ai": bool(ai), "deep": bool(deep)}
        if fresh and ai:
            body["fresh"] = True
        if map_id:
            body["mapId"] = map_id
        if log:
            from .mods_ai import redact_log_text   # again here: nothing unredacted is ever sent, whoever called
            body["log"] = redact_log_text(log)[:LOG_MAX]
        doc = self._post("mods/doctor", body)
        if doc.get("ai") not in ("used", "cached", "unavailable", "skipped") or doc.get("label") not in LABELS:
            raise ModsError("bad_answer")
        facts = []
        for item in doc.get("mods", ()) if isinstance(doc.get("mods"), list) else ():
            if isinstance(item, dict) and isinstance(item.get("id"), str) and WORKSHOP_ID.fullmatch(item["id"]):
                facts.append(ModFacts(item["id"], _opt_text(item.get("title"), 200), item.get("found") is True,
                                      item.get("appMatches") is True, item.get("banned") is True,
                                      _opt_text(item.get("updatedAt"), 40), _ids(item.get("requires"))))
        findings = tuple(item for item in map(Finding.read, doc.get("findings", ()) if isinstance(
            doc.get("findings"), list) else ()) if item)
        return DoctorResult(_text(doc.get("checkedAt"), 40), doc["ai"], _opt_text(doc.get("aiReason"), 200),
                            doc["label"], _opt_text(doc.get("summary"), 2000), findings, tuple(facts[:MAX_MODS]),
                            _int(doc.get("left")),
                            resume_date(doc.get("resumesAt")) if doc.get("aiReason") == MONTHLY else None,
                            Basis.read(doc.get("basis")),
                            tuple(_checks(doc.get("checks")).items()),
                            "deep" if ai and deep else "quick" if ai else "rules",
                            doc.get("fromCache") if isinstance(doc.get("fromCache"), bool) else None)

    def build(self, conversation, message, *, brief, current_pack=(), research=False, game=GAME):
        message, brief = message.strip()[:1000], dict(brief)
        body = {"gameId": game, "conversationId": conversation.id, "brief": brief,
                "currentPack": [entry.to_json() for entry in current_pack][:60],
                "history": fitting_history(conversation.history, message, brief), "message": message,
                "research": bool(research)}
        doc = self._post("mods/build", body)
        # The structured reply may come without the old text: then its summary is the answer.
        if not isinstance(doc.get("reply"), str) and not (isinstance(doc.get("summary"), str)
                                                          and doc["summary"].strip()):
            raise ModsError("bad_answer")
        said = _text(doc["reply"], 4000) if isinstance(doc.get("reply"), str) else ""
        pack = doc.get("pack")
        if isinstance(pack, dict):
            pack = Pack(_text(pack.get("name"), 80),
                        tuple(item for item in map(Pick.read, pack.get("core") or ()) if item)[:30],
                        tuple(item for item in map(Pick.read, pack.get("optional") or ()) if item)[:30])
        else:
            pack = None
        research_doc = doc.get("research") if isinstance(doc.get("research"), dict) else {}
        raw_pack = doc.get("pack") if isinstance(doc.get("pack"), dict) else {}
        if not research_doc and isinstance(raw_pack.get("research"), dict):
            research_doc = raw_pack["research"]   # the pack may carry its own research note
        answer = read_answer(doc, said, pack)
        if not said.strip():
            said = answer_words(answer) if answer.structured else ""
        if not said.strip() and pack is None:
            raise ModsError("bad_answer")   # the model's answer was dropped: nothing joins the conversation
        questions = doc.get("questions") if isinstance(doc.get("questions"), list) else []
        warnings = doc.get("warnings") if isinstance(doc.get("warnings"), list) else []
        reply = BuildReply(said, tuple(_text(item, 300) for item in questions[:2] if isinstance(item, str)),
                           pack, tuple(_text(item, 300) for item in warnings[:10] if isinstance(item, str)),
                           _ids(research_doc.get("done")), _ids(research_doc.get("notResearched")),
                           _int(doc.get("left")), research_doc.get("notResearched") is True, answer)
        conversation.add("user", body["message"])
        conversation.add("assistant", reply.reply)
        return reply

    def research(self, mod_ids, *, map_id=None, game=GAME):
        body = {"gameId": game, "modIds": list(dict.fromkeys(mod_ids))[:2]}
        if map_id:
            body["mapId"] = map_id
        doc = self._post("mods/research", body)
        if doc.get("scope") not in ("mod", "pair", "map") or not isinstance(doc.get("claims"), list):
            raise ModsError("bad_answer")
        claims = []
        for item in doc["claims"]:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                sources = _sources(item.get("sources"))
                text = only_returned(_text(item["text"], 1000), sources)
                if sources and text:   # a claim is shown only with its source
                    claims.append(Claim(text, sources))
        return Research(doc["scope"], tuple(claims[:20]), doc.get("noSources") is True or not claims,
                        _text(doc.get("checkedAt"), 40), doc.get("cached") is True, _int(doc.get("left")))

    # Helpers
    def _ok(self, path, body):
        if self._post(path, body).get("ok") is not True:
            raise ModsError("bad_answer")

    def _list(self, doc, *, allow_ok=False):
        if allow_ok and "list" not in doc:
            if doc.get("ok") is not True:
                raise ModsError("bad_answer")
            return None
        found = ModList.read(doc.get("list"))
        if found is None:
            raise ModsError("bad_answer")
        return found


def _answer_read(method):
    """An answer of an unexpected shape (``"core": 5``, a list where a dict belongs) is a bad answer, never a
    TypeError that leaves a Mods page's spinner turning (every page catches ModsError only, 22 Dec review)."""
    import functools

    @functools.wraps(method)
    def call(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except ModsError:
            raise
        except (TypeError, KeyError, ValueError, AttributeError) as error:
            logging.getLogger(__name__).info("%s: an answer Connect couldn't read (%s)", method.__name__,
                                             type(error).__name__)
            raise ModsError("bad_answer") from None
    return call


for _name, _method in list(vars(ModsApi).items()):
    if callable(_method) and not _name.startswith("_"):
        setattr(ModsApi, _name, _answer_read(_method))
del _name, _method


def build_size(history, message, brief):
    """What mods/build counts against BUILD_BUDGET: history, message and brief. Measured as JSON with non-ASCII
    escaped, so it is never less than the server's own count of characters."""
    return len(json.dumps(history)) + len(json.dumps(message)) + len(json.dumps(brief))


def fitting_history(history, message, brief):
    """The most recent HISTORY_MAX entries, oldest dropped first until history, message and brief fit in
    BUILD_BUDGET. The current message is never cut."""
    kept = [{"role": turn["role"], "text": turn["text"][:2000]} for turn in list(history)[-HISTORY_MAX:]]
    while kept and build_size(kept, message, brief) > BUILD_BUDGET:
        kept.pop(0)
    return kept


def normalize_code(text):
    """A typed share code as the server wants it: upper case, spaces and dashes gone; None if it can't be one."""
    if not isinstance(text, str):
        return None
    code = re.sub(r"[\s-]", "", text).upper()
    return code if SHARE_CODE.fullmatch(code) else None


# Presence (0.5.0): Online, Invisible (looks offline to friends, still hosts and joins) or Offline ------------
PRESENCE_MODES = ("online", "invisible", "offline")


def presence_body(mode):
    """presence/set with the 0.5.0 mode (only while the server announces the presenceModes feature). Never
    together with appearOffline: the server refuses both at once."""
    if mode not in PRESENCE_MODES:
        raise ModsError("invalid_request")
    return {"mode": mode}


def presence_mode(doc):
    """The mode in a heartbeat, account/profile or presence/set answer: presenceMode when the server sends it,
    else what appearOffline means today ("offline" or "online"); None when neither is there."""
    if not isinstance(doc, dict):
        return None
    mode = doc.get("presenceMode", doc.get("mode"))
    if mode in PRESENCE_MODES:
        return mode
    if type(doc.get("appearOffline")) is bool:
        return "offline" if doc["appearOffline"] else "online"
    return None
