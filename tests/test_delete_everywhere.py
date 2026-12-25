"""0.5.4: a world is deleted in one go (the owner had to delete one twice). A backup, the account, then this PC's copy;
when sharever.app says no or nothing, nothing on this PC goes; and a Connect that closes in between finishes by itself."""

import json
import os
import time
import unittest
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import deleting, world_saves
from sharever_connect.ark_worlds import own_world_directory
from sharever_connect.components import Dialog
from sharever_connect.deleting import Deletions, look_up
from sharever_connect.social import SocialError
from sharever_connect.views import save_first, world_menu
from sharever_connect.views.web_worlds import WebWorlds
from tests.test_b27_delete_leave import ANNA, FakeCrew, Base
from tests.test_two_pc import Engine

APP = QApplication.instance() or QApplication([])
WORLD = "313dd61d-1683-4022-a691-4919f2d121f2"
KEY = uuid.UUID(WORLD).hex


class Site:
    """sharever.app with one world. ``lose``: how many answers to worlds/delete get lost; ``takes``: the world is gone
    although the answer was lost; ``refuse``: its clear no; ``down``: nothing answers."""

    def __init__(self):
        self.rows = [{"worldId": WORLD, "name": "Test5", "status": "stopped", "role": "owner", "updatedAt": "t1",
                      "revision": 3, "hostDeviceId": "pc-1"}]
        self.asked, self.refuse, self.lost, self.takes, self.down = [], "", False, False, False

    def parity(self, path, body=None):
        if self.down:
            raise SocialError("network")
        if path == "worlds/list":
            return {"worlds": [dict(row) for row in self.rows]}
        if any(row["worldId"] == body["worldId"] for row in self.rows):
            return dict(self.rows[0])
        raise SocialError("not_found", 404)

    def delete(self, world_id, name, then):
        self.asked.append((world_id, name))
        if self.refuse:
            then(None, "That can’t change right now.", self.refuse)
        elif self.lost or self.down:
            if self.takes:
                self.rows = []
            then(None, "Sharever didn’t answer.", "network")
        else:
            self.rows = []
            then({"ok": True}, None, None)
        return True


class Way(Engine):
    """The real hosting engine with a world of the account on its disk."""

    def setUp(self):
        super().setUp()
        self.world = replace(self.world, key=KEY, title="Test5", studio=True, managed_epoch=2)
        own_world_directory(self.world, allow_create=True)
        (self.world.directory / "TheIsland.ark").write_bytes(b"map-v7")
        self.host.worlds = {KEY: self.world}
        self.host._write(run=None)
        self.site, self.steps, self.said, self.gone = Site(), [], [], []
        self.starting = None
        self.busy, self.account, self.at, self.read, self.link = False, "account-one", 100.0, True, True
        self.way = self.connect()

    def connect(self):
        """Connect starts: what it knows comes from the disk."""
        return Deletions(self.root / "pending-deletes.json", self.host, self.job,
                         lambda *args: self.link and self.site.delete(*args),
                         lambda world_id: look_up(self.site, world_id), self.spawn, lambda: self.account,
                         self.gone.append, lambda *words: self.said.append(words), lambda: self.at,
                         lambda: self.read, lambda: not self.busy, lambda world_id: world_id == self.starting)

    def spawn(self, work, done):
        try:
            result, error = work(), None
        except Exception as failure:   # noqa: BLE001
            result, error = None, failure
        done(result, error)

    def job(self, work, done):
        if self.busy:
            return False
        self.spawn(work, done)
        return True

    def tell(self, state, words):
        self.steps.append((state, words))
        return True

    def start(self, key=KEY, tell=None):
        return self.way.start(WORLD.upper(), key, "Test5", self.site.rows[0], tell or self.tell)

    def on_disk(self):
        return json.loads((self.root / "pending-deletes.json").read_text(encoding="utf-8"))["worlds"]

    def is_whole(self):
        """Nothing here is gone: the world, its save, its place in the account."""
        self.assertIn(KEY, self.host.worlds)
        self.assertEqual((self.world.directory / "TheIsland.ark").read_bytes(), b"map-v7")

    def restored(self):
        self.host.restore_deleted(str(self.install), KEY)
        return (self.world.directory / "TheIsland.ark").read_bytes()


class EverywhereTests(Way):
    def test_backup_then_account_then_this_pc_and_the_save_can_come_back(self):
        order = []
        keep, remove, ask = self.host.keep_before_delete, self.host.delete_world, self.site.delete
        with patch.object(self.host, "keep_before_delete", lambda key: (order.append("backup"), keep(key))), \
                patch.object(self.host, "delete_world", lambda key: (order.append("this PC"), remove(key))[1]):
            self.way.call = lambda *args: (order.append("account"), ask(*args))[1]
            self.assertEqual(self.start(), "")
        self.assertEqual(order, ["backup", "account", "this PC"])
        self.assertEqual(self.site.asked, [(WORLD, "Test5")])
        self.assertEqual(self.steps, [("working", deleting.BACKING_UP), ("working", deleting.ASKING),
                                      ("working", deleting.REMOVING), ("done", deleting.KEPT_HERE)])
        self.assertEqual((self.gone, self.on_disk(), self.said), ([WORLD], [], []))
        self.assertNotIn(KEY, self.host.worlds)
        self.assertEqual([item.reason for item in world_saves.snapshots(self.world)], ["pre-delete"], "one backup, not two")
        self.assertEqual(self.restored(), b"map-v7")

    def test_a_world_that_was_never_on_this_pc(self):
        self.host.worlds.clear()
        self.assertEqual(self.start(key=""), "")
        self.assertEqual(self.steps[-1], ("done", deleting.FOR_ALL))
        self.assertEqual(self.site.rows, [])

    def test_a_clear_no_removes_nothing(self):
        for code in ("conflict", "forbidden", "rate_limited", "unauthorized", "invalid_request"):
            with self.subTest(code):
                self.steps.clear()
                self.site.refuse = code
                self.start()
                self.assertEqual(self.steps[-1], ("failed", "That can’t change right now. Nothing was deleted."))
                self.is_whole()
                self.assertEqual(self.on_disk(), [])

    def test_no_answer_and_the_world_is_still_there(self):
        self.site.lost = True
        self.start()
        self.assertEqual(self.steps[-1][0], "failed")
        self.assertIn("Nothing was deleted", self.steps[-1][1])
        self.is_whole()
        self.assertEqual(self.on_disk(), [])

    def test_a_lost_answer_after_the_site_deleted_it_goes_on(self):
        self.site.lost = self.site.takes = True
        self.start()
        self.assertEqual(self.steps[-1][0], "done")
        self.assertNotIn(KEY, self.host.worlds)

    def test_nothing_answers_at_all(self):
        """Nothing goes from this PC on a guess. Once sharever.app answers it is only looked up, never asked again."""
        for takes in (False, True):
            with self.subTest(takes=takes):
                self.steps.clear()
                self.site.down, self.site.takes = True, takes
                self.start()
                self.assertEqual(self.steps[-1], ("failed", deleting.NO_ANSWER))
                self.is_whole()
                asked = len(self.site.asked)
                self.way.tick()
                self.is_whole()
                self.site.down = False
                self.at += 60
                self.way.tick()
                self.assertEqual(len(self.site.asked), asked)
                self.assertEqual(KEY in self.host.worlds, not takes)
                self.assertEqual(self.on_disk(), [])

    def test_a_backup_that_fails_deletes_nothing(self):
        with patch.object(world_saves, "take", side_effect=OSError("disk")):
            self.start()
        self.assertEqual(self.steps[-1], ("failed", deleting.NO_BACKUP))
        self.assertEqual(self.site.asked, [])
        self.is_whole()

    def test_while_another_step_runs_nothing_begins(self):
        self.busy = True
        self.start()
        self.assertEqual(self.steps[-1], ("failed", deleting.BUSY))
        self.assertEqual(self.site.asked, [])

    def test_signed_out_or_already_under_way(self):
        self.account = None
        self.assertEqual(self.start(), deleting.SIGN_IN)
        self.account = "account-one"
        self.way.busy.add(WORLD)
        self.assertEqual(self.start(), deleting.UNDER_WAY)
        self.assertEqual(self.site.asked, [])

    def test_a_list_that_cannot_be_written_deletes_nothing(self):
        with patch.object(deleting.os, "replace", side_effect=OSError("full")):
            self.start()
        self.assertEqual(self.steps[-1], ("failed", deleting.NO_FILE))
        self.assertEqual(self.site.asked, [])
        self.is_whole()

    def test_gone_from_the_account_while_this_pc_is_busy(self):
        ask = self.site.delete

        def then_busy(*args):
            self.busy = True   # a step began while sharever.app answered
            return ask(*args)
        self.way.call = then_busy
        self.start()
        self.assertEqual(self.steps[-1], ("done", deleting.LATER))
        self.is_whole()
        self.busy = False
        self.at += 60
        self.way.tick()
        self.assertNotIn(KEY, self.host.worlds)
        self.assertEqual((self.on_disk(), len(self.site.asked)), ([], 1))
        self.assertEqual(self.restored(), b"map-v7")

    def test_a_world_without_a_save_is_not_said_to_have_a_backup(self):
        (self.world.directory / "TheIsland.ark").unlink()
        self.start()
        self.assertEqual(self.steps[-1], ("done", deleting.FOR_ALL))
        self.assertNotIn(KEY, self.host.worlds)

    def test_without_a_link_it_says_so_and_not_that_the_player_is_signed_out(self):
        self.link = False
        self.start()
        self.assertEqual(self.steps[-1], ("failed", deleting.NO_LINK))
        self.is_whole()

    def test_before_the_worlds_here_are_read_nothing_is_deleted(self):
        self.read = False
        self.assertEqual(self.start(), deleting.NOT_READ)
        self.assertEqual((self.site.asked, self.way.entries), ([], {}))

    def test_a_no_that_could_not_be_written_never_deletes_at_the_next_start(self):
        """The player was told that nothing was deleted: the list says so too, at the latest when Connect closes."""
        write = os.replace
        for closes in (False, True):
            with self.subTest(closes=closes):
                self.site.refuse = "conflict"
                calls = []

                def second_fails(staged, path):
                    if str(path).endswith("pending-deletes.json"):
                        calls.append(path)
                        if len(calls) == 2:
                            raise OSError("locked")
                    return write(staged, path)

                with patch.object(deleting.os, "replace", second_fails):
                    self.start()
                self.assertEqual((self.steps[-1][0], len(self.on_disk())), ("failed", 1))
                self.way.close() if closes else self.way.tick()
                self.assertEqual(self.on_disk(), [])
                self.site.refuse = ""
                self.way = self.connect()
                self.way.tick()
                self.is_whole()

    def test_a_save_on_its_way_never_brings_a_deleted_world_back(self):
        from sharever_connect import ark_hosting, world_handoff
        self.host.mark_web_deleted({WORLD: "now"})
        package = SimpleNamespace(key=KEY, world_id=WORLD, studio=True, host_epoch=3)
        with self.assertRaises(world_handoff.PrepareError) as caught:
            self.host.import_handover(self.install, package, latest=True)
        self.assertEqual(str(caught.exception), ark_hosting.DELETED_ON_WEB)

    def test_a_closed_window_is_told_elsewhere(self):
        self.start(tell=lambda state, words: False)
        self.assertEqual(self.said, [("Test5 is deleted", deleting.KEPT_HERE, "success")])


class ClosedInBetween(Way):
    """Connect closes after each step, and starts again."""

    def close_at(self, step):
        """Everything up to ``step`` happens, nothing after it."""
        if step == "backup":
            self.way.job = lambda work, done: (work(), True)[1]          # the answer never comes back
        elif step == "account":
            self.way.call = lambda world_id, name, then: (self.site.delete(world_id, name, lambda *a: None), True)[1]
        elif step == "asked":   # sent, but it never arrived
            self.way.call = lambda world_id, name, then: True
        self.start()
        self.way.close()
        self.steps.clear()
        self.way = self.connect()

    def test_after_each_step_it_finishes_by_itself(self):
        for step in ("backup", "asked", "account"):
            with self.subTest(step):
                self.setUp()
                self.close_at(step)
                self.is_whole()
                self.assertEqual(len(self.on_disk()), 1)
                self.way.tick()
                self.assertEqual((self.site.rows, self.on_disk()), ([], []))
                self.assertNotIn(KEY, self.host.worlds)
                self.assertEqual(self.said, [("Test5 is deleted", deleting.KEPT_HERE, "success")])
                self.assertEqual(self.restored(), b"map-v7")

    def test_a_world_played_since_is_not_deleted(self):
        for change, words in (({"status": "running"}, deleting.STARTED),
                              ({"effectiveStatus": "starting"}, deleting.STARTED),
                              ({"status": "running", "effectiveStatus": "stuck"}, deleting.STARTED),
                              ({"updatedAt": "t2"}, deleting.CHANGED), ({"hostDeviceId": "pc-2"}, deleting.CHANGED)):
            with self.subTest(change):
                self.setUp()
                self.close_at("asked")
                self.site.rows[0].update(change)
                self.way.tick()
                self.is_whole()
                self.assertEqual((self.site.asked, self.on_disk()), ([], []))
                self.assertEqual(self.said, [("Test5 wasn’t deleted", words, "warning")])

    def test_another_account_never_finishes_it_and_signed_out_waits(self):
        self.close_at("asked")
        self.account = None
        self.way.tick()
        self.assertEqual(len(self.on_disk()), 1)
        self.account = "account-two"
        self.way.tick()
        self.is_whole()
        self.assertEqual((self.site.asked, self.on_disk(), self.said),
                         ([], [], [("Test5 is still on this PC", deleting.STILL_HERE, "info")]))

    def test_a_start_calls_a_waiting_delete_off(self):
        self.close_at("asked")
        self.assertFalse(self.way.holds_start(WORLD.upper()))
        self.assertEqual(self.on_disk(), [])
        self.way.tick()
        self.is_whole()
        self.setUp()
        self.close_at("asked")
        self.starting = WORLD   # another way to start it
        self.way.tick()
        self.is_whole()
        self.assertEqual(self.said, [("Test5 wasn’t deleted", deleting.STARTED, "warning")])
        self.way.busy.add(WORLD)
        self.assertTrue(self.way.holds_start(WORLD))

    def test_a_busy_pc_asks_sharever_app_nothing(self):
        self.close_at("asked")
        self.busy, looks = True, []
        self.way.look = lambda world_id: looks.append(world_id)
        for _ in range(100):
            self.at += 10
            self.way.tick()
        self.assertEqual((looks, len(self.on_disk())), ([], 1))

    def test_it_waits_for_the_worlds_here_a_busy_pc_and_the_link(self):
        """None of them ends it: it goes on by itself once it can."""
        for name, off, on in (("read", False, True), ("busy", True, False), ("link", False, True)):
            with self.subTest(name):
                self.setUp()
                self.close_at("asked")
                setattr(self, name, off)
                self.way.tick()
                self.is_whole()
                self.assertEqual((len(self.on_disk()), self.said), (1, []))
                setattr(self, name, on)
                self.at += 60
                self.way.tick()
                self.assertNotIn(KEY, self.host.worlds)
                self.assertEqual((self.site.rows, self.restored()), ([], b"map-v7"))

    def test_without_an_answer_it_waits(self):
        self.close_at("asked")
        self.site.down = True
        self.way.tick()
        self.is_whole()
        self.site.down = False
        self.way.tick()
        self.is_whole()   # not at once: every 30 s
        self.at += 60
        self.way.tick()
        self.assertNotIn(KEY, self.host.worlds)

    def test_a_damaged_list_deletes_nothing(self):
        for text in ("{", "[]", json.dumps({"version": 1, "worlds": [{"worldId": WORLD, "step": "here"}, 5]})):
            (self.root / "pending-deletes.json").write_text(text, encoding="utf-8")
            way = self.connect()
            way.tick()
            self.assertEqual(way.entries, {})
        self.is_whole()


class LookTests(unittest.TestCase):
    def test_gone_only_on_a_clear_word(self):
        site = Site()
        self.assertEqual(look_up(site, WORLD).state, deleting.THERE)
        site.rows = []
        self.assertEqual(look_up(site, WORLD).state, deleting.GONE)
        site.down = True
        self.assertEqual(look_up(site, WORLD).state, "")
        for error in (SocialError("server_error", 500), SocialError("forbidden", 403), SocialError("not_found", None)):
            with patch.object(site, "parity", side_effect=error):
                self.assertEqual(look_up(site, WORLD).state, "", error.code)


class WindowTests(Base):
    """The one window with its two choices."""

    def setUp(self):
        super().setUp()
        self.tells, self.deleted = [], []
        self.row = {"worldId": WORLD, "name": "Test5", "status": "stopped", "role": "owner"}
        self.web = SimpleNamespace(site={WORLD: self.row}, by_id=lambda: {WORLD: self.row})
        self.why, self.after, self.active = "", [], False

    def open(self, crew, drive, local=True):
        copy = SimpleNamespace(key=KEY, title="Old name", studio=True)
        ctx = self.ctx(crew, SimpleNamespace(worlds=(), web_worlds=(copy,) if local else (), busy=False,
                                             active=lambda: self.active,
                                             delete_world=lambda key: self.deleted.append(key) or True))
        ctx.deleting = SimpleNamespace(start=lambda *args: self.tells.append(args) or "")
        seen = []

        def exec_(dialog):
            self.addCleanup(dialog.deleteLater)
            seen.append(dialog)
            drive(dialog)
            return Dialog.DialogCode(dialog.result())

        with patch.object(world_menu.DeleteWebDialog, "exec", exec_):
            world_menu.delete_both(ctx, None, self.web, WORLD, "Old name", lambda: self.why,
                                   lambda: self.after.append(True))
        return seen[0]

    def test_everywhere_wants_the_name_and_stays_open_until_it_is_done(self):
        def drive(dialog):
            self.assertEqual([pick.text() for pick in dialog.choices], ["Everywhere", "Only from this PC"])
            self.assertTrue(dialog.choices[0].isChecked())
            self.assertFalse(dialog.confirm_button.isEnabled())
            dialog.field.setText("Test5")
            dialog.confirm_button.click()
            (world_id, key, name, row, tell), = self.tells
            self.assertEqual((world_id, key, name, row), (WORLD, KEY, "Test5", self.row))   # KEY also while it isn't listed
            self.assertTrue(tell("working", deleting.ASKING))
            self.assertEqual((dialog.status.text(), dialog.cancel_button.text()), (deleting.ASKING, "Close"))
            self.assertFalse(dialog.confirm_button.isEnabled() or dialog.field.isEnabled())
            self.assertEqual(dialog.result(), 0, "still open")
            tell("done", deleting.KEPT_HERE)

        self.open(self.crew(worlds=()), drive)
        self.assertEqual((self.deleted, self.after), ([], [True]))
        self.assertEqual(self.toasts, [("World deleted", deleting.KEPT_HERE, "success")])

    def test_a_no_is_said_in_the_window_and_it_can_be_tried_again(self):
        def drive(dialog):
            dialog.field.setText("Test5")
            dialog.confirm_button.click()
            self.tells[0][4]("failed", deleting.NO_ANSWER)
            self.assertEqual((dialog.problem.text(), dialog.problem.isHidden()), (deleting.NO_ANSWER, False))
            self.assertTrue(dialog.confirm_button.isEnabled())
            dialog.confirm_button.click()
            self.assertEqual(len(self.tells), 2)
            self.assertTrue(dialog.problem.isHidden())
            dialog.reject()
            self.assertFalse(self.tells[1][4]("done", ""), "closed: said elsewhere")

        self.open(self.crew(worlds=()), drive)
        self.assertEqual((self.deleted, self.after, self.toasts), ([], [], []))

    def test_only_from_this_pc_wants_no_name_and_says_that_it_stays_in_the_list(self):
        def drive(dialog):
            dialog.choices[1].click()
            self.assertTrue(dialog.field.isHidden())
            self.assertIn("stays in your Worlds list", world_menu.ONLY_HERE[1])
            dialog.confirm_button.click()

        dialog = self.open(self.crew(worlds=()), drive)
        self.assertEqual((dialog.choice, self.deleted, self.tells), ("here", [KEY], []))

    def test_a_copy_that_is_listed_later_goes_too(self):
        """Opened right after Connect started: no choice yet, but the key goes along, and Deletions looks for itself."""
        def drive(dialog):
            self.assertEqual(dialog.choices, [])
            dialog.field.setText("Test5")
            dialog.confirm_button.click()
            self.assertEqual(self.tells[0][1], KEY)
            dialog.reject()

        self.open(self.crew(worlds=()), drive, local=False)

    def test_a_world_that_is_not_on_this_pc_gets_no_choice(self):
        def drive(dialog):
            self.assertEqual(dialog.choices, [])
            self.assertEqual(dialog.detail.text(), "Removes the world for everyone. This can’t be undone.")
            dialog.reject()

        self.open(self.crew(worlds=()), drive, local=False)
        self.assertEqual((self.tells, self.deleted), ([], []))

    def test_the_newest_save_warning_stays_in_both_choices(self):
        for choice in (0, 1):
            with self.subTest(choice):
                self.tells.clear()
                self.deleted.clear()
                crew = FakeCrew((ANNA,), (WORLD,), self.package)

                def drive(dialog):
                    dialog.choices[choice].click()
                    dialog.guard.look()
                    self.assertFalse(dialog.guard.isHidden())
                    self.assertEqual((dialog.first_button.text(), dialog.confirm_button.text()),
                                     (save_first.SEND_WORDS, "Delete anyway"))
                    dialog.field.setText("Test5")
                    dialog.first_button.click()
                    dialog.guard.poll()
                    self.assertEqual((self.tells, self.deleted), ([], []), "not before the save has arrived")
                    crew.sender.confirm(WORLD)
                    dialog.guard.poll()

                self.open(crew, drive)
                self.assertEqual((len(self.tells), self.deleted), ((1, []) if choice == 0 else (0, [KEY])))

    def test_while_the_save_is_sent_the_choice_and_the_name_stay_as_confirmed(self):
        crew = FakeCrew((ANNA,), (WORLD,), self.package)

        def drive(dialog):
            dialog.choices[1].click()
            dialog.guard.look()
            dialog.first_button.click()
            self.assertFalse(dialog.choices[0].isEnabled() or dialog.field.isEnabled())
            dialog.choice = "all"   # however it got there: never everywhere without the typed name
            crew.sender.confirm(WORLD)
            dialog.guard.poll()
            self.assertEqual((self.tells, self.deleted), ([], []))
            dialog.reject()

        self.open(crew, drive)

    def test_a_send_that_ends_while_it_is_deleted_starts_nothing_more(self):
        crew = FakeCrew((ANNA,), (WORLD,), self.package)

        def drive(dialog):
            dialog.guard.look()
            dialog.field.setText("Test5")
            dialog.confirm_button.click()
            self.assertEqual(len(self.tells), 1)
            dialog.guarded("sent")
            self.assertEqual(len(self.tells), 1)
            self.assertTrue(dialog.working and dialog.problem.isHidden())
            dialog.reject()

        self.open(crew, drive)

    def test_never_while_this_pc_starts_it(self):
        crew = self.crew(worlds=())
        crew.starting = WORLD   # sharever.app still says stopped while the newest save comes in

        def drive(dialog):
            dialog.field.setText("Test5")
            dialog.confirm_button.click()
            self.assertEqual((self.tells, dialog.problem.text()), ([], world_menu.STARTS_HERE))
            dialog.reject()

        self.open(crew, drive)

    def test_with_nobody_online_a_copy_can_be_kept(self):
        crew = FakeCrew((), (WORLD,), self.package)

        def drive(dialog):
            dialog.guard.look()
            self.assertEqual(dialog.first_button.text(), save_first.KEEP_WORDS)
            dialog.reject()

        self.open(crew, drive)

    def test_where_the_newest_save_is_not_known_it_warns_too(self):
        def drive(dialog):
            self.assertIsNotNone(dialog.guard)
            self.assertEqual(dialog.confirm_button.text(), "Delete anyway")
            dialog.reject()

        self.open(None, drive)

    def test_never_while_it_runs_starts_or_is_sent(self):
        def press(dialog):
            dialog.field.setText("Test5")
            dialog.confirm_button.click()
            self.assertEqual(self.tells, [])
            self.assertFalse(dialog.problem.isHidden())
            dialog.reject()

        for status in ("running", "starting", "preparing", "stopping"):
            self.open(self.crew(worlds=()), lambda dialog: (self.row.update(status=status), press(dialog)))   # meanwhile
            self.open(self.crew(worlds=()), lambda dialog: (dialog.field.setText("Test5"),
                                                            self.assertFalse(dialog.confirm_button.isEnabled())))
            self.row["status"] = "stopped"
        self.active = True   # another world runs on this PC: its copy can't go now, so nothing goes
        self.open(self.crew(worlds=()), press)
        self.active = False
        with patch.object(world_menu.save_guard, "transferring", lambda crew, world_id: True):
            self.open(self.crew(worlds=()), press)
        self.why = "Stop the running world first."

        def held(dialog):
            dialog.field.setText("Test5")
            self.assertFalse(dialog.confirm_button.isEnabled())
            dialog.reject()

        self.open(self.crew(worlds=()), held)
        self.assertEqual((self.tells, self.deleted), ([], []))


class RealListTests(Way):
    """The window with the app's own HostingJobs: which of its lists a world of the account is in."""

    def test_the_copy_on_this_pc_goes_too(self):
        from pathlib import Path
        from sharever_connect.ark_join import ClientState
        from sharever_connect.hosting_panel import HostingJobs
        from sharever_connect.local import Paths
        paths = Paths(self.root / "connect")
        paths.create()
        for change in (patch("sharever_connect.hosting_panel.ark_client_state", return_value=ClientState.CLOSED),
                       patch.object(save_first, "copies_folder", lambda: Path(paths.state))):
            self.enterContext(change)
        jobs = HostingJobs(paths, SimpleNamespace(root=self.install, busy=False), APP)
        self.addCleanup(jobs.deleteLater)
        self.addCleanup(jobs.close)
        jobs.timer.stop()

        def settle(done):
            until = time.monotonic() + 10
            while not done() and time.monotonic() < until:
                APP.processEvents()
                time.sleep(0.005)
            self.assertTrue(done())

        jobs.initialize()
        settle(lambda: jobs.active() is False)
        jobs.timer.stop()
        jobs.engine.worlds[KEY] = self.world
        self.assertTrue(jobs.submit(lambda: None, action=True))
        settle(lambda: not jobs.busy and jobs.web_worlds)
        self.assertEqual(jobs.worlds, ())
        toasts, web = [], SimpleNamespace(site={WORLD: self.site.rows[0]})
        ctx = SimpleNamespace(hosting=jobs, crew=None, deleting=self.way, toast=lambda *words: toasts.append(words))

        def exec_(dialog):
            self.addCleanup(dialog.deleteLater)
            self.assertEqual(len(dialog.choices), 2)
            dialog.field.setText("Test5")
            dialog.confirm_button.click()
            return Dialog.DialogCode(dialog.result())

        with patch.object(world_menu.DeleteWebDialog, "exec", exec_):
            world_menu.delete_both(ctx, None, web, WORLD, "Test5", lambda: "")
        self.assertEqual(toasts, [("World deleted", deleting.KEPT_HERE, "success")])
        self.assertEqual((self.site.rows, KEY in self.host.worlds), ([], False))
        self.assertEqual(self.restored(), b"map-v7")


class ListTests(unittest.TestCase):
    def test_the_card_goes_at_once_and_a_list_asked_before_never_brings_it_back(self):
        answers = []
        social = SimpleNamespace(available=True, parity=True, worlds_whole=True,
                                 call=lambda path, body, then, action: answers.append(then) or True)
        web = WebWorlds(SimpleNamespace(social=social), None)
        old = {"worlds": [{"worldId": WORLD, "name": "Test5", "status": "stopped", "role": "owner"}]}
        web.load()
        answers[0](old, None, None)
        self.assertEqual(len(web.worlds), 1)
        web.load()   # on its way while the world is deleted
        shown = []
        web.changed.connect(lambda: shown.append(len(web.worlds)))
        web.forget(WORLD)
        self.assertEqual((web.worlds, set(shown)), ([], {0}))
        answers[1](old, None, None)
        self.assertEqual(web.worlds, [])
        answers[2]({"worlds": []}, None, None)
        self.assertEqual(web.worlds, [])


if __name__ == "__main__":
    unittest.main()
