"""Pre-select ARK's own server-list filter before Connect opens the game.

ARK SE cannot be sent straight to a server on a local address: Steam's
connect link, "+connect" and a bare address were all tested on Windows and
fail ("Unable to query server info for invite" or a server timeout). Joining
from ARK's own list always worked, so Connect only chooses which list ARK
shows first. It changes exactly one value, only while ARK is closed (ARK
rewrites the file when it exits), never creates the file, and keeps a copy of
the original next to Connect's own state the first time it changes it.
"""

import codecs
import hashlib
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .game_discovery import ASE_CLIENT
from .ini_safety import whole_lines

SECTION = "[/Script/ShooterGame.ShooterGameUserSettings]"
KEY = "LastServerSearchType"
# ARK SE's Session Filter values, read back from GameUserSettings.ini after choosing each in ARK 361.8.
# They do not follow the menu order.
FAVORITES = 3
LAN = 5
SIZE_LIMIT = 256 * 1024


def settings_path(installation):
    return Path(installation.root) / "ShooterGame/Saved/Config/WindowsNoEditor/GameUserSettings.ini"


def decoded(data):
    """(text, encoding with its mark). ARK writes UTF-16 when a value has a letter outside plain English."""
    for mark, name in ((codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be"),
                       (codecs.BOM_UTF8, "utf-8")):
        if data.startswith(mark):
            return data[len(mark):].decode(name), (mark, name)
    return data.decode("utf-8"), (b"", "utf-8")


def with_search_type(text, search_type):
    """The ini text with ARK's filter set, or None when the file has no ARK user-settings section."""
    lines = whole_lines(text)
    newline = "\r\n" if "\r\n" in text else "\n"
    start = next((index for index, line in enumerate(lines) if line.strip() == SECTION), None)
    if start is None:
        return None
    end = next((index for index in range(start + 1, len(lines)) if lines[index].lstrip().startswith("[")),
               len(lines))
    value = f"{KEY}={search_type}"
    for index in range(start + 1, end):
        if lines[index].strip().partition("=")[0].strip() == KEY:
            ending = lines[index][len(lines[index].rstrip("\r\n")):] or newline
            lines[index] = value + ending
            break
    else:
        if not lines[start].endswith(("\n", "\r")):
            lines[start] += newline
        lines.insert(start + 1, value + newline)
    return "".join(lines)


def preset_filter(installations, search_type, backup_dir):
    """Set ARK's Session Filter in every ARK SE client found. True when a file was changed."""
    changed = False
    for item in installations:
        if item.kind != "client" or item.app_id != ASE_CLIENT:
            continue
        path = settings_path(item)
        try:
            if path.is_symlink() or not path.is_file() or path.stat().st_size > SIZE_LIMIT:
                continue
            original = path.read_bytes()
            text, (mark, name) = decoded(original)
        except (OSError, UnicodeDecodeError):
            continue
        updated = with_search_type(text, search_type)
        if updated is None or updated == text:
            continue
        copy = hashlib.sha256(os.path.normcase(str(path)).encode("utf-8")).hexdigest()[:16]
        backup = Path(backup_dir) / f"ark-client-settings-{copy}.ini"
        staged = None
        try:
            if not backup.exists():
                backup.write_bytes(original)
            with NamedTemporaryFile(dir=path.parent, delete=False, prefix=".sharever-") as file:
                staged = Path(file.name)
                file.write(mark + updated.encode(name))
                file.flush()
                os.fsync(file.fileno())
            os.replace(staged, path)
            staged = None
            changed = True
        except OSError:
            continue
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
    return changed
