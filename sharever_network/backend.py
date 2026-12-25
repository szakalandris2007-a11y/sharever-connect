"""sharever.app side of Sharever Network: announce / peers / leave.

Connect can pass its own object with the same three methods (for example one
that reuses its existing agent API client); ``HttpBackend`` is a ready default.
Device calls use ``Authorization: Device shvd_...`` like the rest of the agent API.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Callable, Protocol


# On each PC in network/peers and each row of worlds/snapshots: true = it belongs to the account that asks.
# sharever.app doesn't send it yet, so it can be missing: then nothing is known, and nobody guesses.
OWNED_BY_YOU = "ownedByYou"


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the device credential to wherever it points: refuse every one (HTTP error)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_RefuseRedirects())


def open_without_redirects(request, timeout=None):
    """``urlopen`` for calls that carry the device credential: a 3xx answer is an error, never followed."""
    return _OPENER.open(request, timeout=timeout)


class BackendError(Exception):
    def __init__(self, code: str, status: int | None = None, path: str | None = None):
        super().__init__(code)
        self.path = path  # the sharever.app endpoint that answered, e.g. "network/peers"
        self.code = code  # "unauthorized" | "forbidden" | "rate_limited" | "invalid_request" | "server_error" | "network"
        self.status = status


class Backend(Protocol):
    def announce(self, world_id: str, role: str, public_key: str, endpoints: list[str], ports: list[int],
                 purpose: str | None = None) -> dict | None:
        """Returns the site's answer; {"ok": true, "relayTicket": "SHT1..."} when the relay needs tickets."""
        ...
    def peers(self, world_id: str) -> list[dict]: ...
    def leave(self, world_id: str) -> None: ...


PURPOSES = ("play", "sync")


class JoinableBackend(Protocol):
    def joinable(self) -> list[dict]:
        """Crew worlds this device may join: [{worldId, name, hostDeviceId, hostName, running, ports}]."""
        ...


class HttpBackend:
    """Calls https://<site>/api/public/connect/v1/network/*."""

    def __init__(self, base_url: str, device_token: Callable[[], str | None], timeout: float = 10.0, opener=None):
        self.base = base_url.rstrip("/") + "/api/public/connect/v1/"
        self.device_token = device_token
        self.timeout = timeout
        self.opener = opener   # one that keeps its connection, or None: a new connection for each call

    def _post(self, path: str, body: dict) -> dict:
        token = self.device_token()
        if not token:
            raise BackendError("unauthorized", None, path)
        req = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode(),
            method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Device {token}"},
        )
        try:
            with (self.opener or open_without_redirects)(req, timeout=self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            # The body's own code wins; without one, the HTTP status still says what happened.
            code = {401: "unauthorized", 403: "forbidden", 404: "not_found", 413: "payload_too_large",
                    429: "rate_limited"}.get(e.code, "server_error")
            try:
                doc = json.loads(e.read() or b"{}")
                code = doc.get("error") or code
                if doc.get("reason") == "key_in_use":
                    # 409 conflict: another device announced this PC's network key in the last 2 minutes.
                    code = "key_in_use"
            except (ValueError, OSError, AttributeError):
                pass
            raise BackendError(code, e.code, path) from None
        except (urllib.error.URLError, OSError, TimeoutError):
            raise BackendError("network", None, path) from None
        try:
            data = json.loads(raw or b"{}")
        except ValueError:   # a garbled or cut-off answer: a plain backend error, never a crash
            raise BackendError("bad_answer", None, path) from None
        if isinstance(data, dict) and data.get("error"):
            raise BackendError(str(data["error"]), None, path)
        return data

    def announce(self, world_id, role, public_key, endpoints, ports, purpose=None):
        """``purpose`` (0.5.4): why a guest is here, "play" or "sync" (only a save's copy), so sharever.app doesn't
        call someone a player whose PC just fetches a save. A site that doesn't know the field leaves it out."""
        body = {"worldId": world_id, "role": role, "publicKey": public_key,
                "endpoints": list(endpoints)[:8], "ports": list(ports)[:8] if role == "host" else []}
        if role == "guest" and purpose in PURPOSES:
            body["purpose"] = purpose
        return self._post("network/announce", body)

    def peers(self, world_id):
        return list(self._post("network/peers", {"worldId": world_id}).get("peers") or [])

    def leave(self, world_id):
        self._post("network/leave", {"worldId": world_id})

    def joinable(self):
        return list(self._post("network/joinable", {}).get("worlds") or [])
