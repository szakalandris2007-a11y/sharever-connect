"""The tests' own guard (tests/isolation.py): nothing leaves this PC, its real folders stay unread, a test that tries
fails, and its windows go with it."""

import inspect
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget

from sharever_connect import (ark_process, client_mods, client_mods_qt, game_discovery, map_access, mod_pictures,
                              workshop_search)
from tests import isolation

APP = QApplication.instance() or QApplication([])
ELSEWHERE = "192.0.2.1"   # an address kept for documents: nobody has it


def outcome(work):
    """The result of a test of its own that runs ``work(test)``."""
    class Inner(unittest.TestCase):
        def runTest(self):
            work(self)

    result = unittest.TestResult()
    Inner().run(result)
    return result


class Network(unittest.TestCase):
    def refused(self, work, error=OSError):
        with isolation.expected() as seen:
            with self.assertRaises(error):
                work()
        self.assertEqual(len(seen), 1, seen)
        return seen[0][0]

    def test_another_computer_is_never_reached(self):
        with socket.socket() as sock:
            self.assertIn(ELSEWHERE, self.refused(lambda: sock.connect((ELSEWHERE, 443))))
        with socket.socket() as sock:
            self.assertIn(ELSEWHERE, self.refused(lambda: sock.connect_ex((ELSEWHERE, 443))))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            self.assertIn(ELSEWHERE, self.refused(lambda: sock.sendto(b"x", (ELSEWHERE, 27015))))
        self.assertIn("api.steampowered.com",
                      self.refused(lambda: socket.getaddrinfo("api.steampowered.com", 443), socket.gaierror))

    def test_qt_doesnt_reach_one_either(self):
        manager = QNetworkAccessManager()
        self.assertIn("sharever.app", self.refused(lambda: manager.get(QNetworkRequest(QUrl("https://sharever.app/x")))))

    def test_this_pc_answers_as_ever(self):
        with socket.create_server(("127.0.0.1", 0)) as server, \
                socket.create_connection(server.getsockname(), timeout=5):
            pass


@unittest.skipUnless(os.name == "nt", "Windows' folders")
class Folders(unittest.TestCase):
    LOOKS = (("open", lambda path: open(path, "rb")), ("list", os.listdir), ("scan", os.scandir), ("stat", os.stat),
             ("lstat", os.lstat))
    REAL = r"C:\Program Files (x86)\Steam\steamapps\libraryfolders.vdf"

    def test_the_real_steam_ark_and_sharever_folders_stay_unread(self):
        folders = isolation._folders
        self.assertTrue(any(folder.endswith("\\steam\\") for folder in folders), folders)
        self.assertTrue(any(folder.endswith("\\sharever\\") for folder in folders), folders)
        for folder in folders:
            for name, look in self.LOOKS:
                for path in (folder + "x", Path(folder) / "x", folder.rstrip("\\"), folder.replace("\\", "/") + "x"):
                    with self.subTest(folder=folder, look=name, path=path), isolation.expected() as seen:
                        with self.assertRaises(FileNotFoundError):
                            look(path)
                    self.assertTrue(seen, f"{name} {path}")
            with isolation.expected() as seen:
                self.assertFalse(os.path.isdir(folder) or os.path.isfile(folder) or os.path.exists(folder))
                self.assertFalse(Path(folder).exists())
            self.assertGreaterEqual(len(seen), 4)

    def test_only_those_folders(self):
        self.assertFalse(isolation.real_path(r"C:\Program Files (x86)\SteamyBooks\x"))
        self.assertFalse(isolation.real_path(r"C:\Games\ARK\ShooterGame"))
        self.assertFalse(isolation.real_path(3), "a file already open")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "Steam").mkdir()
            self.assertEqual(os.listdir(folder), ["Steam"], "a test's own Steam folder")

    def test_the_app_data_folders_are_this_runs_own_also_in_a_process_a_test_starts(self):
        own = os.environ["LOCALAPPDATA"]
        self.assertFalse(isolation.real_path(os.path.join(own, "Sharever")))
        self.assertIn(os.path.normcase(tempfile.gettempdir()), os.path.normcase(own))
        code = "import os, tests; from tests import isolation; print(os.environ['LOCALAPPDATA']); print(isolation._folders)"
        done = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], text=True,
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(done.stdout.splitlines(), [own, repr(isolation._folders)], done.stderr[-2000:])
        self.assertTrue(os.path.isdir(own), "the child leaves its parent's folder alone")


class Discovery(unittest.TestCase):
    def test_no_game_is_found_and_steam_is_not_asked(self):
        found = game_discovery.discover()
        self.assertEqual((found.steam_roots, found.libraries, found.installations), ((), (), ()))
        self.assertIsNone(client_mods_qt._find_game())
        self.assertEqual(map_access.find_client(), (None, None))
        self.assertEqual(client_mods.fetch_details(["731604991"]), {})
        self.assertEqual(client_mods_qt.ClientModsModel.__init__.__kwdefaults__["details"](["731604991"]), {})

    def test_a_server_or_game_running_on_this_pc_is_not_seen(self):
        running = [mock.Mock(info={"name": name}) for name in ("ShooterGameServer.exe", "ShooterGame.exe", "other.exe")]
        import psutil
        inner = inspect.getclosurevars(psutil.process_iter).nonlocals["real_iter"]
        self.assertEqual(inner.__module__, "psutil", "this PC's own list is behind the stub")
        cell = next(cell for cell, name in zip(psutil.process_iter.__closure__, psutil.process_iter.__code__.co_freevars)
                    if name == "real_iter")
        cell.cell_contents = lambda *_: iter(running)
        self.addCleanup(setattr, cell, "cell_contents", inner)
        self.assertEqual(list(psutil.process_iter(("name",))), running[2:])
        self.assertFalse(ark_process.uses_executable(Path("C:/x/ShooterGameServer.exe")))

    def test_a_test_with_an_opener_of_its_own_still_asks_it(self):
        asked = []

        def opener(request, timeout):
            asked.append(request.full_url)
            raise OSError("offline")
        self.assertEqual(client_mods.fetch_details(["731604991"], opener), {})
        self.assertEqual(len(asked), 1)


class Failing(unittest.TestCase):
    def test_a_test_that_reaches_out_fails_even_when_the_app_hides_it(self):
        def quiet(_test):
            try:
                socket.create_connection((ELSEWHERE, 443), timeout=1)
            except OSError:
                pass   # as the app does

        with isolation.expected():
            result = outcome(quiet)
        self.assertEqual(len(result.failures), 1, result.errors)
        self.assertIn(ELSEWHERE, result.failures[0][1])

    def test_on_a_thread_of_its_own_too(self):
        def quiet(_test):
            def ask():
                try:
                    socket.getaddrinfo("steamcommunity.com", 443)
                except OSError:
                    pass
            thread = threading.Thread(target=ask, name="asker")
            thread.start()
            thread.join()

        with isolation.expected():
            result = outcome(quiet)
        self.assertIn("on thread asker", result.failures[0][1])

    def test_a_test_that_stays_here_passes(self):
        self.assertTrue(outcome(lambda _test: None).wasSuccessful())


class Windows(unittest.TestCase):
    def test_a_window_a_test_leaves_goes_with_it_though_its_signals_hold_it(self):
        def leave(_test):
            page = QWidget()
            page.setObjectName("left-behind")
            press = QPushButton("x", page)
            press.clicked.connect(lambda: page.hide())   # Python's collector can't see this hold
            page.show()

        self.assertTrue(outcome(leave).wasSuccessful())
        self.assertEqual([w for w in APP.topLevelWidgets() if w.objectName() == "left-behind"], [])

    def test_a_window_made_before_the_test_stays(self):
        page = QWidget()
        page.setObjectName("shared")
        outcome(lambda _test: page.show())
        self.assertEqual([w.objectName() for w in APP.topLevelWidgets() if w.objectName() == "shared"], ["shared"])


class Stores(unittest.TestCase):
    def test_what_a_test_puts_in_the_stores_for_all_screens_goes_with_it(self):
        class Leaving(unittest.TestCase):
            def runTest(self):
                mod_pictures.shared("no folder here").urls["731604991"] = "https://images.steamusercontent.com/ugc/1/A/"
                workshop_search.use_server(lambda *args: None)

        before = mod_pictures._shared, workshop_search._shared, workshop_search._server
        result = unittest.TestResult()
        with mock.patch.object(mod_pictures, "_shared", None):
            Leaving().run(result)
            self.assertIsNone(mod_pictures._shared)
        self.assertTrue(result.wasSuccessful(), result.errors)
        self.assertEqual((mod_pictures._shared, workshop_search._shared, workshop_search._server), before)


class LayoutItems(unittest.TestCase):
    def test_reading_a_layout_leaves_no_item_behind(self):
        """Rows that move between two layouts, read each time: with ``itemAt`` alone the process crashed here."""
        code = ("from PySide6.QtCore import QRegularExpression\nfrom PySide6.QtGui import QRegularExpressionValidator\n"
                "from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget\n"
                "from tests.isolation import widgets_in\napp = QApplication([])\npages = [QWidget(), QWidget()]\n"
                "layouts = [QVBoxLayout(page) for page in pages]\nrows = [QLabel('x') for _ in range(100)]\n"
                "for _ in range(100):\n    for layout in layouts:\n        for row in rows: layout.addWidget(row)\n"
                "        assert widgets_in(layout) == rows\n"
                "        kept = [QRegularExpressionValidator(QRegularExpression('x'), pages[0]) for _ in range(20)]\n"
                "print('done')\n")
        done = subprocess.run([sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1], text=True,
                              capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "done"), done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
