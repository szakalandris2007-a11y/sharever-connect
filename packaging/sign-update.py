"""Write the signed update manifest (connect-update.json) for a built Connect MSI.

Usage: python packaging/sign-update.py <msi> <download url> [--notes "plain text"]
       [--sections <json file>] [--key <file>] [--out <file>]

--sections is a JSON object of what's new, e.g. {"new": ["..."], "improved": ["..."], "fixed": ["..."]}.
Notes and sections are signed too (notesSignature), so Connect shows them only as written here.

The key file holds the release key's 32-byte Ed25519 secret as 64 hex characters. It lives outside
the repository (default: %USERPROFILE%\\.sharever-release\\update-signing.key) and is never printed.
Connect accepts the manifest only when its signature matches the public key pinned in updates.py.
"""

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sharever_connect import ed25519  # noqa: E402
from sharever_connect.updates import (  # noqa: E402
    PUBLIC_KEY, allowed_url, notes_text, parse_manifest, signed_text, version_key)

DEFAULT_KEY = Path(os.environ.get("USERPROFILE", "~")).expanduser() / ".sharever-release" / "update-signing.key"


def manifest(msi, url, secret, notes="", version=None, sections=None):
    msi = Path(msi)
    if version is None:
        name = msi.name
        prefix = "Sharever-Connect-Setup-x64-"
        if not name.startswith(prefix) or not name.endswith(".msi"):
            raise SystemExit("Name the MSI Sharever-Connect-Setup-x64-<version>.msi or pass --version.")
        version = name[len(prefix):-len(".msi")]
    if version_key(version) is None:
        raise SystemExit("The version must look like 0.3.7.")
    if not allowed_url(url):
        raise SystemExit("The download link must be an https sharever.app link to the .msi.")
    digest = hashlib.sha256()
    with msi.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    size, sha256 = msi.stat().st_size, digest.hexdigest()
    signature = ed25519.sign(secret, signed_text(version, size, sha256, url)).hex()
    document = {"version": version, "url": url, "size": size, "sha256": sha256, "notes": notes,
                "signature": signature}
    if sections is not None:
        document["sections"] = sections
    document["notesSignature"] = ed25519.sign(secret, notes_text(version, notes, sections)).hex()
    data = json.dumps(document, indent=2).encode("utf-8")
    update = parse_manifest(data, ed25519.public_key(secret))   # the same checks Connect makes
    if sections and not update.sections:
        raise SystemExit("Connect wouldn't show these sections: keep to new/improved/fixed lists of plain text.")
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("msi")
    parser.add_argument("url")
    parser.add_argument("--notes", default="")
    parser.add_argument("--sections", help="JSON file with what's new")
    parser.add_argument("--version")
    parser.add_argument("--key", default=str(DEFAULT_KEY))
    parser.add_argument("--out", default="connect-update.json")
    args = parser.parse_args(argv)
    secret = bytes.fromhex(Path(args.key).read_text(encoding="ascii").strip())
    if ed25519.public_key(secret) != PUBLIC_KEY:
        raise SystemExit("This key doesn't match the public key Connect trusts (updates.PUBLIC_KEY).")
    sections = json.loads(Path(args.sections).read_text(encoding="utf-8")) if args.sections else None
    data = manifest(args.msi, args.url, secret, args.notes, args.version, sections)
    Path(args.out).write_bytes(data + b"\n")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
