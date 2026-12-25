"""0.4.8 final review: one test (or more) per finding. Each failed on 579ef91 before its fix."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sharever_connect import world_saves
from sharever_connect.ark_worlds import World
from sharever_connect.crew_hosting import CrewHosting
from sharever_connect.replication import ReplicaSender
from tests.test_crew_hosting import run_now
from tests.test_handover import KEY, WORLD_ID, write_saves


def evidence(running, phase):
    return SimpleNamespace(process_running=running, phase=SimpleNamespace(name=phase))


class Offers:
    """Sharever Network for the host: offer_file works unless ``fail`` is set."""

    def __init__(self):
        self.offers, self.fail = [], False

    def offer_file(self, world_id, path):
        if self.fail:
            raise OSError("network down")
        from sharever_connect import world_handoff
        package = world_handoff.read_package(Path(path))
        self.offers.append(path)
        return {"sha256": package.sha256, "size": package.size}

    def open_world(self, world_id):
        return True


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class F1StoppedOnlyWithTheFinalSaveTests(unittest.TestCase):
    """F1: "stopped" never goes out with a save older than the one the world stopped with."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.world = World(KEY, "TheIsland", "Crew Island", str(self.root / "here"), has_verified_save=True,
                           studio=True, managed_epoch=4, session_name="Crew Island")
        write_saves(self.world, b"first")
        world_saves.take(self.world, "autosave")
        self.engine = SimpleNamespace(run=SimpleNamespace(world=KEY), worlds={KEY: self.world},
                                      _epoch_retired=lambda world_id, epoch: False, web_deleted=lambda world: False)
        self.clock = [0.0]
        self.transport = Offers()
        self.sender = self.new_sender()
        self.sender.recovered = True

    def new_sender(self):
        return ReplicaSender(self.engine, self.transport, self.root / "sent", run_now, now=lambda: self.clock[0])

    def play_then_stop(self):
        self.sender.tick(evidence(True, "PLAYING"))           # final8: nothing is packed during play
        write_saves(self.world, b"final")                     # Save and stop: ARK's last save
        world_saves.take(self.world, "pre-stop")              # what ArkHosting keeps at Save and stop
        self.engine.run = None

    def test_a_restart_before_the_final_save_is_packed_still_says_stopping(self):
        self.play_then_stop()                                 # Connect closes here: quit, update, crash
        restarted = self.new_sender()
        self.assertTrue(restarted.final_pending(WORLD_ID), "before reading its packages back")
        restarted.tick(evidence(False, "STOPPED"))            # reads back the packages on disk: none from play
        self.assertTrue(restarted.final_pending(WORLD_ID), "the final save isn't packed yet")
        self.clock[0] += 1
        restarted.tick(evidence(False, "STOPPED"))            # packs the final save
        self.assertFalse(restarted.final_pending(WORLD_ID))
        self.assertEqual(restarted.packed[WORLD_ID], (4, world_saves.snapshots(self.world)[-1].seq))

    def test_a_slow_final_pack_holds_as_long_as_it_takes(self):
        self.play_then_stop()
        self.clock[0] += 60 * 60
        self.assertTrue(self.sender.final_pending(WORLD_ID))
        self.sender.tick(evidence(False, "STOPPED"))
        self.assertFalse(self.sender.final_pending(WORLD_ID))

    def test_a_failed_copy_during_play_never_delays_the_final_save(self):
        self.transport.fail = True
        self.sender.tick(evidence(True, "PLAYING"))           # final8: nothing goes out during play
        self.transport.fail = False
        write_saves(self.world, b"final")
        world_saves.take(self.world, "manual")
        self.engine.run = None
        self.clock[0] += 3                                    # well within the 5 minute pause
        self.sender.tick(evidence(False, "STOPPED"))
        self.assertFalse(self.sender.final_pending(WORLD_ID))
        self.assertEqual(self.sender.packed[WORLD_ID][1], world_saves.snapshots(self.world)[-1].seq)

    def test_a_failed_final_pack_is_tried_again_soon(self):
        self.play_then_stop()
        with patch("sharever_connect.world_handoff.export_package", side_effect=OSError("disk busy")):
            self.sender.tick(evidence(False, "STOPPED"))
        self.assertTrue(self.sender.final_pending(WORLD_ID))
        self.clock[0] += 20
        self.sender.tick(evidence(False, "STOPPED"))
        self.assertFalse(self.sender.final_pending(WORLD_ID))

    def test_a_final_pack_that_keeps_failing_stops_waiting_and_says_so(self):
        # 0.4.8 sweep: a pack that never works (disk full) said "stopping" for good, and crew PCs waited for ever.
        self.play_then_stop()
        with patch("sharever_connect.world_handoff.export_package", side_effect=OSError("disk full")):
            for _ in range(5):
                self.sender.tick(evidence(False, "STOPPED"))
                self.assertTrue(self.sender.final_pending(WORLD_ID))
                self.clock[0] += 20
            self.clock[0] += 20 * 60
            self.sender.tick(evidence(False, "STOPPED"))
            self.assertFalse(self.sender.final_pending(WORLD_ID))
        self.assertIn("couldn’t send this world’s last save", self.sender.state.error)

    def test_a_world_another_pc_hosts_now_has_nothing_to_wait_for(self):
        self.play_then_stop()
        self.engine._epoch_retired = lambda world_id, epoch: True
        self.assertFalse(self.sender.final_pending(WORLD_ID))


class F1F2HeartbeatTests(unittest.TestCase):
    """F1 after a restart, and F2: finalSave goes only with the save the world stopped with."""

    def jobs(self, minor=12):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.ark_hosting import Phase
        from sharever_connect.command_qt import CommandJobs

        QApplication.instance() or QApplication([])
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "commands-v2.sqlite3"
        hosting = MagicMock()
        hosting.engine.mark_superseded = lambda worlds: None
        hosting.engine.web_deleted = lambda world: False
        hosting.web_progress, hosting.web_notice = None, ""
        hosting.web_worlds = (World(KEY, "TheIsland", "W", "C:/x", studio=True, managed_epoch=2),)
        hosting.engine.run = None
        hosting.evidence = SimpleNamespace(phase=Phase.STOPPED)
        device = MagicMock()
        device.command_identity = "device-1"
        device.site_minor = minor
        device.crew_replicas = True
        jobs = CommandJobs(path, device, hosting, MagicMock(), None)
        self.addCleanup(jobs.close)
        if jobs.worker is None:
            self.skipTest("Windows only")
        jobs.timer.stop()
        jobs.fence_identity = "device-1"
        self.save = {"sha256": "c" * 64, "sizeBytes": 5, "hostEpoch": 2, "savedAt": "2026-12-08T00:05:00Z"}
        jobs.replication.latest = {WORLD_ID: dict(self.save)}
        return jobs

    def test_after_a_restart_a_world_whose_final_save_is_not_packed_says_stopping(self):
        jobs = self.jobs()
        jobs.replication.final_pending = lambda world_id: True
        worlds = jobs.reported_worlds()
        self.assertEqual(worlds[WORLD_ID], {"process": "stopping"})

    def test_the_final_save_is_marked_final(self):
        from sharever_connect.device_protocol import validate
        jobs = self.jobs()
        jobs.replication.final_pending = lambda world_id: False
        jobs.replication.final_ready = lambda world_id, epoch: epoch == 2
        worlds = jobs.reported_worlds()
        self.assertEqual(worlds[WORLD_ID], {"process": "stopped", "latestSave": self.save, "finalSave": True})
        validate("Heartbeat", {"contract": 2, "agentVersion": "0.4.8", "reported": {"worlds": worlds}})

    def test_an_older_save_is_never_marked_final(self):
        jobs = self.jobs()
        jobs.replication.final_pending = lambda world_id: False
        jobs.replication.final_ready = lambda world_id, epoch: False
        self.assertNotIn("finalSave", jobs.reported_worlds()[WORLD_ID])

    def test_a_site_before_2_12_never_gets_the_field(self):
        jobs = self.jobs(minor=11)
        jobs.replication.final_pending = lambda world_id: False
        jobs.replication.final_ready = lambda world_id, epoch: True
        self.assertNotIn("finalSave", jobs.reported_worlds()[WORLD_ID])


@unittest.skipUnless(os.name == "nt", "world folders are checked with Windows rules")
class F2FinalReadyTests(F1StoppedOnlyWithTheFinalSaveTests):
    def test_final_ready_only_for_the_newest_snapshot_at_the_current_epoch(self):
        self.play_then_stop()
        self.assertFalse(self.sender.final_ready(WORLD_ID, 4))     # the package is the save before
        self.sender.tick(evidence(False, "STOPPED"))
        self.assertTrue(self.sender.final_ready(WORLD_ID, 4))
        self.assertFalse(self.sender.final_ready(WORLD_ID, 5))     # another epoch: not this PC's final save


class F6QuitTests(unittest.TestCase):
    """F6: the quit warning only when a crew PC could take the save, in words that match the screen."""

    def quit(self, online, crews=()):
        from sharever_connect import window as window_module
        asked = []
        crew = SimpleNamespace(unsent_last_saves=lambda: [WORLD_ID], crew_online=lambda worlds: online)
        fake = SimpleNamespace(preparation=None, activity=lambda: window_module.HostActivity.IDLE,
                               restore_window=lambda: None, finish_exit=lambda: asked.append("quit"),
                               ctx=SimpleNamespace(crew=crew, social=SimpleNamespace(crews=crews)))
        fake.crew_can_host = lambda worlds: window_module.MainWindow.crew_can_host(fake, worlds)

        class Answer:
            def __init__(self, parent, title, detail, **kw):
                asked.append((title, detail, kw.get("confirm")))

            def exec(self):
                return 1   # the first button

        def stay(parent, title, detail, action, **kw):
            asked.append((title, detail, kw["recommend"][0]))
            return False   # Keep Connect open, Esc or the ×

        with patch.object(window_module, "Dialog", Answer), patch.object(window_module, "confirm", stay):
            window_module.MainWindow.request_exit(fake)
        return asked

    @staticmethod
    def crew(*can_host):
        from sharever_connect.social import Crew, Person
        members = tuple(Person(f"u{index}", f"P{index}", can_host=value) for index, value in enumerate(can_host))
        return (Crew("c1", "Crew", "member", members, ((WORLD_ID, "Crew Island"),)),)

    def test_a_crew_pc_online_asks_to_stay(self):
        asked = self.quit(True)
        self.assertEqual(asked[0][2], "Keep Connect open")
        self.assertNotIn("quit", asked)

    def test_nobody_else_can_host_quits_without_asking(self):
        self.assertEqual(self.quit(False, self.crew(True, False)), ["quit"])
        self.assertEqual(self.quit(None, self.crew(True)), ["quit"])

    def test_crew_offline_says_so_plainly(self):
        asked = self.quit(False, self.crew(True, True))
        self.assertEqual(asked[0][1], "None of your crew’s PCs are online. They get the save the next time both "
                                      "PCs run Connect.")
        self.assertEqual(asked[-1], "quit")

    def test_downloading_server_files_names_the_page_that_is_open(self):
        from sharever_connect import window as window_module
        asked, doing = [], ["Downloading"]
        fake = SimpleNamespace(preparation=SimpleNamespace(busy=True), restore_window=lambda: None,
                               open_view=lambda *a, **k: None,
                               ctx=SimpleNamespace(preparation=SimpleNamespace(doing=lambda: doing[0])))

        class Answer:
            def __init__(self, parent, title, detail, **kw):
                asked.append(detail)

            def exec(self):
                return 1

        with patch.object(window_module, "Dialog", Answer):
            window_module.MainWindow.request_exit(fake)
        self.assertNotIn("sidebar", asked[0])
        self.assertIn("press Cancel next to it", asked[0])
        doing[0] = "Moving"
        with patch.object(window_module, "Dialog", Answer):
            window_module.MainWindow.request_exit(fake)
        self.assertTrue(asked[1].startswith("Let the move finish"), asked[1])
        self.assertIn("downloading", window_module.MainWindow.update_blocked(SimpleNamespace(
            preparation=fake.preparation, ctx=SimpleNamespace(preparation=SimpleNamespace(doing=lambda: "Downloading")))))
        self.assertIn("moving the server files", window_module.MainWindow.update_blocked(fake))

    def test_crew_online_comes_from_the_peers_sharever_app_listed(self):
        crew = CrewHosting.__new__(CrewHosting)
        crew.transport = SimpleNamespace(peers_seen=lambda world: [{"deviceId": "d", "mayHost": False}])
        self.assertIs(crew.crew_online([WORLD_ID]), False)
        crew.transport = SimpleNamespace(peers_seen=lambda world: [{"deviceId": "d", "mayHost": True}])
        self.assertIs(crew.crew_online([WORLD_ID]), True)
        crew.transport = SimpleNamespace(peers_seen=lambda world: None)
        self.assertIsNone(crew.crew_online([WORLD_ID]))


class F10UpdateTests(unittest.TestCase):
    """F10: an update closes Connect, so it waits for a last save still on its way."""

    def blocked(self, pending, online):
        from sharever_connect import window as window_module
        crew = SimpleNamespace(unsent_last_saves=lambda: [WORLD_ID], crew_online=lambda worlds: online,
                               sender=SimpleNamespace(final_pending=lambda world: pending))
        fake = SimpleNamespace(preparation=None, hosting=None, activity=lambda: window_module.HostActivity.IDLE,
                               ctx=SimpleNamespace(transfers=None, crew=crew))
        return window_module.MainWindow.update_blocked(fake)

    def test_a_final_save_being_packed_blocks_the_update(self):
        self.assertIn("packed your world’s last save", self.blocked(True, None))

    def test_a_last_save_on_its_way_to_an_online_crew_blocks_the_update(self):
        self.assertIn("crew has your world’s last save", self.blocked(False, True))

    def test_nobody_online_to_take_it_never_blocks_updates_for_ever(self):
        self.assertEqual(self.blocked(False, False), "")


class F3StrictHostsTests(unittest.TestCase):
    """F3 on Connect's side: netd learns that a 2.12 site names mayHost on every peer."""

    def test_the_session_says_strict_hosts_for_a_2_12_site(self):
        from sharever_network.supervisor import NetworkSupervisor
        sent = []
        client = SimpleNamespace(put_session=lambda session: sent.append(session) or {"sessions": []})
        for strict in (True, False):
            sup = NetworkSupervisor.__new__(NetworkSupervisor)
            import threading
            sup._lock, sup._tickets, sup._peers_seen = threading.RLock(), {}, {}
            sup.strict_hosts = lambda strict=strict: strict
            sup._set = lambda *a, **k: None
            sup._last_status = None
            NetworkSupervisor._push(sup, client, {"worldId": WORLD_ID, "role": "host", "ports": [7777]},
                                    [{"deviceId": "d", "publicKey": "k", "mayHost": True}])
        self.assertIs(sent[0].get("strictHosts"), True)
        self.assertNotIn("strictHosts", sent[1])

    def test_connect_turns_it_on_from_contract_2_12(self):
        from sharever_connect import __main__ as main
        self.assertEqual(main.STRICT_HOSTS_MINOR, 12)



# Design, UX and wording -----------------------------------------------------------------------

class DesignTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        from sharever_connect.components import apply_theme
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_d1_a_failed_mod_download_names_the_mod(self):
        from sharever_connect.views.start_steps import named_reason
        ctx = SimpleNamespace(client_mods=SimpleNamespace(title=lambda number: "Structures Plus (S+)"
                                                          if number == "731604991" else ""))
        text = ("Steam couldn’t download mod 731604991. Check that it’s still public on the Steam Workshop, "
                "then try again.")
        self.assertEqual(named_reason(ctx, text), "Steam couldn’t download Structures Plus (S+). Check that it’s "
                                                  "still public on the Steam Workshop, then try again.")
        self.assertIn("mod 123456789", named_reason(ctx, "Steam couldn’t download mod 123456789."))  # name unknown

    def test_d2_d3_a_failed_card_drops_the_usual_time_and_says_the_save_is_safe(self):
        from sharever_connect.views.start_steps import StartSteps
        steps = StartSteps()
        self.addCleanup(steps.widget.deleteLater)
        steps.fail("Starting Crew Island didn’t finish", 1, "Steam couldn’t download a mod.", lambda: None,
                   lambda: None, safe=True)
        self.assertTrue(steps.expect.isHidden())
        self.assertFalse(steps.safe.isHidden())
        steps._unfail()
        self.assertFalse(steps.expect.isHidden())

    def test_d4_error_states_share_one_button_order(self):
        from sharever_connect.handover_log import HandoverLog
        from sharever_connect.views.handover_panel import HandoverDialog
        from sharever_connect.views.start_steps import StartSteps
        steps = StartSteps()
        self.addCleanup(steps.widget.deleteLater)
        self.assertEqual([steps.retry.property("kind"), steps.more.property("kind")], ["primary", "secondary"])
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        crew = SimpleNamespace(log=HandoverLog(root / "log.json"), sender=None, starting=None,
                               hosts=lambda world_id: False, status=lambda world_id: "")
        dialog = HandoverDialog(None, SimpleNamespace(crew=crew, toast=lambda *a: None), WORLD_ID, "Crew Island",
                                web=SimpleNamespace(worlds=[]))
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.retry.property("kind"), "primary")
        self.assertEqual(dialog.confirm_button.property("kind"), "secondary")   # Close is never the red button

    def test_d5_plain_step_words(self):
        from sharever_connect.views.ready_host import STEPS
        from sharever_connect.views.start_steps import NOW
        self.assertEqual(NOW, "In progress")
        self.assertNotIn("In place", [name for name, _ in STEPS])

    def test_d6_no_fingerprint_jargon_and_times_read_as_times(self):
        import time as _time
        from sharever_connect.handover_log import STEP_WORDS
        from sharever_connect.views.handover_panel import HOW_IT_WORKS, PANEL_WORDS, clock_text
        from sharever_connect.views.ready_host import STEPS
        for text in (STEP_WORDS["verified"], PANEL_WORDS["verified"], HOW_IT_WORKS, *(tip for _, tip in STEPS)):
            self.assertNotIn("SHA", text)
        self.assertEqual(PANEL_WORDS["verified"], "Checked: identical to the original")
        now = _time.time()
        self.assertEqual(clock_text(now, now), "Today " + _time.strftime("%H:%M", _time.localtime(now)))

    def test_d7_the_password_dialog_matches_private_worlds_and_shows_the_limit(self):
        from sharever_connect.views.worlds import ACCESS_CREW_TEXT, ACCESS_TEXT, AccessDialog
        from sharever_connect.world_access import Access
        for text in (ACCESS_TEXT, ACCESS_CREW_TEXT):
            self.assertTrue(text.startswith("Only people you invite can reach this world. A password is an "
                                            "extra lock"))
            self.assertNotIn("server list", text)
        dialog = AccessDialog(None, SimpleNamespace(title="Crew Island", studio=True), Access(), web_limit=10)
        self.addCleanup(dialog.deleteLater)
        from PySide6.QtWidgets import QLabel
        words = [item.text() for item in dialog.findChildren(QLabel)]
        self.assertIn("10 players", words)
        self.assertFalse(any("Game Studio" in text for text in words))

    def test_d9_settings_rows_are_as_tall_as_their_words_and_the_last_group_has_a_real_name(self):
        from PySide6.QtWidgets import QWidget

        from sharever_connect.components import Collapsible, SettingRow, Toggle, fold
        host = QWidget()
        self.addCleanup(host.deleteLater)
        from PySide6.QtWidgets import QVBoxLayout
        layout = QVBoxLayout(host)
        rows = [SettingRow("Keep running when the window is closed", "On by default. When on, closing the window "
                           "keeps Connect in the notification area, so your worlds keep running.", Toggle("a")),
                SettingRow("Notifications", "On by default. When on, Windows tells you when a world is ready, saved "
                           "or has a problem.", Toggle("b")),
                SettingRow("Show holiday messages", "On by default.", Toggle("c"))]
        layout.addWidget(fold("General", rows, expanded=True))
        layout.addStretch(1)
        host.resize(1600, 900)
        host.show()
        for _ in range(5):
            self.app.processEvents()
        heights = {row.height() for row in rows}
        self.assertEqual(len(heights), 1, f"one-line rows differ in height: {heights}")
        import sharever_connect.views.settings as settings
        source = Path(settings.__file__).read_text(encoding="utf-8")
        self.assertNotIn('fold("More"', source)
        self.assertIsNotNone(Collapsible)

    def test_d11_wide_windows_keep_a_readable_column_and_cards_never_stretch(self):
        # Round 2: a page's content is one column of at most 1180 px, centred in a wide window. 20 Dec (the owner:
        # maximized, the app looked narrow): past 1500 px the reading column grows by three quarters of each
        # pixel, and never past READING_MAX, so cards still never stretch across a 4K window.
        from sharever_connect.pages import CONTENT_COLUMN, PAGE_SIDE, READING_MAX, page
        self.assertEqual(CONTENT_COLUMN, 1180)
        self.assertEqual(READING_MAX, 1640)
        widget, layout = page()
        self.addCleanup(widget.deleteLater)
        widget.resize(2400, 900)
        widget.show()
        self.app.processEvents()
        margins = layout.contentsMargins()
        self.assertEqual((margins.left(), margins.right()), (380, 380))   # a 1640 px column, centred
        widget.resize(1180 + 2 * PAGE_SIDE, 900)
        self.app.processEvents()
        self.assertEqual(layout.contentsMargins().left(), PAGE_SIDE)
        widget.resize(900, 900)
        self.app.processEvents()
        self.assertEqual(layout.contentsMargins().left(), PAGE_SIDE)
        widget.resize(3840, 900)
        self.app.processEvents()
        self.assertEqual(layout.contentsMargins().left(), (3840 - READING_MAX) // 2)
        import sharever_connect.views.home as home
        self.assertIn("layout.addStretch(1)", Path(home.__file__).read_text(encoding="utf-8"))

    def test_buttons_have_no_focus_ring(self):
        from sharever_connect import components
        self.assertNotIn("QPushButton:focus", Path(components.__file__).read_text(encoding="utf-8"))

    def test_the_quit_dialog_never_points_at_a_hidden_menu_item(self):
        from sharever_connect import window
        self.assertNotIn("(in the sidebar)", Path(window.__file__).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
