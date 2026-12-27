"""Cancellable I/O for the fixed, official preparation tools."""

import ctypes
import errno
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

import psutil

log = logging.getLogger("sharever_connect.preparation")


class PrepareError(Exception):
    kind = None   # "network", "steam", "stalled", "space", "busy" … where whoever catches it has to tell them apart


class PrepareCancelled(PrepareError):
    pass


AWAY = (2, 3, 15, 21, 53, 67, 1167)   # Windows: no such file, path, drive or share; the device is not ready or gone


def trouble(error, words):
    """What to show for ``error``: a PrepareError's own words, else ``words`` and what helps. Free space is only named
    when the drive is full: on a PC with 180 GB free it sent a friend looking in the wrong place (26 Dec)."""
    if isinstance(error, PrepareError) and str(error):
        return str(error)
    if isinstance(error, OSError):
        code = getattr(error, "winerror", None)
        if code in (39, 112) or error.errno == errno.ENOSPC:
            return f"{words} Check free space and try again."
        if code in SHARING or isinstance(error, PermissionError):
            return f"{words} Another program, often an antivirus, is using its files. Try again in a minute."
        if code in AWAY or isinstance(error, (FileNotFoundError, NotADirectoryError)):
            return f"{words} A file or folder it needs isn’t there. Check that its drive is connected, then try again."
    return f"{words} Try again. If it stays, press F8 to report it."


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


def remove_file(path, tries=8):
    """Delete a file, or find it gone; tried again like replace_file while another program has it open."""
    for attempt in range(tries):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError as error:
            if getattr(error, "winerror", None) not in (5, 32, 33) or attempt == tries - 1:
                raise
            time.sleep(0.06 * (attempt + 1))


SHARING = (5, 32, 33)   # Windows: access denied, used by another process, part of it locked
MOVE_FOR = 15.0         # seconds a rename is tried again while another program holds a file in the folder


def move(source, target, cancel=None, seconds=None):
    """Rename ``source`` (a file or a whole folder) to ``target`` on the same drive, trying again for a short while
    when Windows refuses because another program has a file in it open.

    A folder can't be renamed while anything holds a file inside it, and an antivirus or the search indexer opens
    new files for a moment by itself (23 Dec, the owner's PC: undoing an interrupted install failed with WinError 5
    and worked 26 seconds later). A rename either happens whole or not at all, so trying again is safe. Only those
    errors are tried again; anything else, and the last one, is raised. Blocking: never on the UI thread."""
    left = MOVE_FOR if seconds is None else seconds
    wait, refused = 0.05, False
    while True:
        try:
            source.replace(target)
            if refused:
                log.info("A rename Windows refused at first went through (code M50)")
            return
        except OSError as error:
            if getattr(error, "winerror", None) not in SHARING or os.path.lexists(target) or not os.path.lexists(source):
                raise   # refused because the target is there is no passing refusal
            if left <= 0:
                log.warning("Windows kept refusing a rename (WinError %s, code M50)", error.winerror)
                raise
            refused = True
        if cancel is not None:
            check_cancel(cancel)
        time.sleep(wait)
        left -= wait
        wait = min(1.0, wait * 2)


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
            raise PrepareError("The download was sent to an address Connect doesn’t trust, so it stopped. Try again "
                               "later.")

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
            raise PrepareError("The download didn’t match the expected file. Try again later.")
        check_cancel(cancel)
        pending_path.replace(destination)
    except urllib.error.URLError as error:
        raise PrepareError("The download isn’t available right now. Check your connection and try again.") from error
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
                raise PrepareError("Steam’s download tool isn’t what Connect expected. Try again later.")
            # Never use the archive member as a filesystem path.
            with archive.open(entries[0]) as source, destination.open("xb") as target:
                target.write(source.read(6 * 1024 * 1024 + 1))
    except (zipfile.BadZipFile, RuntimeError) as error:
        raise PrepareError("Connect couldn’t check Steam’s download tool. Try again later.") from error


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
        raise PrepareError("Windows couldn’t confirm who made this file. Try again.") from error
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


ERROR_CANCELLED = 1223   # Windows' permission prompt: No was pressed, or nobody answered it in time


class PromptMissed(PrepareError):
    """Windows asked for permission and didn't get a Yes. Nothing was changed; asking again is all it takes."""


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
        wanted = "Windows didn’t start Microsoft’s installer. If Windows asks, choose Yes, then try again."
        if ctypes.get_last_error() == ERROR_CANCELLED:
            raise PromptMissed(wanted)
        raise PrepareError(wanted)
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
                raise PrepareError("Windows couldn’t say whether Microsoft’s installer worked. Try again.")
            if time.monotonic() > deadline:
                if stop_on_limit:
                    kernel.TerminateProcess(process, 1)
                log.warning("%s didn't finish in %s s (code P01)", Path(str(program)).name, limit)
                raise PrepareError(f"{Path(str(program)).name} didn’t finish in {limit // 60} minutes. Try again. If "
                                   "it keeps happening, restart the PC. (code P01)")
        outcome = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(process, ctypes.byref(outcome)):
            raise PrepareError("Windows couldn’t say whether Microsoft’s installer worked. Try again.")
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
WORK_RATE = 64 * 1024   # bytes read or written a second: a tool that does this much works, however quiet it is


class _Work:
    """Whether the tool (and what it started) reads or writes files: looked at every ``every`` seconds.

    SteamCMD says nothing while it checks a large mod, and its download folder doesn't grow then either. On a slow
    drive that takes many minutes, and it is no stall: the bytes it reads say so."""

    def __init__(self, process, every):
        self.process, self.every = process, every
        self.at, self.seen = time.monotonic(), {}

    def __call__(self):
        now = time.monotonic()
        if now - self.at < self.every:
            return False
        moved = 0
        try:
            root = psutil.Process(self.process.pid)
            tree = [root, *root.children(recursive=True)]
        except (psutil.Error, OSError):
            tree = []
        seen = {}
        for one in tree:
            try:
                counters = one.io_counters()
            except (psutil.Error, OSError):
                continue
            seen[one.pid] = counters.read_bytes + counters.write_bytes
            moved += max(0, seen[one.pid] - self.seen.get(one.pid, 0))
        working = moved >= WORK_RATE * (now - self.at)
        self.at, self.seen = now, seen
        return working


class _JobLimits(ctypes.Structure):
    """JOBOBJECT_EXTENDED_LIMIT_INFORMATION."""

    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
        ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _Leash:
    """A Windows job object holding the tool and everything it starts. When Connect is closed hard, Windows ends
    them with it: a SteamCMD left behind would keep writing into the same folder the next run downloads to. Without
    one (Windows refused) the tool runs as before."""

    def __init__(self, process):
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.kernel.CreateJobObjectW.restype = wintypes.HANDLE
        self.kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        self.kernel.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        self.kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        self.kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self.kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        self.handle = self.kernel.CreateJobObjectW(None, None)
        if self.handle and not (self._ends_with_us(True) and self.kernel.AssignProcessToJobObject(
                self.handle, wintypes.HANDLE(int(process._handle)))):
            self.kernel.CloseHandle(self.handle)
            self.handle = None

    def _ends_with_us(self, on):
        limits = _JobLimits(LimitFlags=0x2000 if on else 0)   # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        return bool(self.kernel.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)))

    def end(self):
        """Stop the tool and everything it started, also what outlived the process that started it."""
        if self.handle:
            self.kernel.TerminateJobObject(self.handle, 1)

    def let_go(self):
        """The run is over: what the tool may have left running on purpose (its own update) goes on."""
        if self.handle:
            self._ends_with_us(False)
            self.kernel.CloseHandle(self.handle)
            self.handle = None


def run_tool(program, arguments, cancel, on_line, *, timeout=4 * 3600, silent_timeout=600, activity=None):
    """Run a tool until it ends: every line it prints goes to ``on_line``. ``activity()`` runs a few times a second
    and says True when it saw progress. A tool that prints nothing, makes no progress there and reads or writes no
    files for ``silent_timeout`` seconds is stopped (PrepareError.kind "stalled")."""
    check_cancel(cancel)
    try:
        process = subprocess.Popen([str(program), *arguments], cwd=program.parent, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as error:
        raise PrepareError("Windows couldn’t start Steam’s download tool. Restart your PC, then try "
                           "again.") from error
    try:
        leash = _Leash(process)
    except (OSError, AttributeError, TypeError, ValueError):
        leash = None
    working = _Work(process, min(15.0, silent_timeout / 4))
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
                latest = time.monotonic()
            if working():
                latest = max(latest, time.monotonic())
            now = time.monotonic()   # ``activity`` may have taken a while itself
            if now - start > timeout or now - latest > silent_timeout:
                error = PrepareError("Steam’s download tool stopped responding. Try again: the download goes on "
                                     "where it stopped.")
                if now - start <= timeout:
                    # No line and no progress (``activity`` said so) for ``silent_timeout``: a stall. The tool
                    # and everything it started is closed below; with_retries starts it again.
                    error.kind = "stalled"
                    log.warning("Steam's download tool made no progress for %d s; closing it (code P03)",
                                silent_timeout)
                raise error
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
                        raise PrepareError("Steam’s download tool didn’t finish. Try again: the download goes on "
                                           "where it stopped.") from error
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
            if leash is not None:
                leash.end()
            try:
                process.wait(timeout=8)
            except subprocess.TimeoutExpired as error:
                raise PrepareError("Windows couldn’t close Steam’s download tool. Restart your PC, then try "
                                   "again.") from error
        if leash is not None:
            leash.let_go()
        reader.join(timeout=2)
