"""The player's own ARK options, kept on this PC (0.5.6, "My game").

These live in the ARK client's own GameUserSettings.ini and never in a world: a server can't set them for its players
(asked and tried on Steam, "didn't work"), so each player sets them in their own Connect. No screens here.

``read`` gives every option's value. ``save`` changes only the asked keys: ARK must be closed (it rewrites the file
when it exits), unknown lines, line ends and the text encoding stay, the file is never created, and what was written is
read back. The first original of the file is kept in Connect's own folder, and ``put_back`` returns these options, not
the whole file, to what they were in it: ARK's other settings may have changed since.
"""

import hashlib
import logging
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from tempfile import NamedTemporaryFile

from .ark_client_settings import SECTION, SIZE_LIMIT, decoded, settings_path
from .ark_join import ClientState, ark_client_state
from .game_discovery import ASE_CLIENT
from .ini_safety import whole_lines

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Option:
    """One of ARK's options. ``value`` outside this file always means "it happens": ``inverse`` turns ARK's
    "Disable…" keys around. ``usual`` is what ARK's own files hold for it, in that sense."""
    key: str
    usual: object = True
    inverse: bool = False
    limits: tuple = ()          # a number: (lowest, highest); empty is a switch

    def shown(self, text):
        """The value for the file's ``text``; ``usual`` when it is missing or not readable."""
        text = str(text or "").strip()
        if self.limits:
            try:
                number = float(text)
            except ValueError:
                return self.usual
            # Outside the limits: the nearest end (nan has none)
            return self.usual if number != number else min(max(number, self.limits[0]), self.limits[1])
        if text.casefold() not in ("true", "false", "1", "0"):
            return self.usual
        return (text.casefold() in ("true", "1")) != self.inverse

    def written(self, value):
        """The file's text for ``value``; ValueError for one that doesn't fit."""
        if self.limits:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(self.key)
            if not self.limits[0] <= value <= self.limits[1]:
                raise ValueError(self.key)
            return f"{value:.6f}"
        if not isinstance(value, bool):
            raise ValueError(self.key)
        return str(value != self.inverse)


OPTIONS = (
    Option("DisableDefaultCharacterItems", inverse=True),     # skins and costumes in the bag at every respawn
    Option("bDisableMenuTransitions", inverse=True),          # menus fade in
    Option("bNoTooltipDelay", inverse=True),                  # an item's details wait a moment
    Option("CameraShakeScale", usual=0.65, limits=(0.0, 1.0)),
    Option("bCameraViewBob"),                                 # the view sways while walking
    Option("bDisableMeleeCameraSwingAnims", inverse=True),    # the view swings with a hit
    Option("bMotionBlur", usual=False),
    Option("bFirstPersonRiding", usual=False),
    Option("bDisableTorporEffect", inverse=True),             # the screen blurs when knocked out
    Option("bNoBloodEffects", inverse=True),
    Option("bFloatingNames"),
    Option("bPreventColorizedItemNames", inverse=True),
    Option("bPreventCrosshair", inverse=True),                # the world must allow it too
    Option("bPreventHitMarkers", inverse=True),               # the world must allow them too
    Option("bJoinNotifications", usual=False),
    Option("bTemperatureF", usual=False),
    Option("DisableMenuMusic", inverse=True),
    Option("bPreventInventoryOpeningSounds", inverse=True),
    Option("bPreventItemCraftingSounds", inverse=True),
    Option("bToggleToTalk", usual=False),                     # off: the talk key is held
)
BY_KEY = {option.key: option for option in OPTIONS}

# One press: the interruptions players ask about most, off. Everything else stays as it is.
SMOOTH = {"DisableDefaultCharacterItems": False, "bDisableMenuTransitions": False, "bNoTooltipDelay": False,
          "CameraShakeScale": 0.0, "bCameraViewBob": False, "bDisableMeleeCameraSwingAnims": False}


class Saved(Enum):
    DONE = "done"
    SAME = "same"                 # the file already says so
    ARK_OPEN = "ark_open"         # ARK would write its own values over it when it exits
    NO_FILE = "no_file"           # ARK hasn't been started on this PC yet
    READ_ONLY = "read_only"       # the player (or a tool) locked the file
    UNREADABLE = "unreadable"     # not a text file we know, or without ARK's section
    FAILED = "failed"             # Windows refused; the file is as it was


def games(installations):
    """The ARK games on this PC, without servers and other games."""
    return [item for item in installations if item.kind == "client" and item.app_id == ASE_CLIENT]


def _load(installation):
    """(bytes, text, encoding), or the Saved that says why not."""
    path = settings_path(installation)
    try:
        if path.is_symlink():
            return Saved.UNREADABLE
        if not path.is_file():
            return Saved.NO_FILE
        if path.stat().st_size > SIZE_LIMIT:
            return Saved.UNREADABLE
        data = path.read_bytes()
        text, encoding = decoded(data)
    except UnicodeDecodeError:
        return Saved.UNREADABLE
    except OSError as error:
        log.warning("My game: ARK's settings can't be read (%s)", type(error).__name__)
        return Saved.FAILED
    if "\0" in text or not _headers(whole_lines(text)):
        return Saved.UNREADABLE
    return data, text, encoding


def _headers(lines):
    return [index for index, line in enumerate(lines) if line.strip().casefold() == SECTION.casefold()]


def _held(lines):
    """(line number, option) of every known key in ARK's own section."""
    inside = False
    for index, line in enumerate(lines):
        plain = line.strip()
        if plain.startswith("["):
            inside = plain.casefold() == SECTION.casefold()
        elif inside and "=" in plain:
            option = _FOLDED.get(plain.partition("=")[0].strip().casefold())
            if option is not None:
                yield index, option


_FOLDED = {option.key.casefold(): option for option in OPTIONS}


def _texts(text):
    lines, found = whole_lines(text), {}
    for index, option in _held(lines):
        found.setdefault(option.key, lines[index].partition("=")[2].strip())
    return found


def read(installation):
    """{key: value} for every option, or the Saved that says why it can't be read."""
    loaded = _load(installation)
    if isinstance(loaded, Saved):
        return loaded
    found = _texts(loaded[1])
    return {option.key: option.shown(found.get(option.key)) for option in OPTIONS}


def _plain(text):
    """A value as ARK reads it, for comparing: true/1, false/0 and numbers however they are written."""
    text = {"true": "1", "false": "0"}.get(text.strip().casefold(), text.strip().casefold())
    try:
        return float(text)
    except ValueError:
        return text


def changed_text(text, wanted):
    """``text`` with ``wanted`` ({key: the file's text}) in ARK's section. Every other line stays byte for byte."""
    lines = whole_lines(text)
    newline = "\r\n" if "\r\n" in text else "\n"
    left = dict(wanted)
    for index, option in list(_held(lines)):
        if option.key in wanted:
            ending = lines[index][len(lines[index].rstrip("\r\n")):]
            lines[index] = f"{option.key}={wanted[option.key]}{ending}"
            left.pop(option.key, None)
    if left:
        start = _headers(lines)[0]
        if not lines[start].endswith(("\n", "\r")):
            lines[start] += newline
        lines[start + 1:start + 1] = [f"{key}={value}{newline}" for key, value in left.items()]
    return "".join(lines)


def _backup(installation, backup_dir):
    path = os.path.normcase(str(settings_path(installation)))
    return Path(backup_dir) / f"ark-own-game-{hashlib.sha256(path.encode('utf-8')).hexdigest()[:16]}.ini"


def _staged(path, data):
    """``data`` whole on the disk beside ``path``, ready to take its place."""
    with NamedTemporaryFile(dir=path.parent, delete=False, prefix=".sharever-") as file:
        staged = Path(file.name)
        try:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        except OSError:
            file.close()
            staged.unlink(missing_ok=True)
            raise
    return staged


def save(installation, values, backup_dir, *, client_state=ark_client_state):
    """Write ``values`` ({key: value}) and say how it went. ValueError for an unknown key or value."""
    try:
        wanted = {key: BY_KEY[key].written(value) for key, value in values.items()}
    except KeyError as error:
        raise ValueError(str(error)) from None
    return _write(installation, wanted, backup_dir, client_state)


def _write(installation, wanted, backup_dir, client_state):
    if client_state() is not ClientState.CLOSED:
        return Saved.ARK_OPEN
    loaded = _load(installation)
    if isinstance(loaded, Saved):
        return loaded
    original, text, (mark, encoding) = loaded
    found = _texts(text)
    # What already means the same stays as it is written ("0.65" isn't rewritten to "0.650000").
    wanted = {key: value for key, value in wanted.items() if key not in found or _plain(found[key]) != _plain(value)}
    updated = changed_text(text, wanted)
    if updated == text:
        return Saved.SAME
    path, staged = settings_path(installation), None
    try:
        if not os.access(path, os.W_OK):
            return Saved.READ_ONLY
        backup = _backup(installation, backup_dir)
        if not backup.exists():
            backup.parent.mkdir(parents=True, exist_ok=True)
            os.replace(_staged(backup, original), backup)
        data = mark + updated.encode(encoding)
        staged = _staged(path, data)
        # The last look before the swap: ARK opened meanwhile, or the file isn't the one read above.
        if client_state() is not ClientState.CLOSED:
            return Saved.ARK_OPEN
        if path.read_bytes() != original:
            log.warning("My game: ARK's settings changed while saving; nothing was written")
            return Saved.FAILED
        os.replace(staged, path)
        staged = None
        if path.read_bytes() != data:
            log.warning("My game: ARK's settings don't hold what was written")
            return Saved.FAILED
    except OSError as error:
        log.warning("My game: ARK's settings can't be saved (%s)", type(error).__name__)
        return Saved.FAILED
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    log.info("My game: %d of ARK's own options saved: %s", len(wanted), ", ".join(sorted(wanted)))
    return Saved.DONE


def can_put_back(installation, backup_dir):
    return _backup(installation, backup_dir).is_file()


def put_back(installation, backup_dir, *, client_state=ark_client_state):
    """These options as they were before Connect first changed them; ones the original didn't hold get ARK's usual
    value. The rest of the file stays as it is now."""
    try:
        text = decoded(_backup(installation, backup_dir).read_bytes())[0]
    except FileNotFoundError:
        return Saved.SAME
    except (OSError, UnicodeDecodeError) as error:
        log.warning("My game: the kept original can't be read (%s)", type(error).__name__)
        return Saved.FAILED
    found = _texts(text)
    return _write(installation, {option.key: found.get(option.key) or option.written(option.usual)
                                 for option in OPTIONS}, backup_dir, client_state)
