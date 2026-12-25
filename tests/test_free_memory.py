"""Free up memory's rules (0.5.4): which open programs Connect may offer to close, and that closing only ever reaches
the windows that were shown. All on a made-up PC: no process, no window and no Windows call here."""

import logging
import unittest
from dataclasses import replace

from sharever_connect import free_memory as fm
from sharever_connect.free_memory import (CLOSED, IN_BACKGROUND, LEFT_ALONE, OPEN, About, Closing, FreeMemory, Owner,
                                          Proc, Window)

MIB, GIB = 2**20, 2**30
HOME = "C:\\Users\\Anna\\AppData\\Local"
CONNECT = f"{HOME}\\Programs\\Sharever Connect\\Sharever Connect.exe"
CHROME = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"


class FakeWindows:
    """A PC with explorer, Connect and whatever a test opens."""

    def __init__(self):
        self.own_pid = 10
        self.procs, self.wins, self.owners, self.abouts = {}, [], {}, {}
        self.posted, self.behaviour, self.administrator = [], {}, False
        self.free, self.next_window, self.clock = 5 * GIB, 1000, 1000
        self.system("System", 4, "")
        self.start("explorer.exe", 5, "C:\\Windows\\explorer.exe", memory=300 * MIB, about=About(
            "Windows Explorer", "Microsoft Corporation", "Microsoft® Windows® Operating System"))
        self.start("Sharever Connect.exe", 10, CONNECT, parent=5, window="Qt6QWindowIcon", about=About("Sharever Connect"))

    def system(self, name, pid, path, parent=0):
        self.procs[pid] = Proc(pid, parent, name, path)

    def start(self, name, pid, path, parent=5, memory=GIB, window=None, about=None, owner=Owner(True, False),
              session=1):
        """A process; with ``window`` (its class) it also shows one. Gives the window's handle."""
        self.clock += 10
        self.procs[pid] = Proc(pid, parent, name, path, self.clock, memory, session)
        self.owners[pid] = owner
        self.abouts.setdefault(path, about if about is not None else About(name.removesuffix(".exe").title(), "Maker"))
        return self.open(pid, window) if window else None

    def open(self, pid, kind="Main"):
        self.next_window += 2
        self.wins.append(Window(self.next_window, pid, kind))
        return self.next_window

    def end(self, pid):
        self.procs.pop(pid, None)
        self.wins = [window for window in self.wins if window.pid != pid]

    # What free_memory_windows.Windows offers
    def memory(self):
        return self.free, 16 * GIB

    def windows_folder(self):
        return "C:\\Windows"

    def is_administrator(self):
        return self.administrator

    def processes(self):
        return list(self.procs.values())

    def windows(self):
        return list(self.wins)

    def owner(self, pid, started):
        process = self.procs.get(pid)
        return self.owners.get(pid) if process and process.started == started else None

    def alive(self, pid, started):
        process = self.procs.get(pid)
        if process is not None and not process.path:
            return None
        return process is not None and process.started == started

    def about(self, path):
        return self.abouts[path]

    def ask_to_close(self, handle, pid, started, path):
        """As the real one: it looks again itself."""
        process = self.procs.get(pid)
        if process is None or process.started != started or fm.fold(process.path) != fm.fold(path):
            return False
        if not any(window.handle == handle and window.pid == pid for window in self.wins):
            return False
        act = self.behaviour.get(pid, "close")
        if act == "question open":
            return False
        if act == "refused":
            raise OSError(5, "Access is denied")
        self.posted.append((handle, pid))
        if act == "close":
            self.wins = [window for window in self.wins if window.handle != handle]
            if not any(window.pid == pid for window in self.wins):
                self.end(pid)
        elif act == "tray":
            self.wins = [window for window in self.wins if window.handle != handle]
        return True


class Case(unittest.TestCase):
    def setUp(self):
        self.pc = FakeWindows()
        self.model = FreeMemory(self.pc)

    def names(self):
        return [program.name for program in self.model.read().programs]

    def app(self, name="Paint.exe", pid=100, path=None, **more):
        more.setdefault("window", "Main")
        return self.pc.start(name, pid, f"C:\\Program Files\\Apps\\{name}" if path is None else path, **more)


class ListTests(Case):
    def test_the_programs_people_have_open_are_listed_biggest_first(self):
        for number, (name, path, about, memory) in enumerate((
                ("chrome.exe", CHROME, About("Google Chrome", "Google LLC", "Google Chrome"), 900 * MIB),
                ("firefox.exe", "C:\\Program Files\\Mozilla Firefox\\firefox.exe",
                 About("Firefox", "Mozilla Corporation", "Firefox"), 800 * MIB),
                ("msedge.exe", "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe",
                 About("Microsoft Edge", "Microsoft Corporation", "Microsoft Edge"), 700 * MIB),
                ("Discord.exe", f"{HOME}\\Discord\\app-1.0\\Discord.exe", About("Discord", "Discord Inc.", "Discord"),
                 600 * MIB),
                ("Spotify.exe", "C:\\Program Files\\WindowsApps\\SpotifyAB.SpotifyMusic_1_x64\\Spotify.exe",
                 About("Spotify", "Spotify Ltd", "Spotify"), 500 * MIB),
                ("ms-teams.exe", "C:\\Program Files\\WindowsApps\\MSTeams_1_x64\\ms-teams.exe",
                 About("Microsoft Teams", "Microsoft Corporation", "Microsoft Teams"), 450 * MIB),
                ("Code.exe", f"{HOME}\\Programs\\Microsoft VS Code\\Code.exe",
                 About("Visual Studio Code", "Microsoft Corporation", "Visual Studio Code"), 400 * MIB),
                ("WINWORD.EXE", "C:\\Program Files\\Microsoft Office\\root\\Office16\\WINWORD.EXE",
                 About("Microsoft Word", "Microsoft Corporation", "Microsoft Office"), 300 * MIB),
                ("Photoshop.exe", "C:\\Program Files\\Adobe\\Adobe Photoshop 2025\\Photoshop.exe",
                 About("Adobe Photoshop 2025", "Adobe", "Adobe Photoshop"), 250 * MIB),
                ("obs64.exe", "C:\\Program Files\\obs-studio\\bin\\64bit\\obs64.exe", About("OBS Studio", "OBS", "OBS"),
                 200 * MIB),
                ("Game.exe", "D:\\SteamLibrary\\steamapps\\common\\Some Game\\Game.exe", About("Some Game", "Studio"),
                 150 * MIB))):
            self.pc.start(name, 100 + number, path, memory=memory, window="Main", about=about)
        self.assertEqual(self.names(), ["Google Chrome", "Firefox", "Microsoft Edge", "Discord", "Spotify",
                                        "Microsoft Teams", "Visual Studio Code", "Microsoft Word",
                                        "Adobe Photoshop 2025", "OBS Studio", "Some Game"])

    def test_forty_processes_are_one_row_with_all_their_memory(self):
        self.pc.start("chrome.exe", 200, CHROME, memory=300 * MIB, window="Chrome_WidgetWin_1", about=About("Google Chrome"))
        for pid in range(201, 240):
            self.pc.start("chrome.exe", pid, CHROME.upper(), parent=200, memory=50 * MIB)
        self.pc.start("chrome.exe", 300, CHROME, memory=9 * GIB, session=2)     # another person's, signed in too
        program, = self.model.read().programs
        self.assertEqual((program.count, program.memory), (40, (300 + 39 * 50) * MIB))
        self.assertEqual(len(program.targets), 1)

    def test_the_web_parts_an_app_started_count_with_it(self):
        web = "C:\\Program Files (x86)\\Microsoft\\EdgeWebView\\Application\\1\\msedgewebview2.exe"
        self.app("Teams.exe", 100, memory=200 * MIB)
        self.pc.start("msedgewebview2.exe", 101, web, parent=100, memory=500 * MIB)
        self.pc.start("msedgewebview2.exe", 102, web, parent=101, memory=300 * MIB)
        self.pc.start("msedgewebview2.exe", 103, web, parent=5, memory=700 * MIB)      # some other app's
        program, = self.model.read().programs
        self.assertEqual((program.memory, program.count, len(program.targets)), (1000 * MIB, 3, 1))

    def test_no_window_means_not_listed(self):
        self.app(window=None)
        self.assertEqual(self.names(), [])

    def test_at_most_twelve_and_nothing_small(self):
        for number in range(20):
            self.app(f"App{number:02}.exe", 100 + number, memory=(500 - number) * MIB)
        self.app("Tiny.exe", 400, memory=fm.SMALLEST - 1)
        reading = self.model.read()
        self.assertEqual([program.name for program in reading.programs], [f"App{n:02}" for n in range(12)])
        self.assertEqual(len(reading.allowed), 21)

    def test_nothing_open_is_an_empty_list(self):
        reading = self.model.read()
        self.assertEqual((reading.programs, reading.free, reading.total), ((), 5 * GIB, 16 * GIB))
        self.assertEqual(self.model.close(()), Closing())

    def test_names_come_from_the_file_and_stay_one_clean_line(self):
        self.app("ű.exe", 100, about=About("Árvíztűrő\ttükörfúrógép\r\n 日本語 \u202e"))
        self.app("Só-bors.exe", 101, about=About("  "), memory=GIB // 2)
        self.app("Long.exe", 102, about=About("x" * 500), memory=GIB // 4)
        names = self.names()
        self.assertEqual(names[:2], ["Árvíztűrő tükörfúrógép 日本語", "Só-bors"])
        self.assertEqual((len(names[2]), names[2][-1]), (fm.NAME_LENGTH, "…"))

    def test_two_programs_with_one_name_say_which_file(self):
        self.app("a.exe", 100, about=About("Editor"))
        self.app("b.exe", 101, about=About("Editor"), memory=GIB // 2)
        self.assertEqual(self.names(), ["Editor (a.exe)", "Editor (b.exe)"])


class NeverListedTests(Case):
    def never(self, name, path=None, why=None, **more):
        """``name`` open with a window and a lot of memory: not on the list, next to a program that is."""
        self.pc = FakeWindows()
        self.model = FreeMemory(self.pc)
        self.app()
        self.app(name, 150, path, **more)
        self.assertEqual(self.names(), ["Paint"], why or name)

    def test_windows_own_parts(self):
        for name in ("Taskmgr.exe", "SystemSettings.exe", "ApplicationFrameHost.exe", "explorer.exe", "mmc.exe"):
            self.never(name)
        self.never("anything.exe", "C:\\WINDOWS\\System32\\anything.exe")
        self.never("anything.exe", "c:\\windows\\SystemApps\\Microsoft.X\\anything.exe")
        self.never("x.exe", about=About("Some Tool", "Microsoft Corporation", "Microsoft® Windows® Operating System"))
        self.never("Notepad.exe", "C:\\Program Files\\WindowsApps\\Microsoft.WindowsNotepad_11_x64\\Notepad\\Notepad.exe")
        self.never("Calc.exe", window="ApplicationFrameWindow")
        self.never("Calc.exe", window="Windows.UI.Core.CoreWindow")
        # A folder that only starts the same isn't Windows'
        self.app("Fine.exe", 170, "C:\\WindowsTools\\Fine.exe")
        self.assertIn("Fine", self.names())

    def test_steam_and_its_helpers(self):
        for name in ("steam.exe", "steamwebhelper.exe", "SteamService.exe", "GameOverlayUI.exe", "steamerrorreporter64.exe"):
            self.never(name, f"C:\\Program Files (x86)\\Steam\\{name}")
        # its window, from a folder of any other name
        self.never("steamwebhelper.exe", "D:\\Games\\bin\\cef\\steamwebhelper.exe")
        self.never("helper.exe", "D:\\Other\\helper.exe", about=About("Client Helper", "Valve Corporation"))

    def test_what_steam_started_unless_it_is_a_game(self):
        self.app()
        self.pc.start("steam.exe", 50, "D:\\Steam\\steam.exe")
        self.app("tool.exe", 51, "E:\\Elsewhere\\tool.exe", parent=50)
        self.assertEqual(self.names(), ["Paint"])
        self.app("Game.exe", 52, "D:\\Steam\\steamapps\\common\\Some Game\\Game.exe", parent=50)
        self.assertEqual(self.names(), ["Game", "Paint"])

    def test_ark_its_server_and_steamcmd(self):
        for name in ("ShooterGame.exe", "ShooterGame_BE.exe", "ShooterGameServer.exe", "ArkAscended.exe",
                     "ArkAscendedServer.exe", "BEService.exe", "steamcmd.exe", "ARK Server Manager.exe",
                     "Ark_Server-Manager.exe"):
            self.never(name)
        self.never("renamed.exe", "D:\\srv\\ShooterGame\\Binaries\\Win64\\renamed.exe")
        self.never("launcher.exe", "D:\\SteamLibrary\\steamapps\\common\\ARK\\launcher.exe")
        self.never("host.exe", about=About("ARK: Survival Evolved"))

    def test_any_other_game_server(self):
        for name in ("PalServer.exe", "valheim_server.exe", "DedicatedServer64.exe"):
            self.never(name)
        self.never("world.exe", about=About("Dedicated Server"))
        self.never("javaw.exe", "C:\\Program Files\\Java\\bin\\javaw.exe")

    def test_connect_its_network_part_and_what_it_started(self):
        self.never("sharever-netd.exe")
        self.never("Sharever Connect.exe", "E:\\Copy\\Sharever Connect.exe")
        self.never("helper.exe", f"{HOME}\\Programs\\Sharever Connect\\bin\\helper.exe")
        self.never("any.exe", parent=10)                                  # Connect's child
        self.pc.start("middle.exe", 60, "C:\\m\\middle.exe", parent=10)
        self.app("grandchild.exe", 61, parent=60)
        self.assertEqual(self.names(), ["Paint"])

    def test_the_program_that_started_connect(self):
        self.app("Total.exe", 40)
        self.pc.procs[40] = replace(self.pc.procs[40], started=1)
        self.pc.procs[10] = replace(self.pc.procs[10], parent=40)
        self.assertEqual(self.names(), [])

    def test_security_programs(self):
        for name in ("MsMpEng.exe", "AvastUI.exe", "egui.exe", "mbam.exe", "bdagent.exe"):
            self.never(name)
        self.never("scan.exe", "C:\\ProgramData\\Microsoft\\Windows Defender\\Platform\\4\\scan.exe")
        for company in ("AO Kaspersky Lab", "ESET, spol. s r.o.", "Bitdefender", "McAfee, LLC", "AVG Technologies",
                        "Gen Digital Inc.", "Malwarebytes", "F-Secure Corporation", "Sophos Limited", "Dr.Web",
                        "Trend Micro Inc.", "Avira Operations GmbH"):
            self.never("ui.exe", about=About("Control Panel", company), why=company)

    def test_screen_readers_and_other_help(self):
        for name in ("nvda.exe", "jfw.exe", "ZoomText.exe", "Magnify.exe", "osk.exe", "AutoHotkey64.exe"):
            self.never(name)
        self.never("reader.exe", about=About("Reader", "NV Access"))
        self.never("eyes.exe", about=About("Control", "Tobii AB"))
        self.never("unknown.exe", owner=Owner(True, False, assistive=True))      # may drive other programs

    def test_remote_control(self):
        for name in ("TeamViewer.exe", "AnyDesk.exe", "rustdesk.exe", "parsecd.exe", "mstsc.exe", "tvnviewer.exe"):
            self.never(name)
        self.never("support.exe", about=About("Quick support", "TeamViewer Germany GmbH"))

    def test_terminals_and_programs_that_run_a_job(self):
        for name in ("WindowsTerminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "claude.exe", "Claude Setup.exe",
                     "python.exe", "pythonw3.13.exe", "node.exe", "setup-x64.exe", "unins000.exe", "App Installer.exe",
                     "vmware.exe", "Docker Desktop.exe", "Update.exe"):
            self.never(name)
        self.never("tool.exe", window="ConsoleWindowClass")
        self.never("tool.exe", window="CASCADIA_HOSTING_WINDOW_CLASS")
        self.never("host.exe", about=About("Claude", "Anthropic, PBC"))

    def test_a_program_with_a_terminal_or_server_in_it(self):
        for child in ("powershell.exe", "conhost.exe", "bash.exe", "python.exe", "claude.exe", "steamcmd.exe",
                      "ShooterGameServer.exe", "setup.exe"):
            with self.subTest(child):
                self.pc = FakeWindows()
                self.model = FreeMemory(self.pc)
                self.app()
                self.app("Editor.exe", 150)
                self.pc.start("Editor.exe", 151, "C:\\Program Files\\Apps\\Editor.exe", parent=150)
                self.assertEqual(self.names(), ["Editor", "Paint"])
                self.pc.system(child, 152, "", parent=151)        # not even readable: its name is enough
                self.assertEqual(self.names(), ["Paint"])

    def test_a_browsers_add_on_helper_is_no_job_but_a_server_is(self):
        self.pc.start("chrome.exe", 200, CHROME, window="Main", about=About("Google Chrome"))
        self.pc.start("cmd.exe", 201, "C:\\Windows\\System32\\cmd.exe", parent=200)
        self.assertEqual(self.names(), ["Google Chrome"])
        self.pc.start("ShooterGameServer.exe", 202, "D:\\s\\ShooterGameServer.exe", parent=201)
        self.assertEqual(self.names(), [])

    def test_graphics_drivers_and_vpns(self):
        for name in ("RadeonSoftware.exe", "nvcplui.exe", "MSIAfterburner.exe", "openvpn-gui.exe", "tailscale-ipn.exe"):
            self.never(name)
        self.never("panel.exe", about=About("App", "NVIDIA Corporation"))
        self.never("panel.exe", about=About("Mullvad VPN"))

    def test_another_persons_or_an_administrators_program(self):
        self.never("Other.exe", owner=Owner(False, False))
        self.never("Admin.exe", owner=Owner(True, True))
        self.never("Unknown.exe", owner=None)

    def test_one_window_as_administrator_keeps_the_whole_program_out(self):
        self.app("Editor.exe", 150)
        self.app("Editor.exe", 151, owner=Owner(True, True))
        self.assertEqual(self.names(), [])

    def test_anything_that_cannot_be_read(self):
        self.never("Secret.exe", path="")
        self.never("Net.exe", "\\\\nas\\tools\\Net.exe")
        self.never("NoMemory.exe", memory=None)
        self.app("NoWords.exe", 160)
        self.assertEqual(self.names(), ["Nowords", "Paint"])
        self.pc.abouts["C:\\Program Files\\Apps\\NoWords.exe"] = None      # the file itself can't be read
        self.assertEqual(self.names(), ["Paint"])
        self.app("NoClass.exe", 161)
        self.pc.wins[-1] = replace(self.pc.wins[-1], kind="")
        self.assertEqual(self.names(), ["Paint"])

    def test_a_window_whose_process_started_after_the_list(self):
        self.pc.wins.append(Window(77, 999, "Main"))
        self.assertEqual(self.names(), [])

    def test_the_folders_connect_keeps_server_files_in(self):
        self.app("tool.exe", 150, "D:\\Hosting\\tools\\tool.exe")
        self.assertEqual(self.names(), ["Tool"])
        self.assertEqual(FreeMemory(self.pc, protect=("D:\\Hosting",)).read().programs, ())

    def test_nothing_at_all_when_connect_runs_as_administrator(self):
        self.app()
        program = self.model.read().programs
        self.pc.administrator = True
        self.assertEqual(self.model.read().allowed, ())
        self.assertEqual(self.model.close(program).asked, frozenset())
        self.assertEqual(self.pc.posted, [])

    def test_a_reused_parent_pid_is_no_parent(self):
        """Windows gives a pid again: Paint's long-gone starter had the pid Connect has now."""
        self.app()                                                       # started after Connect: its child, really
        self.pc.procs[100] = replace(self.pc.procs[100], parent=10)
        self.assertEqual(self.names(), [])
        self.pc.procs[100] = replace(self.pc.procs[100], started=1)      # started before Connect: it can't be
        self.assertEqual(self.names(), ["Paint"])

    def test_parents_in_a_circle_end(self):
        self.app("A.exe", 150, parent=151)
        self.app("B.exe", 151, parent=150)
        self.pc.procs[150] = replace(self.pc.procs[150], started=0)
        self.model.read()


class CloseTests(Case):
    def test_only_the_chosen_program_is_asked(self):
        window = self.app()
        self.app("Other.exe", 101)
        paint = next(program for program in self.model.read().programs if program.name == "Paint")
        closing = self.model.close([paint])
        self.assertEqual(self.pc.posted, [(window, 100)])
        self.assertEqual(self.model.status(closing), {paint.key: CLOSED})

    def test_a_reused_pid_is_never_asked(self):
        self.app()
        program, = self.model.read().programs
        self.pc.end(100)
        for path in ("C:\\Program Files\\Apps\\Paint.exe", "C:\\Program Files\\Apps\\Other.exe"):   # same program or not
            self.pc.start("New.exe", 100, path, about=About("New"))
            self.pc.wins.append(Window(program.targets[0].window, 100, "Main"))   # even with the same window handle
            closing = self.model.close([program])
            self.assertEqual((self.pc.posted, closing.asked), ([], frozenset()))
            self.assertEqual(self.model.status(closing), {program.key: CLOSED})   # what was shown is gone
            self.pc.end(100)

    def test_a_window_that_passed_to_another_program_is_never_asked(self):
        window = self.app()
        program, = self.model.read().programs
        self.app("Other.exe", 101, window=None)
        self.pc.wins = [Window(window, 101, "Main")]
        self.assertEqual(self.model.close([program]).asked, frozenset())
        self.assertEqual(self.pc.posted, [])

    def test_a_window_opened_after_the_look_is_not_asked(self):
        window = self.app()
        program, = self.model.read().programs
        self.pc.open(100)
        closing = self.model.close([program])
        self.assertEqual(self.pc.posted, [(window, 100)])
        self.assertEqual(self.model.status(closing), {program.key: OPEN})

    def test_a_rule_that_applies_by_now_stops_it(self):
        self.app()
        program, = self.model.read().programs
        self.pc.start("ShooterGameServer.exe", 160, "D:\\s\\ShooterGameServer.exe", parent=100)
        closing = self.model.close([program])
        self.assertEqual(self.pc.posted, [])
        self.assertEqual(self.model.status(closing), {program.key: LEFT_ALONE})

    def test_one_that_asks_to_save_stays_open_and_closes_later(self):
        self.app()
        self.pc.behaviour[100] = "ask"
        program, = self.model.read().programs
        closing = self.model.close([program])
        self.assertEqual(self.model.status(closing), {program.key: OPEN})
        self.pc.end(100)                                                  # the player answered
        self.assertEqual(self.model.status(closing), {program.key: CLOSED})

    def test_one_with_its_question_open_is_left_alone(self):
        self.app()
        self.pc.behaviour[100] = "question open"
        program, = self.model.read().programs
        self.assertEqual(self.model.status(self.model.close([program])), {program.key: LEFT_ALONE})

    def test_one_that_goes_to_the_tray(self):
        self.app()
        self.pc.behaviour[100] = "tray"
        program, = self.model.read().programs
        self.assertEqual(self.model.status(self.model.close([program])), {program.key: IN_BACKGROUND})

    def test_one_that_closed_by_itself(self):
        self.app()
        program, = self.model.read().programs
        self.pc.end(100)
        closing = self.model.close([program])
        self.assertEqual((self.pc.posted, self.model.status(closing)), ([], {program.key: CLOSED}))

    def test_access_denied_stops_only_that_program(self):
        self.app()
        other = self.app("Other.exe", 101, memory=GIB // 2)
        self.pc.behaviour[100] = "refused"
        closing = self.model.close(self.model.read().programs)
        self.assertEqual(self.pc.posted, [(other, 101)])
        self.assertEqual(sorted(self.model.status(closing).values()), [CLOSED, LEFT_ALONE])

    def test_one_that_cannot_be_read_any_more_is_never_called_closed(self):
        self.app()
        self.pc.behaviour[100] = "ask"
        program, = self.model.read().programs
        closing = self.model.close([program])
        self.pc.procs[100] = Proc(100, 5, "Paint.exe")
        self.assertEqual(self.model.status(closing), {program.key: OPEN})

    def test_a_list_that_cannot_be_read_closes_nothing(self):
        self.app()
        programs = self.model.read().programs
        self.pc.processes = lambda: (_ for _ in ()).throw(OSError(8, "no"))
        with self.assertRaises(OSError):
            self.model.close(programs)
        self.assertEqual(self.pc.posted, [])

    def test_freed_is_measured_and_never_negative(self):
        self.assertEqual((fm.freed(5, 9), fm.freed(9, 5)), (4, 0))


class PrivacyTests(Case):
    def test_the_log_has_counts_only(self):
        self.app("Diary.exe", 100, about=About("Anna's Diary"))
        self.pc.behaviour[100] = "refused"
        with self.assertLogs("sharever_connect.free_memory", logging.INFO) as caught:
            self.model.close(self.model.read().programs)
        text = "\n".join(caught.output)
        self.assertIn("1 programs listed", text)
        for word in ("Diary", "diary", "Anna", "C:\\", ".exe"):
            self.assertNotIn(word, text)
        self.assertNotIn("Diary", repr(replace(self.model.read().programs[0], key="")))

    def test_no_titles_and_no_force_anywhere(self):
        import ast
        from pathlib import Path
        folder = Path(fm.__file__).parent
        for name in ("free_memory.py", "free_memory_windows.py", "views/free_memory.py"):
            tree = ast.parse((folder / name).read_text(encoding="utf-8"))
            words = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
            words |= {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
            words |= {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                      and isinstance(node.value, str) and " " not in node.value}
            for bad in ("GetWindowTextW", "GetWindowTextLengthW", "TerminateProcess", "NtTerminateProcess", "EndTask",
                        "SendMessageW", "SendMessageTimeoutW", "RmShutdown", "ShellExecuteW", "taskkill", "terminate",
                        "kill", "subprocess", "runas"):
                self.assertNotIn(bad, words, name)


if __name__ == "__main__":
    unittest.main()
