"""Prepare only the public ARK SE dedicated build in a Sharever-owned folder."""

import codecs
import ctypes
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory

from .ark_dependencies import ensure_dependencies
from .game_discovery import APPS, ASE_SERVER, MANAGED_MARK, MANAGED_MARKER, managed_marker_matches, manifest_branch, pe_machine, read_manifest
from .preparation_io import PrepareError, check_cancel, download, extract_bootstrap, require_publisher, run_tool
from .steam_vdf import parse_vdf

BRANCH = "public"
PUBLIC_DEPOT = "376031"
GIB = 1024**3
MIN_FREE = 40 * GIB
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
        raise PrepareError("Connect couldn’t check the server files already in this folder. Choose another folder, "
                           "or try again.") from error

    for path, folders, files in os.walk(root, followlinks=False, onerror=unreadable):
        check_cancel(cancel)
        for name in (*folders, *files):
            if not _plain((Path(path) / name).lstat()):
                raise PrepareError("The server folder contains a shortcut to another place. Choose a new empty "
                                   "folder.")


def _require_space(path, minimum):
    free = shutil.disk_usage(path).free
    if free < minimum:
        raise PrepareError(f"About {minimum / GIB:.0f} GB must be free here. Free up space or choose another drive.")


def open_managed_root(root, protected):
    if not root.is_absolute() or str(root).startswith("\\\\") or root == root.parent:
        raise PrepareError("Choose an empty folder on a drive inside this PC.")
    if os.name == "nt":
        if ctypes.windll.kernel32.GetDriveTypeW(root.anchor) != 3:
            raise PrepareError("Choose a drive inside this PC, not a USB or network drive.")
        filesystem = ctypes.create_unicode_buffer(32)
        if (not ctypes.windll.kernel32.GetVolumeInformationW(root.anchor, None, 0, None, None, None,
                                                            filesystem, len(filesystem))
                or filesystem.value not in ("NTFS", "ReFS")):
            raise PrepareError("This drive’s format isn’t supported. Choose a drive formatted as NTFS (most Windows "
                               "drives are).")
    _check_path(root)
    root = root.resolve()
    if any(root.is_relative_to(path.resolve()) for path in protected):
        raise PrepareError("Choose a folder that isn’t inside a Steam library, a game folder or a save folder.")
    if not root.parent.is_dir():
        raise PrepareError("The parent folder is unavailable. Choose a location that already exists.")
    root.mkdir(exist_ok=True)
    marker = root / MANAGED_MARKER
    _check_path(marker)
    if not managed_marker_matches(root):
        if any(root.iterdir()):
            raise PrepareError("That folder contains files managed elsewhere. Choose an empty folder.")
        with marker.open("x", encoding="utf-8") as file:
            json.dump(MANAGED_MARK, file)
            file.flush()
            os.fsync(file.fileno())
    return root


@contextmanager
def install_lock(root):
    import msvcrt

    path = root / ".prepare.lock"
    _check_path(path)
    with path.open("a+b") as lock:
        if lock.tell() == 0:
            lock.write(b"\0")
            lock.flush()
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise PrepareError("This server folder is already being prepared.") from error
        try:
            yield
        finally:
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
    raise PrepareError("Steam’s download tool can’t use this folder path. Choose a folder with a shorter path, "
                       "using only English letters and numbers.")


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
        raise PrepareError("Steam’s download tool (SteamCMD) is damaged. Choose a new folder in Settings → "
                           "Files on this PC → Server storage → Change…, then try again.")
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
        raise PrepareError(f"Steam couldn’t check the latest ARK server version (code {code}). Check your internet "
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
        raise PrepareError("The downloaded server files don’t match Steam’s latest version. Try again so Connect "
                           "can check them again.")
    if pe_machine(executable) != 0x8664:
        raise PrepareError("Steam didn’t install a working ARK server program. Try again.")
    return executable


def _download_server(tool, server, cancel, report):
    last_progress = 0.0
    last_manifest_check = 0.0
    previous_manifest = None
    steam_error = None

    def changed(line):
        nonlocal last_progress, steam_error
        if line.startswith("ERROR!"):
            error = re.search(r"\(([^()]{1,80})\)\s*$", line)
            steam_error = error[1] if error else "Steam rejected the request"
        if match := _DOWNLOAD_PROGRESS.search(line):
            stage = {"download": "Downloading the ARK server", "preallocat": "Reserving storage",
                     "staging": "Installing the server files"}.get(match[1].lower(), "Validating server files")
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
        raise PrepareError(f"Steam couldn’t install the ARK server{detail}. Check your free space and internet "
                           "connection, then try again.")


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
        raise PrepareError("The managed ARK settings file is too large to update safely.")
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
    for line in content.splitlines(keepends=True):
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


def prepare_server(root, *, protected=(), allow_steam_family_sharing=False, cancel, report):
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
            return _prepare(root, allow_steam_family_sharing, cancel, report)
    except OSError as error:
        raise PrepareError("Connect could not use this folder or finish an official download. Check permissions and free space, then retry.") from error


def _prepare(root, allow_steam_family_sharing, cancel, report):
    report(Progress("Checking the server folder"))
    _check_tree(root, cancel)
    (root / RECEIPT).unlink(missing_ok=True)
    server = root / "server"
    server.mkdir(exist_ok=True)
    prior = read_manifest(server / "steamapps", ASE_SERVER)
    if prior and manifest_branch(prior) != BRANCH:
        raise PrepareError("This folder has a different (beta) version of the ARK server. Choose a new empty "
                           "folder.")
    _require_space(root, 2 * GIB if prior else MIN_FREE)
    _bootstrap(root, cancel, report)
    with steam_tool_path(root) as tool_root:
        tool = tool_root / "steamcmd" / "steamcmd.exe"
        report(Progress("Checking the latest ARK server version on Steam"))
        build = _query_build(tool, tool_root / "server", cancel)
        # A current installation only needs validation headroom; partial copies
        # remain in place and SteamCMD reuses them on the next attempt.
        current = _installed_matches(prior, build)
        required = 8 * GIB if current else max(MIN_FREE, build.installed_bytes + build.download_bytes + 5 * GIB)
        _require_space(root, required)
        report(Progress("Preparing the ARK server", detail=f"Steam build {build.build} · public"))
        _download_server(tool, tool_root / "server", cancel, report)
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
