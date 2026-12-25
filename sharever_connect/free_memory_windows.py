"""Windows' side of Free up memory: the only place that calls Windows for it (free_memory.py holds the rules).

Everything here reads, except ``ask_to_close``: it posts WM_CLOSE to one window, what the X in the corner does, and
nothing stronger exists in this file. No window title is read (no GetWindowText), nothing is sent to another program
that could make Connect wait for it (PostMessage, never SendMessage), and nothing runs as administrator.

Written from Microsoft's documentation, 64 bit first: every function has its argument and result types, handles and
window handles are pointer sized, and the structures use fixed-size fields (so the tests check their layout on any PC).
"""

import ctypes
import os
from contextlib import contextmanager

import psutil

from .free_memory import About, Owner, Proc, Window, fold

DWORD, BOOL, LONG, UINT = ctypes.c_uint32, ctypes.c_int32, ctypes.c_int32, ctypes.c_uint32
HANDLE = HWND = POINTER_SIZED = ctypes.c_void_p
WPARAM, LPARAM = ctypes.c_size_t, ctypes.c_ssize_t
WORDS = ctypes.c_wchar_p

TH32CS_SNAPPROCESS = 0x2
INVALID_HANDLE = ctypes.c_void_p(-1).value
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_OBJECT_0, WAIT_TIMEOUT = 0, 0x102
ERROR_INVALID_PARAMETER, ERROR_NO_MORE_FILES = 87, 18
# A file without version information, as opposed to one that can't be read
NO_VERSION = (1812, 1813, 1814)   # ERROR_RESOURCE_DATA_/TYPE_/NAME_NOT_FOUND
TOKEN_QUERY = 0x8
TOKEN_USER, TOKEN_ELEVATION, TOKEN_INTEGRITY, TOKEN_UI_ACCESS = 1, 20, 25, 26
MEDIUM_INTEGRITY = 0x2000         # SECURITY_MANDATORY_MEDIUM_RID: a normal program; more is out of reach
GW_OWNER, GWL_EXSTYLE, GCL_STYLE = 4, -20, -26
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x08000000
CS_NOCLOSE = 0x200                # the window has no X that works
DWMWA_CLOAKED = 14
WM_CLOSE = 0x0010
ICON_PX = 48
HWND_BROADCAST = 0xFFFF            # "every window there is": never a window of a program
SEARCH_SYSTEM32 = 0x800          # LOAD_LIBRARY_SEARCH_SYSTEM32


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", DWORD), ("cntUsage", DWORD), ("th32ProcessID", DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", DWORD), ("cntThreads", DWORD),
                ("th32ParentProcessID", DWORD), ("pcPriClassBase", LONG), ("dwFlags", DWORD),
                ("szExeFile", ctypes.c_uint16 * 260)]   # UTF-16 units (c_wchar is 4 bytes outside Windows)


class FILETIME(ctypes.Structure):
    _fields_ = [("low", DWORD), ("high", DWORD)]

    def ticks(self):
        return self.high << 32 | self.low


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", DWORD), ("PageFaultCount", DWORD)] + [(name, ctypes.c_size_t) for name in (
        "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]


class PROCESS_MEMORY_COUNTERS_EX2(ctypes.Structure):   # Windows 10 and 11 22H2 with the updates of September 2023
    _fields_ = PROCESS_MEMORY_COUNTERS_EX._fields_ + [("PrivateWorkingSetSize", ctypes.c_size_t),
                                                      ("SharedCommitUsage", ctypes.c_uint64)]


class SID_AND_ATTRIBUTES(ctypes.Structure):   # TOKEN_USER and TOKEN_MANDATORY_LABEL are exactly one of these
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", DWORD)]


class RECT(ctypes.Structure):
    _fields_ = [("left", LONG), ("top", LONG), ("right", LONG), ("bottom", LONG)]


CALLBACK = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)
ENUM_WINDOWS = CALLBACK(BOOL, HWND, LPARAM)
_OUT = ctypes.c_void_p   # a pointer to a structure or buffer of ours, given with byref() or the buffer itself

PROTOTYPES = {
    "kernel32": {
        "CreateToolhelp32Snapshot": (HANDLE, (DWORD, DWORD)),
        "Process32FirstW": (BOOL, (HANDLE, _OUT)),
        "Process32NextW": (BOOL, (HANDLE, _OUT)),
        "OpenProcess": (HANDLE, (DWORD, BOOL, DWORD)),
        "CloseHandle": (BOOL, (HANDLE,)),
        "GetProcessTimes": (BOOL, (HANDLE, _OUT, _OUT, _OUT, _OUT)),
        "QueryFullProcessImageNameW": (BOOL, (HANDLE, DWORD, _OUT, _OUT)),
        "K32GetProcessMemoryInfo": (BOOL, (HANDLE, _OUT, DWORD)),
        "ProcessIdToSessionId": (BOOL, (DWORD, _OUT)),
        "WaitForSingleObject": (DWORD, (HANDLE, DWORD)),
        "GetSystemWindowsDirectoryW": (UINT, (_OUT, UINT)),
    },
    "advapi32": {
        "OpenProcessToken": (BOOL, (HANDLE, DWORD, _OUT)),
        "GetTokenInformation": (BOOL, (HANDLE, ctypes.c_int, _OUT, DWORD, _OUT)),
        "GetLengthSid": (DWORD, (ctypes.c_void_p,)),
        "CopySid": (BOOL, (DWORD, _OUT, ctypes.c_void_p)),
    },
    "user32": {
        "EnumWindows": (BOOL, (ENUM_WINDOWS, LPARAM)),
        "GetWindowThreadProcessId": (DWORD, (HWND, _OUT)),
        "IsWindowVisible": (BOOL, (HWND,)),
        "IsWindowEnabled": (BOOL, (HWND,)),
        "IsHungAppWindow": (BOOL, (HWND,)),
        "IsIconic": (BOOL, (HWND,)),
        "GetWindow": (HWND, (HWND, UINT)),
        "GetWindowLongW": (LONG, (HWND, ctypes.c_int)),
        "GetClassLongW": (DWORD, (HWND, ctypes.c_int)),
        "GetClassNameW": (ctypes.c_int, (HWND, _OUT, ctypes.c_int)),
        "GetWindowRect": (BOOL, (HWND, _OUT)),
        "PostMessageW": (BOOL, (HWND, UINT, WPARAM, LPARAM)),
        "PrivateExtractIconsW": (UINT, (WORDS, ctypes.c_int, ctypes.c_int, ctypes.c_int, _OUT, _OUT, UINT, UINT)),
        "DestroyIcon": (BOOL, (HANDLE,)),
    },
    "dwmapi": {"DwmGetWindowAttribute": (LONG, (HWND, DWORD, _OUT, DWORD))},
    "version": {
        "GetFileVersionInfoSizeW": (DWORD, (WORDS, _OUT)),
        "GetFileVersionInfoW": (BOOL, (WORDS, DWORD, DWORD, _OUT)),
        "VerQueryValueW": (BOOL, (_OUT, WORDS, _OUT, _OUT)),
    },
}


def _utf16(units):
    """The text in a buffer of 16-bit units, up to its first zero."""
    data = bytes(units)
    for at in range(0, len(data) - 1, 2):
        if data[at:at + 2] == b"\0\0":
            data = data[:at]
            break
    return data.decode("utf-16-le", "replace")


class Windows:
    """One read or close at a time, on a worker thread. ``load(name)`` gives a library (the tests give their own)."""

    def __init__(self, load=None):
        # Our own copies: our prototypes change nothing for the rest of the app, and only System32 is searched
        load = load or (lambda name: ctypes.WinDLL(name, use_last_error=True, winmode=SEARCH_SYSTEM32))
        self.last_error = getattr(ctypes, "get_last_error", lambda: 0)
        for library, functions in PROTOTYPES.items():
            loaded = load(library + ".dll")
            for name, (result, arguments) in functions.items():
                function = getattr(loaded, name)
                function.restype, function.argtypes = result, arguments
                setattr(self, "_" + name, function)
        self._about = {}
        self.own_pid = os.getpid()
        self._user = self._elevated = None
        self._known = False

    # This PC -------------------------------------------------------------------------------------------------------
    @staticmethod
    def memory():
        """(free, total) bytes."""
        now = psutil.virtual_memory()
        return now.available, now.total

    def windows_folder(self):
        buffer = (ctypes.c_uint16 * 32768)()
        length = self._GetSystemWindowsDirectoryW(buffer, len(buffer))
        if not 0 < length < len(buffer):
            raise OSError(self.last_error(), "The Windows folder can't be read")
        return _utf16(buffer)

    def is_administrator(self):
        """True when Connect itself runs as administrator, or when that can't be read."""
        self._know_self()
        return self._elevated is not False

    def _know_self(self):
        if self._known:
            return
        with self._process(self.own_pid) as handle:
            facts = self._token(handle) if handle else None
        if facts is not None:
            self._user, integrity, elevated, _assistive = facts
            self._elevated = elevated or integrity > MEDIUM_INTEGRITY
        self._known = True

    # Programs ------------------------------------------------------------------------------------------------------
    @contextmanager
    def _process(self, pid, access=PROCESS_QUERY_LIMITED_INFORMATION):
        """A handle to a process, or None. While it is open, Windows gives its pid to no other process."""
        handle = self._OpenProcess(access, False, pid)
        try:
            yield handle or None
        finally:
            if handle:
                self._CloseHandle(handle)

    def processes(self):
        """Every process Windows lists, with what a normal user may read of it. The rest keeps path "" ."""
        snapshot = self._CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snapshot in (None, 0, INVALID_HANDLE):
            raise OSError(self.last_error(), "The list of programs can't be read")
        listed = []
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            more = self._Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                listed.append((entry.th32ProcessID, entry.th32ParentProcessID, _utf16(entry.szExeFile)))
                more = self._Process32NextW(snapshot, ctypes.byref(entry))
            if self.last_error() not in (0, ERROR_NO_MORE_FILES):   # half a list could hide a job that runs
                raise OSError(self.last_error(), "The list of programs ended early")
        finally:
            self._CloseHandle(snapshot)
        return [self._read(*item) for item in listed]

    def _read(self, pid, parent, name):
        if not pid:
            return Proc(pid, parent, name)
        with self._process(pid) as handle:
            if not handle:
                return Proc(pid, parent, name)
            path = self._path(handle)
            started = self._started(handle)
            if not path or not started:
                return Proc(pid, parent, name)
            return Proc(pid, parent, name, path, started, self._memory(handle), self.session(pid))

    def _path(self, handle):
        buffer, size = (ctypes.c_uint16 * 32768)(), DWORD(32768)
        if not self._QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return ctypes.string_at(buffer, min(size.value, len(buffer) - 1) * 2).decode("utf-16-le", "replace")

    def _started(self, handle):
        """When the process was created, in Windows' own 100 ns steps: with its pid, that names it for good."""
        times = [FILETIME() for _ in range(4)]
        return times[0].ticks() if self._GetProcessTimes(handle, *(ctypes.byref(item) for item in times)) else 0

    def _memory(self, handle):
        """Its private working set: the memory only it uses, what closing it gives back. Older Windows doesn't say
        it cheaply: there the smaller of its private bytes and its working set, which is never less than that."""
        newer = PROCESS_MEMORY_COUNTERS_EX2()
        newer.cb = ctypes.sizeof(newer)
        if (self._K32GetProcessMemoryInfo(handle, ctypes.byref(newer), newer.cb)
                and 0 < newer.PrivateWorkingSetSize <= newer.WorkingSetSize):
            return newer.PrivateWorkingSetSize
        older = PROCESS_MEMORY_COUNTERS_EX()
        older.cb = ctypes.sizeof(older)
        if not self._K32GetProcessMemoryInfo(handle, ctypes.byref(older), older.cb):
            return None
        return min(older.PrivateUsage or older.PagefileUsage, older.WorkingSetSize)

    def session(self, pid):
        found = DWORD()
        return found.value if self._ProcessIdToSessionId(pid, ctypes.byref(found)) else None

    def owner(self, pid, started):
        """Who runs that process and with which rights, or None when it is gone or can't be read."""
        self._know_self()
        with self._process(pid) as handle:
            if not handle or not started or self._started(handle) != started:
                return None
            facts = self._token(handle)
        if facts is None or self._user is None:
            return None
        user, integrity, elevated, assistive = facts
        return Owner(user == self._user, elevated or integrity > MEDIUM_INTEGRITY, assistive)

    def _token(self, handle):
        """(the user's SID as bytes, integrity level, elevated, may drive other programs), or None."""
        token = HANDLE()
        if not self._OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            user = self._sid(token, TOKEN_USER)
            label = self._sid(token, TOKEN_INTEGRITY)
            elevated, assistive = self._flag(token, TOKEN_ELEVATION), self._flag(token, TOKEN_UI_ACCESS)
        finally:
            self._CloseHandle(token)
        if user is None or label is None or len(label) < 12 or None in (elevated, assistive):
            return None
        # A SID is: revision, how many parts, six bytes of authority, then its parts of four bytes; the last part of
        # an integrity label is the level.
        return user, int.from_bytes(label[-4:], "little"), elevated, assistive

    def _flag(self, token, kind):
        value, size = DWORD(), DWORD()
        if not self._GetTokenInformation(token, kind, ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(size)):
            return None
        return bool(value.value)

    def _sid(self, token, kind):
        size = DWORD()
        self._GetTokenInformation(token, kind, None, 0, ctypes.byref(size))   # fails on purpose: says the size
        if not ctypes.sizeof(SID_AND_ATTRIBUTES) <= size.value <= 4096:
            return None
        buffer = (ctypes.c_uint64 * (size.value // 8 + 1))()   # aligned for the pointer it starts with
        if not self._GetTokenInformation(token, kind, buffer, size.value, ctypes.byref(size)):
            return None
        sid = SID_AND_ATTRIBUTES.from_buffer(buffer).Sid
        length = self._GetLengthSid(sid) if sid else 0
        if not 8 < length <= 68:   # SECURITY_MAX_SID_SIZE
            return None
        copy = (ctypes.c_ubyte * length)()
        return bytes(copy) if self._CopySid(length, copy, sid) else None

    def alive(self, pid, started):
        """True while exactly that process runs, False once it is gone, None when Windows doesn't say."""
        with self._process(pid, PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE) as handle:
            if not handle:
                return False if self.last_error() == ERROR_INVALID_PARAMETER else None   # 87: no such process
            created = self._started(handle)
            if not created:
                return None
            if created != started:
                return False   # its pid belongs to another process now
            ended = self._WaitForSingleObject(handle, 0)
            return {WAIT_OBJECT_0: False, WAIT_TIMEOUT: True}.get(ended)

    # Windows on the screen -------------------------------------------------------------------------------------------
    def windows(self):
        """The top-level windows people see on this desktop, by process. Never their titles."""
        found = []

        @ENUM_WINDOWS
        def note(handle, _):
            if handle:
                found.append(handle)
            return True

        if not self._EnumWindows(note, 0):
            raise OSError(self.last_error(), "The open windows can't be read")
        windows = []
        for handle in found:
            if not self._seen(handle):
                continue
            pid = self._window_pid(handle)
            if pid:
                windows.append(Window(handle, pid, self._kind(handle)))
        return windows

    def _seen(self, handle):
        if not self._IsWindowVisible(handle) or self._GetWindow(handle, GW_OWNER):
            return False
        cloaked = DWORD()   # visible for Windows, but not on the screen: a sleeping Store app, another desktop
        if self._DwmGetWindowAttribute(handle, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)) != 0:
            return False
        if cloaked.value:
            return False
        style = self._GetWindowLongW(handle, GWL_EXSTYLE) & 0xFFFFFFFF
        if style & (WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE) and not style & WS_EX_APPWINDOW:
            return False
        place = RECT()
        if not self._GetWindowRect(handle, ctypes.byref(place)):
            return False
        return bool(self._IsIconic(handle)) or (place.right - place.left > 1 and place.bottom - place.top > 1)

    def _window_pid(self, handle):
        pid = DWORD()
        return pid.value if self._GetWindowThreadProcessId(handle, ctypes.byref(pid)) else 0

    def _kind(self, handle):
        """The window's class ("ConsoleWindowClass"): what it is made of, never what it shows."""
        name = (ctypes.c_uint16 * 257)()
        return _utf16(name) if self._GetClassNameW(handle, name, len(name)) else ""

    def ask_to_close(self, handle, pid, started, path):
        """Post WM_CLOSE to one window, only if it is still a window of exactly that process and its X would work
        now. True when the message is on its way. It waits for nothing."""
        if handle in (None, 0, HWND_BROADCAST) or not pid or not started or pid == self.own_pid:
            return False   # to PostMessage no window means this thread, and 0xffff every window there is
        with self._process(pid, PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE) as process:
            # From here on the pid can't pass to another process: its handle is open.
            if (not process or self._started(process) != started or fold(self._path(process)) != fold(path)
                    or self._WaitForSingleObject(process, 0) != WAIT_TIMEOUT):
                return False
            # A window behind its own question ("Save changes?") is disabled: the X does nothing there, and WM_CLOSE
            # could take the window away from under the question. One that hangs would close by surprise later.
            if (not self._seen(handle) or not self._IsWindowEnabled(handle) or self._IsHungAppWindow(handle)
                    or self._GetClassLongW(handle, GCL_STYLE) & CS_NOCLOSE):
                return False
            if self._window_pid(handle) != pid:   # last, right before the message
                return False
            return bool(self._PostMessageW(handle, WM_CLOSE, 0, 0))

    # What a program is -------------------------------------------------------------------------------------------------
    def about(self, path):
        """What the program's file says about itself; About() when it says nothing, None when it can't be read."""
        if path not in self._about:
            self._about[path] = self._read_about(path)
        return self._about[path]

    def _read_about(self, path):
        ignored = DWORD()
        size = self._GetFileVersionInfoSizeW(path, ctypes.byref(ignored))
        if not size:
            return About() if self.last_error() in NO_VERSION else None
        block = ctypes.create_string_buffer(size)
        if not self._GetFileVersionInfoW(path, 0, size, block):
            return None
        tables = []
        where, length = ctypes.c_void_p(), UINT()
        if self._VerQueryValueW(block, "\\VarFileInfo\\Translation", ctypes.byref(where), ctypes.byref(length)):
            data = self._bytes_at(where.value, min(length.value, 64))
            tables = [f"{int.from_bytes(data[at:at + 2], 'little'):04x}{int.from_bytes(data[at + 2:at + 4], 'little'):04x}"
                      for at in range(0, len(data) - 3, 4)]
        for usual in ("040904b0", "040904e4", "04090000", "000004b0"):
            if usual not in tables:
                tables.append(usual)

        def word(name):
            for table in tables:
                found, count = ctypes.c_void_p(), UINT()   # count: characters, with the closing zero
                if self._VerQueryValueW(block, f"\\StringFileInfo\\{table}\\{name}", ctypes.byref(found),
                                        ctypes.byref(count)) and found.value and count.value:
                    text = _utf16(self._bytes_at(found.value, min(count.value, 512) * 2)).strip()
                    if text:
                        return text
            return ""

        return About(word("FileDescription"), word("CompanyName"), word("ProductName"))

    @staticmethod
    def _bytes_at(address, length):
        return ctypes.string_at(address, length) if address and length else b""

    def icon(self, path):
        """The program's icon as a Windows handle (give it to ``drop_icon`` after use), or None."""
        found, number = HANDLE(), UINT()
        got = self._PrivateExtractIconsW(path, 0, ICON_PX, ICON_PX, ctypes.byref(found), ctypes.byref(number), 1, 0)
        return found.value if got not in (0, 0xFFFFFFFF) and found.value else None

    def drop_icon(self, handle):
        self._DestroyIcon(handle)
