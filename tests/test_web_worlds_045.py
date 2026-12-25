"""0.4.5: one PC hosts a world at a time, and the latest save can be fetched before Start."""

import unittest
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from sharever_connect.views.web_worlds import WebWorlds, elsewhere_text, newest_save, status_text

SHA = "a" * 64


class StatusTests(unittest.TestCase):
    def test_says_which_pc_starts_runs_or_stops_it(self):
        self.assertEqual(status_text({"status": "starting", "hostName": "Test1"}), "Starting on Test1’s PC")
        self.assertEqual(status_text({"status": "preparing", "hostIsThisDevice": True}), "Starting on this PC")
        self.assertEqual(status_text({"status": "stopping", "hostName": "Test1"}), "Stopping on Test1’s PC")
        self.assertEqual(status_text({"status": "stopped"}), "Stopped")
        self.assertIn("Test1 is starting it", elsewhere_text({"status": "starting", "hostName": "Test1"}))
        self.assertIn("running on Test1’s PC", elsewhere_text({"status": "running", "hostName": "Test1"}))
        self.assertEqual(elsewhere_text({"status": "starting", "hostIsThisDevice": True}), "")
        self.assertEqual(elsewhere_text({"status": "stopped", "hostName": "Test1"}), "")

    def test_the_latest_save_is_the_newest_one_a_host_made(self):
        self.assertIsNone(newest_save({"snapshots": []}))
        self.assertIsNone(newest_save(None))
        reply = {"snapshots": [
            {"snapshotId": "1", "role": "source", "sha256": "b" * 64, "sizeBytes": 10, "hostEpoch": 3, "createdAt": "x1"},
            {"snapshotId": "2", "role": "crew_replica", "sha256": "c" * 64, "sizeBytes": 10, "hostEpoch": 9,
             "createdAt": "x9"},
            {"snapshotId": "3", "role": "source", "sha256": SHA, "sizeBytes": 20, "hostEpoch": 4, "createdAt": "x2"},
            {"snapshotId": "4", "role": "source", "createdAt": "x3"}]}
        self.assertEqual(newest_save(reply), {"sha256": SHA, "sizeBytes": 20, "hostEpoch": 4, "savedAt": "x2",
                                               "snapshotId": "3"})


class ButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_every_other_pc_sees_starting_while_one_starts_it(self):
        from PySide6.QtWidgets import QWidget
        host = QWidget()
        self.addCleanup(host.deleteLater)
        web = WebWorlds(SimpleNamespace(social=None, hosting=None, preparation=None, crew=None), host)
        action = web.play_button({"worldId": "w", "name": "Test123", "status": "starting", "hostName": "Test1",
                                  "hostDeviceId": "d"})
        self.assertEqual(action.text(), "Starting…")
        self.assertFalse(action.isEnabled())
        self.assertIn("Test1 is starting it", action.toolTip())
        self.assertIsNone(web.play_button({"worldId": "w", "status": "starting", "hostIsThisDevice": True}))

    def test_get_latest_save_lists_the_saves_then_fetches_the_newest(self):
        from PySide6.QtWidgets import QWidget
        host = QWidget()
        self.addCleanup(host.deleteLater)
        fetched, toasts = [], []

        class Social:
            def call(self, path, body, callback, action):
                fetched.append((path, body))
                callback({"snapshots": [{"snapshotId": "1", "role": "source", "sha256": SHA, "sizeBytes": 5,
                                         "hostEpoch": 2, "createdAt": "x"}]}, None, None)
                return True

        class Crew:
            available = can_pull = True
            starting = None

            def fetch_latest(self, world_id, latest, done):
                fetched.append(("fetch", world_id, latest["sha256"]))
                done(None, "fetched")
                return True

        ctx = SimpleNamespace(social=Social(), crew=Crew(), hosting=None, preparation=None,
                              toast=lambda *args: toasts.append(args))
        web = WebWorlds(ctx, host)
        world = {"worldId": "w", "name": "Test123", "status": "stopped", "crewName": "Crew", "hostDeviceId": "d",
                 "role": "player"}
        self.assertTrue(web.can_get_latest(world))
        self.assertTrue(web.get_latest(world))
        self.assertEqual(fetched, [("worlds/snapshots", {"worldId": "w"}), ("fetch", "w", SHA)])
        self.assertEqual(toasts[-1][0], "Got the latest save of Test123")
        self.assertEqual(web.starting, set())
        self.assertFalse(web.can_get_latest({**world, "status": "running"}))


    def test_crew_copies_come_in_the_background_one_world_after_the_other(self):
        from PySide6.QtWidgets import QWidget
        host = QWidget()
        self.addCleanup(host.deleteLater)
        calls = []
        saves = {"w1": "b" * 64, "w2": "c" * 64}
        from datetime import datetime, timezone
        just_now = datetime.now(timezone.utc).isoformat()

        class Social:
            available = parity = True

            def call(self, path, body, callback, action):
                calls.append((path, body["worldId"]))
                callback({"snapshots": [{"snapshotId": "1", "role": "source", "sha256": saves[body["worldId"]],
                                         "sizeBytes": 5, "hostEpoch": 2, "createdAt": just_now}]}, None, None)
                return True

        class Crew:
            available = can_pull = True
            starting = None

            def has_save(self, world_id, sha256):
                return world_id == "w2"           # w2's newest save is here already

            def fetch_latest(self, world_id, latest, done, **how):
                self.how = how
                calls.append(("fetch", world_id))
                done(None, "fetched")
                return True

        ctx = SimpleNamespace(social=Social(), crew=Crew(), hosting=None, preparation=None)
        web = WebWorlds(ctx, host)
        # Each crew world whose newest save isn't here is looked for in the background (0.4.9, K2): nothing
        # is requested, so only a save a PC sends to this one arrives.
        crew_world = {"status": "running", "crewName": "Crew", "hostDeviceId": "d", "role": "player",
                      "hostOnline": True}
        web.worlds = [{**crew_world, "worldId": "w1"}, {**crew_world, "worldId": "w2"},
                      {**crew_world, "worldId": "w3", "hostIsThisDevice": True},    # this PC hosts it
                      {"worldId": "w4", "status": "stopped", "hostDeviceId": "d", "role": "player"}]  # no crew
        finished = []
        self.assertTrue(web.sync_copies(done=lambda: finished.append(1)))
        self.assertEqual(calls, [("worlds/snapshots", "w1"), ("fetch", "w1"), ("worlds/snapshots", "w2")])
        self.assertEqual(ctx.crew.how, {"request": False, "quiet": True})   # never asks, never alarms
        self.assertEqual(finished, [1])


if __name__ == "__main__":
    unittest.main()


class OneClickTests(unittest.TestCase):
    """Start on a stopped crew world: the newest save first, then the host claim; no dead ends."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from PySide6.QtWidgets import QWidget
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.calls, self.toasts, self.opened = [], [], []
        test = self

        class Social:
            available = parity = True
            session = SimpleNamespace(host_opt_out=None, appear_offline=None)

            def call(self, path, body, callback, action):
                test.calls.append(path)
                if path == "worlds/snapshots":
                    callback({"snapshots": [{"snapshotId": "1", "role": "source", "sha256": SHA, "sizeBytes": 5,
                                             "hostEpoch": 2, "createdAt": "x"},
                                            {"snapshotId": "2", "role": "crew_replica", "sha256": "e" * 64,
                                             "sizeBytes": 5, "hostEpoch": 2, "createdAt": "x"}]}, None, None)
                else:
                    callback({"worlds": []}, None, None)
                return True

        self.crew = SimpleNamespace(available=True, can_pull=True, starting=None, remembered=[],
                                    copy_for=lambda world_id: None)
        self.crew.remember = lambda world_id, latest, host, saved=None, online=None: self.crew.remembered.append((world_id, latest, host))
        hosting = SimpleNamespace(busy=False, active=lambda: False, evidence=None)
        prep = SimpleNamespace(busy=False, ready=True)
        self.ctx = SimpleNamespace(social=Social(), crew=self.crew, hosting=hosting, preparation=prep,
                                   toast=lambda *args: self.toasts.append(args),
                                   open_view=lambda page: self.opened.append(page))
        self.web = WebWorlds(self.ctx, self.host)
        self.world = {"worldId": "w", "name": "Test123", "status": "stopped", "crewName": "Crew",
                      "hostDeviceId": "laptop", "hostName": "Laptop", "role": "member"}

    def test_start_names_the_newest_save_so_it_comes_over_before_the_claim(self):
        got = []

        def start_here(world_id, callback, continue_from_last=False, need_copy=True, latest=None):
            got.append(latest)
            callback(3, None, None)
            return True

        self.crew.start_here = start_here
        self.web.start(self.world)
        self.assertEqual(self.calls[0], "worlds/snapshots")
        self.assertEqual(got, [{"sha256": SHA, "sizeBytes": 5, "hostEpoch": 2, "savedAt": "x",
                                "snapshotId": got[0].get("snapshotId")}])
        self.assertEqual(self.crew.remembered[0][2], "Laptop")
        self.assertEqual(self.toasts[0][0], "Starting Test123 on this PC")

    def test_nothing_is_said_over_the_worlds_own_page_which_shows_each_step(self):
        from sharever_connect.views.common import HOSTING
        self.ctx.window = SimpleNamespace(stack=SimpleNamespace(currentIndex=lambda: HOSTING))
        self.crew.start_here = lambda world_id, callback, **kwargs: callback(3, None, None) or True
        self.web.start(self.world)
        self.assertEqual(self.toasts, [])

    def test_missing_server_files_offer_the_way_to_get_them(self):
        def start_here(world_id, callback, **kwargs):
            callback(None, "Get this PC ready to host first.", "not_ready")
            return False

        self.crew.start_here = start_here
        self.web.start(self.world)
        title, body, tone, action = self.toasts[-1]
        self.assertIn("36 GB", body)
        self.assertEqual(action[0], "Get this PC ready")
        action[1]()
        self.assertEqual(len(self.opened), 1)

    def test_an_interrupted_copy_offers_try_again(self):
        answers = [(None, "The copy from Laptop’s PC stopped at 40%.", "interrupted"), (3, None, None)]

        def start_here(world_id, callback, **kwargs):
            callback(*answers.pop(0))
            return True

        self.crew.start_here = start_here
        self.toasts.clear()
        self.web.start(self.world)
        # 0.4.8: the start card says where it stopped, with its own Try again; no toast besides it.
        self.assertEqual(self.web.start_failure["code"], "interrupted")
        self.assertIn("stopped at 40%", self.web.start_failure["reason"])
        self.assertEqual(self.toasts, [])
        self.web.start(self.world)                    # the card's Try again
        self.assertEqual(self.toasts[-1][0], "Starting Test123 on this PC")

    def test_the_old_host_stops_offering_once_a_crew_pc_has_its_last_save(self):
        from sharever_connect.replication import Seed
        events = []
        seeds = {"w": Seed("w", None, "e" * 64, 5), "v": Seed("v", None, "f" * 64, 5)}
        sender = SimpleNamespace(seeds=seeds, latest={"w": {"hostEpoch": 2}, "v": {"hostEpoch": 1}},
                                 confirmed=lambda world_id, sha: events.append(("confirmed", world_id)),
                                 drop=lambda world_id: events.append(("drop", world_id)))
        self.crew.sender = sender
        self.assertTrue(self.web.check_seeds())
        # "w": its crew copy is listed. "v": a newer save from another host (epoch 2 > 1) ends it.
        self.assertEqual(events, [("confirmed", "w"), ("drop", "v")])
