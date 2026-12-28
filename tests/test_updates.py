"""In-app updates: the signed manifest, the verified download, the install hand-off and the MSI rules."""

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from sharever_connect import ed25519, updates
from sharever_connect.updates import (
    PUBLIC_KEY, Update, UpdateError, allowed_url, file_matches, install_after_exit, newer, parse_manifest,
    notes_text, signed_text)
from tests.test_license_bundle import make_payload

ROOT = Path(__file__).resolve().parents[1]
SECRET = bytes(range(32))                      # a test key; Connect trusts only the release key
PUBLIC = ed25519.public_key(SECRET)
URL = "https://sharever.app/downloads/Sharever-Connect-Setup-x64-9.0.0.msi"


def manifest(version="9.0.0", url=URL, size=5, sha256="a" * 64, secret=SECRET, notes="Faster starts.", **extra):
    signature = ed25519.sign(secret, signed_text(version, size, sha256, url)).hex()
    notes_signature = ed25519.sign(secret, notes_text(version, notes, extra.get("sections"))).hex()
    return json.dumps({"version": version, "url": url, "size": size, "sha256": sha256,
                       "notes": notes, "signature": signature, "notesSignature": notes_signature, **extra}).encode()


class SignatureTests(unittest.TestCase):
    def test_rfc_8032_test_vector(self):
        secret = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
        self.assertEqual(ed25519.public_key(secret).hex(),
                         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        self.assertEqual(ed25519.sign(secret, b"").hex(),
                         "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555fb8821590a33bacc61e3970"
                         "1cf9b46bd25bf5f0595bbe24655141438e7a100b")

    def test_only_the_signed_text_verifies(self):
        signature = ed25519.sign(SECRET, b"hello")
        self.assertTrue(ed25519.verify(PUBLIC, b"hello", signature))
        self.assertFalse(ed25519.verify(PUBLIC, b"hellO", signature))
        self.assertFalse(ed25519.verify(PUBLIC, b"hello", signature[:-1] + bytes([signature[-1] ^ 1])))
        self.assertFalse(ed25519.verify(PUBLIC_KEY, b"hello", signature))   # another key
        self.assertFalse(ed25519.verify(PUBLIC, b"hello", b"short"))

    def test_the_pinned_key_is_a_valid_point(self):
        self.assertEqual(len(PUBLIC_KEY), 32)
        self.assertIsNotNone(ed25519._decompress(PUBLIC_KEY))


class ManifestTests(unittest.TestCase):
    def test_a_signed_manifest_is_accepted(self):
        update = parse_manifest(manifest(extra="later fields are fine"), PUBLIC)
        self.assertEqual(update, Update("9.0.0", URL, 5, "a" * 64, "Faster starts."))
        self.assertEqual(update.file_name, "Sharever-Connect-Setup-x64-9.0.0.msi")

    def test_whats_new_sections_are_plain_and_never_block_the_update(self):
        update = parse_manifest(manifest(sections={"new": ["Start here"], "improved": ["Faster"]}), PUBLIC)
        self.assertEqual(update.sections, (("New", ("Start here",)), ("Better", ("Faster",))))
        odd = parse_manifest(manifest(sections={"new": ["<script>x</script>"]}), PUBLIC)
        self.assertEqual(odd.sections, ())

    def test_notes_show_only_when_signed(self):
        signed = json.loads(manifest(sections={"new": ["Start here"]}))
        self.assertEqual(parse_manifest(json.dumps(signed).encode(), PUBLIC).notes, "Faster starts.")
        for change in ({"notes": "Download the fix from evil.example"}, {"sections": {"new": ["Other"]}},
                       {"notesSignature": "0" * 128}, {"notesSignature": None}):
            with self.subTest(change):
                doc = {**signed, **change}
                update = parse_manifest(json.dumps(doc).encode(), PUBLIC)   # the update itself still counts
                self.assertEqual((update.version, update.notes, update.sections), ("9.0.0", "", ()))
        # Notes signed for another version don't carry over.
        other = json.loads(manifest(version="9.0.1"))
        doc = {**json.loads(manifest()), "notesSignature": other["notesSignature"]}
        self.assertEqual(parse_manifest(json.dumps(doc).encode(), PUBLIC).notes, "")
        # A manifest from the older signing tool (no notesSignature) still updates.
        old = json.loads(manifest())
        del old["notesSignature"]
        self.assertEqual(parse_manifest(json.dumps(old).encode(), PUBLIC).sha256, "a" * 64)

    def test_anything_unsigned_or_off_site_is_refused(self):
        bad = [manifest(secret=bytes(32)),                                       # someone else's key
               manifest(url="http://sharever.app/x.msi"),
               manifest(url="https://evil.example/x.msi"),
               manifest(url="https://sharever.app.evil.example/x.msi"),
               manifest(url="https://sharever.app:8443/x.msi"),
               manifest(url="https://sharever.app/x.exe"),
               manifest(url="https://sharever.app/x.msi?y=1"),
               manifest(version="1.2"), manifest(size=0), manifest(size=True), manifest(sha256="A" * 64),
               b"[]", b"not json", b"{" + b" " * 20000 + b"}"]
        for data in bad:
            with self.subTest(data[:60]), self.assertRaises(UpdateError):
                parse_manifest(data, PUBLIC)
        signed = json.loads(manifest())
        signed["size"] = 6                                                        # changed after signing
        with self.assertRaises(UpdateError):
            parse_manifest(json.dumps(signed).encode(), PUBLIC)

    def test_only_a_newer_version_counts(self):
        self.assertTrue(newer("0.3.10", "0.3.9"))
        self.assertTrue(newer("1.0.0", "0.9.9"))
        self.assertFalse(newer("0.3.6", "0.3.6"))
        self.assertFalse(newer("0.3.5", "0.3.6"))
        self.assertFalse(newer("junk", "0.3.6"))
        self.assertTrue(allowed_url("https://www.sharever.app/a/b.msi"))

    def test_the_file_must_match_size_and_hash(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "x.msi"
            path.write_bytes(b"hello")
            good = Update("9.0.0", URL, 5, hashlib.sha256(b"hello").hexdigest())
            self.assertTrue(file_matches(path, good))
            self.assertFalse(file_matches(path, Update("9.0.0", URL, 5, "0" * 64)))
            self.assertFalse(file_matches(path, Update("9.0.0", URL, 6, good.sha256)))
            self.assertFalse(file_matches(Path(folder) / "missing.msi", good))


class InstallTests(unittest.TestCase):
    def test_the_install_waits_for_connect_checks_the_file_again_and_reopens_it(self):
        with tempfile.TemporaryDirectory() as folder:
            msi = Path(folder) / "Sharever-Connect-Setup-x64-9.0.0.msi"
            msi.write_bytes(b"x")
            sha = hashlib.sha256(b"x").hexdigest()
            with patch.object(updates.subprocess, "Popen") as popen:
                self.assertTrue(install_after_exit(msi, sha, pid=4242))
            command = popen.call_args.args[0]
            self.assertIn("-EncodedCommand", command)
            script = base64.b64decode(command[command.index("-EncodedCommand") + 1]).decode("utf-16-le")
            self.assertIn("Wait-Process -Id 4242", script)
            self.assertIn(f"[System.IO.File]::Open('{msi}', 'Open', 'Read', 'Read')", script)
            self.assertIn(f"if ($hash -eq '{sha}') {{", script)
            self.assertIn("'/i', '\"" + str(msi) + "\"', $look, '/norestart', 'SC_RELAUNCH=1'", script)
            self.assertLess(script.index("ComputeHash"), script.index("Start-Process"))
            self.assertLess(script.index("Start-Process"), script.index("Dispose"))   # held while it installs
            self.assertLess(len(command[command.index("-EncodedCommand") + 1]), 30000, "Windows takes 32,767 in all")
            with patch.object(updates.subprocess, "Popen") as popen:
                self.assertFalse(install_after_exit(Path(folder) / "a&b.msi", sha))
                self.assertFalse(install_after_exit(Path(folder) / "it's.msi", sha))
                self.assertFalse(install_after_exit(Path(folder) / "missing.msi", sha))
                self.assertFalse(install_after_exit(msi, "not a hash"))
            popen.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell")
    def test_a_file_changed_after_the_download_never_reaches_the_installer(self):
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        powershell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        with tempfile.TemporaryDirectory() as folder:
            msi = Path(folder) / "update.msi"
            msi.write_bytes(b"changed after the download")
            marker = Path(folder) / "ran.txt"
            # The "installer" here writes a marker: it must run only for the right file.
            fake = Path(folder) / "fake.cmd"
            fake.write_text(f'@echo ran > "{marker}"\r\n', encoding="ascii")
            gone = subprocess.Popen([str(system / "cmd.exe"), "/c", "exit"])
            gone.wait()   # a Connect that has already closed
            for sha, code, ran in ((hashlib.sha256(b"what was published").hexdigest(), 3, False),
                                   (hashlib.sha256(b"changed after the download").hexdigest(), 0, True)):
                marker.unlink(missing_ok=True)
                script = updates.install_script(msi, sha, gone.pid, fake)
                result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
                                        capture_output=True, timeout=120)
                self.assertEqual(result.returncode, code, result.stderr[-400:])
                self.assertEqual(marker.exists(), ran)
                self.assertEqual(updates.last_install(folder), str(code))
                self.assertIsNone(updates.last_install(folder), "told once")

    def test_the_update_window_is_well_formed_and_nothing_ends_its_text_early(self):
        """The window's script goes into PowerShell as one quoted block, and PowerShell takes a curly apostrophe for a
        plain one: either would leave the player with a closed Connect and no update."""
        import re
        from xml.dom.minidom import parseString
        self.assertFalse([line for line in updates.UPDATE_WINDOW.splitlines() if line.startswith("'@")])
        parseString(re.search(r'@"\n(.*?)\n"@', updates.UPDATE_WINDOW, re.S)[1])
        script = updates.install_script("C:\\u\\a.msi", "0" * 64, 1, "C:\\m.exe", "C:\\c.exe")
        for line in script.replace(updates.UPDATE_WINDOW, "").splitlines():
            if "\u2019" in line:
                self.assertRegex(line, "\"[^\"]*\u2019[^\"]*\"")

    @unittest.skipUnless(os.name == "nt", "Windows PowerShell and its window")
    def test_with_the_window_open_windows_installer_shows_nothing(self):
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
        with tempfile.TemporaryDirectory() as folder:
            msi, said, again = (Path(folder) / name for name in ("update.msi", "said.txt", "again.txt"))
            msi.write_bytes(b"x")
            fake, connect = Path(folder) / "fake.cmd", Path(folder) / "connect.cmd"
            fake.write_text(f'@echo %* > "{said}"\r\n@exit 1603\r\n', encoding="ascii")
            connect.write_text(f'@echo again > "{again}"\r\n@exit\r\n', encoding="ascii")
            gone = subprocess.Popen([str(system / "cmd.exe"), "/c", "exit"])
            gone.wait()
            script = updates.install_script(msi, hashlib.sha256(b"x").hexdigest(), gone.pid, fake, connect)
            result = subprocess.run([str(system / "WindowsPowerShell" / "v1.0" / "powershell.exe"), "-NoProfile",
                                     "-NonInteractive", "-EncodedCommand",
                                     base64.b64encode(script.encode("utf-16-le")).decode("ascii")],
                                    capture_output=True, timeout=120, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 1603, result.stderr[-400:])
            self.assertIn("/qn", said.read_text())
            for _ in range(50):
                if again.exists():
                    break
                time.sleep(0.1)
            self.assertTrue(again.exists(), "the Connect that was here opens again")


class ModelTests(unittest.TestCase):
    def setUp(self):
        from PySide6.QtWidgets import QApplication

        from sharever_connect import update_qt

        self.app = QApplication.instance() or QApplication([])
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())) / "updates"
        real = update_qt.parse_manifest
        self.enterContext(patch.object(update_qt, "parse_manifest", lambda data: real(data, PUBLIC)))
        self.update_qt = update_qt

    def model(self, current="0.3.7"):
        model = self.update_qt.UpdateModel(self.folder, fetch=False, current=current)
        self.addCleanup(model.close)
        return model

    def test_a_newer_signed_version_is_offered_and_an_older_one_ignored(self):
        model = self.model()
        self.assertFalse(model.accept(manifest(version="0.3.6")))
        self.assertEqual(model.state, "none")
        self.assertTrue(model.accept(manifest()))
        self.assertEqual((model.state, model.version), ("available", "9.0.0"))
        self.assertIn("9.0.0 is available", model.summary()[0])

    def test_every_check_says_how_it_went(self):
        model = self.model()
        self.assertEqual(model.summary()[1], "Free and community-driven · Windows")
        model.accept(manifest(version="0.3.6"))
        self.assertEqual(model.summary(), ("Sharever Connect 0.3.7", "You’re up to date."))
        model._checked_as("unpublished")
        self.assertIn("No update published yet", model.summary()[1])
        model._checked_as("failed", "no connection to Sharever")
        self.assertEqual(model.summary()[1], "Couldn’t check for updates: no connection to Sharever. "
                                             "Try again in a moment.")
        self.assertFalse(model.accept(b"{}"))
        self.assertIn("wasn’t signed by Sharever", model.summary()[1])

    def test_the_log_says_why_a_check_failed_and_never_where(self):
        """0.5.8's release: whether a PC had looked for the update, and what stopped it, was nowhere to be read."""
        from PySide6.QtCore import QUrl

        model = self.model()
        model.fetch_enabled = True
        with patch.object(self.update_qt, "UPDATE_URL", QUrl.fromLocalFile(str(self.folder / "gone.json")).toString()), \
                self.assertLogs("sharever_connect.update", "WARNING") as said:
            self.assertTrue(model.check())
            deadline = time.monotonic() + 10
            while model.reply is not None and time.monotonic() < deadline:
                self.app.processEvents()
        self.assertIn("The check for a newer Connect failed (ContentNotFoundError)", said.output[0])
        self.assertNotIn("gone.json", said.output[0])
        with self.assertLogs("sharever_connect.update", "INFO") as said:
            model.accept(b"{}")
            model.accept(manifest(version="0.3.7"))
        self.assertIn("The update information wasn't accepted", said.output[0])
        self.assertIn("0.3.7 is the newest", said.output[1])

    def test_a_download_is_checked_before_it_can_be_installed(self):
        source = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Sharever-Connect-Setup-x64-9.0.0.msi"
        source.write_bytes(b"pretend installer " * 1000)
        for content, state in ((source.read_bytes(), "ready"), (b"something else", "failed")):
            with self.subTest(state):
                model = self.model()
                model.accept(manifest(size=len(content), sha256=hashlib.sha256(content).hexdigest()))
                # The manifest names sharever.app; the test serves the bytes from a local file instead.
                model.update = Update(model.update.version, source.as_uri(), model.update.size,
                                      model.update.sha256)
                self.assertTrue(model.start_download())
                deadline = time.monotonic() + 10
                while model.state == "downloading" and time.monotonic() < deadline:
                    self.app.processEvents()
                self.assertEqual(model.state, state)
                final = self.folder / "Sharever-Connect-Setup-x64-9.0.0.msi"
                self.assertEqual(final.is_file(), state == "ready")
                self.assertFalse((self.folder / (final.name + ".part")).exists())
                if state == "ready":
                    self.assertEqual(model.file, final)
                    again = self.model()
                    again.accept(manifest(size=len(content), sha256=hashlib.sha256(content).hexdigest()))
                    self.assertEqual(again.state, "ready")        # already downloaded and checked
                    final.unlink()

    def test_a_mismatched_download_says_so_and_a_cancelled_one_is_offered_again(self):
        source = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Sharever-Connect-Setup-x64-9.0.0.msi"
        source.write_bytes(b"pretend installer " * 1000)
        model = self.model()
        model.accept(manifest(size=len(b"something else"), sha256=hashlib.sha256(b"x").hexdigest()))
        model.update = Update(model.update.version, source.as_uri(), model.update.size, model.update.sha256)
        with self.assertLogs("sharever_connect.update", "WARNING") as said:
            self.assertTrue(model.start_download())
            deadline = time.monotonic() + 10
            while model.state == "downloading" and time.monotonic() < deadline:
                self.app.processEvents()
        self.assertEqual(model.state, "failed")
        self.assertIn("not the published file", said.output[-1])
        self.assertIn("didn’t match what Sharever published", model.problem)
        # Cancel: the download stops, the half file goes, and the update is offered again with no problem.
        model = self.model()
        content = b"pretend installer " * 1000
        model.accept(manifest(size=len(content), sha256=hashlib.sha256(content).hexdigest()))
        model.update = Update(model.update.version, source.as_uri(), model.update.size, model.update.sha256)
        self.assertTrue(model.start_download())
        model.cancel()
        deadline = time.monotonic() + 10
        while model.state == "downloading" and time.monotonic() < deadline:
            self.app.processEvents()
        self.assertEqual((model.state, model.problem), ("available", ""))
        self.assertFalse((self.folder / "Sharever-Connect-Setup-x64-9.0.0.msi.part").exists())
        self.assertFalse((self.folder / "Sharever-Connect-Setup-x64-9.0.0.msi").exists())

    def test_old_downloads_are_cleared_after_updating(self):
        self.folder.mkdir()
        for name in ("Sharever-Connect-Setup-x64-0.3.6.msi", "Sharever-Connect-Setup-x64-0.3.7.msi",
                     "Sharever-Connect-Setup-x64-0.3.8.msi.part", "Sharever-Connect-Setup-x64-0.3.8.msi"):
            (self.folder / name).write_bytes(b"x")
        self.model(current="0.3.7")
        self.assertEqual(sorted(path.name for path in self.folder.iterdir()), ["Sharever-Connect-Setup-x64-0.3.8.msi"])


class SignScriptTests(unittest.TestCase):
    def test_the_release_script_writes_a_manifest_connect_accepts(self):
        sys.path.insert(0, str(ROOT / "packaging"))
        self.addCleanup(sys.path.remove, str(ROOT / "packaging"))
        import importlib.util

        spec = importlib.util.spec_from_file_location("sign_update", ROOT / "packaging" / "sign-update.py")
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        with tempfile.TemporaryDirectory() as folder:
            msi = Path(folder) / "Sharever-Connect-Setup-x64-9.0.0.msi"
            msi.write_bytes(b"installer")
            data = script.manifest(msi, URL, SECRET, "Notes")
            update = parse_manifest(data, PUBLIC)
            self.assertEqual((update.version, update.size), ("9.0.0", 9))
            self.assertTrue(file_matches(msi, update))
            self.assertNotIn(SECRET.hex(), data.decode())


class InstallerTests(unittest.TestCase):
    def test_an_upgrade_installs_first_and_an_update_reopens_connect(self):
        with tempfile.TemporaryDirectory() as folder:
            payload = Path(folder) / "dist"
            make_payload(payload)
            source = Path(folder) / "Connect.wxs"
            result = subprocess.run([sys.executable, str(ROOT / "packaging" / "make-msi.py"), str(payload),
                                     str(source), str(ROOT / "sharever_connect" / "assets" / "sharever.ico")],
                                    capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            self.assertEqual(result.returncode, 0, result.stderr)
            ns = {"w": "http://schemas.microsoft.com/wix/2006/wi"}
            product = ET.parse(source).getroot().find("w:Product", ns)
            self.assertEqual(product.find("w:MajorUpgrade", ns).get("Schedule"), "afterInstallExecute")
            custom = product.find("w:InstallExecuteSequence/w:Custom", ns)
            self.assertEqual((custom.get("Action"), custom.get("After")), ("LaunchConnect", "InstallFinalize"))
            self.assertEqual(custom.text, 'SC_RELAUNCH = "1" AND NOT REMOVE')
            # Uninstall keeps what Connect knows about the kept saves, and this PC's key, which may be the
            # only thing that opens the account (0.5.6); the rest of the state goes.
            removed = {item.get("Name") for item in product.iter(f"{{{ns['w']}}}RemoveFile")
                       if item.get("Property") == "SC_STATE"}
            self.assertNotIn("device-v2.dpapi", removed)
            self.assertIn("commands-v2.sqlite3*", removed)
            self.assertFalse(any(name in removed for name in ("ark-local-worlds.json", "handover",
                                                              "world-access.dpapi")))
            util = "{http://schemas.microsoft.com/wix/UtilExtension}RemoveFolderEx"
            self.assertNotIn("SC_STATE", {item.get("Property") for item in product.iter(util)})
            self.assertIn("SC_LOGS", {item.get("Property") for item in product.iter(util)})


if __name__ == "__main__":
    unittest.main()
