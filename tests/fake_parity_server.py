"""A stand-in for sharever.app's world calls (contract 2.8, AppParityRequests), with the site's own rules.

Not Connect's schemas: the rules are written out here as the site has them (its zod shapes), so a body Connect
lets through and the site would refuse fails a test. worlds/create, worlds/update, worlds/privacy, worlds/get,
worlds/list and social/crews. A refusal is the site's 400: {error: "invalid_request", field, reason, keys?},
names only (``detail=False`` answers like a site before that: {error} alone). Nothing here reaches a network.

    server = FakeParityServer(crews={CREW: "Night Raiders"})
    social = SocialClient("https://sharever.app", lambda: "device-token", server)
"""

import io
import json
import re
import urllib.error
import uuid

from sharever_connect.ark_catalog import catalog, typed_value
from sharever_connect.ark_worlds import MAPS
from sharever_connect.parity import IN_GAME

UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SECRET = re.compile(r"password|rcon", re.I)
INI_MAX = 200000
CREATE_KEYS = {"name", "mapId", "privacy", "crewId", "preset", "settings", "mods", "iniOverrides",
               "gameIniOverrides", "hostThisDevice"}
UPDATE_KEYS = {"worldId", "expectedRevision", "name", "mapId", "settings", "mods", "iniOverrides",
               "gameIniOverrides", "launch"}
PRIVACY_KEYS = {"worldId", "privacy", "crewId"}


class Refused(Exception):
    def __init__(self, field, reason, keys=None, status=400, error="invalid_request"):
        super().__init__(field)
        self.field, self.reason, self.keys, self.status, self.error = field, reason, keys, status, error


class Reply:
    def __init__(self, body):
        self.status, self.body = 200, body

    def read(self, limit=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _strict(body, keys):
    extra = [key for key in body if key not in keys]
    if extra:
        raise Refused(extra[0], "unrecognized_keys")


def _text(body, key, low, high, required=False):
    if key not in body:
        if required:
            raise Refused(key, "invalid_type")
        return
    value = body[key]
    if not isinstance(value, str):
        raise Refused(key, "invalid_type")
    if len(value.strip()) < low:
        raise Refused(key, "too_small")
    if len(value.strip()) > high:
        raise Refused(key, "too_big")


def _fits(setting, value):
    """The site's checkValue: a boolean, a number in the game's range, or one line of text, by the key's kind."""
    if setting.type == "boolean":
        return isinstance(value, bool)
    if setting.type in ("float", "integer"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        try:
            typed_value(setting, value)
        except ValueError:
            return False
        return True
    return isinstance(value, str) and "\n" not in value and "\r" not in value


def _settings(settings, nulls=None):
    """ParitySettings, then the catalog: every refused key is named, never a value. ``nulls`` (worlds/update
    only): True takes a null (the key is removed), False is a site whose database can't yet (400 field "config",
    reason "database_check"); None is worlds/create, where a null is no value."""
    if not isinstance(settings, dict):
        raise Refused("settings", "invalid_type")
    if nulls is not None and any(value is None for value in settings.values()):
        if nulls == "schema":   # a site whose settings schema doesn't take null yet (before web 63920f4)
            raise Refused("settings." + next(key for key, value in settings.items() if value is None),
                          "invalid_type")
        if not nulls:
            raise Refused("config", "database_check")
        known = {key.casefold() for key in catalog().settings}
        if any(value is None and key.casefold() not in known for key, value in settings.items()):
            raise Refused("settings", "unknown_or_out_of_range",
                          [key for key, value in settings.items() if value is None and key.casefold() not in known])
        settings = {key: value for key, value in settings.items() if value is not None}
    known = {key.casefold(): item for key, item in catalog().settings.items()}
    bad = []
    for key, value in settings.items():
        if not 1 <= len(key) <= 160:
            raise Refused("settings", "too_big")
        if isinstance(value, bool) or (isinstance(value, (int, float)) and value == value
                                       and abs(value) != float("inf")):
            pass
        elif isinstance(value, str):
            if len(value) > 500:
                raise Refused(f"settings.{key}", "too_big")
        else:
            raise Refused(f"settings.{key}", "invalid_type")
        if SECRET.search(key):
            raise Refused("settings", "forbidden_key", [key])
        if key.casefold().endswith("url"):
            raise Refused("settings", "remote_url", [key])
        setting = known.get(key.casefold())
        if setting is None or not _fits(setting, value):
            bad.append(key)
    if bad:
        raise Refused("settings", "unknown_or_out_of_range", bad)


def _mods(mods):
    """ParityMods: at most 200 strict {id, label (required), enabled}, each id once."""
    if not isinstance(mods, list):
        raise Refused("mods", "invalid_type")
    if len(mods) > 200:
        raise Refused("mods", "too_big")
    seen = set()
    for index, mod in enumerate(mods):
        if not isinstance(mod, dict):
            raise Refused(f"mods.{index}", "invalid_type")
        extra = [key for key in mod if key not in ("id", "label", "enabled")]
        if extra:
            raise Refused(f"mods.{index}", "unrecognized_keys")
        if not isinstance(mod.get("id"), str) or not re.fullmatch(r"\d{5,12}", mod["id"]):
            raise Refused(f"mods.{index}.id", "invalid_string")
        if not isinstance(mod.get("label"), str):
            raise Refused(f"mods.{index}.label", "invalid_type")
        if len(mod["label"]) > 80:
            raise Refused(f"mods.{index}.label", "too_big")
        if not isinstance(mod.get("enabled"), bool):
            raise Refused(f"mods.{index}.enabled", "invalid_type")
        if mod["id"] in seen:
            raise Refused("mods", "custom")
        seen.add(mod["id"])


def _ini(body, key):
    if key not in body:
        return
    text = body[key]
    if not isinstance(text, str):
        raise Refused(key, "invalid_type")
    if len(text) > INI_MAX:
        raise Refused(key, "too_large")
    for line in text.splitlines():
        name = line.split("=", 1)[0].strip()
        if "=" in line and SECRET.search(name):
            raise Refused(key, "forbidden_key", [name])
        if "=" in line and name.casefold().endswith("url"):
            raise Refused(key, "remote_url", [name])


def _launch(body):
    if "launch" not in body:
        return
    launch = body["launch"]
    flags = launch.get("flags", []) if isinstance(launch, dict) else None
    if (not isinstance(launch, dict) or set(launch) - {"branch", "flags"} or launch.get("branch") != "public"
            or not isinstance(flags, list) or len(flags) > 32
            or any(not isinstance(flag, str) or len(flag) > 80 for flag in flags)):
        raise Refused("launch", "invalid_launch")


def _privacy(body, crews):
    """ParityPrivacy, and a crew named exactly when the world is a crew world."""
    if body.get("privacy") not in ("private", "crew", "invite"):
        raise Refused("privacy", "invalid_enum_value")
    crew = body.get("crewId")
    if "crewId" in body and (not isinstance(crew, str) or not UUID.fullmatch(crew)):
        raise Refused("crewId", "invalid_string")
    if (body["privacy"] == "crew") != ("crewId" in body):
        raise Refused("crewId", "custom")
    if crew is not None and crew.lower() not in crews:
        raise Refused("crewId", "forbidden", status=403, error="forbidden")


class FakeParityServer:
    """An opener for SocialClient. ``worlds``: worldId -> the stored world; ``requests``: (path, body) as sent."""

    def __init__(self, crews=None, detail=True, owner=True, nulls=True, later=False):
        # later: the site once the in-game admins and Steam collections are published (web branch, 23 Dec)
        self.later, self.members, self.steam_ids, self.queued = later, {}, {}, []
        self.collections = {"900000001": ["731604991"]}   # public ARK collections the fake Steam knows
        self.crews = {key.lower(): name for key, name in (crews or {}).items()}
        self.detail, self.owner, self.nulls = detail, owner, nulls
        self.worlds, self.requests, self.running = {}, [], set()

    def __call__(self, request, timeout=None):
        path = request.full_url.split("/connect/v1/", 1)[1]
        body = json.loads(request.data)
        self.requests.append((path, body))
        try:
            if not isinstance(body, dict):
                raise Refused("body", "invalid_type")
            if path in IN_GAME and not self.later:   # not on sharever.app yet
                raise Refused("route", "not_found", status=404, error="not_found")
            answer = getattr(self, path.replace("/", "_").replace("-", "_"))(body)
        except Refused as refusal:
            doc = {"error": refusal.error}
            if self.detail and refusal.error == "invalid_request":
                doc.update({"field": refusal.field, "reason": refusal.reason})
                if refusal.keys:
                    doc["keys"] = list(refusal.keys)
            raise urllib.error.HTTPError(request.full_url, refusal.status, "error", {},
                                         io.BytesIO(json.dumps(doc).encode())) from None
        return Reply(json.dumps(answer).encode())

    def world(self, body):
        world_id = body.get("worldId")
        if not isinstance(world_id, str) or not UUID.fullmatch(world_id):
            raise Refused("worldId", "invalid_string")
        if world_id.lower() not in self.worlds:
            raise Refused("worldId", "not_found", status=404, error="not_found")
        return self.worlds[world_id.lower()]

    def worlds_create(self, body):
        _strict(body, CREATE_KEYS)
        _text(body, "name", 1, 60, required=True)
        _text(body, "mapId", 1, 64, required=True)
        if body["mapId"] not in MAPS:
            raise Refused("mapId", "unknown_map")
        _privacy(body, self.crews)
        if "preset" in body and body["preset"] not in ("custom", "relaxed", "boosted"):
            raise Refused("preset", "unknown_preset")
        if "settings" in body:
            _settings(body["settings"])
        if "mods" in body:
            _mods(body["mods"])
        _ini(body, "iniOverrides")
        _ini(body, "gameIniOverrides")
        if "hostThisDevice" in body and not isinstance(body["hostThisDevice"], bool):
            raise Refused("hostThisDevice", "invalid_type")
        world_id = str(uuid.uuid4())
        self.worlds[world_id] = {
            "worldId": world_id, "name": body["name"].strip(), "mapId": body["mapId"], "privacy": body["privacy"],
            "crewId": body.get("crewId"), "revision": 1, "preset": body.get("preset"),
            "settings": dict(body.get("settings") or {}), "mods": list(body.get("mods") or []),
            "launch": {"branch": "public", "flags": []}, "role": "owner", "canEdit": True,
            "iniOverrides": body.get("iniOverrides", ""), "gameIniOverrides": body.get("gameIniOverrides", "")}
        return {"worldId": world_id, "revision": 1}

    def worlds_update(self, body):
        _strict(body, UPDATE_KEYS)
        world = self.world(body)
        revision = body.get("expectedRevision")
        if not isinstance(revision, int) or isinstance(revision, bool) or revision <= 0:
            raise Refused("expectedRevision", "too_small")
        if revision != world["revision"]:
            raise Refused("expectedRevision", "stale", status=409, error="stale_revision")
        _text(body, "name", 1, 60)
        _text(body, "mapId", 1, 64)
        if "mapId" in body and body["mapId"] not in MAPS:
            raise Refused("mapId", "unknown_map")
        if "settings" in body:
            _settings(body["settings"], self.nulls)
            gone = {key.casefold() for key, value in body["settings"].items() if value is None}
            world["settings"] = {key: value for key, value in world["settings"].items()
                                 if key.casefold() not in gone}
            world["settings"].update({key: value for key, value in body["settings"].items() if value is not None})
        if "mods" in body:
            _mods(body["mods"])
            world["mods"] = list(body["mods"])
        _ini(body, "iniOverrides")
        _ini(body, "gameIniOverrides")
        _launch(body)
        for key in ("name", "mapId", "iniOverrides", "gameIniOverrides", "launch"):
            if key in body:
                world[key] = body[key]
        world["revision"] += 1
        return {"revision": world["revision"]}

    def worlds_privacy(self, body):
        _strict(body, PRIVACY_KEYS)
        world = self.world(body)
        if not self.owner:
            raise Refused("worldId", "forbidden", status=403, error="forbidden")
        _privacy(body, self.crews)
        if world["worldId"] in self.running:   # nothing about who plays changes while the world runs
            raise Refused("worldId", "active", status=409, error="conflict")
        world["privacy"], world["crewId"] = body["privacy"], body.get("crewId")
        return {"ok": True}

    def worlds_get(self, body):
        _strict(body, {"worldId"})
        return {**self.world(body), **({"collectionId": self.world(body).get("collectionId")} if self.later else {})}

    # Published later. ``members``: worldId -> {userId: {displayName, admin}}; the caller is "me", the world's owner.
    def worlds_in_game_admins(self, body):
        _strict(body, {"worldId"})
        world = self.world(body)["worldId"]
        return {"people": [{"userId": user, "displayName": facts["displayName"], "admin": user == "me" or facts["admin"],
                            "owner": user == "me", "steamIdSet": user in self.steam_ids, "you": user == "me"}
                           for user, facts in self.members.get(world, {}).items()]}

    def worlds_in_game_admin(self, body):
        _strict(body, {"worldId", "userId", "admin"})
        world = self.world(body)["worldId"]
        if not self.owner:
            raise Refused("worldId", "forbidden", status=403, error="forbidden")
        if body["userId"] == "me":
            raise Refused("userId", "owner")
        if body["userId"] not in self.members.get(world, {}):
            raise Refused("userId", "not_found", status=404, error="not_found")
        self.members[world][body["userId"]]["admin"] = body["admin"]
        return {"ok": True, "commandId": None}

    def worlds_collection(self, body):
        _strict(body, {"worldId", "collectionId"})
        world = self.world(body)
        if not self.owner:
            raise Refused("worldId", "forbidden", status=403, error="forbidden")
        number = body["collectionId"]
        if number is not None and number not in self.collections:
            raise Refused("collectionId", "not_a_public_collection")
        world["collectionId"] = number
        return {"ok": True, "collectionId": number, "items": list(self.collections.get(number, []))}

    def worlds_list(self, body):
        _strict(body, set())
        return {"worlds": [{"worldId": world["worldId"], "name": world["name"], "status": "stopped",
                            "role": world["role"], "mapId": world["mapId"], "privacy": world["privacy"],
                            "crewId": world["crewId"], "crewName": self.crews.get(world["crewId"] or ""),
                            "revision": world["revision"], "modsCount": len(world["mods"])}
                           for world in self.worlds.values()]}
