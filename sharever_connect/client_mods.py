"""Mods for joining a friend's world: get them onto this PC before ARK needs them.

When a player joins a modded ARK world, ARK downloads the missing mods right then. With many or large
mods that can take a long time, time out or crash the game. Connect offers to download them first: it
fetches each mod with Steam's own download tool (SteamCMD, signed in anonymously, from Valve's
servers) and installs it into ARK's Mods folder, the same way it installs mods for a server it hosts.

Nothing here runs on its own: the player is asked first, and Connect never writes into ARK's folder
while ARK is open. Mod sizes and versions come from the Steam Workshop's public web API.
"""

import json
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .ark_studio_config import MOD_ID
from .ark_workshop import Workshop
from .ark_worlds import read_record
from .game_discovery import ASE_CLIENT
from .preparation_io import PrepareCancelled, PrepareError
from .server_preparation import _check_path
from .steam_vdf import read_vdf

DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
DETAILS_HOST = "api.steampowered.com"
DETAILS_LIMIT = 4 * 1024**2
STATE_FOLDER = ".sharever-mods"      # inside ShooterGame/Saved: receipts and staging, on ARK's own drive
ARK_OPEN = "Close ARK first. Connect can’t add mods while the game is open."

# What a mod on this PC is, for one world.
READY, UPDATE, MISSING = "ready", "update", "missing"
# Who put a mod's files in ARK's Mods folder.
BY_CONNECT, BY_STEAM, BY_OTHER, BY_GAME = "connect", "steam", "other", "game"
# Mods that come with ARK itself: never downloaded, always ready.
BUILT_IN = {"111111111": "Primitive+"}


@dataclass(frozen=True)
class ModInfo:
    """One Workshop item as Steam describes it. ``version`` is the item's content manifest, the same
    number Steam's download tool records, so it tells whether the files here are the latest."""

    id: str
    title: str = ""
    size: int | None = None        # download size in bytes
    version: str | None = None
    updated: int | None = None     # Unix time of the last update on the Workshop


@dataclass(frozen=True)
class ModState:
    id: str
    title: str
    size: int | None
    state: str                     # READY, UPDATE or MISSING
    source: str | None = None      # BY_CONNECT, BY_STEAM, BY_OTHER, or None when missing


def mod_ids(values):
    """The valid Workshop ids in ``values`` (strings or {id, enabled} items), in order, without repeats."""
    seen, result = set(), []
    for value in values or ():
        if isinstance(value, dict):
            if value.get("enabled") is False:
                continue
            value = value.get("id")
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if isinstance(value, str) and MOD_ID.fullmatch(value) and value not in seen:
            seen.add(value)
            result.append(value)
    return tuple(result)


def _number(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        return int(value)
    return None


def parse_details(doc):
    """{id: ModInfo} from a GetPublishedFileDetails reply. Items that aren't public ARK SE mods are left out."""
    found = {}
    response = doc.get("response") if isinstance(doc, dict) else None
    items = response.get("publishedfiledetails") if isinstance(response, dict) else None
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict) or item.get("result") != 1:
            continue
        number = str(item.get("publishedfileid") or "")
        if not MOD_ID.fullmatch(number) or str(item.get("consumer_app_id")) != ASE_CLIENT:
            continue
        title = item.get("title") if isinstance(item.get("title"), str) else ""
        title = re.sub(r"[\x00-\x1f\x7f]", " ", title).strip()[:80]
        version = str(item.get("hcontent_file") or "")
        found[number] = ModInfo(number, title, _number(item.get("file_size")),
                                version if re.fullmatch(r"[1-9][0-9]{0,19}", version) else None,
                                _number(item.get("time_updated")))
    return found


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_details(numbers, opener=None, timeout=20):
    """Ask the Steam Workshop for each mod's name, size and latest version. {} when Steam can't be reached."""
    numbers = mod_ids(numbers)[:100]
    if not numbers:
        return {}
    form = {"itemcount": str(len(numbers))}
    form.update({f"publishedfileids[{index}]": number for index, number in enumerate(numbers)})
    request = urllib.request.Request(DETAILS_URL, data=urllib.parse.urlencode(form).encode("ascii"),
                                     headers={"User-Agent": "ShareverConnect"}, method="POST")
    if urllib.parse.urlsplit(request.full_url).hostname != DETAILS_HOST:
        return {}
    opener = opener or urllib.request.build_opener(_NoRedirect()).open
    try:
        with opener(request, timeout=timeout) as reply:
            data = reply.read(DETAILS_LIMIT + 1)
        if len(data) > DETAILS_LIMIT:
            return {}
        return parse_details(json.loads(data))
    except (OSError, urllib.error.URLError, ValueError, TypeError, AttributeError):
        return {}


def mods_folder(game_root):
    return Path(game_root) / "ShooterGame" / "Content" / "Mods"


def steam_subscribed(game_root):
    """Workshop ids Steam itself keeps for ARK in this library (the player subscribed to them)."""
    steamapps = Path(game_root).parent.parent
    try:
        info = read_vdf(steamapps / "workshop" / f"appworkshop_{ASE_CLIENT}.acf")["appworkshop"]
        items = info.get("workshopitemsinstalled") or {}
        return frozenset(key for key in items if MOD_ID.fullmatch(key)) if isinstance(items, dict) else frozenset()
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return frozenset()


class ClientWorkshop(Workshop):
    """ark_workshop.Workshop, aimed at ARK's own Mods folder instead of a server's.

    Steam's download tool and its download cache live in Connect's folder (``tools``). Receipts and the
    staging area live next to the game (ShooterGame/Saved/.sharever-mods), because the finished files are
    moved into place, and a move only works within one drive."""

    def __init__(self, tools, game_root):
        super().__init__(Path(tools), Path(game_root) / "ShooterGame" / "Saved" / STATE_FOLDER)
        self.content = mods_folder(game_root)
        self.downloads = self.install / "steamcmd" / "steamapps" / "workshop"
        self.guard = lambda: None   # raises when the files must not be moved now (ARK is open)

    def _publish(self, number, version, source, cancel):
        self.guard()
        return super()._publish(number, version, source, cancel)


class ClientMods:
    """The ARK mods on this PC and getting the ones a world needs. Blocking: call from a worker thread."""

    def __init__(self, tools, game_root, ark_open=None):
        self.tools = Path(tools)
        self.game_root = Path(game_root)
        self.folder = mods_folder(game_root)
        self.workshop = ClientWorkshop(tools, game_root)
        if ark_open is None:
            from .ark_join import ClientState, ark_client_state
            ark_open = lambda: ark_client_state() is not ClientState.CLOSED   # noqa: E731
        self.ark_open = ark_open

    def receipt(self, number):
        try:
            record = read_record(self.workshop._receipt(number))
        except (OSError, ValueError, PrepareError):
            return None
        return record if isinstance(record, dict) and record.get("id") == number else None

    def present(self, number):
        try:
            _check_path(self.folder / number)
            return (self.folder / number).is_dir() and (self.folder / (number + ".mod")).is_file()
        except (OSError, PrepareError):
            return False

    def source(self, number, subscribed=None):
        """Who installed mod ``number`` here (BY_CONNECT, BY_STEAM or BY_OTHER), or None when it's missing."""
        if number in BUILT_IN:
            return BY_GAME
        if not self.present(number):
            return None
        if self.receipt(number) is not None:
            return BY_CONNECT
        subscribed = steam_subscribed(self.game_root) if subscribed is None else subscribed
        return BY_STEAM if number in subscribed else BY_OTHER

    def states(self, numbers, details):
        """[ModState] for a world's mods. A mod Connect installed needs an update when Steam has a newer
        version; one that Steam or the player installed is left to them."""
        subscribed = steam_subscribed(self.game_root)
        result = []
        for number in mod_ids(numbers):
            info = details.get(number) or ModInfo(number, BUILT_IN.get(number, ""))
            source = self.source(number, subscribed)
            if source is None:
                state = MISSING
            elif source == BY_CONNECT and info.version and (self.receipt(number) or {}).get("version") != info.version:
                state = UPDATE
            else:
                state = READY
            result.append(ModState(number, info.title, info.size, state, source))
        return result

    def installed(self):
        """[(id, size on disk in bytes, source)] for every mod in ARK's Mods folder, by id."""
        try:
            _check_path(self.folder)
            names = sorted(os.listdir(self.folder)) if self.folder.is_dir() else []
        except (OSError, PrepareError):
            return []
        subscribed = steam_subscribed(self.game_root)
        result = []
        for name in names:
            if not MOD_ID.fullmatch(name) or not self.present(name):
                continue
            result.append((name, folder_size(self.folder / name), self.source(name, subscribed)))
        return result

    def downloaded_bytes(self):
        """Bytes Steam's download tool has written so far (its download and content folders)."""
        return folder_size(self.workshop.downloads)

    def guard(self):
        if self.ark_open():
            raise PrepareError(ARK_OPEN)

    def install(self, number, cancel, report, progress=None):
        """Download mod ``number`` and put it in ARK's Mods folder. Raises PrepareError with words to show.

        ``progress()`` is called about every 2 seconds while Steam downloads. If ARK opens meanwhile, the
        download stops before anything is written into ARK's folder."""
        self.guard()

        def activity():
            self.guard()
            if progress is not None:
                progress()

        self.workshop.guard = self.guard
        self.workshop.on_activity = activity
        self.tools.mkdir(parents=True, exist_ok=True)
        self.workshop.state.mkdir(parents=True, exist_ok=True)
        try:
            try:
                return self.workshop.acquire(number, cancel, report)
            except PrepareCancelled:
                raise
            except PrepareError as error:
                # Steam's download tool updates itself on its first run and stops there: one more try.
                if str(error) == ARK_OPEN:
                    raise
                return self.workshop.acquire(number, cancel, report)
        finally:
            self.workshop.on_activity = None
            self.clean()

    def clean(self):
        """Remove the download cache and finished install jobs: the files now live in ARK's Mods folder."""
        shutil.rmtree(self.workshop.downloads, ignore_errors=True)
        try:
            for path in self.workshop.state.glob("mod-txn-*"):
                if path.is_dir() and not self.workshop.intent.exists():
                    shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def folder_size(root):
    total = 0
    try:
        for folder, _, names in os.walk(root, followlinks=False):
            for name in names:
                try:
                    total += (Path(folder) / name).stat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


SERVER_RUNNING = "Save and stop the world first. Connect can’t change the server’s mods while it runs."


class ServerMods:
    """The same, for the ARK server files of a world this PC hosts (Connect's hosting folder).

    Mods land in the server's Mods folder exactly as Start would put them there, so the first Start only
    checks them instead of downloading. They aren't switched on: the world's settings still decide which
    mods run, and only when it starts. Blocking: call from a worker thread."""

    def __init__(self, install, server_running=None):
        self.root = Path(install)
        self.workshop = Workshop(self.root, self.root / "studio")
        if server_running is None:
            from .ark_process import uses_executable
            executable = self.root / "server" / "ShooterGame" / "Binaries" / "Win64" / "ShooterGameServer.exe"
            server_running = lambda: uses_executable(executable)   # noqa: E731
        self.server_running = server_running

    def receipt(self, number):
        try:
            record = read_record(self.workshop._receipt(number))
        except (OSError, ValueError, PrepareError):
            return None
        return record if isinstance(record, dict) and record.get("id") == number else None

    def states(self, numbers, details):
        result = []
        for number in mod_ids(numbers):
            info = details.get(number) or ModInfo(number, BUILT_IN.get(number, ""))
            receipt = None if number in BUILT_IN else self.receipt(number)
            present = number in BUILT_IN or (receipt is not None and all(
                os.path.lexists(path) for path in self.workshop._targets(number)))
            if not present:
                state = MISSING
            elif receipt is not None and info.version and receipt.get("version") != info.version:
                state = UPDATE
            else:
                state = READY
            result.append(ModState(number, info.title, info.size, state, BY_CONNECT if present else None))
        return result

    def downloaded_bytes(self):
        return folder_size(self.workshop.downloads)

    def guard(self):
        if self.server_running():
            raise PrepareError(SERVER_RUNNING)

    def install(self, number, cancel, report, progress=None):
        from .server_preparation import install_lock, lock_policy, start_waiting

        self.guard()
        if start_waiting(self.root):
            raise PrepareCancelled   # a start needs the server folder now: it downloads these mods itself

        def activity():
            self.guard()
            if progress is not None:
                progress()

        self.workshop.on_activity = activity
        yields = cancel if hasattr(cancel, "set") else None
        try:
            with lock_policy("the server mod download", yields=yields), install_lock(self.root):
                self.workshop.state.mkdir(exist_ok=True)
                try:
                    return self.workshop.acquire(number, cancel, report)
                except PrepareCancelled:
                    raise
                except PrepareError as error:
                    if str(error) == SERVER_RUNNING:
                        raise
                    return self.workshop.acquire(number, cancel, report)
        finally:
            self.workshop.on_activity = None
