"""0.4.8 final7: the security program's first items (relay auth, transfer folder, host authority offline,
the update checked at install time, the structured log and the diagnostics zip, CI)."""

import json
import logging
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sharever_connect import ed25519, event_log, updates
from sharever_connect.command_execution import AUTHORITY_LOST, Execution, Lease, Outcome
from sharever_connect.command_worker import OFFLINE_AUTHORITY, TICK_GAP
from sharever_connect.preparation_io import PrepareCancelled
from tests import test_commands
from tests.test_commands import NOW, envelope

ROOT = Path(__file__).resolve().parents[1]
START = {"game": "ark_se", "mapId": "TheIsland", "hostEpoch": 1, "branch": "public", "mods": [],
         "launch": {}, "requires": {"preparedRevision": 3, "appliedRevision": 3}}


class HostAuthorityOffline(test_commands.Commands):
    """Reuses the command harness; only the tests below run here (the inherited ones run in test_commands)."""

    def start_work(self, kind="world.start"):
        return self.start_claim(envelope(kind, payload=START if kind == "world.start" else None))

    def offline(self, seconds, step=10):
        for _ in range(int(seconds // step)):
            self.now += step
            self.worker.tick()
            while self.device.requests:   # sharever.app can't be reached
                endpoint, _, callback = self.device.requests.pop(0)
                from sharever_connect.device_protocol import Reply
                callback(Reply(0, None, "connection_lost", 0, NOW + self.now - 25))
                self.worker.inflight = None

    def test_a_start_stops_safely_once_offline_too_long(self):
        work = self.start_work()
        self.offline(OFFLINE_AUTHORITY - 20)
        self.assertFalse(work.lease.is_set())          # a short drop doesn't end a start
        self.offline(40)
        self.assertTrue(work.lease.is_set())
        self.assertTrue(work.lease.authority_lost)

    def test_work_that_is_safe_to_finish_goes_on_offline(self):
        work = self.start_work("world.prepare")
        self.offline(OFFLINE_AUTHORITY * 3)
        self.assertFalse(work.lease.is_set())
        self.assertFalse(getattr(work.lease, "authority_lost", False))

    def test_a_renewed_start_keeps_its_window(self):
        work = self.start_work()
        for _ in range(3):
            self.offline(OFFLINE_AUTHORITY - 30)
            self.worker.inflight, self.worker.not_before, work.next_lease = None, {}, 0   # back online
            self.device.requests.clear()
            self.worker.tick()
            self.reply("progress", {"expiresAt": iso_from(self.now, 240), "leaseCapAt": iso_from(self.now, 360)})
            self.device.requests.clear()
        self.assertFalse(work.lease.is_set())
        self.assertFalse(getattr(work.lease, "authority_lost", False))

    def test_waking_from_sleep_gives_time_to_reconnect(self):
        work = self.start_work()
        self.now += OFFLINE_AUTHORITY * 4       # asleep: no ticks at all
        self.worker.tick()
        self.assertFalse(work.lease.is_set())
        self.offline(OFFLINE_AUTHORITY + TICK_GAP)
        self.assertTrue(work.lease.is_set())


for _name in dir(test_commands.Commands):
    if _name.startswith("test_") and _name not in HostAuthorityOffline.__dict__:
        setattr(HostAuthorityOffline, _name, None)


def iso_from(now, offset):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(NOW + now - 25 + offset, timezone.utc).isoformat(timespec="microseconds")


class AuthorityLostOutcome(unittest.TestCase):
    def test_the_start_ends_the_loading_server_and_fails_cleanly(self):
        host = MagicMock()
        execution = Execution(host, self.enterContext(tempfile.TemporaryDirectory()))
        lease = Lease()
        lease.renew(float("inf"))
        lease.authority_lost = True
        lease.cancel()
        with patch("sharever_connect.command_execution.check_cancel"), \
                patch.object(execution, "_perform", side_effect=PrepareCancelled("offline")):
            outcome = execution.perform(SimpleNamespace(kind="world.start"), None, lease)
        self.assertEqual((outcome.state, outcome.detail), ("failed", AUTHORITY_LOST))
        host.cancel_start.assert_called_once_with()

    def test_a_save_is_never_stopped_for_it(self):
        host = MagicMock()
        execution = Execution(host, self.enterContext(tempfile.TemporaryDirectory()))
        lease = Lease()
        lease.renew(float("inf"))
        lease.authority_lost = True
        with patch("sharever_connect.command_execution.check_cancel"), \
                patch.object(execution, "_perform", side_effect=PrepareCancelled("x")):
            outcome = execution.perform(SimpleNamespace(kind="world.save"), None, lease)
        self.assertNotEqual(outcome.detail, AUTHORITY_LOST)
        host.cancel_start.assert_not_called()


class TransferFolder(unittest.TestCase):
    def test_netd_is_told_its_transfer_folder(self):
        from sharever_network.supervisor import NetworkSupervisor

        with tempfile.TemporaryDirectory() as folder:
            supervisor = NetworkSupervisor(MagicMock(), command=["netd"], transfer_root=Path(folder) / "handover")
            index = supervisor.extra_args.index("--transfer-root")
            self.assertEqual(Path(supervisor.extra_args[index + 1]), (Path(folder) / "handover").resolve())
            self.assertNotIn("--transfer-root", NetworkSupervisor(MagicMock(), command=["netd"]).extra_args)

    def test_connect_passes_its_handover_folder(self):
        text = (ROOT / "sharever_connect" / "__main__.py").read_text(encoding="utf-8")
        self.assertIn('transfer_root=paths.state / "handover"', text)
        handover = (ROOT / "sharever_connect" / "command_qt.py").read_text(encoding="utf-8")
        self.assertIn('folder = path.parent / "handover"', handover)   # the same folder: state/handover


class RelayDeploy(unittest.TestCase):
    def test_the_service_runs_the_relay_with_its_key(self):
        service = (ROOT / "sharever_network" / "relay-deploy" / "sharever-relay.service").read_text(encoding="utf-8")
        self.assertIn("--auth-key-file ${CREDENTIALS_DIRECTORY}/auth.key", service)
        self.assertIn("LoadCredential=auth.key:/etc/sharever-relay/auth.key", service)
        self.assertNotIn("--insecure-open", service)
        install = (ROOT / "sharever_network" / "relay-deploy" / "install.sh").read_text(encoding="utf-8")
        self.assertIn("install -m 0600 auth.key /etc/sharever-relay/auth.key", install)
        self.assertIn("exit 1", install)


class UpdateSignatures(unittest.TestCase):
    def test_the_maintained_library_agrees_with_the_release_signer(self):
        secret = bytes(range(32))
        public = ed25519.public_key(secret)
        signature = ed25519.sign(secret, b"0.4.9|1|ab|https://sharever.app/x.msi")
        self.assertTrue(updates.verify(public, b"0.4.9|1|ab|https://sharever.app/x.msi", signature))
        self.assertFalse(updates.verify(public, b"0.4.9|2|ab|https://sharever.app/x.msi", signature))
        self.assertFalse(updates.verify(public, b"anything", b"short"))
        self.assertFalse(updates.verify(b"bad", b"anything", signature))

    def test_updates_no_longer_verify_with_the_home_grown_code(self):
        text = (ROOT / "sharever_connect" / "updates.py").read_text(encoding="utf-8")
        self.assertNotIn("ed25519.verify", text)
        self.assertIn("from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey", text)
        self.assertIn("cryptography==", (ROOT / "requirements.txt").read_text(encoding="utf-8"))


class StructuredLog(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        event_log.uninstall()
        self.handler = event_log.install(self.folder)
        self.addCleanup(event_log.uninstall)

    def lines(self):
        self.handler.sink.flush()
        return [json.loads(line) for line in (self.folder / event_log.FILE).read_text(encoding="utf-8").splitlines()]

    def test_each_line_says_when_where_how_bad_and_which_work(self):
        log = logging.getLogger("sharever_connect.handover")
        with event_log.correlation("3f2a9b1e-0000-4000-8000-000000000000",
                                   world="313dd61d-1683-4022-a691-4919f2d121f2", device="a1b2c3d4eeee"):
            log.warning("The copy waits for %s", "the host")
        log.info("Outside any work")
        first, second = self.lines()
        self.assertEqual(first["level"], "warning")
        self.assertEqual(first["component"], "handover")
        self.assertEqual(first["message"], "The copy waits for the host")
        self.assertEqual((first["corr"], first["world"], first["device"]), ("c-3f2a9b1e", "w-313dd61d", "d-a1b2c3d4"))
        self.assertTrue(first["at"].endswith("+00:00"))
        self.assertNotIn("corr", second)

    def test_errors_carry_their_type_and_a_redacted_trace(self):
        log = logging.getLogger("sharever_network.supervisor")
        try:
            raise OSError(r"C:\Users\Someone\AppData\Roaming\Sharever\Network\api-token: denied")
        except OSError:
            log.exception("netd couldn’t start")
        record = self.lines()[0]
        self.assertEqual(record["error"], "OSError")
        self.assertNotIn("Someone", json.dumps(record))
        self.assertIn(r"C:\Users\[user]", "\n".join(record["trace"]))

    def test_nothing_personal_or_secret_gets_through(self):
        text = event_log.redact(
            "player me@example.com at 203.0.113.9:7777 steam 76561198000000001 token=abcdefSECRET "
            "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig key=Zm9v "
            "wg +4JqYcW0g8X0H9c3m3z5b7xQmP2Yb1o9Gq4Fh6Ue8Lk= sha " + "ab" * 32 +
            " ticket shvc_" + "a" * 40 + r" path C:\Users\Kestrel\Documents\x.ark /home/kestrel/x"
            " world 313dd61d-1683-4022-a691-4919f2d121f2 fe80::1:2:3:4")
        for secret in ("me@example.com", "203.0.113.9", "76561198000000001", "abcdefSECRET", "eyJhbGci", "Zm9v",
                       "+4JqYcW0g8X0", "ab" * 32, "shvc_aaaa", "Kestrel", "kestrel", "1683-4022", "fe80::1"):
            self.assertNotIn(secret, text)
        self.assertIn("313dd61d…", text)
        self.assertEqual(event_log.redact("The key was not found"), "The key was not found")
        for name in ("ServerAdminPassword", "admin_password", "relayTicket", "accessToken", "--api-key", "apiKey",
                     '"client_secret"', "SHAREVER_KEY"):   # a secret is one under a longer name too
            for mark in ("=", ": "):
                self.assertNotIn("Zm9vYmFy", event_log.redact(f"start {name}{mark}Zm9vYmFy done"), name)
        self.assertNotIn("Zm9vYmFy", event_log.redact("netd --api-key Zm9vYmFy --up"))
        self.assertEqual(event_log.redact("monkey: 3, turkeys=4"), "monkey: 3, turkeys=4")

    def test_save_diagnostics_works_off_the_window_and_says_how_it_went(self):
        """0.5.6: full logs took a third of a second to read, clean and pack, and the window stood still."""
        from sharever_connect.views import diagnostics

        class Save:
            words, on = "", True

            def setText(self, words):
                self.words = words

            def setEnabled(self, on):
                self.on = on

        for error, said in ((None, "Saved"), (OSError("full"), "Couldn’t save")):
            jobs, opened = [], []
            view = SimpleNamespace(save_target=lambda: self.folder / "out.zip", diagnostic_sources=dict,
                                   report_text=lambda: "ok", save=Save())
            view.diagnostics_saved = lambda *words: diagnostics.DiagnosticsView.diagnostics_saved(view, *words)
            with patch.object(diagnostics, "read_later", lambda *job: jobs.append(job)), \
                    patch.object(diagnostics.QDesktopServices, "openUrl", opened.append), \
                    patch.object(event_log, "collect", side_effect=error) as collect:
                diagnostics.DiagnosticsView.save_diagnostics(view)
                self.assertEqual((view.save.words, view.save.on), ("Saving…", False))
                collect.assert_not_called()   # nothing on the window's own thread
                _owner, _key, work, done, failed = jobs[0]
                try:
                    done(work())
                except OSError as problem:
                    failed(problem)
            self.assertEqual((view.save.words, view.save.on, len(opened)), (said, True, int(error is None)))

    def test_the_diagnostics_zip_is_redacted_and_says_what_is_missing(self):
        source = self.folder / "netd.log"
        source.write_text("peer 198.51.100.7:51820 up\nuser me@example.com\n", encoding="utf-8")
        target = self.folder / "out.zip"
        names = event_log.collect(target, {"network/netd.log": source, "connect/missing.log": self.folder / "no"},
                                  "[✓] Windows: ok")
        self.assertEqual(names, ["report.txt", "network/netd.log"])
        with zipfile.ZipFile(target) as archive:
            netd = archive.read("network/netd.log").decode()
            report = archive.read("report.txt").decode()
        self.assertNotIn("198.51.100.7", netd)
        self.assertNotIn("me@example.com", netd)
        self.assertIn("Not found on this PC: connect/missing.log", report)
        self.assertIn("[✓] Windows: ok", report)

    def test_the_diagnostics_zip_never_takes_the_network_key_or_token(self):
        from sharever_connect.views.diagnostics import DiagnosticsView

        view = SimpleNamespace(log_path=lambda: self.folder / "connect.jsonl")
        sources = DiagnosticsView.diagnostic_sources(view)
        self.assertIn("connect/events.jsonl", sources)
        self.assertIn("connect/handover-log.json", sources)
        for path in sources.values():
            self.assertNotIn(path.name, ("identity.json", "api-token", "device-v2.dpapi", "world-access.dpapi"))


class ContinuousIntegration(unittest.TestCase):
    def test_the_release_gate_runs_on_every_push_without_secrets(self):
        workflow = (ROOT / ".github" / "workflows" / "release-gate.yml").read_text(encoding="utf-8")
        self.assertIn("runs-on: windows-latest", workflow)
        self.assertIn("python scripts/release_gate.py", workflow)
        self.assertIn("contents: read", workflow)
        self.assertNotIn("${{ secrets", workflow)


if __name__ == "__main__":
    unittest.main()
