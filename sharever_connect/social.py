"""Friends and crews on sharever.app (Connect contract 2.4, ``social/*`` and ``worlds/invite|members``).

Blocking calls; the Qt side (social_qt) runs them on a worker thread. Every reply is checked against
the schemas pinned in contracts/connect-contract.v2.json before Connect shows any of it. Handles,
names and ids are never logged: errors carry only a code and the HTTP status.
"""

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from jsonschema import Draft202012Validator

from .device_protocol import _CONTRACT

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
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_INVITE_CODE = re.compile(r"[0-9a-fA-F]{32}")
_HANDLE = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f​-‏‪-‮⁦-⁩]")


class SocialError(Exception):
    """A failed social call: ``code`` (the site's error word, "network" or "bad_answer") and the HTTP status."""

    def __init__(self, code, status=None):
        super().__init__(code)
        self.code = code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code) else "server_error"
        self.status = status if type(status) is int else None


MESSAGES = {
    "unauthorized": "This PC was unlinked on sharever.app. Link it again to see your friends.",
    "already_friends": "You’re already friends.",
    "not_found": "Nobody on Sharever has that handle.",
    "forbidden": "Set a handle on sharever.app first, then friends can find you and you can add them.",
    "conflict": "That changed on sharever.app a moment ago. Refresh and try again.",
    "rate_limited": "Too many requests at once. Wait a minute and try again.",
    "network": "Couldn’t reach Sharever. Check your internet connection.",
    "bad_answer": "Sharever sent an answer Connect couldn’t read. Updating Connect may help.",
    "invalid_request": "Sharever didn’t accept that. Check it and try again.",
}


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

    def __init__(self, base_url, token, opener=urllib.request.urlopen, timeout=TIMEOUT):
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
                code = None
            if error.code in (401, 429):   # whatever the reason given (revoked, unknown device, rate limit)
                code = "unauthorized" if error.code == 401 else "rate_limited"
            raise SocialError(code or {403: "forbidden", 404: "not_found", 409: "conflict"}.get(
                error.code, "server_error"), error.code) from None
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            raise SocialError("network") from None
        try:
            if len(raw) > MAX_REPLY:
                raise ValueError
            doc = json.loads(raw or b"{}")
        except ValueError:
            raise SocialError("bad_answer", status) from None
        if isinstance(doc, dict) and doc.get("error"):
            raise SocialError(str(doc["error"]), status)
        if not _SCHEMAS[ENDPOINTS[path]].is_valid(doc):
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

    def members(self, world_id):
        if not isinstance(world_id, str) or not _UUID.fullmatch(world_id):
            raise SocialError("invalid_request")
        doc = self._post("worlds/members", {"worldId": world_id})
        return Members(plain(doc.get("privacy"), 20), (doc.get("crewId") or "").lower(), plain(doc.get("crewName")),
                       tuple(Person.read(member) for member in doc["members"]))
