"""A single, atomically replaced DPAPI CurrentUser credential record."""

import ctypes
import json
import os
from ctypes import wintypes
from dataclasses import asdict, dataclass, field
from tempfile import NamedTemporaryFile

from . import CONNECT_API_BASE
from .device_protocol import ProtocolError, timestamp, validate

_MAX_RECORD = 16_384


class CredentialStorageError(Exception):
    pass


@dataclass(frozen=True)
class Credential:
    device_id: str
    token: str = field(repr=False)
    expires_at: str
    scopes: tuple[str, ...]
    agent_version: str
    rotation_pending: bool = False


class _Blob(ctypes.Structure):
    _fields_ = [("length", wintypes.DWORD), ("data", ctypes.c_void_p)]


class CurrentUserDPAPI:
    """Use a Sharever-specific entropy label and never enable machine scope or a prompt."""

    entropy = b"Sharever Connect v2 production device credential"

    def protect(self, data):
        return self._transform(data, decrypt=False)

    def unprotect(self, data):
        return self._transform(data, decrypt=True)

    def _transform(self, data, *, decrypt):
        if os.name != "nt":
            raise CredentialStorageError
        source = ctypes.create_string_buffer(data)
        entropy = ctypes.create_string_buffer(self.entropy)
        incoming = _Blob(len(data), ctypes.addressof(source))
        salt = _Blob(len(self.entropy), ctypes.addressof(entropy))
        result = _Blob()
        protect = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
        try:
            if not protect(ctypes.byref(incoming), None, ctypes.byref(salt), None, None, 1, ctypes.byref(result)):
                raise CredentialStorageError
            return ctypes.string_at(result.data, result.length)
        finally:
            ctypes.memset(source, 0, len(source))
            if result.data:
                ctypes.memset(result.data, 0, result.length)
                ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(result.data))


class CredentialStore:
    def __init__(self, path, protection=None):
        self.path = path
        self.protection = protection if protection is not None else CurrentUserDPAPI()

    def load(self):
        try:
            with self.path.open("rb") as source:
                data = source.read(_MAX_RECORD + 1)
            if not data or len(data) > _MAX_RECORD:
                raise CredentialStorageError
            record = json.loads(self.protection.unprotect(data))
            if type(record) is not dict or type(record.get("version")) is not int or record["version"] != 1:
                raise CredentialStorageError
            if record.get("origin") != CONNECT_API_BASE:
                raise CredentialStorageError
            value = record["credential"]
            if value is None:
                return None
            validate("PairRedeemResponse", {
                "deviceId": value["device_id"], "deviceCredential": value["token"],
                "credentialExpiresAt": value["expires_at"], "scopes": value["scopes"],
            })
            timestamp(value["expires_at"])
            if (type(value["rotation_pending"]) is not bool
                    or not isinstance(value["agent_version"], str)
                    or not 1 <= len(value["agent_version"]) <= 32):
                raise CredentialStorageError
            return Credential(value["device_id"], value["token"], value["expires_at"], tuple(value["scopes"]),
                              value["agent_version"], value["rotation_pending"])
        except FileNotFoundError:
            return None
        except (OSError, ValueError, ProtocolError, KeyError, TypeError, RecursionError):
            raise CredentialStorageError from None

    def save(self, credential):
        temp_path = None
        try:
            payload = {"version": 1, "origin": CONNECT_API_BASE,
                       "credential": asdict(credential) if credential else None}
            sealed = self.protection.protect(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
            if not sealed or len(sealed) > _MAX_RECORD:
                raise CredentialStorageError
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as pending:
                temp_path = type(self.path)(pending.name)
                pending.write(sealed)
                pending.flush()
                os.fsync(pending.fileno())
            if os.name == "nt":
                # REPLACE_EXISTING | WRITE_THROUGH, with both files on the same volume.
                if not ctypes.windll.kernel32.MoveFileExW(str(temp_path), str(self.path), 0x9):
                    raise CredentialStorageError
            else:
                temp_path.replace(self.path)
        except OSError:
            raise CredentialStorageError from None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass  # Any stranded temp file contains only DPAPI ciphertext.
