"""The world's newest save is on a PC that is no longer there (worlds/snapshots: latestSaveHeld, and deviceId, ownedByYou
and available on each row): Connect says so, and only the owner or an admin goes on from an older save, knowingly.
Two real packages, a real CrewHosting and the real Worlds model on the fake sharever.app of test_crew_checkpoints."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import save_tools, world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting
from sharever_connect.ark_worlds import World
from sharever_connect.crew_hosting import LOST, CrewHosting, lost_play
from sharever_connect.replication import ReplicaStore
from sharever_connect.views import web_worlds
from sharever_connect.views.ready_host import ReadyToHost
from sharever_connect.views.web_worlds import ASK_OLDER, CANT_CONTINUE, WebWorlds, newest_save
from tests import test_crew_checkpoints as cp   # as a module: its own tests don't run twice
from tests.test_crew_hosting import run_now
from tests.test_handover import KEY, WORLD_ID, write_saves

HOST, GONE, ME = "host-pc", "gone-pc", "crew"
OLD_TIME, NEW_TIME = "2026-12-23T12:00:00Z", "2026-12-23T14:00:00Z"


class Social(cp.SiteSocial):
    """The Worlds page's calls, each through the real SocialClient and its check of the answer."""

    def __init__(self, site, name):
        super().__init__(site, name)
        self.asked, self.requests, self.edit = [], [], lambda reply: reply

    def call(self, path, body, then, action="", only_if=None):
        from tests.test_social import client
        self.asked.append(path)
        if path != "worlds/snapshots":
            return True   # the list: not needed here
        reply = client({path: self.edit(self.site.snapshots(self.name, body["worldId"])[1])})[0].parity(path, body)
        then(reply, None, None)
        return True

    def request_world_code(self, world_id, kind, then):
        self.requests.append(kind)
        then({}, None, None)
        return True


@unittest.skipUnless(os.name == "nt", "the hosting engine's install lock is Windows-only")
class Case(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.old, self.new = self.package(b"old-save", 4), self.package(b"new-save", 5)
        self.store = ReplicaStore(self.root / "replicas")
        self.accept(self.old)
        self.install = self.root / "here"
        (self.install / "server").mkdir(parents=True)
        (self.root / "state").mkdir()
        self.engine = ArkHosting(self.root / "state" / "ark-local-worlds.json", lambda evidence: None)
        self.site = cp.FakeSite()
        self.world = self.site.worlds[WORLD_ID]
        self.report(HOST, self.old, 4, OLD_TIME)
        self.world.update(host=GONE, epoch=5, owner=ME)
        self.report(GONE, self.new, 5, NEW_TIME)
        self.site.have = {self.old.sha256: {ME}, self.new.sha256: {GONE}}   # that PC has it, but its member left
        self.social = Social(self.site, ME)
        self.crew = CrewHosting(self.engine, self.store, lambda: self.install, run_now, self.social)
        self.toasts, self.asked = [], []
        ctx = SimpleNamespace(crew=self.crew, social=self.social, hosting=None, device=None,
                              toast=lambda *words: self.toasts.append(words), open_view=lambda *a: None)
        host = QWidget()
        self.addCleanup(host.deleteLater)
        self.web = WebWorlds(ctx, host)
        for target, name, value in ((web_worlds, "host_blocked_reason", lambda ctx, *_: ""),
                                    (web_worlds, "confirm", self.confirm)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (("sharever_connect.ark_hosting.memory_precheck", None),
                            ("sharever_connect.map_access.check_map", ("ok", "")),
                            ("sharever_connect.views.mods_follow.before_start", False)):
            patcher = patch(name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.answer = True

    def package(self, content, epoch):
        source = World(KEY, "TheIsland", "Crew Island", str(self.root / f"host{epoch}"), has_verified_save=True,
                       studio=True, managed_epoch=epoch, session_name="Crew Island")
        write_saves(source, content)
        return world_handoff.export_package(source, world_saves.take(source, "pre-stop")[0], self.root / f"o{epoch}",
                                            world_id=WORLD_ID, host_epoch=epoch)

    def accept(self, package):
        copy = self.root / "arrived.zip"
        shutil.copy(package.path, copy)
        self.store.accept(WORLD_ID, copy, package.sha256, package.size)

    def report(self, device, package, epoch, at):
        self.assertEqual(self.site.report(device, {
            "contract": 2, "worldId": WORLD_ID, "hostEpoch": epoch, "role": "source", "savedAt": at,
            "sha256": package.sha256, "sizeBytes": package.size, "seq": package.seq})[0], 200)

    def confirm(self, _window, title, text, action, **_):
        self.asked.append((title, text, action))
        return self.answer() if callable(self.answer) else self.answer

    def listed(self, **more):
        return {"worldId": WORLD_ID, "name": "Island", "status": "stopped", "role": "owner", "crewName": "Crew",
                "hostDeviceId": None, "hostIsThisDevice": False, "mapId": "TheIsland", **more}

    def start(self, **more):
        self.web.start(self.listed(**more))

    def nothing_started(self):
        self.assertEqual((self.social.claims, self.social.requests, self.engine.worlds), ([], [], {}))
        self.assertEqual(self.crew.known[WORLD_ID]["latest"]["sha256"], self.new.sha256, "the newest one stays listed")

    def on_disk(self):
        return (self.engine.worlds[KEY].directory / "TheIsland.ark").read_bytes()[:8]


class NotHeld(Case):
    def test_the_owner_goes_on_from_the_older_save_only_after_a_yes(self):
        self.start()
        (title, text, action), = self.asked
        self.assertEqual((title, action), ("Continue Island from an older save?", "Continue from this save"))
        self.assertIn(LOST, text)
        self.assertIn("loses up to about 2 hours of play, for everyone", text)
        self.assertEqual(self.social.claims, [({"worldId": WORLD_ID, "continueFromLastSave": True, "holds": {
            "sha256": self.old.sha256, "sizeBytes": self.old.size}}, 200)])
        self.assertEqual(self.on_disk(), b"old-save")
        self.assertEqual(self.toasts[-1][0], "Starting Island on this PC")

    def test_an_admin_may_too(self):
        self.world.update(owner=HOST, admins=(ME,))
        self.start(role="admin")
        self.assertEqual(self.social.claims[0][1], 200)

    def test_without_the_yes_nothing_starts_and_the_notice_stays(self):
        self.answer = False
        self.start()
        self.nothing_started()
        self.assertEqual(self.web.blocked["title"], "The newest save of Island isn’t available")
        self.assertIn(LOST, self.web.blocked["text"])
        self.assertNotIn(WORLD_ID, self.web.starting)

    def test_a_member_hears_who_decides(self):
        self.world["owner"] = HOST
        self.start(role="member")
        self.nothing_started()
        self.assertEqual(self.asked, [])
        self.assertIn(ASK_OLDER, self.web.blocked["text"])

    def test_a_pc_without_any_copy_starts_nothing_without_a_yes(self):
        shutil.rmtree(self.root / "replicas")
        self.answer = False
        self.start()
        self.nothing_started()
        self.assertEqual([title for title, _text, _action in self.asked], ["Start Island as a new world?"],
                         "no PC has a save any more")
        self.assertIn("This PC has no older save", self.web.blocked["text"])

    def test_another_pc_with_a_newer_one_is_named_first(self):
        middle = {"role": "source", "sha256": "c" * 64, "sizeBytes": 9, "hostEpoch": 4, "deviceId": HOST,
                  "snapshotId": "s-middle", "createdAt": "2026-12-23T13:00:00Z"}
        self.world["rows"].insert(1, middle)
        self.answer = False
        self.start()
        self.assertNotIn("Another PC", self.asked[-1][1], "that one is gone, too")
        self.site.have["c" * 64] = {HOST}
        self.world["members"].add(HOST)
        self.start()
        self.assertIn("Another PC still has a newer one", self.asked[-1][1])

    def test_a_host_pc_is_never_asked_to_start_from_what_it_has(self):
        self.answer = False
        self.start(hostDeviceId=HOST, hostOnline=True)
        self.nothing_started()
        self.assertEqual(len(self.asked), 1)

    def test_clear_and_start_here_says_it_as_well(self):
        self.answer = iter([True, False]).__next__
        self.web.clear_and_start(self.listed(startLock={"reason": "stuck", "clearable": True}))
        self.assertEqual([title for title, _text, _action in self.asked],
                         ["Clear the lock and start Island here?", "Continue Island from an older save?"])
        self.nothing_started()

    def test_its_own_older_save_as_host_goes_in_only_after_sharever_app_said_yes(self):
        shutil.rmtree(self.root / "replicas")
        world = World(KEY, "TheIsland", "Crew Island", str(self.root / "host4"), has_verified_save=True, studio=True,
                      managed_epoch=4, session_name="Crew Island")
        self.engine.worlds[KEY] = world
        self.engine.mark_superseded({WORLD_ID: 4})
        self.crew.sender = SimpleNamespace(
            latest={WORLD_ID: {"sha256": self.old.sha256, "sizeBytes": self.old.size, "hostEpoch": 4,
                               "savedAt": OLD_TIME}}, packed={}, seeds={},
            package_for=lambda world_id, sha256: self.old.path if sha256 == self.old.sha256 else None)
        self.world["lock"] = "busy"
        self.start()
        self.assertEqual(self.engine.worlds[KEY], world, "refused: as it was")
        self.world["lock"] = None
        self.start()
        self.assertEqual(self.social.claims[-1], ({"worldId": WORLD_ID, "continueFromLastSave": True, "holds": {
            "sha256": self.old.sha256, "sizeBytes": self.old.size}}, 200))
        self.assertIsNone(self.engine.worlds[KEY].managed_epoch, "ready for its new turn as host")
        self.assertEqual(self.on_disk(), b"old-save")

    def test_refusals_say_who_can(self):
        self.world["owner"] = HOST   # the role on screen was old
        self.start()
        self.assertEqual(self.social.claims[-1][1], 409)
        self.assertIn(ASK_OLDER, self.web.blocked["text"])
        self.assertEqual(len(self.asked), 1, "no second offer")
        self.world.update(owner=ME, viewers={ME})
        self.start()
        self.assertEqual(self.social.claims[-1][1], 403)
        self.assertIn(CANT_CONTINUE, self.web.start_failure["reason"])


class Found(Case):
    """A save found on this PC that Connect doesn't list ("Use the save on this PC…")."""

    def test_it_is_asked_about_once_and_says_what_is_lost(self):
        shutil.rmtree(self.root / "replicas")
        self.crew.remember(WORLD_ID, newest_save(self.site.snapshots(ME, WORLD_ID)[1]))
        self.web.site = {WORLD_ID: self.listed()}
        with patch("sharever_connect.found_saves.describe", return_value="The Island"):
            self.web.saves_found({WORLD_ID: object()})
            self.web.use_found(self.listed())
        self.assertEqual(len(self.asked), 1)
        self.assertIn("Connect can’t tell how much was played after", self.asked[0][1])
        self.assertEqual(self.social.claims[-1], ({"worldId": WORLD_ID, "continueFromLastSave": True}, 200))

    def test_it_isnt_offered_while_a_pc_has_the_newest_save(self):
        self.world["members"].add(GONE)
        self.crew.remember(WORLD_ID, newest_save(self.site.snapshots(ME, WORLD_ID)[1]))
        self.web.site = {WORLD_ID: self.listed()}
        self.web.saves_found({WORLD_ID: object()})
        self.assertEqual(self.web.found, {})


class ComesBack(Case):
    def test_the_notice_goes_when_its_pc_is_back(self):
        self.answer = False
        self.start()
        self.assertEqual(self.crew.card_status(WORLD_ID), LOST)
        self.assertTrue(self.crew.status(WORLD_ID).startswith(LOST + " · Your copy is from "))
        self.web.site = {WORLD_ID: self.listed()}
        self.web.check_awaiting()
        self.assertIsNotNone(self.web.blocked)
        self.world["members"].add(GONE)
        self.crew.remember(WORLD_ID, newest_save(self.site.snapshots(ME, WORLD_ID)[1]), "Anna")
        self.web.check_awaiting()
        self.assertIsNone(self.web.blocked)
        self.assertEqual(self.web.awaiting, {})
        self.assertIn("Newer save on", self.crew.status(WORLD_ID))

    def test_back_while_the_question_is_open_means_the_usual_start(self):
        self.answer = lambda: self.world["members"].add(GONE) or True
        self.start()
        self.assertEqual(len(self.asked), 1)
        self.assertNotIn("continueFromLastSave", self.social.claims[-1][0], "never from the older one now")
        self.assertEqual(self.social.claims[-1][1], 409)

    def test_a_save_that_is_here_starts_as_always(self):
        self.accept(self.new)
        self.start()
        self.assertEqual(self.asked, [])
        self.assertEqual(self.social.claims[-1], ({"worldId": WORLD_ID, "holds": {
            "sha256": self.new.sha256, "sizeBytes": self.new.size}}, 200))
        self.assertEqual(self.on_disk(), b"new-save")


class HeldOrNotSaid(Case):
    def test_held_never_offers_the_older_one(self):
        self.world["members"].add(GONE)
        self.start()
        self.assertEqual(self.asked, [])
        self.assertEqual([status for _body, status in self.social.claims], [409])
        self.assertIn("Waiting for the newest save", self.web.blocked["title"])

    def test_a_site_that_doesnt_say_or_says_it_oddly_works_as_before(self):
        for held in (None, "no", 0, []):
            with self.subTest(held=held):
                self.social.claims.clear()
                self.asked.clear()

                def edit(reply, held=held):
                    reply.pop("latestSaveHeld")
                    return reply if held is None else {**reply, "latestSaveHeld": held}

                self.social.edit, self.answer = edit, False
                self.start()
                self.assertNotIn("held", self.crew.known[WORLD_ID]["latest"])
                self.assertEqual([title for title, *_ in self.asked], ["Your copy isn’t the newest save"])
                self.assertEqual([status for _body, status in self.social.claims], [409])
                self.assertIn("Newer save on", self.crew.status(WORLD_ID))

    def test_the_old_offer_is_still_one_yes_there(self):
        self.site.have = None
        self.world["rows"].clear()
        rows = [{"snapshotId": f"s{epoch}", "role": "source", "sha256": item.sha256, "sizeBytes": item.size,
                 "hostEpoch": epoch, "createdAt": at}
                for item, epoch, at in ((self.new, 5, NEW_TIME), (self.old, 4, OLD_TIME))]
        self.social.edit = lambda reply: {"snapshots": rows}
        self.start()
        self.assertEqual(len(self.asked), 1)
        self.assertEqual([(body.get("continueFromLastSave"), status) for body, status in self.social.claims],
                         [(None, 409), (True, 200)])


class Words(Case):
    def reply(self):
        return self.site.snapshots(ME, WORLD_ID)[1]

    def test_the_newest_row_is_never_replaced_by_an_older_one(self):
        self.assertEqual(newest_save(self.reply())["sha256"], self.new.sha256)
        self.assertIs(newest_save(self.reply())["held"], False)

    def test_check_save_says_where_it_is_and_what_an_older_copy_loses(self):
        latest = newest_save(self.reply())
        verdict = save_tools.check_save(self.crew, WORLD_ID, latest)
        self.assertEqual((verdict.state, verdict.code), ("older", "C07"))
        self.assertIn("loses up to about 2 hours of play", verdict.text)
        self.assertNotIn("Get newest save", verdict.text)
        self.assertEqual(save_tools.check_save(self.crew, WORLD_ID, {**latest, "held": True}).code, "C05")
        path = self.store.newest(WORLD_ID)["path"]
        path.write_bytes(bytes(path.stat().st_size))
        self.assertEqual(save_tools.check_save(self.crew, WORLD_ID, latest).code, "C08")
        shutil.rmtree(self.root / "replicas")
        self.assertEqual(save_tools.check_save(self.crew, WORLD_ID, latest).code, "C06")
        self.accept(self.new)
        self.assertEqual(save_tools.check_save(self.crew, WORLD_ID, latest).code, "C00")

    def test_no_number_without_two_sure_times(self):
        for newest, mine in ((None, OLD_TIME), (NEW_TIME, "soon"), (OLD_TIME, NEW_TIME)):
            self.assertEqual(lost_play({"savedAt": newest}, {"savedAt": mine}), "")
        latest = {**newest_save(self.reply()), "times": {}, "savedAt": None}
        text = web_worlds.lost_text(latest, self.crew.older_copy(WORLD_ID))
        self.assertIn("Connect can’t tell how much that is", text)

    def test_get_newest_save_and_get_ready_say_so_at_once(self):
        self.crew.transport, self.crew.spawn = object(), lambda work, done: self.fail("nothing can be fetched")
        self.web.get_latest(self.listed())
        self.assertEqual(self.toasts[-1][0], "The newest save of Island isn’t available")
        self.assertIn(LOST, self.toasts[-1][1])
        self.assertEqual((self.web.starting, self.web.fetching), (set(), set()))
        ready = ReadyToHost(SimpleNamespace(crew=self.crew, social=self.social), None)
        self.addCleanup(ready.deleteLater)
        said = []
        ready._set = lambda *words: said.append(words)
        self.assertTrue(ready.begin(self.listed()))
        self.assertEqual(said[-1][1], "failed")
        self.assertIn(LOST, said[-1][3])

    def test_a_world_without_a_host_is_still_looked_after(self):
        self.web.worlds = [self.listed(), self.listed(worldId="never", status="not_started")]
        self.assertEqual([world["worldId"] for world in self.web.sync_candidates()], [WORLD_ID])


if __name__ == "__main__":
    unittest.main()
