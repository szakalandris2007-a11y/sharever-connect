"""Remove Sharever Connect and everything it created on this PC.

Public API (used by the Settings UI):

    plan(keep_worlds)            -> list[Item]        what would be removed, measured for real
    run(keep_worlds, progress)   -> list[StepResult]  do it, reporting every step honestly
    RemovalJob(keep_worlds, env=...).start()  run() off the UI thread (uninstall_qt.py)

Only things Connect itself owns are touched:
  * %LOCALAPPDATA%\\Sharever\\Connect (settings, device sign-in, command journal, logs)
  * the files Sharever Connect 0.2 kept in %LOCALAPPDATA%\\Sharever (LEGACY_FILES, by exact name)
  * %APPDATA%\\Sharever\\Network (Sharever Network identity key, local API token, netd logs)
  * Sharever-managed ARK server folders, identified by their sharever-install.json marker
    (only when the user also chose to delete world saves and server files)
  * Windows Firewall rules with "Sharever" in their name (Connect's "Sharever Connect ARK ...", the older
    "Sharever Connect Local ARK ...", Sharever Network's "Sharever Network") and the rules Windows itself
    created for a program inside Connect's folders (e.g. "sharever-netd" after its "Allow access" prompt)
  * a Windows "Run at sign-in" entry that starts Connect (Connect does not create one today)
  * Connect's notification identity (HKCU\\Software\\Classes\\AppUserModelId\\Sharever.Connect)
  * the per-user MSI installation, uninstalled by Windows Installer after Connect exits

Nothing is deleted outside those roots, and links/junctions are removed as links,
never followed. A running world is never force-stopped: removal is refused instead.
"""

import json
import logging
import os
import re
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .game_discovery import managed_marker_matches
from .local import Paths

log = logging.getLogger("sharever_connect.uninstall")

# Connect's rules ("Sharever Connect ARK <id> game|control", the legacy "Sharever Connect Local ARK <id>")
# and Sharever Network's "Sharever Network" all carry the product name. Windows names the rules it
# creates itself (its "Allow access" prompt) after the program, so those are matched by the program's
# folder instead (firewall_script).
FIREWALL_NAME = "Sharever"
DEVICE_FILES = ("device-v2.dpapi",)
JOURNAL_FILES = ("commands-v2.sqlite3", "commands-v2.sqlite3-wal", "commands-v2.sqlite3-shm",
                 "commands-v2.sqlite3-journal")
# Sharever Connect 0.2 kept these in %LOCALAPPDATA%\Sharever, next to today's Connect folder.
LEGACY_FILES = ("desktop-window.ini", "preferences.json", "tutorial-progress.json", "logs/managed-ark.log")
# What Connect knows about the worlds on this PC: which folder is which world, the packed saves it sent as
# host and the crew copies it keeps. They stay with the worlds (keep_worlds), so a Connect installed again
# finds them, and this PC can say again that it holds a world's newest save (0.4.8: a reinstall on the
# laptop lost TEST2's only save record with them). The MSI uninstall keeps the same (packaging/make-msi.py).
SAVE_KNOWLEDGE = ("ark-local-worlds.json", "world-access.dpapi", "handover")
DEVICES_PAGE = "sharever.app/link"   # the account part there lists this account's PCs
# plan() stops measuring folder sizes after this many seconds; the rest show no size.
MEASURE_SECONDS = 8.0
ERROR_CANCELLED = 1223   # the Windows (UAC) prompt was declined
PRODUCT_NAME = "Sharever Connect"
PUBLISHER = "Sharever"
_GUID = re.compile(r"\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}")
_CMD_UNSAFE = set('"%&^|<>!\r\n')


@dataclass(frozen=True)
class Item:
    label: str
    path: str          # "" for things that are not files (firewall rules, registry entries)
    kind: str          # credentials | journal | app_data | network | server | firewall | autostart | program
    size_bytes: int
    will_remove: bool


@dataclass(frozen=True)
class StepResult:
    step: str
    ok: bool | None    # None: scheduled to finish right after Connect closes
    detail: str


class UnsafePath(Exception):
    pass


class ElevationDeclined(Exception):
    """The Windows (UAC) prompt was declined or closed."""


# ---------------------------------------------------------------- file safety

def _is_link(path):
    """Symlinks and junctions (any reparse point) are links that must never be followed."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _check_inside(path, roots):
    path = Path(path)
    if not path.is_absolute() or len(path.parts) < 3:
        raise UnsafePath(f"Refusing to remove {path}")
    for part in [path, *path.parents]:
        if part.exists() and _is_link(part) and part != path:
            raise UnsafePath(f"{path} is reached through a link")
    if not any(path == root or path.is_relative_to(root) for root in roots):
        raise UnsafePath(f"{path} is outside the folders Connect owns")


def tree_size(path, deadline=None, *, exclude=()):
    """Bytes in path (file or folder), links and the ``exclude`` folders not followed; None once
    ``deadline`` (time.monotonic) passes.

    Sizes come from the folder listing itself (os.scandir caches them on Windows), so a 23 GB server
    folder with 150,000 files takes seconds, not minutes."""
    try:
        info = os.lstat(path)
    except OSError:
        return 0
    if _link_info(info):
        return 0
    if not stat.S_ISDIR(info.st_mode):
        return info.st_size
    skip = {os.path.normcase(os.fspath(folder)) for folder in exclude}
    total = 0
    stack = [os.fspath(path)]
    while stack:
        if deadline is not None and time.monotonic() >= deadline:
            return None
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if _link_info(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        if os.path.normcase(entry.path) not in skip:
                            stack.append(entry.path)
                    else:
                        total += info.st_size
        except OSError:
            continue
    return total


def _link_info(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def remove_tree(path, roots):
    """Delete path (file or folder) without following links. Returns the paths that could not be removed."""
    path = Path(path)
    _check_inside(path, roots)
    failed = []

    def remove(target):
        try:
            if _is_link(target):
                # Remove the link itself: rmdir for directory junctions/links, unlink otherwise.
                try:
                    os.rmdir(target)
                except OSError:
                    os.unlink(target)
            elif target.is_dir():
                with os.scandir(target) as entries:
                    children = [Path(entry.path) for entry in entries]
                for child in children:
                    remove(child)
                os.rmdir(target)
            elif target.exists():
                try:
                    os.unlink(target)
                except PermissionError:
                    os.chmod(target, stat.S_IWRITE)
                    os.unlink(target)
        except OSError:
            failed.append(target)

    if path.exists() or _is_link(path):
        remove(path)
    return failed


# ---------------------------------------------------------------- environment

class WindowsEnvironment:
    """Everything that touches this PC. Tests replace the Windows-specific parts."""

    def __init__(self, paths=None, *, hosting_active=None, network=None):
        """``network``: Sharever Network's folder. Defaults to %APPDATA%\\Sharever\\Network only for the
        real user folders (no ``paths`` given), so a test environment never reaches the real one."""
        if network is None and paths is None and os.environ.get("APPDATA"):
            network = Path(os.environ["APPDATA"]) / "Sharever" / "Network"
        self.paths = paths or Paths.for_user()
        self.network = Path(network) if network is not None else None
        self._hosting_active = hosting_active

    # Folders ---------------------------------------------------------------
    def connect_root(self):
        return self.paths.root

    def network_root(self):
        """Sharever Network's per-user folder (identity.json, api-token, netd logs), or None."""
        return self.network

    def managed_roots(self):
        """Sharever-managed server folders recorded by Connect, verified by their marker."""
        candidates = {self.paths.root / "hosting"}
        try:
            folders = json.loads((self.paths.state / "game-folders.json").read_text(encoding="utf-8"))
            if isinstance(folders.get("hosting"), str):
                candidates.add(Path(folders["hosting"]))
        except (OSError, ValueError, AttributeError):
            pass
        try:
            worlds = json.loads((self.paths.state / "ark-local-worlds.json").read_text(encoding="utf-8"))
            for world in worlds.get("worlds", []):
                if isinstance(world, dict) and isinstance(world.get("install"), str):
                    candidates.add(Path(world["install"]))
        except (OSError, ValueError, AttributeError):
            pass
        roots = []
        for candidate in candidates:
            if (candidate.is_absolute() and candidate.is_dir() and not _is_link(candidate)
                    and managed_marker_matches(candidate) and _not_a_steam_library(candidate)):
                roots.append(candidate)
        return sorted(roots)

    # Hosting ---------------------------------------------------------------
    def hosting_running(self):
        if self._hosting_active is not None and self._hosting_active() is not False:
            return True
        try:
            import psutil
        except ImportError:
            return False
        roots = self.managed_roots()
        for process in psutil.process_iter(["exe"], ad_value=None):
            exe = process.info.get("exe")
            if exe and any(Path(exe).is_relative_to(root) for root in roots):
                return True
        return False

    # Firewall --------------------------------------------------------------
    def program_folders(self):
        """Folders whose programs' firewall rules go too: the installed app (sharever-netd.exe lives in
        its "network" folder), Connect's and Sharever Network's data and the managed server folders."""
        folders = [self.connect_root(), *self.managed_roots()]
        if self.network is not None:
            folders.append(self.network)
        if getattr(sys, "frozen", False):
            folders.append(Path(sys.executable).parent)
        return folders

    def firewall_rules(self):
        """Display names of the rules removal deletes (an empty list when there are none).
        Raises RuntimeError when Windows Firewall can't be read."""
        output = _powershell(firewall_script(self.program_folders(), remove=False))
        return sorted({line.strip() for line in output.splitlines() if line.strip()})

    def remove_firewall_rules(self, names):
        """One Windows (UAC) prompt removes every rule firewall_rules lists. True when Windows reported
        success; raises ElevationDeclined when the prompt was declined."""
        script = firewall_script(self.program_folders(), remove=True)
        return _run_elevated(_powershell_exe(), ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                                 "-EncodedCommand", _encoded(script)]) == 0

    # Autostart ---------------------------------------------------------------
    def autostart_entries(self):
        if os.name != "nt":
            return []
        import winreg
        found = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
                index = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, index)
                    except OSError:
                        break
                    index += 1
                    if _starts_connect(str(value)):
                        found.append(name)
        except OSError:
            pass
        return found

    def remove_app_identity(self):
        """Forget the name and icon Windows shows on Connect's notifications."""
        from .app_identity import unregister

        return unregister()

    def remove_autostart(self, name):
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, name)

    # Installed program --------------------------------------------------------
    def msi_install(self):
        """(product code, install folder) of the per-user MSI, or None when Connect runs from source."""
        if os.name != "nt" or not getattr(sys, "frozen", False):
            return None
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                uninstall = winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall")
            except OSError:
                continue
            with uninstall:
                index = 0
                while True:
                    try:
                        code = winreg.EnumKey(uninstall, index)
                    except OSError:
                        break
                    index += 1
                    if not _GUID.fullmatch(code):
                        continue
                    try:
                        with winreg.OpenKey(uninstall, code) as entry:
                            name = winreg.QueryValueEx(entry, "DisplayName")[0]
                            publisher = winreg.QueryValueEx(entry, "Publisher")[0]
                    except OSError:
                        continue
                    if name == PRODUCT_NAME and publisher == PUBLISHER:
                        return code, Path(sys.executable).parent
        return None

    def schedule_after_exit(self, targets, product_code):
        """Let Windows finish what Connect cannot do while running (its own open files, the MSI).

        targets: ("tree" | "file" | "empty", path) — trees and files were already checked to lie
        inside Connect's folder; "empty" folders are removed only if nothing is left in them.
        """
        # Wait until this Connect has really exited (closing can take longer than a fixed pause: its
        # log and command journal stay open until then), then a moment more for Sharever Network.
        wait = f"Wait-Process -Id {os.getpid()} -Timeout 300 -ErrorAction SilentlyContinue"
        commands = [f'"{_powershell_exe()}" -NoProfile -NonInteractive -EncodedCommand {_encoded(wait)}',
                    "ping -n 3 127.0.0.1 >nul"]
        allowed = [self.connect_root(), *([self.network] if self.network is not None else []),
                   *legacy_paths(self.connect_root())]
        for kind, path in targets:
            if _CMD_UNSAFE & set(str(path)):
                return False
            if kind != "empty":
                _check_inside(path, allowed)
            commands.append({"tree": f'rd /s /q "{path}"', "file": f'del /f /q "{path}"',
                             "empty": f'rd "{path}"'}[kind] + " 2>nul")
        if product_code:
            # Wait for Windows Installer, then remove what it leaves: its own bookkeeping key and an
            # install folder that still holds files Windows Installer didn't put there.
            commands.append(f'start "" /wait msiexec.exe /x {product_code} /passive /norestart')
            commands.append(r'reg delete "HKCU\Software\Sharever" /f >nul 2>&1')
            install = _install_folder()
            if install is not None and not (_CMD_UNSAFE & set(str(install))):
                commands.append(f'rd /s /q "{install}" 2>nul')
        system = Path(os.environ["SystemRoot"]) / "System32"
        # CREATE_NO_WINDOW alone: with DETACHED_PROCESS Windows ignores it, and every console program the
        # script starts (ping, PowerShell) would open a window of its own.
        subprocess.Popen(f'"{system / "cmd.exe"}" /d /c "{" & ".join(commands)}"',
                         cwd=str(system), close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        return True


def _install_folder():
    """The installed app's folder (%LOCALAPPDATA%\\Sharever Connect), only when this is the installed app:
    frozen, named "Sharever Connect", directly in %LOCALAPPDATA%, with Connect's exe in it."""
    if not getattr(sys, "frozen", False) or not os.environ.get("LOCALAPPDATA"):
        return None
    folder = Path(sys.executable).parent
    if (folder.name != PRODUCT_NAME or folder.parent != Path(os.environ["LOCALAPPDATA"])
            or not (folder / f"{PRODUCT_NAME}.exe").is_file() or _is_link(folder)):
        return None
    return folder


def legacy_paths(root):
    """The Sharever Connect 0.2 files next to Connect's folder (``root`` is %LOCALAPPDATA%\\Sharever\\Connect)."""
    return [root.parent / name for name in LEGACY_FILES]


def _quote_ps(text):
    return "'" + str(text).replace("'", "''") + "'"


def firewall_script(folders, *, remove):
    """PowerShell that finds Sharever's firewall rules in the local (persistent) store: every rule with
    "Sharever" in its name, and every rule for a program inside ``folders`` (Windows creates those itself
    and names them after the program, e.g. "sharever-netd"). Lists their display names, or removes them."""
    prefixes = ", ".join(_quote_ps(str(folder).rstrip("\\/") + "\\") for folder in folders) or "@()"
    script = f"""$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$folders = @({prefixes})
$programs = @{{}}
foreach ($filter in @(Get-NetFirewallApplicationFilter -PolicyStore PersistentStore)) {{
    $program = [Environment]::ExpandEnvironmentVariables([string]$filter.Program)
    foreach ($folder in $folders) {{
        if ($program.StartsWith($folder, [StringComparison]::OrdinalIgnoreCase)) {{ $programs[$filter.InstanceID] = $true }}
    }}
}}
$rules = @(Get-NetFirewallRule -PolicyStore PersistentStore |
    Where-Object {{ $_.DisplayName -like {_quote_ps('*' + FIREWALL_NAME + '*')} -or $programs.ContainsKey($_.Name) }})
"""
    if remove:
        return script + "if ($rules.Count) { $rules | Remove-NetFirewallRule }\nexit 0\n"
    return script + "$rules | ForEach-Object { $_.DisplayName }\n"


def _powershell_exe():
    return Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def _encoded(script):
    import base64

    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def _powershell(script):
    """Run a script and return what it printed. Raises RuntimeError when PowerShell reports a failure."""
    result = subprocess.run([str(_powershell_exe()), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                             "-EncodedCommand", _encoded(script)],
                            stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=False,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise RuntimeError(f"PowerShell exited with {result.returncode}: "
                           + result.stderr.decode("utf-8", errors="replace").strip()[-500:])
    return result.stdout.decode("utf-8", errors="replace")


def _run_elevated(program, arguments, *, timeout=300):
    """Run program with one Windows (UAC) prompt, hidden, and return its exit code.
    Raises ElevationDeclined when the prompt is declined, RuntimeError when Windows can't start it."""
    import ctypes
    from ctypes import wintypes

    from .preparation_io import _ShellExecuteInfo

    ole = ctypes.windll.ole32
    initialized = ole.CoInitializeEx(None, 0x2 | 0x4) in (0, 1)   # apartment-threaded, no OLE1 DDE
    try:
        user = ctypes.windll.user32
        owner = user.GetForegroundWindow()
        process_id = wintypes.DWORD()
        user.GetWindowThreadProcessId(owner, ctypes.byref(process_id))
        launch = _ShellExecuteInfo(cbSize=ctypes.sizeof(_ShellExecuteInfo), fMask=0x40 | 0x100 | 0x400,
                                   hwnd=owner if process_id.value == os.getpid() else None,
                                   lpVerb="runas", lpFile=str(program),
                                   lpParameters=subprocess.list2cmdline(arguments),
                                   lpDirectory=str(Path(program).parent), nShow=0)
        shell = ctypes.WinDLL("shell32", use_last_error=True)
        if not shell.ShellExecuteExW(ctypes.byref(launch)) or not launch.hProcess:
            error = ctypes.get_last_error()
            if error == ERROR_CANCELLED:
                raise ElevationDeclined()
            raise RuntimeError(f"Windows didn't start {Path(program).name} (error {error}).")
    finally:
        if initialized:
            ole.CoUninitialize()
    kernel = ctypes.windll.kernel32
    process = ctypes.c_void_p(launch.hProcess)
    try:
        if kernel.WaitForSingleObject(process, int(timeout * 1000)) != 0:
            raise RuntimeError(f"{Path(program).name} didn't finish in time.")
        outcome = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(process, ctypes.byref(outcome)):
            raise RuntimeError(f"Windows couldn't report how {Path(program).name} ended.")
        return outcome.value
    finally:
        kernel.CloseHandle(process)


def _starts_connect(command):
    lowered = command.casefold()
    return "sharever connect.exe" in lowered or "-m sharever_connect" in lowered


def _not_a_steam_library(folder):
    return not (folder / "steamapps").exists() and not (folder / "steam.exe").exists() and len(folder.parts) > 2


# ---------------------------------------------------------------- plan and run

def _owned_roots(env):
    network = env.network_root()
    return [env.connect_root(), *env.managed_roots(), *([network] if network is not None else [])]


def plan(keep_worlds, *, env=None, seconds=MEASURE_SECONDS):
    """Folder sizes are measured for at most ``seconds`` in all: one that isn't done by then is listed
    with size 0 (the dialog shows no size) instead of keeping the Remove button waiting."""
    env = env or WindowsEnvironment()
    deadline = time.monotonic() + seconds

    def size(path, *, skip=()):
        return tree_size(path, deadline, exclude=skip) or 0

    root = env.connect_root()
    managed = env.managed_roots()
    inside = [folder for folder in managed if folder.is_relative_to(root)]
    items = []
    for name in DEVICE_FILES:
        path = root / "state" / name
        if path.exists():
            items.append(Item("Device sign-in for this PC", str(path), "credentials", size(path), True))
    for name in JOURNAL_FILES:
        path = root / "state" / name
        if path.exists():
            items.append(Item("Command history", str(path), "journal", size(path), True))
    if root.exists():
        knowledge = [root / "state" / name for name in SAVE_KNOWLEDGE] if keep_worlds else []
        rest = size(root, skip=inside + knowledge)
        rest = max(rest - sum(item.size_bytes for item in items), 0) if rest else 0
        items.append(Item("Connect settings and logs" if keep_worlds else "Connect settings, world list and logs",
                          str(root), "app_data", rest, True))
    legacy = [path for path in legacy_paths(root) if path.is_file()]
    if legacy:
        items.append(Item("Settings from an older Sharever Connect", str(root.parent), "app_data",
                          sum(size(path) for path in legacy), True))
    network = env.network_root()
    if network is not None and network.exists():
        items.append(Item("Sharever Network key, token and logs", str(network), "network", size(network), True))
    for folder in managed:
        items.append(Item("ARK server files and world saves", str(folder), "server", size(folder),
                          not keep_worlds))
    try:
        rules = env.firewall_rules()
    except Exception:  # noqa: BLE001 - removal checks again and reports it
        log.warning("Couldn't list Sharever firewall rules", exc_info=True)
        rules = []
    for rule in rules:
        items.append(Item(f"Windows Firewall rule “{rule}”", "", "firewall", 0, True))
    for entry in env.autostart_entries():
        items.append(Item(f"Start at sign-in entry “{entry}”", "", "autostart", 0, True))
    installed = env.msi_install()
    if installed is not None:
        items.append(Item("Sharever Connect app", str(installed[1]), "program", size(installed[1]), True))
    return items


_BEFORE_REMOVAL = []   # weak references to callbacks (on_before_removal)


def on_before_removal(callback):
    """Run ``callback()`` once nothing blocks a removal, before anything is deleted. Held weakly:
    a bound method goes away with its object."""
    import weakref

    try:
        reference = weakref.WeakMethod(callback)
    except TypeError:
        reference = weakref.ref(callback)
    _BEFORE_REMOVAL.append(reference)


DEVICE_FORGOTTEN = "device_forgotten"   # a before_removal callback's answer: this PC left the account


def before_removal():
    """Every registered ``on_before_removal`` callback that is still alive, in order. Returns what they
    answered (DEVICE_FORGOTTEN when sharever.app removed this PC from the account)."""
    answers = []
    for reference in list(_BEFORE_REMOVAL):
        callback = reference()
        if callback is None:
            _BEFORE_REMOVAL.remove(reference)
            continue
        try:
            answers.append(callback())
        except Exception:  # noqa: BLE001 - removal goes on; leftovers are reported per step
            pass
    return answers


def __getattr__(name):
    if name == "RemovalJob":  # Qt is imported only when the UI asks for the worker
        from .uninstall_qt import RemovalJob

        return RemovalJob
    raise AttributeError(name)


def run(keep_worlds, progress=None, *, env=None, before_removal=None):
    """``before_removal()`` runs once nothing blocks the removal, before anything is deleted (Connect
    stops Sharever Network there, so a world copy isn't cut off midway and reported as failed)."""
    env = env or WindowsEnvironment()
    report = progress or (lambda result: None)
    results = []

    def done(step, ok, detail):
        result = StepResult(step, ok, detail)
        results.append(result)
        report(result)
        return result

    # 1. Never remove anything underneath a running world.
    try:
        running = env.hosting_running()
    except Exception:  # noqa: BLE001 - unknown state must block, never proceed
        running = True
    if running:
        done("hosting", False, "A world is running or its state is unknown. Use Save and stop, then try again. "
                               "Nothing was removed.")
        return results
    done("hosting", True, "No world is running.")
    forgotten = False
    if before_removal is not None:
        try:
            forgotten = DEVICE_FORGOTTEN in (before_removal() or ())
        except Exception:  # noqa: BLE001 - removal goes on; leftovers are reported per step
            pass
    # Without it, a later install links this PC again as a second PC of the account.
    account = ("It was also removed from your Sharever account." if forgotten else
               f"Also remove the PC at {DEVICES_PAGE}, or it shows twice after you install Connect again.")

    root = env.connect_root()
    roots = _owned_roots(env)

    # 2. Forget this PC's Sharever sign-in and command journal. A file Connect still holds open (the
    #    journal, if its owner couldn't close it) is deleted right after Connect closes.
    deferred = []
    for name in (*DEVICE_FILES, *JOURNAL_FILES):
        deferred += [("file", path) for path in remove_tree(root / "state" / name, roots)]
    if deferred:
        done("device", None, f"This PC’s Sharever sign-in will be deleted right after Connect closes. {account}")
    else:
        done("device", True, f"This PC’s Sharever sign-in was deleted. {account}")

    # 3. Sharever firewall rules: one Windows prompt removes them all.
    rules = []
    try:
        rules = env.firewall_rules()
        if not rules:
            done("firewall", True, "No Sharever firewall rules were found.")
        elif env.remove_firewall_rules(rules) and not env.firewall_rules():
            done("firewall", True, f"Removed {len(rules)} Sharever firewall rule(s).")
        else:
            done("firewall", False, "Windows didn’t remove the Sharever firewall rules. You can remove them in "
                                    f"Windows Defender Firewall: {', '.join(rules)}.")
    except ElevationDeclined:
        done("firewall", False, "The Windows prompt was declined, so the Sharever firewall rules stay. Run Remove "
                                "again and choose Yes, or remove them in Windows Defender Firewall: "
                                f"{', '.join(rules)}.")
    except Exception:  # noqa: BLE001 - reported per step; the details go to the log
        log.exception("Firewall clean-up failed")
        done("firewall", False, "Connect couldn’t check Windows Firewall for Sharever rules"
                                + (f": {', '.join(rules)}." if rules else ". ")
                                + "You can remove rules with “Sharever” in their name in Windows Defender Firewall.")

    # 4. Start-at-sign-in entries that launch Connect.
    try:
        entries = env.autostart_entries()
        for entry in entries:
            env.remove_autostart(entry)
        left = env.autostart_entries()
        if left:
            done("autostart", False, "Couldn’t remove the start-at-sign-in entry: " + ", ".join(left))
        else:
            done("autostart", True, "Removed the start-at-sign-in entry." if entries else
                 "Connect wasn’t set to start at sign-in.")
    except OSError:
        done("autostart", False, "Connect couldn’t check the start-at-sign-in settings.")

    remove_identity = getattr(env, "remove_app_identity", None)
    if callable(remove_identity):
        try:
            remove_identity()
        except OSError:
            pass  # only the notification name; Windows drops it with the app

    # 5. Server files (only when asked), then Connect's own data.
    managed = env.managed_roots()
    kept = ([folder for folder in managed] + [root / "state" / name for name in SAVE_KNOWLEDGE
                                               if (root / "state" / name).exists()]) if keep_worlds else []
    if not keep_worlds:
        problems = []
        for folder in managed:
            problems += remove_tree(folder, roots)
        if problems:
            done("servers", False, f"{len(problems)} server file(s) couldn’t be deleted, for example {problems[0]}.")
        else:
            done("servers", True, f"Deleted {len(managed)} Sharever server folder(s)." if managed else
                 "There were no Sharever server folders.")
    elif managed:
        done("servers", True, "World saves and server files were kept in: " + "; ".join(map(str, managed))
             + ". Connect’s list of your worlds and their save copies stay too, so installing Connect again "
               "finds them.")

    # Connect's own log and lock files stay open while it runs; those finish after exit. The files
    # Connect 0.2 kept next to its folder go too, so nothing of Sharever is left in %LOCALAPPDATA%.
    later = []
    existed = root.exists()
    if existed:
        for child in list(_children_except(root, kept)):
            if remove_tree(child, roots):
                later.append(("file" if child.is_file() else "tree", child))
    legacy = legacy_paths(root)
    for path in legacy:
        if path.is_file() and remove_tree(path, legacy):
            later.append(("file", path))
    folders = ([] if kept else [root]) + sorted({path.parent for path in legacy} - {root.parent}) + [root.parent]
    if later or deferred:
        deferred += later + [("empty", folder) for folder in folders]
    else:
        for folder in folders:
            _remove_empty(folder)
    if later:
        done("app_data", None, "Connect’s settings and world list were removed. Its own open log and lock files "
                               "will be deleted right after Connect closes.")
    elif existed:
        done("app_data", True, "Connect’s settings, world list and logs were removed.")
    else:
        done("app_data", True, "Connect’s settings were already gone.")

    # Sharever Network's identity and logs; a running netd keeps its log open until Connect exits.
    network = env.network_root()
    if network is not None and network.exists():
        leftover = []
        for child in list(_children_except(network, [])):
            if remove_tree(child, roots):
                leftover.append(("file" if child.is_file() else "tree", child))
        if leftover:
            deferred += [*leftover, ("empty", network), ("empty", network.parent)]
            done("network", None, "Sharever Network’s key and token were removed. Its open log will be deleted "
                                  "right after Connect closes.")
        else:
            _remove_empty(network)
            _remove_empty(network.parent)
            done("network", True, "Sharever Network’s key, token and logs were removed.")
    else:
        done("network", True, "There was no Sharever Network data.")

    # 6. The installed app is removed by Windows Installer once Connect has exited.
    installed = env.msi_install()
    if installed is not None or deferred:
        try:
            scheduled = env.schedule_after_exit(deferred, installed[0] if installed else None)
        except OSError:
            scheduled = False
        if not scheduled:
            done("program", False, "Connect couldn’t start the final clean-up. After it closes, delete "
                                   f"{root} and uninstall “Sharever Connect” in Windows Settings → Apps.")
        elif installed is not None:
            done("program", None, "Windows will uninstall the Sharever Connect app after Connect closes.")
        else:
            done("program", True, "Connect is running from source; there is no installed app to remove.")
    else:
        done("program", True, "Connect is running from source; there is no installed app to remove.")
    return results


def _remove_empty(folder):
    """Remove folder only if it is empty. True when gone, False when it still has content."""
    try:
        os.rmdir(folder)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _children_except(folder, kept):
    with os.scandir(folder) as entries:
        for entry in entries:
            child = Path(entry.path)
            if any(child == keep or keep.is_relative_to(child) for keep in kept):
                if child not in kept:
                    yield from _children_except(child, kept)
                continue
            yield child
