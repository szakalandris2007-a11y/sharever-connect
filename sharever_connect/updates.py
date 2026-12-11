"""In-app updates: a signed manifest from sharever.app, a verified MSI download, and the install.

The manifest (UPDATE_URL) is a small JSON document:
    {"version": "0.3.7", "url": "https://sharever.app/...msi", "size": 46160786,
     "sha256": "<64 hex>", "notes": "plain text", "sections": {...}, "signature": "<128 hex>",
     "notesSignature": "<128 hex>"}
``signature`` is Ed25519 over "version|size|sha256|url" (UTF-8) by the release key whose public half
is pinned below (packaging/sign-update.py makes it). ``notesSignature`` (same key) covers the
version, ``notes`` and ``sections`` (see notes_text), so nobody can change what Connect says is new.
Connect shows notes only when that signature verifies; a manifest without it (older signing tools)
still updates, just without the notes. Connect uses an update only when the signature
verifies, the link is an https sharever.app link, and the downloaded file has exactly that size and
SHA-256. It never installs without the user's click.

Installing: Connect starts a small script that waits until this Connect has exited, then runs
Windows Installer for the per-user MSI (no administrator prompt) with SC_RELAUNCH=1, so the new
Connect opens again when it's done. A file Connect downloads itself carries no "downloaded from the
internet" mark, so Windows SmartScreen doesn't stop the install.
"""

import base64
import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .device_protocol import AGENT_VERSION

UPDATE_URL = "https://sharever.app/connect-update.json"
PUBLIC_KEY = bytes.fromhex("62c3c7767b3d93296c9b666cc667ff2b85e1b3f67211d0ba52327aa202c9f89e")
MANIFEST_LIMIT = 16 * 1024
SIZE_LIMIT = 512 * 1024**2
HOSTS = ("sharever.app", "www.sharever.app")
VERSION = re.compile(r"(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})")
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX128 = re.compile(r"[0-9a-f]{128}")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CMD_UNSAFE = set('"%&^|<>!\r\n')


class UpdateError(ValueError):
    pass


def verify(public, message, signature):
    """Ed25519 by the maintained ``cryptography`` library (security program v2.0, P0-6): True when it holds."""
    try:
        Ed25519PublicKey.from_public_bytes(bytes(public)).verify(bytes(signature), bytes(message))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    size: int
    sha256: str
    notes: str = ""
    sections: tuple = ()          # ((heading, (point, ...)), ...): New / Better / Fixed

    @property
    def file_name(self):
        return f"Sharever-Connect-Setup-x64-{self.version}.msi"


def version_key(text):
    match = VERSION.fullmatch(text) if isinstance(text, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def newer(version, current=AGENT_VERSION):
    mine, theirs = version_key(current), version_key(version)
    return mine is not None and theirs is not None and theirs > mine


def signed_text(version, size, sha256, url):
    return f"{version}|{size}|{sha256}|{url}".encode("utf-8")


def notes_text(version, notes, sections):
    """What notesSignature covers: the version and the notes exactly as the manifest carries them."""
    body = json.dumps({"notes": notes, "sections": sections}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return f"sharever-update-notes-v1|{version}|{body}".encode("utf-8")


def allowed_url(url):
    if not isinstance(url, str) or len(url) > 300 or CONTROL.search(url) or " " in url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (parts.scheme == "https" and not parts.username and not parts.password and port is None
            and (parts.hostname or "").lower() in HOSTS and parts.path.lower().endswith(".msi")
            and not parts.query and not parts.fragment)


def parse_manifest(data, public=PUBLIC_KEY):
    """An Update from the manifest bytes. Raises UpdateError unless every check passes."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MANIFEST_LIMIT:
        raise UpdateError("The update information is too large.")
    try:
        doc = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise UpdateError("The update information isn't valid.") from error
    if not isinstance(doc, dict):
        raise UpdateError("The update information isn't valid.")
    version, url, size = doc.get("version"), doc.get("url"), doc.get("size")
    sha256, signature, notes = doc.get("sha256"), doc.get("signature"), doc.get("notes", "")
    if (version_key(version) is None or not allowed_url(url) or type(size) is not int
            or not 0 < size <= SIZE_LIMIT or not isinstance(sha256, str) or not HEX64.fullmatch(sha256)
            or not isinstance(signature, str) or not HEX128.fullmatch(signature)
            or not isinstance(notes, str) or len(notes) > 2000 or CONTROL.search(notes)):
        raise UpdateError("The update information isn't valid.")
    if not verify(public, signed_text(version, size, sha256, url), bytes.fromhex(signature)):
        raise UpdateError("The update isn't signed by Sharever.")
    notes_signature = doc.get("notesSignature")
    if not (isinstance(notes_signature, str) and HEX128.fullmatch(notes_signature)
            and verify(public, notes_text(version, notes, doc.get("sections")), bytes.fromhex(notes_signature))):
        return Update(version, url, size, sha256)   # unsigned or changed notes are never shown
    from .views.feed import FeedError, parse_sections
    try:
        sections = parse_sections(doc.get("sections"))
    except FeedError:
        sections = ()   # what's new is a nicety: an odd list never blocks the update
    return Update(version, url, size, sha256, notes.strip(), sections)


def file_matches(path, update):
    """True when ``path`` is exactly the file the manifest describes."""
    try:
        path = Path(path)
        if path.stat().st_size != update.size:
            return False
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest() == update.sha256
    except OSError:
        return False


def install_after_exit(msi, sha256, pid=None):
    """Start the install of ``msi`` once this Connect (``pid``) has exited. Returns False if it can't.

    The file is checked again at the moment it is installed, not only after the download (security program
    v2.0, P0-6): PowerShell opens it so nobody may change or delete it, hashes that open file, and runs
    Windows Installer while still holding it. A file swapped after the download never installs."""
    msi = Path(msi)
    sha256 = str(sha256 or "").lower()
    if _CMD_UNSAFE & set(str(msi)) or "'" in str(msi) or not HEX64.fullmatch(sha256) or not msi.is_file():
        return False
    pid = os.getpid() if pid is None else pid
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    powershell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    encoded = base64.b64encode(install_script(msi, sha256, pid, system / "msiexec.exe").encode("utf-16-le"))
    subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                      "-EncodedCommand", encoded.decode("ascii")],
                     cwd=str(system), close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    return True


def install_script(msi, sha256, pid, msiexec):
    """The PowerShell that waits for Connect, then checks and installs ``msi`` in one go (install_after_exit)."""
    return "\n".join([
        f"Wait-Process -Id {int(pid)} -Timeout 300 -ErrorAction SilentlyContinue",
        "Start-Sleep -Seconds 2",   # a moment more for Sharever Network to close
        f"$file = [System.IO.File]::Open('{msi}', 'Open', 'Read', 'Read')",
        "try {",
        "  $hash = -join ([System.Security.Cryptography.SHA256]::Create().ComputeHash($file) | "
        "ForEach-Object { $_.ToString('x2') })",
        f"  if ($hash -ne '{sha256}') {{ exit 3 }}",
        f"  Start-Process -FilePath '{msiexec}' -ArgumentList '/i', '\"{msi}\"', '/passive', '/norestart', "
        "'SC_RELAUNCH=1' -Wait",
        "} finally { $file.Dispose() }",
    ])
