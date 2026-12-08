"""Contract 2.8 (appParity): manage worlds, crews, friends, the profile and devices from Connect.

Request and reply schemas for every 2.8 endpoint. Requests are strict (the site answers 400 to any
extra key) and Connect checks its own requests before sending; replies may carry fields Connect
doesn't know yet, but every field Connect uses is checked. social.SocialClient registers these and
makes the calls. Passwords, RCON keys, Steam IDs and account names are never logged.
"""

_UUID = "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
WORLD_ID = {"type": "string", "pattern": _UUID}
ID = {"type": "string", "minLength": 1, "maxLength": 64, "pattern": "^[A-Za-z0-9_.:-]+$"}
KEY = {"type": "string", "pattern": "^[A-Za-z0-9_-]{16,128}$"}
PRIVACY = {"enum": ["private", "crew", "invite"]}
STEAM_ID = {"type": "string", "pattern": "^7656119[0-9]{10}$"}
TEXT = {"type": "string", "maxLength": 200}
NAME = {"type": "string", "minLength": 1, "maxLength": 60}
WHEN = {"type": "string", "maxLength": 40}
REVISION = {"type": "integer", "minimum": 0, "maximum": 2**53 - 1}
# Game Studio settings: catalog keys and plain values. Passwords and RCON keys are refused by the site
# and never sent by Connect (SECRET_KEYS).
SETTING_VALUE = {"type": ["boolean", "integer", "number", "string"]}
SETTINGS = {"type": "object", "maxProperties": 400, "propertyNames": {"pattern": "^[A-Za-z][A-Za-z0-9_]{0,63}$"},
            "additionalProperties": SETTING_VALUE}
SECRET_KEYS = ("ServerPassword", "ServerAdminPassword", "SpectatorPassword", "RCONPassword", "AdminPassword")
MOD = {"type": "object", "additionalProperties": False, "required": ["id", "enabled"],
       "properties": {"id": {"type": "string", "pattern": "^[0-9]{5,12}$"}, "label": {"type": "string", "maxLength": 80},
                      "enabled": {"type": "boolean"}}}
MODS = {"type": "array", "maxItems": 200, "items": MOD}
LAUNCH = {"type": "object", "additionalProperties": False, "required": ["branch"],
          "properties": {"branch": {"const": "public"},
                         "flags": {"type": "array", "maxItems": 32, "items": {"type": "string", "maxLength": 64}}}}
ROLE = {"enum": ["owner", "admin", "player", "crew", "friend", "viewer"]}


def _request(required=(), **properties):
    return {"type": "object", "additionalProperties": False, "required": list(required), "properties": properties}


def _reply(required=(), **properties):
    return {"type": "object", "required": list(required), "properties": properties}


OK = _reply(["ok"], ok={"const": True})
WORLD_SUMMARY = _reply(
    ["worldId", "name", "status", "role"],
    worldId=WORLD_ID, name={"type": "string", "maxLength": 120}, game={"type": "string", "maxLength": 40},
    mapId={"type": "string", "maxLength": 80}, status={"type": "string", "maxLength": 40},
    statusLabel={"type": "string", "maxLength": 80}, role={"type": "string", "maxLength": 20}, privacy=PRIVACY,
    crewId={"type": ["string", "null"], "maxLength": 64}, crewName={"type": ["string", "null"], "maxLength": 80},
    hostDeviceId={"type": ["string", "null"], "maxLength": 64}, hostIsThisDevice={"type": "boolean"},
    hostName={"type": ["string", "null"], "maxLength": 80}, revision=REVISION,
    maxPlayers={"type": "integer", "minimum": 1, "maximum": 255}, pve={"type": "boolean"},
    modsCount={"type": "integer", "minimum": 0, "maximum": 1000}, passwordProtected={"type": "boolean"},
    updatedAt=WHEN)
EDITABLE_WORLD = _reply(
    ["worldId", "name", "revision", "canEdit"],
    worldId=WORLD_ID, name={"type": "string", "maxLength": 120}, game={"type": "string", "maxLength": 40},
    mapId={"type": "string", "maxLength": 80}, privacy=PRIVACY, crewId={"type": ["string", "null"], "maxLength": 64},
    revision=REVISION, preset={"type": ["string", "null"], "maxLength": 20}, settings=SETTINGS, mods=MODS,
    launch=LAUNCH, role={"type": "string", "maxLength": 20}, canEdit={"type": "boolean"},
    catalogVersion={"type": ["string", "integer", "null"]},
    iniOverrides={"type": ["string", "null"], "maxLength": 65536},
    gameIniOverrides={"type": ["string", "null"], "maxLength": 65536})
PERSON = {"type": "object", "required": ["userId"],
          "properties": {"userId": ID, "displayName": {"type": ["string", "null"], "maxLength": 80},
                         "handle": {"type": ["string", "null"], "maxLength": 40}}}

# path -> (request schema, reply schema)
V28 = {
    "worlds/list": (_request(), _reply(["worlds"], worlds={"type": "array", "maxItems": 200, "items": WORLD_SUMMARY})),
    "worlds/get": (_request(["worldId"], worldId=WORLD_ID), EDITABLE_WORLD),
    "worlds/create": (
        _request(["name", "mapId", "privacy"], name=NAME, mapId={"type": "string", "minLength": 1, "maxLength": 80},
                 privacy=PRIVACY, crewId=ID, preset={"enum": ["custom", "relaxed", "boosted"]}, settings=SETTINGS,
                 mods=MODS, hostThisDevice={"type": "boolean"}),
        _reply(["worldId", "revision"], worldId=WORLD_ID, revision=REVISION)),
    "worlds/update": (
        _request(["worldId", "expectedRevision"], worldId=WORLD_ID, expectedRevision=REVISION, name=NAME,
                 mapId={"type": "string", "minLength": 1, "maxLength": 80}, settings=SETTINGS, mods=MODS, launch=LAUNCH),
        _reply(["revision"], revision=REVISION)),
    "worlds/privacy": (_request(["worldId", "privacy"], worldId=WORLD_ID, privacy=PRIVACY, crewId=ID), OK),
    "worlds/delete": (_request(["worldId", "confirmName"], worldId=WORLD_ID,
                               confirmName={"type": "string", "minLength": 1, "maxLength": 120}), OK),
    "worlds/member-role": (_request(["worldId", "userId", "role"], worldId=WORLD_ID, userId=ID,
                                    role={"enum": ["player", "admin"]}), OK),
    "worlds/member-remove": (_request(["worldId", "userId"], worldId=WORLD_ID, userId=ID), OK),
    "worlds/leave": (_request(["worldId"], worldId=WORLD_ID), OK),
    "worlds/backup": (_request(["worldId", "idempotencyKey"], worldId=WORLD_ID, idempotencyKey=KEY),
                      _reply(["ok"], ok={"const": True}, commandId={"type": "string", "maxLength": 64})),
    "worlds/snapshots": (
        _request(["worldId"], worldId=WORLD_ID),
        _reply(["snapshots"], snapshots={"type": "array", "maxItems": 10, "items": {
            "type": "object", "required": ["snapshotId", "createdAt"],
            "properties": {"snapshotId": ID, "role": {"enum": ["source", "replica", "crew_replica"]},
                           "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                           "sizeBytes": {"type": "integer", "minimum": 0}, "hostEpoch": {"type": "integer", "minimum": 0},
                           "createdAt": WHEN}}})),
    "worlds/admin": (
        {"type": "object", "additionalProperties": False, "required": ["worldId", "action", "idempotencyKey"],
         "properties": {"worldId": WORLD_ID, "action": {"enum": ["kick", "ban", "unban", "broadcast", "players"]},
                        "steamId": STEAM_ID, "message": {"type": "string", "minLength": 1, "maxLength": 200,
                                                         "pattern": "^[^\\r\\n]+$"},
                        "idempotencyKey": KEY},
         "allOf": [
             {"if": {"properties": {"action": {"enum": ["kick", "ban", "unban"]}}},
              "then": {"required": ["steamId"], "not": {"required": ["message"]}}},
             {"if": {"properties": {"action": {"const": "broadcast"}}},
              "then": {"required": ["message"], "not": {"required": ["steamId"]}}},
             {"if": {"properties": {"action": {"const": "players"}}},
              "then": {"allOf": [{"not": {"required": ["steamId"]}}, {"not": {"required": ["message"]}}]}}]},
        _reply(["ok"], ok={"const": True}, commandId={"type": "string", "maxLength": 64})),
    "worlds/admins": (
        _request(["worldId"], worldId=WORLD_ID),
        _reply(["admins"], admins={"type": "array", "maxItems": 100, "items": {
            "type": "object", "required": ["userId"],
            "properties": {"userId": ID, "displayName": {"type": ["string", "null"], "maxLength": 80},
                           "steamIdSet": {"type": "boolean"}}}})),
    "worlds/steam-id": (
        {"type": "object", "additionalProperties": False, "required": ["worldId", "steamId"],
         "properties": {"worldId": WORLD_ID, "steamId": {"anyOf": [STEAM_ID, {"type": "null"}]}}}, OK),
    "worlds/mark-stopped": (_request(["worldId"], worldId=WORLD_ID), OK),
    "crews/create": (_request(["name"], name={"type": "string", "minLength": 1, "maxLength": 40}),
                     _reply(["crewId"], crewId=ID)),
    "crews/delete": (_request(["crewId"], crewId=ID), OK),
    "crews/leave": (_request(["crewId"], crewId=ID), OK),
    "crews/kick": (_request(["crewId", "userId"], crewId=ID, userId=ID), OK),
    "crews/invite": (_request(["crewId"], crewId=ID),
                     _reply(["inviteCode"], inviteCode={"type": "string", "minLength": 4, "maxLength": 64})),
    "crews/invite-rotate": (_request(["crewId"], crewId=ID),
                            _reply(["inviteCode"], inviteCode={"type": "string", "minLength": 4, "maxLength": 64})),
    "social/friend-remove": (_request(["userId"], userId=ID), OK),
    "social/block": (_request(["userId"], userId=ID), OK),
    "social/unblock": (_request(["userId"], userId=ID), OK),
    "social/blocked": (_request(), _reply(["blocked"], blocked={"type": "array", "maxItems": 500, "items": PERSON})),
    "social/search": (
        _request(["query"], query={"type": "string", "minLength": 2, "maxLength": 40}),
        _reply(["players"], players={"type": "array", "maxItems": 50, "items": {
            **PERSON, "properties": {**PERSON["properties"], "isFriend": {"type": "boolean"},
                                     "pending": {"enum": ["incoming", "outgoing", None]}}}})),
    "account/profile": (_request(), _reply(
        ["displayName"], displayName={"type": ["string", "null"], "maxLength": 80},
        handle={"type": ["string", "null"], "maxLength": 40}, appearOffline={"type": "boolean"},
        hostOptOut={"type": "boolean"})),
    "account/profile-set": (
        {"type": "object", "additionalProperties": False, "minProperties": 1,
         "properties": {"displayName": {"type": "string", "minLength": 1, "maxLength": 40},
                        "handle": {"type": "string", "pattern": "^[a-z0-9_]{3,20}$"}}},
        {"type": "object"}),
    "devices/list": (_request(), _reply(["devices"], devices={"type": "array", "maxItems": 100, "items": {
        "type": "object", "required": ["deviceId", "name"],
        "properties": {"deviceId": ID, "name": {"type": "string", "maxLength": 80},
                       "isThisDevice": {"type": "boolean"}, "lastSeenAt": {"type": ["string", "null"], "maxLength": 40},
                       "online": {"type": "boolean"}, "agentVersion": {"type": ["string", "null"], "maxLength": 40},
                       "revoked": {"type": "boolean"}}}})),
    "devices/revoke": (_request(["deviceId"], deviceId=ID), OK),
}
