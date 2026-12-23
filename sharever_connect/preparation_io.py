"""Cancellable I/O for the fixed, official preparation tools."""

import ctypes
import hashlib
import os
import queue
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import logging
import zipfile
from ctypes import wintypes
from pathlib import Path
from tempfile import NamedTemporaryFile

log = logging.getLogger("sharever_connect.preparation")


class PrepareError(Exception):
    pass


class PrepareCancelled(PrepareError):
    pass


def replace_file(staged, destination, tries=8):
    """Keep the original file until a transient Windows sharing lock releases (8 tries: under 2 s; 18: about 9)."""
    for attempt in range(tries):
        try:
            staged.replace(destination)
            return
        except PermissionError as error:
            if os.name != "nt" or getattr(error, "winerror", None) not in (5, 32, 33) or attempt == tries - 1:
                raise
            time.sleep(0.06 * (attempt + 1))


def check_cancel(cancel):
    if cancel.is_set():
        raise PrepareCancelled("Download cancelled. If you start again, it continues where it stopped.")


class _OfficialRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, hosts):
        self.hosts = hosts

    def require_official(self, url):
        origin = urllib.parse.urlsplit(url)
        if (origin.scheme != "https" or origin.hostname not in self.hosts
                or origin.username is not None or origin.port not in (443, None)):
            raise PrepareError("The download was sent to an address Connect doesn’t trust, so Connect stopped it. "
                               "Try again later.")

    def redirect_request(self, request, fp, code, message, headers, new_url):
        self.require_official(new_url)
        return super().redirect_request(request, fp, code, message, headers, new_url)


def download(url, destination, *, hosts, limit, cancel, progress=lambda count, total: None, sha256=None):
    redirect = _OfficialRedirect(hosts)
    redirect.require_official(url)
    opener = urllib.request.build_opener(redirect)
    digest = hashlib.sha256()
    pending_path = None
    try:
        check_cancel(cancel)
        with opener.open(url, timeout=15) as response:
            redirect.require_official(response.geturl())
            total = response.headers.get("Content-Length")
            total = int(total) if total and total.isascii() and total.isdecimal() and len(total) <= 12 else None
            if total is not None and not 0 < total <= limit:
                raise PrepareError("The download wasn’t the expected size, so Connect stopped it. Try again later.")
            started = time.monotonic()
            with NamedTemporaryFile(dir=destination.parent, delete=False) as pending:
                pending_path = Path(pending.name)
                count = 0
                while True:
                    check_cancel(cancel)
                    block = response.read(128 * 1024)
                    if not block:
                        break
                    count += len(block)
                    if count > limit or time.monotonic() - started > 900:
                        raise PrepareError("The download took too long or got too big, so Connect stopped it. Try "
                                           "again.")
                    digest.update(block)
                    pending.write(block)
                    progress(count, total)
                pending.flush()
                os.fsync(pending.fileno())
        if not count or (total is not None and count != total):
            raise PrepareError("The download didn’t finish. Check your internet connection and try again.")
        if sha256 is not None and digest.hexdigest() != sha256:
            raise PrepareError("The download did not match the expected file. Try again later.")
        check_cancel(cancel)
        pending_path.replace(destination)
    except urllib.error.URLError as error:
        raise PrepareError("The official download is unavailable. Check your connection and try again.") from error
    finally:
        if pending_path is not None:
            pending_path.unlink(missing_ok=True)


def extract_bootstrap(archive_path, destination):
    try:
        with zipfile.ZipFile(archive_path) as archive:
            entries = archive.infolist()
            if (len(entries) != 1 or entries[0].filename != "steamcmd.exe"
                    or not 1 <= entries[0].file_size <= 6 * 1024 * 1024
                    or entries[0].external_attr >> 28 == 0xA):
                raise PrepareError("Steam’s download tool (SteamCMD) didn’t look as expected. Try again later.")
            # Never use the archive member as a filesystem path.
            with archive.open(entries[0]) as source, destination.open("xb") as target:
                target.write(source.read(6 * 1024 * 1024 + 1))
    except (zipfile.BadZipFile, RuntimeError) as error:
        raise PrepareError("Connect couldn’t check Steam’s download tool (SteamCMD). Try again later.") from error


def system_tool(relative):
    return Path(os.environ["SystemRoot"]) / "System32" / relative


def require_publisher(path, publishers):
    binary = system_tool("WindowsPowerShell/v1.0/powershell.exe")
    environment = os.environ | {
        "SHAREVER_SIGNATURE_TARGET": str(path),
        "PSModulePath": str(binary.parent / "Modules"),
    }
    script = (
        "$s = Get-AuthenticodeSignature -LiteralPath $env:SHAREVER_SIGNATURE_TARGET; "
        "if ($s.Status -ne 'Valid') { exit 1 }; "
        "$s.SignerCertificate.GetNameInfo('SimpleName', $false)"
    )
    try:
        result = subprocess.run([str(binary), "-NoProfile", "-NonInteractive", "-Command", script],
                                env=environment, capture_output=True, timeout=40, check=False,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PrepareError("Windows could not verify the vendor’s signature. Try again.") from error
    if result.returncode or result.stdout.decode("ascii", errors="replace").strip() not in publishers:
        raise PrepareError("Windows couldn’t confirm who made this file, so Connect didn’t run it. Try again later.")


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


SETUP_LIMIT = 30 * 60   # a Microsoft setup (VC++, DirectX) never holds Connect longer than this
SCRIPT_LIMIT = 120      # an elevated firewall script


def run_setup(program, arguments, cancel, *, show=1, limit=SETUP_LIMIT, stop_on_limit=False):
    """Run a verified Microsoft setup with normal UAC and let Windows finish it, at most ``limit`` seconds.
    Past it Connect stops waiting with a plain error (code P01): an installer is left to finish on its own
    (never killed mid-change); a short script (``stop_on_limit``) is stopped."""
    check_cancel(cancel)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    launch = _ShellExecuteInfo(cbSize=ctypes.sizeof(_ShellExecuteInfo), fMask=0x40 | 0x100,
                               lpVerb="runas", lpFile=str(program),
                               lpParameters=subprocess.list2cmdline(arguments),
                               lpDirectory=str(program.parent), nShow=show)
    if not shell.ShellExecuteExW(ctypes.byref(launch)) or not launch.hProcess:
        raise PrepareError("Windows did not start Microsoft setup. Approve the Windows prompt and try again.")
    kernel = ctypes.windll.kernel32
    process = ctypes.c_void_p(launch.hProcess)
    try:
        # A system setup might already be applying changes. A cancellation takes
        # effect at the next safe boundary instead of killing Windows Installer.
        deadline = time.monotonic() + limit
        while True:
            result = kernel.WaitForSingleObject(process, 500)
            if result == 0:
                break
            if result != 0x102:   # WAIT_TIMEOUT
                raise PrepareError("Windows couldn’t report whether Microsoft setup worked. Try again.")
            if time.monotonic() > deadline:
                if stop_on_limit:
                    kernel.TerminateProcess(process, 1)
                log.warning("%s didn't finish in %s s (code P01)", Path(str(program)).name, limit)
                raise PrepareError(f"{Path(str(program)).name} didn’t finish in {limit // 60} minutes. Restart "
                                   "the PC if it keeps happening, then try again. (code P01)")
        outcome = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(process, ctypes.byref(outcome)):
            raise PrepareError("Windows couldn’t report whether Microsoft setup worked. Try again.")
        check_cancel(cancel)
        return outcome.value
    finally:
        kernel.CloseHandle(process)


def _read_lines(pipe, events):
    try:
        with pipe:
            data = bytearray()
            while block := pipe.read1(8192):
                data.extend(block.replace(b"\r", b"\n"))
                lines = data.split(b"\n")
                data = lines.pop()
                for line in lines:
                    if line.strip():
                        events.put(line[:8192].decode("utf-8", errors="replace").strip("\0"))
                if len(data) > 8192:
                    data.clear()
            if data:
                events.put(data.decode("utf-8", errors="replace"))
    except OSError:
        pass
    finally:
        events.put(None)


EXIT_GRACE = 3.0   # seconds a tool that has ended may keep its output pipe open before run_tool stops waiting


def run_tool(program, arguments, cancel, on_line, *, timeout=4 * 3600, silent_timeout=600, activity=None):
    check_cancel(cancel)
    try:
        process = subprocess.Popen([str(program), *arguments], cwd=program.parent, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as error:
        raise PrepareError("Windows couldn’t start Steam’s download tool. Restart your PC, then try "
                           "again.") from error
    events = queue.Queue()
    reader = threading.Thread(target=_read_lines, args=(process.stdout, events), daemon=True)
    start = latest = time.monotonic()
    exited = None   # when the tool was first seen gone while its output pipe was still open
    reader.start()
    try:
        while True:
            check_cancel(cancel)
            now = time.monotonic()
            if activity is not None and activity():
                latest = now
            if now - start > timeout or now - latest > silent_timeout:
                raise PrepareError("Steam’s download tool stopped responding. Try again: the download continues "
                                   "where it stopped.")
            try:
                line = events.get(timeout=0.25)
            except queue.Empty:
                # The tool is gone but its output never ended: something else still holds the pipe (a process
                # that inherited it). Its last lines are in by now, so this is the end (build26: the job sat
                # here at "99%" until Cancel).
                if process.poll() is None:
                    exited = None
                elif exited is None:
                    exited = time.monotonic()
                elif time.monotonic() - exited >= EXIT_GRACE:
                    log.warning("A tool ended but its output stayed open; carrying on (code P02)")
                    return process.returncode
                continue
            # Every line that is waiting is read before ``activity`` runs again. One line a turn made each line
            # wait for a whole ``activity`` (for mods: a walk of Steam's download folder, seconds for a large
            # mod), so SteamCMD's last lines kept the job at "99%" for minutes after SteamCMD had ended.
            while True:
                if line is None:
                    try:
                        return process.wait(timeout=10)
                    except subprocess.TimeoutExpired as error:
                        raise PrepareError("Steam’s download tool didn’t finish. Try again: the download "
                                           "continues where it stopped.") from error
                latest = time.monotonic()
                on_line(line)
                check_cancel(cancel)
                try:
                    line = events.get_nowait()
                except queue.Empty:
                    break
    finally:
        if process.poll() is None:
            # SteamCMD can start a child while updating itself. Bound cleanup to
            # the process we launched and its descendants.
            try:
                subprocess.run([str(system_tool("taskkill.exe")), "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=8,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if process.poll() is None:
                process.kill()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired as error:
                raise PrepareError("Windows couldn’t close Steam’s download tool. Restart your PC, then try "
                                   "again.") from error
        reader.join(timeout=2)
