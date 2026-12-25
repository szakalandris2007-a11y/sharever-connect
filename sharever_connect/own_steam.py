"""The Steam account you play ARK with (0.5.3): in every world you create, and in every world whose creator makes you
one, you are an admin in ARK without having to deal with it.

sharever.app keeps it world by world. Here it is kept per Sharever account, protected for this Windows user (DPAPI)
like the sign-in, from one of two sources:

* ``steam``: you gave it with a press (New world's switch, or Add my Steam account). It always wins.
* ``played``: the account you were last in a world with, seen right after a join that worked while this Sharever account
  was signed in. The PC that hosts the world sees that account anyway.

The account that merely happens to be signed in to Steam says nothing: a PC can be shared. Another one later changes
nothing in a world that has one; a join with it says so once. A world you made with the switch off is left out until
you ask for it there.

``look`` never replaces an account a world already has, and sends nothing for someone who isn't an admin in ARK there.
It runs on SocialModel's worker. The Steam ID is never in a log, a message or a repr.
"""

import json
import logging
import os
import threading
from pathlib import Path

from .device_store import CredentialStorageError, CurrentUserDPAPI
from .player_history import STEAM_ID

log = logging.getLogger("sharever_connect.own_steam")
ACCOUNTS_KEPT = 8      # Sharever accounts remembered on this PC; the oldest is forgotten first
WORLDS_KEPT = 500      # worlds remembered per account
RECORD_MOST = 1 << 20
PEOPLE, SET = "worlds/in-game-admins", "worlds/steam-id"
NONE, FINE, GIVEN, MISSING, OTHER = "none", "fine", "given", "missing", "other"   # look's and joined's answers


class OwnProtection(CurrentUserDPAPI):
    entropy = b"Sharever Connect own Steam account"


def _steam(value):
    return value if isinstance(value, str) and STEAM_ID.fullmatch(value) else None


def _words(value):
    return [word for word in value if isinstance(word, str)] if isinstance(value, list) else []


def _empty():
    return {"steam": None, "played": None, "worlds": [], "told": [], "off": [], "sent": {}}


class OwnSteam:
    def __init__(self, path, protection=None):
        self.path = Path(path) if path is not None else None
        self.protection = protection if protection is not None else OwnProtection()
        self.lock = threading.RLock()
        self.accounts = None    # {account key: _empty()'s fields} once read

    def _read(self):
        if self.accounts is not None:
            return self.accounts
        found = {}
        if self.path is not None:
            try:
                data = self.path.read_bytes()
                record = json.loads(self.protection.unprotect(data)) if 0 < len(data) <= RECORD_MOST else {}
                accounts = record.get("accounts") if record.get("version") == 1 else None
                for key, kept in (accounts or {}).items():
                    sent = kept.get("sent")
                    found[key] = {"steam": _steam(kept.get("steam")), "played": _steam(kept.get("played")),
                                  "worlds": _words(kept.get("worlds")), "told": _words(kept.get("told")),
                                  "off": _words(kept.get("off")),
                                  "sent": {world: steam for world, steam in sent.items() if _steam(steam)}
                                  if isinstance(sent, dict) else {}}
            except FileNotFoundError:
                pass
            except (OSError, ValueError, AttributeError, CredentialStorageError) as error:
                log.warning("Your Steam account couldn't be read (%s): the next join or press gives it again",
                            type(error).__name__)
                found = {}
        self.accounts = found
        return found

    def _write(self):
        while len(self.accounts) > ACCOUNTS_KEPT:
            self.accounts.pop(next(iter(self.accounts)))
        if self.path is None:
            return
        try:
            sealed = self.protection.protect(json.dumps({"version": 1, "accounts": self.accounts}).encode("utf-8"))
            self.path.parent.mkdir(parents=True, exist_ok=True)
            staged = self.path.with_name(self.path.name + ".tmp")
            staged.write_bytes(sealed)
            os.replace(staged, self.path)
        except (OSError, CredentialStorageError) as error:
            log.warning("Your Steam account couldn't be kept (%s)", type(error).__name__)

    def _of(self, account):
        return self._read().get(account) or _empty()

    def _put(self, account, **fields):
        kept = {**self._of(account), **fields}
        self.accounts.pop(account, None)   # the account used last is forgotten last
        self.accounts[account] = kept
        self._write()

    def known(self, account):
        """The Steam ID of ``account``: the one given with a press, else the one played with. None: neither yet."""
        with self.lock:
            kept = self._of(account)
            return kept["steam"] or kept["played"]

    def keep(self, account, steam_id):
        """``account`` said this is theirs. Another one than before starts with no world that has it."""
        steam = _steam(str(steam_id))
        if account is None or steam is None:
            return False
        with self.lock:
            self._put(account, steam=steam, worlds=self._of(account)["worlds"] if steam == self.known(account) else [])
        return True

    def played(self, account, steam_id):
        """``account`` was in a world with this one, just now. One given with a press still comes first."""
        steam = _steam(str(steam_id))
        if account is None or steam is None:
            return
        with self.lock:
            if self._of(account)["played"] != steam:
                self._put(account, played=steam)

    def leave_out(self, account, world_id, on=True):
        """The creator doesn't want the right in this world: nothing is sent for it by itself."""
        world_id = str(world_id).lower()
        with self.lock:
            off = self._of(account)["off"]
            if account is not None and (world_id in off) is not on:
                rest = [other for other in off if other != world_id]
                self._put(account, off=(rest + ([world_id] if on else []))[-WORLDS_KEPT:])

    def left_out(self, account, world_id):
        with self.lock:
            return str(world_id).lower() in self._of(account)["off"]

    def has(self, account, world_id):
        """sharever.app has an account of theirs for this world they created."""
        with self.lock:
            return str(world_id).lower() in self._of(account)["worlds"]

    def mark(self, account, world_id, on=True):
        world_id = str(world_id).lower()
        with self.lock:
            worlds = self._of(account)["worlds"]
            if account is not None and (world_id in worlds) is not on:
                rest = [other for other in worlds if other != world_id]
                self._put(account, worlds=(rest + ([world_id] if on else []))[-WORLDS_KEPT:])

    def sent_known(self, account, world_id):
        """This PC sent the account that is known now for this world."""
        with self.lock:
            sent = self._of(account)["sent"].get(str(world_id).lower())
            return sent is not None and sent == self.known(account)

    def went(self, account, world_id, steam_id):
        """This account was sent for this world from this PC: what a later join is compared with."""
        world_id, steam = str(world_id).lower(), _steam(str(steam_id))
        with self.lock:
            sent = self._of(account)["sent"]
            if account is not None and steam is not None and sent.get(world_id) != steam:
                rest = [pair for pair in sent.items() if pair[0] != world_id]
                self._put(account, sent=dict((rest + [(world_id, steam)])[-WORLDS_KEPT:]))

    def tell(self, account, word, on=True):
        """True the first time ``word`` (a world, or a world and an account) is on: each thing is said once. Off
        again, a next time counts as new."""
        word = str(word).lower()
        with self.lock:
            told = self._of(account)["told"]
            if account is None or (word in told) is on:
                return False
            self._put(account, told=([other for other in told if other != word] + ([word] if on else []))[-WORLDS_KEPT:])
        return on

    def settle(self, client, account, world_id, still=lambda: True):
        """Give this world the known account when ``account`` is an admin in ARK there and sharever.app has none for it
        yet. True when it was given now. On the worker; a SocialError is the caller's."""
        if self.known(account) is None or self.has(account, world_id):
            return False
        return self.look(client, account, world_id, still) == GIVEN

    def look(self, client, account, world_id, still=lambda: True):
        """What ``account``'s right in ARK needs in this world: GIVEN (the known account was sent now), MISSING (none is
        known), FINE (sharever.app has one), or NONE (they aren't an admin in ARK there, or don't want to be). ``still``: whether
        ``account`` is the one signed in, asked again right before anything is sent."""
        if self.left_out(account, world_id):
            return NONE
        people = client.parity(PEOPLE, {"worldId": world_id}).get("people") or ()
        you = next((p for p in people if p.get("you") is True), None)
        owner = you is not None and you.get("owner") is True
        if you is None or not (owner or you.get("admin") is True):
            return NONE
        steam, found = self.known(account), FINE
        if you.get("steamIdSet") is not True:
            if steam is None:
                return MISSING
            if not still():
                return NONE
            client.parity(SET, {"worldId": world_id, "steamId": steam})
            self.went(account, world_id, steam)
            found = GIVEN
        if owner:   # a member who leaves loses it on sharever.app: theirs is asked for each time
            self.mark(account, world_id)
        return found

    def joined(self, client, account, world_id, steam_id, still=lambda: True):
        """Right after a join that worked, with ``steam_id``. look's answer, or OTHER when they are an admin in ARK
        there with another account that this PC sent."""
        self.played(account, steam_id)
        found = self.look(client, account, world_id, still)
        with self.lock:
            sent = self._of(account)["sent"].get(str(world_id).lower())
        return OTHER if found in (FINE, GIVEN) and sent is not None and sent != str(steam_id) else found


__all__ = ["OwnSteam"]
