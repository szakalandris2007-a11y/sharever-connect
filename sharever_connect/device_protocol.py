"""Wire validation against the checked-in Connect v2.2 contract."""

import base64
import hashlib
import json
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

from jsonschema import Draft202012Validator

_CONTRACT_PATH = Path(__file__).resolve().parents[1] / "contracts" / "connect-contract.v2.json"
_CONTRACT = json.loads(_CONTRACT_PATH.read_text(encoding="utf-8"))
MAJOR = _CONTRACT["contract"]
# Contract v2.3 (docs/admin-commands-v2.3.md) adds the admin commands and worlds/players on top of the
# checked-in v2.2 export. Connect offers them only to a server that answers with contractMinor >= 3.
MINOR = max(_CONTRACT["contractMinor"], 3)
ADMIN_MINOR = 3
AGENT_VERSION = "0.3.4"
COMMAND_ENDPOINTS = ("commands/claim", "commands/progress", "commands/result", "commands/reconcile")
ENDPOINTS = ("pair/start", "pair/redeem", "heartbeat", "credential/rotate", "worlds/report", "snapshots/report",
             "worlds/players", *COMMAND_ENDPOINTS)
# Host handover (Connect v2.2): advertised only while a file transport for handovers is available.
HANDOVER_FEATURES = ("snapshotManifest", "handoverSource", "handoverTarget")
CLAIM_RESPONSE_LIMIT = _CONTRACT["limits"]["claimResponseMaxBytes"]
COMMAND_TYPES = tuple(_CONTRACT["commandTypes"])
V23_FEATURES = ("worldName",)
ADMIN_COMMAND_TYPES = ("world.players", "world.kick", "world.ban", "world.unban", "world.broadcast", "world.admins")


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
    items = node.get("items")
    if node.get("type") == "array" and isinstance(items, dict) and items.get("enum") == list(COMMAND_TYPES):
        every = [*COMMAND_TYPES, *ADMIN_COMMAND_TYPES]
        node = {**node, "maxItems": len(every), "items": {**items, "enum": every}}
    elif node.get("type") == "array" and isinstance(items, dict) and "commandLease" in items.get("enum", ()):
        every = [*items["enum"], *(feature for feature in V23_FEATURES if feature not in items["enum"])]
        node = {**node, "maxItems": max(node.get("maxItems", 0), len(every)), "items": {**items, "enum": every}}
    return node


# Connect validates its own requests against these schemas before sending them.
_CONTRACT["schemas"] = _v23(_CONTRACT["schemas"])
_CONTRACT["endpoints"]["worlds/players"] = ["PlayersReport", "{ok:true}"]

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


def decode_reply(endpoint, status, headers, raw, now):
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
        return Reply(status, error="unauthorized", retry_after=retry_after, server_date=server_date)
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
                return Reply(status, error=error, retry_after=retry_after, server_date=server_date)
    except (ValueError, ProtocolError, RecursionError):
        pass
    return Reply(status, error="protocol_error")
