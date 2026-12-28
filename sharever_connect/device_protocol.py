"""Wire validation against the checked-in Connect v2.2 contract."""

import base64
import hashlib
import json
import logging
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

from jsonschema import Draft202012Validator

# Connect checks the wire against connect-wire.v2.json: the v2.2 export plus the additions below. It
# stays tolerant on purpose (a newer site may add fields; an older one leaves out later ones).
# contracts/connect-contract.v2.json is the site's own current export (2.13), pinned for the tests,
# which check that everything Connect sends is valid there too.
_CONTRACT_PATH = Path(__file__).resolve().parents[1] / "contracts" / "connect-wire.v2.json"
_CONTRACT = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
MAJOR = _CONTRACT["contract"]
# Contract v2.3 (docs/admin-commands-v2.3.md) adds the admin commands and worlds/players on top of the
# checked-in v2.2 export. Connect offers them only to a server that answers with contractMinor >= 3.
MINOR = max(_CONTRACT["contractMinor"], 3)
ADMIN_MINOR = 3
AGENT_VERSION = "0.5.10"
COMMAND_ENDPOINTS = ("commands/claim", "commands/progress", "commands/result", "commands/reconcile")
ENDPOINTS = ("pair/start", "pair/redeem", "heartbeat", "credential/rotate", "worlds/report", "snapshots/report",
             "worlds/players", *COMMAND_ENDPOINTS)
# Host handover (Connect v2.2): advertised only while a file transport for handovers is available.
HANDOVER_FEATURES = ("snapshotManifest", "handoverSource", "handoverTarget")
CLAIM_RESPONSE_LIMIT = _CONTRACT["limits"]["claimResponseMaxBytes"]
COMMAND_TYPES = tuple(_CONTRACT["commandTypes"])
V23_FEATURES = ("worldName",)
# Contract v2.6: Connect asks sharever.app to start, save or stop a world (worlds/request) and lets the
# player appear offline (presence/set). Advertised only to a site speaking 2.6 or newer.
REQUESTS_MINOR = 6
V26_FEATURES = ("worldRequests", "presenceVisibility")
# 0.5.0 (migration 0078): with this feature the heartbeat and account/profile carry presenceMode (online, invisible
# or offline). Sent with the 2.6 features: a site that doesn't know it ignores it.
PRESENCE_FEATURES = ("presenceModes",)
# 0093: this Connect says itself which friend's world it plays in ("playing"); an older site drops the name and the field.
PLAYING_FEATURES = ("playingNow",)
# Contract v2.7 (crew hosting): every crew PC keeps copies of the crew's worlds. The heartbeat says
# which save this PC hosts last (reported.worlds[id].latestSave) and which copies it keeps
# (reported.replicas), so sharever.app knows who can continue a world right where it stopped.
CREW_MINOR = 7
V27_FEATURES = ("crewReplicas",)
PARITY_MINOR = 8                       # contract 2.8: manage worlds, crews, friends, profile and devices from Connect
V28_FEATURES = ("appParity",)
# Contract 2.10: hostOnline/canJoin on worlds, reason words on 401/403/409/410, baseUrl + basePath.
# Connect reads all of them, so it says so to a site that speaks 2.10.
SITE_FLOOR_MINOR = 10
# 2.11 effectiveStatus/startingOn, 2.12 finalSave and final_save_pending, 2.13 stuck (ClaimHostStuck, detail
# final_save_unconfirmed), presenceMode and the modlist link fields: Connect handles them all, so it says 13 to a
# site that speaks it, and the site's own minor to a 2.10-2.12 site.
SITE_MINOR = 13
# Contract 2.14 (docs/server-change-crew-checkpoints.md): crew checkpoints while a web world runs. Connect packs
# and offers them, reports them (snapshots/report kind "checkpoint") and advertises crewCheckpoints only to a site
# that speaks 2.14 or newer; to an older one nothing changes.
CHECKPOINT_SITE_MINOR = 14
V214_FEATURES = ("crewCheckpoints",)
ADMIN_COMMAND_TYPES = ("world.players", "world.kick", "world.ban", "world.unban", "world.broadcast", "world.admins")
# This Connect keeps every world's in-game admins apart, and takes a list ahead of a world's first start. The apps
# before it wrote one list for all their web worlds, so sharever.app sends world.admins only to a PC that says this
# (capabilities.games.ark_se). An older site ignores it.
ADMINS_PER_WORLD = "adminsPerWorld"


def command_types(server_minor):
    """The command types to advertise to a server speaking ``server_minor``."""
    return COMMAND_TYPES + (ADMIN_COMMAND_TYPES if (server_minor or 0) >= ADMIN_MINOR else ())


def _v23(node):
    """The pinned v2.2 schemas with v2.3's command list: every array of command types also
    accepts the admin types (Heartbeat capabilities, at most 12)."""
    if isinstance(node, list):
        return [_v23(item) for item in node]
    if not isinstance(node, dict):
        return node
    node = {key: _v23(value) for key, value in node.items()}
    every = [*COMMAND_TYPES, *ADMIN_COMMAND_TYPES]
    if node.get("enum") == list(COMMAND_TYPES):
        # A single command type too (HeartbeatResponse.uncertainCommands[].type): an uncertain admin
        # command must not make the whole heartbeat unreadable.
        node = {**node, "enum": every}
    items = node.get("items")
    if node.get("type") == "array" and isinstance(items, dict) and items.get("enum") == every:
        node = {**node, "maxItems": len(every)}
    elif node.get("type") == "array" and isinstance(items, dict) and "commandLease" in items.get("enum", ()):
        every = [*items["enum"], *(feature for feature in V23_FEATURES if feature not in items["enum"])]
        node = {**node, "maxItems": max(node.get("maxItems", 0), len(every)), "items": {**items, "enum": every}}
    return node


# Connect validates its own requests against these schemas before sending them.
_CONTRACT["schemas"] = _v23(_CONTRACT["schemas"])
_CONTRACT["endpoints"]["worlds/players"] = ["PlayersReport", "{ok:true}"]
_REPORTED = _CONTRACT["schemas"]["Heartbeat"]["properties"]["reported"]
_FEATURES = _REPORTED["properties"]["capabilities"]["properties"]["features"]
_FEATURES["items"]["enum"] = [*_FEATURES["items"]["enum"],
                              *(name for name in (*V26_FEATURES, *PRESENCE_FEATURES, *PLAYING_FEATURES, *V27_FEATURES, *V28_FEATURES, *V214_FEATURES)
                                if name not in _FEATURES["items"]["enum"])]
SAVE_FINGERPRINT = {
    "type": "object", "additionalProperties": False, "required": ["sha256", "sizeBytes", "hostEpoch", "savedAt"],
    "properties": {"sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                   "sizeBytes": {"type": "integer", "minimum": 1, "maximum": 68719476736},
                   "hostEpoch": {"type": "integer", "minimum": 1, "maximum": 2**53 - 1},
                   "savedAt": {"type": "string", "maxLength": 40}},
}
_REPORTED["properties"]["worlds"]["additionalProperties"]["properties"]["latestSave"] = SAVE_FINGERPRINT
# Contract 2.12: true only on the save a world stopped with, sent with that latestSave by the PC that hosted it.
_REPORTED["properties"]["worlds"]["additionalProperties"]["properties"]["finalSave"] = {"type": "boolean"}
# 0093, both optional: how many ARK says play in the world here, and the friend's world this PC plays in.
_REPORTED["properties"]["worlds"]["additionalProperties"]["properties"]["players"] = {
    "type": "integer", "minimum": 0, "maximum": 255}
# 0.5.9, optional: when ARK's server was started here, in sharever.app's time; an older site drops it.
_REPORTED["properties"]["worlds"]["additionalProperties"]["properties"]["startedAt"] = {
    "type": "string", "pattern": r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$"}
_REPORTED["properties"]["playing"] = _REPORTED["properties"]["worlds"]["propertyNames"]
_REPORTED["properties"]["replicas"] = {
    "type": "object", "maxProperties": 50, "propertyNames": _REPORTED["properties"]["worlds"]["propertyNames"],
    "additionalProperties": SAVE_FINGERPRINT}
_FEATURES["maxItems"] = max(_FEATURES.get("maxItems", 0), 20)
# Mods 0.5.0 (migration 0078): pair/start may carry this install's id (install_id.py), so signing in again on
# this PC reuses its own row. The live schema is a plain object: an older server ignores the field.
_CONTRACT["schemas"]["PairStartRequest"]["properties"]["installId"] = {"type": "string", "pattern": "^[0-9a-f]{32}$"}
# Contract 2.14 (crew checkpoints, all optional): a source report may say it is a checkpoint taken during play, and
# carry the snapshot seq and when it was saved. Sent only to a 2.14 site; the 2.13 schema takes extra keys.
_SNAPSHOT_REPORT = _CONTRACT["schemas"]["SnapshotReport"]["properties"]
_SNAPSHOT_REPORT["kind"] = {"enum": ["final", "checkpoint"]}
_SNAPSHOT_REPORT["seq"] = {"type": "integer", "minimum": 1, "maximum": 2**53 - 1}
_SNAPSHOT_REPORT["savedAt"] = {"type": "string", "minLength": 1, "maxLength": 40}
_CONTRACT["errors"].setdefault("fenced", 409)   # v2.6: another PC hosts the world now

_CLAIM_TOKEN = {"type": "string", "pattern": "^shvc_[0-9a-f]{64}$"}
_COMMAND_TIME = {"type": "string", "maxLength": 40,
                 "pattern": r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$"}

_SCHEMAS = {name: Draft202012Validator(schema) for name, schema in _CONTRACT["schemas"].items()}
# The deployed connect_rotate SQL returns these three fields. Unlike a redeem,
# rotation does not reissue scopes in this response; retain the redeemed scopes.
_redeem = _CONTRACT["schemas"]["PairRedeemResponse"]
_SCHEMAS["RotateResponse"] = Draft202012Validator(
    {**_redeem, "required": [key for key in _redeem["required"] if key != "scopes"]}
)
_SCHEMAS["WorldReportAck"] = Draft202012Validator({
    "type": "object", "properties": {"ok": {"const": True}}, "required": ["ok"],
})
_UUID = _CONTRACT["schemas"]["WorldReport"]["properties"]["worldId"]
_SCHEMAS["PlayersReport"] = Draft202012Validator({
    "type": "object", "additionalProperties": False,
    "required": ["contract", "worldId", "hostEpoch", "observedAt", "players"],
    "properties": {
        "contract": {"const": 2}, "worldId": _UUID,
        "hostEpoch": _CONTRACT["schemas"]["WorldReport"]["properties"]["hostEpoch"],
        "observedAt": _COMMAND_TIME,
        "players": {"type": "array", "maxItems": 70, "items": {
            "type": "object", "additionalProperties": False, "required": ["steamId", "name"],
            "properties": {"steamId": {"type": "string", "pattern": "^7656119[0-9]{10}$"},
                           "name": {"type": "string", "maxLength": 40}},
        }},
    },
})
_SCHEMAS["SnapshotReportAck"] = Draft202012Validator({
    "type": "object", "properties": {"snapshotId": _CONTRACT["schemas"]["SnapshotReport"]["properties"]["sourceSnapshotId"]},
    "required": ["snapshotId"],
})
_SCHEMAS["ClaimEnvelope"] = Draft202012Validator({"oneOf": [
    {"type": "object", "properties": {"command": {"type": "null"}},
     "required": ["command"], "additionalProperties": False},
    {"type": "object", "properties": {"command": {"type": "object"}, "claimToken": _CLAIM_TOKEN},
     "required": ["command", "claimToken"], "additionalProperties": False},
]})
_SCHEMAS["CommandResultAck"] = Draft202012Validator({
    "type": "object", "properties": {"ok": {"const": True}, "late": {"type": "boolean"}},
    "required": ["ok", "late"], "additionalProperties": False,
})
_SCHEMAS["CommandLease"] = Draft202012Validator({
    "type": "object", "properties": {"expiresAt": _COMMAND_TIME, "leaseCapAt": _COMMAND_TIME},
    "required": ["expiresAt", "leaseCapAt"], "additionalProperties": False,
})
# Validate an actionable envelope separately so an unknown command can still be
# rejected with its original claim token. SQL emits ISO timestamps with offsets.
_command_branch = _CONTRACT["schemas"]["ConnectCommand"]["oneOf"][0]
_SCHEMAS["CommandEnvelope"] = Draft202012Validator({
    **_command_branch,
    "additionalProperties": False,
    "properties": _command_branch["properties"] | {
        "type": {"type": "string", "maxLength": 80}, "payload": {},
        "issuedAt": _COMMAND_TIME, "expiresAt": _COMMAND_TIME,
    },
})
_REPLY_SCHEMA = {
    "credential/rotate": "RotateResponse", "worlds/report": "WorldReportAck", "worlds/players": "WorldReportAck", "snapshots/report": "SnapshotReportAck",
    "commands/claim": "ClaimEnvelope", "commands/result": "CommandResultAck", "commands/progress": "CommandLease",
}


class ProtocolError(Exception):
    pass


@dataclass(frozen=True)
class Reply:
    status: int = 0
    body: dict | None = field(default=None, repr=False)
    error: str = "connection_lost"
    retry_after: float = 0
    server_date: float | None = None
    reason: str | None = None   # 2.10: why a credential was refused, "revoked" or "expired"


def new_pkce():
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def validate(schema, body):
    if not _SCHEMAS[schema].is_valid(body):
        raise ProtocolError
    return body


ACCOUNT_NAME_LIMIT = 40
# Line/paragraph separators and bidirectional overrides could disguise a name.
_HIDDEN_FORMATTING = frozenset("\u2028\u2029\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def account_display_name(body):
    """The optional public account name in a heartbeat reply, or None.

    Untrusted display text: absent, non-string, blank, longer than
    ACCOUNT_NAME_LIMIT or containing control characters all yield None.
    It is never an e-mail address and is never stored or logged.
    """
    account = body.get("account") if isinstance(body, dict) else None
    if not isinstance(account, dict):
        return None
    name = account.get("displayName")  # "handle" is not shown, so it is not needed
    if not isinstance(name, str):
        return None
    if any(ord(char) < 32 or 0x7F <= ord(char) < 0xA0 or char in _HIDDEN_FORMATTING for char in name):
        return None
    name = name.strip()
    if not 1 <= len(name) <= ACCOUNT_NAME_LIMIT or "@" in name:
        return None
    return name


def encode_request(endpoint, payload):
    if endpoint not in ENDPOINTS:
        raise ProtocolError
    schema = _CONTRACT["endpoints"][endpoint][0]
    if schema:
        validate(schema, payload)
    elif payload != {}:
        raise ProtocolError
    data = json.dumps(payload, allow_nan=False, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(data) > _CONTRACT["limits"]["requestBodyBytes"]:
        raise ProtocolError
    return data


def timestamp(value):
    try:
        # PostgreSQL may provide a Z suffix or an explicit timezone offset.
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError
        return parsed.timestamp()
    except (ValueError, TypeError, OverflowError, OSError):
        raise ProtocolError from None


def http_date(value):
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
        return parsed.timestamp() if parsed.tzinfo else None
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _json_object(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return value


def _invalid_constant(_):
    raise ValueError("Invalid JSON number")


def _credential_reason(raw):
    """"revoked" or "expired" from a refused call's JSON body (2.10), else None. Never trusted for more."""
    try:
        body = json.loads(raw.decode("utf-8")) if raw and len(raw) <= 4096 else None
    except (ValueError, UnicodeDecodeError, RecursionError):
        return None
    reason = body.get("reason") if isinstance(body, dict) else None
    return reason if reason in ("revoked", "expired") else None


_log = logging.getLogger("sharever_connect.device_protocol")
_WORD = re.compile(r"[a-z_]{1,40}")


def decode_reply(endpoint, status, headers, raw, now):
    """The checked reply. Every call leaves one log line: endpoint, HTTP status and error code (never a body)."""
    reply = _decode_reply(endpoint, status, headers, raw, now)
    _log.info("%s %s %s", endpoint, status, reply.error or "ok")
    return reply


def _decode_reply(endpoint, status, headers, raw, now):
    if len(raw) > CLAIM_RESPONSE_LIMIT:
        return Reply(status, error="protocol_error")
    server_date = http_date(headers.get("date"))
    retry = headers.get("retry-after", "").strip()
    if retry.isascii() and retry.isdigit() and len(retry) <= 12:
        retry_after = int(retry)
    else:
        retry_date = http_date(retry)
        retry_after = max(0, retry_date - (server_date if server_date is not None else now)) if retry_date else 0
    if status == 401:
        if headers.get("x-sharever-contract") != str(MAJOR):
            # Not Connect's own part of sharever.app (the hosting before it, a proxy, a hotel's page): it says
            # nothing about this PC's key.
            return Reply(status, retry_after=retry_after, server_date=server_date)
        return Reply(status, error="unauthorized", retry_after=retry_after, server_date=server_date,
                     reason=_credential_reason(raw))
    if status == 429:
        return Reply(status, error="rate_limited", retry_after=retry_after, server_date=server_date)
    if status == 0 or status >= 500:
        return Reply(status, retry_after=retry_after, server_date=server_date)
    if (headers.get("x-sharever-contract") != str(MAJOR)
            or headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json"
            or "no-store" not in {part.strip().lower() for part in headers.get("cache-control", "").split(",")}):
        return Reply(status, error="protocol_error")
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object, parse_constant=_invalid_constant)
        if status == 200:
            schema = _REPLY_SCHEMA.get(endpoint, _CONTRACT["endpoints"][endpoint][1])
            return Reply(status, validate(schema, body), "", retry_after, server_date)
        if type(body) is dict:
            error = body.get("error")
            if isinstance(error, str) and (_CONTRACT["errors"].get(error) == status
                                          or (status, error) == (413, "invalid_request")):
                return Reply(status, error=error, retry_after=retry_after, server_date=server_date,
                             reason=_credential_reason(raw))
            if isinstance(error, str) and _WORD.fullmatch(error) and error not in _CONTRACT["errors"] and 400 <= status < 500:
                # A newer site's error word (0.4.8): keep it, so the caller says "couldn't" instead of
                # treating the whole contract as broken.
                return Reply(status, error=error, retry_after=retry_after, server_date=server_date)
    except (ValueError, ProtocolError, RecursionError):
        pass
    return Reply(status, error="protocol_error")
