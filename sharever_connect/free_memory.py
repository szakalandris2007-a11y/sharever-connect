"""Free up memory: which open programs Connect may offer to close, and closing them the way the X in the corner does
(0.5.4). No Qt and no Windows calls here: ``system`` (free_memory_windows.Windows) makes them, the tests give a fake.

Closing the wrong program can cost someone their work or stop a running server, so a program is listed only when
every rule below lets it, and anything that can't be read is left out. ``close`` reads everything again first and
asks only windows that were shown, that still belong to the same process (pid and start time) and that would still be
listed now. Nothing here ends a program by force.

Window titles are never read. Program names stay on the screen: the log has counts only.
"""

import logging
import ntpath
import re
import threading
from dataclasses import dataclass, field, replace

log = logging.getLogger(__name__)

MOST = 12                  # programs in one list
SMALLEST = 100 * 1024**2   # less than this isn't worth closing anything for
ASKING_AFTER = 15          # seconds until a program that is still open probably waits for an answer
NAME_LENGTH = 80


# What ``system`` hands over --------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Proc:
    pid: int
    parent: int = 0
    name: str = ""             # the file's name, known for every process
    path: str = ""             # "" when this user may not read the process
    started: int = 0           # Windows' creation time; with the pid it names one process for good
    memory: int | None = None  # bytes
    session: int | None = None


@dataclass(frozen=True)
class Window:
    handle: int
    pid: int
    kind: str = ""             # the window's class


@dataclass(frozen=True)
class Owner:
    same_user: bool
    elevated: bool             # as administrator, or out of a normal program's reach
    assistive: bool = False    # may drive other programs (UIAccess): screen readers, on-screen keyboards


@dataclass(frozen=True)
class About:
    description: str = ""
    company: str = ""
    product: str = ""


# What the UI gets --------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Target:
    window: int
    pid: int
    started: int


@dataclass(frozen=True)
class Program:
    key: str                   # the exe's path, folded: one row per program
    path: str = field(repr=False)
    name: str = field(repr=False)
    memory: int                # bytes, the program and its processes together
    targets: tuple             # Target per window
    count: int = 1             # processes

    @property
    def processes(self):
        """The processes that own its windows, as (pid, started)."""
        return frozenset((target.pid, target.started) for target in self.targets)


@dataclass(frozen=True)
class Reading:
    programs: tuple = ()       # what a new list shows: the biggest first, at most MOST
    allowed: tuple = ()        # every program the rules let through (a list on screen keeps its rows by it)
    free: int = 0              # bytes free now
    total: int = 0
    left_out: int = 0          # open programs a rule keeps out (for the log)


CLOSED, OPEN, IN_BACKGROUND, LEFT_ALONE = "closed", "open", "background", "left"


@dataclass(frozen=True)
class Closing:
    """What ``close`` did: the programs, and those of them that were asked (the rest was left alone)."""
    programs: tuple = ()
    asked: frozenset = frozenset()   # keys


# The rules -----------------------------------------------------------------------------------------------------------------
def _names(words):
    return frozenset(f"{word}.exe" for word in words.split())


# Programs that show or run a job someone may be waiting for
SHELLS = _names("cmd powershell pwsh powershell_ise windowsterminal wt openconsole conhost bash sh zsh wsl wslhost "
                "wslrelay mintty git-bash git-cmd msys2 alacritty wezterm wezterm-gui hyper tabby conemu conemu64 "
                "conemuc conemuc64 cmder putty kitty mobaxterm securecrt termius warp ssh plink nu fish claude codex")
INTERPRETERS = _names("python pythonw py pyw node java javaw ruby rubyw perl php deno bun dotnet cargo go ffmpeg "
                      "msbuild gradle rclone robocopy tsx")
JOBS = SHELLS | INTERPRETERS
# A game server or its download
SERVERS = _names("steamcmd")
BROWSERS = _names("chrome msedge firefox brave opera opera_gx vivaldi librewolf waterfox floorp zen arc chromium")
WEB_PART = "msedgewebview2.exe"
WINDOWS_PARTS = _names("explorer applicationframehost systemsettings shellexperiencehost startmenuexperiencehost "
                       "searchhost searchapp searchui textinputhost lockapp taskmgr dwm sihost widgets "
                       "phoneexperiencehost mmc regedit msiexec consent securityhealthsystray")
STEAM = _names("gameoverlayui gameoverlayui64 streaming_client vrserver vrmonitor vrcompositor vrdashboard")
SECURITY = _names("msmpeng msseces mbam mbamtray avastui avgui avp avpui egui bdagent bdwtxag seccenter mcuicnt "
                  "mcshield norton nortonui nsbu sophosui avira wrsa zatray zlclient totalav 360tray 360safe "
                  "adguard glasswire simplewall")
ASSISTIVE = _names("nvda nvda_slave nvda_uiaccess jfw fsreader fusion zoomtext zt magnify narrator osk natspeak "
                   "dragonbar talon supernova livecaptions voiceaccess tabtip autohotkey autohotkey32 autohotkey64 "
                   "autohotkeyu64 autohotkeyux")
REMOTE = _names("teamviewer anydesk rustdesk parsec parsecd mstsc msrdc msrdcw vncviewer tvnviewer winvnc "
                "remoting_desktop remoting_host sunshine moonlight nxplayer nxclient splashtop strwinclt srmanager "
                "logmein supremo dwagent aeroadmin getscreen quickassist screenconnect ultraviewer "
                "ultraviewer_desktop aa_v3 remotedesktopmanager steamlink")
VIRTUAL = _names("vmware vmplayer vmware-vmx vmconnect virtualbox virtualboxvm qemu-system-x86_64 vmwp vmmem")
NETWORK = _names("tailscale-ipn tailscale zerotier_desktop_ui zerotier-one wireguard openvpn openvpn-gui "
                 "openvpnconnect hamachi hamachi-2-ui rvrvpngui radminvpn nordvpn protonvpn surfshark "
                 "expressvpn playit ngrok cloudflared")   # the rest by "VPN" in their own words
DRIVERS = _names("nvcplui nvcontainer nvidia radeonsoftware amdrsserv rsservcmd cncmd igfxem arccontrol "
                 "intelgraphicssoftware msiafterburner rtss rthdvcpl ravcpl64")

CONSOLE_WINDOWS = frozenset(("consolewindowclass", "pseudoconsolewindow", "cascadia_hosting_window_class",
                             "mintty", "virtualconsoleclass"))
STORE_WINDOWS = frozenset(("windows.ui.core.corewindow", "applicationframewindow"))

# Words in a program's own description, company or product (whole words), for the names nobody can list completely
_ABOUT = {kind: re.compile(r"(?<!\w)(?:" + words + r")(?!\w)", re.IGNORECASE) for kind, words in {
    "connect": r"sharever",
    "steam": r"valve(?: corp(?:oration)?)?|steam client|steam",
    "ark": r"studio wildcard|wildcard properties|battleye|ark(?::)? survival (?:evolved|ascended)|ark server",
    "security": r"kaspersky|eset|avast|avg|gen digital|norton(?:lifelock)?|symantec|mcafee|trellix|bitdefender|sophos"
                r"|trend micro|malwarebytes|f-secure|withsecure|panda security|avira|crowdstrike|sentinelone"
                r"|sentinel labs|comodo|xcitium|check point|zonealarm|webroot|g data|doctor web|dr\.?web|emsisoft"
                r"|cylance|palo alto networks|fortinet|qihoo|360\.cn|360 total security|quick heal|k7 computing"
                r"|totalav|adaware|spybot|safer-networking|antivirus|anti-virus|anti-malware|internet security"
                r"|endpoint security|firewall|microsoft defender|windows defender|windows security",
    "assistive": r"nv access|nvda|freedom scientific|vispero|dolphin computer access|ai squared|zoomtext|nuance"
                 r"|tobii|smartbox|screen reader|screen magnifier|accessibility",
    "remote": r"teamviewer|anydesk|rustdesk|parsec|splashtop|logmein|goto resolve|connectwise|screenconnect"
              r"|realvnc|tightvnc|ultravnc|tigervnc|vnc|nomachine|remote desktop|remote control|remote support",
    "job": r"anthropic|command prompt|powershell|terminal|console window host|installer|setup|uninstaller|updater"
           r"|backup|virtual machine|virtualbox|vmware|hypervisor|docker",
    "server": r"server",
    "network": r"vpn|tailscale|zerotier|wireguard|hamachi",
    "driver": r"nvidia(?: corporation)?|advanced micro devices|intel(?:\(r\))?(?: corporation)?|realtek"
              r"|graphics (?:driver|command center|software)",
}.items()}
_SETUP_NAME = re.compile(r"(?:setup|install|unins\d*|updater?)(?![a-z])|^unins|^docker|^vmware|^virtualbox")


def fold(path):
    """A path to compare: one spelling, small letters."""
    return ntpath.normpath(path).casefold() if path else ""


def inside(path, folder):
    """Is folded ``path`` in folded ``folder``?"""
    return bool(folder) and path.startswith(folder.rstrip("\\") + "\\")


def by_name(name):
    """The rule a file's name alone decides ("ark", "steam", "job", …), or "". Known for every process, also those
    this user can't read."""
    name = name.casefold()
    joined = re.sub(r"[\s_.\-]", "", name.removesuffix(".exe"))
    if name.startswith("sharever"):
        return "connect"
    if name in SERVERS:
        return "server"
    if joined.startswith(("shootergame", "arkascended", "arkserver", "battleye", "beservice")) or "arkserver" in joined:
        return "ark"
    if name.startswith("steam") or name in STEAM:
        return "steam"
    if name in JOBS or name.startswith(("python", "claude")) or _SETUP_NAME.search(name.removesuffix(".exe")):
        return "job"
    if name in VIRTUAL:
        return "job"
    if "server" in joined:
        return "server"
    for kind, names in (("windows", WINDOWS_PARTS), ("security", SECURITY), ("assistive", ASSISTIVE),
                        ("remote", REMOTE), ("network", NETWORK), ("driver", DRIVERS)):
        if name in names:
            return kind
    return ""


def by_path(path, windows_folder, own_folder="", protect=()):
    """The rule a folded path decides, or ""."""
    if not path or not re.match(r"[a-z]:\\", path):   # a network share or something odd: not read, not listed
        return "unreadable"
    if inside(path, windows_folder) or "\\windows defender" in path or "\\microsoft shared\\ink\\" in path:
        return "windows"
    package = path.partition("\\windowsapps\\")[2]
    if package.startswith(("microsoft.windows", "microsoftwindows.", "microsoft.sechealthui", "microsoft.powershell",
                           "microsoft.desktopappinstaller", "microsoft.windowsterminal")):
        return "windows"
    if inside(path, own_folder):
        return "connect"
    if any(inside(path, folder) for folder in protect):
        return "protected"
    if "\\shootergame\\binaries\\" in path or "\\steamapps\\common\\ark" in path or "\\battleye\\" in path:
        return "ark"
    if "\\steamcmd\\" in path:
        return "server"
    if "\\anthropic" in path or "\\claude\\" in path:
        return "job"
    return ""


def by_about(about):
    """The rule a file's own words decide, or "". ``about`` None: the file can't be read."""
    if about is None:
        return "unreadable"
    product = about.product.casefold()
    if "windows" in product and "operating system" in product:
        return "windows"
    words = " | ".join((about.description, about.company, about.product))
    return next((kind for kind, found in _ABOUT.items() if found.search(words)), "")


def shown_name(about, path):
    """What the program calls itself, as one clean line; else its file's name without .exe."""
    for text in (about.description if about else "", ntpath.splitext(ntpath.basename(path))[0]):
        text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
        if text:
            return text if len(text) <= NAME_LENGTH else text[:NAME_LENGTH - 1].rstrip() + "…"
    return "Program"


class _Family:
    """Who started whom, from one list of processes."""

    def __init__(self, processes):
        self.by_pid = {process.pid: process for process in processes}

    def parent(self, process):
        found = self.by_pid.get(process.parent) if process.parent and process.parent != process.pid else None
        # A pid is used again after its process ends: a "parent" that started later never started this one
        if found is None or found.started and process.started and found.started > process.started:
            return None
        return found

    def ancestors(self, process):
        seen, found = {process.pid}, []
        parent = self.parent(process)
        while parent is not None and parent.pid not in seen:
            seen.add(parent.pid)
            found.append(parent)
            parent = self.parent(parent)
        return found


    def web_parts(self, pids):
        """The WebView2 processes these started: a Teams or WhatsApp keeps most of its memory in them, and they end
        with it."""
        return [process for process in self.by_pid.values() if process.name.casefold() == WEB_PART
                and any(parent.pid in pids for parent in self.ancestors(process))]


class FreeMemory:
    """Reads the open programs, asks the chosen ones to close and says how that went. Every method except
    ``supported`` can take a moment: never on the UI thread."""

    def __init__(self, system=None, protect=()):
        """``protect``: more folders whose programs are never listed (where Connect keeps the server files)."""
        self._system = system
        self.protect = tuple(fold(str(folder)) for folder in protect if folder)
        self._lock = threading.Lock()

    @staticmethod
    def supported():
        import os
        import sys
        return os.name == "nt" and sys.maxsize > 2**32

    @property
    def system(self):
        if self._system is None:
            from .free_memory_windows import Windows
            self._system = Windows()
        return self._system

    # Reading -------------------------------------------------------------------------------------------------------
    def read(self):
        """The programs Connect may offer now, the biggest first."""
        with self._lock:
            programs, left_out = self._look()
            free, total = self.system.memory()
        listed = sorted((program for program in programs if program.memory >= SMALLEST),
                        key=lambda program: (-program.memory, program.name.casefold(), program.key))[:MOST]
        log.info("Free up memory: %d programs listed, %d left out", len(listed), left_out)
        return Reading(tuple(listed), tuple(programs), free, total, left_out)

    def memory(self):
        """(free, total) bytes now."""
        return self.system.memory()

    def _look(self):
        """(every program the rules let through, how many they keep out)."""
        system = self.system
        if system.is_administrator():   # closing with more rights than the player's programs have: never
            return [], 0
        processes, windows = system.processes(), system.windows()   # in this order: a window whose process
        family = _Family(processes)                                 # started in between has no process here
        me = family.by_pid.get(system.own_pid)
        if me is None or not me.path or me.session is None:
            return [], 0
        rules = _Rules(system, family, me, fold(system.windows_folder()), self.protect)
        keys = {process.pid: fold(process.path) for process in processes}
        shown = {}
        for window in windows:
            process = family.by_pid.get(window.pid)
            if process is not None and process.path:
                shown.setdefault(keys[process.pid], []).append((window, process))
        programs = []
        for key, pairs in shown.items():
            members = [process for process in processes if keys[process.pid] == key and process.session == me.session]
            if rules.keep_out(key, pairs, members):
                continue
            owner = pairs[0][1]
            targets = tuple(Target(window.handle, process.pid, process.started) for window, process in pairs)
            whole = members + family.web_parts({member.pid for member in members})
            programs.append(Program(key, owner.path, shown_name(system.about(owner.path), owner.path),
                                    sum(member.memory or 0 for member in whole), targets, len(whole)))
        names = [program.name.casefold() for program in programs]
        programs = [program if names.count(program.name.casefold()) == 1 else   # two rows never read the same
                    replace(program, name=f"{program.name} ({ntpath.basename(program.path)})") for program in programs]
        return programs, len(shown) - len(programs)

    # Closing -------------------------------------------------------------------------------------------------------
    def close(self, selection):
        """Ask each program of ``selection`` (Program objects from ``read``) to close. Returns a Closing at once,
        without waiting for any of them; ``status`` says what became of them. An error means nothing was asked."""
        selection = tuple(selection)
        if not selection:
            return Closing()
        asked = set()
        with self._lock:
            now = {program.key: program for program in self._look()[0]}
            for program in selection:
                still = now.get(program.key)
                if still is None:
                    continue   # it closed, or a rule keeps it out by now (a terminal opened in it, for example)
                there = set(still.targets)
                for target in program.targets:
                    try:
                        if target in there and self.system.ask_to_close(target.window, target.pid, target.started,
                                                                        program.path):
                            asked.add(program.key)
                    except OSError as error:   # one that can't be asked never stops the rest or hides who was
                        log.info("Free up memory: a window couldn't be asked (%s)", type(error).__name__)
        log.info("Free up memory: %d chosen, %d asked to close", len(selection), len(asked))
        return Closing(selection, frozenset(asked))

    def status(self, closing):
        """{program key: CLOSED, OPEN, IN_BACKGROUND (no window left, but it runs) or LEFT_ALONE (never asked)}."""
        with self._lock:
            pids = {window.pid for window in self.system.windows()} if closing.programs else set()
            result = {}
            for program in closing.programs:
                running = {pid for pid, started in program.processes if self.system.alive(pid, started) is not False}
                if not running:
                    result[program.key] = CLOSED
                elif running & pids:
                    result[program.key] = OPEN if program.key in closing.asked else LEFT_ALONE
                else:
                    result[program.key] = IN_BACKGROUND
        return result


def freed(before, after):
    """Bytes really free now that weren't before: measured, other programs' doing included, never below 0."""
    return max(0, after - before)


class _Rules:
    """Which programs stay off the list, for one look at the PC."""

    def __init__(self, system, family, me, windows_folder, protect):
        self.system, self.family, self.me, self.protect = system, family, me, protect
        self.windows_folder = windows_folder
        self.own_path = fold(me.path)
        self.own_folder = ntpath.dirname(self.own_path)
        # The programs that started Connect, and those that hold a server or a job that runs right now
        self.started_connect = {process.pid for process in family.ancestors(me)}
        self.holds_server, self.holds_job = set(), set()
        for process in family.by_pid.values():
            kind = by_name(process.name)
            if kind in ("ark", "server", "connect"):
                self.holds_server.update(parent.pid for parent in family.ancestors(process))
            elif kind == "job":
                self.holds_job.update(parent.pid for parent in family.ancestors(process))

    def keep_out(self, key, pairs, members):
        """Why this program (its windows with their processes, and all its processes) stays off, or ""."""
        name = ntpath.basename(key)
        reason = by_path(key, self.windows_folder, self.own_folder, self.protect) or by_name(name)
        if reason:
            return reason
        if key == self.own_path:
            return "connect"
        for window, process in pairs:
            kind = window.kind.casefold()
            if not kind:
                return "unreadable"
            if kind in CONSOLE_WINDOWS:
                return "job"
            if kind in STORE_WINDOWS:
                return "windows"
            if not process.started or process.memory is None or process.session != self.me.session:
                return "unreadable"
        for process in {process.pid: process for _, process in pairs}.values():
            owner = self.system.owner(process.pid, process.started)
            if owner is None:
                return "unreadable"
            if not owner.same_user:
                return "other user"
            if owner.elevated:
                return "elevated"
            if owner.assistive:
                return "assistive"
        for process in members:
            if process.pid in self.started_connect or process.pid in self.holds_server:
                return "holds a server"
            # A browser starts small helpers through a console for its add-ons; elsewhere that is a running job
            if process.pid in self.holds_job and name not in BROWSERS:
                return "holds a job"
            for parent in self.family.ancestors(process):
                kind = by_name(parent.name)
                if parent.pid == self.me.pid or kind == "connect":
                    return "connect"
                if kind == "steam" and "\\steamapps\\common\\" not in key:
                    return "steam"
        return by_about(self.system.about(pairs[0][1].path))
