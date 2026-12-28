"""Delete a world in one press (0.5.6): only while sharever.app keeps it for 7 days and its newest save is surely kept.
Then it can be brought back here and on every other PC of the account."""

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import save_guard, save_tools, social, world_trash
from sharever_connect.ark_worlds import World
from sharever_connect.command_journal import CommandJournal
from sharever_connect.components import Dialog
from sharever_connect.command_qt import CommandJobs
from sharever_connect.parity import TRASH
from sharever_connect.replication import ReplicaStore
from sharever_connect.save_guard import Newest
from sharever_connect.views import world_menu
from sharever_connect.views.moments import BUSY
from sharever_connect.views.undo import later, world_ref
from sharever_connect.views.worlds import WorldsView
from tests.test_deleted_worlds import UnavailableProtection

WORLD = "0f8fad5b-d9cb-469f-a165-70867728950e"
OTHER = "1f8fad5b-d9cb-469f-a165-70867728950e"
KEY = WORLD.replace("-", "")
NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
KEPT = {"worldId": WORLD, "name": "Island", "map": "TheIsland", "deletedAt": "2026-12-25T10:00:00Z",
        "restorableUntil": "2027-01-01T10:00:00Z"}


class Site:
    """SocialModel, as far as the trash asks it."""

    def __init__(self, live=True):
        self.features = SimpleNamespace(has=lambda name: live and name == "trash")
        self.calls, self.answers, self.who = [], {}, "one"

    def account(self):
        return self.who

    def call(self, path, body, then, action, **_more):
        self.calls.append((path, body))
        then(*self.answers.get(path, ({"worlds": [KEPT], "worldId": WORLD, "ok": True}, None, None)))
        return True


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def ctx(self, live=True, **more):
        self.toasts, self.back = [], []
        return SimpleNamespace(social=Site(live), toast=lambda *words: self.toasts.append(words), crew=None,
                               world_back=self.back.extend, **more)


class PackedSavesTests(unittest.TestCase):
    """28 Dec, 0.5.9: "Delete forever" said that it deletes the last copy, and the packed saves stayed on the PC."""

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.out, self.kept = self.root / "replicas-out", self.root / "replicas"
        for folder in (self.out / WORLD / "checkpoint", self.kept / WORLD, self.out / OTHER):
            folder.mkdir(parents=True)
            (folder / "a.sharever-world").write_bytes(b"x")
        (self.out / WORLD / "b.sharever-world").write_bytes(b"x")
        self.forgot = []
        self.sender = SimpleNamespace(folder=self.out, forget=self.forgot.append)
        self.crew = SimpleNamespace(engine=SimpleNamespace(run=None), starting=None, sender=self.sender,
                                    store=ReplicaStore(self.kept), spawn=lambda work, done: done(work(), None))

    def test_every_packed_save_of_that_world_goes_and_no_other(self):
        self.assertTrue(save_tools.forget_saves(self.crew, WORLD.upper()))
        self.assertEqual(self.forgot, [WORLD], "withdrawn in Sharever Network first")
        self.assertFalse((self.out / WORLD).exists() or (self.kept / WORLD).exists())
        self.assertTrue((self.out / OTHER / "a.sharever-world").is_file())
        self.assertTrue(save_tools.forget_saves(self.crew, WORLD), "nothing there any more is fine")

    def test_never_while_it_runs_or_starts_here(self):
        for part, value in (("engine", SimpleNamespace(run=SimpleNamespace(world=KEY))), ("starting", WORLD.upper())):
            with self.subTest(part), patch.object(self.crew, part, value):
                self.assertFalse(save_tools.forget_saves(self.crew, WORLD))
        self.assertFalse(save_tools.forget_saves(None, WORLD))
        self.assertTrue((self.out / WORLD / "b.sharever-world").is_file())
        self.assertEqual(self.forgot, [])

    def test_a_file_still_in_use_is_tried_again(self):
        real, turns = save_tools.shutil.rmtree, []

        def busy(folder):
            turns.append(folder)
            if len(turns) < 3:
                raise PermissionError("in use")
            real(folder)

        with patch.object(save_tools.shutil, "rmtree", busy):
            save_tools.forget_saves(self.crew, WORLD, sleep=lambda seconds: None)
        self.assertFalse((self.out / WORLD).exists() or (self.kept / WORLD).exists())

    def test_a_shortcut_to_another_place_is_left_alone(self):
        away = self.root / "away"
        away.mkdir()
        (away / "mine.txt").write_bytes(b"x")
        try:
            (self.out / WORLD / "link").symlink_to(away, target_is_directory=True)
        except OSError:
            self.skipTest("no links here")
        with self.assertLogs("sharever_connect.save_tools", "WARNING"):
            save_tools.forget_saves(self.crew, WORLD, sleep=lambda seconds: None)
        self.assertTrue((away / "mine.txt").is_file())
        self.assertTrue((self.out / WORLD / "b.sharever-world").is_file())

    def test_the_page_forgets_them_only_when_the_world_is_gone_for_good(self):
        world = World(KEY, "TheIsland", "Island", "x", studio=True)
        for last, deleted, expected in ((False, False, []), (True, False, [WORLD]), (False, True, [WORLD])):
            with self.subTest(last=last, deleted=deleted):
                asked = []
                hosting = SimpleNamespace(busy=False, active=lambda: False, purge_deleted=lambda _w: True,
                                          web_deleted=lambda _w: deleted)
                page = SimpleNamespace(ctx=SimpleNamespace(hosting=hosting, toast=lambda *_: None), window=lambda: None,
                                       forever_words=lambda _w: "", last_copy=lambda _w: last,
                                       problem=SimpleNamespace(hide=lambda: None), forget_saves=asked.append)
                with patch("sharever_connect.views.worlds.confirm", return_value=True):
                    WorldsView.delete_forever(page, world)
                self.assertEqual(asked, expected)

    def test_out_of_the_account_for_good_forgets_them_also_without_a_copy_in_the_list(self):
        for error, expected in ((None, [WORLD]), ("no answer", [])):
            with self.subTest(error=error):
                asked = []
                page = SimpleNamespace(ctx=SimpleNamespace(hosting=None, toast=lambda *_: None), window=lambda: None,
                                       trash=SimpleNamespace(purge=lambda row, then: then(error)),
                                       forget_saves=asked.append)
                with patch("sharever_connect.views.worlds.confirm", return_value=True):
                    WorldsView.purge_account(page, KEPT, None)
                self.assertEqual(asked, expected)


class TrashTests(Base):
    def test_only_a_plain_yes_counts(self):
        ctx = self.ctx(live=False)
        found = world_trash.trash(ctx)
        self.assertFalse(found.live or found.read(now=True))
        self.assertEqual((ctx.social.calls, found.rows()), ([], ()))
        self.assertFalse(world_trash.WorldTrash(SimpleNamespace()).live)

    def test_the_list_belongs_to_the_account_that_read_it(self):
        ctx = self.ctx()
        found = world_trash.trash(ctx)
        self.assertTrue(found.read())
        self.assertFalse(found.read(), "at most once a minute by itself")
        self.assertEqual(found.rows(), (KEPT,))
        ctx.social.who = "two"
        self.assertEqual(found.rows(), ())
        self.assertTrue(found.read(), "another account: at once")

    def test_bring_back_and_its_two_noes(self):
        ctx = self.ctx()
        found, said = world_trash.trash(ctx), []
        found.read()
        found.restore(KEPT, said.append)
        self.assertEqual((said, self.back, found.rows()), ([None], [WORLD], ()))
        for code, words, left in (("conflict", world_trash.FULL, (KEPT,)), ("not_found", world_trash.TOO_LATE, ())):
            found.read(now=True)
            ctx.social.answers["worlds/restore"] = (None, "no", code)
            found.restore(KEPT, said.append)
            self.assertEqual((said[-1], found.rows()), (words, left))
        self.assertEqual(self.back, [WORLD], "a no marks nothing")

    def test_gone_already_is_as_good_as_purged(self):
        ctx, said = self.ctx(), []
        ctx.social.answers["worlds/purge"] = (None, "no", "not_found")
        world_trash.trash(ctx).purge(KEPT, said.append)
        self.assertEqual(said, [None])

    def test_days_left(self):
        for until, days in ((timedelta(days=7), 7), (timedelta(days=6, hours=1), 7), (timedelta(minutes=5), 1),
                            (timedelta(minutes=-5), 1)):
            row = {"restorableUntil": (NOW + until).isoformat().replace("+00:00", "Z")}
            self.assertEqual(world_trash.days_left(row, NOW), days)
        self.assertIsNone(world_trash.days_left({"restorableUntil": "soon"}, NOW))

    def test_what_sharever_app_answers_is_read(self):
        self.assertEqual(set(TRASH), {"worlds/deleted", "worlds/restore", "worlds/purge"})
        self.assertTrue(social._SCHEMAS["worlds/deleted"].is_valid({"worlds": [KEPT]}))
        self.assertTrue(social._SCHEMAS["worlds/restore"].is_valid({"worldId": WORLD, "revision": 4}))
        self.assertTrue(social._SCHEMAS["worlds/delete"].is_valid({"ok": True, "restorableUntil": "2027-01-01T10:00:00Z"}))
        self.assertEqual(social.SocialClient.PROBES["trash"], ("worlds/deleted", {}))
        self.assertIn("worlds/deleted", social.SocialClient.ROUTES)


class DeleteTests(Base):
    def setUp(self):
        self.started, self.copies, self.hidden_ok = [], [], []
        self.blocked = ""
        self.hosting = SimpleNamespace(worlds=(), web_worlds=(), busy=False, active=lambda: False,
                                       delete_world=lambda key: self.copies.append(key) or True)

    def open(self, where, live=True, dialog=None):
        ctx = self.ctx(live, hosting=self.hosting,
                       deleting=SimpleNamespace(start=lambda *args: self.started.append(args) or ""))
        web = SimpleNamespace(site={WORLD: {"worldId": WORLD, "name": "Island now", "status": "stopped"}})
        self.asked = []

        def ask(shown):
            self.asked.append(shown)
            self.addCleanup(shown.deleteLater)
            return Dialog.DialogCode.Rejected

        with patch.object(world_menu, "decide_first", lambda ctx, worlds, then: then({WORLD: where} if where else {})), \
                patch.object(world_menu.DeleteWebDialog, "exec", ask):
            world_menu.delete_both(ctx, None, web, WORLD, "Island", lambda: self.blocked)
        return ctx

    def test_one_press_when_nothing_can_be_lost(self):
        for state in (save_guard.ELSEWHERE, save_guard.NONE, save_guard.HERE):
            with self.subTest(state):
                self.started.clear()
                ctx = self.open(Newest(state))
                self.assertEqual((self.asked, self.started), ([], []))
                self.assertEqual(self.toasts[-1][:2], ("Island now deleted", "You can bring it back for 7 days."))
                waiting = later(ctx)
                self.assertTrue(waiting.hides(world_ref(WORLD)))
                waiting.go(waiting.entries[0])
                world_id, key, name, _row, tell = self.started[0]
                self.assertEqual((world_id, key, name), (WORLD, KEY, "Island now"))
                tell("done", "")
                self.assertEqual((waiting.entries, waiting.hides(world_ref(WORLD))), ([], True))

    def test_the_question_stays_when_the_newest_save_may_be_lost(self):
        for where in (None, Newest(save_guard.UNSURE, save_guard.ONLY_COPY), Newest(save_guard.FORKED),
                      Newest(save_guard.PACKING, save_guard.READING)):
            with self.subTest(where):
                ctx = self.open(where)
                self.assertEqual((len(self.asked), later(ctx).entries, self.toasts), (1, [], []))
                self.assertEqual(self.asked[0].detail.text(), world_menu.DELETE_KEPT_TEXT)

    def test_the_question_stays_while_sharever_app_deletes_for_good(self):
        self.open(Newest(save_guard.ELSEWHERE), live=False)
        self.assertEqual(self.asked[0].detail.text(), world_menu.DELETE_ALL_TEXT)

    def test_a_no_or_a_world_that_started_since_brings_it_back(self):
        ctx = self.open(Newest(save_guard.ELSEWHERE))
        waiting = later(ctx)
        self.blocked = world_menu.STOP_FIRST
        waiting.go(waiting.entries[0])
        self.assertEqual((self.started, waiting.hides(world_ref(WORLD))), ([], False))
        self.assertEqual(self.toasts[-1], ("Island now wasn’t deleted", world_menu.STOP_FIRST, "warning"))
        self.blocked = ""
        ctx = self.open(Newest(save_guard.ELSEWHERE))
        waiting = later(ctx)
        waiting.go(waiting.entries[0])
        self.started[-1][4]("failed", "No.")
        self.assertEqual((self.toasts[-1][1], waiting.hides(world_ref(WORLD))), ("No.", False))

    def test_a_busy_connect_is_waited_for_and_not_for_ever(self):
        words, went, refused, owner = [BUSY, BUSY, ""], [], [], later(self.ctx())
        with patch.object(world_menu.QTimer, "singleShot", lambda ms, owner, run: run()):
            world_menu.once_free(owner, lambda: words.pop(0), lambda: went.append(True), refused.append)
            self.assertEqual((went, refused), ([True], []))
        world_menu.once_free(owner, lambda: BUSY, lambda: went.append(True), refused.append, until=0)
        self.assertEqual((went, refused), ([True], [BUSY]))


class ComesBackTests(Base):
    """A PC that heard the world was deleted hosts it again once sharever.app has it."""

    def setUp(self):
        from sharever_connect.ark_hosting import ArkHosting
        self.path = Path(self.enterContext(TemporaryDirectory())) / "commands.sqlite3"
        self.journal = CommandJournal(self.path, protection=UnavailableProtection())
        self.addCleanup(lambda: self.journal.close())
        self.journal.mark_deleted([{"worldId": WORLD, "deletedAt": "2026-12-25T10:00:00Z"}])
        self.engine = SimpleNamespace(_fence_lock=__import__("threading").Lock(), _web_deleted={}, _web_marked={})
        for name in ("mark_web_deleted", "unmark_web_deleted", "web_deleted"):
            setattr(self.engine, name, getattr(ArkHosting, name).__get__(self.engine))
        self.engine.mark_web_deleted(self.journal.deleted())
        self.redrawn = []
        self.commands = SimpleNamespace(journal=self.journal, hosting=SimpleNamespace(
            engine=self.engine, changed=SimpleNamespace(emit=lambda: self.redrawn.append(True))))

    def test_it_is_forgotten_for_good_also_after_a_restart(self):
        CommandJobs.world_back(self.commands, [WORLD.upper(), "another"])
        self.assertFalse(self.engine.web_deleted(WORLD))
        self.assertEqual((self.journal.deleted(), self.redrawn), ({}, [True]))
        self.journal.close()
        self.journal = CommandJournal(self.path, protection=UnavailableProtection())
        self.assertEqual(self.journal.deleted(), {})
        self.journal.mark_deleted([{"worldId": WORLD, "deletedAt": "2026-12-26T10:00:00Z"}])   # deleted once more
        self.assertEqual(self.journal.deleted(), {WORLD: "2026-12-26T10:00:00Z"})

    def test_a_list_asked_before_the_delete_says_nothing(self):
        CommandJobs.world_back(self.commands, [WORLD], asked_at=self.engine._web_marked[WORLD] - 1)
        self.assertTrue(self.engine.web_deleted(WORLD))
        self.assertEqual((len(self.journal.deleted()), self.redrawn), (1, []))
        CommandJobs.world_back(self.commands, [WORLD], asked_at=self.engine._web_marked[WORLD] + 1)
        self.assertFalse(self.engine.web_deleted(WORLD))


if __name__ == "__main__":
    unittest.main()
