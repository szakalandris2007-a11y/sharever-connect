"""Friends and crews on sharever.app (Connect contract 2.4, ``social/*`` and ``worlds/invite|members``).

Blocking calls; the Qt side (social_qt) runs them on a worker thread. Every reply is checked against
the schemas in contracts/connect-wire.v2.json before Connect shows any of it. Handles,
names and ids are never logged: errors carry only a code and the HTTP status.
"""

import json
import logging
import re
import urllib.error
import urllib.request

from sharever_network.backend import open_without_redirects
from dataclasses import dataclass, field

from jsonschema import Draft202012Validator

from .device_protocol import _CONTRACT, REQUESTS_MINOR  # noqa: F401  (REQUESTS_MINOR for social_qt)

SOCIAL_MINOR = 4  # the site answers social/* from contract 2.4 on
PRESENCE_MINOR = 5  # friends carry presence (online, activity, world) from contract 2.5 on
TIMEOUT = 15
MAX_REPLY = 512 * 1024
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
    "presence/set": (   # 2.6 appearOffline, 2.7 hostOptOut: one of them per call
        {"type": "object", "additionalProperties": False, "minProperties": 1, "maxProperties": 1,
         "properties": {"appearOffline": {"type": "boolean"}, "hostOptOut": {"type": "boolean"}}},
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
from .parity import SECRET_KEYS, V28  # noqa: E402  contract 2.8, appParity
_V26 = {**_V26, **V28}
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
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_INVITE_CODE = re.compile(r"[0-9a-fA-F]{32}")
_HANDLE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")


class SocialError(Exception):
    """A failed social call: ``code`` (the site's error word, "network" or "bad_answer") and the HTTP status."""

    def __init__(self, code, status=None, latest=None, reason=None, waiting_for=None, answer=None):
        super().__init__(code)
        self.code = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code) else "server_error"
        self.status = status if type(status) is int else None
        # needs_latest_save (2.7): the world's latest save {"sha256", "sizeBytes", "hostEpoch", "savedAt"}
        self.latest = latest if _LATEST.is_valid(latest) else None
        # conflict (2.9, additive): "busy" while another start or stop runs, "active" while it runs elsewhere
        # final_save_pending (2.12): the host that stopped is still sending its final save
        # stuck (2.13): a start that never finished holds the world (TEST2)
        self.reason = reason if reason in ("busy", "active", "final_save_pending", "stuck") else None
        name = waiting_for.get("name") if isinstance(waiting_for, dict) else None
        self.waiting_for = plain(name, 40) if isinstance(name, str) and name.strip() else None
        # stuck (2.13): whose PC holds the world, whether it may be cleared, and why
        # (detail "final_save_unconfirmed": that PC's final save never reached sharever.app)
        answer = answer if isinstance(answer, dict) else {}
        device = answer.get("deviceName")
        self.device_name = plain(device, 40) if isinstance(device, str) and device.strip() else None
        self.clearable = answer.get("clearable") is True
        self.detail = answer.get("detail") if answer.get("detail") in ("final_save_unconfirmed",) else None


MESSAGES = {
    "unauthorized": "This PC is signed out of sharever.app. Sign in again.",
    "already_friends": "You’re already friends.",
    "not_found": "Nobody on Sharever has that handle.",
    "forbidden": "Set a handle on sharever.app first, then friends can find you and you can add them.",
    "conflict": "That changed on sharever.app a moment ago. Refresh and try again.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
    "network": "Couldn’t reach Sharever. Check your internet connection.",
    "bad_answer": "Sharever sent an answer Connect couldn’t read. Updating Connect may help.",
    "invalid_request": "Sharever didn’t accept that. Check it and try again.",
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


def message(error, action="", overrides=None):
    """What to tell the player about a SocialError (or any other failure). ``overrides`` maps codes
    whose meaning depends on the call (forbidden on an invite is not about handles)."""
    code = getattr(error, "code", "server_error")
    if overrides and code in overrides:
        return overrides[code]
    if code in MESSAGES:
        return MESSAGES[code]
    status = getattr(error, "status", None)
    suffix = f" (error {status})" if status else ""
    return f"Sharever couldn’t {action or 'do that'} right now{suffix}. Try again in a moment."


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
            "hosting": "Hosting", "playing": "Playing"}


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

    @classmethod
    def read(cls, item):
        if not isinstance(item, dict):
            return None
        world = item.get("world") if isinstance(item.get("world"), dict) else {}
        activity = item.get("activity")
        return cls(item.get("online") is True, plain(item.get("lastSeenAt"), 40),
                   activity if activity in ACTIVITY else "", (world.get("worldId") or "").lower(),
                   plain(world.get("name")), world.get("running") is True, world.get("canJoin") is True,
                   world.get("passwordProtected") is True)

    def text(self):
        """"Hosting Crew Ragnarok", "Playing in TestWorld", "Online" or "Offline"."""
        if not self.online:
            return "Offline"
        words = ACTIVITY.get(self.activity, "Online")
        if self.world_name and self.activity in ("hosting", "starting"):
            return f"{words} {self.world_name}" if self.activity == "hosting" else f"Starting {self.world_name}"
        if self.world_name and self.activity == "playing":
            return f"Playing in {self.world_name}"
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


class SocialClient:
    """``token()`` returns the device token or None; ``opener`` is urllib's (a fake in tests)."""

    def __init__(self, base_url, token, opener=open_without_redirects, timeout=TIMEOUT):
        self.base = base_url.rstrip("/") + "/api/public/connect/v1/"
        self.token, self.opener, self.timeout = token, opener, timeout

    def _post(self, path, body):
        try:
            token = self.token()
        except Exception:
            token = None
        if not isinstance(token, str) or not token:
            raise SocialError("unauthorized")
        if not _REQUESTS[path].is_valid(body):
            raise SocialError("invalid_request")
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "Authorization": f"Device {token}"})
        try:
            with self.opener(request, timeout=self.timeout) as response:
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
            raise SocialError(code or {403: "forbidden", 404: "not_found", 409: "conflict"}.get(
                error.code, "server_error"), error.code, doc.get("latest") if isinstance(doc, dict) else None,
                doc.get("reason") if isinstance(doc, dict) else None,
                doc.get("waitingFor") if isinstance(doc, dict) else None,
                answer=doc if isinstance(doc, dict) else None) from None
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
        schema = _SCHEMAS[ENDPOINTS.get(path, path)]   # 2.6 paths keep their reply schema under the path
        if not schema.is_valid(doc):
            doc = drop_unreadable(schema.schema, doc)
        if not schema.is_valid(doc):
            raise SocialError("bad_answer", status)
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
        return tuple(Crew(item["crewId"].lower(), plain(item["name"]), plain(item.get("role"), 20),
                          tuple(Person.read(member) for member in item["members"]),
                          tuple((world["worldId"].lower(), plain(world["name"])) for world in item["worlds"]))
                     for item in doc["crews"])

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

    def parity(self, path, body=None):
        """One contract 2.8 call (parity.V28). ``body`` keys with None are left out; settings never carry a
        password or RCON key. Returns the checked reply."""
        if path not in V28:
            raise SocialError("invalid_request")
        body = {key: value for key, value in (body or {}).items()
                if value is not None or (path, key) == ("worlds/steam-id", "steamId")}   # null clears it
        if isinstance(body.get("settings"), dict):
            body["settings"] = {key: value for key, value in body["settings"].items() if key not in SECRET_KEYS}
            # The site takes typed values only, keys it knows only (build13: "True" as text was a 400).
            from .ark_catalog import typed_settings
            body["settings"], problems = typed_settings(body["settings"])
            if problems:
                log.info("%s: settings the site would refuse, not sent: %s", path,
                         ", ".join(f"{key} ({reason})" for key, reason in sorted(problems.items())))
                raise SocialError("invalid_request")
        if isinstance(body.get("worldId"), str):
            body["worldId"] = body["worldId"].lower()
        try:
            return self._post(path, body)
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
