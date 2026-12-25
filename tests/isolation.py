"""The tests depend on this repository only: not on the PC's Steam, ARK or Sharever folders, and not on the network.

``install()`` (tests/__init__.py calls it once) does four things:

- %LOCALAPPDATA% and %APPDATA% are empty folders of this run's own, also for the processes a test starts.
- game discovery finds nothing by itself: no drives, no Steam. A test that looks for games hands ``discover`` its
  own folders (``steam_roots``, ``drives``, ``manual``, ``managed``), and Steam's mod details are {} without an
  ``opener`` of the test's own.
- a guard refuses what still goes out: a connection or name lookup for another computer (Python's and Qt's), and
  any look into the real Steam, ARK or Sharever folders. The app sees an offline PC and a missing file.
- a refused call fails the test it happened in, with the place it came from. The app handles an OSError quietly,
  so without this a test could depend on the PC for months and nobody would know.

After each test it also deletes the windows the test left (``sweep``), and collects once when the test closed some.
What the app keeps once for all its screens (the pictures, the Workshop search) is again what it was before the test:
a picture's address that one test made up was looked up by another one (24 Dec).
"""

import atexit
import gc
import ipaddress
import os
import shutil
import socket
import sys
import tempfile
import threading
import traceback
import unittest
from contextlib import contextmanager
from types import SimpleNamespace

LOCAL_NAMES = {"localhost", "localhost.localdomain", ""}
SERVER_FOLDERS = ("Steam", "SteamLibrary", "SteamCMD", "ARK Survival Evolved Dedicated Server", "ARK Dedicated Server",
                  "ARK Survival Ascended Dedicated Server", "ARK Server", "ARKServer")

refused = []   # (what, where it came from) of every refused call since the last test that was checked
_lock = threading.Lock()


# The guard --------------------------------------------------------------------------------------------------
def local_host(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if host is None or str(host).lower() in LOCAL_NAMES:
        return True
    try:
        return ipaddress.ip_address(str(host).split("%")[0]).is_loopback
    except ValueError:
        return False


def _steam_from_registry():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            return [winreg.QueryValueEx(key, "SteamPath")[0]]
    except (ImportError, OSError):
        return []


def _plain(path):
    text = path.replace("/", "\\").lower()
    return text[4:] if text.startswith("\\\\?\\") else text


def real_folders():
    """The PC's own Steam, ARK server and Sharever folders, as ``_plain`` prefixes. Only names: nothing is read
    but Steam's path in the registry."""
    if os.name != "nt":
        return ()
    found = _steam_from_registry()
    found += [f"{letter}:\\{name}" for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" for name in SERVER_FOLDERS]
    for variable, name in (("ProgramFiles(x86)", "Steam"), ("ProgramFiles", "Steam"), ("LOCALAPPDATA", "Sharever"),
                           ("LOCALAPPDATA", "Sharever Connect"), ("APPDATA", "Sharever")):
        if os.environ.get(variable):
            found.append(os.path.join(os.environ[variable], name))
    return tuple(sorted({_plain(path).rstrip("\\") + "\\" for path in found}))


_folders = ()
REAL = "SHAREVER_TESTS_REAL_FOLDERS"   # set for the processes a test starts: they guard the same folders


def _own_app_data():
    """Swap %LOCALAPPDATA% and %APPDATA% for empty folders; returns the PC's own folders to guard."""
    if REAL in os.environ:   # a process a test started: its parent's folders are in the environment already
        return tuple(os.environ[REAL].split("|"))
    folders = real_folders()
    if os.name == "nt":
        own = tempfile.mkdtemp(prefix="sharever-tests-")
        atexit.register(shutil.rmtree, own, ignore_errors=True)
        for variable, name in (("LOCALAPPDATA", "Local"), ("APPDATA", "Roaming")):
            os.environ[variable] = os.path.join(own, name)
            os.mkdir(os.environ[variable])
        os.environ[REAL] = "|".join(folders)
    return folders


def real_path(path):
    if type(path) is not str:
        try:
            path = os.fspath(path)
        except TypeError:
            return False   # a file descriptor
        if isinstance(path, bytes):
            path = os.fsdecode(path)
    return (_plain(path) + "\\").startswith(_folders)


def _refuse(what):
    where = "".join(traceback.format_stack(sys._getframe(2), 12))
    with _lock:
        refused.append((what, f"on thread {threading.current_thread().name}:\n{where}"))


def _refuse_path(path):
    _refuse(f"read {os.fspath(path)}")


def _audit(event, args):
    if event == "open":
        path = args[0]
        if type(path) is str and real_path(path):
            _refuse_path(path)
            raise FileNotFoundError(2, "tests don't read this PC's Steam, ARK or Sharever folders", path)
    elif event in ("os.listdir", "os.scandir"):
        path = args[0]
        if path is not None and real_path(path):
            _refuse_path(path)
            raise FileNotFoundError(2, "tests don't read this PC's Steam, ARK or Sharever folders", str(path))
    elif event == "socket.sendto":
        address = args[1]
        if isinstance(address, tuple) and address and not local_host(address[0]):
            _refuse(f"sent to {address[0]}")
            raise OSError(f"tests don't reach the network ({address[0]})")
    elif event == "socket.gethostbyname":
        if not local_host(args[0]) and args[0] != socket.gethostname():
            _refuse(f"looked up {args[0]}")
            raise socket.gaierror(f"tests don't reach the network ({args[0]})")


def _guard_sockets():
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo

    def check(address):
        if isinstance(address, tuple) and address and not local_host(address[0]):
            _refuse(f"connected to {address[0]}")
            raise OSError(f"tests don't reach the network ({address[0]})")

    def connect(self, address):
        check(address)
        return real_connect(self, address)

    def connect_ex(self, address):
        check(address)
        return real_connect_ex(self, address)

    def getaddrinfo(host, *args, **kwargs):
        if not local_host(host):
            _refuse(f"looked up {host}")
            raise socket.gaierror(f"tests don't reach the network ({host})")
        return real_getaddrinfo(host, *args, **kwargs)

    socket.socket.connect, socket.socket.connect_ex = connect, connect_ex
    socket.getaddrinfo = getaddrinfo


def _guard_qt():
    try:
        from PySide6.QtNetwork import QNetworkAccessManager
    except ImportError:   # pragma: no cover - the suite needs PySide6 anyway
        return

    def guarded(name):
        real = getattr(QNetworkAccessManager, name)

        def call(self, request, *args, **kwargs):
            host = request.url().host()
            if request.url().scheme() in ("http", "https") and not local_host(host):
                _refuse(f"asked {host} (Qt)")
                raise OSError(f"tests don't reach the network ({host})")
            return real(self, request, *args, **kwargs)
        return call

    for name in ("get", "post", "put", "head", "deleteResource", "sendCustomRequest"):
        setattr(QNetworkAccessManager, name, guarded(name))


def _guard_looks():
    """os.stat and os.path.exists and its like raise no audit event: they are asked here."""
    def raising(real):
        def look(path, *args, **kwargs):
            if real_path(path):
                _refuse_path(path)
                raise FileNotFoundError(2, "tests don't read this PC's Steam, ARK or Sharever folders", str(path))
            return real(path, *args, **kwargs)
        return look

    def false(real):
        def look(path):
            try:
                if real_path(path):
                    _refuse_path(path)
                    return False
            except (TypeError, ValueError):
                pass
            return real(path)
        return look

    os.stat, os.lstat = raising(os.stat), raising(os.lstat)
    for name in ("exists", "lexists", "isfile", "isdir"):
        setattr(os.path, name, false(getattr(os.path, name)))


@contextmanager
def expected():
    """For a test of the guard itself: the calls refused inside don't fail the test, they are its result."""
    with _lock:
        before = list(refused)
        refused.clear()
    seen = []
    try:
        yield seen
    finally:
        with _lock:
            seen.extend(refused)
            refused[:] = before


def _check(test):
    with _lock:
        found = list(refused)
        refused.clear()
    if found:
        test.fail("This test reached outside the repository (tests/isolation.py). A fake is missing:\n\n"
                  + "\n".join(f"{what}, {where}" for what, where in found[:5]))


# What the app finds on this PC: nothing ------------------------------------------------------------------------
def _stub_discovery():
    from sharever_connect import client_mods, client_mods_qt, game_discovery
    game_discovery.local_drives = lambda: ()
    game_discovery.steam_candidates = lambda drives: ()
    game_discovery.shutil = SimpleNamespace(which=lambda name: None)   # PATH leads into Steam's folder on some PCs

    real_details = client_mods.fetch_details

    def details(numbers, opener=None, timeout=20):
        return real_details(numbers, opener, timeout) if opener is not None else {}

    client_mods.fetch_details = client_mods_qt.fetch_details = details
    client_mods_qt.ClientModsModel.__init__.__kwdefaults__["details"] = details


ARK_PROGRAMS = ("shootergame.exe", "shootergame_be.exe", "shootergameserver.exe")


def _stub_processes():
    """The game and the server that run on this PC while the tests do are not the tests' (23 Dec: a world being
    hosted here changed what two tests saw). A test that needs one replaces psutil.process_iter itself."""
    import psutil
    real_iter = psutil.process_iter

    def process_iter(attrs=None, ad_value=None):
        for process in real_iter(attrs, ad_value):
            name = getattr(process, "info", {}).get("name") if attrs and "name" in attrs else None
            if (name or "").casefold() not in ARK_PROGRAMS:
                yield process

    psutil.process_iter = process_iter


# A test's windows go with the test --------------------------------------------------------------------------------
# A page or dialog with no parent that a test only dropped lived on for the rest of the run: its signals hold
# functions that hold it (``button.clicked.connect(lambda: self...)``), and Python's collector can't see into a
# signal. A run kept 950 of them, 70 000 widgets and 1.9 GB, and every later window test took twice as long, mostly
# in garbage collection (23 Dec). A widget several tests share is made in setUpClass or setUpModule.
def _tops():
    widgets = sys.modules.get("PySide6.QtWidgets")
    app = widgets.QApplication.instance() if widgets is not None else None
    return app.topLevelWidgets() if app is not None and isinstance(app, widgets.QApplication) else []


def sweep(before):
    """Delete the top-level widgets that aren't in ``before`` (a list of _tops()) and that nobody owns."""
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent, QTimer
    known = {id(widget) for widget in before}
    left = [widget for widget in _tops() if id(widget) not in known and shiboken6.isValid(widget)
            and widget.parent() is None]
    if not left:
        return
    # What is due runs first: a singleShot(0, widget, work) whose widget is deleted before it fires never lets go
    # of its work, nor of the window that work holds (see test_ui's dispose).
    QCoreApplication.processEvents()
    for widget in left:
        if shiboken6.isValid(widget):
            for timer in widget.findChildren(QTimer):
                timer.stop()
            widget.hide()
            widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def widgets_in(layout):
    """The layout's widgets in order. ``layout.itemAt(i)`` leaves Python an item that Qt deletes when its widget goes
    to another layout; PySide isn't told, and the next object at that address (a field's validator, 23 Dec) ended the
    process with an access violation. Here Python lets go of each item at once."""
    import shiboken6
    found = []
    for index in range(layout.count()):
        item = layout.itemAt(index)
        widget = item.widget()
        shiboken6.invalidate(item)
        if widget is not None:
            found.append(widget)
    return found


_collect = [False]


def give_back_heap():
    """Free what closed windows left in Python. Connect moves its heap into the permanent generation once, after its
    first window is built (frame_clock.settle_heap). The collector never looks there again, so in a run that makes
    thousands of windows, the first one and every closed window tied to it stayed for good, and every later test's
    collection walked them. The frozen part is collected too, and what still lives is frozen again, as the app keeps
    it (no full pass over it inside a motion)."""
    map_art = sys.modules.get("sharever_connect.map_art")
    if map_art is not None and map_art._store is not None:
        map_art._store.fading()   # lets go of closed windows' page fades: each held a picture of its whole window
    if gc.get_freeze_count():
        gc.unfreeze()
        gc.collect()
        gc.freeze()
    else:
        gc.collect()


def collect_after():
    """``give_back_heap`` once, when the running test and all its clean-up are done: during the clean-up the test's
    own list of clean-ups still holds its windows, so a collection there found them alive and froze them."""
    _collect[0] = True


def _kept_for_all():
    from sharever_connect import mod_pictures, workshop_search
    return (mod_pictures, "_shared"), (workshop_search, "_shared"), (workshop_search, "_server")


def _around_each_test():
    from sharever_connect import workshop_search
    real_run, stores = unittest.TestCase.run, (*_kept_for_all(), (workshop_search, "_sizes"))

    def run(self, result=None):
        kept = [getattr(module, name) for module, name in stores]
        workshop_search._sizes = {}   # the sizes one test's mods had are not another's
        before = _tops()   # the wrappers themselves are held, so an id is never used again meanwhile
        self.addCleanup(_check, self)   # added first: it runs last, after the test's own clean-up
        try:
            return real_run(self, result)
        finally:
            sweep(before)
            for (module, name), value in zip(stores, kept):
                setattr(module, name, value)
            if _collect[0]:
                _collect[0] = False
                give_back_heap()

    unittest.TestCase.run = run


def install():
    global _folders
    if _folders:
        return
    _folders = _own_app_data() or ("\\\\no real folders here\\",)
    _stub_discovery()
    _stub_processes()
    _guard_sockets()
    _guard_qt()
    _guard_looks()
    sys.addaudithook(_audit)
    _around_each_test()
