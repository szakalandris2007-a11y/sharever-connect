import codecs
import io
import os
import struct
import unittest
import zlib
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from sharever_connect.ark_local_protocol import ObservationError, parse_mod_rules
from sharever_connect.ark_studio import RuntimeMods, Start, StudioEngine, _digest
from sharever_connect.ark_studio_config import CATALOG, Configuration, Preparation, Scope, Ini, decode_ini, overlay, render, row_class
from sharever_connect.ark_workshop import Workshop, unpack_asset
from sharever_connect.ark_worlds import World, own_world_directory, write_record
from sharever_connect.device_protocol import decode_reply, encode_request
from sharever_connect.preparation_io import PrepareCancelled, PrepareError, replace_file
from sharever_connect.server_preparation import SteamBuild

PREPARED = SteamBuild("21291776", "1100426918788335118", 0, 0)

WORLD = "01cf2fb5-d95d-4c3a-a992-931020f1b112"
MOD_A = "1404697612"
MOD_B = "1999447172"
COMMON = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 1}
LAUNCH = {"branch": "public", "flags": ["-NoBattlEye"]}


def configuration(revision=1, active=(), *, settings=None, gus="", game=""):
    return Configuration.parse(Scope(WORLD, revision, 1), COMMON | {
        "catalogVersion": 2, "launch": LAUNCH, "settings": settings or {},
        "iniOverrides": gus, "gameIniOverrides": game, "activeMods": list(active),
        "mods": [{"id": number, "enabled": number in active} for number in dict.fromkeys((*active, MOD_A, MOD_B))],
    })


def request(config):
    p = config.preparation
    revision = p.scope.revision
    return Start.parse(p.scope, COMMON | {"branch": p.branch, "launch": LAUNCH, "mods": list(p.active_mods),
                                         "requires": {"preparedRevision": revision, "appliedRevision": revision}})


class IniTests(unittest.TestCase):
    def test_exact_pinned_catalog_counts_and_typed_files(self):
        self.assertEqual(len(CATALOG["settings"]), 363)
        self.assertEqual(len(CATALOG["launchFlags"]), 17)
        self.assertEqual(len(CATALOG["maps"]), 12)
        gus, game = render("", "", {"xpmultiplier": 12, "bAllowUnlimitedRespecs": True}, (MOD_B, MOD_A))
        self.assertIn("XPMultiplier=12", gus)
        self.assertIn(f"ActiveMods={MOD_B},{MOD_A}", gus)
        self.assertIn("bAllowUnlimitedRespecs=True", game)
        self.assertNotIn("HarvestAmountMultiplier", gus)

    def test_lossless_overlay_rebase_and_clear(self):
        text = "; comment\r\n[ServerSettings]\r\nXpMultiplier =2\nOtherLocalKey=Árvíz\r\n[Other]\rKey=value"
        original = codecs.BOM_UTF16_LE + text.encode("utf-16-le")
        rendered = render("; desired note\n[ServerSettings]\nXPMultiplier=10\n", "", {}, (MOD_A,))[0]
        updated, ownership = overlay(original, rendered, (), settings_file=True)
        edited = decode_ini(updated)[0]
        self.assertTrue(updated.startswith(codecs.BOM_UTF16_LE))
        self.assertIn("; comment\r\n[ServerSettings]\r\nXpMultiplier =10\nOtherLocalKey=Árvíz\r\n", edited)
        self.assertIn("[Other]\rKey=value", edited)
        cleared, _ = overlay(updated, "", ownership, settings_file=True)
        self.assertIn("XpMultiplier =2\n", decode_ini(cleared)[0])
        self.assertNotIn("ActiveMods", decode_ini(cleared)[0])

    def test_nested_repeats_and_unrelated_entries(self):
        baseline = b"[Other]\nKey=A\nKey=B\n"
        raw = ('[/script/shootergame.shootergamemode]\n'
               'ConfigOverrideItemMaxQuantity=(ItemClassString="A",Quantity=(MaxItemQuantity=100,bIgnoreMultiplier=True))\n'
               'ConfigOverrideItemMaxQuantity=(ItemClassString="B",Quantity=(MaxItemQuantity=12,bIgnoreMultiplier=False))\n')
        rendered = render("", raw, {}, ())[1]
        once, changes = overlay(baseline, rendered, (), settings_file=False)
        twice, _ = overlay(once, rendered, changes, settings_file=False)
        self.assertEqual(once, twice)
        self.assertTrue(twice.startswith(baseline))
        self.assertEqual(twice.count(b"ConfigOverrideItemMaxQuantity="), 2)

    def test_class_rows_replace_by_class_and_keep_the_rest(self):
        """20 Dec review: a PC's Wood=3.0 row and a profile's Wood=2.0 + Stone=2.0 gave Wood twice."""
        key = "HarvestResourceItemAmountClassMultipliers"
        baseline = ("[/script/shootergame.shootergamemode]\n; my note\nXPMultiplier=2\n"
                    f'{key}=(ClassName="PrimalItemResource_Wood_C",Multiplier=3.0)\n'
                    f'{key}=(ClassName="PrimalItemResource_Metal_C",Multiplier=4.0)\n'
                    "[Other]\nKey=A\n").encode()
        classes = ["Wood", "Stone", "Thatch", "Fiber", "Flint", "Obsidian", "Crystal", "Oil", "Pearl", "Silica"]
        raw = "[/script/shootergame.shootergamemode]\n" + "".join(
            f'{key}=(ClassName="PrimalItemResource_{name}_C",Multiplier=2.0)\n' for name in classes)
        rendered = render("", raw, {}, ())[1]
        once, changes = overlay(baseline, rendered, (), settings_file=False)
        text = once.decode()
        rows = [line for line in text.splitlines() if line.startswith(key)]
        self.assertEqual(len(rows), 11, "ten classes from the profile plus the PC's own Metal row")
        self.assertEqual(sum("_Wood_C" in row for row in rows), 1)
        self.assertIn('ClassName="PrimalItemResource_Wood_C",Multiplier=2.0', text)
        self.assertIn('ClassName="PrimalItemResource_Metal_C",Multiplier=4.0', text)
        self.assertIn("; my note", text)
        self.assertIn("XPMultiplier=2", text)
        self.assertIn("[Other]\nKey=A", text)
        twice, _ = overlay(once, rendered, changes, settings_file=False)
        self.assertEqual(once, twice, "the same profile again changes nothing")
        self.assertEqual(row_class(f'(ClassName="PrimalItemResource_Wood_C",Multiplier=2.0)'),
                         ("classname", "primalitemresource_wood_c"))
        self.assertIsNone(row_class("(Multiplier=2.0)"))

    def test_rejects_claims_that_could_overwrite_protected_values_or_mismatch(self):
        for bad in (" +ServerAdminPassword=value", "RconPort=11222", ".ActiveMods=12345", "QueryPort=30001",
                    "BanListURL=http://example.test/x", "CustomDynamicConfigUrl=http://example.test",
                    "MessageOfTheDay=Visit https://example.test"):
            with self.subTest(bad=bad), self.assertRaises(PrepareError):
                configuration(gus="[ServerSettings]\n" + bad)
        with self.assertRaises(PrepareError):
            configuration(gus="[ServerSettings]\nXPMultiplier=1\nxpmultiplier=2")
        with self.assertRaises(PrepareError):
            configuration(settings={"XPMultiplier": True})
        with self.assertRaises(PrepareError):
            configuration(game='[/script/shootergame.shootergamemode]\nConfigOverrideItemMaxQuantity=(Name="Incomplete"')
        with self.assertRaises(PrepareError):
            Preparation.parse(Scope(WORLD, 1, 1), COMMON | {"mods": [MOD_A, MOD_A], "branch": "public"})

    def test_local_password_line_is_unchanged(self):
        local = b"[ServerSettings]\r\nServerAdminPassword=private\r\nRCONPort=25002\r\n"
        config, _ = overlay(local, "[ServerSettings]\nXPMultiplier=3\n", (), settings_file=True)
        self.assertTrue(config.startswith(local))


class TransactionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.engine = StudioEngine(self.root)
        self.engine.config.mkdir(parents=True)
        self.marker = self.engine.config / "GameUserSettings.ini"
        self.marker.write_bytes(b"; existing\n")
        self.cancel = Event()
        self.report = lambda _: None
        self.enterContext(patch("sharever_connect.ark_studio.check_install", return_value=self.root / "ARK.exe"))
        self.enterContext(patch("sharever_connect.ark_studio.prepared_build", return_value=PREPARED))
        self.enterContext(patch("sharever_connect.ark_studio.install_lock", side_effect=lambda _: nullcontext()))
        self.enterContext(patch("sharever_connect.ark_studio.uses_executable", return_value=False))
        self.enterContext(patch("sharever_connect.ark_studio._require_space"))

    def test_revision_and_fingerprints_gate_start_and_recovery(self):
        initial = configuration(settings={"XPMultiplier": 3})
        with self.assertRaises(PrepareError):
            self.engine.apply(initial, self.cancel, self.report)
        self.engine.prepare(initial.preparation, self.cancel, self.report)
        self.engine.apply(initial, self.cancel, self.report)
        self.assertEqual(self.engine.require_start(request(initial)), ())
        with self.assertRaisesRegex(PrepareError, "different configuration"):
            self.engine.apply(configuration(settings={"XPMultiplier": 4}), self.cancel, self.report)
        with self.assertRaises(PrepareError):
            self.engine.require_start(request(configuration(2)))
        self.marker.write_bytes(self.marker.read_bytes() + b"; external change\n")
        with self.assertRaisesRegex(PrepareError, "changed outside Connect"):
            self.engine.require_start(request(initial))
        self.engine.apply(initial, self.cancel, self.report)
        self.assertIn(b"; external change", self.marker.read_bytes())
        self.assertEqual(self.engine.require_start(request(initial)), ())

    def test_ark_rewriting_its_inis_on_close_is_put_back_once_not_a_failed_start(self):
        initial = configuration(settings={"XPMultiplier": 3})
        self.engine.prepare(initial.preparation, self.cancel, self.report)
        self.engine.apply(initial, self.cancel, self.report)
        applied = self.marker.read_bytes()
        self.assertEqual(self.engine.restore_applied(request(initial)), ())          # nothing changed
        self.marker.write_bytes(applied + b"; ARK wrote this on exit\n")
        with self.assertRaisesRegex(PrepareError, r"still running.*code S11"):
            self.engine.restore_applied(request(initial), server_running=lambda: True)
        with self.assertLogs("sharever_connect.studio", "WARNING") as logs:
            self.assertEqual(self.engine.restore_applied(request(initial)), ("GameUserSettings.ini",))
        self.assertIn("code S10", logs.output[0])
        self.assertEqual(self.marker.read_bytes(), applied)
        self.assertEqual(self.engine.require_start(request(initial)), ())             # Try again never loops

    def test_newer_server_files_alone_never_block_the_same_worlds_next_start(self):
        """Check server files can bring a newer build: the world's next start, with nothing changed on sharever.app,
        was refused as "a different preparation plan" for good."""
        initial = configuration(settings={"XPMultiplier": 3})
        self.engine.prepare(initial.preparation, self.cancel, self.report)
        self.engine.apply(initial, self.cancel, self.report)
        newer = SteamBuild("99999999", "1234567890", 0, 0)
        with patch("sharever_connect.ark_studio.prepared_build", return_value=newer):
            with self.assertRaises(PrepareError):
                self.engine.require_start(request(initial))   # not before the mods and settings are looked at again
            self.engine.prepare(initial.preparation, self.cancel, self.report, reuse_verified=True)
            self.engine.apply(initial, self.cancel, self.report)
            self.assertEqual(self.engine.require_start(request(initial)), ())
            other = configuration(active=(MOD_A,))   # the same revision with other mods is still refused
            with self.assertRaisesRegex(PrepareError, "different preparation plan"):
                self.engine.prepare(other.preparation, self.cancel, self.report)

    def test_interrupted_two_file_write_restores_both_original_paths(self):
        self.engine.state.mkdir()
        job = "ini-txn-" + "a" * 32
        stage = self.engine.state / job
        stage.mkdir()
        original = self.marker.read_bytes()
        new = b"[ServerSettings]\nXPMultiplier=5\n"
        (stage / "before-0").write_bytes(original)
        self.marker.write_bytes(new)
        write_record(self.engine.pending, {"job": job, "before": [_digest(original), None],
                                          "after": [_digest(new), _digest(b"")]})
        self.engine._recover_config()
        self.assertEqual(self.marker.read_bytes(), original)
        self.assertFalse((self.engine.config / "Game.ini").exists())
        self.assertFalse(self.engine.pending.exists())

    def test_removing_mods_preserves_verified_checkpoint_of_affected_world(self):
        import uuid

        initial = configuration(active=(MOD_A,))
        installed = {"id": MOD_A, "version": "1"}
        with (patch.object(self.engine.workshop, "acquire", return_value=installed),
              patch.object(self.engine.workshop, "installed", return_value=installed)):
            self.engine.prepare(initial.preparation, self.cancel, self.report)
            self.engine.apply(initial, self.cancel, self.report)
        world = World(uuid.UUID(WORLD).hex, "TheIsland", "Studio fixture", str(self.root), studio=True)
        own_world_directory(world, allow_create=True)
        (world.directory / "TheIsland.ark").write_bytes(b"saved with Workshop mod")
        (world.directory / "player.arkprofile").write_bytes(b"player")
        cleared = configuration(2)
        self.engine.prepare(cleared.preparation, self.cancel, self.report)
        receipt = self.engine.apply(cleared, self.cancel, self.report)
        copy = self.engine.state / receipt["job"] / "world-before-removal"
        self.assertEqual((copy / "TheIsland.ark").read_bytes(), b"saved with Workshop mod")
        self.assertEqual((copy / "player.arkprofile").read_bytes(), b"player")
        self.assertEqual(self.engine.require_start(request(cleared)), ())

    @unittest.skipUnless(os.name == "nt", "Windows sharing violation semantics")
    def test_atomic_file_replace_retries_a_transient_windows_reader(self):
        import ctypes

        staged = Mock()
        staged.replace.side_effect = [ctypes.WinError(5), None]
        with patch("sharever_connect.preparation_io.time.sleep") as wait:
            replace_file(staged, self.marker)
        wait.assert_called_once()
        self.assertEqual(staged.replace.call_count, 2)

    def test_cancelled_workshop_does_not_authorize_start(self):
        initial = configuration(active=(MOD_A, MOD_B))
        with patch.object(self.engine.workshop, "acquire", side_effect=PrepareCancelled("Stopped")):
            with self.assertRaises(PrepareCancelled):
                self.engine.prepare(initial.preparation, self.cancel, self.report)
        with self.assertRaises(PrepareError):
            self.engine.require_start(request(initial))

    def test_report_active_only_for_matching_runtime_order(self):
        initial = configuration(active=(MOD_B, MOD_A))
        installed = lambda number: {"id": number, "version": "1"}
        with (patch.object(self.engine.workshop, "acquire", side_effect=lambda number, *_: installed(number)),
              patch.object(self.engine.workshop, "installed", side_effect=installed),
              patch.object(self.engine.workshop, "downloaded", return_value=None)):
            self.engine.prepare(initial.preparation, self.cancel, self.report)
            for order, expected in (((MOD_A, MOD_B), "installed"), ((MOD_B, MOD_A), "active")):
                body = self.engine.world_report(initial, RuntimeMods(initial.preparation.scope, True, order))
                self.assertEqual([item["state"] for item in body["mods"]], [expected, expected])
                self.assertTrue(encode_request("worlds/report", body))
        headers = {"content-type": "application/json", "cache-control": "no-store", "x-sharever-contract": "2"}
        self.assertFalse(decode_reply("worlds/report", 200, headers, b'{"ok":true}', 0).error)


class WorkshopTests(unittest.TestCase):
    def test_interrupted_pair_publication_restores_previous_content_and_descriptor(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = root / "studio"
        state.mkdir()
        workshop = Workshop(root, state)
        content, descriptor = workshop._targets(MOD_A)
        content.mkdir(parents=True)
        (content / "new.uasset").write_bytes(b"new")
        descriptor.write_bytes(b"owned descriptor")
        job = "mod-txn-" + "0" * 32
        stage = state / job
        backup = stage / "backup" / "0"
        backup.mkdir(parents=True)
        (backup / "old.uasset").write_bytes(b"old")
        (stage / "descriptor").write_bytes(b"new descriptor")
        write_record(workshop.intent, {"job": job, "id": MOD_A, "had": [True, True]})
        workshop.recover()
        self.assertEqual((content / "old.uasset").read_bytes(), b"old")
        self.assertEqual(descriptor.read_bytes(), b"owned descriptor")
        self.assertFalse(workshop.intent.exists())

    @unittest.skipUnless(os.name == "nt", "a file open elsewhere holds its folder only on Windows")
    def test_a_mod_folder_another_program_holds_for_a_moment(self):
        """23 Dec: one PermissionError while undoing a half-installed mod stopped a whole mod download."""
        from threading import Timer
        root = Path(self.enterContext(TemporaryDirectory()))
        state = root / "studio"
        state.mkdir()
        workshop = Workshop(root, state)
        content, _descriptor = workshop._targets(MOD_A)
        content.mkdir(parents=True)
        (content / "new.uasset").write_bytes(b"new")
        job = "mod-txn-" + "0" * 32
        backup = state / job / "backup" / "0"
        backup.mkdir(parents=True)
        (backup / "old.uasset").write_bytes(b"old")
        write_record(workshop.intent, {"job": job, "id": MOD_A, "had": [True, False]})
        held = (content / "new.uasset").open("rb")   # as a virus scan does
        with patch("sharever_connect.preparation_io.time.sleep"), self.assertRaisesRegex(PrepareError, "Close ARK"):
            workshop.recover()                       # never let go: plain words, and nothing is lost
        self.assertTrue(workshop.intent.exists())
        self.assertEqual((content / "new.uasset").read_bytes(), b"new")
        release = Timer(0.3, held.close)
        release.start()
        self.addCleanup(release.join)
        workshop.recover()                           # let go after a moment: it just works
        self.assertEqual((content / "old.uasset").read_bytes(), b"old")
        self.assertFalse(workshop.intent.exists())

    def installed_mod(self):
        from sharever_connect import ark_workshop
        root = Path(self.enterContext(TemporaryDirectory()))
        state = root / "studio"
        state.mkdir()
        workshop = Workshop(root, state)
        content, descriptor = workshop._targets(MOD_A)
        content.mkdir(parents=True)
        (content / "a.uasset").write_bytes(b"mod")
        descriptor.write_bytes(b"descriptor")
        receipt = {"id": MOD_A, "version": "77", "sha": ark_workshop.fingerprint(content, descriptor), "job": "mod-txn-" + "1" * 32}
        write_record(workshop._receipt(MOD_A), receipt)
        return workshop, receipt, content

    def test_an_unchanged_mod_is_hashed_once_per_session(self):
        from sharever_connect import ark_workshop
        workshop, receipt, content = self.installed_mod()
        with patch.object(ark_workshop, "fingerprint", wraps=ark_workshop.fingerprint) as full:
            self.assertEqual(workshop.installed(MOD_A), receipt)
            self.assertEqual(workshop.installed(MOD_A), receipt)
            self.assertEqual(full.call_count, 1)
            (content / "a.uasset").write_bytes(b"changed!")
            self.assertIsNone(workshop.installed(MOD_A))       # a changed file is noticed and checked in full
            self.assertEqual(full.call_count, 2)

    def test_an_up_to_date_mod_skips_validate_and_reinstall(self):
        from sharever_connect import ark_workshop
        workshop, receipt, _ = self.installed_mod()
        calls, updates = [], []

        def tool(path, arguments, cancel, watch, **_):
            calls.append(arguments)
            watch(f"Success. Downloaded item {MOD_A} to somewhere")
            return 0
        with (patch.object(ark_workshop, "run_tool", tool), patch.object(ark_workshop, "_bootstrap"),
              patch.object(ark_workshop, "_require_space"),
              patch.object(ark_workshop, "steam_tool_path", lambda root: nullcontext(root)),
              patch.object(workshop, "downloaded", return_value=(Path("x"), "77")),
              patch.object(workshop, "_publish") as publish):
            self.assertEqual(workshop.acquire(MOD_A, Event(), updates.append), receipt)
        self.assertNotIn("validate", calls[0])
        publish.assert_not_called()
        self.assertEqual([update.stage for update in updates], ["Checking for updates", "Up to date"])

    def test_a_missing_mod_is_downloaded_with_validate(self):
        from sharever_connect import ark_workshop
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "studio").mkdir()
        workshop = Workshop(root, root / "studio")
        calls = []

        def tool(path, arguments, cancel, watch, **_):
            calls.append(arguments)
            return 1
        with (patch.object(ark_workshop, "run_tool", tool), patch.object(ark_workshop, "_bootstrap"),
              patch.object(ark_workshop, "_require_space"),
              patch.object(ark_workshop, "steam_tool_path", lambda root: nullcontext(root))):
            with self.assertRaises(PrepareError):
                workshop.acquire(MOD_A, Event(), lambda update: None)
        self.assertIn("validate", calls[0])

    def test_bounded_unreal_chunks(self):
        original = b"ARK asset" * 12
        block = zlib.compress(original)
        source = struct.pack("<6Q", 0x9E2A83C1, 131072, len(block), len(original), len(block), len(original)) + block
        output = io.BytesIO()
        self.assertEqual(unpack_asset(io.BytesIO(source), output, Event()), len(original))
        self.assertEqual(output.getvalue(), original)
        for bad in (source + b"\x00", source[:-3]):
            with self.assertRaises(PrepareError):
                unpack_asset(io.BytesIO(bad), io.BytesIO(), Event())

    def test_actual_game_rule_order_is_indexed_and_contiguous(self):
        prefix = b"\xff\xff\xff\xffE"
        packet = (prefix + b"\x03\x00HASACTIVEMODS_i\x001\0MOD1_s\0" + MOD_A.encode() +
                  b":87CB9E1D490C5FA6D4F255B2952F8302\0MOD0_s\0" + MOD_B.encode() + b"\0")
        self.assertEqual(parse_mod_rules(packet), (MOD_B, MOD_A))
        with self.assertRaises(ObservationError):
            parse_mod_rules(packet.replace(b"MOD0_s", b"MOD2_s"))
