import hashlib
import json
import os
import struct
import threading
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect.ark_dependencies import ensure_dependencies
from sharever_connect.ark_worlds import build_note, check_install
from sharever_connect.game_discovery import (
    APPS, ASA_CLIENT, ASA_SERVER, ASE_CLIENT, ASE_SERVER, MANAGED_MARK, discover,
)
from sharever_connect.preparation_io import PrepareCancelled, PrepareError, extract_bootstrap
from sharever_connect.server_preparation import (
    MANAGED_MARKER, RECEIPT, VALVE, Progress, SteamBuild, _apply_steam_family_sharing, _bootstrap, manifest_progress, open_managed_root, prepare_server,
    edit_server_settings, public_build, verified_executable,
)

BUILD = SteamBuild("21241282", "1100426918788335118", 22_831_022_295, 9_917_407_072)


def image(path, machine=0x8664):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = bytearray(90)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 60, 64)
    data[64:68] = b"PE\0\0"
    struct.pack_into("<HH", data, 68, machine, 1)
    struct.pack_into("<H", data, 88, 0x20B if machine == 0x8664 else 0x10B)
    path.write_bytes(data)
    return path


def manifest(directory, app=ASE_SERVER, install="ARK", *, build=BUILD.build, branch="public", state="4"):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"appmanifest_{app}.acf").write_text(
        '\n'.join(('"AppState" {', f'"appid" "{app}"', f'"installdir" "{install}"',
                   f'"buildid" "{build}"', f'"StateFlags" "{state}"',
                   f'"UserConfig" {{ "BetaKey" "{branch}" }}',
                   f'"InstalledDepots" {{ "376031" {{ "manifest" "{BUILD.depot_manifest}" }} }}', '}')),
        encoding="utf-8",
    )


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_clean_discovery_without_side_effects(self):
        found = discover(steam_roots=(), drives=())
        self.assertEqual(found.installations, ())
        self.assertEqual(list(self.root.iterdir()), [])

    def test_read_only_discovery_with_unicode_relocated_libraries(self):
        steam = self.root / "Üser with spaces" / "Steam"
        alternate = self.root / "Második meghajtó"
        old_library = self.root / "Legacy Library"
        image(steam / "steam.exe", 0x14C)
        paths = {str(path).replace("\\", "\\\\") for path in (alternate, old_library)}
        (steam / "steamapps").mkdir()
        (steam / "steamapps/libraryfolders.vdf").write_text(
            '"libraryfolders" { ' + " ".join(f'"{index}" {{ "path" "{path}" "apps" {{}} }}'
                                             for index, path in enumerate(sorted(paths))) + " }",
            encoding="utf-8-sig",
        )
        for app, folder, library in ((ASE_CLIENT, "Ősi ARK", alternate), (ASA_CLIENT, "New ARK", old_library),
                                    (ASA_SERVER, "New dedicated ARK", alternate)):
            manifest(library / "steamapps", app, folder)
            image(library / "steamapps/common" / folder / APPS[app][1])
        cmd = self.root / "User Tools"
        image(cmd / "steamcmd.exe", 0x14C)
        image(cmd / APPS[ASE_CLIENT][1])
        image(cmd / APPS[ASE_SERVER][1])
        existing = self.root / "Existing server"
        manifest(existing / "steamapps")
        image(existing / APPS[ASE_SERVER][1])
        managed = self.root / "Managed"
        managed.mkdir()
        (managed / MANAGED_MARKER).write_text('{"version":1,"appId":"376030","branch":"public"}')
        image(managed / "server" / APPS[ASE_SERVER][1])
        found = discover(steam_roots=(steam,), drives=(), manual=(cmd, existing), managed=managed)
        # Found libraries are in long form; TEMP may be an 8.3 short path (GitHub's runner): the same folders.
        from sharever_connect.ark_worlds import long_path
        self.assertEqual({long_path(path) for path in found.libraries},
                         {long_path(path) for path in (steam, alternate, old_library)})
        self.assertEqual({(item.app_id, item.kind) for item in found.installations}, {
            (ASE_CLIENT, "client"), (ASA_CLIENT, "client"), (ASA_SERVER, "existing server"),
            (None, "tool"), (ASE_SERVER, "existing server"), (ASE_SERVER, "Sharever-managed server"),
        })
        self.assertEqual(next(item for item in found.installations if item.kind == "existing server").branch, "public")
        from sharever_connect.ark_worlds import same_folder
        self.assertEqual({item.kind for item in found.installations if same_folder(item.root, cmd)}, {
            "tool", "client", "existing server",
        })
        self.assertEqual(list((steam / "steamapps").iterdir()), [steam / "steamapps/libraryfolders.vdf"])

    def test_legacy_library_paths_and_unsafe_manifest_name(self):
        steam = self.root / "Steam"
        library = self.root / "Long relocated library"
        image(steam / "steam.exe", 0x14C)
        (steam / "config").mkdir()
        value = str(library).replace("\\", "\\\\")
        (steam / "config/libraryfolders.vdf").write_text(f'"LibraryFolders" {{ "1" "{value}" }}')
        manifest(library / "steamapps", ASE_CLIENT, "..\\escape")
        image(library / "steamapps/escape" / APPS[ASE_CLIENT][1])
        self.assertEqual(discover(steam_roots=(steam,), drives=()).installations, ())

    def test_managed_root_refuses_existing_or_protected_files(self):
        claimed = self.root / "Existing"
        claimed.mkdir()
        original = claimed / "world.ark"
        original.write_bytes(b"untouched")
        with self.assertRaises(PrepareError):
            open_managed_root(claimed, ())
        with self.assertRaises(PrepareError):
            open_managed_root(claimed / "other", (claimed,))
        self.assertEqual(original.read_bytes(), b"untouched")
        self.assertFalse((claimed / MANAGED_MARKER).exists())

    def test_archive_cannot_extract_a_path_or_an_extra_file(self):
        for members in (("../steamcmd.exe",), ("steamcmd.exe", "extra.exe"), ("/steamcmd.exe",)):
            with self.subTest(members=members):
                package = self.root / "steamcmd.zip"
                with zipfile.ZipFile(package, "w") as archive:
                    for name in members:
                        archive.writestr(name, b"example")
                with self.assertRaises(PrepareError):
                    extract_bootstrap(package, self.root / "steamcmd.exe")
                self.assertFalse((self.root / "steamcmd.exe").exists())

    def test_steamcmd_bootstrap_trusts_valve_signature_not_archive_hash(self):
        def fake_download(url, destination, **options):
            self.assertNotIn("sha256", options)  # Valve updates steamcmd.zip; no pinned hash
            self.assertEqual(options["hosts"], {"steamcdn-a.akamaihd.net"})
            staged = self.root / "staged.exe"
            image(staged, 0x14C)
            with zipfile.ZipFile(destination, "w") as archive:
                archive.write(staged, "steamcmd.exe")

        for signed in (False, True):
            with self.subTest(signed=signed):
                root = self.root / f"managed-{signed}"
                root.mkdir()
                checks = []

                def publisher(path, publishers):
                    checks.append(publishers)
                    if not signed:
                        raise PrepareError("not signed by Valve")

                with patch("sharever_connect.server_preparation.download", fake_download), \
                        patch("sharever_connect.server_preparation.require_publisher", publisher):
                    if signed:
                        _bootstrap(root, None, lambda progress: None)
                    else:
                        with self.assertRaises(PrepareError):
                            _bootstrap(root, None, lambda progress: None)
                self.assertEqual((root / "steamcmd/steamcmd.exe").exists(), signed)
                self.assertTrue(checks and all(item == VALVE for item in checks))

    def test_fresh_steamcmd_self_update_exit_is_retried_once_after_reverifying(self):
        # Observed on Windows: a newly downloaded SteamCMD updates itself, exits 7
        # without running the commands, and the identical second run succeeds.
        info = f'''"376030"
{{
 "depots" {{
  "376031" {{ "manifests" {{ "public" {{ "gid" "{BUILD.depot_manifest}" "size" "{BUILD.installed_bytes}" "download" "{BUILD.download_bytes}" }} }} }}
  "branches" {{ "public" {{ "buildid" "{BUILD.build}" }} }}
 }}
}}'''
        from sharever_connect import server_preparation as prep

        def run(codes):
            calls, checks = [], []

            def tool(program, arguments, cancel, on_line, **options):
                calls.append(arguments)
                code = codes[len(calls) - 1]
                if not code:
                    for line in info.splitlines():
                        on_line(line)
                else:
                    on_line("Update complete, launching...")
                return code

            with patch.object(prep, "run_tool", tool), \
                    patch.object(prep, "require_publisher", lambda path, publishers: checks.append(publishers)):
                try:
                    return prep._query_build(Path("steamcmd.exe"), Path("server"), threading.Event()), calls, checks
                except PrepareError as error:
                    return error, calls, checks

        build, calls, checks = run([7, 0])
        self.assertEqual(build.build, "21241282")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])
        self.assertEqual(checks, [VALVE])
        failure, calls, _ = run([7, 7, 0])
        self.assertIsInstance(failure, PrepareError)
        self.assertEqual(len(calls), 2)  # bounded: no endless retry

    def managed_install(self, build, folder="managed"):
        """A prepared managed install of an arbitrary public build, as _prepare leaves it."""
        root = self.root / folder
        server = root / "server"
        manifest(server / "steamapps", build=build)
        exe = image(server / APPS[ASE_SERVER][1])
        (server / "ShooterGame/Content/Maps/TheIslandSubMaps").mkdir(parents=True)
        (server / "ShooterGame/Content/Maps/TheIslandSubMaps/TheIsland.umap").write_bytes(b"map")
        (root / MANAGED_MARKER).write_text(json.dumps(MANAGED_MARK), encoding="utf-8")
        receipt = {"version": 1, "appId": ASE_SERVER, "branch": "public", "buildId": build,
                   "depotManifest": BUILD.depot_manifest,
                   "executableSha256": hashlib.sha256(exe.read_bytes()).hexdigest(), "directImports": []}
        (root / RECEIPT).write_text(json.dumps(receipt), encoding="utf-8")
        return root, exe

    def test_any_prepared_public_build_can_host_and_client_difference_only_warns(self):
        root, exe = self.managed_install("99990001")  # newer than any tested build
        client = SimpleNamespace(app_id=ASE_CLIENT, branch="public", build="21291776")
        with patch("sharever_connect.ark_worlds.discover",
                   return_value=SimpleNamespace(installations=(client,))):
            self.assertEqual(check_install(root, "TheIsland"), exe)
            note = build_note(root)
        self.assertIn("21291776", note)
        self.assertIn("99990001", note)
        with patch("sharever_connect.ark_worlds.discover", return_value=SimpleNamespace(
                installations=(SimpleNamespace(app_id=ASE_CLIENT, branch="public", build="99990001"),))):
            self.assertEqual(build_note(root), "")

    def test_install_must_still_match_its_own_receipt(self):
        for tamper in ("manifest_build", "executable", "incomplete", "receipt"):
            with self.subTest(tamper=tamper):
                root, exe = self.managed_install("99990002", folder=tamper)
                server = root / "server"
                if tamper == "manifest_build":  # Steam updated the files after preparation
                    manifest(server / "steamapps", build="99990003")
                elif tamper == "executable":
                    exe.write_bytes(exe.read_bytes() + b"changed")
                elif tamper == "incomplete":
                    manifest(server / "steamapps", build="99990002", state="1026")
                else:
                    (root / RECEIPT).write_text('{"version": 1}', encoding="utf-8")
                with self.assertRaises(PrepareError):
                    check_install(root, "TheIsland")

    def test_public_metadata_and_unexpected_branch(self):
        report = f'''Steam Console
"376030"
{{
 "depots" {{
  "376031" {{ "manifests" {{ "public" {{ "gid" "{BUILD.depot_manifest}" "size" "{BUILD.installed_bytes}" "download" "{BUILD.download_bytes}" }} }} }}
  "branches" {{ "public" {{ "buildid" "{BUILD.build}" }} "preaquatica" {{ "buildid" "1" }} }}
 }}
}}
Unloading Steam API...OK'''
        self.assertEqual(public_build(report), BUILD)
        with self.assertRaises(PrepareError):
            public_build(report.replace('"public"', '"other"'))

    def test_verify_requires_public_build_depot_and_x64_executable(self):
        server = self.root / "server"
        exe = server / APPS[ASE_SERVER][1]
        manifest(server / "steamapps")
        image(exe, machine=0x14C)
        with self.assertRaises(PrepareError):
            verified_executable(server, BUILD)
        image(exe)
        self.assertEqual(verified_executable(server, BUILD), exe)
        for kwargs in ({"build": "1"}, {"branch": "preaquatica"}, {"state": "1026"}):
            with self.subTest(kwargs=kwargs):
                manifest(server / "steamapps", **kwargs)
                with self.assertRaises(PrepareError):
                    verified_executable(server, BUILD)

    def test_cancel_before_prepare_writes_no_files(self):
        cancel = threading.Event()
        cancel.set()
        with patch("sharever_connect.server_preparation.windows_supported", return_value=True):
            with self.assertRaises(PrepareCancelled):
                prepare_server(self.root / "hosting", cancel=cancel, report=lambda _: None)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_partial_steam_manifest_supplies_progress_without_console_output(self):
        state = {"stateflags": "1026", "bytesdownloaded": "100", "bytestodownload": "200",
                 "bytesstaged": "10", "bytestostage": "500"}
        self.assertEqual(manifest_progress(state), Progress("Downloading the ARK server", 100, 200))
        self.assertEqual(manifest_progress(state | {"bytesdownloaded": "200"}),
                         Progress("Installing the server files", 10, 500))
        self.assertIsNone(manifest_progress(state | {"stateflags": "4"}))

    def test_family_sharing_is_opt_in_and_preserves_other_config(self):
        config = self.root / "ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini"
        _apply_steam_family_sharing(self.root, False)
        self.assertFalse(config.exists())
        _apply_steam_family_sharing(self.root, True)
        self.assertEqual(config.read_bytes(), b"[ServerSettings]\r\nAllowSharedConnections=True\r\n")
        previous = "[ServerSettings]\r\nSessionName=Ősi ARK\r\nallowsharedconnections=False\r\n[Other]\r\nX=1"
        config.write_bytes(previous.encode("utf-16"))
        _apply_steam_family_sharing(self.root, True)
        enabled = "[ServerSettings]\r\nAllowSharedConnections=True\r\nSessionName=Ősi ARK\r\n[Other]\r\nX=1"
        self.assertEqual(config.read_bytes().decode("utf-16"), enabled)
        _apply_steam_family_sharing(self.root, False)
        self.assertEqual(config.read_bytes().decode("utf-16"), enabled.replace("AllowSharedConnections=True\r\n", ""))

    def test_fresh_shared_world_keeps_the_ark_user_settings_version(self):
        config = self.root / "ShooterGame/Saved/Config/WindowsServer/GameUserSettings.ini"
        edit_server_settings(self.root, {"AllowSharedConnections": "True"}, settings_version=5)
        expected = b"[ServerSettings]\r\nAllowSharedConnections=True\r\n[/Script/ShooterGame.ShooterGameUserSettings]\r\nVersion=5\r\n"
        self.assertEqual(config.read_bytes(), expected)
        edit_server_settings(self.root, {"AllowSharedConnections": "True"}, settings_version=5)
        self.assertEqual(config.read_bytes(), expected)

    def test_clean_dependency_plan_installs_only_approved_required_runtimes(self):
        exe = self.root / "ShooterGameServer.exe"
        needed = ("msvcp120.dll", "xapofx1_5.dll")
        with (
            patch("sharever_connect.ark_dependencies.direct_imports", return_value=needed),
            patch("sharever_connect.ark_dependencies.missing_imports", side_effect=[set(needed), set()]),
            patch("sharever_connect.ark_dependencies._install_vc") as vc,
            patch("sharever_connect.ark_dependencies._install_directx") as dx,
        ):
            self.assertEqual(ensure_dependencies(exe, self.root, threading.Event(),
                                                 lambda _: None, lambda *_: None), needed)
            self.assertEqual(vc.call_args.args[0], "https://aka.ms/highdpimfc2013x64enu")
            dx.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows managed lock required")
    def test_canceled_partial_install_is_resumable_and_receipt_follows_verification(self):
        root = self.root / "hosting"
        output = []

        def partial(tool, server, cancel, report):
            (server / "partial").write_bytes(b"already downloaded")
            raise PrepareCancelled("Canceled")

        def complete(tool, server, cancel, report):
            self.assertEqual((server / "partial").read_bytes(), b"already downloaded")
            manifest(server / "steamapps")
            image(server / APPS[ASE_SERVER][1])

        attempts = iter((partial, complete))

        with (
            patch("sharever_connect.server_preparation.windows_supported", return_value=True),
            patch("sharever_connect.server_preparation._require_space"),
            patch("sharever_connect.server_preparation._bootstrap"),
            patch("sharever_connect.server_preparation._query_build", return_value=BUILD),
            patch("sharever_connect.server_preparation.ensure_dependencies", return_value=("kernel32.dll",)),
            patch("sharever_connect.server_preparation._download_server",
                  side_effect=lambda *args, **kwargs: next(attempts)(*args)),
        ):
            with self.assertRaises(PrepareCancelled):
                prepare_server(root, cancel=threading.Event(), report=output.append)
            self.assertFalse((root / RECEIPT).exists())
            finished = prepare_server(root, cancel=threading.Event(), report=output.append)
        self.assertEqual(finished.build, BUILD)
        saved = json.loads((root / RECEIPT).read_text())
        self.assertEqual(saved["executableSha256"], finished.executable_sha256)
        self.assertEqual(output[-1].stage, "Server files verified")


class PreparationUiTests(unittest.TestCase):
    def test_family_sharing_is_on_by_default_and_a_v2_choice_to_turn_it_off_is_kept(self):
        from sharever_connect.local import Paths
        from sharever_connect.preparation_panel import PreparationJobs

        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        settings = paths.state / "game-folders.json"
        for stored, expected in ((None, True), ({"version": 1, "allowSteamFamilySharing": False}, True),
                                 ({"version": 2, "allowSteamFamilySharing": False}, False),
                                 ({"version": 2, "allowSteamFamilySharing": True}, True)):
            with self.subTest(stored=stored):
                settings.unlink(missing_ok=True)
                if stored is not None:
                    settings.write_text(json.dumps(stored), encoding="utf-8")
                jobs = PreparationJobs(paths)
                self.addCleanup(jobs.close)
                self.assertIs(jobs.allow_steam_family_sharing, expected)

    def test_hosting_discovery_and_explicit_confirmation(self):
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton

        from sharever_connect.components import Dialog, Toggle, apply_theme
        from sharever_connect.game_discovery import Discovery
        from sharever_connect.local import Diagnostics, Paths, PreferencesStore
        from sharever_connect.preparation_panel import PreparationJobs
        from sharever_connect.views.common import HOSTING, SETTINGS
        from sharever_connect.window import MainWindow

        app = QApplication.instance() or QApplication([])
        apply_theme(app)
        paths = Paths(Path(self.enterContext(TemporaryDirectory())))
        paths.create()
        log = Diagnostics(paths.logs / "preparation.jsonl")
        self.addCleanup(log.close)
        jobs = PreparationJobs(paths)
        self.addCleanup(jobs.close)
        with (
            patch("sharever_connect.preparation_panel.discover", return_value=Discovery((), (), ())),
            patch("sharever_connect.views.state.windows_supported", return_value=True),
            patch("sharever_connect.views.hosting.windows_supported", return_value=True),
            patch("sharever_connect.preparation_panel.prepare_server") as installer,
        ):
            window = MainWindow(PreferencesStore(paths.state / "preferences.json"), log, preparation=jobs)
            self.addCleanup(window.tray.hide)
            self.addCleanup(window.hide)
            window.resize(window.minimumSize())
            window.open_view(HOSTING)
            window.show()
            prepare = next(item for item in window.findChildren(QPushButton) if item.text() == "Download server files")
            for _ in range(50):
                if prepare.isEnabled():
                    break
                QTest.qWait(20)
            self.assertTrue(prepare.isEnabled())
            window.open_view(SETTINGS)
            toggle = next(item for item in window.findChildren(Toggle)
                          if item.accessibleName() == "Steam Family Sharing")
            self.assertTrue(toggle.isChecked())
            toggle.setChecked(False)
            reopened = PreparationJobs(paths)
            self.addCleanup(reopened.close)
            self.assertFalse(reopened.allow_steam_family_sharing)
            installer.assert_not_called()
            window.open_view(HOSTING)
            with patch.object(Dialog, "exec", return_value=Dialog.DialogCode.Rejected):
                prepare.click()
            installer.assert_not_called()
            self.assertFalse(jobs.busy)
            self.assertFalse(jobs.root.exists())


class ShortPathTests(__import__("unittest").TestCase):
    """An 8.3 short path (long or accented Windows user names) is the same folder, never "not direct"."""

    def test_short_and_long_names_are_the_same_folder_but_a_junction_is_not(self):
        import ctypes
        import os
        import subprocess
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from sharever_connect.ark_worlds import long_path, same_folder
        if os.name != "nt":
            self.skipTest("Windows paths")
        base = Path(self.enterContext(TemporaryDirectory()))
        long = base / "Löng Ársever Folder"
        long.mkdir()
        buffer = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetShortPathNameW(str(long), buffer, len(buffer))
        short = Path(buffer.value)
        if not size or str(short) == str(long):
            self.skipTest("this volume makes no 8.3 names")
        self.assertTrue(same_folder(short, long))
        self.assertTrue(same_folder(short.resolve(), short))         # what check_install compares
        self.assertEqual(os.path.normcase(str(long_path(short / "not yet" / "x"))),
                         os.path.normcase(str(long_path(long) / "not yet" / "x")))
        junction = base / "junction"
        if subprocess.run(["cmd", "/c", "mklink", "/J", str(junction), str(long)], capture_output=True).returncode == 0:
            self.assertFalse(same_folder(junction.resolve(), long_path(junction)))  # still refused
