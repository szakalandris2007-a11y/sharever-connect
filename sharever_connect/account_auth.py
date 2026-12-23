"""Signing in to the Sharever account from Connect, without the UI: the account calls and approving this PC.

Connect talks to the website's sign-in service (the same public address and publishable key the website
ships in its page) over HTTPS only. Every request has a timeout, redirects are refused, a certificate that
doesn't check out is no connection. The session (access and refresh token) lives only in memory, in an
``AccountSession`` whose repr hides it; nothing here writes it to disk or to the log. The log gets the
operation, the HTTP status and a short error kind, never an address, a token, a password or an e-mail.

``decide_pairing`` approves this PC's own pairing code with a fresh session (rpc decide_pairing), so
signing in links the PC without a trip to the website; the device key then comes from pair/redeem as
before and the session is dropped (device_session / signin_pairing)."""

from __future__ import annotations

import json
import logging
import ssl
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field

from sharever_network.backend import open_without_redirects

log = logging.getLogger("sharever_connect.account")

# Public client values the website ships in its own page. They are not secrets, but they stay out of logs.
AUTH = {"base": "https://c--e6933054-3a61-4959-9e74-a33d74098e97-prod.lovable.cloud",
        "key": "sb_publishable_4fyPvEHCkm77tXMjZJuP0Q_4u2r0e2w"}
TIMEOUT = 15            # seconds, every request
MAX_REPLY = 64 * 1024
USER_AGENT = "ShareverConnect"


class AuthError(Exception):
    """``kind`` is what went wrong in Connect's words (see KINDS); ``status`` the HTTP status or None;
    ``op`` a short id of the operation for the support code; ``server`` the service's own error code."""

    def __init__(self, kind, status=None, op=None, server=""):
        super().__init__(kind)
        self.kind, self.status, self.op, self.server = kind, status, op, server

    def __repr__(self):
        return f"AuthError({self.kind!r}, {self.status!r})"


# What can go wrong, as kinds; the plan's SV-AUTH codes and words are mapped from these (signin copy).
KINDS = ("network", "tls", "timeout", "redirect", "bad_answer", "rate_limited", "email_rate_limited",
         "server_error", "invalid_credentials", "email_not_confirmed", "user_exists", "weak_password",
         "leaked_password", "signup_disabled", "suspended", "invalid_email", "same_password",
         "reauthentication_needed", "session_expired", "sign_in_required", "code_invalid", "code_expired",
         "device_limit", "unknown")

# decide_pairing answers an error as HTTP 400, code P0001, told apart only by its message.
DECIDE_MESSAGES = (("sign in required", "sign_in_required"),
                   ("invalid or has expired", "code_invalid"),
                   ("device limit", "device_limit"),
                   ("too many requests", "rate_limited"))

# The sign-in service's own error codes (error_code) mapped to kinds; anything else is "unknown".
AUTH_CODES = {"invalid_credentials": "invalid_credentials", "email_not_confirmed": "email_not_confirmed",
              "user_already_exists": "user_exists", "email_exists": "user_exists",
              "weak_password": "weak_password", "signup_disabled": "signup_disabled",
              "email_address_invalid": "invalid_email", "validation_failed": "invalid_email",
              "same_password": "same_password", "reauthentication_needed": "reauthentication_needed",
              "over_request_rate_limit": "rate_limited", "over_email_send_rate_limit": "email_rate_limited",
              "user_banned": "suspended", "current_password_mismatch": "invalid_credentials",
              "current_password_required": "invalid_credentials",
              "session_not_found": "session_expired", "bad_jwt": "session_expired",
              "refresh_token_not_found": "session_expired",
              # a six-digit code (round 2): the service says otp_expired for a wrong code and an old one alike
              "otp_expired": "code_invalid"}


@dataclass(frozen=True)
class AccountSession:
    """A signed-in session, in memory only. The tokens never show in a repr or a log line."""
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False, default="")
    user_id: str = ""
    expires_in: int = 0

    def __repr__(self):
        return f"AccountSession(user={self.user_id[:8] or '?'}…)"


def operation_id():
    """The id of one attempt: logged whole, shown with an unexpected error as its first 8 characters
    (error_registry.short_op) so support can find it."""
    return uuid.uuid4().hex


class AuthClient:
    """The account calls. ``opener`` is urllib's no-redirect opener (a fake in tests)."""

    def __init__(self, base=None, key=None, opener=open_without_redirects, timeout=TIMEOUT):
        base = (base or AUTH["base"]).rstrip("/")
        if not base.startswith("https://"):
            raise ValueError("The sign-in service is reached over HTTPS only")
        self.base, self.key = base, key or AUTH["key"]
        self.opener, self.timeout = opener, timeout

    # Account ----------------------------------------------------------------------------------------
    def settings(self):
        """The service's public sign-in settings (is Google on, is sign-up open). Also tells whether Sharever
        can be reached at all, for the Welcome screen."""
        doc = self._call("settings", "GET", "/auth/v1/settings", None)
        return doc if isinstance(doc, dict) else {}

    @staticmethod
    def google_enabled(settings):
        external = settings.get("external") if isinstance(settings, dict) else None
        return isinstance(external, dict) and external.get("google") is True

    def sign_up(self, email, password, redirect_to=None):
        """Create an account; returns the session when the service signs in at once (no e-mail check),
        else None (a confirmation e-mail is on its way). An address that already has an account gets an answer
        that looks the same but names no sign-in methods, and no e-mail goes out: that raises "user_exists"."""
        path = "/auth/v1/signup"
        if redirect_to:
            path += "?" + urllib.parse.urlencode({"redirect_to": redirect_to})
        doc = self._call("sign_up", "POST", path, {"email": email, "password": password})
        if isinstance(doc, dict) and not doc.get("access_token"):
            user = doc.get("user") if isinstance(doc.get("user"), dict) else doc
            if user.get("identities") == []:
                raise AuthError("user_exists", op=operation_id())
        return self._session(doc) if isinstance(doc, dict) and doc.get("access_token") else None

    def sign_in(self, email, password):
        doc = self._call("sign_in", "POST", "/auth/v1/token?grant_type=password",
                         {"email": email, "password": password})
        return self._session(doc)

    def refresh(self, session):
        doc = self._call("refresh", "POST", "/auth/v1/token?grant_type=refresh_token",
                         {"refresh_token": session.refresh_token})
        return self._session(doc)

    def request_reset(self, email, redirect_to=None):
        """Ask for a password-reset e-mail. The service answers the same whether or not the address has an
        account."""
        path = "/auth/v1/recover"
        if redirect_to:
            path += "?" + urllib.parse.urlencode({"redirect_to": redirect_to})
        self._call("request_reset", "POST", path, {"email": email})

    def verify_signup_code(self, email, code):
        """Round 2 (CODE_ENTRY): the six-digit code from the sign-up e-mail; returns the session."""
        doc = self._call("verify", "POST", "/auth/v1/verify", {"type": "signup", "email": email, "token": code})
        return self._session(doc)

    def resend_confirmation(self, email):
        """Send the sign-up confirmation link again."""
        self._call("resend", "POST", "/auth/v1/resend", {"type": "signup", "email": email})

    def change_password(self, session, current, password):
        """The current password goes with the new one, as the website sends it."""
        self._call("change_password", "PUT", "/auth/v1/user", {"password": password, "current_password": current},
                   session)

    def change_email(self, session, email):
        """Starts an e-mail change: the service sends confirmation links; nothing changes until they're used."""
        self._call("change_email", "PUT", "/auth/v1/user", {"email": email}, session)

    def sign_out(self, session):
        """End the session on the service too (best effort: the session is dropped here either way)."""
        try:
            self._call("sign_out", "POST", "/auth/v1/logout", {}, session)
        except AuthError:
            pass

    # This PC ----------------------------------------------------------------------------------------
    def decide_pairing(self, session, user_code, approve=True):
        """Approve (or decline) a pairing code with the signed-in session. Success is HTTP 204. The code is
        sent exactly as pair/start gave it (with its dash)."""
        self._call("decide_pairing", "POST", "/rest/v1/rpc/decide_pairing",
                   {"_code": user_code, "_approve": bool(approve)}, session, rpc=True)

    # Transport --------------------------------------------------------------------------------------
    def _session(self, doc):
        try:
            user = doc.get("user") or {}
            return AccountSession(str(doc["access_token"]), str(doc.get("refresh_token") or ""),
                                  str(user.get("id") or ""), int(doc.get("expires_in") or 0))
        except (AttributeError, KeyError, TypeError, ValueError):
            raise AuthError("bad_answer", op=operation_id()) from None

    def _call(self, name, method, path, body, session=None, rpc=False):
        op = operation_id()
        headers = {"Content-Type": "application/json", "Accept": "application/json", "apikey": self.key,
                   "User-Agent": USER_AGENT, "Cache-Control": "no-store"}
        headers["Authorization"] = "Bearer " + (session.access_token if session is not None else self.key)
        data = None if body is None else json.dumps(body).encode("utf-8")
        if data is None:
            del headers["Content-Type"]
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener(request, timeout=self.timeout) as response:
                status, raw = response.status, response.read(MAX_REPLY + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            if 300 <= status < 400:   # the no-redirect opener hands a 3xx back as an error: never followed
                log.info("account %s %s redirect op=%s", name, status, op)
                raise AuthError("redirect", status, op) from None
            try:
                doc = json.loads(error.read(4096) or b"{}")
            except (ValueError, OSError):
                doc = {}
            kind, server = self._kind(status, doc if isinstance(doc, dict) else {}, rpc)
            log.info("account %s %s %s op=%s", name, status, kind, op)
            raise AuthError(kind, status, op, server) from None
        except (ssl.SSLError, ssl.CertificateError):
            log.info("account %s tls op=%s", name, op)
            raise AuthError("tls", None, op) from None
        except urllib.error.URLError as error:
            kind = "tls" if isinstance(getattr(error, "reason", None), ssl.SSLError) else (
                "timeout" if isinstance(getattr(error, "reason", None), TimeoutError) else "network")
            log.info("account %s %s op=%s", name, kind, op)
            raise AuthError(kind, None, op) from None
        except TimeoutError:
            log.info("account %s timeout op=%s", name, op)
            raise AuthError("timeout", None, op) from None
        except (OSError, ValueError):
            log.info("account %s network op=%s", name, op)
            raise AuthError("network", None, op) from None
        if 300 <= status < 400:
            log.info("account %s %s redirect op=%s", name, status, op)
            raise AuthError("redirect", status, op)
        log.info("account %s %s ok op=%s", name, status, op)
        if status == 204 or not raw:
            return None
        if len(raw) > MAX_REPLY:
            raise AuthError("bad_answer", status, op)
        try:
            return json.loads(raw)
        except ValueError:
            raise AuthError("bad_answer", status, op) from None

    @staticmethod
    def _kind(status, doc, rpc):
        """The kind for an error answer, and the service's own code (for support, never shown alone)."""
        if status == 429:
            return "rate_limited", str(doc.get("error_code") or doc.get("code") or "")
        if rpc:
            code = str(doc.get("code") or "")
            message = str(doc.get("message") or "").casefold()
            if code == "P0001":
                for words, kind in DECIDE_MESSAGES:
                    if words in message:
                        return kind, code
                return "unknown", code
            if status == 401 or code in ("PGRST301", "PGRST302"):
                return "sign_in_required", code
            return ("server_error" if status >= 500 else "unknown"), code
        code = str(doc.get("error_code") or doc.get("code") or "")
        if code == "weak_password":
            reasons = (doc.get("weak_password") or {}).get("reasons") if isinstance(doc.get("weak_password"), dict) else ()
            if isinstance(reasons, list) and "pwned" in reasons:
                return "leaked_password", code
        if code in AUTH_CODES:
            return AUTH_CODES[code], code
        if status in (401, 403) and code in ("", "401", "403"):
            return "session_expired", code
        if status >= 500:
            return "server_error", code
        return "unknown", code
