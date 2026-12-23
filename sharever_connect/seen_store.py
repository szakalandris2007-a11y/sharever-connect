"""What this PC has already seen on the account, kept in Connect's state folder (0.5.0 security): the account's PCs
(a PC it hasn't seen before says "New PC linked", the main defence against a pairing code handed to someone else)
and the members of the crews you own ("<name> joined <crew>").

Kept per account: the key is a hash of this PC's own device id on that account (a device id belongs to exactly one
account), never the id itself. The first look on an account only remembers (no notices), and this PC itself is
never news. Read and written off the UI thread (the account runner and the social worker)."""

import hashlib
import json
import logging
import os
import threading
from pathlib import Path

log = logging.getLogger("sharever_connect.seen_store")

ACCOUNTS_KEPT = 8      # accounts remembered on this PC; the oldest is forgotten first
IDS_KEPT = 500         # ids per account and kind


def account_key(device_id):
    """The store's key for the account this PC is linked to through ``device_id``, or None without one."""
    if not isinstance(device_id, str) or not device_id.strip():
        return None
    return hashlib.sha256(("sharever-seen:" + device_id.strip().lower()).encode("utf-8")).hexdigest()[:32]


class SeenStore:
    """One JSON file: {"version": 1, "accounts": {key: value}}. ``load`` gives None for an account never stored."""

    def __init__(self, path):
        self.path = Path(path) if path is not None else None
        self.lock = threading.Lock()

    def _read(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        accounts = data.get("accounts") if isinstance(data, dict) and data.get("version") == 1 else None
        return accounts if isinstance(accounts, dict) else {}

    def load(self, account):
        if self.path is None or account is None:
            return None
        with self.lock:
            return self._read().get(account)

    def save(self, account, value):
        if self.path is None or account is None:
            return
        with self.lock:
            accounts = self._read()
            accounts.pop(account, None)
            accounts[account] = value   # the newest last: the oldest go first
            while len(accounts) > ACCOUNTS_KEPT:
                accounts.pop(next(iter(accounts)))
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                staged = self.path.with_name(self.path.name + ".tmp")
                staged.write_text(json.dumps({"version": 1, "accounts": accounts}), encoding="utf-8")
                os.replace(staged, self.path)
            except OSError as error:
                log.info("What this PC has seen couldn't be kept: %s", type(error).__name__)


def new_pcs(known, pcs, this_device=None):
    """(the PCs to announce, the ids to keep). ``known``: the ids seen before (a list or set), or None the first
    time on this account: then nothing is announced. This PC is never announced."""
    ids = [pc.device_id for pc in pcs if pc.device_id]
    if known is None or not isinstance(known, (list, tuple, set, frozenset)):
        return [], sorted(set(ids))[:IDS_KEPT]
    seen = {str(item) for item in known}
    fresh = [pc for pc in pcs if pc.device_id and pc.device_id not in seen and not pc.this_pc
             and pc.device_id != (this_device or "").lower()]
    return fresh, sorted(seen | set(ids))[-IDS_KEPT:]


def crew_joins(known, crews):
    """([(crew, member)] who joined a crew you own since the last refresh, the state to keep). ``known``:
    {crew id: [member ids at the last refresh]} or None the first time on this account (nothing announced). A crew
    seen for the first time is a baseline too. Only crews you own; you (the crew's owner) are never news. Someone
    who left and came back counts again only when a refresh saw them gone."""
    state, joins = {}, []
    first = not isinstance(known, dict)
    for crew in crews:
        if getattr(crew, "role", "") != "owner":
            continue
        members = [member for member in crew.members if member.user_id]
        state[crew.crew_id] = sorted({member.user_id for member in members})[:IDS_KEPT]
        before = None if first else known.get(crew.crew_id)
        if not isinstance(before, list):
            continue
        for member in members:
            if member.user_id not in before and getattr(member, "role", "") != "owner":
                joins.append((crew, member))
    return joins, state
