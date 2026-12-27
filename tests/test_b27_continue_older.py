"""Going on from an older save a crew PC sent here: nothing on this PC changes before sharever.app's yes, and the world
never starts without that save afterwards, whatever happens in between. Real packages, engine, journal and sender in temp
folders; sharever.app and ARK are fakes (tests.test_older_save)."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sharever_connect import ark_hosting, save_guard, world_saves
from sharever_connect.ark_hosting import SAVE_NOT_BROUGHT, SAVES_TO_BRING, ArkHosting
from sharever_connect.ark_studio_config import Scope
from sharever_connect.ark_worlds import World
from sharever_connect.command_execution import Execution
from sharever_connect.command_journal import CommandJournal
from sharever_connect.crew_hosting import COPY_NOT_PLACED, CrewHosting
from sharever_connect.preparation_io import PrepareError
from sharever_connect.replication import ReplicaSender, ReplicaStore
from sharever_connect.save_reports import SaveReports
from sharever_connect.server_preparation import RECEIPT
from sharever_connect.social import SocialError
from sharever_connect.social_qt import SocialModel
from sharever_connect.world_handoff import StaleHandoff
from tests import test_crew_checkpoints as cp
from tests import test_older_save as older   # as a module: its own tests don't run twice
from tests.test_crew_hosting import run_now
from tests.test_damaged_save import evidence
from tests.test_handover import KEY, WORLD_ID, write_saves

ME = older.ME


class Case(older.Case):
    def setUp(self):
        super().setUp()
        self.answers = []
        (self.install / RECEIPT).parent.mkdir(parents=True, exist_ok=True)
        (self.install / RECEIPT).write_text("{}", encoding="utf-8")   # the server files are ready
        self.journal = CommandJournal(self.root / "state" / "commands.sqlite")
        self.addCleanup(self.journal.close)

    def hosted_before(self):
        """This PC hosted the world once itself (epoch 3), and the crew moved on to epoch 5, whose save is lost."""
        world = World(KEY, "TheIsland", "Crew Island", str(self.install), has_verified_save=True, studio=True,
                      managed_epoch=3, session_name="Crew Island")
        write_saves(world, b"mine-old")
        self.engine.worlds[KEY] = world
        self.engine._write(run=None)
        self.moved_on()

    def moved_on(self):
        self.journal.supersede("this-pc", [{"worldId": WORLD_ID, "hostEpoch": 5}])
        self.engine.mark_superseded(self.journal.superseded())

    def go_on(self, crew=None):
        return (crew or self.crew).start_here(WORLD_ID, lambda *answer: self.answers.append(answer),
                                              continue_from_last=True, need_copy=False)

    def state(self):
        """What a refusal has to leave alone: this PC's files and records, and its journal."""
        files = {name: value for name, value in cp.tree(self.root).items() if "commands.sqlite" not in name}
        return files, dict(self.engine.worlds), self.journal.superseded(), self.journal.highest_epoch("this-pc", WORLD_ID)

    def restart(self):
        """Connect starts again over the same folders."""
        self.engine = ArkHosting(self.root / "state" / "ark-local-worlds.json", lambda evidence: None)
        self.engine.restore()
        self.engine.mark_superseded(self.journal.superseded())
        self.crew = CrewHosting(self.engine, self.store, lambda: self.install, run_now, self.social)

    def command(self, kind, epoch, engine=None, root=None):
        """The command sharever.app sends after its yes, as far as the save matters. What start_studio found on disk."""
        engine, root, seen = engine or self.engine, root or self.install, []
        execution = Execution(engine, root)
        execution.studio = execution._report = MagicMock()

        def start(_root, scope, *_args, **_more):
            world = engine.worlds.get(KEY)
            seen.append(None if world is None else (world.directory / "TheIsland.ark").read_bytes()[:8])
            self.launch(engine, scope, root)
            raise PrepareError("started")

        claim = SimpleNamespace(kind=kind, scope=Scope(world_id=WORLD_ID, epoch=epoch, revision=1),
                                world_name="Crew Island", payload={})
        payload = SimpleNamespace(map_id="TheIsland", active_mods=(),
                                  preparation=SimpleNamespace(map_id="TheIsland"))
        with patch("sharever_connect.command_execution.check_install"), \
                patch("sharever_connect.command_execution._ids", return_value=()), \
                patch("sharever_connect.command_execution.low_memory_note", return_value=""), \
                patch("sharever_connect.command_execution.travel.update_wanted", return_value=False), \
                patch.object(engine, "start_studio", start):
            try:
                execution._perform(claim, payload, SimpleNamespace(progress=lambda text: None, is_set=lambda: False),
                                   allow_install=False)
            except PrepareError as error:
                if str(error) != "started":
                    raise
        return seen[0] if seen else None

    def launch(self, engine, scope, root):
        """The real ArkHosting.start_studio up to ARK itself."""
        def launched(world, _executable, **_more):
            engine.worlds[KEY] = replace(world, has_verified_save=True)
            engine._write(run=None)

        request = SimpleNamespace(preparation=SimpleNamespace(map_id="TheIsland", scope=scope))
        with patch.object(ark_hosting.Start, "parse", return_value=request), \
                patch.object(ark_hosting, "windows_supported", return_value=True), \
                patch.object(ark_hosting, "check_install"), patch.object(ark_hosting, "StudioEngine"), \
                patch.object(ark_hosting.WorldConfigs, "activate"), \
                patch.object(ark_hosting, "build_note", return_value=""), \
                patch.object(ark_hosting, "uses_executable", return_value=False), \
                patch.object(engine, "_launch", launched), patch.object(engine, "observe"):
            type(engine).start_studio(engine, root, scope, {}, "Crew Island")


class Refused(Case):
    def test_a_refusal_leaves_files_records_and_journal_as_they_were(self):
        for prepare in (lambda: None, self.moved_on, self.hosted_before):
            prepare()
            for change in ({"lock": "busy"}, {"lock": "active"}, {"lock": "fenced"}, {"lock": None, "viewers": {ME}},
                           {"viewers": set(), "owner": older.HOST}):
                with self.subTest(prepare=prepare, change=change):
                    self.world.update(change)
                    self.site.claims.clear()
                    before = self.state()
                    self.go_on()
                    self.assertIn(self.social.claims[-1][1], (403, 409))
                    self.assertIsNone(self.answers[-1][0])
                    self.assertEqual(self.state(), before)
            self.world.update(owner=ME)

    def test_nothing_is_in_place_while_sharever_app_is_asked(self):
        self.hosted_before()
        real, seen = self.site.claim, []

        def claim(*args, **more):
            seen.append(self.on_disk())
            return real(*args, **more)

        self.site.claim = claim
        self.go_on()
        self.assertEqual((seen, self.on_disk(), self.answers), ([b"mine-old"], b"old-save", [(6, None, None)]))


class Accepted(Case):
    def test_the_copy_of_a_retired_epoch_goes_in_and_the_files_here_are_kept(self):
        self.hosted_before()
        self.go_on()
        self.assertEqual(self.answers, [(6, None, None)])
        self.assertEqual(self.on_disk(), b"old-save")
        world = self.engine.worlds[KEY]
        self.assertIsNone(world.managed_epoch)
        self.assertEqual([item.reason for item in world_saves.snapshots(world)], ["pre-import", "handoff"])
        kept = world_saves.snapshots(world)[0]
        self.assertEqual((kept.path / "TheIsland.ark").read_bytes()[:8], b"mine-old")
        self.assertFalse((self.root / "state" / SAVES_TO_BRING).exists())

    def played(self, crew, engine, name, epoch, content, out):
        """Start at ``epoch``, play, Save and stop: the save is packed and reported. (its package's row, the sender)"""
        self.assertIsNotNone(self.command("world.start", epoch, engine, crew.install()))
        world = engine.worlds[KEY]
        self.assertEqual(world.managed_epoch, epoch)
        (world.directory / "TheIsland.ark").write_bytes(content * 1000)
        world_saves.take(world, "pre-stop")
        sender = ReplicaSender(engine, None, self.root / out, run_now)
        crew.sender, device = sender, cp.SiteDevice(self.site, name)
        crew.reports = sender.reports = SaveReports(device)
        for _ in range(4):
            sender.tick(evidence(False, "STOPPED"))
        latest = sender.latest[WORLD_ID]
        self.assertEqual((latest["hostEpoch"], sender.packed[WORLD_ID][0]), (epoch, epoch))
        self.assertEqual(self.site.report(name, {
            "contract": 2, "worldId": WORLD_ID, "hostEpoch": epoch, "role": "source", "savedAt": latest["savedAt"],
            "sha256": latest["sha256"], "sizeBytes": latest["sizeBytes"], "seq": sender.packed[WORLD_ID][1]})[0], 200)
        self.site.have[latest["sha256"]] = {name}
        return latest, sender

    def test_the_next_starts_here_and_on_another_pc_go_on_from_what_was_played_since(self):
        self.hosted_before()
        self.go_on()
        latest, sender = self.played(self.crew, self.engine, ME, 6, b"played-6", "out")
        crew = SimpleNamespace(engine=self.engine, sender=sender, store=self.store, install=lambda: self.install)
        self.assertNotIn(save_guard.newest(crew, WORLD_ID).state, save_guard.SAFE, "the newest save, and only here")
        # Once more here, the usual way.
        self.crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1], (7, None, None))
        latest, sender = self.played(self.crew, self.engine, ME, 7, b"played-7", "out")
        # And on another PC that got it.
        there = self.root / "there"
        (there / "server").mkdir(parents=True)
        (self.root / "state2").mkdir()
        engine = ArkHosting(self.root / "state2" / "ark-local-worlds.json", lambda evidence: None)
        store = ReplicaStore(self.root / "replicas2")
        copy = self.root / "sent.zip"
        copy.write_bytes(sender.package_for(WORLD_ID, latest["sha256"]).read_bytes())
        store.accept(WORLD_ID, copy, latest["sha256"], latest["sizeBytes"])
        self.world["members"].add(older.HOST)
        other = CrewHosting(engine, store, lambda: there, run_now, cp.SiteSocial(self.site, older.HOST))
        other.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1], (8, None, None))
        self.assertEqual(self.command("world.start", 8, engine, there), b"played-7")

    def test_a_second_start_press_is_one_start(self):
        self.hosted_before()
        waiting = []
        self.crew.submit = lambda work, done: waiting.append((work, done)) or True
        self.assertTrue(self.go_on())
        self.assertFalse(self.go_on(), "one is under way")
        run_now(*waiting.pop())         # read and checked, then sharever.app's yes
        self.assertEqual(len(waiting), 1, "bringing it in")
        self.assertFalse(self.go_on(), "and still is")
        run_now(*waiting.pop())
        self.assertEqual((len(self.social.claims), self.answers, self.on_disk()), (1, [(6, None, None)], b"old-save"))
        self.crew.submit = run_now
        self.go_on()                    # pressed again before it ran: the same save, and nothing twice
        self.assertEqual((self.answers[-1], self.on_disk()), ((7, None, None), b"old-save"))
        self.assertEqual(self.command("world.start", 7), b"old-save")


class InBetween(Case):
    """sharever.app said yes, and the save isn't in yet."""

    def closed_after_the_yes(self):
        steps = []
        self.crew.submit = lambda work, done: steps.append((work, done)) or True
        self.go_on()
        run_now(*steps.pop())           # the yes; Connect closes before the next step ran
        self.assertEqual((len(steps), self.social.claims[-1][1]), (1, 200))
        self.restart()

    def test_connect_closes_then_the_start_brings_it_in_first(self):
        for name in ("moved_on", "hosted_before"):
            for kind in ("world.prepare", "world.start"):
                with self.subTest(name, kind=kind):
                    self.setUp()
                    getattr(self, name)()
                    self.closed_after_the_yes()
                    self.command(kind, 6)
                    self.assertEqual(self.on_disk(), b"old-save")
                    self.assertFalse((self.root / "state" / SAVES_TO_BRING).exists())
                    if kind == "world.prepare":
                        self.assertEqual(self.command("world.start", 6), b"old-save")
                    self.assertEqual(self.engine.worlds[KEY].managed_epoch, 6)

    def test_connect_closes_then_start_is_pressed_again(self):
        self.hosted_before()
        self.closed_after_the_yes()
        self.assertEqual(self.on_disk(), b"mine-old")
        self.go_on()
        self.assertEqual((self.answers[-1], self.on_disk()), ((7, None, None), b"old-save"))
        self.assertIsNone(self.engine.expected_save(WORLD_ID))

    def test_a_refused_second_try_keeps_what_the_first_yes_was_for(self):
        self.closed_after_the_yes()
        self.world["lock"] = "busy"
        self.go_on()
        self.assertEqual(self.command("world.start", 6), b"old-save")

    def test_without_the_package_it_never_starts(self):
        self.closed_after_the_yes()
        self.store.newest(WORLD_ID)["path"].unlink()
        with self.assertRaises(PrepareError) as raised:
            self.command("world.start", 6)
        self.assertEqual(str(raised.exception), SAVE_NOT_BROUGHT)
        self.assertEqual(self.engine.worlds, {})

    def test_an_answer_that_never_came_may_have_been_a_yes(self):
        real = self.social.claim_host

        def lost(world_id, continue_from_last, callback, **extra):
            return real(world_id, continue_from_last,
                        lambda *_: callback(None, "Sharever didn’t answer.", "network", None), **extra)

        with patch.object(self.social, "claim_host", lost):
            self.go_on()
        self.assertEqual((self.answers[-1][2], self.engine.worlds), ("network", {}))
        self.assertEqual(self.command("world.start", 6), b"old-save")

    def test_a_busy_or_full_pc_brings_it_in_with_the_start(self):
        self.hosted_before()
        with patch.object(self.engine, "import_handover", side_effect=OSError(28, "No space left on device")):
            self.go_on()
        self.assertEqual(self.answers, [(None, COPY_NOT_PLACED + " Check free space and try again.", "copy")])
        self.assertEqual(self.on_disk(), b"mine-old")
        self.assertEqual(self.command("world.start", 6), b"old-save")

    def test_a_usual_start_since_then_ends_an_earlier_choice(self):
        self.closed_after_the_yes()
        self.accept(self.new)
        latest = {"sha256": self.new.sha256, "sizeBytes": self.new.size}
        with patch.object(self.engine, "import_handover", side_effect=StaleHandoff("newer here")):
            self.crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=latest)
        self.assertEqual(self.answers[-1], (7, None, None))
        self.assertIsNone(self.engine.expected_save(WORLD_ID))

    def test_a_later_start_of_the_same_turn_never_puts_the_older_one_back(self):
        self.hosted_before()
        self.go_on()
        self.command("world.start", 6)
        (self.engine.worlds[KEY].directory / "TheIsland.ark").write_bytes(b"played-6" * 1000)
        self.engine.expect_save(WORLD_ID, {"path": str(self.old.path), "sha256": self.old.sha256, "size": self.old.size,
                                           "hostEpoch": 4})   # a note that couldn't be taken back in time
        self.assertEqual(self.command("world.start", 6), b"played-6")
        self.assertIsNone(self.engine.expected_save(WORLD_ID))


class OnlyThatStart(Case):
    """The chosen save is for the one start the player chose it for, never for another one, however long its note stays."""

    def own_newer(self):
        """This PC's own newer save of the world, ready for its next start here (ArkHosting._adopt)."""
        world = World(KEY, "TheIsland", "Crew Island", str(self.install), has_verified_save=True, studio=True,
                      session_name="Crew Island")
        write_saves(world, b"mine-new")
        self.engine.worlds[KEY] = world
        self.engine._write(run=None)

    def no_answer(self, *, arrived=False):
        """Continue from this save; the claim (or with ``arrived`` only its answer) is lost on the way."""
        real = self.social.claim_host

        def claim(world_id, continue_from_last, callback, **extra):
            if arrived:
                real(world_id, continue_from_last, lambda *_: None, **extra)
            callback(None, "Sharever didn’t answer.", "network", None)
            return True

        with patch.object(self.social, "claim_host", claim):
            self.go_on()
        self.assertEqual(self.answers[-1][2], "network")
        self.assertIsNotNone(self.engine.expected_save(WORLD_ID))

    def model(self, error=None):
        """The app's own way to sharever.app, answering at once."""
        client = MagicMock()
        client.request_world.side_effect = client.claim_host.side_effect = error
        model = SocialModel(client, SimpleNamespace(heartbeat_then=None))
        self.addCleanup(model.deleteLater)
        self.addCleanup(model.worker.shutdown)
        model.start_asked = self.social.start_asked

        def submit(work, done):
            try:
                result = work()
            except SocialError as failure:
                done(None, failure)
            else:
                done(result, None)
            return True

        for name, value in (("_submit", submit), ("_fetch_work", lambda error: None)):
            patcher = patch.object(model, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(SocialModel, "available", True)
        patcher.start()
        self.addCleanup(patcher.stop)
        return model

    WAYS = {"Worlds": lambda model, done: model.request_world(WORLD_ID, "start", done),
            "its card": lambda model, done: model.request_world_code(WORLD_ID, "start", done),
            "without the crew": lambda model, done: model.claim_host(WORLD_ID, False, done)}

    def refused(self, epoch):
        with self.assertRaises(PrepareError) as raised:
            self.command("world.start", epoch)
        self.assertEqual(str(raised.exception), SAVE_NOT_BROUGHT)

    def test_another_start_pressed_since_never_brings_it_in(self):
        for name, press in self.WAYS.items():
            with self.subTest(name):
                self.setUp()
                self.own_newer()
                self.no_answer()
                press(self.model(), MagicMock())
                self.assertEqual(self.command("world.start", 7), b"mine-new")
                self.assertIsNone(self.engine.expected_save(WORLD_ID))

    def test_another_start_that_sharever_app_refused_changes_nothing(self):
        for name, press in self.WAYS.items():
            with self.subTest(name):
                self.setUp()
                self.own_newer()
                self.no_answer(arrived=True)
                press(self.model(SocialError("forbidden")), MagicMock())
                self.assertEqual(self.command("world.start", 6), b"old-save", "the first one was a yes")

    def test_its_own_way_through_the_app_is_not_another_start(self):
        self.crew.social = self.model(SocialError("network"))
        with patch.object(SocialModel, "crew", True):
            self.go_on()
        self.assertEqual(self.answers[-1][2], "network")
        self.assertEqual(self.command("world.start", 6), b"old-save")

    def test_a_stop_or_a_save_is_no_start(self):
        self.no_answer(arrived=True)
        for action in ("stop", "save"):
            self.model().request_world(WORLD_ID, action, MagicMock())
        self.assertEqual(self.command("world.start", 6), b"old-save")

    def test_the_usual_start_here_whose_answer_is_lost_too(self):
        self.own_newer()
        self.no_answer()
        newest = {"sha256": self.new.sha256, "sizeBytes": self.new.size}
        self.accept(self.new)
        with patch.object(self.engine, "import_handover", side_effect=StaleHandoff("newer here")), \
                patch.object(self.social, "claim_host",
                             lambda _world, _older, done, **_more: done(None, "No answer.", "network", None) or True):
            self.crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False, latest=newest)
        self.assertEqual(self.command("world.start", 7), b"mine-new")

    def test_the_usual_start_here_refused_keeps_the_first_yes(self):
        self.closed_after_the_yes()
        self.accept(self.new)
        self.world["lock"] = "busy"
        with patch.object(self.engine, "import_handover", side_effect=StaleHandoff("newer here")):
            self.crew.start_here(WORLD_ID, lambda *answer: self.answers.append(answer), need_copy=False,
                                 latest={"sha256": self.new.sha256, "sizeBytes": self.new.size})
        self.assertIsNone(self.answers[-1][0])
        self.assertEqual(self.command("world.start", 6), b"old-save")

    closed_after_the_yes = InBetween.closed_after_the_yes

    def test_a_start_from_sharever_app_days_later_never_brings_it_in(self):
        for later in (ark_hosting.BRING_WITHIN + 60, 3 * 86400, -7200):   # or the PC's clock was put back
            with self.subTest(later=later):
                self.setUp()
                self.own_newer()
                self.no_answer()
                now = ark_hosting.time.time() + later
                with patch.object(ark_hosting.time, "time", lambda: now):
                    self.refused(7)
                self.assertEqual(self.on_disk(), b"mine-new")

    def test_another_save_here_since_then_stays(self):
        self.own_newer()
        self.no_answer()
        write_saves(self.engine.worlds[KEY], b"restored")
        self.assertEqual(self.command("world.start", 7), b"restored")
        self.assertIsNone(self.engine.expected_save(WORLD_ID))

    def test_an_import_that_stopped_halfway_goes_on(self):
        self.own_newer()
        self.no_answer(arrived=True)
        with patch("sharever_connect.world_handoff._log_import", side_effect=OSError("disk full")), \
                self.assertRaises(OSError):
            self.command("world.start", 6)
        self.assertEqual(self.on_disk(), b"old-save", "in place, and not noted yet")
        self.assertEqual(self.command("world.start", 6), b"old-save")
        self.assertIsNone(self.engine.expected_save(WORLD_ID))

    def pressed_on_the_host(self):
        """Start, on this PC, which sharever.app has as the world's host since the yes."""
        self.start(hostDeviceId=ME, hostIsThisDevice=True, hostOnline=True)
        self.assertEqual(self.social.requests, [], "a request would only bring the same commands again")

    def test_too_late_with_nothing_here_never_runs_an_empty_world_and_start_asks_again(self):
        self.no_answer(arrived=True)
        now = ark_hosting.time.time() + 86400
        with patch.object(ark_hosting.time, "time", lambda: now):
            self.refused(6)
            self.refused(6)
            self.WAYS["Worlds"](self.model(), MagicMock())
            self.refused(6)
            self.assertEqual(self.engine.worlds, {})
            self.pressed_on_the_host()
            self.assertEqual([action for _title, _text, action in self.asked], ["Continue from this save"])
            self.assertEqual(self.command("world.start", 7), b"old-save")

    def test_a_package_that_is_gone_or_damaged_never_blocks_the_usual_start(self):
        for harm in (lambda path: path.unlink(), lambda path: path.write_bytes(b"damaged")):
            with self.subTest(harm=harm):
                self.setUp()
                self.no_answer(arrived=True)
                harm(self.store.newest(WORLD_ID)["path"])
                self.refused(6)
                self.accept(self.new)          # the newest save came back
                self.site.have[self.new.sha256].add(ME)
                self.pressed_on_the_host()
                self.assertEqual(self.asked, [])
                self.assertIsNone(self.engine.expected_save(WORLD_ID))
                self.assertEqual(self.command("world.start", 7), b"new-save")


if __name__ == "__main__":
    unittest.main()
