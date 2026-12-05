"""Remove Sharever Connect and everything it created on this PC.

Public API (used by the Settings UI):

    plan(keep_worlds)            -> list[Item]        what would be removed, measured for real
    run(keep_worlds, progress)   -> list[StepResult]  do it, reporting every step honestly

Only things Connect itself owns are touched:
  * %LOCALAPPDATA%\\Sharever\\Connect (settings, device sign-in, command journal, logs)
  * %APPDATA%\\Sharever\\Network (Sharever Network identity key, local API token, netd logs)
  * Sharever-managed ARK server folders, identified by their sharever-install.json marker
    (only when the user also chose to delete world saves and server files)
  * Windows Firewall rules named "Sharever Connect ARK ..." (and the older "Sharever Connect Local ARK ...")
    and Sharever Network's "Sharever Network" rule
  * a Windows "Run at sign-in" entry that starts Connect (Connect does not create one today)
  * the per-user MSI installation, uninstalled by Windows Installer after Connect exits

Nothing is deleted outside those roots, and links/junctions are removed as links,
never followed. A running world is never force-stopped: removal is refused instead.
"""

import json
import os
import re
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from .game_discovery import managed_marker_matches
from .local import Paths

# Matches "Sharever Connect ARK <id> game|control" and the legacy "Sharever Connect Local ARK <id>".
FIREWALL_PREFIXES = ("Sharever Connect ARK ", "Sharever Connect Local ARK ")
# Sharever Network's own rule (network_firewall.RULE) has an exact name.
NETWORK_RULE = "Sharever Network"
_FIREWALL_MATCH = " -or ".join([*(f"$_.DisplayName -like '{prefix}*'" for prefix in FIREWALL_PREFIXES),
                                f"$_.DisplayName -eq '{NETWORK_RULE}'"])
DEVICE_FILES = ("device-v2.dpapi",)
JOURNAL_FILES = ("commands-v2.sqlite3", "commands-v2.sqlite3-wal", "commands-v2.sqlite3-shm",
                 "commands-v2.sqlite3-journal")
DEVICES_PAGE = "sharever.app/app/devices"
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


def tree_size(path):
    total = 0
    stack = [Path(path)]
    while stack:
        current = stack.pop()
        try:
            if _is_link(current):
                continue
            if current.is_dir():
                with os.scandir(current) as entries:
                    stack.extend(Path(entry.path) for entry in entries)
            elif current.exists():
                total += current.stat().st_size
        except OSError:
            continue
    return total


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
    def firewall_rules(self):
        output = _powershell(
            "Get-NetFirewallRule -PolicyStore PersistentStore -ErrorAction SilentlyContinue | "
            f"Where-Object {{ {_FIREWALL_MATCH} }} | ForEach-Object DisplayName")
        return sorted({line.strip() for line in output.splitlines()
                       if line.strip().startswith(FIREWALL_PREFIXES) or line.strip() == NETWORK_RULE})

    def remove_firewall_rules(self, names):
        """One Windows (UAC) prompt removes every rule with Connect's own prefix."""
        from .preparation_io import run_setup, system_tool
        script = (f"Get-NetFirewallRule -PolicyStore PersistentStore | Where-Object {{ {_FIREWALL_MATCH} }} "
                  "| Remove-NetFirewallRule")
        powershell = system_tool("WindowsPowerShell/v1.0/powershell.exe")
        return run_setup(powershell, ["-NoProfile", "-NonInteractive", "-Command", script], Event(), show=0) == 0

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
        commands = ["ping -n 4 127.0.0.1 >nul"]
        for kind, path in targets:
            if _CMD_UNSAFE & set(str(path)):
                return False
            if kind != "empty":
                _check_inside(path, [self.connect_root(), *([self.network] if self.network is not None else [])])
            commands.append({"tree": f'rd /s /q "{path}"', "file": f'del /f /q "{path}"',
                             "empty": f'rd "{path}"'}[kind] + " 2>nul")
        if product_code:
            commands.append(f"msiexec.exe /x {product_code} /passive")
        system = Path(os.environ["SystemRoot"]) / "System32"
        subprocess.Popen(f'"{system / "cmd.exe"}" /d /c "{" & ".join(commands)}"',
                         cwd=str(system), close_fds=True,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW)
        return True


def _powershell(script):
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, timeout=30, check=False,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return result.stdout.decode("utf-8", errors="replace")


def _starts_connect(command):
    lowered = command.casefold()
    return "sharever connect.exe" in lowered or "-m sharever_connect" in lowered


def _not_a_steam_library(folder):
    return not (folder / "steamapps").exists() and not (folder / "steam.exe").exists() and len(folder.parts) > 2


# ---------------------------------------------------------------- plan and run

def _owned_roots(env):
    network = env.network_root()
    return [env.connect_root(), *env.managed_roots(), *([network] if network is not None else [])]


def plan(keep_worlds, *, env=None):
    env = env or WindowsEnvironment()
    root = env.connect_root()
    managed = env.managed_roots()
    inside = [folder for folder in managed if folder.is_relative_to(root)]
    items = []
    for name in DEVICE_FILES:
        path = root / "state" / name
        if path.exists():
            items.append(Item("Device sign-in for this PC", str(path), "credentials", tree_size(path), True))
    for name in JOURNAL_FILES:
        path = root / "state" / name
        if path.exists():
            items.append(Item("Command history", str(path), "journal", tree_size(path), True))
    if root.exists():
        size = tree_size(root) - sum(item.size_bytes for item in items) - sum(tree_size(folder) for folder in inside)
        items.append(Item("Connect settings, world list and logs", str(root), "app_data", max(size, 0), True))
    network = env.network_root()
    if network is not None and network.exists():
        items.append(Item("Sharever Network key, token and logs", str(network), "network", tree_size(network), True))
    for folder in managed:
        items.append(Item("ARK server files and world saves", str(folder), "server", tree_size(folder),
                          not keep_worlds))
    for rule in env.firewall_rules():
        items.append(Item(f"Windows Firewall rule “{rule}”", "", "firewall", 0, True))
    for entry in env.autostart_entries():
        items.append(Item(f"Start at sign-in entry “{entry}”", "", "autostart", 0, True))
    installed = env.msi_install()
    if installed is not None:
        items.append(Item("Sharever Connect app", str(installed[1]), "program", tree_size(installed[1]), True))
    return items


def run(keep_worlds, progress=None, *, env=None):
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

    root = env.connect_root()
    roots = _owned_roots(env)

    # 2. Forget this PC's Sharever sign-in and command journal.
    failed = []
    for name in (*DEVICE_FILES, *JOURNAL_FILES):
        failed += remove_tree(root / "state" / name, roots)
    if failed:
        done("device", False, "Connect couldn’t delete its saved sign-in. Close Connect and remove "
                              f"{root} manually. Also remove this PC at {DEVICES_PAGE}.")
    else:
        done("device", True, f"This PC’s Sharever sign-in was deleted. Also remove the PC at {DEVICES_PAGE}.")

    # 3. Firewall rules Connect created (matched by its own name prefix only).
    try:
        rules = env.firewall_rules()
        if not rules:
            done("firewall", True, "No Sharever firewall rules were found.")
        elif env.remove_firewall_rules(rules) and not env.firewall_rules():
            done("firewall", True, f"Removed {len(rules)} Sharever firewall rule(s).")
        else:
            done("firewall", False, "Windows didn’t remove the Sharever firewall rules (the prompt may have been "
                                    f"declined). You can remove them in Windows Defender Firewall: "
                                    f"{', '.join(rules)}.")
    except Exception:  # noqa: BLE001
        done("firewall", False, "Connect couldn’t check Windows Firewall for Sharever rules.")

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

    # 5. Server files (only when asked), then Connect's own data.
    managed = env.managed_roots()
    kept = [folder for folder in managed] if keep_worlds else []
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
        done("servers", True, "World saves and server files were kept in: " + "; ".join(map(str, managed)))

    # Connect's own log and lock files stay open while it runs; those finish after exit.
    deferred = []
    if root.exists():
        for child in list(_children_except(root, kept)):
            if remove_tree(child, roots):
                deferred.append(("file" if child.is_file() else "tree", child))
        if not kept:
            deferred += [("empty", root), ("empty", root.parent)]
            if not any(kind != "empty" for kind, _ in deferred):
                deferred = [] if _remove_empty(root) and _remove_empty(root.parent) is not None else deferred
        if any(kind != "empty" for kind, _ in deferred):
            done("app_data", None, "Connect’s settings and world list were removed. Its own open log and lock files "
                                   "will be deleted right after Connect closes.")
        else:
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
