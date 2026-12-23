"""This install's id: 32 random lowercase hex characters, made once per install of Connect.

pair/start carries it (Mods 0.5.0 server, migration 0078), so signing in again on the same PC reuses this PC's
own earlier (revoked) row on sharever.app instead of adding another PC to Your PCs. Older servers ignore the
field.

It lives in its own file, apart from the device key (device-v2.dpapi): Sign out removes the key and keeps this,
"Remove Connect" removes the whole Connect folder and this with it. It identifies nothing but this install: it
is not derived from the PC, the account or the hardware, and it is never logged.
"""

import os
import re
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

INSTALL_ID = re.compile(r"[0-9a-f]{32}")
FILE_NAME = "install-id"


def is_install_id(value):
    return isinstance(value, str) and INSTALL_ID.fullmatch(value) is not None


def new_install_id():
    return secrets.token_hex(16)


def load_or_create(state_folder):
    """The id stored in ``state_folder``, made and saved first when there is none (or it is unreadable).
    Never raises: a PC whose state folder can't be written still gets an id for this run."""
    path = Path(state_folder) / FILE_NAME
    try:
        text = path.read_text("ascii").strip()
    except (OSError, UnicodeDecodeError):
        text = ""
    if is_install_id(text):
        return text
    value = new_install_id()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile("w", encoding="ascii", dir=path.parent, prefix=".install-id-", delete=False) as handle:
            handle.write(value)
            temporary = Path(handle.name)
        os.replace(temporary, path)
    except OSError:
        pass
    return value
