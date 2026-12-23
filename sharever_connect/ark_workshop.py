"""Valve acquisition and bounded installation of Windows ASE Workshop packages."""

import hashlib
import io
import os
import re
import struct
import time
import uuid
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

from .ark_studio_config import MOD_ID
from .ark_worlds import read_record, write_record
from .game_discovery import ASE_CLIENT, safe_component
from .preparation_io import PrepareError, check_cancel, replace_file, run_tool
from .server_preparation import (Progress, _bootstrap, _check_path, _plain, _require_space, steam_reason,
                                 steam_tool_path, with_retries)
from .steam_vdf import read_vdf

GIB = 1024**3
MAX_MOD = 24 * GIB
_MAGIC = 0x9E2A83C1
_DESC_TAG = bytes.fromhex("33ff22ff0200000001")
_EXECUTABLE = {".exe", ".dll", ".sys", ".com", ".scr", ".bat", ".cmd", ".ps1", ".msi", ".vbs", ".lnk"}


def _move(source, target):
    """Move a mod's folder or file into place. Windows refuses it (WinError 5, 32) while a virus scan, the search
    index or ARK holds one of its files, usually for a moment: it is tried again for about 9 seconds (23 Dec: one
    such moment stopped a whole mod download). Runs on a worker."""
    try:
        replace_file(source, target, tries=18)
    except PermissionError as error:
        raise PrepareError("Another program is using this mod’s files. Close ARK if it runs, then try again.") from error


def _read(stream, length):
    data = stream.read(length)
    if len(data) != length:
        raise PrepareError("The Workshop data is incomplete.")
    return data


def unpack_asset(source, output, cancel):
    """Unreal's little-endian compressed chunk table, followed by zlib streams."""
    magic, chunk, packed, unpacked = struct.unpack("<4Q", _read(source, 32))
    count = (unpacked + chunk - 1) // chunk if chunk else 0
    if (magic != _MAGIC or not 1 <= chunk <= 4 * 1024**2 or not 1 <= count <= 200_000
            or not 0 < unpacked <= MAX_MOD or not 0 < packed <= MAX_MOD):
        raise PrepareError("The Workshop asset header is invalid.")
    table = [struct.unpack("<2Q", _read(source, 16)) for _ in range(count)]
    if sum(c for c, _ in table) != packed or sum(u for _, u in table) != unpacked:
        raise PrepareError("The Workshop chunk table is inconsistent.")
    for index, (compressed, expanded) in enumerate(table):
        check_cancel(cancel)
        expected = min(chunk, unpacked - index * chunk)
        if not 0 < compressed <= expected + 65_536 or expanded != expected:
            raise PrepareError("The Workshop asset chunk has an invalid size.")
        decompressor = zlib.decompressobj()
        try:
            block = decompressor.decompress(_read(source, compressed), expanded + 1)
        except zlib.error as error:
            raise PrepareError("A Workshop asset is corrupt.") from error
        if len(block) != expanded or not decompressor.eof or decompressor.unused_data or decompressor.unconsumed_tail:
            raise PrepareError("A Workshop asset did not decompress to the expected size.")
        output.write(block)
    if source.read(1):
        raise PrepareError("The Workshop asset has unexpected trailing data.")
    return unpacked


def _metadata(path):
    _check_path(path)
    with path.open("rb") as stream:
        data = stream.read(1024**2 + 1)
    if not data or len(data) > 1024**2:
        raise PrepareError("Invalid Workshop metadata size.")
    return data


def _unreal_string(stream):
    size, = struct.unpack("<i", _read(stream, 4))
    if not 1 <= abs(size) <= 16_384:
        raise PrepareError("Invalid Workshop metadata string.")
    wide = size < 0
    ending = b"\0\0" if wide else b"\0"
    data = _read(stream, abs(size) * len(ending))
    if not data.endswith(ending):
        raise PrepareError("Invalid Workshop metadata terminator.")
    value = data[:-len(ending)].decode("utf-16-le" if wide else "utf-8", errors="strict")
    if re.search(r"[\0\r\n]", value):
        raise PrepareError("Invalid Workshop metadata text.")
    return value, struct.pack("<i", size) + data


def descriptor(number, directory):
    content = io.BytesIO(_metadata(directory / "mod.info"))
    name, encoded_name = _unreal_string(content)
    count, = struct.unpack("<I", _read(content, 4))
    if not name or not 1 <= count <= 128:
        raise PrepareError("The Workshop item has no valid cooked map package.")
    maps = [_unreal_string(content) for _ in range(count)]
    if any(not value or ".." in value or "\\" in value or ":" in value for value, _ in maps):
        raise PrepareError("The Workshop item has an invalid map package name.")
    meta = _metadata(directory / "modmeta.info")
    contents = io.BytesIO(meta)
    pairs, = struct.unpack("<I", _read(contents, 4))
    if not 1 <= pairs <= 1024:
        raise PrepareError("The Workshop metadata table is invalid.")
    attributes = {}
    for _ in range(pairs):
        key, _ = _unreal_string(contents)
        value, _ = _unreal_string(contents)
        if key in attributes:
            raise PrepareError("The Workshop metadata has a duplicate key.")
        attributes[key] = value
    if contents.read(1) or attributes.get("ModType") not in ("1", None):
        raise PrepareError("This mod isn’t a standard ARK mod, so Connect can’t use it. Remove it on "
                           "the world’s Mods tab.")
    mod_path = f"../../../ShooterGame/Content/Mods/{number}".encode("ascii") + b"\0"
    return (struct.pack("<Q", int(number)) + encoded_name + struct.pack("<I", len(mod_path)) + mod_path
            + struct.pack("<I", count) + b"".join(encoded for _, encoded in maps) + _DESC_TAG + meta)


def _files(root):
    _check_path(root)
    if not root.is_dir():
        raise PrepareError("Some mod files are missing. Start the world again so Connect can download them.")
    files = []

    def unreadable(error):
        raise PrepareError("A Workshop directory could not be read.") from error

    for folder, directories, names in os.walk(root, followlinks=False, onerror=unreadable):
        for component in (*directories, *names):
            path = Path(folder) / component
            if not safe_component(component) or not _plain(path.lstat()):
                raise PrepareError("The Workshop package contains a redirected or invalid path.")
        files.extend(Path(folder) / name for name in names)
        if len(files) > 150_000:
            raise PrepareError("The Workshop package has too many files.")
    return sorted(files, key=lambda path: path.relative_to(root).as_posix().casefold())


def _hash(path):
    _check_path(path)
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def stat_signature(content, mod_file):
    """Sizes and change times of a mod's files: cheap to read, and different whenever a file changed."""
    items = []
    for path in (mod_file, *_files(content)):
        info = path.stat()
        items.append((path.as_posix(), info.st_size, info.st_mtime_ns))
    return hashlib.sha256(repr(items).encode("utf-8")).hexdigest()


def fingerprint(content, mod_file, cancel=None):
    digest = hashlib.sha256()
    digest.update(bytes.fromhex(_hash(mod_file)))
    for path in _files(content):
        if cancel is not None:
            check_cancel(cancel)
        name = path.relative_to(content).as_posix().encode("utf-8")
        digest.update(struct.pack("<I", len(name)) + name + bytes.fromhex(_hash(path)))
    return digest.hexdigest()


def _cook(source, output, cancel):
    files = _files(source)
    expanded = 0
    destinations = []
    seen = set()
    assets = 0
    for path in files:
        name = path.relative_to(source)
        if name.name.casefold().endswith(".z.uncompressed_size"):
            continue
        compressed = name.suffix.casefold() == ".z"
        target = name.with_suffix("") if compressed else name
        folded = target.as_posix().casefold()
        if (not safe_component(target.name) or folded in seen or target.suffix.casefold() in _EXECUTABLE):
            raise PrepareError("The Workshop package contains unsafe or duplicate asset paths.")
        seen.add(folded)
        size = path.stat().st_size
        if compressed:
            with path.open("rb") as file:
                magic, _, _, size = struct.unpack("<4Q", _read(file, 32))
                if magic != _MAGIC:
                    raise PrepareError("Unrecognized Workshop compression.")
        expanded += size
        if expanded > MAX_MOD:
            raise PrepareError("The extracted Workshop package exceeds the supported size.")
        destinations.append((path, target, compressed, size))
        assets += target.suffix.casefold() in (".uasset", ".umap")
    if not assets:
        raise PrepareError("The Workshop item has no Windows ARK assets.")
    _require_space(output.parent, expanded + 512 * 1024**2)
    output.mkdir()
    for path, target, compressed, size in destinations:
        check_cancel(cancel)
        target = output / target
        target.parent.mkdir(parents=True, exist_ok=True)
        with path.open("rb") as file, target.open("xb") as destination:
            if compressed:
                if unpack_asset(file, destination, cancel) != size:
                    raise PrepareError("The Workshop package size changed during extraction.")
            else:
                _copy(file, destination, size, cancel)


def _copy(source, output, size, cancel):
    count = 0
    while block := source.read(1024**2):
        check_cancel(cancel)
        count += len(block)
        if count > size:
            raise PrepareError("The Workshop file changed during copying.")
        output.write(block)
    if count != size:
        raise PrepareError("The Workshop file ended during copying.")


class Workshop:
    def __init__(self, install, state):
        self.install = install
        self.state = state
        self.content = install / "server/ShooterGame/Content/Mods"
        self.downloads = install / "steamcmd/steamapps/workshop"
        self.intent = state / "mod-pending.json"
        self.verified = {}   # mod id -> (stat signature, receipt): no full re-hash while nothing changed
        self.on_activity = None   # called about every 2 seconds while Steam downloads (progress for the UI)
        self.sleep = time.sleep   # between tries after Steam's connection dropped (tests make it instant)

    def _receipt(self, number):
        return self.state / f"mod-{number}.json"

    def _targets(self, number):
        return self.content / number, self.content / (number + ".mod")

    def downloaded(self, number):
        manifest = self.downloads / f"appworkshop_{ASE_CLIENT}.acf"
        try:
            _check_path(manifest)
            info = read_vdf(manifest)["appworkshop"]
            item = info["workshopitemsinstalled"][number]
            version = item["manifest"]
            source = self.downloads / "content" / ASE_CLIENT / number
            if info.get("appid") != ASE_CLIENT or not re.fullmatch(r"[1-9][0-9]{0,19}", version):
                return None
            _check_path(source)
            return (source, version) if source.is_dir() else None
        except (OSError, KeyError, TypeError, ValueError):
            return None

    def installed(self, number, cancel=None):
        """The receipt of mod ``number`` when its installed files are exactly what was installed.

        The full SHA-256 check reads every file (often gigabytes), so it runs once per session and
        again only when a file's size or change time differs."""
        receipt = read_record(self._receipt(number))
        if receipt is None:
            self.verified.pop(number, None)
            return None
        try:
            signature = stat_signature(*self._targets(number))
        except (OSError, PrepareError):
            self.verified.pop(number, None)
            return None
        known = self.verified.get(number)
        if known is not None and known == (signature, receipt):
            return receipt
        try:
            if fingerprint(*self._targets(number), cancel=cancel) == receipt["sha"]:
                self.verified[number] = (signature, receipt)
                return receipt
        except (OSError, KeyError):
            pass
        self.verified.pop(number, None)
        return None

    def acquire(self, number, cancel, report):
        if not isinstance(number, str) or not MOD_ID.fullmatch(number):
            raise PrepareError("Invalid Workshop item identifier.")
        self.recover()
        check_cancel(cancel)
        _require_space(self.install, 1024**3)
        _bootstrap(self.install, cancel, report)
        # Installed and intact: ask Steam only whether there's a newer version (no "validate", which
        # re-reads every downloaded file). Nothing is downloaded or installed again when there isn't.
        prior = self.installed(number, cancel)
        report(Progress("Checking for updates" if prior else "Downloading", detail=number))
        completed = False
        next_space_check = 0.0

        said = []   # SteamCMD's error lines, for a plain reason when it fails

        def watch(line):
            nonlocal completed
            completed |= bool(re.match(rf"Success\. Downloaded item {number}(?:\b|\s)", line, re.I))
            if line.startswith("ERROR!") or "state is 0x" in line or "failure" in line.lower():
                said.append(line[:200])
                del said[:-20]

        def verify_space():
            # About every 2 seconds, counted from the END of the last check, and never more than a third of the
            # time: ``on_activity`` measures Steam's download folder, which takes seconds for a large mod. Counted
            # from its start, a check that took over 2 seconds ran again at once, on every turn of run_tool's
            # loop (build26: one core busy, nothing read or written, the job stuck at "99%").
            nonlocal next_space_check
            began = time.monotonic()
            if began >= next_space_check:
                try:
                    _require_space(self.install, 512 * 1024**2)
                    if self.on_activity is not None:
                        self.on_activity()
                finally:
                    ended = time.monotonic()
                    next_space_check = ended + max(2.0, 2 * (ended - began))
            return False

        def attempt():
            nonlocal completed
            completed = False
            said.clear()
            with steam_tool_path(self.install) as root:
                code = run_tool(root / "steamcmd/steamcmd.exe", [
                    "+@ShutdownOnFailedCommand", "1", "+@NoPromptForPassword", "1", "+login", "anonymous",
                    "+workshop_download_item", ASE_CLIENT, number, *(() if prior else ("validate",)), "+quit",
                ], cancel, watch, timeout=3600, silent_timeout=600, activity=verify_space)
            download = self.downloaded(number)
            if code or not completed or download is None:
                kind, reason = steam_reason(said, self.install, 512 * 1024**2) if code or said else (None, "")
                if kind is not None:
                    error = PrepareError(f"Steam couldn’t download mod {number}. {reason}")
                else:
                    error = PrepareError(f"Steam couldn’t download mod {number}. Check that it’s still public on "
                                         "the Steam Workshop, then try again.")
                error.kind = kind
                raise error
            return download

        # A dropped Steam connection (sleep, Wi-Fi) is tried again: SteamCMD continues where it stopped.
        source, version = with_retries(attempt, cancel, report, sleep=self.sleep)
        if prior and prior["version"] == version:
            report(Progress("Up to date", detail=number))
            return prior
        if prior:
            prior = self.installed(number, cancel)   # files may have changed while Steam ran
            if prior and prior["version"] == version:
                return prior
        if any(os.path.lexists(path) for path in self._targets(number)) and prior is None:
            owner = read_record(self._receipt(number))
            if (not owner or owner.get("id") != number or not re.fullmatch(r"[a-f0-9]{64}", owner.get("sha", ""))
                    or not re.fullmatch(r"mod-txn-[a-f0-9]{32}", owner.get("job", ""))):
                raise PrepareError(f"Workshop item {number} conflicts with existing unverified server files.")
        windows = source / "WindowsNoEditor"
        if windows.is_dir():
            source = windows
        elif not (source / "mod.info").is_file() or (source / "LinuxNoEditor").exists():
            raise PrepareError(f"Mod {number} has no Windows version, so the server can’t use it. Remove it on "
                               "the world’s Mods tab.")
        report(Progress("Installing", detail=number))
        return self._publish(number, version, source, cancel)

    def _publish(self, number, version, source, cancel):
        job = "mod-txn-" + uuid.uuid4().hex
        stage = self.state / job
        with TemporaryDirectory(prefix="mod-staging-", dir=self.state) as workspace:
            folder = Path(workspace)
            _cook(source, folder / "content", cancel)
            payload = descriptor(number, folder / "content")
            with (folder / "descriptor").open("xb") as file:
                file.write(payload)
                file.flush()
                os.fsync(file.fileno())
            sha = fingerprint(folder / "content", folder / "descriptor", cancel=cancel)
            check_cancel(cancel)
            _move(folder, stage)
        fresh = (stage / "content", stage / "descriptor")
        _check_path(self.content)
        self.content.mkdir(exist_ok=True)
        backups = stage / "backup"
        backups.mkdir()
        targets = self._targets(number)
        for target in targets:
            _check_path(target)
        had = [target.exists() for target in targets]
        write_record(self.intent, {"job": job, "id": number, "had": had})
        try:
            for index, (staged, target) in enumerate(zip(fresh, targets)):
                if had[index]:
                    _move(target, backups / str(index))
                _move(staged, target)
            actual = fingerprint(*self._targets(number), cancel=cancel)
            if sha != actual:
                raise PrepareError("The installed Workshop item did not match its staged files.")
            receipt = {"id": number, "version": version, "sha": sha, "job": job}
            write_record(self._receipt(number), receipt)
            self.intent.unlink()
            return receipt
        except BaseException:
            self.recover()
            raise

    def recover(self):
        pending = read_record(self.intent)
        if pending is None:
            return
        number, job = pending["id"], pending["job"]
        had = pending["had"]
        if (not MOD_ID.fullmatch(number) or not re.fullmatch(r"mod-txn-[a-f0-9]{32}", job)
                or not isinstance(had, list) or len(had) != 2 or any(type(value) is not bool for value in had)):
            raise PrepareError("The Workshop transaction record is invalid.")
        stage = self.state / job
        _check_path(stage)
        receipt = read_record(self._receipt(number))
        if receipt and receipt.get("job") == job:
            if not self.installed(number):
                raise PrepareError("A committed Workshop install changed on disk.")
        else:
            for index, (name, target) in enumerate(zip(("content", "descriptor"), self._targets(number))):
                staged, backup = stage / name, stage / "backup" / str(index)
                for path in (staged, target, backup):
                    _check_path(path)
                if not staged.exists() and target.exists():
                    _move(target, staged)
                if backup.exists():
                    if target.exists():
                        raise PrepareError("Workshop recovery found conflicting files.")
                    _move(backup, target)
                if had[index] != target.exists():
                    raise PrepareError("Workshop recovery could not restore the previous item.")
        self.intent.unlink()
