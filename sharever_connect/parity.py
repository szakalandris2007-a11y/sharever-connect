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
# The key rule is the site's own (ParitySettings: any text of 1 to 160 characters, then its catalog check). The
# catalog has indexed keys such as "PerLevelStatsMultiplier_Player[7]": build22 kept a letters-only pattern here
# and refused them before anything was sent, so a world from an imported ZIP was never created.
# ark_catalog.typed_settings is what tells a known key from an unknown one, with words a player can read.
SETTING_KEY = {"minLength": 1, "maxLength": 160}
SETTING_TEXT_MAX = 500
SETTING_VALUE = {"type": ["boolean", "integer", "number", "string"], "maxLength": SETTING_TEXT_MAX}
SETTINGS = {"type": "object", "propertyNames": SETTING_KEY, "additionalProperties": SETTING_VALUE}
# worlds/update only (23 Dec): a null takes the stored key away, so the game's default applies again.
# worlds/create has nothing stored to take away and ignores nulls: Connect never sends one there.
SETTINGS_UPDATE = {"type": "object", "propertyNames": SETTING_KEY,
                   "additionalProperties": {**SETTING_VALUE, "type": [*SETTING_VALUE["type"], "null"]}}
# What comes back may be older than today's rules: read loosely, so one long value never hides a world.
SETTINGS_READ = {"type": "object", "propertyNames": SETTING_KEY,
                 "additionalProperties": {"type": ["boolean", "integer", "number", "string"]}}
SECRET_KEYS = ("ServerPassword", "ServerAdminPassword", "SpectatorPassword", "RCONPassword", "AdminPassword")
MOD_ID = {"type": "string", "pattern": "^[0-9]{5,12}$"}
MOD_LABEL_MAX = 80
# Sent (ParityMods): strict, and the label is required. A mod whose name isn't known yet goes as
# "Workshop mod <id>" (mod_label); mod_title reads that back as "no name yet".
MOD = {"type": "object", "additionalProperties": False, "required": ["id", "label", "enabled"],
       "properties": {"id": MOD_ID, "label": {"type": "string", "maxLength": MOD_LABEL_MAX},
                      "enabled": {"type": "boolean"}}}
MODS = {"type": "array", "maxItems": 200, "items": MOD}
MOD_READ = {"type": "object", "additionalProperties": False, "required": ["id", "enabled"],
            "properties": MOD["properties"]}
MODS_READ = {"type": "array", "maxItems": 200, "items": MOD_READ}
LAUNCH = {"type": "object", "additionalProperties": False, "required": ["branch"],
          "properties": {"branch": {"const": "public"},
                         "flags": {"type": "array", "maxItems": 32, "items": {"type": "string", "maxLength": 80}}}}
NO_NAME = "Workshop mod "


def mod_label(mod_id, title=""):
    """The label a mod is sent with: its name, else "Workshop mod <id>" (the site refuses a mod without one)."""
    title = " ".join(str(title or "").split())[:MOD_LABEL_MAX]
    return title or f"{NO_NAME}{mod_id}"


def mod_title(mod_id, label):
    """A mod's name as read from the site: "" when the label only stands in for a name not known yet."""
    label = str(label or "")
    return "" if label == f"{NO_NAME}{mod_id}" else label


def mod_entry(mod_id, title="", enabled=True):
    """One entry of a "mods" list for worlds/create or worlds/update."""
    return {"id": mod_id, "label": mod_label(mod_id, title), "enabled": bool(enabled)}


def repeated_mod(mods):
    """The place (from 0) of the first mod id that is in ``mods`` twice, or None: the site wants each id once."""
    seen = set()
    for index, item in enumerate(mods if isinstance(mods, list) else ()):
        mod_id = item.get("id") if isinstance(item, dict) else None
        if mod_id in seen:
            return index
        seen.add(mod_id)
    return None


# A crew goes with privacy "crew" and with nothing else (the site answers 400 either way).
CREW_ID = WORLD_ID
CREW_RULE = {"if": {"required": ["privacy"], "properties": {"privacy": {"const": "crew"}}},
             "then": {"required": ["crewId"]}, "else": {"not": {"required": ["crewId"]}}}
MAP_ID = {"type": "string", "minLength": 1, "maxLength": 64}
# worlds/update: a revision the site has given out, so never 0
SENT_REVISION = {"type": "integer", "exclusiveMinimum": 0, "maximum": 2**53 - 1}
ROLE = {"enum": ["owner", "admin", "player", "crew", "friend", "viewer"]}


def _request(required=(), **properties):
    return {"type": "object", "additionalProperties": False, "required": list(required), "properties": properties}


def _reply(required=(), **properties):
    return {"type": "object", "required": list(required), "properties": properties}


OK = _reply(["ok"], ok={"const": True})
# A world's link to a mod list (sharever.app 2.13, WorldModlistLink): optional on worlds/list and worlds/get, each
# may be null. modlistLatestRevision is the linked list's newest revision, null with no list or a deleted one.
MODLIST_REVISION = {"type": ["integer", "null"], "exclusiveMinimum": 0, "maximum": 2**53 - 1}
MODLIST_LINK = {"modlistId": {"type": ["string", "null"], "pattern": _UUID}, "modlistRevision": MODLIST_REVISION,
                "modlistSync": {"enum": ["follow", "pinned", None]}, "modlistLatestRevision": MODLIST_REVISION}
# Crew checkpoints (2.14, docs/server-change-crew-checkpoints.md): optional on worlds/list and worlds/get, null with
# none. Loose here on purpose: an odd checkpoint never makes the whole list unreadable; crew_checkpoints.read checks
# every field and leaves out what isn't right.
# lastRollback (2.14, optional): the world went back to an earlier save, by its owner, and when. Loose the same way.
CHECKPOINT = {"checkpoint": {"type": ["object", "null"], "maxProperties": 16},
              "lastRollback": {"type": ["object", "null"], "maxProperties": 16}}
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
    players={"type": ["integer", "null"], "minimum": 0, "maximum": 255},   # 0093: what its host PC says, null: not known
    updatedAt=WHEN, **MODLIST_LINK, **CHECKPOINT)
# sharever.app stores a world's raw INI additions up to 200,000 characters each (ParityIni, worlds_ini_size). The
# client only sends them once server_features says the release is live (SocialModel strips them before that).
INI_OVERRIDE_MAX = 200000
INI_OVERRIDE = {"type": "string", "maxLength": INI_OVERRIDE_MAX}
EDITABLE_WORLD = _reply(
    ["worldId", "name", "revision", "canEdit"],
    worldId=WORLD_ID, name={"type": "string", "maxLength": 120}, game={"type": "string", "maxLength": 40},
    mapId={"type": "string", "maxLength": 80}, privacy=PRIVACY, crewId={"type": ["string", "null"], "maxLength": 64},
    revision=REVISION, preset={"type": ["string", "null"], "maxLength": 20}, settings=SETTINGS_READ, mods=MODS_READ,
    launch=LAUNCH, role={"type": "string", "maxLength": 20}, canEdit={"type": "boolean"},
    catalogVersion={"type": ["string", "integer", "null"]},
    iniOverrides={"type": ["string", "null"], "maxLength": INI_OVERRIDE_MAX},
    gameIniOverrides={"type": ["string", "null"], "maxLength": INI_OVERRIDE_MAX}, **MODLIST_LINK, **CHECKPOINT)
PERSON = {"type": "object", "required": ["userId"],
          "properties": {"userId": ID, "displayName": {"type": ["string", "null"], "maxLength": 80},
                         "handle": {"type": ["string", "null"], "maxLength": 40}}}

# path -> (request schema, reply schema)
V28 = {
    "worlds/list": (_request(), _reply(["worlds"], worlds={"type": "array", "maxItems": 200, "items": WORLD_SUMMARY})),
    "worlds/get": (_request(["worldId"], worldId=WORLD_ID), EDITABLE_WORLD),
    "worlds/create": (
        {**_request(["name", "mapId", "privacy"], name=NAME, mapId=MAP_ID,
                    privacy=PRIVACY, crewId=CREW_ID, preset={"enum": ["custom", "relaxed", "boosted"]},
                    settings=SETTINGS, mods=MODS, hostThisDevice={"type": "boolean"}, iniOverrides=INI_OVERRIDE,
                    gameIniOverrides=INI_OVERRIDE), **CREW_RULE},
        _reply(["worldId", "revision"], worldId=WORLD_ID, revision=REVISION)),
    "worlds/update": (
        _request(["worldId", "expectedRevision"], worldId=WORLD_ID, expectedRevision=SENT_REVISION, name=NAME,
                 mapId=MAP_ID, settings=SETTINGS_UPDATE, mods=MODS, launch=LAUNCH,
                 iniOverrides=INI_OVERRIDE, gameIniOverrides=INI_OVERRIDE),
        _reply(["revision"], revision=REVISION)),
    "worlds/privacy": ({**_request(["worldId", "privacy"], worldId=WORLD_ID, privacy=PRIVACY, crewId=CREW_ID),
                        **CREW_RULE}, OK),
    "worlds/delete": (_request(["worldId", "confirmName"], worldId=WORLD_ID,
                               confirmName={"type": "string", "minLength": 1, "maxLength": 60}), OK),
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
                                                         # one printable line without "|", as the site reads it
                                                         "pattern": "^[^\\x00-\\x1f\\x7f|]+$"},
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
                       # 2.13: when the PC was linked (the "New PC linked" notice). No length cap, as on the site:
                       # an odd one is cut when read and never hides a PC from that notice.
                       "linkedAt": {"type": ["string", "null"]},
                       "online": {"type": "boolean"}, "agentVersion": {"type": ["string", "null"], "maxLength": 40},
                       "revoked": {"type": "boolean"}}}})),
    "devices/revoke": (_request(["deviceId"], deviceId=ID), OK),
}

# Deleted worlds stay with sharever.app for 7 days (0.5.6), from db 0089 on; asked only once worlds/deleted answers
# (social.PROBES). worlds/delete answers restorableUntil from then on.
TRASH = {
    "worlds/deleted": (_request(), _reply(["worlds"], worlds={"type": "array", "maxItems": 200, "items": {
        "type": "object", "required": ["worldId", "restorableUntil"],
        "properties": {"worldId": WORLD_ID, "name": {"type": ["string", "null"], "maxLength": 60},
                       "map": {"type": ["string", "null"], "maxLength": 80}, "deletedAt": WHEN,
                       "restorableUntil": WHEN}}})),
    "worlds/restore": (_request(["worldId"], worldId=WORLD_ID),
                       _reply(["worldId"], worldId=WORLD_ID, revision=REVISION)),
    "worlds/purge": (_request(["worldId"], worldId=WORLD_ID), OK),
}
# Not on sharever.app yet (Dec 2026), so not part of the pinned contract. Who may use ARK's admin commands in a
# world: a 404 on the first means "not there", and the People tab then works with this PC's own list
# (ingame_admins). No reply has a Steam ID in it, only whether the person's is known. The owner is always on it.
# (worlds/in-game-admin-ids has the IDs themselves for the hosting PC; Connect gets them with world.admins instead.)
IN_GAME = {
    "worlds/in-game-admins": (
        _request(["worldId"], worldId=WORLD_ID),
        _reply(["people"], people={"type": "array", "maxItems": 200, "items": {
            "type": "object", "required": ["userId", "admin", "steamIdSet"],
            "properties": {"userId": ID, "displayName": {"type": ["string", "null"], "maxLength": 80},
                           "admin": {"type": "boolean"}, "steamIdSet": {"type": "boolean"},
                           "owner": {"type": "boolean"},
                           "you": {"type": "boolean"}}}})),
    "worlds/in-game-admin": (
        _request(["worldId", "userId", "admin"], worldId=WORLD_ID, userId=ID, admin={"type": "boolean"}), OK),
    # The Steam collection with the world's mods, null to take it away. Only sent where worlds/get has the key.
    "worlds/collection": (
        _request(["worldId", "collectionId"], worldId=WORLD_ID,
                 collectionId={"type": ["string", "null"], "pattern": "^[0-9]{5,12}$"}), OK),
}
