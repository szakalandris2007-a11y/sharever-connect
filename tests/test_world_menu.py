"""Worlds step 1: the world page's ⋯ menu (plan rev35, boards 21-23, 45). Fake worlds and a fake server only:
nothing here touches a real save or settings file."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect import save_guard
from sharever_connect.social import Crew
from sharever_connect.views.common import FRIENDS as FRIENDS_PAGE
from sharever_connect.ark_worlds import World
from sharever_connect.components import Dialog
from sharever_connect.views.undo import later, world_ref
from sharever_connect.views import world_menu
from sharever_connect.views.world_menu import WorldMenu, items

WORLD_ID = "0f8fad5b-d9cb-469f-a165-70867728950e"
MINE = {"worldId": WORLD_ID, "name": "Island Crew", "role": "owner", "status": "stopped", "revision": 7}
FRIENDS = {"worldId": WORLD_ID, "name": "Bence's Island", "role": "player", "status": "stopped",
           "ownerName": "Bence"}
CREW_MEMBER = dict(FRIENDS, crewName="Friday crew")


class FakeSocial:
    available = True

    def __init__(self, replies=None):
        self.calls, self.replies = [], replies or {}

    def call(self, path, body, then, action):
        self.calls.append((path, dict(body)))
        reply, error = self.replies.get(path, ({"ok": True}, None))
        then(reply, error, None)
        return True


def never_hosted():
    """What Connect keeps of a world this PC only ever joined: nothing. (Leave checks it, 0.5.0.)"""
    return SimpleNamespace(
        engine=SimpleNamespace(run=None, worlds={}, web_deleted=lambda w: False, _epoch_retired=lambda w, e: False),
        sender=SimpleNamespace(latest={}, packed={}, finals={}, folder="no-such-folder"), install=lambda: None,
        spawn=lambda work, done: done(work(), None))


class FakePage:
    def __init__(self, source, word="", social=None):
        self.toasts, self.opened, self.deleted, self.reloaded = [], [], [], []
        view = SimpleNamespace(delete_world=self.deleted.append,
                               web=SimpleNamespace(refresh=lambda load=False: self.reloaded.append(load)))
        self.view = view
        self.ctx = SimpleNamespace(social=social or FakeSocial(), toast=lambda *a: self.toasts.append(a),
                                   open_view=self.opened.append, crew=None)
        self.card = SimpleNamespace(inspect=("x", "", word))
        self._source = source

    def source(self):
        return self._source

    def worlds_view(self):
        return self.view

    def window(self):
        return None


def names(entries):
    return [(item.text, item.enabled, item.why) for item, _name in entries]


class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_your_world_not_running_running_and_a_friends_world(self):
        ctx = SimpleNamespace(crew=None)
        self.assertEqual(names(items(("web", MINE), "", ctx)),
                         [("Rename", True, ""), ("Delete world", True, "")])
        running = dict(MINE, status="running", hostIsThisDevice=True)
        self.assertEqual(names(items(("web", running), "", ctx))[-1],
                         ("Delete world", False, world_menu.STOP_FIRST))
        self.assertEqual(names(items(("web", FRIENDS), "", ctx)), [("Leave world", True, "")])
        ctx.social = SimpleNamespace(crews=(Crew("c-1", "Friday crew", "member", (), ((WORLD_ID, "Island"),)),))
        self.assertEqual(names(items(("web", CREW_MEMBER), "", ctx)),
                         [("Leave crew…", True, ""), ("Open Friday crew", True, "")])
        ctx.social.crews = (Crew("c-1", "Friday crew", "owner", (), ((WORLD_ID, "Island"),)),)
        self.assertEqual(names(items(("web", CREW_MEMBER), "", ctx)), [("Open Friday crew", True, "")], "your own crew")
        ctx.social.crews = ()
        self.assertEqual(names(items(("web", CREW_MEMBER), "", ctx)), [("Open Friday crew", True, "")], "not read yet")

    def test_the_crew_of_a_world_is_never_another_one_of_the_same_name(self):
        same = [Crew("c-1", "Friday crew", "member", (), ()), Crew("c-2", "Friday crew", "member", (), ())]
        ctx = SimpleNamespace(social=SimpleNamespace(crews=tuple(same)))
        self.assertIsNone(world_menu.crew_of(ctx, ("web", CREW_MEMBER)))
        self.assertIs(world_menu.crew_of(ctx, ("web", dict(CREW_MEMBER, crewId="C-2"))), same[1])
        ctx.social.crews = (same[0], Crew("c-2", "Friday crew", "member", (), ((WORLD_ID, "Island"),)))
        self.assertEqual(world_menu.crew_of(ctx, ("web", CREW_MEMBER)).crew_id, "c-2")

    def test_leave_crew_and_open_crew_go_to_that_crew(self):
        crew = Crew("c-1", "Friday crew", "member", (), ((WORLD_ID, "Island"),))
        page, done = FakePage(("web", CREW_MEMBER)), []
        page.ctx.social.crews = (crew,)
        friends = SimpleNamespace(leave=lambda crew, through: done.append((crew.crew_id, through)), show_crew=done.append)
        page.window = lambda: SimpleNamespace(views=[friends] * (FRIENDS_PAGE + 1))
        WorldMenu(page).run("leave_crew")
        self.assertEqual((done, page.opened), ([("c-1", True)], []), "the dialog opens right here")
        WorldMenu(page).run("crew")
        self.assertEqual((done[1:], page.opened), (["c-1"], [FRIENDS_PAGE]))

    def test_a_world_only_on_this_pc_cant_be_renamed_here(self):
        local = ("local", World("a" * 32, "TheIsland", "Mine", "C:/x"))
        entries = names(items(local, "", SimpleNamespace(crew=None)))
        self.assertEqual(entries[0], ("Rename", False, world_menu.LOCAL_RENAME))
        self.assertEqual(entries[-1], ("Delete world", True, ""))

    def test_rename_sends_the_new_name_at_the_worlds_revision(self):
        page = FakePage(("web", MINE))

        def accept(dialog):
            dialog.field.setText("  New   name ")
            return Dialog.DialogCode.Accepted

        with patch.object(world_menu.RenameDialog, "exec", accept):
            WorldMenu(page).run("rename")
        self.assertEqual(page.ctx.social.calls,
                         [("worlds/update", {"worldId": WORLD_ID, "expectedRevision": 7, "name": "New name"})])
        self.assertEqual(page.toasts[-1][0], "World renamed")

    def test_rename_without_a_revision_reads_it_first(self):
        social = FakeSocial({"worlds/get": ({"revision": 12}, None)})
        page = FakePage(("web", dict(MINE, revision=None)), social=social)
        with patch.object(world_menu.RenameDialog, "exec",
                          lambda d: d.field.setText("Other") or Dialog.DialogCode.Accepted):
            WorldMenu(page).run("rename")
        self.assertEqual([path for path, _ in social.calls], ["worlds/get", "worlds/update"])
        self.assertEqual(social.calls[1][1]["expectedRevision"], 12)

    def test_rename_keeps_to_what_sharever_app_takes(self):
        dialog = world_menu.RenameDialog(None, "Island")
        self.addCleanup(dialog.deleteLater)
        dialog.field.setText("x" * 80)
        self.assertEqual(len(dialog.field.text()), 60, "Sharever takes 60 characters")
        for bad in ("Left | Right", "Bell\x07here"):   # a tab just turns into a space
            dialog.field.setText(bad)
            self.assertFalse(dialog.confirm_button.isEnabled(), bad)
            self.assertFalse(dialog.problem.isHidden(), "it says why")
        dialog.field.setText("New Island")
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertTrue(dialog.problem.isHidden())
        page = FakePage(("web", MINE))
        with patch.object(world_menu.RenameDialog, "exec",
                          lambda d: d.field.setText("Left | Right") or Dialog.DialogCode.Accepted):
            WorldMenu(page).run("rename")
        self.assertEqual(page.ctx.social.calls, [], "a name Sharever refuses is never sent")

    def test_a_cancelled_dialog_sends_nothing(self):
        for name, dialog in (("rename", world_menu.RenameDialog), ("delete", world_menu.DeleteWebDialog)):
            page = FakePage(("web", MINE))
            with patch.object(dialog, "exec", lambda d: Dialog.DialogCode.Rejected):
                WorldMenu(page).run(name)
            self.assertEqual(page.ctx.social.calls, [], name)
        page = FakePage(("web", FRIENDS))
        with patch.object(world_menu.LeaveDialog, "exec", lambda d: Dialog.DialogCode.Rejected):
            WorldMenu(page).run("leave")
        self.assertEqual(page.ctx.social.calls, [])

    def test_delete_wants_the_name_typed_and_then_goes_back_to_worlds(self):
        page = FakePage(("web", MINE))
        with patch.object(world_menu.DeleteWebDialog, "exec",
                          lambda d: d.field.setText("Island Cr") or Dialog.DialogCode.Accepted):
            WorldMenu(page).run("delete")
        self.assertEqual(page.ctx.social.calls, [], "the name wasn't typed in full")
        seen = {}

        def typed(dialog):
            seen["enabled_before"] = dialog.confirm_button.isEnabled()
            dialog.field.setText("Island Crew")
            seen["enabled_after"] = dialog.confirm_button.isEnabled()
            seen["kind"] = dialog.confirm_button.property("kind")
            return Dialog.DialogCode.Accepted

        with patch.object(world_menu.DeleteWebDialog, "exec", typed):
            WorldMenu(page).run("delete")
        self.assertEqual(seen, {"enabled_before": False, "enabled_after": True, "kind": "danger"})
        self.assertEqual(page.ctx.social.calls,
                         [("worlds/delete", {"worldId": WORLD_ID, "confirmName": "Island Crew"})])
        from sharever_connect.views.common import WORLDS
        self.assertEqual((page.opened, page.reloaded), ([WORLDS], [True]))

    def test_a_running_world_is_never_deleted_or_stopped_from_here(self):
        for world, word in ((dict(MINE, status="running", hostIsThisDevice=True), ""),
                            (dict(MINE, status="starting"), ""), (dict(MINE, status="stopping"), "")):
            page = FakePage(("web", world), word)
            with patch.object(world_menu.DeleteWebDialog, "exec", lambda d: self.fail("no dialog")):
                WorldMenu(page).run("delete")
            self.assertEqual(page.ctx.social.calls, [])
            self.assertEqual(page.toasts[-1][1], world_menu.STOP_FIRST)
        local = ("local", World("b" * 32, "TheIsland", "Mine", "C:/x"))
        page = FakePage(local, "Running")
        WorldMenu(page).run("delete")
        self.assertEqual(page.deleted, [], "Connect's own Remove dialog isn't even opened")

    def test_a_world_only_on_this_pc_uses_its_own_remove_dialog(self):
        world = World("c" * 32, "TheIsland", "Mine", "C:/x")
        page = FakePage(("local", world))
        WorldMenu(page).run("delete")
        self.assertEqual(page.deleted, [world])
        self.assertEqual(page.ctx.social.calls, [])

    def test_leave_asks_then_leaves_and_a_crew_world_is_left_through_its_crew(self):
        from tests.test_b27_delete_leave import FakeCrew
        page = FakePage(("web", FRIENDS))
        page.ctx.crew = FakeCrew(worlds=())   # this PC never had a save of it
        with patch.object(world_menu.LeaveDialog, "exec", lambda d: self.fail("nothing to lose: no question")):
            WorldMenu(page).run("leave")
        waiting = later(page.ctx)
        self.assertEqual((page.ctx.social.calls, page.toasts[-1][0]), ([], "You left Bence's Island"))
        self.assertTrue(waiting.undo(waiting.entries[0]))
        WorldMenu(page).run("leave")
        waiting.go(waiting.entries[0])
        self.assertEqual(page.ctx.social.calls, [("worlds/leave", {"worldId": WORLD_ID})])
        self.assertTrue(waiting.hides(world_ref(WORLD_ID)), "a list that still names it doesn't bring it back")
        page, said = FakePage(("web", FRIENDS)), []   # hosting isn't up: nothing is known about its saves, and that is said

        def exec_(dialog):
            dialog.guard.look()
            said.append(dialog.guard.warning.text())
            dialog.accept()
            return Dialog.DialogCode.Accepted

        with patch.object(world_menu.LeaveDialog, "exec", exec_):
            WorldMenu(page).run("leave")
        self.assertEqual(said, [save_guard.CANT_CHECK])
        self.assertEqual(page.ctx.social.calls, [("worlds/leave", {"worldId": WORLD_ID})])
        page = FakePage(("web", CREW_MEMBER))
        with patch.object(world_menu.LeaveDialog, "exec", lambda d: self.fail("no dialog")):
            WorldMenu(page).run("leave")
        self.assertEqual(page.ctx.social.calls, [])

    def test_a_server_error_is_said_and_nothing_else_happens(self):
        social = FakeSocial({"worlds/delete": (None, "Connect couldn’t reach Sharever.")})
        page = FakePage(("web", MINE), social=social)
        with patch.object(world_menu.DeleteWebDialog, "exec",
                          lambda d: d.field.setText("Island Crew") or Dialog.DialogCode.Accepted):
            WorldMenu(page).run("delete")
        self.assertEqual(page.toasts[-1][:2], ("The world wasn’t deleted", "Connect couldn’t reach Sharever."))
        self.assertEqual((page.opened, page.reloaded), ([], []))

    def test_the_menu_module_never_stops_a_world(self):
        import inspect
        source = inspect.getsource(world_menu)
        for word in ("stop(", "save_and_stop", "worlds/request"):
            self.assertNotIn(word, source)


if __name__ == "__main__":
    unittest.main()
