"""The Windows calls of Free up memory against a made-up Windows (0.5.4), on any PC.

Every call goes through a real ctypes function made from the argument and result types the app declares, so a wrong
type, a cut 64-bit handle or a wrong number of arguments fails here as it would on Windows. The structures' sizes and
the constants were printed by a program built with the Windows headers (mingw-w64)."""

import ctypes
import os
import struct
import sys
import time
import unittest

from sharever_connect import free_memory_windows as fw
from sharever_connect.free_memory import About, FreeMemory, Owner

BIG = 0x7FF0_0000_0000              # handles above 32 bits: nothing may cut them
MINE, OTHER = b"\x01\x05\0\0\0\0\0\x05" + b"\x15\0\0\0" * 5, b"\x01\x05\0\0\0\0\0\x05" + b"\x16\0\0\0" * 5


def label(level):
    return b"\x01\x01\0\0\0\0\0\x10" + struct.pack("<I", level)


class Process:
    def __init__(self, pid, path, parent=1, started=5 << 32 | 7, user=MINE, level=0x2000, elevated=0, assistive=0,
                 private=2 << 30, open_error=0):
        self.pid, self.path, self.parent, self.started = pid, path, parent, started
        self.user, self.level, self.elevated, self.assistive = user, level, elevated, assistive
        self.private, self.open_error, self.ended = private, open_error, False


class Win:
    def __init__(self, handle, pid, **more):
        self.handle, self.pid = handle, pid
        self.visible, self.owner, self.cloaked, self.style, self.rect = 1, 0, 0, 0x100, (0, 0, 800, 600)
        self.enabled, self.hung, self.iconic, self.class_style, self.kind = 1, 0, 0, 0, "Main"
        self.__dict__.update(more)


class MadeUpWindows:
    """Implements the functions by name; memory is written where the caller's pointers say."""

    def __init__(self, newer=True):
        self.processes, self.wins, self.open_handles, self.posted = [], [], {}, []
        self.error, self.next_handle, self.newer, self.keep = 0, BIG, newer, []
        self.versions, self.asked_titles = {}, 0
        self.before_post = None

    def write(self, address, data):
        ctypes.memmove(address, data, len(data))

    def handle(self, thing):
        self.next_handle += 4
        self.open_handles[self.next_handle] = thing
        return self.next_handle

    def fail(self, error):
        self.error = error
        return 0

    def win(self, handle):
        return next((win for win in self.wins if win.handle == handle), None)

    # kernel32
    def CreateToolhelp32Snapshot(self, flags, pid):
        assert (flags, pid) == (2, 0)
        return self.handle(iter(list(self.processes)))

    def Process32FirstW(self, snapshot, entry):
        size, = struct.unpack("<I", ctypes.string_at(entry, 4))
        assert size == 568, size
        process = next(self.open_handles[snapshot], None)
        if process is None:
            return self.fail(18)
        name = (process.path or "hidden.exe").rsplit("\\")[-1].encode("utf-16-le") + b"\0\0"
        self.write(entry + 8, struct.pack("<I", process.pid))
        self.write(entry + 32, struct.pack("<I", process.parent))
        self.write(entry + 44, name)
        return 1

    Process32NextW = Process32FirstW

    def OpenProcess(self, access, inherit, pid):
        assert access & ~0x101000 == 0 and not inherit, "never more rights than reading"
        process = next((p for p in self.processes if p.pid == pid), None)
        if process is None:
            return self.fail(87)
        return self.fail(process.open_error) if process.open_error else self.handle(process)

    def CloseHandle(self, handle):
        del self.open_handles[handle]
        return 1

    def GetProcessTimes(self, handle, created, *_rest):
        self.write(created, struct.pack("<Q", self.open_handles[handle].started))
        return 1

    def QueryFullProcessImageNameW(self, handle, flags, buffer, size):
        path = self.open_handles[handle].path
        data = path.encode("utf-16-le")
        assert ctypes.c_uint32.from_address(size).value == 32768
        self.write(buffer, data + b"\0\0")
        self.write(size, struct.pack("<I", len(data) // 2))
        return 1 if path else self.fail(31)

    def K32GetProcessMemoryInfo(self, handle, counters, size):
        assert struct.unpack("<I", ctypes.string_at(counters, 4))[0] == size and size in (80, 96)
        if size == 96 and not self.newer:
            return self.fail(24)
        process = self.open_handles[handle]
        self.write(counters + 16, struct.pack("<Q", process.private + (200 << 20)))    # working set
        self.write(counters + 72, struct.pack("<Q", process.private + (100 << 20)))    # private bytes
        if size == 96:
            self.write(counters + 80, struct.pack("<Q", process.private))
        return 1

    def ProcessIdToSessionId(self, pid, session):
        self.write(session, struct.pack("<I", 3))
        return 1

    def WaitForSingleObject(self, handle, wait):
        assert wait == 0, "nothing here waits"
        return 0 if self.open_handles[handle].ended else 258

    def GetSystemWindowsDirectoryW(self, buffer, size):
        self.write(buffer, "C:\\Windows\0".encode("utf-16-le"))
        return 10

    # advapi32
    def OpenProcessToken(self, handle, access, token):
        assert access == 8
        process = self.open_handles[handle]
        if process.user is None:
            return self.fail(5)
        self.write(token, struct.pack("<Q", self.handle(process)))
        return 1

    def GetTokenInformation(self, token, kind, buffer, room, needed):
        process = self.open_handles[token]
        if kind in (1, 25):
            sid = process.user if kind == 1 else label(process.level)
            self.write(needed, struct.pack("<I", 16 + len(sid)))
            if not buffer or room < 16 + len(sid):
                return self.fail(122)
            self.write(buffer, struct.pack("<QQ", buffer + 16, 0) + sid)
            return 1
        assert room == 4
        self.write(buffer, struct.pack("<I", {20: process.elevated, 26: process.assistive}[kind]))
        return 1

    def GetLengthSid(self, sid):
        return 8 + 4 * ctypes.string_at(sid, 2)[1]

    def CopySid(self, room, target, sid):
        assert room >= self.GetLengthSid(sid)
        self.write(target, ctypes.string_at(sid, self.GetLengthSid(sid)))
        return 1

    # user32, dwmapi
    def EnumWindows(self, callback, value):
        return int(all(callback(win.handle, value) for win in self.wins))

    def GetWindowThreadProcessId(self, window, pid):
        win = self.win(window)
        if win is None:
            return self.fail(1400)
        self.write(pid, struct.pack("<I", win.pid))
        return 4242

    def IsWindowVisible(self, window):
        return self.win(window).visible if self.win(window) else 0

    def IsWindowEnabled(self, window):
        return self.win(window).enabled

    def IsHungAppWindow(self, window):
        return self.win(window).hung

    def IsIconic(self, window):
        return self.win(window).iconic

    def GetWindow(self, window, which):
        assert which == 4
        return self.win(window).owner

    def GetWindowLongW(self, window, index):
        assert index == -20
        return ctypes.c_int32(self.win(window).style).value

    def GetClassLongW(self, window, index):
        assert index == -26
        return self.win(window).class_style

    def GetClassNameW(self, window, buffer, room):
        self.write(buffer, (self.win(window).kind + "\0").encode("utf-16-le"))
        return len(self.win(window).kind)

    def GetWindowRect(self, window, rect):
        self.write(rect, struct.pack("<4i", *self.win(window).rect))
        return 1

    def DwmGetWindowAttribute(self, window, attribute, value, size):
        assert (attribute, size) == (14, 4)
        self.write(value, struct.pack("<I", self.win(window).cloaked))
        return 0 if self.win(window).cloaked != "?" else -2147024809

    def PostMessageW(self, window, message, w, l):
        self.posted.append((window, message, w, l))
        return 1 if self.win(window).kind != "refuses" else self.fail(5)

    def PrivateExtractIconsW(self, path, index, width, height, icon, number, count, flags):
        if not path.endswith("icon.exe"):
            return 0
        self.write(icon, struct.pack("<Q", self.handle("icon")))
        return 1

    DestroyIcon = CloseHandle

    # version
    def GetFileVersionInfoSizeW(self, path, ignored):
        words = self.versions.get(path, 2)
        return self.fail(words) if isinstance(words, int) else 400

    def GetFileVersionInfoW(self, path, zero, size, block):
        assert (zero, size) == (0, 400)
        self.reading = self.versions[path]
        return 1

    def VerQueryValueW(self, block, query, found, length):
        words = self.reading
        if query == "\\VarFileInfo\\Translation":
            data, count = struct.pack("<HH", 0x040E, 1200), 4
        else:
            table, name = query.split("\\")[2:]
            text = words.get(name) if table == words.get("table", "040e04b0") else None
            if text is None:
                return self.fail(1813)
            data, count = (text + "\0").encode("utf-16-le"), len(text) + 1
        self.keep.append(ctypes.create_string_buffer(data, len(data)))
        self.write(found, struct.pack("<Q", ctypes.addressof(self.keep[-1])))
        self.write(length, struct.pack("<I", count))
        return 1


BROKEN = []


class Function:
    def __init__(self, work):
        self.work, self.made = work, None

    def run(self, *given):
        try:
            return self.work(*given)
        except Exception as error:   # noqa: BLE001 - ctypes would only print it: the test fails with it
            BROKEN.append(error)
            return 0

    def __call__(self, *arguments):
        if self.made is None:
            assert self.restype and all(self.argtypes), "every function has its types"
            self.made = fw.CALLBACK(self.restype, *self.argtypes)(self.run)
        assert len(arguments) == len(self.argtypes), "as many arguments as declared"
        return self.made(*arguments)


def made(windows):
    system = fw.Windows(load=lambda library: type("Library", (), {
        name: Function(getattr(windows, name)) for name in fw.PROTOTYPES[library.removesuffix(".dll")]}))
    system.last_error = lambda: windows.error
    system.own_pid = 10
    return system


class LayoutTests(unittest.TestCase):
    def test_structures_are_as_the_windows_headers_have_them(self):
        entry, counters = fw.PROCESSENTRY32W, fw.PROCESS_MEMORY_COUNTERS_EX
        self.assertEqual((ctypes.sizeof(entry), entry.th32ProcessID.offset, entry.th32ParentProcessID.offset,
                          entry.szExeFile.offset), (568, 8, 32, 44))
        self.assertEqual((ctypes.sizeof(counters), counters.WorkingSetSize.offset, counters.PrivateUsage.offset),
                         (80, 16, 72))
        newer = fw.PROCESS_MEMORY_COUNTERS_EX2
        self.assertEqual((ctypes.sizeof(newer), newer.PrivateWorkingSetSize.offset), (96, 80))
        self.assertEqual([ctypes.sizeof(kind) for kind in (fw.SID_AND_ATTRIBUTES, fw.FILETIME, fw.RECT)], [16, 8, 16])

    def test_handles_and_window_handles_are_whole_pointers(self):
        for functions in fw.PROTOTYPES.values():
            for name, (result, arguments) in functions.items():
                for kind in (result, *arguments):
                    self.assertIsNotNone(kind, name)
        for name in ("OpenProcess", "CreateToolhelp32Snapshot"):
            self.assertEqual(ctypes.sizeof(fw.PROTOTYPES["kernel32"][name][0]), 8)
        self.assertEqual([ctypes.sizeof(kind) for kind in fw.PROTOTYPES["user32"]["PostMessageW"][1]], [8, 4, 8, 8])


@unittest.skipUnless(sys.maxsize > 2**32, "Connect is 64 bit")
class CallTests(unittest.TestCase):
    def setUp(self):
        self.pc = MadeUpWindows()
        self.app = Process(100, "D:\\Prógramok\\画.exe")
        self.pc.processes = [Process(10, "C:\\Connect\\Connect.exe"), self.app]
        self.window = Win(BIG | 0x1234, 100)
        self.pc.wins = [self.window]
        self.system = made(self.pc)
        BROKEN.clear()
        self.addCleanup(lambda: self.assertEqual((self.pc.open_handles, BROKEN), ({}, []),
                                                 "every handle is closed again, every call was a right one"))

    def ask(self, **more):
        given = {"handle": self.window.handle, "pid": 100, "started": self.app.started, "path": self.app.path, **more}
        return self.system.ask_to_close(**given)

    def test_a_process_is_read_whole(self):
        found = self.system.processes()[1]
        self.assertEqual((found.pid, found.parent, found.name, found.path, found.started, found.memory, found.session),
                         (100, 1, "画.exe", "D:\\Prógramok\\画.exe", 5 << 32 | 7, 2 << 30, 3))

    def test_older_windows_gives_the_smaller_of_two_numbers(self):
        self.pc.newer = False
        self.assertEqual(self.system.processes()[1].memory, (2 << 30) + (100 << 20))

    def test_a_process_that_may_not_be_read_keeps_only_its_name(self):
        self.app.open_error = 5
        found = self.system.processes()[1]
        self.assertEqual((found.name, found.path, found.memory), ("画.exe", "", None))

    def test_half_a_list_is_no_list(self):
        self.pc.fail = lambda error: setattr(self.pc, "error", 8) or 0
        with self.assertRaises(OSError):
            self.system.processes()

    def test_whose_program_it_is(self):
        owner = lambda: self.system.owner(100, self.app.started)   # noqa: E731
        self.assertEqual(owner(), Owner(True, False, False))
        self.app.level = 0x1000                                        # a sandboxed program: within reach
        self.assertEqual(owner(), Owner(True, False, False))
        for name, value in (("level", 0x2010), ("level", 0x3000), ("elevated", 1)):
            before = getattr(self.app, name)
            setattr(self.app, name, value)
            self.assertTrue(owner().elevated, (name, value))
            setattr(self.app, name, before)
        self.app.assistive = 1
        self.assertTrue(owner().assistive)
        self.app.user = OTHER
        self.assertFalse(owner().same_user)
        self.app.user = None                                           # its token may not be read
        self.assertIsNone(owner())
        self.assertIsNone(self.system.owner(100, 1))
        self.assertIsNone(self.system.owner(999, self.app.started))

    def test_connect_as_administrator_is_noticed(self):
        self.assertFalse(self.system.is_administrator())
        for change in ({"elevated": 1}, {"level": 0x3000}, {"user": None}):
            self.pc.processes[0] = Process(10, "C:\\Connect\\Connect.exe", **change)
            self.assertTrue(made(self.pc).is_administrator(), change)

    def test_only_windows_people_see(self):
        self.assertEqual([win.handle for win in self.system.windows()], [BIG | 0x1234])
        for change in ({"visible": 0}, {"owner": BIG}, {"cloaked": 2}, {"style": 0x80}, {"style": 0x08000000},
                       {"rect": (0, 0, 0, 0)}):
            self.pc.wins = [Win(BIG | 0x1234, 100, **change)]
            self.assertEqual(self.system.windows(), [], change)
            self.assertFalse(self.ask(), change)
        for change in ({"style": 0x40080}, {"iconic": 1, "rect": (0, 0, 0, 0)}, {"style": -2147483648 | 0x100}):
            self.pc.wins = [Win(BIG | 0x1234, 100, **change)]
            self.assertEqual(len(self.system.windows()), 1, change)

    def test_windows_that_cannot_be_listed_are_an_error(self):
        self.pc.EnumWindows = lambda callback, value: 0
        with self.assertRaises(OSError):
            made(self.pc).windows()

    def test_the_x_in_the_corner_and_nothing_else(self):
        self.assertTrue(self.ask())
        self.assertEqual(self.pc.posted, [(BIG | 0x1234, 0x10, 0, 0)])

    def test_never_asked(self):
        for why, given in (("its pid went to another process", {"started": 99}), ("another pid", {"pid": 10}),
                           ("no such process", {"pid": 999}), ("another program", {"path": "D:\\Other.exe"}),
                           ("no window", {"handle": 0}), ("no window", {"handle": None}),
                           ("every window there is", {"handle": 0xFFFF}), ("a gone window", {"handle": 2}),
                           ("no start time", {"started": 0})):
            self.assertFalse(self.ask(**given), why)
        for change in ({"pid": 10}, {"pid": 555}, {"enabled": 0}, {"hung": 1}, {"class_style": 0x200}):
            self.pc.wins = [Win(BIG | 0x1234, change.pop("pid", 100), **change)]
            self.assertFalse(self.ask(), change)
        self.pc.wins = [self.window]
        self.app.ended = True
        self.assertFalse(self.ask(), "it is ending")
        self.assertEqual(self.pc.posted, [])

    def test_a_path_in_other_letters_is_the_same_program(self):
        self.assertTrue(self.ask(path=self.app.path.upper()))

    def test_windows_refusing_the_message_is_not_asked(self):
        self.window.kind = "refuses"
        self.assertFalse(self.ask())

    def test_the_process_is_held_while_it_is_asked(self):
        """So its pid can't pass to another process between the look and the message."""
        held = []
        post = self.pc.PostMessageW
        self.pc.PostMessageW = lambda *given: held.append(self.app in self.pc.open_handles.values()) or post(*given)
        self.system = made(self.pc)
        self.assertTrue(self.ask())
        self.assertEqual(held, [True])

    def test_alive(self):
        self.assertIs(self.system.alive(100, self.app.started), True)
        self.assertIs(self.system.alive(100, 1), False)
        self.assertIs(self.system.alive(999, 1), False)
        self.app.ended = True                                          # someone still holds its handle
        self.assertIs(self.system.alive(100, self.app.started), False)
        self.app.open_error = 5
        self.assertIsNone(self.system.alive(100, self.app.started))

    def test_what_a_file_says_about_itself(self):
        words = {"FileDescription": "Kép 画 ", "CompanyName": "Őrült Kft.", "ProductName": "P"}
        self.pc.versions = {"a": words, "b": {**words, "table": "040904b0"}, "none": 1813, "locked": 5}
        self.assertEqual(self.system.about("a"), About("Kép 画", "Őrült Kft.", "P"))
        self.assertEqual(self.system.about("b"), About("Kép 画", "Őrült Kft.", "P"))     # a wrong language table
        self.assertEqual(self.system.about("none"), About())
        self.assertIsNone(self.system.about("locked"))

    def test_icons_are_given_back(self):
        icon = self.system.icon("D:\\icon.exe")
        self.assertGreater(icon, 2**32)
        self.system.drop_icon(icon)
        self.assertIsNone(self.system.icon("D:\\other.exe"))

    def test_the_whole_way(self):
        self.pc.versions = {self.app.path: {"FileDescription": "Kép"}}
        self.pc.processes.append(Process(20, "C:\\Windows\\explorer.exe"))
        self.pc.wins.append(Win(BIG | 0x20, 20))
        model = FreeMemory(self.system)
        program, = model.read().programs
        self.assertEqual((program.name, program.memory), ("Kép", 2 << 30))
        closing = model.close([program])
        self.assertEqual((closing.asked, self.pc.posted), ({program.key}, [(BIG | 0x1234, 0x10, 0, 0)]))
        self.app.ended = True
        self.pc.wins.pop(0)
        self.assertEqual(model.status(closing), {program.key: "closed"})


@unittest.skipUnless(os.name == "nt", "only Windows has these")
class RealWindowsTests(unittest.TestCase):
    """On a real PC, reading only: nothing is asked to close."""

    def test_reading_this_pc_is_quick_and_never_lists_connect(self):
        model = FreeMemory()
        started = time.perf_counter()
        reading = model.read()
        self.assertLess(time.perf_counter() - started, 3)
        self.assertGreater(reading.total, 2**30)
        own = os.getpid()
        self.assertFalse([p for p in reading.allowed if any(target.pid == own for target in p.targets)])
        mine = next(process for process in model.system.processes() if process.pid == own)
        self.assertTrue(mine.path and mine.started and mine.memory > 2**20)
        self.assertIs(model.system.alive(own, mine.started), True)
        self.assertIsNotNone(model.system.owner(own, mine.started))
        self.assertTrue(model.system.about(os.path.join(model.system.windows_folder(), "explorer.exe")).company)


if __name__ == "__main__":
    unittest.main()
