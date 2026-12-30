"""Who has played a world hosted on this PC, and who was banned from it here (build13 feedback: People tab,
"Played before" with when they were last seen).

Only the PC that runs a world can read its player list (sharever.app keeps just the latest list and gives it
to no other PC yet), so the history lives here: one small file in Connect's state folder, never sent anywhere
and never written to a log. Per world: up to PLAYER_LIMIT players, newest first, and who was banned from
Connect: the names for the world's own ban list.
"""

import json
import logging
import re
import threading
import time
from pathlib import Path
from tempfile import NamedTemporaryFile

PLAYER_LIMIT = 200
WRITE_EVERY = 300   # s: how often "last seen" of those who stay is written, beside when somebody comes or leaves
WORLD_LIMIT = 100
STEAM_ID = re.compile(r"^7656119[0-9]{10}$")
log = logging.getLogger(__name__)


def _name(value):
    return " ".join(str(value or "").split())[:40] or "Player"


class PlayerHistory:
    def __init__(self, path):
        self.path = Path(path)
        self.data = self._read()
        self.here, self.written = {}, 0.0   # who was in each world at the last look; when that was last written
        self.lock, self.made, self.kept = threading.Lock(), 0, 0   # an older text never lands over a newer one

    def _read(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as error:
            log.warning("Couldn't read who played before: %s", type(error).__name__)
            return {}
        worlds = raw.get("worlds") if isinstance(raw, dict) else None
        if not isinstance(worlds, dict):
            return {}
        clean = {}
        for key, world in list(worlds.items())[:WORLD_LIMIT]:
            if not isinstance(world, dict):
                continue
            players = {sid: {"name": _name(p.get("name")), "lastSeen": float(p.get("lastSeen") or 0)}
                       for sid, p in (world.get("players") or {}).items()
                       if STEAM_ID.match(str(sid)) and isinstance(p, dict)
                       and isinstance(p.get("lastSeen"), (int, float))}
            bans = {sid: {"name": _name(b.get("name")), "at": float(b.get("at") or 0)}
                    for sid, b in (world.get("bans") or {}).items() if STEAM_ID.match(str(sid)) and isinstance(b, dict)}
            clean[str(key)] = {"players": players, "bans": bans}
        return clean

    def _write(self):
        self.writing()()

    def writing(self):
        """The file's text as of now, as the step that writes it: any thread can run that."""
        self.made += 1
        text, number = json.dumps({"schema": 1, "worlds": self.data}), self.made

        def write():
            with self.lock:
                if number > self.kept:
                    self.kept = number
                    self._put(text)

        return write

    def _put(self, text):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile("w", encoding="utf-8", dir=self.path.parent, delete=False,
                                    suffix=".tmp") as file:
                file.write(text)
                temporary = Path(file.name)
            temporary.replace(self.path)
        except OSError as error:
            log.warning("Couldn't keep who played before: %s", type(error).__name__)

    def world(self, key):
        return self.data.setdefault(str(key), {"players": {}, "bans": {}})

    def seen(self, key, players, now=None, write=lambda step: step()):
        """Note a player list read from the running world: [{"steamId", "name"}]. Every look counts, so that "last
        seen" is when somebody left, not when they came. ``write`` runs the step that writes the file."""
        now = time.time() if now is None else now
        here = {sid: _name(player.get("name")) for player in players or ()
                if STEAM_ID.match(sid := str(player.get("steamId") or ""))}
        before = self.here.get(str(key), {})
        self.here[str(key)] = here
        if not here and not before:
            return
        world = self.world(key)
        world["players"].update({sid: {"name": name, "lastSeen": now} for sid, name in here.items()})
        if len(world["players"]) > PLAYER_LIMIT:
            newest = sorted(world["players"].items(), key=lambda item: -item[1]["lastSeen"])[:PLAYER_LIMIT]
            world["players"] = dict(newest)
        if here != before or not 0 <= now - self.written < WRITE_EVERY:
            self.written = now
            write(self.writing())

    def banned(self, key, steam_id, name, now=None):
        if STEAM_ID.match(str(steam_id)):
            self.world(key)["bans"][str(steam_id)] = {"name": _name(name), "at": time.time() if now is None else now}
            self._write()

    def unbanned(self, key, steam_id):
        if self.world(key)["bans"].pop(str(steam_id), None) is not None:
            self._write()

    def before(self, key, playing=()):
        """[(steamId, name, last seen)] newest first, without those playing now."""
        now_ids = {str(p.get("steamId")) for p in playing or ()}
        players = self.data.get(str(key), {}).get("players", {})
        return [(sid, p["name"], p["lastSeen"]) for sid, p in
                sorted(players.items(), key=lambda item: -item[1]["lastSeen"]) if sid not in now_ids]

    def names(self, key):
        """{Steam ID: name} of everyone Connect has seen playing or banned here."""
        world = self.data.get(str(key), {})
        return {sid: entry["name"] for kind in ("players", "bans") for sid, entry in world.get(kind, {}).items()}

    def bans(self, key):
        """[(steamId, name)] banned from this world from Connect, newest first."""
        bans = self.data.get(str(key), {}).get("bans", {})
        return [(sid, b["name"]) for sid, b in sorted(bans.items(), key=lambda item: -item[1]["at"])]
