"""Prepare only the public ARK SE dedicated build in a Sharever-owned folder."""

import codecs
import ctypes
import hashlib
import json
import os
import re
import logging
import shutil
import stat
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .ark_dependencies import ensure_dependencies
from .game_discovery import APPS, ASE_SERVER, MANAGED_MARK, MANAGED_MARKER, managed_marker_matches, manifest_branch, pe_machine, read_manifest
from .ini_safety import whole_lines
from .preparation_io import PrepareError, check_cancel, download, extract_bootstrap, require_publisher, run_tool
from .steam_vdf import parse_vdf

BRANCH = "public"
PUBLIC_DEPOT = "376031"
log = logging.getLogger("sharever_connect.server_preparation")
GIB = 1024**3
# ARK SE's server: about 21 GiB installed, about 9 GiB downloaded (Steam build 2026-12, measured), and room
# for saves and updates. 40 GiB refused drives that fit it (0.4.9 laptop).
SERVER_GIB, DOWNLOAD_GIB, ROOM_GIB = 22, 10, 4
MIN_FREE = (SERVER_GIB + DOWNLOAD_GIB + ROOM_GIB) * GIB
CHECK_FREE = 8 * GIB   # server files that are here already: room for Steam's check and small updates
BOOTSTRAP_URL = "https://steamcdn-a.akamaihd.net/client/installer/steamcmd.zip"
VALVE = {"Valve", "Valve Corp.", "Valve Corporation"}
RECEIPT = "verified-build.json"
# One run for SteamCMD's own self-update, one for the real request.
SELF_UPDATE_ATTEMPTS = 2
_DOWNLOAD_PROGRESS = re.compile(r"(download|preallocat|verif|validat|staging).*?\(([0-9]+)\s*/\s*([0-9]+)\)", re.I)


@dataclass(frozen=True)
class Progress:
    stage: str
    done: int | None = None
    total: int | None = None
    detail: str = ""


@dataclass(frozen=True)
class Retry(Progress):
    """A real new try is coming: number ``attempt`` of at most ``tries``, because of ``kind``."""

    attempt: int = 2
    tries: int = 2
    kind: str = ""


@dataclass(frozen=True)
class SteamBuild:
    build: str
    depot_manifest: str
    installed_bytes: int
    download_bytes: int


@dataclass(frozen=True)
class Prepared:
    root: Path
    executable: Path
    build: SteamBuild
    executable_sha256: str
    imports: tuple[str, ...]


def windows_supported():
    if os.name != "nt" or sys.getwindowsversion().build < 22000 or sys.maxsize <= 2**32:
        return False
    process, native = ctypes.c_ushort(), ctypes.c_ushort()
    kernel = ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    return bool(kernel.IsWow64Process2(ctypes.c_void_p(kernel.GetCurrentProcess()),
                                       ctypes.byref(process), ctypes.byref(native))
                and native.value == 0x8664 and process.value == 0)


def _plain(info):
    return (not stat.S_ISLNK(info.st_mode)
            and not getattr(info, "st_file_attributes", 0) & 0x400
            and (not stat.S_ISREG(info.st_mode) or info.st_nlink == 1))


def _check_path(path):
    for ancestor in (*reversed(path.parents), path):
        if os.path.lexists(ancestor) and not _plain(ancestor.lstat()):
            raise PrepareError("Choose a normal folder on this PC, not a shortcut or a network folder.")


def _check_tree(root, cancel):
    def unreadable(error):
        raise PrepareError("Connect couldn’t check the server files in this folder. Try again or choose another "
                           "one.") from error

    for path, folders, files in os.walk(root, followlinks=False, onerror=unreadable):
        check_cancel(cancel)
        for name in (*folders, *files):
            if not _plain((Path(path) / name).lstat()):
                raise PrepareError("The server folder contains a shortcut to another place. Choose a new empty "
                                   "folder.")


def _drive(path):
    anchor = Path(path).anchor
    return anchor.rstrip("\\/") or str(path)


def _gb(size):
    return f"{size / GIB:.1f}" if size < 10 * GIB else f"{size / GIB:.0f}"


def need_text(needed, server=None, download=None):
    """"about 36 GB (server 22 GB + download 10 GB + 4 GB room for saves and updates)"."""
    server = SERVER_GIB * GIB if server is None else server
    download = max(0, (DOWNLOAD_GIB * GIB if download is None else download))
    room = max(0, needed - server - download)
    whole = lambda size: f"{max(1, round(size / GIB))}"   # noqa: E731  an estimate: whole GB
    parts = [f"{name} {whole(size)} GB" for name, size in (("server", server), ("download", download)) if size]
    return f"about {whole(needed)} GB ({' + '.join((*parts, f'{whole(room)} GB'))} room for saves and updates)"


def space_text(path, needed, free, server=None, download=None):
    """Why a drive was refused, with the numbers (0.4.8/0.4.9 laptop: it only said it wasn't good)."""
    return (f"Not enough free space on {_drive(path)}. The ARK server needs {need_text(needed, server, download)}, "
            f"and {_gb(free)} GB is free. Free up space, or choose another drive under Get this PC ready on Worlds. "
            "(code P01)")


def _require_space(path, minimum, server=None, download=None):
    free = shutil.disk_usage(path).free
    if free < minimum:
        log.warning("Not enough free space on %s: needs %s GB, %s GB free (code P01)", _drive(path), _gb(minimum),
                    _gb(free))
        raise PrepareError(space_text(path, minimum, free, server, download))


# SteamCMD's own words and app states, as plain reasons (0.4.8: "Steam couldn’t install the ARK server
# (code 8)" told the player nothing). The state codes are the ones SteamCMD prints as "state is 0x…".
_STEAM_REASONS = (
    ("space", re.compile(r"disk space|not enough space|disk full|0x202\b", re.I)),
    ("locked", re.compile(r"disk write failure|access (?:is )?denied|file (?:is )?locked|"
                          r"failed to write|\bin use\b", re.I)),
    ("steam", re.compile(r"service unavailable|steam servers|no subscription|license|rate limit|"
                         r"invalid platform|missing configuration", re.I)),
    ("network", re.compile(r"no connection|timed? ?out|timeout|connection|network|0x402\b|0x602\b|"
                           r"download failed|failed to download|content servers", re.I)),
)
STEAM_REASON_TEXT = {
    "space": "There isn’t enough free space on the drive.",
    "locked": ("Another program, often an antivirus or an open ARK server, is using the files. Close it, then try "
               "again."),
    "steam": "Steam isn’t accepting the download right now. Try again in a few minutes.",
    "network": "The download from Steam stopped. Check your connection, then try again.",
}


STEAM_RETRIES = (15, 30, 60, 120)   # seconds before each new try after Steam's connection dropped
RETRY_TEXT = "The connection to Steam dropped. Trying again…"
STALL_TEXT = "The download got stuck. Starting it again where it stopped."


STALL_TRIES = 3   # a tool that stands still is started this often in all: each stall already took minutes


def with_retries(attempt, cancel, report, *, waits=STEAM_RETRIES, sleep=time.sleep):
    """Run ``attempt()``; when it fails because Steam's connection dropped (PrepareError.kind "network"
    or "steam"), wait and run it again. SteamCMD continues a download where it stopped, so a retry
    doesn't start over. The same for a tool that stood still and was stopped ("stalled"), STALL_TRIES times in
    all. Other failures, and the last one, are raised as they are."""
    tries = len(waits) + 1
    stalls = 0
    for number in range(1, tries + 1):
        try:
            return attempt()
        except PrepareError as error:
            stalled = getattr(error, "kind", None) == "stalled"
            stalls += stalled
            last = min(tries, number + STALL_TRIES - stalls) if stalled else tries
            if getattr(error, "kind", None) not in ("network", "steam", "stalled") or number >= last:
                raise
            wait = waits[number - 1]
            log.warning("Steam download try %d failed (%s); trying again in %d s", number, error.kind, wait)
            words = STALL_TEXT if stalled else RETRY_TEXT
            for left in range(wait, 0, -1):
                check_cancel(cancel)
                report(Retry(words, detail=f"Try {number + 1} of {last} in {left} s", attempt=number + 1, tries=last,
                             kind=error.kind))
                sleep(1)
            check_cancel(cancel)


def steam_reason(lines, path=None, needed=None):
    """("space" | "locked" | "steam" | "network" | None, plain text) for a SteamCMD run that failed.

    Low free space on the drive counts as the reason whatever Steam printed, with the numbers."""
    if path is not None and needed:
        try:
            free = shutil.disk_usage(path).free
        except OSError:
            free = None
        if free is not None and free < needed:
            return "space", space_text(path, needed, free)
    text = "\n".join(line for line in lines if line)
    for kind, pattern in _STEAM_REASONS:
        if pattern.search(text):
            if kind == "space" and path is not None:
                try:
                    return kind, space_text(path, needed or 0, shutil.disk_usage(path).free)
                except OSError:
                    pass
            return kind, STEAM_REASON_TEXT[kind]
    return None, ""


def check_place(root, protected):
    """``root`` as Connect's server folder: on a drive inside this PC that Windows formats itself, outside Steam and
    the games. Nothing is made there. Returns its real path."""
    if not root.is_absolute() or str(root).startswith("\\\\") or root == root.parent:
        raise PrepareError("Choose an empty folder on a drive inside this PC.")
    if os.name == "nt":
        if ctypes.windll.kernel32.GetDriveTypeW(root.anchor) != 3:
            raise PrepareError("Choose a drive inside this PC, not a USB or network drive.")
        filesystem = ctypes.create_unicode_buffer(32)
        if (not ctypes.windll.kernel32.GetVolumeInformationW(root.anchor, None, 0, None, None, None,
                                                            filesystem, len(filesystem))
                or filesystem.value not in ("NTFS", "ReFS")):
            raise PrepareError("Choose a drive formatted as NTFS. Most Windows drives are.")
    _check_path(root)
    root = root.resolve()
    if any(root.is_relative_to(path.resolve()) for path in protected):
        raise PrepareError("Choose a folder that isn’t inside a Steam library, a game folder or a save folder.")
    if not root.parent.is_dir():
        raise PrepareError("That location doesn’t exist. Choose another one.")
    return root


def open_managed_root(root, protected):
    root = check_place(root, protected)
    root.mkdir(exist_ok=True)
    marker = root / MANAGED_MARKER
    _check_path(marker)
    if not managed_marker_matches(root):
        if any(root.iterdir()):
            raise PrepareError("Another program’s files are in that folder. Choose an empty one.")
        with marker.open("x", encoding="utf-8") as file:
            json.dump(MANAGED_MARK, file)
            file.flush()
            os.fsync(file.fileno())
    return root


BUSY = "This server folder is already being prepared."
LOCK_WAIT = 10 * 60   # seconds a start waits for the server folder before it says what holds it


@dataclass
class LockPolicy:
    """How ``install_lock`` behaves on this thread (lock_policy). ``what`` names the step for whoever waits;
    ``yields`` (an Event) is set when a start waits for the folder, so a background job can stop. ``start``: this
    step is (part of) a world's start; or a callable that says whether one waits behind it."""

    what: str = "another step"
    wait: bool = False
    cancel: object = None
    report: object = None
    timeout: float = LOCK_WAIT
    yields: object = None
    start: object = False

    def for_start(self):
        return bool(self.start() if callable(self.start) else self.start)


_POLICY = threading.local()
_HOLDERS = {}          # folder key -> LockPolicy of the step holding it (in this process)
_WAITING = {}          # folder key -> number of starts waiting for it
_HOLDERS_LOCK = threading.Lock()


def _key(root):
    return os.path.normcase(os.path.abspath(str(root)))


def current_policy():
    return getattr(_POLICY, "policy", None)


@contextmanager
def lock_policy(what, *, wait=False, cancel=None, report=None, timeout=LOCK_WAIT, yields=None, start=None):
    """Within this block, ``install_lock`` on this thread names the step (``what``) and, with ``wait``, waits
    for a busy server folder instead of refusing: it says what it waits for (``report``), checks ``cancel`` and
    gives up after ``timeout`` seconds with that holder's name. Only a world's ``start`` asks a background holder
    to step aside (it gets the mods itself); every other step lets a mod download go on to its end. A step within
    another one ends (``cancel``) and counts as a ``start`` like that one, unless it says so itself."""
    previous = current_policy()
    if previous is not None:
        cancel = previous.cancel if cancel is None else cancel
        start = previous.start if start is None else start
    _POLICY.policy = LockPolicy(what, wait, cancel, report, timeout, yields, start)
    try:
        yield _POLICY.policy
    finally:
        _POLICY.policy = previous


def start_waiting(root):
    """True while a start waits for this server folder or works in it: background downloads leave it alone then."""
    with _HOLDERS_LOCK:
        holder = _HOLDERS.get(_key(root))
        return _WAITING.get(_key(root), 0) > 0 or holder is not None and holder.for_start()


@contextmanager
def install_lock(root):
    import msvcrt

    path = root / ".prepare.lock"
    _check_path(path)
    policy = current_policy()
    key = _key(root)
    with path.open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        started = time.monotonic()
        counted = False
        try:
            while True:
                lock.seek(0)
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if policy is None or not policy.wait:
                        raise PrepareError(BUSY) from error
                    start = policy.for_start()
                    with _HOLDERS_LOCK:
                        if start and not counted:
                            _WAITING[key] = _WAITING.get(key, 0) + 1
                            counted = True
                        holder = _HOLDERS.get(key)
                    what = holder.what if holder is not None else "another step"
                    if start and holder is not None and holder.yields is not None:
                        holder.yields.set()   # a background job steps aside for the start
                    if callable(policy.report):
                        policy.report(f"Waiting for {what} to finish…")
                    if callable(policy.cancel):
                        policy.cancel()
                    if time.monotonic() - started > policy.timeout:
                        raise PrepareError(f"Connect waited for {what}, but it’s still running. Try again once it "
                                           "has finished.") from error
                    time.sleep(0.25)
        finally:
            if counted:
                with _HOLDERS_LOCK:
                    _WAITING[key] = max(0, _WAITING.get(key, 1) - 1)
        with _HOLDERS_LOCK:
            previous = _HOLDERS.get(key)
            _HOLDERS[key] = policy or LockPolicy()
        try:
            yield
        finally:
            with _HOLDERS_LOCK:
                if previous is None:
                    _HOLDERS.pop(key, None)
                else:
                    _HOLDERS[key] = previous
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


@contextmanager
def steam_tool_path(root):
    if str(root).isascii() and len(str(root)) <= 112:
        yield root
        return
    kernel = ctypes.windll.kernel32
    target = "\\??\\" + str(root)
    for letter in "ZYXWVUTSRQPONMLKJIHGFE":
        device = f"{letter}:"
        buf = ctypes.create_unicode_buffer(32768)
        if kernel.GetLogicalDrives() & (1 << (ord(letter) - ord("A"))) or kernel.QueryDosDeviceW(device, buf, len(buf)):
            continue
        # A local DOS device alias avoids SteamCMD's ANSI bootstrapper path limit.
        if not kernel.DefineDosDeviceW(1 | 8, device, target):
            continue
        try:
            if not kernel.QueryDosDeviceW(device, buf, len(buf)) or buf.value != target:
                continue
            yield Path(device + "\\")
            return
        finally:
            kernel.DefineDosDeviceW(1 | 2 | 4 | 8, device, target)
    raise PrepareError("Steam can’t use this folder. Choose a shorter path with only English letters and numbers.")


def _number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,20}", value):
        raise ValueError
    return int(value)


def public_build(output):
    try:
        match = re.search(r'^"376030"\s*\{.*?^\}', output, re.MULTILINE | re.DOTALL)
        if not match:
            raise ValueError
        depots = parse_vdf(match.group())[ASE_SERVER]["depots"]
        build = depots["branches"][BRANCH]["buildid"]
        manifest = depots[PUBLIC_DEPOT]["manifests"][BRANCH]
        if not _number(build) or not _number(manifest["gid"]):
            raise ValueError
        size = _number(manifest["size"])
        transfer = _number(manifest["download"])
        if not 0 < size < 2 * 1024 * GIB or not 0 < transfer < 2 * 1024 * GIB:
            raise ValueError
        return SteamBuild(build, manifest["gid"], size, transfer)
    except (KeyError, TypeError, ValueError) as error:
        raise PrepareError("Steam didn’t send the ARK server details Connect needs. Try again in a few "
                           "minutes.") from error


def _bootstrap(root, cancel, report):
    tools = root / "steamcmd"
    tools.mkdir(exist_ok=True)
    executable = tools / "steamcmd.exe"
    if not executable.exists():
        report(Progress("Downloading Steam’s download tool (SteamCMD)"))
        with TemporaryDirectory(prefix="bootstrap-", dir=tools) as folder:
            package = Path(folder) / "steamcmd.zip"
            temporary = Path(folder) / "steamcmd.exe"
            download(BOOTSTRAP_URL, package, hosts={"steamcdn-a.akamaihd.net"}, limit=8 * 1024**2,
                     cancel=cancel,
                     progress=lambda count, total: report(Progress("Downloading Steam’s download tool "
                                                                   "(SteamCMD)", count, total)))
            extract_bootstrap(package, temporary)
            # Valve updates steamcmd.zip without notice, so trust is the Authenticode
            # signature of the extracted executable, not a pinned archive hash.
            require_publisher(temporary, VALVE)
            temporary.replace(executable)
    if pe_machine(executable) not in (0x14C, 0x8664):
        raise PrepareError("Steam’s download tool is damaged. Try again and pick a new folder with Change…")
    require_publisher(executable, VALVE)


def _common_arguments(server):
    return ["+@ShutdownOnFailedCommand", "1", "+@NoPromptForPassword", "1",
            "+force_install_dir", str(server), "+login", "anonymous"]


def _query_build(tool, server, cancel):
    output = []

    def collect(line):
        if len(output) < 4000:
            output.append(line)

    arguments = [*_common_arguments(server), "+app_info_update", "1", "+app_info_print", ASE_SERVER, "+quit"]
    for attempt in range(SELF_UPDATE_ATTEMPTS):
        output.clear()
        code = run_tool(tool, arguments, cancel, collect, timeout=300, silent_timeout=180)
        if not code:
            break
        # A fresh (or newly outdated) SteamCMD updates itself on its first run
        # and then exits with a non-zero code (7) without running the commands.
        # The updated tool is re-verified before the retry.
        require_publisher(tool, VALVE)
    else:
        raise PrepareError(f"Steam couldn’t check for a newer ARK server (code {code}). Check your internet "
                           "connection and try again.")
    return public_build("\n".join(output))


def _installed_matches(state, build):
    if not state or state.get("stateflags") != "4" or state.get("buildid") != build.build:
        return False
    depots = state.get("installeddepots")
    depot = depots.get(PUBLIC_DEPOT) if isinstance(depots, dict) else None
    return (isinstance(depot, dict) and depot.get("manifest") == build.depot_manifest
            and manifest_branch(state) == BRANCH)


def verified_executable(server, build):
    state = read_manifest(server / "steamapps", ASE_SERVER)
    executable = server / APPS[ASE_SERVER][1]
    _check_path(executable)
    if not _installed_matches(state, build):
        raise PrepareError("The downloaded files aren’t Steam’s latest version. Try again.")
    if pe_machine(executable) != 0x8664:
        raise PrepareError("Steam didn’t install a working ARK server program. Try again.")
    return executable


def _download_server(tool, server, cancel, report, needed=None):
    last_progress = 0.0
    last_manifest_check = 0.0
    previous_manifest = None
    steam_error = None
    said = []   # SteamCMD's error and state lines, for a plain reason when it fails
    # Files from an earlier try (a download that stopped near the end): Steam checks them first and then
    # fetches only what's missing. Say so instead of a download that seems to start over (0.4.8).
    resumed = has_partial_download(server)
    fetching = "Downloading the rest of the ARK server" if resumed else "Downloading the ARK server"
    if resumed:
        report(Progress(CHECKING_EXISTING))

    def changed(line):
        nonlocal last_progress, steam_error
        if line.startswith("ERROR!") or "state is 0x" in line or "Error!" in line or "failure" in line.lower():
            said.append(line[:200])
            del said[:-20]
        if line.startswith("ERROR!"):
            error = re.search(r"\(([^()]{1,80})\)\s*$", line)
            steam_error = error[1] if error else "Steam rejected the request"
        if match := _DOWNLOAD_PROGRESS.search(line):
            stage = {"download": fetching, "preallocat": "Reserving storage",
                     "staging": "Installing the server files"}.get(
                match[1].lower(), CHECKING_EXISTING if resumed else "Validating server files")
            now = time.monotonic()
            if now - last_progress >= 0.25:
                last_progress = now
                report(Progress(stage, int(match[2]), int(match[3])))

    def activity():
        nonlocal last_manifest_check, previous_manifest, last_progress
        now = time.monotonic()
        if now - last_manifest_check < 2:
            return False
        last_manifest_check = now
        current = manifest_progress(read_manifest(server / "steamapps", ASE_SERVER))
        if current is not None and resumed and current.stage == "Downloading the ARK server":
            current = Progress(fetching, current.done, current.total)
        if current is None or current == previous_manifest:
            return False
        previous_manifest = current
        if now - last_progress >= 2:
            report(current)
            last_progress = now
        return True

    # The catalog's public branch is Steam's default. Explicit -beta public
    # returned Missing configuration on Windows; no beta argument is sent.
    code = run_tool(tool, [*_common_arguments(server), "+app_update", ASE_SERVER, "validate", "+quit"],
                    cancel, changed, activity=activity)
    if code or steam_error:
        detail = f" ({steam_error}, code {code})" if steam_error else f" (code {code})"
        kind, reason = steam_reason(said, server, needed)
        if kind is not None:
            log.warning("ARK server download failed: %s%s", kind, detail)
            error = PrepareError(f"Steam couldn’t install the ARK server. {reason} (Steam said{detail}.)")
        else:
            error = PrepareError(f"Steam couldn’t install the ARK server{detail}. Check free space and your internet "
                                 "connection, then try again.")
            kind = "network" if code and not said else None   # SteamCMD ended without a word: a dropped link
        error.kind = kind
        raise error


CHECKING_EXISTING = "Checking files already downloaded"


def has_partial_download(server):
    """True when an earlier try left ARK server files here for Steam to check and continue."""
    steamapps = Path(server) / "steamapps"
    try:
        return ((steamapps / "downloading" / ASE_SERVER).is_dir()
                or (steamapps / f"appmanifest_{ASE_SERVER}.acf").is_file()
                or (Path(server) / "ShooterGame").is_dir())
    except OSError:
        return False


def installed_here(root):
    """True when this folder already holds a whole ARK server, also one whose last check didn't finish: the next
    check needs room for what changed only, not for all of it again."""
    server = Path(root) / "server"
    try:
        return ((server / APPS[ASE_SERVER][1]).is_file()
                and (server / "steamapps" / f"appmanifest_{ASE_SERVER}.acf").is_file())
    except OSError:
        return False


def manifest_progress(state):
    if not state or state.get("stateflags") == "4":
        return None
    try:
        downloaded = _number(state.get("bytesdownloaded"))
        download_size = _number(state.get("bytestodownload"))
        staged = _number(state.get("bytesstaged"))
        stage_size = _number(state.get("bytestostage"))
    except ValueError:
        return None
    if download_size and downloaded < download_size:
        return Progress("Downloading the ARK server", downloaded, download_size)
    if stage_size and staged <= stage_size:
        return Progress("Installing the server files", staged, stage_size)
    return None


def _save_receipt(prepared):
    pending_path = None
    try:
        with NamedTemporaryFile(dir=prepared.root, delete=False, mode="w", encoding="utf-8") as pending:
            pending_path = Path(pending.name)
            json.dump({"version": 1, "appId": ASE_SERVER, "branch": BRANCH, "buildId": prepared.build.build,
                       "depotManifest": prepared.build.depot_manifest, "executableSha256": prepared.executable_sha256,
                       "directImports": prepared.imports}, pending)
            pending.flush()
            os.fsync(pending.fileno())
        pending_path.replace(prepared.root / RECEIPT)
    finally:
        if pending_path is not None:
            pending_path.unlink(missing_ok=True)


def _apply_steam_family_sharing(server, enabled):
    if enabled is None:   # a check of files that are here already: nobody's settings change
        return
    edit_server_settings(server, {"AllowSharedConnections": "True" if enabled else None})


def edit_server_settings(server, values, *, settings_version=None):
    """Atomically edit a fixed set of Sharever-owned server settings."""
    settings = server / "ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini"
    _check_path(settings)
    sections = {"ServerSettings": values}
    if settings_version is not None:
        sections["/Script/ShooterGame.ShooterGameUserSettings"] = {"Version": str(settings_version)}
    if not settings.exists() and all(value is None for changes in sections.values() for value in changes.values()):
        return
    try:
        with settings.open("rb") as source:
            original = source.read(1024 * 1024 + 1)
    except FileNotFoundError:
        original = b""
    if len(original) > 1024 * 1024:
        raise PrepareError("ARK’s settings file is too large for Connect to change safely.")
    bom = next((value for value in (codecs.BOM_UTF8, codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
                if original.startswith(value)), b"")
    encoding = {codecs.BOM_UTF16_LE: "utf-16-le", codecs.BOM_UTF16_BE: "utf-16-be"}.get(bom, "utf-8")
    content = original[len(bom):].decode(encoding, errors="surrogateescape")
    newline = "\r\n" if "\r\n" in content or not content else "\n"
    names = {section.casefold(): {key.casefold() for key in changes} for section, changes in sections.items()}
    options = {section.casefold(): [f"{key}={value}{newline}" for key, value in changes.items() if value is not None]
               for section, changes in sections.items()}
    active_section = ""
    found_sections = set()
    output = []
    for line in whole_lines(content):
        if section := re.fullmatch(r"\s*\[([^\]]+)\]\s*(?:[;#].*)?", line.rstrip("\r\n")):
            active_section = section[1].casefold()
            output.append(line)
            if active_section in options and active_section not in found_sections:
                found_sections.add(active_section)
                if options[active_section]:
                    if not line.endswith(("\r", "\n")):
                        output.append(newline)
                    output.extend(options[active_section])
        elif not (active_section in names and "=" in line
                  and line.split("=", 1)[0].strip().casefold() in names[active_section]):
            output.append(line)
    for section in sections:
        if section.casefold() not in found_sections and options[section.casefold()]:
            if output and not output[-1].endswith(("\r", "\n")):
                output.append(newline)
            output.append(f"[{section}]{newline}")
            output.extend(options[section.casefold()])
    updated = bom + "".join(output).encode(encoding, errors="surrogateescape")
    if updated == original:
        return
    settings.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with NamedTemporaryFile(dir=settings.parent, delete=False) as pending:
            temporary_path = Path(pending.name)
            pending.write(updated)
            pending.flush()
            os.fsync(pending.fileno())
        temporary_path.replace(settings)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def seed_source(inventory):
    """An ARK SE dedicated server already on this PC (public branch, outside Connect's folder) whose files a
    first preparation copies instead of downloading them all again, or None."""
    for item in getattr(inventory, "installations", ()):
        if (item.kind == "existing server" and item.app_id == ASE_SERVER and item.branch == BRANCH
                and (item.root / "steamapps" / f"appmanifest_{ASE_SERVER}.acf").is_file()):
            return item.root
    return None


def _copy_seed(seed, server, cancel, report):
    """Copy an existing server install into an empty managed server folder (read only on ``seed``). SteamCMD
    then checks every file and downloads only what differs (code P10)."""
    files = []
    for folder, folders, names in os.walk(seed, followlinks=False):
        folders[:] = [name for name in folders if _plain((Path(folder) / name).lstat())]
        for name in names:
            path = Path(folder) / name
            info = path.lstat()
            if _plain(info):
                files.append((path, info.st_size))
    total = sum(size for _, size in files)
    log.info("Copying the server files from an install already on this PC: %d files, %s GB (code P10)", len(files),
             _gb(total))
    done = 0
    try:
        for path, size in files:
            check_cancel(cancel)
            target = server / path.relative_to(seed)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            done += size
            report(Progress("Copying the server files already on this PC", done, total, detail=str(seed)))
    except BaseException:
        # Never a half copy: the managed folder was empty before, so it is emptied again (the source is
        # only ever read). The next try starts over, or downloads.
        log.warning("Copying the server files stopped; the partial copy was removed (code P11)")
        for entry in list(server.iterdir()):
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
        raise
    return total


def prepare_server(root, *, protected=(), allow_steam_family_sharing=False, cancel, report, seed=None):
    """Download, or check and update, the ARK server files in ``root``. ``allow_steam_family_sharing`` None leaves
    ARK's own settings file alone (Check server files). The receipt that lets worlds start goes just before Steam
    may change a file and comes back once everything is verified."""
    if not windows_supported():
        raise PrepareError("Hosting needs Windows 10 or 11, 64-bit.")
    check_cancel(cancel)
    report(Progress("Checking storage"))
    try:
        root = open_managed_root(root, protected)
        with install_lock(root):
            from .ark_process import uses_executable

            if uses_executable(root / "server" / APPS[ASE_SERVER][1]):
                raise PrepareError("Stop the server before preparing its files.")
            return _prepare(root, allow_steam_family_sharing, cancel, report, seed)
    except OSError as error:
        raise PrepareError(("Connect couldn’t use this folder or finish the download. Check free space, then try "
                            "again.")) from error


def _prepare(root, allow_steam_family_sharing, cancel, report, seed=None):
    report(Progress("Checking the server folder"))
    _check_tree(root, cancel)
    server = root / "server"
    server.mkdir(exist_ok=True)
    prior = read_manifest(server / "steamapps", ASE_SERVER)
    if prior and manifest_branch(prior) != BRANCH:
        raise PrepareError("This folder has a different (beta) version of the ARK server. Choose a new empty "
                           "folder.")
    if not prior and seed is not None and Path(seed).is_dir() and not any(server.iterdir()):
        size = sum(entry.stat().st_size for entry in Path(seed).rglob("*") if entry.is_file())
        _require_space(root, size + ROOM_GIB * GIB, server=size, download=0)
        _copy_seed(Path(seed), server, cancel, report)
        prior = read_manifest(server / "steamapps", ASE_SERVER)
    _require_space(root, 2 * GIB if prior else MIN_FREE)
    _bootstrap(root, cancel, report)
    with steam_tool_path(root) as tool_root:
        tool = tool_root / "steamcmd" / "steamcmd.exe"
        report(Progress("Checking the latest ARK server version on Steam"))
        build = _query_build(tool, tool_root / "server", cancel)
        # A current installation only needs validation headroom; partial copies
        # remain in place and SteamCMD reuses them on the next attempt.
        current = _installed_matches(prior, build)
        required = CHECK_FREE if current else (
            max(MIN_FREE, build.installed_bytes + build.download_bytes + ROOM_GIB * GIB) if not prior else
            build.download_bytes + ROOM_GIB * GIB)   # a copied or partial install: at most the download
        _require_space(root, required, server=0 if current or prior else build.installed_bytes,
                       download=build.download_bytes if not current else 0)
        report(Progress("Preparing the ARK server", detail=f"Steam build {build.build} · public"))
        # Not a moment sooner: a check that stops before this (offline, no room) changed nothing, and this PC can
        # go on hosting with the files it had.
        check_cancel(cancel)
        (root / RECEIPT).unlink(missing_ok=True)
        with_retries(lambda: _download_server(tool, tool_root / "server", cancel, report, needed=required),
                     cancel, report)
        report(Progress("Checking the downloaded files", detail=f"Steam build {build.build} · public"))
        executable = verified_executable(server, build)
    # UAC can use a separate logon token and cannot rely on SteamCMD's drive alias.
    imports = ensure_dependencies(executable, root / "steamcmd", cancel,
                                  lambda stage: report(Progress(stage)),
                                  lambda count, total: report(Progress("Downloading Windows components the server "
                                                                       "needs", count, total)))
    check_cancel(cancel)
    with executable.open("rb") as image:
        checksum = hashlib.file_digest(image, "sha256").hexdigest()
    prepared = Prepared(root, executable, build, checksum, imports)
    check_cancel(cancel)
    _apply_steam_family_sharing(server, allow_steam_family_sharing)
    _save_receipt(prepared)
    report(Progress("Server files verified", detail=f"Steam build {build.build} · public"))
    return prepared
