"""The account calls to sharever.app that aren't app parity (contract 2.16): making an account by a name, letting a
new PC in, the backup e-mail, and deleting the account.

There is no password anywhere: this PC's own key (device_session) is the sign-in. ``create``, ``enter`` and
``enter_code`` come from a PC still waiting for its key; its pairing id and secret verifier prove it is the same PC,
and the key then comes from pair/redeem as always. The others are signed with the key.

Every call blocks; the screens run them on their worker. Redirects are refused and a certificate that doesn't check
out is no connection. A failure is a SocialError whose ``code`` is the site's error word, "network", "tls" or
"bad_answer"; a taken name's ``suggestion`` and a full account's ``devices`` come with it. The log gets the path, the status and that word, never a name, an address, a code or a key."""

from __future__ import annotations

import json
import logging
import ssl
import urllib.error
import urllib.request
import uuid

from sharever_network.backend import open_without_redirects

from . import CONNECT_API_BASE
from .account_calls import AccountPC
from .social import SocialError, plain

log = logging.getLogger("sharever_connect.account")

TIMEOUT = 15            # seconds, every request
MAX_REPLY = 64 * 1024
CHANGE, DELETE = "change", "delete"


def operation_id():
    """The id of one attempt: logged whole, shown with an unexpected error as its first 8 characters
    (error_registry.short_op) so support can find it."""
    return uuid.uuid4().hex


class AccountService:
    """``token()`` gives this PC's key or None; ``opener`` is urllib's no-redirect opener (a fake in tests)."""

    def __init__(self, token=lambda: None, *, base=CONNECT_API_BASE, opener=open_without_redirects, timeout=TIMEOUT):
        if not base.startswith("https://"):
            raise ValueError("Sharever is reached over HTTPS only")
        self.base, self.token, self.opener, self.timeout = base, token, opener, timeout

    def reach(self):
        """Whether accounts by name are switched on at sharever.app yet; raises when it doesn't answer at all. A site
        from before them refuses the path."""
        try:
            return self._post("account/ready", {}).get("ready") is True
        except SocialError as error:
            if error.status is None or error.status >= 500 or error.status == 429:
                raise
        return False

    # A PC without a key yet -------------------------------------------------------------------------
    @staticmethod
    def _waiting(pairing):
        return {"pairingId": pairing.id, "codeVerifier": pairing.verifier}

    def create(self, pairing, name):
        """A new account called ``name`` for the PC with this pairing. Asking again after a lost answer is safe."""
        self._post("account/create", self._waiting(pairing) | {"name": name})

    def enter(self, pairing, email):
        """An eight-digit code to the account's address. The answer is the same when no account has it."""
        self._post("account/enter", self._waiting(pairing) | {"email": email})

    def enter_code(self, pairing, code, remove=None):
        body = self._waiting(pairing) | {"code": code}
        self._post("account/enter-code", body | ({"removeDeviceId": remove} if remove else {}))

    # This PC's key ----------------------------------------------------------------------------------
    def backup(self):
        """{"kind": "none" | "email" | "google", "hint": "m•••@mail.com" or "", "pcs": 2}"""
        doc = self._post("account/backup", {}, signed=True)
        kind, hint, pcs = doc.get("kind"), doc.get("hint"), doc.get("pcs")
        if kind not in ("none", "email", "google") or type(pcs) is not int:
            raise SocialError("bad_answer")
        return {"kind": kind, "hint": plain(hint, 260) if isinstance(hint, str) else "", "pcs": pcs}

    def send_code(self, purpose):
        """A code to the address the account has now, before it changes or the account goes."""
        self._post("account/code", {"purpose": purpose}, signed=True)

    def backup_start(self, email, old_code=None):
        self._post("account/backup-start", {"email": email} | ({"oldCode": old_code} if old_code else {}), signed=True)

    def backup_confirm(self, code):
        self._post("account/backup-confirm", {"code": code}, signed=True)

    def delete(self, name, code=None):
        self._post("account/delete", {"name": name} | ({"code": code} if code else {}), signed=True)

    def preview_pc(self, code):
        """The name of the PC that shows ``code``."""
        name = self._post("devices/preview", {"code": code}, signed=True).get("deviceName")
        if not isinstance(name, str) or not name.strip():
            raise SocialError("bad_answer")
        return plain(name, 60)

    def approve_pc(self, code):
        self._post("devices/approve", {"code": code}, signed=True)

    # Wire -------------------------------------------------------------------------------------------
    def _post(self, path, body, signed=False):
        headers = {}
        if signed:
            token = self.token()
            if not token:
                raise SocialError("unauthorized")
            headers["Authorization"] = f"Device {token}"
        return self._ask("POST", path, json.dumps(body).encode("utf-8"), headers)

    def _ask(self, method, path, data, headers=None):
        request = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "Accept": "application/json", **({"Content-Type": "application/json"} if data else {}), **(headers or {})})
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status, raw = response.status, response.read(MAX_REPLY + 1)
        except urllib.error.HTTPError as error:
            raise self._refused(path, error) from None
        except (urllib.error.URLError, OSError, ValueError) as error:
            reason = getattr(error, "reason", error)
            kind = "tls" if isinstance(reason, ssl.SSLCertVerificationError) else "network"
            log.info("%s %s", path, kind)
            raise SocialError(kind) from None
        try:
            doc = json.loads(raw) if len(raw) <= MAX_REPLY else None
        except ValueError:
            doc = None
        if not isinstance(doc, dict):
            log.info("%s %s bad_answer", path, status)
            raise SocialError("bad_answer", status)
        log.info("%s %s ok", path, status)
        return doc

    @staticmethod
    def _refused(path, error):
        try:
            doc = json.loads(error.read(MAX_REPLY) or b"{}")
        except (ValueError, OSError):
            doc = None
        doc = doc if isinstance(doc, dict) else {}
        code = doc.get("error") if isinstance(doc.get("error"), str) else {
            401: "unauthorized", 429: "rate_limited"}.get(error.code, "server_error" if error.code >= 500 else "bad_answer")
        refusal = SocialError(code, error.code, answer=doc)
        refusal.suggestion = plain(doc.get("suggestion"), 20) or "" if isinstance(doc.get("suggestion"), str) else ""
        refusal.devices = tuple(AccountPC.read(item) for item in doc.get("devices") or ()
                                if isinstance(item, dict) and item.get("deviceId")) \
            if isinstance(doc.get("devices"), list) else ()
        log.info("%s %s %s", path, error.code, refusal.code)
        return refusal
