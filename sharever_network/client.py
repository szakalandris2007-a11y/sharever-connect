"""HTTP client for the local sharever-netd control API (``sharever-netd serve``).

Standard library only. All calls go to 127.0.0.1 and never through a proxy.
"""

from __future__ import annotations

import base64
import ctypes
import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_API = "127.0.0.1:47771"


class NetdError(Exception):
    """The netd API answered with an error, or could not be reached."""

    def __init__(self, message: str, status: int | None = None, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


def network_home() -> Path:
    """Folder where netd keeps identity.json and api-token (same rule as netd)."""
    override = os.environ.get("SHAREVER_NETWORK_HOME")
    if override:
        return Path(override)
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata) / "Sharever" / "Network"
    return Path.home() / ".config" / "Sharever" / "Network"


class _Blob(ctypes.Structure):
    _fields_ = [("length", ctypes.c_uint32), ("data", ctypes.c_void_p)]


class TokenDPAPI:
    """Windows DPAPI (current user, never a prompt) with netd's label for api-token (netd/secrets.go)."""

    entropy = b"Sharever Network netd api-token v1"

    def protect(self, data: bytes) -> bytes:
        return self._call(data, decrypt=False)

    def unprotect(self, data: bytes) -> bytes:
        return self._call(data, decrypt=True)

    def _call(self, data: bytes, *, decrypt: bool) -> bytes:
        if os.name != "nt":
            raise OSError("DPAPI is Windows-only")
        source, salt = ctypes.create_string_buffer(data, len(data)), ctypes.create_string_buffer(self.entropy)
        incoming = _Blob(len(data), ctypes.addressof(source))
        entropy = _Blob(len(self.entropy), ctypes.addressof(salt))
        result = _Blob()
        crypt32 = ctypes.windll.crypt32
        call = crypt32.CryptUnprotectData if decrypt else crypt32.CryptProtectData
        try:
            if not call(ctypes.byref(incoming), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(result)):
                raise OSError("DPAPI refused")
            return ctypes.string_at(result.data, result.length)
        finally:
            ctypes.memset(source, 0, len(source))
            if result.data:
                ctypes.memset(result.data, 0, result.length)
                ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


DPAPI_PREFIX = "dpapi:"


def read_token(home: Path | None = None) -> str | None:
    """netd's API token: "dpapi:<base64>" (DPAPI, this Windows user) or, from an older netd, in the clear."""
    try:
        token = ((home or network_home()) / "api-token").read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None
    if token.startswith(DPAPI_PREFIX):
        try:
            token = TokenDPAPI().unprotect(base64.b64decode(token[len(DPAPI_PREFIX):], validate=True)).decode("ascii")
        except (OSError, ValueError, UnicodeDecodeError):
            return None
    return token if len(token) >= 32 else None


class NetdClient:
    def __init__(self, api: str = DEFAULT_API, token: str | None = None, timeout: float = 3.0):
        host, _, _port = api.rpartition(":")
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("the netd API must be on 127.0.0.1")
        self.base = f"http://{api}"
        self.token = token
        self.timeout = timeout
        # Never send local API calls through a system or corporate proxy.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _call(self, method: str, path: str, body: Any = None, auth: bool = True, timeout: float | None = None) -> Any:
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if auth:
            if not self.token:
                raise NetdError("no API token", code="unauthorized")
            headers["Authorization"] = f"Bearer {self.token}"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self._opener.open(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            code, detail = None, ""
            try:
                payload = json.loads(e.read() or b"{}")
                code, detail = payload.get("error"), payload.get("detail", "")
            except (ValueError, OSError):
                pass
            raise NetdError(f"netd {method} {path}: HTTP {e.code} {code or ''} {detail}".strip(), e.code, code) from None
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            raise NetdError(f"netd not reachable: {e}") from None
        return json.loads(raw) if raw else None

    def status(self) -> dict:
        return self._call("GET", "/v1/status")   # netd 0.4.1+ requires the token here too

    def identity(self) -> dict:
        return self._call("GET", "/v1/identity")

    def put_session(self, session: dict) -> dict:
        return self._call("PUT", "/v1/session", session)

    def delete_session(self, world_id: str | None = None) -> None:
        """Leave one world, or every world when world_id is None."""
        from urllib.parse import quote
        self._call("DELETE", "/v1/session" + (f"?worldId={quote(world_id, safe='')}" if world_id else ""))

    def offer_file(self, world_id: str, path: str, to: list[str] | None = None) -> dict:
        """-> {"sha256", "size"}; hashing a large file takes a moment. ``to``: only these device ids may fetch it."""
        body = {"worldId": world_id, "path": path}
        if to:
            body["to"] = [str(device) for device in to][:16]
        return self._call("POST", "/v1/transfers/offer", body, timeout=120.0)

    def probe(self, world_id: str, sha256: str, request: bool = False) -> str:
        """The device id of a member that offers ``sha256`` to this PC now, or "" (none moves any of it).
        ``request``: also ask the members that have it to send it (Start pressed here)."""
        reply = self._call("POST", "/v1/transfers/probe", {"worldId": world_id, "sha256": sha256,
                                                           "request": bool(request)}, timeout=40.0)
        return str((reply or {}).get("from") or "") if isinstance(reply, dict) else ""

    def fetch_file(self, world_id: str, from_peer: str, sha256: str, size: int, dest_path: str) -> dict:
        return self._call("POST", "/v1/transfers/fetch", {
            "worldId": world_id, "from": from_peer, "sha256": sha256, "size": int(size), "destPath": dest_path})

    def cancel_transfer(self, sha256: str) -> None:
        self._call("DELETE", f"/v1/transfers/{sha256}")
