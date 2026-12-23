"""The account calls Connect makes with this PC's key (sharever.app's app-parity endpoints), for the sign-in
screens and Settings → Account: the profile (display name and username), and the PCs on the account.

Every call blocks; the sign-in flow and the Account section run them on their worker. A failure is the
SocialError the client raises (its ``code`` is the site's error word: "conflict" for a taken username,
"invalid_request" for one the site refuses, "network", ...)."""

from __future__ import annotations

from dataclasses import dataclass

from .social import plain


@dataclass(frozen=True)
class AccountPC:
    device_id: str
    name: str
    this_pc: bool = False
    last_seen: str = ""        # ISO time from the site, or ""
    online: bool = False
    version: str = ""
    linked: str = ""           # ISO time the PC was linked to the account (devices/list linkedAt), or ""

    @classmethod
    def read(cls, item):
        linked = item.get("linkedAt")
        return cls(str(item.get("deviceId") or "").lower(), plain(item.get("name")) or "PC",
                   item.get("isThisDevice") is True, str(item.get("lastSeenAt") or ""),
                   item.get("online") is True, plain(item.get("agentVersion"), 40) or "",
                   linked[:40] if isinstance(linked, str) else "")


class AccountCalls:
    """``client`` is a callable giving the SocialClient (it signs with this PC's key), or None when there is
    none yet."""

    def __init__(self, client):
        self._client = client

    def client(self):
        client = self._client()
        if client is None:
            from .social import SocialError
            raise SocialError("network")
        return client

    def profile(self):
        reply = self.client().parity("account/profile", {})
        return dict(reply) if isinstance(reply, dict) else {}

    def set_profile(self, handle=None, display_name=None):
        body = {}
        if handle is not None:
            body["handle"] = handle
        if display_name:
            body["displayName"] = display_name
        if body:
            self.client().parity("account/profile-set", body)

    def pcs(self):   # a removed PC stays in sharever.app's list (soft remove, 20 Dec): never shown
        reply = self.client().parity("devices/list", {})
        items = (reply or {}).get("devices") or ()
        return tuple(AccountPC.read(item) for item in items
                     if isinstance(item, dict) and item.get("deviceId") and not removed(item))

    def remove_pc(self, device_id):
        self.client().parity("devices/revoke", {"deviceId": device_id})


def removed(item):
    """A devices/list entry for a PC that was removed: revoked, removed, or with a removal time."""
    return (item.get("revoked") is True or item.get("removed") is True
            or bool(item.get("removedAt")) or bool(item.get("revokedAt")))
