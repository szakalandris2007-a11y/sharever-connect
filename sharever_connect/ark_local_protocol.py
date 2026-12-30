"""Valve A2S queries (loopback by default), the three local ARK maintenance operations and the
fixed-template admin commands (contract v2.3)."""

import secrets
import socket
import struct
import time
import re
from dataclasses import dataclass
from enum import Enum

LOOPBACK = "127.0.0.1"
_PREFIX = b"\xff\xff\xff\xff"


class ObservationError(Exception):
    pass


@dataclass(frozen=True)
class GameQuery:
    session: str
    map: str
    players: int | None


def parse_info(packet):
    if not packet.startswith(_PREFIX + b"I") or len(packet) < 19:
        raise ObservationError("Invalid Steam game query reply.")
    parts = packet[6:].split(b"\0", 4)
    if len(parts) != 5 or len(parts[4]) < 9:
        raise ObservationError("Incomplete Steam game query reply.")
    name, map_name, folder, _, details = parts
    if folder != b"ark_survival_evolved" or details[5:6] != b"d" or details[2] > details[3]:
        raise ObservationError("The query did not identify a dedicated ARK SE server.")
    return GameQuery(name.decode("utf-8", "replace"), map_name.decode("utf-8", "replace"), details[2])


def query_game(port, host=LOOPBACK, timeout=1.0):
    request = _PREFIX + b"TSource Engine Query\0"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout)
        sock.connect((host, port))
        sock.send(request)
        reply = sock.recv(16384)
        if reply.startswith(_PREFIX + b"A") and len(reply) == 9:
            sock.send(request + reply[5:])
            reply = sock.recv(16384)
    return parse_info(reply)


def parse_mod_rules(reply):
    if not reply.startswith(_PREFIX + b"E") or len(reply) < 7:
        raise ObservationError("Invalid Steam rules response.")
    count, = struct.unpack_from("<H", reply, 5)
    if count > 2048:
        raise ObservationError("The Steam rules response has too many entries.")
    fields = reply[7:].split(b"\0")
    if not fields or fields.pop() != b"" or len(fields) != count * 2:
        raise ObservationError("The Steam rules response is incomplete.")
    indexed = {}
    has_active = None
    for key, value in zip(fields[::2], fields[1::2]):
        if key.upper() == b"HASACTIVEMODS_I":
            if has_active is not None or value not in (b"0", b"1"):
                raise ObservationError("Invalid ARK mod presence flag.")
            has_active = value == b"1"
        match = re.fullmatch(rb"MOD([0-9]{1,3})_s", key, re.I)
        if match:
            index = int(match[1])
            entry = re.fullmatch(rb"([0-9]{5,12})(?::[a-fA-F0-9]{32})?", value)
            if index in indexed or not entry:
                raise ObservationError("ARK returned unverifiable Workshop IDs.")
            indexed[index] = entry[1].decode("ascii")
    if sorted(indexed) != list(range(len(indexed))) or has_active is not None and has_active != bool(indexed):
        raise ObservationError("The observed ARK mod order is incomplete.")
    return tuple(indexed[index] for index in range(len(indexed)))


def query_mod_rules(port):
    request = _PREFIX + b"V"
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((LOOPBACK, port))
        sock.settimeout(1.0)
        sock.send(request + _PREFIX)
        packet = sock.recv(16384)
        if packet.startswith(_PREFIX + b"A") and len(packet) == 9:
            sock.send(request + packet[5:])
            packet = sock.recv(16384)
        if packet.startswith(b"\xfe\xff\xff\xff"):
            packet = _join_source_packets(sock, packet)
    return parse_mod_rules(packet)


def _join_source_packets(sock, packet):
    deadline = time.monotonic() + 1
    fragments = {}
    identity = None
    while True:
        if len(packet) < 12 or not packet.startswith(b"\xfe\xff\xff\xff"):
            raise ObservationError("Invalid Steam rules packet fragment.")
        request, total, index, _ = struct.unpack_from("<IBBH", packet, 4)
        if request & 0x80000000 or not 1 <= total <= 32 or index >= total:
            raise ObservationError("Unsupported Steam rules packet fragment.")
        if identity is None:
            identity = (request, total)
        if identity != (request, total) or index in fragments:
            raise ObservationError("Inconsistent Steam rules packet fragments.")
        fragments[index] = packet[12:]
        if len(fragments) == total:
            return b"".join(fragments[n] for n in range(total))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ObservationError("Timed out reading all Steam rules fragments.")
        sock.settimeout(remaining)
        packet = sock.recv(16384)


class LocalOperation(Enum):
    PLAYERS = b"ListPlayers"
    SAVE = b"SaveWorld"
    EXIT = b"DoExit"


def _read(sock, size, deadline):
    buffer = bytearray()
    while len(buffer) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("The ARK server didn’t answer Connect in time. Try again in a moment.")
        sock.settimeout(remaining)
        chunk = sock.recv(size - len(buffer))
        if not chunk:
            raise ObservationError("The connection to the ARK server closed. Try again in a moment.")
        buffer.extend(chunk)
    return bytes(buffer)


def _receive(sock, deadline):
    length, = struct.unpack("<i", _read(sock, 4, deadline))
    if not 10 <= length <= 16384:
        raise ObservationError("Invalid ARK control frame length.")
    frame = _read(sock, length, deadline)
    if not frame.endswith(b"\0\0"):
        raise ObservationError("Invalid ARK control frame terminator.")
    return (*struct.unpack_from("<ii", frame), frame[8:-2])


def _send(sock, request_id, packet_kind, body):
    sock.sendall(struct.pack("<iii", len(body) + 10, request_id, packet_kind) + body + b"\0\0")


SAVE_REPLY_SECONDS = 120   # ARK answers SaveWorld only once it has written the save: seconds for a big world


ANSWER_SECONDS = 8         # how long ARK gets to answer an admin command: it stands still while it saves
UNANSWERED = "Sent, but ARK didn’t answer. It may have worked, so look before you repeat it."


class NoReply(TimeoutError):
    """The command went out and ARK didn't answer in time: it may still be carrying it out."""


class Unanswered(NoReply):
    """A kick, ban, unban or message went out and no answer came back: it may have worked. Its text is UNANSWERED."""


def _control(port, password, body, *, reply=True, reply_seconds=0, sending=lambda: None):
    """Authenticate on the loopback control port, send one fixed command body, return the reply. ``sending`` is
    called right before the command itself goes out: an error after it leaves open whether ARK ran it."""
    deadline = time.monotonic() + 3
    auth_id = secrets.randbelow(2**30) + 1
    command_id = auth_id + 1
    with socket.create_connection((LOOPBACK, port), timeout=1.5) as sock:
        _send(sock, auth_id, 3, password.encode("ascii"))
        for _ in range(3):
            request_id, kind, _ = _receive(sock, deadline)
            if kind == 2:
                if request_id != auth_id:
                    raise ObservationError("The ARK server didn’t accept Connect’s password. Save and stop the "
                                           "world, then start it again.")
                break
        else:
            raise ObservationError("The ARK server didn’t accept Connect’s password. Save and stop the world, then "
                                   "start it again.")
        sending()
        _send(sock, command_id, 2, body)
        if not reply:
            return None
        try:
            request_id, kind, payload = _receive(sock, max(deadline, time.monotonic() + reply_seconds))
        except TimeoutError as error:
            raise NoReply("The ARK server didn’t answer Connect in time. Try again in a moment.") from error
        if (request_id, kind) != (command_id, 0):
            raise ObservationError("Unexpected ARK control acknowledgement.")
        return payload


def _roster(payload):
    rows = tuple(entry for index, separator, entry in (row.partition(b". ") for row in payload.splitlines())
                 if separator and index.strip().isdigit())
    if rows or b"no players" in payload.lower():
        return rows
    raise ObservationError("ARK didn’t report how many players are online. Try again in a moment.")


class Roster(int):
    """How many players are online (an int, as before), with ``names``: their in-game names, and ``people``:
    {"steamId", "name"} of each, at most PLAYER_LIMIT, plain text. Never logged: it prints as the count only."""

    def __new__(cls, count, names=(), people=()):
        roster = super().__new__(cls, count)
        roster.names, roster.people = tuple(names), tuple(people)
        return roster


def _names(rows):
    """The players' names from ListPlayers rows ("Name, 7656..."), printable characters only, at most
    PLAYER_LIMIT of at most 64 characters."""
    names = []
    for row in rows[:PLAYER_LIMIT]:
        name = row.rpartition(b",")[0] if b"," in row else row
        text = "".join(char for char in name.decode("utf-8", "replace").strip() if char.isprintable())[:64].strip()
        if text:
            names.append(text)
    return names


def execute_local(port, password, operation, *, steam_account=None):
    if not isinstance(operation, LocalOperation):
        raise ValueError("Unsupported local ARK operation.")
    if steam_account is not None and (operation is not LocalOperation.PLAYERS
                                      or type(steam_account) is not int
                                      or not 0x0110000100000000 < steam_account < 0x0110000200000000):
        raise ValueError("Invalid local player lookup.")
    payload = _control(port, password, operation.value, reply=operation is not LocalOperation.EXIT,
                       reply_seconds=SAVE_REPLY_SECONDS if operation is LocalOperation.SAVE else 0)
    if operation is LocalOperation.PLAYERS:
        # Compare the optional account in memory. Keep no raw reply: only the count, the names for the save copies'
        # "players", and who they are for the pages that list them (Roster; never logged).
        rows = _roster(payload)
        if steam_account is None:
            return Roster(len(rows), _names(rows), _people(rows))
        expected = str(steam_account).encode("ascii")
        return any(row.rpartition(b",")[2].strip() == expected and b"," in row for row in rows)
    return None


STEAM_ID = re.compile(r"7656119\d{10}")
MESSAGE_LIMIT = 200
PLAYER_LIMIT = 70
NAME_LIMIT = 40


def steam_id(value):
    if not isinstance(value, str) or not STEAM_ID.fullmatch(value):
        raise ValueError("Invalid Steam ID.")
    return value


def chat_message(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= MESSAGE_LIMIT or value != value.strip()
            or not value.isprintable() or "|" in value):
        # ARK's console runs "a|b" as two commands: a "|" would turn a chat message into any admin command.
        raise ValueError("Use plain text on one line, up to 200 characters, without “|”.")
    return value


class AdminAction(Enum):
    PLAYERS = "ListPlayers"
    KICK = "KickPlayer"
    BAN = "BanPlayer"
    UNBAN = "UnbanPlayer"
    BROADCAST = "ServerChat"


@dataclass(frozen=True)
class AdminCommand:
    """One admin command, built only from a fixed template and a validated argument."""
    action: AdminAction
    argument: str | None = None

    def __post_init__(self):
        if not isinstance(self.action, AdminAction):
            raise ValueError("Unsupported admin command.")
        if self.action is AdminAction.PLAYERS:
            if self.argument is not None:
                raise ValueError("Unsupported admin command.")
        elif self.action is AdminAction.BROADCAST:
            chat_message(self.argument)
        else:
            steam_id(self.argument)

    def __repr__(self):
        # Never put a Steam ID or a message into logs or tracebacks.
        return f"AdminCommand({self.action.name})"

    @property
    def body(self):
        if self.argument is None:
            return self.action.value.encode("ascii")
        return f"{self.action.value} {self.argument}".encode("utf-8")


def _player(row):
    name, separator, account = row.rpartition(b",")
    account = account.strip().decode("ascii", "replace")
    if not separator or not STEAM_ID.fullmatch(account):
        return None
    text = "".join(char for char in name.decode("utf-8", "replace").strip() if char.isprintable())
    return {"steamId": account, "name": text[:NAME_LIMIT]}


def _people(rows):
    """[{steamId, name}] from ListPlayers rows, at most PLAYER_LIMIT."""
    return [player for row in rows if (player := _player(row)) is not None][:PLAYER_LIMIT]


def execute_admin(port, password, command):
    """Run ``command``. PLAYERS returns [{steamId, name}] (at most PLAYER_LIMIT); others return None, or raise
    Unanswered when they went out and no answer came back."""
    if not isinstance(command, AdminCommand):
        raise ValueError("Unsupported admin command.")
    sent = []
    try:
        payload = _control(port, password, command.body, reply_seconds=ANSWER_SECONDS,
                           sending=lambda: sent.append(True))
    except (OSError, ObservationError) as error:
        if sent and command.action is not AdminAction.PLAYERS:
            raise Unanswered(UNANSWERED) from error
        raise
    return _people(_roster(payload)) if command.action is AdminAction.PLAYERS else None
