"""Mods for joining a friend's world: which ones this PC has.

0.5.0: ARK takes only mods the player's own Steam has (steam_get.py), so in the app ``through_steam`` is on and
Connect's download below isn't used for the game any more. ``ClientMods.states`` is the one place that decides
whether a mod is ready for the player's game.

When a player joins a modded ARK world, ARK downloads the missing mods right then. With many or large
mods that can take a long time, time out or crash the game. Connect offers to download them first: it
fetches each mod with Steam's own download tool (SteamCMD, signed in anonymously, from Valve's
servers) and installs it into ARK's Mods folder, the same way it installs mods for a server it hosts.

Nothing here runs on its own: the player is asked first, and Connect never writes into ARK's folder
while ARK is open. Mod sizes and versions come from the Steam Workshop's public web API.
"""

import json
import logging
import os
import re
import shutil
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import ark_copy
from .ark_studio_config import MOD_ID
from .ark_workshop import FILES_BUSY, Workshop, plain_errors   # noqa: F401  (FILES_BUSY: the words callers know)
from .ark_worlds import read_record
from .game_discovery import ASE_CLIENT
from .mod_room import DiskSizes, Need, SteamCache, folder_size, short_for
from .mod_store import ModStore, publish, restore
from .preparation_io import PrepareCancelled, PrepareError, check_cancel
from .server_preparation import Retry, _check_path, _require_space
from .steam_vdf import read_vdf

log = logging.getLogger(__name__)

DETAILS_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetPublishedFileDetails/v1/"
COLLECTION_URL = "https://api.steampowered.com/ISteamRemoteStorage/GetCollectionDetails/v1/"
DETAILS_HOST = "api.steampowered.com"
DETAILS_LIMIT = 4 * 1024**2
DETAILS_BATCH, MOST_DETAILS = 100, 1000
STATE_FOLDER = ".sharever-mods"      # inside ShooterGame/Saved: receipts and staging, on ARK's own drive
AGAIN = "Trying again"
ARK_OPEN = "Close ARK first. Connect can’t add mods while it’s open."

# What a mod on this PC is, for one world.
READY, UPDATE, MISSING = "ready", "update", "missing"
# Through Steam, what a mod the player is subscribed to still waits for (ModState.why): Steam downloads it (the first
# time, or a newer version), ARK unpacks it, or ARK's copy is broken and has to be made again.
DOWNLOAD, INSTALL, REPAIR = "download", "install", "repair"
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
    preview: str = ""              # its picture's address as Steam sent it (mod_pictures.learn checks it)


@dataclass(frozen=True)
class ModState:
    id: str
    title: str
    size: int | None
    state: str                     # READY, UPDATE or MISSING
    source: str | None = None      # BY_CONNECT, BY_STEAM, BY_OTHER, or None when missing
    why: str = ""                  # through Steam: DOWNLOAD, INSTALL or REPAIR, what the mod still waits for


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
        preview = item.get("preview_url")
        found[number] = ModInfo(number, title, _number(item.get("file_size")),
                                version if re.fullmatch(r"[1-9][0-9]{0,19}", version) else None,
                                _number(item.get("time_updated")),
                                preview if isinstance(preview, str) and len(preview) <= 2000 else "")
    return found


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_details(numbers, opener=None, timeout=20):
    """Ask the Steam Workshop for each mod's name, size and latest version, 100 at a time. {} when Steam can't be
    reached; what did come in when it stops answering halfway."""
    numbers, found = mod_ids(numbers)[:MOST_DETAILS], {}
    for start in range(0, len(numbers), DETAILS_BATCH):
        answer = _fetch_batch(numbers[start:start + DETAILS_BATCH], opener, timeout)
        if answer is None:
            break
        found.update(answer)
    return found


def _ask_steam(url, form, opener, timeout):
    """Steam's JSON answer to one form, or None when it didn't answer with one."""
    request = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode("ascii"),
                                     headers={"User-Agent": "ShareverConnect"}, method="POST")
    if urllib.parse.urlsplit(request.full_url).hostname != DETAILS_HOST:
        return None
    opener = opener or urllib.request.build_opener(_NoRedirect()).open
    try:
        with opener(request, timeout=timeout) as reply:
            data = reply.read(DETAILS_LIMIT + 1)
        return None if len(data) > DETAILS_LIMIT else json.loads(data)
    except (OSError, urllib.error.URLError, ValueError, TypeError, AttributeError):
        return None


def _fetch_batch(numbers, opener, timeout):
    """{id: ModInfo} for at most DETAILS_BATCH mods, or None when Steam didn't answer."""
    form = {"itemcount": str(len(numbers))}
    form.update({f"publishedfileids[{index}]": number for index, number in enumerate(numbers)})
    data = _ask_steam(DETAILS_URL, form, opener, timeout)
    if data is None:
        return None
    try:
        return parse_details(data)
    except (TypeError, ValueError, AttributeError):
        return None


def parse_collection(doc, number):
    """The mod ids of one collection from a GetCollectionDetails reply, in the collection's own order; None when it
    can't be read. Collections inside the collection aren't mods and are left out."""
    response = doc.get("response") if isinstance(doc, dict) else None
    items = response.get("collectiondetails") if isinstance(response, dict) else None
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict) or str(item.get("publishedfileid")) != str(number) or item.get("result") != 1:
            continue
        children = [child for child in item.get("children") or () if isinstance(child, dict)
                    and child.get("filetype") == 0]
        children.sort(key=lambda child: _number(child.get("sortorder")) or 0)
        return mod_ids(str(child.get("publishedfileid")) for child in children)[:MOST_DETAILS]
    return None


def fetch_collection(number, opener=None, timeout=20):
    """Every mod id in a public Steam collection, asked from Steam itself (no key), or None."""
    if not MOD_ID.fullmatch(str(number)):
        return None
    data = _ask_steam(COLLECTION_URL, {"collectioncount": "1", "publishedfileids[0]": str(number)}, opener, timeout)
    try:
        return parse_collection(data, number)
    except (TypeError, ValueError, AttributeError):
        return None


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


def steam_wanted(game_root):
    """Workshop ids the player is subscribed to in Steam, also the ones Steam hasn't downloaded yet; None when
    Steam's record can't be read. Read only."""
    path = Path(game_root).parent.parent / "workshop" / f"appworkshop_{ASE_CLIENT}.acf"
    try:
        if not path.exists():
            return frozenset()   # no ARK mod subscribed in this library yet
        info = read_vdf(path)["appworkshop"]
    except (OSError, KeyError, TypeError, ValueError):
        return None   # Steam is writing it: asked again
    if not isinstance(info, dict):
        return None
    found = set()
    for part, needs in (("workshopitemsinstalled", None), ("workshopitemdetails", "subscribedby")):
        items = info.get(part)
        for number, item in items.items() if isinstance(items, dict) else ():
            if MOD_ID.fullmatch(number) and (needs is None or (isinstance(item, dict) and item.get(needs))):
                found.add(number)
    return frozenset(found)


@dataclass(frozen=True)
class SteamItem:
    """One ARK mod in Steam's own record. ``version`` is what is on this PC (None: not downloaded yet),
    ``latest`` the newest one Steam knows of."""

    version: str | None = None
    latest: str | None = None
    updated: int | None = None     # when its author published ``version`` (Unix time)

    def newest(self, info):
        """The newest version there is: what Steam's record or the Workshop (``info``) says, whichever is later. The
        Workshop's answer can be 15 minutes old, so another version there isn't always a newer one."""
        web = info.version if info is not None else None
        if self.latest and self.latest != self.version:
            return self.latest
        if web and web != self.version and not (self.updated and info.updated and info.updated <= self.updated):
            return web
        return self.version or self.latest or web


def steam_items(game_root):
    """{mod id: SteamItem} for the mods the player's Steam has or is subscribed to in this library, or None when
    the record can't be read right now. Read only."""
    path = Path(game_root).parent.parent / "workshop" / f"appworkshop_{ASE_CLIENT}.acf"
    try:
        if not path.exists():
            return {}
        info = read_vdf(path)["appworkshop"]
        parts = [info.get(part) for part in ("workshopitemsinstalled", "workshopitemdetails")]
    except (OSError, KeyError, TypeError, ValueError, AttributeError):
        return None

    def version(value):
        return value if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value) else None

    installed, details = (part if isinstance(part, dict) else {} for part in parts)
    found = {}
    for number in {*installed, *details}:
        here, more = (part.get(number) if isinstance(part.get(number), dict) else {} for part in (installed, details))
        if MOD_ID.fullmatch(number) and (number in installed or more.get("subscribedby")):
            found[number] = SteamItem(version(here.get("manifest")), version(more.get("latest_manifest")),
                                      _number(here.get("timeupdated")))
    return found


class ClientWorkshop(Workshop):
    """ark_workshop.Workshop, aimed at ARK's own Mods folder instead of a server's.

    Steam's download tool and its download cache live in Connect's folder (``tools``). Receipts and the
    staging area live next to the game (ShooterGame/Saved/.sharever-mods), because the finished files are
    moved into place, and a move only works within one drive. The version an update replaces moves to the
    old-version store there (mod_store), unless ``keep_old`` is off."""

    def __init__(self, tools, game_root):
        super().__init__(Path(tools), Path(game_root) / "ShooterGame" / "Saved" / STATE_FOLDER)
        self.content = mods_folder(game_root)
        self.downloads = self.install / "steamcmd" / "steamapps" / "workshop"
        self.guard = lambda: None   # raises when the files must not be moved now (ARK is open)
        self.store = ModStore(self.state)
        self.keep_old = True
        self.sizes = DiskSizes(self.state)
        self.measured = self.sizes.note
        self.cache = SteamCache(self.downloads)

    def _publish(self, number, version, source, cancel):
        # Mods part D: staged, then checked against ARK once more right before the first file moves.
        return publish(self, self.store, number, version, source, cancel, self.guard, self.keep_old)


class _Downloads:
    """What Connect's own download knows about the mods it gets, the same for ARK's Mods folder (ClientMods) and for
    a server's (ServerMods): what is here already, the room it needs, and what the mods take on disk."""

    keeps_downloads = False   # Steam's cache keeps a mod's download after it is installed

    def copies(self):
        """{id: version} of the mods the player's own Steam lists on this PC: those are copied, not downloaded."""
        source = self.workshop.copies
        return {number: version for number, (version, _size) in source.record().items()} if source is not None else {}

    def downloaded_of(self, versions):
        """{id: bytes of that mod's download that are here}, also from an earlier try: a download that is carried on
        doesn't start at 0. ``versions`` {id: Steam's version, or None}: a finished copy counts only when it is
        that version (an older one left in the cache is no progress)."""
        found = {}
        for number, version in versions.items():
            done = self.workshop.downloaded(number)
            found[number] = self.workshop.cache.here(number, done is not None and version in (None, done[1]))
        return found

    def disk_sizes(self, numbers):
        """{id: {version: bytes on disk}} for the mods Connect installed, as measured when they were unpacked. One
        installed before build27 is measured once, here, and remembered."""
        found = {}
        unfinished = self.workshop.unfinished()
        for number in mod_ids(numbers):
            receipt = self.receipt(number)
            version = receipt.get("version") if receipt is not None else None
            if not isinstance(version, str) or number == unfinished or not self.present(number):
                continue
            size = self.workshop.sizes.get(number, version)
            if size is None:
                size = folder_size(self.workshop.content / number)
                self.workshop.sizes.note(number, version, size)
            if size:
                found[number] = {version: size}
        return found

    def shortage(self, groups, details, keep=True):
        """mod_room.Short when the drives haven't room for ``groups`` (tuples of ids, each downloaded together, in
        order) at the fullest moment of the run, else None. A mod whose size Steam didn't say isn't counted."""
        from .mod_sync import free_space
        copies = self.copies()
        needs = []
        for group in groups:
            part = []
            for number in group:
                info = details.get(number)
                if info is None or not info.size:
                    continue
                here = (info.size if copies.get(number) == info.version
                        else self.downloaded_of({number: info.version})[number])
                old = (self.receipt(number) or {}).get("version")
                frees = 0 if keep or old is None else self.workshop.sizes.get(number, old) or 0
                part.append(Need(info.size, min(here, info.size), self.workshop.sizes.get(number, info.version), frees))
            needs.append(part)
        return short_for(needs, *free_space(self.tools), *free_space(self.workshop.state), self.keeps_downloads)

    def release(self):
        """The run of mods ended: nothing waits for install() any more. What prefetch() left in Steam's cache
        stays for a retry and goes with the next mod that installs."""
        self.workshop.fetched = {}


class ClientMods(_Downloads):
    """The ARK mods on this PC and getting the ones a world needs. Blocking: call from a worker thread."""

    def __init__(self, tools, game_root, ark_open=None, through_steam=False):
        self.through_steam = through_steam   # the app: only a mod Steam has is ready for the game
        self.tools = Path(tools)
        self.game_root = Path(game_root)
        self.folder = mods_folder(game_root)
        self.workshop = ClientWorkshop(tools, game_root)
        self.items = {}                      # steam_items, as last read
        self.ark_copies = ark_copy.ArkCopies(
            self.folder, self.game_root.parent.parent / "workshop" / "content" / ASE_CLIENT)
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
        if not self.present(number) or number == self.workshop.unfinished():
            return None   # files a swap was moving when Connect stopped are no mod until it is undone
        subscribed = steam_subscribed(self.game_root) if subscribed is None else subscribed
        if self.through_steam and number in subscribed:
            return BY_STEAM   # ARK replaced Connect's copy with Steam's
        if self.receipt(number) is not None:
            return BY_CONNECT
        return BY_STEAM if number in subscribed else BY_OTHER

    def states(self, numbers, details):
        """[ModState] for a world's mods. A mod Connect installed needs an update when Steam has a newer
        version; one that Steam or the player installed is left to them.
        Through Steam it is _steam_state that decides."""
        if self.through_steam:
            items = steam_items(self.game_root)
            if items is None:          # Steam is writing its record: what it said last still holds
                items = self.items
            self.items = items
            return [self._steam_state(number, details.get(number), items) for number in mod_ids(numbers)]
        subscribed = steam_subscribed(self.game_root)
        result = []
        for number in mod_ids(numbers):
            info = details.get(number) or ModInfo(number, BUILT_IN.get(number, ""))
            source = self.source(number, subscribed)   # None too for a mod whose swap was interrupted: never Ready
            if source is None:
                state = MISSING
            elif source == BY_CONNECT and info.version and (self.receipt(number) or {}).get("version") != info.version:
                state = UPDATE
            else:
                state = READY
            result.append(ModState(number, info.title, info.size, state, source))
        return result

    def _steam_state(self, number, info, items):
        """Ready means all of it: Steam has downloaded the mod, it is the newest version, and ARK's own copy is that
        version, complete. Any copy Steam doesn't know is MISSING: ARK downloads it again."""
        info = info or ModInfo(number, BUILT_IN.get(number, ""))
        if number in BUILT_IN:
            return ModState(number, info.title, info.size, READY, BY_GAME)
        item = items.get(number)
        if item is None:
            return ModState(number, info.title, info.size, MISSING, None)
        state, why = READY, ""
        latest = item.newest(info)
        if item.version is None and number not in steam_subscribed(self.game_root):
            state, why = MISSING, DOWNLOAD
        elif item.version and latest and item.version != latest:
            state, why = UPDATE, DOWNLOAD
        else:
            copy = self.ark_copies.look(number)
            if copy == ark_copy.DAMAGED:
                state, why = MISSING, REPAIR
            elif copy != ark_copy.SAME:
                state, why = MISSING, INSTALL
        return ModState(number, info.title, info.size, state, BY_STEAM, why)

    def settle(self, numbers, cancel=None):
        """Read the mod files that names and times can't vouch for (ark_copy). True when something was read, so the
        states may be different now. Slow for a big mod: never on the thread that answers the screens."""
        read = False
        for number in mod_ids(numbers):
            if number not in BUILT_IN and self.ark_copies.needs_settling(number):
                read = self.ark_copies.settle(number, cancel) is not None or read
        return read

    def repair(self, number):
        """Take away ARK's broken copy of a mod Steam has: ARK unpacks it again the next time it is open."""
        self.guard()
        if self.ark_copies.look(number) != ark_copy.DAMAGED:
            return False
        folder, marker = self.folder / number, self.folder / (number + ".mod")
        _check_path(folder)
        try:
            marker.unlink(missing_ok=True)   # first: without it ARK never takes the rest for a finished copy
            shutil.rmtree(folder)
        except FileNotFoundError:
            pass
        except OSError as error:
            raise PrepareError("Another program is using this mod’s files. Close it, then try again.") from error
        return True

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

    def leftover_bytes(self):
        """What Steam's cache keeps of downloads that were stopped or failed, to carry them on."""
        return self.workshop.cache.size()

    def clear_leftovers(self):
        """Delete it (Settings, the player's own click; never while a download runs)."""
        self.workshop.cache.clear()

    def guard(self):
        if self.ark_open():
            raise PrepareError(ARK_OPEN)

    def install(self, number, cancel, report, progress=None, keep=True):
        """Download mod ``number`` and put it in ARK's Mods folder. Raises PrepareError with words to show.

        ``progress()`` is called about every 2 seconds while Steam downloads. If ARK opens meanwhile, the
        download stops before anything is written into ARK's folder. With ``keep`` the version an update
        replaces is kept in the old-version store (mod_store)."""
        self.guard()

        def activity():
            self.guard()
            return progress() if progress is not None else None   # True: the download grew

        self.workshop.guard = self.guard
        self.workshop.on_activity = activity
        self.workshop.keep_old = keep
        self.tools.mkdir(parents=True, exist_ok=True)
        self.workshop.state.mkdir(parents=True, exist_ok=True)
        installed = None
        try:
            with plain_errors(self.workshop.state):
                self.tidy(cancel)
                try:
                    receipt = self.workshop.acquire(number, cancel, report)
                except PrepareCancelled:
                    raise
                except (PrepareError, OSError) as error:
                    # Steam's download tool updates itself on its first run and stops there: one more try. The
                    # same for a file Windows wouldn't let Connect write (an antivirus looking at it): once more,
                    # with the interrupted swap rolled back first. A dropped connection and a stall were tried
                    # again already, and a full drive doesn't empty itself.
                    if str(error) == ARK_OPEN or getattr(error, "kind", None) in ("network", "steam", "stalled",
                                                                                  "space"):
                        raise
                    log.info("A mod's install is tried once more (code M50): %s", type(error).__name__)
                    check_cancel(cancel)
                    self.tidy(cancel)
                    report(Retry(AGAIN, detail=number, attempt=2, tries=2, kind=getattr(error, "kind", None) or ""))
                    receipt = self.workshop.acquire(number, cancel, report)
            installed = number
            return receipt
        finally:
            self.workshop.on_activity = None
            self.workshop.keep_old = True
            # A cancelled or failed download keeps Steam's cache: the next try continues where it stopped
            # (build26 deleted it, so a Cancel at "99%" threw 3 GB away). So do the mods prefetch() downloaded
            # that are still waiting for their turn, and any other mod's unfinished download: only the part of the
            # mod that is in place now goes.
            self.clean(installed)

    def prefetch(self, numbers, size, cancel, report, progress=None):
        """Download ``numbers`` (``size`` bytes together) in one SteamCMD session, before install() puts each in
        place without running SteamCMD again. Returns the ids that are down; the rest simply download on their
        own in install(). Only a cancel and ARK opening are raised. Call release() when the run of mods ends."""
        self.guard()

        def activity():
            self.guard()
            return progress() if progress is not None else None

        self.workshop.guard = self.guard
        self.workshop.on_activity = activity
        self.tools.mkdir(parents=True, exist_ok=True)
        self.workshop.state.mkdir(parents=True, exist_ok=True)
        try:
            with plain_errors(self.tools):
                self.tidy(cancel)
                here = sum(self.workshop.cache.here(number) for number in numbers)
                _require_space(self.tools, max(0, (size or 0) - here) + 1024**3)   # all of them at once
                return self.workshop.prefetch(numbers, cancel, report)
        except PrepareCancelled:
            raise
        except PrepareError as error:
            if str(error) == ARK_OPEN:
                raise
            log.info("Mods weren't all downloaded in one go; the rest download one by one (code M51): %s", error)
            return tuple(self.workshop.fetched)
        finally:
            self.workshop.on_activity = None

    def restore(self, number, version, cancel, keep=True):
        """Switch mod ``number`` to the old ``version`` kept on this PC (mod_store): no download. Raises
        PrepareError with words to show; nothing moves while ARK is open."""
        self.guard()
        self.workshop.guard = self.guard
        self.workshop.state.mkdir(parents=True, exist_ok=True)
        try:
            with plain_errors(self.workshop.state):
                self.tidy(cancel)
                return restore(self.workshop, self.workshop.store, number, version, cancel, self.guard, keep)
        finally:
            self.clean()

    def tidy(self, cancel=None):
        """Finish what a crash or a stop left: an interrupted swap is rolled back, then the old versions it
        carried go back to the store, and half-unpacked files go. Between jobs only (the job thread)."""
        self.workshop.recover(cancel)
        self.workshop.store.recover(self.workshop)
        self.workshop.sweep()

    def wake(self):
        """Connect just started: undo a swap it was closed in the middle of, unless ARK is open or a program holds
        the files (then the next download does it). ARK finds the old version whole again. Raises nothing."""
        try:
            if os.path.lexists(self.workshop.intent) and not self.ark_open():
                self.tidy()
                log.info("An install that was interrupted is tidied up (code M87)")
        except (OSError, ValueError, KeyError, TypeError, PrepareError):
            log.warning("An interrupted install couldn't be tidied up yet (code M87)", exc_info=True)

    def clean(self, number=None):
        """Remove finished install jobs, and mod ``number``'s download (it lives in ARK's Mods folder now). What
        Steam's cache keeps of other mods stays: their download carries on from there."""
        if number is not None:
            self.workshop.cache.remove(number)
        try:
            self.workshop.store.recover(self.workshop)   # a kept version in a job folder goes back first
        except (OSError, ValueError, PrepareError):
            pass
        try:
            for path in self.workshop.state.glob("mod-txn-*"):
                if path.is_dir() and not self.workshop.intent.exists():
                    shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


SERVER_RUNNING = "Save and stop the world first. Connect can’t change the server’s mods while it runs."


class ServerMods(_Downloads):
    """The same, for the ARK server files of a world this PC hosts (Connect's hosting folder).

    Mods land in the server's Mods folder exactly as Start would put them there, so the first Start only
    checks them instead of downloading. They aren't switched on: the world's settings still decide which
    mods run, and only when it starts. Blocking: call from a worker thread.

    A mod the player's own Steam has on this PC, complete and in Steam's newest version, is copied from there."""

    keeps_downloads = True    # the next update downloads only what changed

    def __init__(self, install, server_running=None):
        self.root = Path(install)
        # Mods part E hook: an update here keeps the replaced version for a roll back, like a start's (host_updates)
        from .host_updates import HostWorkshop
        self.workshop = HostWorkshop(self.root, self.root / "studio")
        self.tools = self.root    # Steam's download tool and its cache live in the hosting folder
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

    def present(self, number):
        return all(os.path.lexists(path) for path in self.workshop._targets(number))

    def states(self, numbers, details):
        """[ModState] of a world's server mods. A missing one with BY_STEAM as its source is copied from the player's
        own Steam instead of being downloaded."""
        copies = self.copies()
        result = []
        for number in mod_ids(numbers):
            info = details.get(number) or ModInfo(number, BUILT_IN.get(number, ""))
            receipt = None if number in BUILT_IN else self.receipt(number)
            present = number in BUILT_IN or (receipt is not None and number != self.workshop.unfinished()
                                             and self.present(number))
            if not present:
                state = MISSING
            elif receipt is not None and info.version and receipt.get("version") != info.version:
                state = UPDATE
            else:
                state = READY
            copied = not present and info.version is not None and copies.get(number) == info.version
            result.append(ModState(number, info.title, info.size, state,
                                   BY_CONNECT if present else BY_STEAM if copied else None))
        return result

    def downloaded_bytes(self):
        return folder_size(self.workshop.downloads)

    def guard(self):
        if self.server_running():
            raise PrepareError(SERVER_RUNNING)

    @contextmanager
    def _work(self, cancel, progress, report=None):
        """One step on the server's Mods folder: never while the server runs, under the folder's lock, and out of the
        way of a start (which sets ``cancel``). Another step that has the folder (a check of the server files) is
        waited for, however long that takes, and said (``report``); Cancel ends the wait."""
        from .server_preparation import Progress, install_lock, lock_policy, start_waiting

        waited = []

        def go_on():
            if cancel is not None:
                check_cancel(cancel)
            if start_waiting(self.root):
                raise PrepareCancelled   # a start needs the server folder now: it downloads these mods itself

        def waiting(words):
            waited.append(words)
            if callable(report):
                report(Progress(words))

        self.guard()
        go_on()

        def activity():
            self.guard()
            return progress() if progress is not None else None   # True: the download grew

        self.workshop.on_activity = activity
        yields = cancel if hasattr(cancel, "set") else None
        try:
            with (lock_policy("the server mod download", wait=True, cancel=go_on, report=waiting,
                              timeout=float("inf"), yields=yields),
                  install_lock(self.root), plain_errors(self.workshop.state)):
                if waited:   # the world may have started meanwhile
                    self.guard()
                    waiting("")
                self.workshop.state.mkdir(exist_ok=True)
                yield
        finally:
            self.workshop.on_activity = None

    def install(self, number, cancel, report, progress=None):
        with self._work(cancel, progress, report):
            try:
                return self.workshop.acquire(number, cancel, report)
            except PrepareCancelled:
                raise
            except PrepareError as error:
                if str(error) == SERVER_RUNNING or getattr(error, "kind", None) in (
                        "network", "steam", "stalled", "space"):
                    raise
                report(Retry(AGAIN, detail=number, attempt=2, tries=2, kind=getattr(error, "kind", None) or ""))
                return self.workshop.acquire(number, cancel, report)

    def prefetch(self, numbers, size, cancel, report, progress=None):
        """ClientMods.prefetch for the server: ``numbers`` in one session of Steam's tool, under the folder's lock."""
        try:
            with self._work(cancel, progress, report):
                here = sum(self.workshop.cache.here(number) for number in numbers)
                _require_space(self.root, max(0, (size or 0) - here) + 1024**3)   # all of them at once
                return self.workshop.prefetch(numbers, cancel, report)
        except PrepareCancelled:
            raise
        except PrepareError as error:
            if str(error) == SERVER_RUNNING:
                raise
            log.info("The server's mods weren't all downloaded in one go; the rest one by one (code M51): %s", error)
            return tuple(self.workshop.fetched)
