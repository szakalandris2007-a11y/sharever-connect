"""Updating from the public 0.4.6: its update check must accept what is published, and its state must carry over.

Every file here is written by hand exactly as 0.4.6 wrote it (made-up names, ids and keys), so a later change of
a format shows up here and not on a user's PC."""

import base64
import hashlib
import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import unittest
import uuid
import zipfile
from pathlib import Path

from sharever_connect import ed25519, private_folder, world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.command_journal import CommandJournal
from sharever_connect.device_store import CredentialStore
from sharever_connect.handover_log import HandoverLog
from sharever_connect.local import PreferencesStore
from sharever_connect.replication import ReplicaStore
from sharever_connect.save_reports import SaveReports
from sharever_connect.updates import PUBLIC_KEY, UpdateError, newer, parse_manifest
from sharever_connect.world_access import Access

ROOT = Path(__file__).resolve().parents[1]
SECRET = os.urandom(32)     # thrown away with the test
PUBLIC = ed25519.public_key(SECRET)
URL = "https://sharever.app/assets/11111111-2222-4333-8444-555555555555/Sharever-Connect-Setup-x64-0.5.0.msi"
SECTIONS = {"new": ["Mods inside Connect."], "improved": ["Faster starts."], "fixed": ["Copies no longer stop."]}

DEVICE = "3a0c7a52-5d0e-4b7e-9f55-1c2d3e4f5a6b"
CREW = "7c9e6679-7425-40de-944b-e07fc1f90ae7"        # a crew world this PC hosts
FRIEND = "0f8fad5b-d9cb-469f-a165-70867728950e"      # another PC's world: only a copy is here
DELETED = "9b2d5a1e-1111-4222-8333-944455556666"
LOCAL_KEY, GONE_KEY, CREW_KEY = "a" * 32, "b" * 32, uuid.UUID(CREW).hex
PREFERENCES = {
    "reduce_motion": True, "keep_in_tray": False, "notifications": False, "notify_players": False, "guide_step": 4,
    "guide_closed": True, "setup_hidden": True, "welcomed": True, "invited": True, "hosted": True, "auto_stop": True,
    "auto_stop_minutes": 120, "idle_world": None, "idle_since": None, "auto_shutdown_pc": True,
    "news_seen": ["connect-0-4-5"], "news_known": ["connect-0-4-5", "connect-0-4-6"], "update_later": "0.4.7",
    "holiday_messages": False, "holiday_dismissed": ["teaser-2026"]}
JOURNAL = """
    CREATE TABLE commands (device TEXT NOT NULL, id TEXT NOT NULL, world TEXT NOT NULL, epoch INTEGER NOT NULL,
        revision INTEGER NOT NULL, kind TEXT NOT NULL, idem TEXT NOT NULL, token BLOB NOT NULL, expires REAL NOT NULL,
        started_at REAL, finished_at REAL, stage TEXT NOT NULL, outcome TEXT, detail TEXT,
        attempts INTEGER NOT NULL DEFAULT 0, acknowledged INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(device, id));
    CREATE INDEX command_idempotency ON commands(device, idem);
    CREATE TABLE fences (device TEXT NOT NULL, world TEXT NOT NULL, epoch INTEGER NOT NULL,
        revision INTEGER NOT NULL, superseded INTEGER NOT NULL, PRIMARY KEY(device, world));
    CREATE TABLE retired_epochs (world TEXT PRIMARY KEY, epoch INTEGER NOT NULL);
    CREATE TABLE handovers (device TEXT NOT NULL, id TEXT NOT NULL, world TEXT NOT NULL, role TEXT NOT NULL,
        epoch INTEGER NOT NULL, stage TEXT NOT NULL, sha256 TEXT, size INTEGER, snapshot TEXT, source_snapshot TEXT,
        package TEXT, detail TEXT, updated_at REAL NOT NULL, PRIMARY KEY(device, id));
    CREATE TABLE deleted_worlds (world TEXT PRIMARY KEY, deleted_at TEXT NOT NULL);
    PRAGMA user_version=3;
"""


class Sealed:
    """Stands in for Windows' own encryption."""

    def protect(self, data):
        return b"sealed:" + base64.b64encode(data)

    def unprotect(self, data):
        if not data.startswith(b"sealed:"):
            raise ValueError("not sealed")
        return base64.b64decode(data[7:])


def digest(data):
    return hashlib.sha256(data).hexdigest()


def signer():
    spec = importlib.util.spec_from_file_location("sign_update_046", ROOT / "packaging" / "sign-update.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


class PublishedManifestTests(unittest.TestCase):
    """What sign-update.py writes, held to the limits in 0.4.6's own updates.py and views/feed.py."""

    def setUp(self):
        self.msi = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Sharever-Connect-Setup-x64-0.5.0.msi"
        self.msi.write_bytes(b"installer" * 100)
        self.script = signer()

    def write(self, url=URL, notes="What’s new in 0.5.0.", sections=SECTIONS):
        return self.script.manifest(self.msi, url, SECRET, notes, sections=sections)

    def test_the_file_is_one_0_4_6_accepts(self):
        data = self.write()
        doc = json.loads(data)
        self.assertEqual(set(doc), {"version", "url", "size", "sha256", "notes", "signature", "sections",
                                    "notesSignature"})
        self.assertLessEqual(len(data), 16 * 1024)
        self.assertRegex(doc["version"], r"\A\d+\.\d+\.\d+\Z")
        self.assertRegex(doc["sha256"], r"\A[0-9a-f]{64}\Z")
        self.assertRegex(doc["signature"], r"\A[0-9a-f]{128}\Z")
        self.assertEqual((doc["size"], doc["sha256"]), (900, digest(self.msi.read_bytes())))
        # The text 0.4.6 checks the signature against, spelled out here.
        signed = f"{doc['version']}|{doc['size']}|{doc['sha256']}|{doc['url']}".encode()
        self.assertTrue(ed25519.verify(PUBLIC, signed, bytes.fromhex(doc["signature"])))
        update = parse_manifest(data, PUBLIC)
        self.assertEqual((update.version, update.file_name), ("0.5.0", "Sharever-Connect-Setup-x64-0.5.0.msi"))
        self.assertTrue(newer(update.version, "0.4.6"))
        self.assertFalse(newer("0.4.6", update.version))
        self.assertTrue(update.sections)

    def test_the_trusted_key_is_the_one_0_4_6_has(self):
        """0.4.6 can only be updated with the key it was built with: changing it strands every user."""
        self.assertEqual(digest(PUBLIC_KEY), "a9fd635f98081207b4546cb0aa415f6ab33e5d0cd716f92922d0b6da8f3acdf4")
        with self.assertRaises(UpdateError):
            parse_manifest(self.write())   # signed with another key

    def test_links_0_4_6_would_refuse_are_never_signed(self):
        name = "/Sharever-Connect-Setup-x64-0.5.0.msi"
        for url in ("http://sharever.app" + name, "https://cdn.example" + name, "https://assets.sharever.app" + name,
                    "https://sharever.app:444" + name, "https://sharever.app" + name + "?v=1",
                    "https://sharever.app/files/0.5.0", "https://sharever.app/" + "a" * 300 + name):
            with self.subTest(url=url), self.assertRaises(SystemExit):
                self.write(url=url)

    def test_whats_new_0_4_6_couldnt_show_is_never_signed(self):
        for sections in ({"security": ["Later"]}, {"new": ["x"] * 9}, {"new": ["x" * 121]}, {"new": [""]},
                         {"new": ["<b>Bold</b>"]}):
            with self.subTest(sections=sections), self.assertRaises(SystemExit):
                self.write(sections=sections)
        for notes in ("x" * 2001, "bell\x07"):
            with self.subTest(notes=notes[:8]), self.assertRaises(UpdateError):
                self.write(notes=notes)


class StateCarriesOverTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.state = self.root / "state"
        self.install = self.root / "My hosting folder"
        self.handover = self.state / "handover"
        for folder in (self.state, self.install / "server", self.handover):
            folder.mkdir(parents=True)

    def put(self, path, document):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")

    def world(self, key, title, map_name="TheIsland", **values):
        return {"key": key, "map": map_name, "title": title, "install": str(self.install), "has_verified_save": True,
                "allow_steam_family_sharing": False, "studio": False, "managed_epoch": None, "session_name": None,
                **values}

    def snapshot(self, key, map_name, seq, reason, body):
        files = {f"{map_name}.ark": body, "1234.arktribe": b"tribe"}
        folder = self.install / "worlds" / key / "snapshots" / f"{seq:06d}-202612{seq:02d}T120000Z"
        folder.mkdir(parents=True)
        for name, data in files.items():
            (folder / name).write_bytes(data)
        self.put(folder / "manifest.json", {
            "version": 1, "world": key, "slot": f"Sharever-{key}", "map": map_name, "server_build": "21241282",
            "seq": seq, "parent": seq - 1 or None, "created_at": f"2026-12-{seq:02d}T12:00:00.000000Z",
            "reason": reason, "files": [{"name": name, "size": len(data), "sha256": digest(data),
                                         "mtime_ns": 1798051384095627100} for name, data in sorted(files.items())]})
        return folder

    def hosting(self):
        engine = ArkHosting(self.state / "ark-local-worlds.json", lambda _: None, protection=Sealed())
        engine.restore()
        return engine

    def friend_copy(self):
        """A crew PC's copy of a friend's world, with the index beside it."""
        body = b"friend" * 500
        path = self.handover / "replicas" / FRIEND / "packing"
        path.parent.mkdir(parents=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("handoff.json", json.dumps({
                "format": "sharever-world", "version": 1, "worldId": FRIEND, "hostEpoch": 5, "seq": 1,
                "map": "TheIsland", "title": "Friend World", "sessionName": None, "studio": True,
                "settings": {"AllowSharedConnections": False}, "createdAt": "2026-12-20T12:00:00.000000Z",
                "serverBuild": None, "access": {"bans": [], "admins": []},
                "play": {"maxPlayers": 12, "pve": None, "gamma": None, "damage": None, "passwordProtected": True},
                "serverPassword": {"value": "madeup-pass2", "setAt": 1798046376.5},
                "files": [{"name": "TheIsland.ark", "size": len(body), "sha256": digest(body),
                           "mtimeNs": 1798051384964112600}]}, separators=(",", ":")))
            archive.writestr("saves/TheIsland.ark", body)
        data = path.read_bytes()
        name = f"000001-e5-{digest(data)[:16]}.sharever-world"
        path = path.rename(path.with_name(name))
        self.put(path.with_name("replica.json"), {"version": 2, "worldId": FRIEND, "copies": [{
            "seq": 1, "hostEpoch": 5, "sha256": digest(data), "size": len(data),
            "savedAt": "2026-12-20T12:00:00.000000Z", "file": name, "title": "Friend World", "map": "TheIsland"}]})
        return path

    def test_every_preference_is_kept_and_new_ones_get_their_defaults(self):
        path = self.state / "preferences.json"
        self.put(path, {"version": 1, "preferences": PREFERENCES})
        store = PreferencesStore(path)
        for _ in range(2):   # read as 0.4.6 left it, then as this version saved it
            loaded = store.load()
            for key, value in PREFERENCES.items():
                with self.subTest(key=key):
                    now = getattr(loaded, key)
                    self.assertEqual(list(now) if isinstance(value, list) else now, value)
            store.save(loaded)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["version"], 1)   # 0.4.6 can still read it

    def test_this_pc_stays_signed_in(self):
        path = self.state / "device-v2.dpapi"
        path.write_bytes(Sealed().protect(json.dumps({
            "version": 1, "origin": "https://sharever.app/api/public/connect/v1/", "credential": {
                "device_id": DEVICE, "token": "shvd_" + "ab" * 32, "expires_at": "2027-02-21T18:42:56Z",
                "scopes": ["heartbeat", "commands:read", "commands:report"], "agent_version": "0.4.6",
                "rotation_pending": False}}).encode()))
        credential = CredentialStore(path, Sealed()).load()
        self.assertEqual((credential.device_id, credential.token, credential.agent_version),
                         (DEVICE, "shvd_" + "ab" * 32, "0.4.6"))

    def test_worlds_passwords_and_every_save_are_kept(self):
        self.put(self.state / "ark-local-worlds.json", {"version": 1, "run": None, "last": "", "worlds": [
            self.world(LOCAL_KEY, "Local Island", session_name="Local Island"),
            self.world(CREW_KEY, "Crew Rock", "Ragnarok", studio=True, managed_epoch=3, session_name="Crew Rock"),
            self.world("c" * 32, "Never started", "ScorchedEarth_P", has_verified_save=False)]})
        (self.state / "world-access.dpapi").write_bytes(Sealed().protect(json.dumps({
            "version": 1, "recovered": False, "worlds": {
                LOCAL_KEY: {"password": "madeup-pass1", "maxPlayers": 20, "pve": True, "gamma": True, "damage": False,
                            "needsPassword": False, "passwordSetAt": 0.0},
                CREW_KEY: {"password": "madeup-pass2", "maxPlayers": 12, "pve": None, "gamma": None, "damage": None,
                           "needsPassword": False, "passwordSetAt": 1798046376.5}}}).encode()))
        folders = [self.snapshot(LOCAL_KEY, "TheIsland", seq, reason, b"island%d" % seq)
                   for seq, reason in enumerate(("manual", "pre-stop", "automatic"), 1)]
        folders.append(self.snapshot(CREW_KEY, "Ragnarok", 1, "pre-stop", b"rock"))
        self.snapshot(GONE_KEY, "TheIsland", 1, "manual", b"gone")
        self.put(self.install / "worlds" / GONE_KEY / "deleted.json", {
            "version": 1, "world": self.world(GONE_KEY, "Old World"), "deleted_at": "2026-12-20T12:00:00Z", "seq": 1})
        engine = self.hosting()
        self.assertTrue(engine.storage_available)
        self.assertEqual({key: (w.title, w.map, w.studio, w.managed_epoch, w.has_verified_save)
                          for key, w in engine.worlds.items()}, {
            LOCAL_KEY: ("Local Island", "TheIsland", False, None, True),
            CREW_KEY: ("Crew Rock", "Ragnarok", True, 3, True),
            "c" * 32: ("Never started", "ScorchedEarth_P", False, None, False)})
        self.assertEqual(engine.access.get(LOCAL_KEY), Access("madeup-pass1", 20, True, True, False))
        self.assertEqual(engine.access.get(CREW_KEY), Access("madeup-pass2", 12, password_set_at=1798046376.5))
        self.assertEqual([(s.seq, s.reason) for s in world_saves.snapshots(engine.worlds[LOCAL_KEY])],
                         [(1, "manual"), (2, "pre-stop"), (3, "automatic")])
        self.assertEqual([s.seq for s in world_saves.snapshots(engine.worlds[CREW_KEY])], [1])
        self.assertEqual([item[0].title for item in engine.deleted_worlds([self.install])], ["Old World"])
        self.assertTrue(all(folder.is_dir() for folder in folders))   # opening Connect deletes no save

    def test_requests_cut_off_by_the_update_are_settled_and_the_rest_kept(self):
        path = self.state / "commands-v2.sqlite3"
        database = sqlite3.connect(path)
        database.executescript(JOURNAL)
        rows = (("world.start", "finished", "succeeded", 1), ("world.stop", "finished", "succeeded", 0),
                ("world.backup", "executing", None, 0), ("world.save", "received", None, 0))
        for number, (kind, stage, outcome, acknowledged) in enumerate(rows, 1):
            database.execute("INSERT INTO commands VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                DEVICE, f"00000000-0000-4000-8000-{number:012d}", CREW, 3, 2, kind, digest(kind.encode()),
                Sealed().protect(b"shvc_" + b"cd" * 32), 1798052276.4, 1798051376.4 if stage != "received" else None,
                1798051376.4 if outcome else None, stage, outcome, "", 0, acknowledged))
        database.execute("INSERT INTO retired_epochs VALUES(?,?)", (FRIEND, 4))
        database.execute("INSERT INTO deleted_worlds VALUES(?,?)", (DELETED, "2026-12-22T18:42:56Z"))
        database.commit()
        database.close()
        journal = CommandJournal(path, protection=Sealed())
        self.addCleanup(journal.close)
        self.assertEqual(journal.recover_interrupted(), 1)
        found = [tuple(row) for row in journal.database.execute(
            "SELECT kind, stage, outcome, acknowledged FROM commands ORDER BY id")]
        self.assertEqual(found, [rows[0], rows[1], ("world.backup", "uncertain", None, 0),
                                 ("world.save", "finished", "rejected", 0)])
        self.assertEqual(journal.superseded().get(FRIEND), 4)
        self.assertEqual(journal.deleted(), {DELETED: "2026-12-22T18:42:56Z"})
        self.assertEqual(journal.database.execute("PRAGMA user_version").fetchone()[0], 3)   # 0.4.6 can open it

    def test_a_friends_world_and_waiting_reports_are_still_there(self):
        package = self.friend_copy()
        sha = digest(package.read_bytes())
        self.put(self.handover / "handover-log.json", {"version": 1, "worlds": {FRIEND: {
            "sha256": sha, "side": "crew", "title": "Friend World",
            "steps": [{"step": "receiving", "at": 1798051385.2, "detail": ""}]}}})
        self.put(self.handover / "save-reports.json", {"version": 1, "sources": {}, "copies": {}, "queue": [{
            "contract": 2, "worldId": CREW, "hostEpoch": 3, "role": "source", "sha256": "ab" * 32,
            "sizeBytes": 131287}]})
        store = ReplicaStore(self.handover / "replicas")
        self.assertEqual(store.fingerprints(), {FRIEND: {
            "sha256": sha, "sizeBytes": package.stat().st_size, "hostEpoch": 5,
            "savedAt": "2026-12-20T12:00:00.000000Z"}})
        read = world_handoff.read_package(store.newest(FRIEND)["path"], sha256=sha)
        self.assertEqual((read.title, read.host_epoch, read.play["crashProtection"]), ("Friend World", 5, True))
        self.assertEqual([item["sha256"] for item in SaveReports(None, self.handover / "save-reports.json").queue],
                         ["ab" * 32])
        self.assertEqual(HandoverLog(self.handover / "handover-log.json").worlds[FRIEND]["title"], "Friend World")

    @unittest.skipUnless(os.name == "nt", "Windows permissions")
    def test_making_the_folder_private_never_locks_the_copies_in_it(self):
        """The first start after 0.4.6 took every permission off the files already there: a crew PC lost its
        copies of friends' worlds, and its waiting reports."""
        package = self.friend_copy()
        before = package.read_bytes()
        self.assertTrue(private_folder.make_private(self.handover))
        self.assertEqual(package.read_bytes(), before)
        self.assertEqual(list(ReplicaStore(self.handover / "replicas").fingerprints()), [FRIEND])
        icacls = str(Path(os.environ["SystemRoot"]) / "System32" / "icacls.exe")
        listing = subprocess.run([icacls, str(package)], capture_output=True, text=True).stdout
        self.assertEqual(len(re.findall(r":(?:\(I\))?\(F\)", listing)), 3, listing)   # this user, SYSTEM, admins

        # A PC where a test build already did it is repaired, once.
        (self.handover / private_folder.MARKER).unlink()
        (self.handover / ".private").write_bytes(b"")
        subprocess.run([icacls, str(package), "/inheritance:r", "/Q"], capture_output=True, check=True)
        with self.assertRaises(PermissionError):
            package.read_bytes()
        self.assertTrue(private_folder.make_private(self.handover))
        self.assertEqual(package.read_bytes(), before)
        self.assertTrue(private_folder.make_private(self.handover, run=lambda _: self.fail("only once")))


if __name__ == "__main__":
    unittest.main()
