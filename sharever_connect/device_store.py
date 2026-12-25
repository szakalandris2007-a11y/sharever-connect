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


class CredentialBusyError(CredentialStorageError):
    """The record is there, but it can't be opened now: another program (a virus scanner, a backup) holds it."""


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


OLD, BEFORE = "old", "before"   # device-v2.old.dpapi and the like, beside device-v2.dpapi
NEXT, PROBE = "next", "probe"


class CredentialStore:
    """This PC's key. It may be the only thing that opens the account, so:

    A key that is replaced is first copied beside it, byte for byte: OLD when signing in makes another one, BEFORE
    when sharever.app renewed it (the one before works until the new one was used once).

    What is saved goes to a file of its own first (NEXT), which nothing else has open, and takes the key's place
    right after. When another program holds the key's file, NEXT stays and counts from then on; it takes the place
    at one of the next looks."""

    def __init__(self, path, protection=None):
        self.path = path
        self.protection = protection if protection is not None else CurrentUserDPAPI()

    def load(self):
        try:
            waiting = self._waiting()
        except CredentialBusyError:
            raise
        except CredentialStorageError:
            credential = self._read(self.path)[0]
            if credential is None:   # NEXT is the only key here, and it may open again
                raise
            return credential
        if waiting is None:
            return self._read(self.path)[0]
        self._settle(*waiting)
        return waiting[0]

    def _read(self, path):
        """(key or None, the name under which the key it replaces is to be put aside) from a record's file."""
        try:
            with path.open("rb") as source:
                data = source.read(_MAX_RECORD + 1)
            if not data or len(data) > _MAX_RECORD:
                raise CredentialStorageError
            record = json.loads(self.protection.unprotect(data))
            if type(record) is not dict or type(record.get("version")) is not int or record["version"] != 1:
                raise CredentialStorageError
            if record.get("origin") != CONNECT_API_BASE:
                raise CredentialStorageError
            keep = record.get("keep", "")
            if keep not in ("", OLD, BEFORE):
                raise CredentialStorageError
            value = record["credential"]
            if value is None:
                return None, keep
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
                              value["agent_version"], value["rotation_pending"]), keep
        except FileNotFoundError:
            return None, ""
        except OSError:
            raise CredentialBusyError from None
        except (ValueError, ProtocolError, KeyError, TypeError, RecursionError):
            raise CredentialStorageError from None

    def _write(self, path, credential, keep=""):
        record = {"version": 1, "origin": CONNECT_API_BASE, "credential": asdict(credential) if credential else None}
        if keep:
            record["keep"] = keep
        sealed = self.protection.protect(json.dumps(record, separators=(",", ":")).encode("utf-8"))
        if not sealed or len(sealed) > _MAX_RECORD:
            raise CredentialStorageError
        self._replace(path, sealed)

    def _beside(self, word):
        return self.path.with_name(f"{self.path.stem}.{word}{self.path.suffix}")

    def _waiting(self):
        """What NEXT holds, or None without one."""
        path = self._beside(NEXT)
        try:
            waiting = self._read(path) if path.exists() else None
        except OSError:
            raise CredentialBusyError from None
        if waiting is not None and waiting[1]:
            try:
                if self._holds(waiting[0]):   # it took the key's place, only its own file couldn't be deleted
                    return waiting[0], ""
            except CredentialBusyError:
                pass
        return waiting

    def _settle(self, credential, keep):
        """NEXT takes the key's place, and the key it replaces goes aside; while that can't be, NEXT stays."""
        try:
            if not self._holds(credential):
                if keep:
                    self._put_aside(keep)
                self._write(self.path, credential)
            self._beside(NEXT).unlink(missing_ok=True)
        except (OSError, CredentialStorageError):
            pass

    def _holds(self, credential):
        try:
            return self.path.exists() and self._read(self.path)[0] == credential
        except CredentialBusyError:
            raise
        except CredentialStorageError:
            return False

    def _put_aside(self, word):
        """A copy of the key's file as it is, unless it only says that there is no key."""
        try:
            if self._read(self.path)[0] is None:
                return
        except CredentialBusyError:
            raise
        except CredentialStorageError:
            pass   # Windows can't open it now: it may again later
        self._copy(self.path, word)

    def _copy(self, path, word):
        with path.open("rb") as source:
            data = source.read(_MAX_RECORD + 1)
        if 0 < len(data) <= _MAX_RECORD:   # anything else was never a key
            self._replace(self._beside(word), data)

    def save(self, credential, *, keep=""):
        """``keep``: OLD or BEFORE, the name under which the key it replaces is put aside."""
        try:
            waiting = self._waiting()
        except CredentialBusyError:
            raise
        except CredentialStorageError:   # it doesn't open now: it goes aside too
            waiting = None
            if keep:
                try:
                    self._copy(self._beside(NEXT), OLD)
                except OSError:
                    raise CredentialBusyError from None
                keep = BEFORE
        if waiting is not None and waiting[0] is None:
            keep = ""   # signed out: what is still in the key's file is over, and isn't put aside
        elif waiting is not None and credential is not None and not keep:
            keep = waiting[1]   # the key to put aside is still in its file
        self._write(self._beside(NEXT), credential, keep)
        self._settle(credential, keep)

    def clear(self, *, old=False):
        """No key stays here (``old``: nor the one put aside as OLD). Raises while something can't be removed."""
        gone = self.forget(BEFORE)
        if old:
            gone = self.forget(OLD) and gone
        try:
            self.save(None)
        except CredentialStorageError:   # nothing can be written: then the files go
            try:
                self.path.unlink(missing_ok=True)
                self._beside(NEXT).unlink(missing_ok=True)
            except OSError:
                raise CredentialStorageError from None
        if not gone:
            raise CredentialStorageError

    def kept(self, word):
        """The key put aside as ``word``, or None. CredentialBusyError while another program holds it."""
        try:
            waiting = self._waiting()
            return self._read(self.path if waiting is not None and waiting[1] == word else self._beside(word))[0]
        except CredentialBusyError:
            raise
        except CredentialStorageError:
            return None

    def forget(self, word):
        """Nothing is kept as ``word`` any more. False while its file can't be deleted."""
        try:
            waiting = self._waiting()
            if waiting is not None and waiting[1] == word:
                self._write(self._beside(NEXT), waiting[0])
        except CredentialStorageError:
            pass
        try:
            self._beside(word).unlink(missing_ok=True)
        except OSError:
            return False
        return True

    def can_save(self):
        """Whether Windows can seal, write and read back a record here, tried on a file beside the key's. False too
        while the key that is here can't be read because another program holds it."""
        probe = self._beside(PROBE)
        try:
            try:
                self.load()
            except CredentialBusyError:
                raise
            except CredentialStorageError:
                pass   # damaged: a new key puts it aside
            self._write(probe, None)
            return probe.exists() and self._read(probe) == (None, "")
        except (CredentialStorageError, OSError):
            return False
        finally:
            try:
                probe.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _replace(path, sealed):
        temp_path = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as pending:
                temp_path = type(path)(pending.name)
                pending.write(sealed)
                pending.flush()
                os.fsync(pending.fileno())
            if os.name == "nt":
                # REPLACE_EXISTING | WRITE_THROUGH, with both files on the same volume.
                if not ctypes.windll.kernel32.MoveFileExW(str(temp_path), str(path), 0x9):
                    raise CredentialStorageError
            else:
                temp_path.replace(path)
        except OSError:
            raise CredentialStorageError from None
        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass  # Any stranded temp file contains only DPAPI ciphertext.
