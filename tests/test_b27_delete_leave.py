"""build27: deleting is never blocked by the newest save, and leaving never loses it.

Fakes only: a fake crew (its save copies, the PCs online, the checked send), a fake sharever.app and temp
folders. Nothing here touches a real save, the network or the installed app."""
import hashlib
import json
import os
import re
import time
import unittest
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

from sharever_connect import save_guard
from sharever_connect.ark_worlds import World
from sharever_connect.components import Dialog
from sharever_connect.save_guard import PendingLeaves
from sharever_connect.social import Crew, SocialError
from sharever_connect.views import save_first, world_menu
from sharever_connect.views.friends import FriendsView
from sharever_connect.views.world_menu import WorldMenu, items
from sharever_connect.views.undo import later
from sharever_connect.views.worlds import DeleteWorldDialog, WorldsView

APP = QApplication.instance() or QApplication([])

WORLD_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"
SECOND_ID = "1f8fad5b-d9cb-469f-a165-70867728950e"
THIRD_ID = "2f8fad5b-d9cb-469f-a165-70867728950e"
CREW_ID = "c0ffee00-d9cb-469f-a165-70867728950e"
PACKAGE = b"sharever-world package bytes " * 4096
SHA = hashlib.sha256(PACKAGE).hexdigest()
ANNA = {"deviceId": "dev-anna", "name": "Anna", "connected": True, "mayHost": True}
VIEWER = {"deviceId": "dev-view", "name": "Viewer", "connected": True, "mayHost": False}
AWAY = {"deviceId": "dev-away", "name": "Away", "connected": False, "mayHost": True}
MINE = {"worldId": WORLD_ID, "name": "Island Crew", "role": "owner", "status": "stopped", "revision": 7}
FRIENDS = {"worldId": WORLD_ID, "name": "Bence's Island", "role": "player", "status": "stopped",
           "ownerName": "Bence"}


# Fakes ----------------------------------------------------------------------------------------------------
class FakeLog:
    def __init__(self):
        self.worlds, self.kept = {}, {}

    def steps(self, world_id):
        return list(self.kept.get(world_id, []))

    def begin(self, world_id, side, sha256=None):
        self.worlds[world_id] = {"sha256": sha256}
        self.kept[world_id] = []

    def confirm(self, world_id, sha256):
        self.worlds[world_id] = {"sha256": sha256}
        self.kept.setdefault(world_id, []).append({"step": "confirmed"})


class FakeTransport:
    def __init__(self, online):
        self.online = list(online)

    def open_world(self, world_id):
        return True

    def wait_ready(self, world_id, timeout=30, cancelled=None):
        return "ready"

    def members(self, world_id):
        return list(self.online)

    def close_world(self, world_id):
        pass


class FakeSender:
    """The checked send: send_to starts it, ``confirm`` is the crew PC confirming the save's SHA-256."""

    recovered, busy, reading = True, False, False
    folder = Path("no-such-folder")   # no packages of other saves on disk

    def __init__(self, log, transport, package, worlds):
        self.packed, self.held, self.pack_failed, self.wanted, self.now = {}, set(), {}, {}, time.monotonic
        self.log, self.transport, self.package = log, transport, package
        self.latest = {world: {"sha256": SHA, "sizeBytes": len(PACKAGE)} for world in worlds}
        self.sent, self.states, self.errors, self.finals = [], {}, {}, {}
        self.problem = ""

    def package_for(self, world_id, sha256):
        latest = self.latest.get(world_id)
        return self.package if latest and latest["sha256"] == sha256 else None

    def sending(self, world_id):
        return object() if self.states.get(world_id) in ("sending", "sent") else None

    def send_to(self, world_id, device_ids, names=()):
        if self.problem:
            return self.problem
        self.sent.append((world_id, tuple(device_ids)))
        self.states[world_id] = "sent"
        self.log.begin(world_id, "host", SHA)
        return ""

    def copy_state(self, world_id):
        state = self.states.get(world_id)
        return (state, self.errors.get(world_id, "")) if state else ("held", "")

    def confirm(self, world_id):
        self.log.confirm(world_id, SHA)
        self.account.list_copy(world_id, SHA)
        self.states[world_id] = "confirmed"

    def fail(self, world_id, why):
        self.states[world_id], self.errors[world_id] = "failed", why


class FakeAccount:
    """What sharever.app says in the background: the copies it lists for each world (``rows``) and the account's other
    PCs (``pcs``). ``down``: it can't be reached."""

    available, down = True, False

    def __init__(self):
        self.client, self.rows, self.pcs, self.asked, self.key = self, {}, [], [], "account-one"
        self.worlds, self.answers = [], {}

    def account(self):
        return self.key

    def parity(self, path, body=None):
        self.asked.append(path)
        if self.down:
            raise SocialError("network")
        if path == "worlds/snapshots":
            return {"snapshots": list(self.rows.get(body["worldId"], ()))}
        if path == "worlds/list":
            return {"worlds": [{"worldId": world_id} for world_id in self.worlds]}
        if path == "worlds/get":
            raise self.answers.get(body["worldId"]) or SocialError("server_error", 500)
        return {"devices": [{"deviceId": "dev-this", "name": "This PC", "isThisDevice": True},
                            *({"deviceId": device, "name": device, "isThisDevice": False} for device in self.pcs)]}

    def list_copy(self, world_id, sha256, role="crew_replica", epoch=1, at="2026-12-23T10:00:00Z", **more):
        self.rows.setdefault(world_id, []).append(
            {"snapshotId": f"{role}-{at}", "role": role, "sha256": sha256, "sizeBytes": 1, "hostEpoch": epoch,
             "createdAt": at, **more})


class FakeCrew:
    """This PC's save copies. ``worlds``: the ones whose newest save is here; ``online``: the PCs connected."""

    def __init__(self, online=(), worlds=(WORLD_ID,), package=None):
        self.log = FakeLog()
        self.sender = FakeSender(self.log, FakeTransport(online), package or Path("no-such-package"), worlds)
        self.engine = SimpleNamespace(run=None, worlds={}, _epoch_retired=lambda world_id, epoch: False,
                                      web_deleted=lambda world_id: False)
        self.install = lambda: None
        self.starting = None
        self.social = self.sender.account = FakeAccount()

    def spawn(self, work, done):
        try:
            result, error = work(), None
        except Exception as failure:   # noqa: BLE001
            result, error = None, failure
        done(result, error)


class FakeSite:
    """sharever.app: every call is kept; ``errors`` makes a path fail (once per item)."""

    available = True

    def __init__(self):
        self.calls, self.errors = [], {}

    def call(self, path, body, then, action="do that"):
        self.calls.append((path, dict(body)))
        failures = self.errors.get(path) or []
        if failures:
            then(None, failures.pop(0), "server_error")
        else:
            then({"ok": True}, None, None)
        return True


class FakeHosting:
    busy, worlds = False, ()

    def __init__(self, running=False):
        self.running, self.deleted = running, []

    def active(self):
        return self.running

    def delete_world(self, key):
        self.deleted.append(key)
        return True


class FakePage:
    def __init__(self, source, crew=None, leaving=None, word=""):
        self.toasts, self.opened, self.reloaded = [], [], []
        self.view = SimpleNamespace(web=SimpleNamespace(refresh=lambda load=False: self.reloaded.append(load)))
        self.site = FakeSite()
        self.ctx = SimpleNamespace(social=self.site, toast=lambda *a: self.toasts.append(a),
                                   open_view=self.opened.append, crew=crew)
        if leaving is not None:
            self.ctx.leaving = leaving
        self.card = SimpleNamespace(inspect=("x", "", word))
        self._source = source

    def source(self):
        return self._source

    def worlds_view(self):
        return self.view

    def window(self):
        return None


class FakeWorlds:
    """Just what WorldsView.delete_world reads from its view."""

    delete_world = WorldsView.delete_world
    ask_delete = WorldsView.ask_delete
    delete_soon = WorldsView.delete_soon
    when_done = WorldsView.when_done
    leaving_words = WorldsView.leaving_words

    def __init__(self, ctx):
        self.ctx, self.problem = ctx, SimpleNamespace(hide=lambda: None)

    def window(self):
        return None


class FakeFriends:
    """Just what FriendsView.leave reads from its view."""

    leave = FriendsView.leave
    ask_leave = FriendsView.ask_leave
    leave_or_first_ask = FriendsView.leave_or_first_ask
    reload_worlds = FriendsView.reload_worlds
    web_worlds = lambda self: None
    worlds_of = FriendsView.worlds_of
    leaving_key = FriendsView.leaving_key

    def __init__(self, ctx):
        self.ctx, self.left, self.rendered, self.held_back = ctx, [], 0, None
        self.feed = SimpleNamespace(leave_crew=self.leave_crew)
        self.later = later(ctx)

    def leave_crew(self, crew, callback, held_back=None):
        self.left.append(crew.crew_id)
        self.held_back = held_back   # what the feed asks right before leaving

    def window(self):
        return None

    def redraw(self, force=False):
        self.rendered += 1

    def report(self, error, code=None):
        pass


class Clock:
    def __init__(self):
        self.at = 1000.0

    def __call__(self):
        return self.at


def accepted(dialog):
    return Dialog.DialogCode(dialog.result())


def wait_for(done, longest=5.0):
    end = time.monotonic() + longest
    while time.monotonic() < end and not done():
        APP.processEvents()
        time.sleep(0.005)
    APP.processEvents()
    return done()


def texts(dialog):
    return [control.text() for control in dialog.findChildren(QPushButton)]


def row(dialog):
    """The words of the buttons below, from left to right."""
    items = [dialog.actions.itemAt(index).widget() for index in range(dialog.actions.count())]
    return [item.text() for item in items if item is not None and not item.isHidden()]


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.package = self.folder / "newest.sharever-world"
        self.package.write_bytes(PACKAGE)
        self.out = self.folder / "copies"
        self.out.mkdir()
        self.toasts = []

    def crew(self, online=(), worlds=(WORLD_ID,)):
        return FakeCrew(online, worlds, self.package)

    def ctx(self, crew, hosting=None, **more):
        return SimpleNamespace(crew=crew, hosting=hosting or FakeHosting(), toast=lambda *a: self.toasts.append(a),
                               **more)

    def leaves(self, crew, site, clock=None, **more):
        return PendingLeaves(self.folder / "state" / "pending-leaves.json", lambda: crew, site.call,
                             now=clock or Clock(), account=lambda: "account-one", crews=lambda: [LeaveCrew.CREW], **more)

    def kept(self):
        return json.loads((self.folder / "state" / "pending-leaves.json").read_text(encoding="utf-8"))["leaves"]


# Delete from this PC -----------------------------------------------------------------------------------------
class LocalDelete(Base):
    WORLD = World(uuid.UUID(WORLD_ID).hex, "TheIsland", "Island Crew", "C:/x", studio=True, managed_epoch=2)

    def run_delete(self, crew, drive, hosting=None):
        ctx = self.ctx(crew, hosting)
        seen = {}

        def exec_(dialog):
            seen["dialog"] = dialog
            self.addCleanup(dialog.deleteLater)
            return drive(dialog, ctx)

        with patch.object(DeleteWorldDialog, "exec", exec_):
            FakeWorlds(ctx).delete_world(self.WORLD)
        return ctx, seen.get("dialog")

    def test_normal_delete_keeps_a_backup_and_says_so(self):
        crew = self.crew(worlds=())   # the newest save isn't here alone: nothing to guard

        ctx, dialog = self.run_delete(crew, lambda dialog, ctx: self.fail("nothing to lose: no question"))
        self.assertIsNone(dialog)
        waiting, = later(ctx).entries
        self.assertEqual((ctx.hosting.deleted, self.toasts[-1][:2]), ([], ("Island Crew removed from this PC",
                                                                           "It stays in your Worlds list.")))
        later(ctx).go(waiting)
        self.assertEqual(ctx.hosting.deleted, [self.WORLD.key])

    def test_newest_save_with_a_pc_online_sends_first_then_deletes(self):
        crew = self.crew(online=(ANNA, VIEWER, AWAY))
        seen = {}

        def drive(dialog, ctx):
            self.assertEqual(dialog.guard.warning.text(), "This PC has the newest save of Island Crew.")
            dialog.guard.look()
            self.assertEqual(dialog.guard.status.text(), "Online now: Anna’s PC")
            self.assertEqual(dialog.first_button.text(), "Send the save first")
            self.assertEqual(dialog.confirm_button.text(), "Delete anyway")
            dialog.first_button.click()
            self.assertEqual(crew.sender.sent, [(WORLD_ID, ("dev-anna",))], "only a PC that is on and may host")
            self.assertTrue(dialog.confirm_button.isEnabled(), "Delete anyway stays on while the save is on its way")
            self.assertFalse(dialog.first_button.isEnabled())
            dialog.guard.poll()
            seen["before"] = (accepted(dialog), list(ctx.hosting.deleted))
            crew.sender.confirm(WORLD_ID)   # the crew PC checked the SHA-256
            dialog.guard.poll()
            return accepted(dialog)

        ctx, dialog = self.run_delete(crew, drive)
        self.assertEqual(seen["before"], (Dialog.DialogCode.Rejected, []), "nothing is deleted before the confirm")
        self.assertEqual(dialog.outcome, "sent")
        self.assertEqual(ctx.hosting.deleted, [self.WORLD.key])

    def test_newest_save_with_a_pc_online_can_be_deleted_anyway(self):
        crew = self.crew(online=(ANNA,))

        def drive(dialog, ctx):
            dialog.guard.look()
            self.assertTrue(dialog.confirm_button.isEnabled())
            dialog.confirm_button.click()
            return accepted(dialog)

        ctx, dialog = self.run_delete(crew, drive)
        self.assertEqual(dialog.outcome, "anyway")
        self.assertEqual(crew.sender.sent, [])
        self.assertEqual(ctx.hosting.deleted, [self.WORLD.key], "never blocked by the newest-save rule")

    def test_newest_save_with_nobody_online_keeps_a_copy_then_deletes(self):
        crew = self.crew(online=(AWAY, VIEWER))

        def drive(dialog, ctx):
            dialog.guard.look()
            self.assertEqual(dialog.guard.status.text(), save_first.NOBODY)
            self.assertEqual(dialog.first_button.text(), "Keep a copy on this PC")
            self.assertIn("Delete anyway", texts(dialog))
            with patch.object(save_first, "pick_folder", lambda parent: str(self.out)):
                dialog.first_button.click()
            self.assertTrue(wait_for(lambda: dialog.guard.state != "copying"))
            return accepted(dialog)

        ctx, dialog = self.run_delete(crew, drive)
        self.assertEqual(dialog.outcome, "copied")
        copies = list(self.out.iterdir())
        self.assertEqual([path.suffix for path in copies], [".zip"])
        self.assertEqual(hashlib.sha256(copies[0].read_bytes()).hexdigest(), SHA, "the copy is the save, bit for bit")
        self.assertIn("Island Crew save", copies[0].name)
        self.assertEqual(ctx.hosting.deleted, [self.WORLD.key])
        self.assertEqual(crew.sender.sent, [])

    def test_a_copy_that_fails_its_check_deletes_nothing(self):
        crew = self.crew()
        self.package.write_bytes(PACKAGE[:-1] + b"!")   # same size, other bytes: damaged on disk

        def drive(dialog, ctx):
            dialog.guard.look()
            with patch.object(save_first, "pick_folder", lambda parent: str(self.out)):
                dialog.first_button.click()
            self.assertTrue(wait_for(lambda: dialog.guard.state != "copying"))
            self.assertIn("didn’t pass its check", dialog.guard.status.text())
            self.assertTrue(dialog.first_button.isEnabled(), "another folder, or Delete anyway")
            return accepted(dialog)

        ctx, dialog = self.run_delete(crew, drive)
        self.assertEqual(list(self.out.iterdir()), [], "no half or wrong copy is left")
        self.assertEqual(ctx.hosting.deleted, [])
        with self.assertRaises(save_guard.CopyFailed):
            save_guard.keep_copy(crew, WORLD_ID, "Island Crew", self.folder / "gone")
        with patch.object(save_first, "pick_folder", lambda parent: ""):   # the picker was closed
            dialog.first_button.click()
        self.assertEqual(dialog.guard.state, "offline")

    def test_a_running_world_has_delete_disabled_and_is_never_stopped(self):
        hosting = FakeHosting(running=True)   # no stop of any kind exists on the fake: a call would fail

        def drive(dialog, ctx):
            self.assertTrue(dialog.running)
            self.assertEqual(dialog.stop_first.text(), "Save and stop the world first.")
            self.assertFalse(dialog.confirm_button.isEnabled())
            dialog.guard.look()
            self.assertFalse(dialog.first_button.isEnabled())
            self.assertFalse(dialog.confirm_button.isEnabled())
            dialog.accept()   # Enter doesn't get round it
            self.assertEqual(accepted(dialog), Dialog.DialogCode.Rejected)
            return Dialog.DialogCode.Accepted   # even then nothing is deleted

        ctx, dialog = self.run_delete(self.crew(online=(ANNA,)), drive, hosting)
        self.assertIsNotNone(dialog)
        self.assertEqual(hosting.deleted, [])
        plain = DeleteWorldDialog(None, self.WORLD, running=True)
        self.addCleanup(plain.deleteLater)
        self.assertFalse(plain.confirm_button.isEnabled())


# Delete world (the account's, for everyone) ------------------------------------------------------------------
class AccountDelete(Base):
    DELETE = ("worlds/delete", {"worldId": WORLD_ID, "confirmName": "Island Crew"})

    def run_delete(self, crew, drive, source=("web", MINE)):
        page = FakePage(source, crew)
        seen = {}

        def exec_(dialog):
            seen["dialog"] = dialog
            self.addCleanup(dialog.deleteLater)
            return drive(dialog, page)

        with patch.object(world_menu.DeleteWebDialog, "exec", exec_):
            WorldMenu(page).run("delete")
        return page, seen.get("dialog")

    def test_normal_delete_says_what_happens_and_asks_for_the_name(self):
        def drive(dialog, page):
            self.assertIsNone(dialog.guard)
            self.assertEqual(dialog.detail.text(),
                             "Removes the world for everyone. This can’t be undone. The save on this PC stays.")
            self.assertFalse(dialog.confirm_button.isEnabled())
            dialog.field.setText("Island Crew")
            dialog.confirm_button.click()
            return accepted(dialog)

        page, dialog = self.run_delete(self.crew(worlds=()), drive)
        self.assertEqual(page.site.calls, [self.DELETE])
        self.assertIn("Its save stays on this PC", page.toasts[-1][1])

    def test_newest_save_with_a_pc_online_sends_first_then_deletes(self):
        crew = self.crew(online=(ANNA,))

        def drive(dialog, page):
            self.assertEqual(dialog.guard.warning.text(), "This PC has the newest save of Island Crew.")
            dialog.guard.look()
            self.assertFalse(dialog.first_button.isEnabled(), "the name comes first")
            dialog.field.setText("Island Crew")
            self.assertEqual(dialog.first_button.text(), "Send the save first")
            dialog.first_button.click()
            dialog.guard.poll()
            self.assertEqual(page.site.calls, [], "the world isn't deleted while the save is on its way")
            crew.sender.confirm(WORLD_ID)
            dialog.guard.poll()
            return accepted(dialog)

        page, dialog = self.run_delete(crew, drive)
        self.assertEqual(dialog.outcome, "sent")
        self.assertEqual(crew.sender.sent, [(WORLD_ID, ("dev-anna",))])
        self.assertEqual(page.site.calls, [self.DELETE])

    def test_newest_save_with_a_pc_online_can_be_deleted_anyway(self):
        crew = self.crew(online=(ANNA,))

        def drive(dialog, page):
            dialog.guard.look()
            self.assertEqual(dialog.confirm_button.text(), "Delete anyway")
            self.assertFalse(dialog.confirm_button.isEnabled())
            dialog.field.setText("Island Crew")
            dialog.confirm_button.click()
            return accepted(dialog)

        page, dialog = self.run_delete(crew, drive)
        self.assertEqual((dialog.outcome, crew.sender.sent), ("anyway", []))
        self.assertEqual(page.site.calls, [self.DELETE])

    def test_newest_save_with_nobody_online_keeps_a_copy_then_deletes(self):
        crew = self.crew()

        def drive(dialog, page):
            dialog.guard.look()
            dialog.field.setText("Island Crew")
            self.assertEqual(dialog.first_button.text(), "Keep a copy on this PC")
            with patch.object(save_first, "pick_folder", lambda parent: str(self.out)):
                dialog.first_button.click()
            self.assertTrue(wait_for(lambda: dialog.guard.state != "copying"))
            return accepted(dialog)

        page, dialog = self.run_delete(crew, drive)
        self.assertEqual(dialog.outcome, "copied")
        self.assertEqual(len(list(self.out.glob("*.zip"))), 1)
        self.assertEqual(page.site.calls, [self.DELETE])

    def test_a_send_that_fails_says_why_and_deletes_nothing(self):
        crew = self.crew(online=(ANNA,))

        def drive(dialog, page):
            dialog.guard.look()
            dialog.field.setText("Island Crew")
            dialog.first_button.click()
            crew.sender.fail(WORLD_ID, "Anna’s PC went offline. (code T14)")
            dialog.guard.poll()
            self.assertIn("Anna’s PC went offline", dialog.guard.status.text())
            self.assertTrue(dialog.first_button.isEnabled(), "Send the save first again, or Delete anyway")
            return accepted(dialog)

        page, _dialog = self.run_delete(crew, drive)
        self.assertEqual(page.site.calls, [])

    def test_a_running_world_has_delete_disabled_and_is_never_stopped(self):
        for status in ("running", "starting", "stopping"):
            page = FakePage(("web", dict(MINE, status=status, hostIsThisDevice=True)), self.crew(online=(ANNA,)))
            with patch.object(world_menu.DeleteWebDialog, "exec", lambda d: self.fail("no dialog")):
                WorldMenu(page).run("delete")
            self.assertEqual(page.site.calls, [])
            self.assertEqual(page.toasts[-1][1], world_menu.STOP_FIRST)
        dialog = world_menu.DeleteWebDialog(None, "Island Crew", self.ctx(self.crew(online=(ANNA,))), WORLD_ID,
                                            only_here=True, running=True)
        self.addCleanup(dialog.deleteLater)
        dialog.guard.look()
        dialog.field.setText("Island Crew")
        self.assertEqual(dialog.stop_first.text(), "Save and stop the world first.")
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertFalse(dialog.first_button.isEnabled())


# Leave world (invited) -------------------------------------------------------------------------------------
class LeaveWorld(Base):
    LEAVE = ("worlds/leave", {"worldId": WORLD_ID})

    def run_leave(self, page, drive):
        seen = {}

        def exec_(dialog):
            seen["dialog"] = dialog
            self.addCleanup(dialog.deleteLater)
            return drive(dialog)

        with patch.object(world_menu.LeaveDialog, "exec", exec_):
            WorldMenu(page).run("leave")
        return seen.get("dialog")

    def test_without_the_newest_save_it_just_leaves(self):
        page = FakePage(("web", FRIENDS), self.crew(worlds=()))
        self.assertIsNone(self.run_leave(page, lambda d: self.fail("nothing to lose: no question")))
        self.assertEqual(page.site.calls, [], "it waits for its Undo")
        later(page.ctx).go(later(page.ctx).entries[0])
        self.assertEqual(page.site.calls, [self.LEAVE])

    def test_with_a_pc_online_the_save_goes_first_and_the_leave_only_after_the_confirm(self):
        crew = self.crew(online=(ANNA,))
        site = FakeSite()
        page = FakePage(("web", FRIENDS), crew, self.leaves(crew, site))

        def drive(dialog):
            self.assertEqual(dialog.guard.warning.text(), "This PC has the newest save of Bence's Island. The saves on "
                             "this PC stay here.")
            self.assertFalse(dialog.confirm_button.isEnabled(), "still looking")
            self.assertTrue(dialog.without_button.isEnabled(), "but nobody has to wait for that")
            dialog.guard.look()
            self.assertEqual(dialog.confirm_button.text(), "Send the save, then leave")
            dialog.confirm_button.click()
            self.assertEqual(crew.sender.sent, [(WORLD_ID, ("dev-anna",))])
            dialog.guard.poll()
            self.assertEqual((accepted(dialog), page.site.calls), (Dialog.DialogCode.Rejected, []))
            crew.sender.confirm(WORLD_ID)
            dialog.guard.poll()
            return accepted(dialog)

        dialog = self.run_leave(page, drive)
        self.assertEqual(dialog.outcome, "sent")
        self.assertEqual(page.site.calls, [self.LEAVE])
        self.assertEqual(page.ctx.leaving.entries, {})

    def test_a_send_that_fails_in_the_dialog_offers_a_copy_and_the_leave(self):
        crew = self.crew(online=(ANNA,))
        page = FakePage(("web", FRIENDS), crew, self.leaves(crew, FakeSite()))

        def drive(dialog):
            dialog.guard.look()
            dialog.confirm_button.click()
            crew.sender.fail(WORLD_ID, "Anna’s PC went offline.")
            dialog.guard.poll()
            self.assertIn("Anna’s PC went offline.", dialog.guard.status.text())
            self.assertEqual(dialog.confirm_button.text(), "Keep a copy and leave")
            self.assertTrue(dialog.confirm_button.isEnabled())
            with patch.object(save_first, "copies_folder", lambda: self.out):
                dialog.confirm_button.click()
            self.assertTrue(wait_for(lambda: dialog.guard.state != "copying"))
            return accepted(dialog)

        dialog = self.run_leave(page, drive)
        self.assertEqual((dialog.outcome, page.site.calls), ("copied", [self.LEAVE]))
        self.assertEqual(len(list(self.out.glob("*.zip"))), 1)
        self.assertEqual(page.ctx.leaving.entries, {}, "nothing waits any more")

    def test_a_leave_from_before_still_waits_on_disk_and_goes_on_after_a_restart(self):
        crew, site, clock = self.crew(), FakeSite(), Clock()
        page = FakePage(("web", FRIENDS), crew, self.leaves(crew, site, clock))
        page.ctx.leaving.add("world", WORLD_ID, "Bence's Island", "Bence", [(WORLD_ID, "Bence's Island")])
        kept = self.kept()
        self.assertEqual([(item["kind"], item["id"], item["owner"]) for item in kept], [("world", WORLD_ID, "Bence")])
        self.assertFalse(list((self.folder / "state").glob("*.tmp")), "written in one step")

        # The world shows it, and its menu offers the way back.
        key, entry = page.ctx.leaving.for_world(WORLD_ID)
        self.assertEqual(save_guard.waiting_text(entry),
                         "Leaving · the save goes back when Bence or a crew PC is online")
        self.assertEqual(FakeWorlds(page.ctx).leaving_words(WORLD_ID)[0], save_guard.waiting_text(entry))
        self.assertEqual([item.text for item, _name in items(("web", FRIENDS), "", page.ctx)], ["Stay or leave…"])

        # Connect restarts: the leave is read back, and still nothing is left while nobody is online.
        again = self.leaves(crew, site, clock)
        self.assertEqual(list(again.entries), [key])
        for _ in range(3):
            again.tick()
            clock.at += save_guard.LOOK_EVERY
        self.assertEqual((crew.sender.sent, site.calls), ([], []))

        # Bence's PC comes online: the save is sent by itself, and only its confirm lets the leave out.
        crew.sender.transport.online.append(ANNA)
        again.tick()
        self.assertEqual(crew.sender.sent, [(WORLD_ID, ("dev-anna",))])
        self.assertEqual(again.state(key)[0], "sending")
        for _ in range(3):
            again.tick()
            clock.at += 5
        self.assertEqual(site.calls, [], "sent isn't confirmed: no leave yet")
        crew.sender.confirm(WORLD_ID)
        again.tick()
        again.tick()
        self.assertEqual(site.calls, [self.LEAVE])
        self.assertEqual((again.entries, self.kept()), ({}, []))
        self.assertTrue(self.package.exists(), "the save on this PC is never deleted by a leave")

    def test_stay_in_the_world_cancels_the_waiting_leave(self):
        crew, site, clock = self.crew(), FakeSite(), Clock()
        leaving = self.leaves(crew, site, clock)
        key = leaving.add("world", WORLD_ID, "Bence's Island", "Bence", [(WORLD_ID, "Bence's Island")])
        page = FakePage(("web", FRIENDS), crew, leaving)
        seen = {}

        def shown(dialog):
            seen["words"] = (dialog.heading.text(), dialog.detail.text(), dialog.cancel_button.text())
            self.addCleanup(dialog.deleteLater)
            dialog.cancel_button.click()
            return accepted(dialog)

        with patch.object(save_first.DecideDialog, "exec", shown), \
                patch.object(world_menu.LeaveDialog, "exec", lambda d: self.fail("it shows the waiting leave")):
            WorldMenu(page).run("leave")
        self.assertEqual(seen["words"], ("Leaving Bence's Island",
                                         "Leaving · the save goes back when Bence or a crew PC is online",
                                         "Stay in the world"))
        self.assertEqual((leaving.entries, self.kept()), ({}, []))
        self.assertFalse(leaving.cancel(key))
        crew.sender.transport.online.append(ANNA)
        for _ in range(4):
            leaving.tick()
            clock.at += save_guard.LOOK_EVERY
        self.assertEqual((crew.sender.sent, site.calls), ([], []), "cancelled: nothing is sent or left later")
        self.assertEqual(self.leaves(crew, site, clock).entries, {}, "and it stays cancelled after a restart")

    def test_a_failed_send_is_tried_again_later_and_says_why(self):
        crew, site, clock = self.crew(online=(ANNA,)), FakeSite(), Clock()
        changes = []
        leaving = self.leaves(crew, site, clock, on_change=lambda: changes.append(1))
        key = leaving.add("world", WORLD_ID, "Bence's Island", "Bence", [(WORLD_ID, "Bence's Island")])
        crew.sender.problem = "Sharever Network couldn’t offer the save. Try again in a moment. (code T14)"
        leaving.tick()
        self.assertEqual(leaving.state(key), ("waiting", crew.sender.problem))
        self.assertIn("code T14", leaving.words(key)[1])
        self.assertIn("tries again by itself", leaving.words(key)[1])
        crew.sender.problem = ""
        clock.at += save_guard.BACKOFF[0] - 1
        leaving.tick()
        self.assertEqual(crew.sender.sent, [], "not before its wait is over")
        clock.at += 1
        leaving.tick()
        self.assertEqual(len(crew.sender.sent), 1)
        crew.sender.fail(WORLD_ID, "Anna’s PC went offline.")   # the transfer broke off
        leaving.tick()
        self.assertEqual(leaving.state(key), ("waiting", "Anna’s PC went offline."))
        clock.at += save_guard.BACKOFF[0]
        leaving.tick()
        self.assertEqual(len(crew.sender.sent), 1, "the second failure waits longer than the first")
        clock.at += save_guard.BACKOFF[1] - save_guard.BACKOFF[0]
        crew.sender.states.clear()
        leaving.tick()
        self.assertEqual(len(crew.sender.sent), 2)
        clock.at += save_guard.CONFIRM_WAIT + 1   # offered, and nobody ever confirmed it
        leaving.tick()
        self.assertEqual(leaving.state(key), ("waiting", save_guard.NOT_CONFIRMED))
        self.assertEqual(site.calls, [], "three failed tries, and still in the world with the save here")
        self.assertIn(key, leaving.entries)
        self.assertTrue(changes, "the pages hear of each change")
        clock.at += save_guard.BACKOFF[2]
        crew.sender.states.clear()
        leaving.tick()
        crew.sender.confirm(WORLD_ID)
        leaving.tick()
        leaving.tick()
        self.assertEqual(site.calls, [self.LEAVE])

    def test_a_leave_sharever_app_refuses_stays_and_is_asked_again(self):
        crew, site, clock = self.crew(worlds=()), FakeSite(), Clock()
        left = []
        leaving = self.leaves(crew, site, clock, on_left=left.append)
        key = leaving.add("world", WORLD_ID, "Bence's Island", "Bence", [(WORLD_ID, "Bence's Island")])
        site.errors["worlds/leave"] = ["Connect couldn’t reach Sharever."]
        leaving.tick()
        self.assertEqual(leaving.state(key), ("waiting", "Connect couldn’t reach Sharever."))
        self.assertEqual(len(self.kept()), 1)
        leaving.tick()
        self.assertEqual(len(site.calls), 1)
        clock.at += save_guard.BACKOFF[0]
        leaving.tick()
        self.assertEqual(site.calls, [self.LEAVE, self.LEAVE])
        self.assertEqual([entry["id"] for entry in left], [WORLD_ID])
        self.assertEqual(self.kept(), [])

    def test_the_leave_never_goes_out_on_a_guess(self):
        crew, site, clock = self.crew(worlds=()), FakeSite(), Clock()
        leaving = self.leaves(crew, site, clock)
        key = leaving.add("world", WORLD_ID, "Bence's Island", "Bence", [(WORLD_ID, "Bence's Island")])
        crew.sender.recovered = False   # just restarted: the packages on disk aren't read back yet
        leaving.tick()
        crew.sender.recovered, crew.sender.finals = True, {WORLD_ID: True}   # its last save isn't packed yet
        leaving.tick()
        crew.sender.finals = {}
        crew.engine.run = SimpleNamespace(world=uuid.UUID(WORLD_ID).hex)   # it runs here: never stopped from here
        leaving.tick()
        self.assertEqual(leaving.state(key), ("waiting", save_guard.RUNNING_HERE))
        nobody = PendingLeaves(self.folder / "state" / "pending-leaves.json", lambda: None, site.call,
                               now=clock, account=lambda: "account-one")
        nobody.tick()   # hosting isn't up yet
        self.assertEqual(site.calls, [])
        crew.engine.run = None
        leaving.tick()
        self.assertEqual(site.calls, [self.LEAVE])

    def test_a_world_running_here_isnt_stopped_and_the_button_goes_to_it(self):
        crew = self.crew(online=(ANNA,))
        crew.engine.run = SimpleNamespace(world=uuid.UUID(WORLD_ID).hex)
        page = FakePage(("web", FRIENDS), crew, self.leaves(crew, FakeSite()))

        def drive(dialog):
            dialog.guard.look()
            self.assertEqual(dialog.stop_first.text(),
                             "Bence's Island is running on this PC. Save and stop it first, then leave.")
            said = [words for words in dialog.findChildren(QLabel) if words.text() == dialog.stop_first.text()]
            self.assertEqual(len(said), 1, "said once")
            self.assertEqual((dialog.confirm_button.text(), dialog.confirm_button.isEnabled()), ("Go to the world", True))
            self.assertTrue(dialog.without_button.isHidden())
            dialog.confirm_button.click()
            return accepted(dialog)

        opened = []
        with patch("sharever_connect.overlays.open_world", lambda _window, world_id: opened.append(world_id)):
            self.run_leave(page, drive)
        self.assertEqual(opened, [WORLD_ID])
        self.assertEqual((page.site.calls, crew.sender.sent, page.ctx.leaving.entries), ([], [], {}))

    def test_a_damaged_list_on_disk_is_read_as_far_as_it_is_sound(self):
        path = self.folder / "state" / "pending-leaves.json"
        path.parent.mkdir()
        path.write_text("{not json", encoding="utf-8")
        self.assertEqual(self.leaves(self.crew(), FakeSite()).entries, {})
        path.write_text(json.dumps({"version": 1, "leaves": [
            {"kind": "world", "id": WORLD_ID, "name": "A", "owner": "B", "worlds": [{"worldId": WORLD_ID}]},
            {"kind": "other", "id": "x"}, "junk", {"kind": "crew"}]}), encoding="utf-8")
        kept = self.leaves(self.crew(), FakeSite())
        self.assertEqual(list(kept.entries), [f"world:{WORLD_ID}"])
        self.assertTrue(kept.needs_player(f"world:{WORLD_ID}"), "it names no account: the player confirms it again")


# Leave crew ---------------------------------------------------------------------------------------------------
class LeaveCrew(Base):
    CREW = Crew(CREW_ID, "Friday crew", "member", (), ((WORLD_ID, "Island"), (SECOND_ID, "Ragnarok"),
                                                       (THIRD_ID, "Aberration")))
    LEAVE = ("crews/leave", {"crewId": CREW_ID})

    def run_leave(self, ctx, drive):
        seen = {}

        def exec_(dialog):
            seen["dialog"] = dialog
            self.addCleanup(dialog.deleteLater)
            return drive(dialog)

        view = FakeFriends(ctx)
        with patch.object(save_first.LeaveCrewDialog, "exec", exec_):
            view.leave(self.CREW)
        return view, seen.get("dialog")

    def test_without_a_newest_save_here_it_just_leaves(self):
        ctx = self.ctx(self.crew(worlds=()))
        view, dialog = self.run_leave(ctx, lambda d: self.fail("nothing to lose: no question"))
        self.assertEqual((dialog, view.left), (None, []))
        waiting, = later(ctx).entries
        self.assertEqual(len(waiting.refs), 4, "the crew and its three worlds go from the lists")
        later(ctx).go(waiting)
        self.assertEqual(view.left, [CREW_ID])
        self.assertEqual(view.held_back([(WORLD_ID, "Island")]), [], "asked again right before leaving")

    def test_every_world_with_its_newest_save_here_goes_back_before_the_leave(self):
        crew = self.crew(online=(ANNA,), worlds=(WORLD_ID, SECOND_ID))   # the third world's save isn't here
        site = FakeSite()
        ctx = self.ctx(crew, leaving=self.leaves(crew, site))

        def drive(dialog):
            self.assertEqual(dialog.guard.warning.text(), "This PC has the newest save of Island and Ragnarok. The saves "
                             "on this PC stay here.")
            self.assertEqual(dialog.detail.text(), "Island, Ragnarok and Aberration go from your list. You can join again with an "
                             "invite code.")
            dialog.guard.look()
            self.assertEqual(dialog.confirm_button.text(), "Send the save, then leave")
            dialog.confirm_button.click()
            self.assertEqual(sorted(world for world, _to in crew.sender.sent), sorted((WORLD_ID, SECOND_ID)))
            crew.sender.confirm(WORLD_ID)
            dialog.guard.poll()
            self.assertEqual(accepted(dialog), Dialog.DialogCode.Rejected, "one of two confirmed: not yet")
            self.assertIn("1 of 2 confirmed", dialog.guard.status.text())
            crew.sender.confirm(SECOND_ID)
            dialog.guard.poll()
            return accepted(dialog)

        view, dialog = self.run_leave(ctx, drive)
        self.assertEqual(dialog.outcome, "sent")
        self.assertEqual(view.left, [CREW_ID])
        self.assertEqual(ctx.leaving.entries, {})

    def test_with_nobody_online_one_press_keeps_the_copies_and_leaves(self):
        ctx = self.ctx(self.crew(worlds=(WORLD_ID, SECOND_ID)))

        def drive(dialog):
            dialog.guard.look()
            self.assertEqual(dialog.confirm_button.text(), "Keep a copy and leave")
            with patch.object(save_first, "copies_folder", lambda: self.out):
                dialog.confirm_button.click()
            self.assertTrue(wait_for(lambda: dialog.guard.state != "copying"))
            return accepted(dialog)

        view, _dialog = self.run_leave(ctx, drive)
        self.assertEqual((view.left, len(list(self.out.glob("*.zip")))), ([CREW_ID], 2))

    def test_a_crew_leave_from_before_still_waits_and_goes_on_after_a_restart(self):
        crew, site, clock = self.crew(worlds=(WORLD_ID, SECOND_ID)), FakeSite(), Clock()
        ctx = self.ctx(crew, leaving=self.leaves(crew, site, clock))
        ctx.leaving.add("crew", CREW_ID, "Friday crew", "", list(self.CREW.worlds))
        view = FakeFriends(ctx)
        kept = self.kept()
        self.assertEqual([(item["kind"], item["id"]) for item in kept], [("crew", CREW_ID)])
        self.assertEqual([world["worldId"] for world in kept[0]["worlds"]], [WORLD_ID, SECOND_ID, THIRD_ID])
        key = view.leaving_key(self.CREW)
        self.assertEqual(ctx.leaving.words(key)[0], "Leaving · the save goes back when a crew PC is online")

        again = self.leaves(crew, site, clock)   # after a restart
        again.tick()
        self.assertEqual((crew.sender.sent, site.calls), ([], []))
        crew.sender.transport.online.append(ANNA)
        clock.at += save_guard.LOOK_EVERY
        again.tick()
        self.assertEqual([world for world, _to in crew.sender.sent], [WORLD_ID])
        crew.sender.confirm(WORLD_ID)
        again.tick()
        again.tick()
        self.assertEqual([world for world, _to in crew.sender.sent], [WORLD_ID, SECOND_ID])
        self.assertEqual(site.calls, [], "one world's save is still only here")
        crew.sender.confirm(SECOND_ID)
        again.tick()
        again.tick()
        self.assertEqual(site.calls, [self.LEAVE])
        self.assertEqual(self.kept(), [])

    def test_stay_in_the_crew_cancels_the_waiting_leave(self):
        crew, site = self.crew(), FakeSite()
        leaving = self.leaves(crew, site)
        leaving.add("crew", CREW_ID, "Friday crew", "", list(self.CREW.worlds))
        ctx = self.ctx(crew, leaving=leaving)
        view = FakeFriends(ctx)
        with patch.object(save_first.DecideDialog, "exec", lambda d: Dialog.DialogCode.Rejected):
            view.leave(self.CREW)
        self.assertEqual(len(leaving.entries), 1, "Close keeps it waiting")
        seen = {}

        def shown(dialog):
            seen["stay"] = dialog.cancel_button.text()
            dialog.cancel_button.click()
            return accepted(dialog)

        with patch.object(save_first.DecideDialog, "exec", shown), \
                patch.object(save_first.LeaveCrewDialog, "exec", lambda d: self.fail("it shows the waiting leave")):
            view.leave(self.CREW)
        self.assertEqual(seen["stay"], "Stay in the crew")
        self.assertEqual((leaving.entries, self.kept(), view.left, site.calls), ({}, [], [], []))
        self.assertEqual(view.rendered, 1)

    def test_a_failed_send_for_a_crew_is_tried_again(self):
        crew, site, clock = self.crew(online=(ANNA,)), FakeSite(), Clock()
        leaving = self.leaves(crew, site, clock)
        key = leaving.add("crew", CREW_ID, "Friday crew", "", list(self.CREW.worlds))
        leaving.tick()
        crew.sender.fail(WORLD_ID, "The other PC has no room for the save.")
        leaving.tick()
        self.assertEqual(leaving.state(key), ("waiting", "The other PC has no room for the save."))
        clock.at += save_guard.BACKOFF[0]
        crew.sender.states.clear()
        leaving.tick()
        self.assertEqual(len(crew.sender.sent), 2)
        self.assertEqual(site.calls, [])
        crew.sender.confirm(WORLD_ID)
        leaving.tick()
        leaving.tick()
        self.assertEqual(site.calls, [self.LEAVE])


# The app's rules ----------------------------------------------------------------------------------------------
class Rules(Base):
    def dialogs(self):
        crew = self.crew(online=(ANNA,))
        ctx = self.ctx(crew)
        world = World(uuid.UUID(WORLD_ID).hex, "TheIsland", "Island Crew", "C:/x", studio=True, managed_epoch=2)
        made = [DeleteWorldDialog(None, world, only_here=True, ctx=ctx),
                world_menu.DeleteWebDialog(None, "Island Crew", ctx, WORLD_ID, only_here=True),
                world_menu.LeaveDialog(None, "<b>Island</b>", "<i>Bence</i>", ctx, WORLD_ID, guarded=True),
                save_first.LeaveCrewDialog(None, "<b>Crew</b>", "You can join again with an invite code.", ctx,
                                           [(WORLD_ID, "<b>Island</b>")]),
                save_first.StayDialog(None, "<b>Island</b>", "Leaving · the save goes back when <i>Bence</i> or a "
                                      "crew PC is online", "", "Stay in the world")]
        for dialog in made:
            self.addCleanup(dialog.deleteLater)
            if getattr(dialog, "guard", None) is not None:
                dialog.guard.look()
        return made

    def test_new_buttons_take_no_keyboard_focus_and_carry_an_icon_with_words(self):
        for dialog in self.dialogs():
            for first in filter(None, (getattr(dialog, "first_button", None), getattr(dialog, "without_button", None))):
                self.assertEqual(first.focusPolicy(), Qt.FocusPolicy.NoFocus)
                self.assertFalse(first.icon().isNull())
                self.assertTrue(first.text())

    def test_names_from_other_people_are_plain_text_and_nothing_is_tooltip_only(self):
        for dialog in self.dialogs():
            for item in dialog.findChildren(QLabel):
                if "<" in item.text():
                    self.assertEqual(item.textFormat(), Qt.TextFormat.PlainText, item.text())
            for control in dialog.findChildren(QPushButton):
                if control is dialog.close_x:
                    continue   # the × says Close, as every one does
                self.assertEqual(control.toolTip(), "", "what a button does is in its words")

    def test_the_words_never_say_we(self):
        words = [value for module in (save_first, save_guard) for value in vars(module).values()
                 if isinstance(value, str)]
        for dialog in self.dialogs():
            words += [item.text() for item in dialog.findChildren(QLabel)] + texts(dialog)
        words += [world_menu.DELETE_TEXT]
        for text in words:
            self.assertIsNone(re.search(r"\b(we|us|our)\b", text, re.IGNORECASE), text)

    def test_nothing_here_starts_stops_or_changes_a_world(self):
        import inspect
        for module in (save_first, save_guard):
            source = inspect.getsource(module)
            for word in ("save_and_stop", "worlds/request", "worlds/update", "worlds/delete", "request_world",
                         "claim_host", ".delete_world(", "rmtree", "os.remove"):
                self.assertNotIn(word, source, f"{module.__name__}: {word}")


if __name__ == "__main__":
    unittest.main()
