"""0.5.8: that the crew has a save is said only while sharever.app's list says so.

"Your crew has it" and "crew has a copy ✓" came from a note of the moment a crew PC confirmed the save. The note
stayed after that PC left the world, was removed, or took another save. Save copies now asks worlds/snapshots when it
opens; until the answer is here, and while sharever.app can't be reached, it says "had it" and when. The world's row
drops the claim at the next look that no longer lists the copy.

The real sender and log in temp folders; sharever.app and Sharever Network are fakes (tests.test_b27_leave_real)."""

import json
import shutil
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from sharever_connect import save_guard
from sharever_connect.crew_hosting import CREW_LOST_COPY, CrewHosting
from sharever_connect.handover_log import SEEN_EVERY, HandoverLog
from sharever_connect.social import SocialError
from sharever_connect.views import handover_panel
from sharever_connect.views.handover_panel import CANT_CHECK_NOW, CREW_LOST_TIP, HandoverDialog, had_words, has_words
from sharever_connect.views.web_worlds import WebWorlds
from tests import test_b27_leave_real as real   # as a module: its own tests don't run twice
from tests.test_b27_leave_real import ANNA, APP, ONE

SHA, OTHER = "a" * 64, "b" * 64


def row(sha256=SHA, role="crew_replica", epoch=4, at="2026-12-26T10:00:00Z", **more):
    return {"snapshotId": f"{role}-{at}", "role": role, "sha256": sha256, "sizeBytes": 1, "hostEpoch": epoch,
            "createdAt": at, **more}


SOURCE = row(role="source", deviceId="dev-this", ownedByYou=True, available=True)


class WhoHasItNow(unittest.TestCase):
    """save_guard.crew_copy_now: one reading of the list, for the dialog and for the world's row."""

    def test_a_crew_pc_that_still_counts(self):
        rows = [row(deviceId="DEV-ANNA", ownedByYou=False, available=True), SOURCE]
        self.assertEqual(save_guard.crew_copy_now(rows, SHA), (("dev-anna",), 0))
        self.assertEqual(save_guard.crew_copy_now(rows, SHA.upper()), (("dev-anna",), 0))

    def test_a_pc_that_left_or_has_another_save_has_nothing(self):
        rows = [row(deviceId="dev-anna", ownedByYou=False, available=False), SOURCE]
        self.assertEqual(save_guard.crew_copy_now(rows, SHA), ((), 0))

    def test_my_own_other_pc_is_not_the_crew(self):
        rows = [row(deviceId="dev-laptop", ownedByYou=True, available=True), SOURCE]
        self.assertEqual(save_guard.crew_copy_now(rows, SHA), ((), 1))

    def test_each_pc_once_and_an_older_site_without_ids(self):
        rows = [row(deviceId="dev-anna", ownedByYou=False), row(deviceId="dev-anna", ownedByYou=False),
                row(deviceId="dev-bence", ownedByYou=False), SOURCE]
        self.assertEqual(save_guard.crew_copy_now(rows, SHA), (("dev-anna", "dev-bence"), 0))
        self.assertEqual(save_guard.crew_copy_now([row(), SOURCE], SHA), (("",), 0))

    def test_nothing_is_said_when_it_cant_be_known(self):
        self.assertIsNone(save_guard.crew_copy_now(None, SHA), "sharever.app wasn't reached")
        self.assertIsNone(save_guard.crew_copy_now([SOURCE], ""))
        self.assertIsNone(save_guard.crew_copy_now([], SHA), "an empty list says nothing about this save")
        newer = row(OTHER, role="source", epoch=5, at="2026-12-26T12:00:00Z")
        self.assertIsNone(save_guard.crew_copy_now([newer, SOURCE], SHA),
                          "ten rows at most: the copies of a save that isn't the newest may be cut off")
        self.assertIsNone(save_guard.crew_copy_now([row(deviceId="dev-anna", ownedByYou=False)], SHA),
                          "without the save's own row the list may be cut off as well")
        self.assertEqual(save_guard.crew_copy_now([SOURCE], SHA), ((), 0), "the save is the newest, and nobody has it")


class TheNote(unittest.TestCase):
    """HandoverLog.confirmed keeps when a crew PC was last seen with the save."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.at = 5000.0
        self.file = self.root / "handover-log.json"

    def log(self):
        return HandoverLog(self.file, clock=lambda: self.at)

    def test_it_keeps_the_time_over_a_restart(self):
        log = self.log()
        log.keep_confirmed(ONE, SHA, theirs=True)
        self.at += 99
        log.keep_confirmed(ONE, SHA)
        self.assertEqual(log.confirmed[ONE], {"sha256": SHA, "theirs": True, "at": 5000.0})
        self.assertEqual(self.log().confirmed_at(ONE, SHA), 5000.0)
        log.keep_confirmed(ONE, OTHER)
        self.assertEqual(self.log().confirmed[ONE], {"sha256": OTHER, "theirs": False, "at": 5099.0})
        self.assertIs(self.log().confirmed_at(ONE, SHA), False, "nothing says a crew PC ever had that one")

    def test_a_later_look_moves_the_time_but_not_every_time(self):
        log = self.log()
        log.keep_confirmed(ONE, SHA)
        self.at += SEEN_EVERY - 1
        self.assertFalse(log.crew_seen(ONE, SHA), "not written every two minutes")
        self.at += 1
        self.assertFalse(log.crew_seen(ONE, OTHER), "another save: the note isn't about it")
        self.assertTrue(log.crew_seen(ONE, SHA))
        self.assertEqual(self.log().confirmed[ONE], {"sha256": SHA, "theirs": False, "at": 5000.0 + SEEN_EVERY})
        self.assertFalse(log.crew_seen("no-such-world", SHA))

    def test_a_note_of_0_5_7_has_no_time_and_still_reads(self):
        steps = [{"step": "offered", "at": 4000.0, "detail": ""}, {"step": "confirmed", "at": 4100.0, "detail": ""}]
        self.file.write_text(json.dumps({"version": 1, "confirmed": {ONE: {"sha256": SHA, "theirs": True}},
                                         "worlds": {ONE: {"sha256": SHA, "side": "host", "steps": steps}}}),
                             encoding="utf-8")
        log = self.log()
        self.assertEqual(log.confirmed[ONE], {"sha256": SHA, "theirs": True})
        self.assertEqual(log.confirmed_at(ONE, SHA), 4100.0, "its step still has the time")
        log.worlds.clear()
        self.assertIsNone(log.confirmed_at(ONE, SHA), "it had it, and nothing says when")
        self.assertTrue(log.crew_seen(ONE, SHA), "the first look since gives it one")
        self.assertEqual(log.confirmed_at(ONE, SHA), 5000.0)

    def test_a_time_that_isnt_a_number_is_left_out(self):
        self.file.write_text(json.dumps({"version": 1, "worlds": {},
                                         "confirmed": {ONE: {"sha256": SHA, "at": "yesterday"},
                                                       real.TWO: {"sha256": SHA, "at": True}}}), encoding="utf-8")
        self.assertEqual(self.log().confirmed, {ONE: {"sha256": SHA, "theirs": False},
                                                real.TWO: {"sha256": SHA, "theirs": False}})


class Words(unittest.TestCase):
    def test_an_old_note_never_says_has(self):
        now = datetime(2026, 12, 26, 18, 0).timestamp()
        self.assertEqual(had_words(datetime(2026, 12, 26, 15, 10).timestamp(), now), "your crew had it today, 15:10")
        self.assertEqual(had_words(datetime(2026, 12, 24, 9, 5).timestamp(), now), "your crew had it on Dec 24, 09:05")
        for unknown in (None, "soon", float("inf")):
            self.assertEqual(had_words(unknown, now), "your crew had it earlier")

    def test_who_has_it(self):
        names = {"dev-anna": "Anna", "dev-laptop": "Laptop"}
        self.assertEqual(has_words(("dev-anna",), names), "Anna’s PC has it ✓")
        self.assertEqual(has_words(("dev-anna", "dev-laptop"), names), "Anna’s PC and Laptop have it ✓")
        self.assertEqual(has_words(("dev-anna",)), "a crew PC has it ✓")
        self.assertEqual(has_words(("",)), "a crew PC has it ✓")
        self.assertEqual(has_words(("dev-anna", "dev-bence"), names), "2 crew PCs have it ✓", "one name isn't both")
        self.assertEqual(has_words(("a", "b", "c"), {"a": "A", "b": "B", "c": "C"}), "3 crew PCs have it ✓")


class Site:
    """sharever.app as a view asks it: the answer comes when the test says so."""

    def __init__(self, cloud):
        self.cloud, self.waiting, self.reached = cloud, [], True

    def call(self, path, body, then, _action="do that"):
        if not self.reached:
            return False
        self.waiting.append((path, body, then))
        return True

    def answer(self):
        waiting, self.waiting = self.waiting, []
        for path, body, then in waiting:
            try:
                reply = self.cloud.parity(path, body)
            except SocialError:
                then(None, "Connect couldn’t reach Sharever.", "network")
            else:
                then(reply, None, None)
        return len(waiting)


class Case(real.Base):
    def stopped_world(self, **crew_copy):
        """A world stopped here, its last save packed, listed by sharever.app, and confirmed by Anna's PC."""
        self.packed_world()
        self.sha = self.sender.latest[ONE]["sha256"]
        self.cloud.list_copy(ONE, self.sha, role="source", epoch=4, deviceId="dev-this", ownedByYou=True,
                             available=True)
        self.confirm(deviceId="dev-anna", ownedByYou=False, available=True, **crew_copy)
        self.crew_row = self.cloud.rows[ONE][-1]
        self.assertEqual(self.sender.copy_state(ONE), ("confirmed", ""))

    def row_words(self):
        """The line of the world's row and Details (CrewHosting.status on the PC that hosts it)."""
        return CrewHosting._host_status(self.crew, ONE, None)

    def dialog(self):
        self.site_now = Site(self.cloud)
        self.crew.hosts = lambda world_id: True
        self.crew.status = lambda world_id: self.row_words()
        self.crew.starting = None
        dialog = HandoverDialog(None, SimpleNamespace(crew=self.crew, toast=lambda *words: self.toasts.append(words)),
                                ONE, "Island", web=SimpleNamespace(worlds=[], social=self.site_now))
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.done, 0)
        dialog.show()
        for _ in range(4):
            APP.processEvents()
        return dialog


class SaveCopies(Case):
    def test_until_the_answer_is_here_it_says_had_and_when(self):
        self.stopped_world()
        self.assertIn("crew has a copy ✓", self.row_words())
        dialog = self.dialog()
        today = datetime.fromtimestamp(self.log.confirmed[ONE]["at"]).strftime("%H:%M")
        self.assertTrue(dialog.status.text().endswith(f" · your crew had it today, {today}"), dialog.status.text())
        self.assertFalse("✓" in dialog.status.text() or "has" in dialog.status.text(), dialog.status.text())
        self.assertEqual([path for path, _body, _then in self.site_now.waiting], ["worlds/snapshots"],
                         "asked as it opens, once")
        self.assertEqual(self.site_now.answer(), 1)
        self.assertTrue(dialog.status.text().endswith(" · a crew PC has it ✓"), dialog.status.text())
        self.assertTrue(dialog.status.text().startswith("Saved"))
        self.assertEqual(self.sender.copy_state(ONE), ("confirmed", ""))
        dialog.refresh()
        self.assertEqual(self.site_now.waiting, [], "not asked again every second")

    def test_it_names_the_pc_when_this_pc_knows_it(self):
        self.stopped_world()
        self.net.online, self.net.joined = [ANNA], lambda world_id: True
        dialog = self.dialog()
        self.site_now.answer()
        self.assertTrue(dialog.status.text().endswith(" · Anna’s PC has it ✓"), dialog.status.text())

    def test_no_name_is_looked_for_by_joining_the_network(self):
        self.stopped_world()
        self.net.online, self.net.joined = [ANNA], lambda world_id: False
        opened = []
        self.net.open_world = lambda *a, **k: opened.append(a) or True
        dialog = self.dialog()
        self.site_now.answer()
        self.assertTrue(dialog.status.text().endswith(" · a crew PC has it ✓"), dialog.status.text())
        self.assertEqual(opened, [])

    def test_a_crew_pc_that_no_longer_has_it(self):
        self.stopped_world()
        self.crew_row["available"] = False   # Anna left the world, or her PC took another save since
        dialog = self.dialog()
        self.assertIn("your crew had it today", dialog.status.text())
        self.site_now.answer()
        for _ in range(3):
            APP.processEvents()
        self.assertTrue(dialog.status.text().endswith(f" on this PC · {CREW_LOST_COPY}"), dialog.status.text())
        self.assertEqual(self.sender.copy_state(ONE), ("lost", ""))
        self.assertEqual(self.row_words(), dialog.status.text(), "the world's row says the same")
        self.assertFalse(dialog.tiles[2].done, "no check for what isn't true any more")
        self.assertNotIn("current", [r.state for r in dialog.step_rows if r.state], "nothing is on its way")
        self.assertNotIn("done", [r.state for r in dialog.step_rows if r.words.text() == "Your crew got it"])
        self.assertIn("Your crew got it", [r.words.text() for r in dialog.step_rows])
        self.assertEqual((dialog.why.isVisibleTo(dialog), dialog.why.text()), (True, CREW_LOST_TIP))
        self.assertTrue(dialog.send.isVisibleTo(dialog), "Send save to… is the way to give it again")
        self.assertEqual(self.toasts, [])

    def test_while_sharever_cant_be_reached_it_says_so_and_claims_nothing(self):
        self.stopped_world()
        self.cloud.down = True
        dialog = self.dialog()
        self.site_now.answer()
        text = dialog.status.text()
        self.assertIn(" · your crew had it today, ", text)
        self.assertTrue(text.endswith(f". {CANT_CHECK_NOW}"), text)
        self.assertNotIn("✓", text)
        self.assertEqual(self.sender.copy_state(ONE), ("confirmed", ""), "not knowing isn't losing")
        self.site_now.reached = False   # not even the call goes out
        dialog.asked_at -= handover_panel.ASK_AGAIN
        dialog.refresh()
        self.assertTrue(dialog.status.text().endswith(f". {CANT_CHECK_NOW}"), dialog.status.text())

    def test_an_answer_about_other_saves_isnt_taken_for_this_one(self):
        self.stopped_world()
        self.cloud.list_copy(ONE, OTHER, role="source", epoch=5, at="2026-12-27T10:00:00Z")   # someone went on
        dialog = self.dialog()
        self.site_now.answer()
        self.assertIn("your crew had it today", dialog.status.text())
        self.assertNotIn(CANT_CHECK_NOW, dialog.status.text())
        self.assertEqual(self.sender.copy_state(ONE), ("confirmed", ""))

    def test_after_a_restart_the_note_is_only_a_note(self):
        self.stopped_world()
        at = datetime(2026, 12, 24, 15, 10).timestamp()
        self.log.confirmed[ONE]["at"] = at
        self.log._save()
        self.start_connect()
        self.tick(4)
        self.assertEqual(self.sender.latest[ONE]["sha256"], self.sha)
        self.assertNotIn("✓", self.row_words())
        dialog = self.dialog()
        self.assertTrue(dialog.status.text().endswith(" · your crew had it on Dec 24, 15:10"), dialog.status.text())
        self.site_now.answer()
        self.assertTrue(dialog.status.text().endswith(" · a crew PC has it ✓"), dialog.status.text())
        self.assertGreater(self.log.confirmed[ONE]["at"], at, "seen there again: the note's time moves")

    def test_after_a_restart_a_copy_that_is_gone_is_not_mentioned(self):
        self.stopped_world()
        self.crew_row["available"] = False
        self.start_connect()
        self.tick(4)
        before = self.row_words()
        dialog = self.dialog()
        self.site_now.answer()
        self.assertEqual(dialog.status.text(), before, "the row's own words: saved here, the crew gets it with Start")
        self.assertNotIn("✓", before)

    def test_a_save_nobody_ever_confirmed_keeps_its_own_words(self):
        self.packed_world()
        self.cloud.list_copy(ONE, self.sender.latest[ONE]["sha256"], role="source", epoch=4, ownedByYou=True)
        before = self.row_words()
        dialog = self.dialog()
        self.assertEqual(dialog.status.text(), before)
        self.site_now.answer()
        self.assertEqual(dialog.status.text(), before)
        self.assertNotIn("had it", before)

    def test_a_closed_dialog_takes_no_answer(self):
        self.stopped_world()
        self.crew_row["available"] = False
        dialog = self.dialog()
        dialog.done(0)
        self.site_now.answer()
        self.assertEqual(self.sender.copy_state(ONE), ("confirmed", ""))

    def test_the_crews_side_asks_nothing(self):
        self.stopped_world()
        self.site_now = Site(self.cloud)
        self.crew.hosts, self.crew.starting = (lambda world_id: False), None
        self.crew.status = lambda world_id: "Latest save on this PC ✓"
        dialog = HandoverDialog(None, SimpleNamespace(crew=self.crew, toast=lambda *words: None), ONE, "Island",
                                web=SimpleNamespace(worlds=[], social=self.site_now))
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.done, 0)
        self.assertEqual((dialog.status.text(), self.site_now.waiting), ("Latest save on this PC ✓", []))


class TheWorldsRow(Case):
    """Worlds looks at the saves on their way every two minutes (WebWorlds.check_seeds): the same answer that once
    confirmed the copy now also takes the words back."""

    def look(self):
        view = SimpleNamespace(
            available=True, draw=lambda: None, by_id=lambda: {ONE: {"name": "Island"}},
            ctx=SimpleNamespace(crew=self.crew, toast=lambda *words: self.toasts.append(words)),
            social=SimpleNamespace(call=lambda path, body, then, _action: then(self.cloud.parity(path, body), None, None)
                                   or True))
        self.assertTrue(WebWorlds.check_seeds(view))

    def test_the_line_doesnt_outlive_the_copy(self):
        self.stopped_world()
        self.look()
        self.assertEqual((self.sender.copy_state(ONE), self.toasts), (("confirmed", ""), []), "still there: no news")
        self.crew_row["available"] = False
        self.look()
        self.assertEqual(self.sender.copy_state(ONE), ("lost", ""))
        self.assertTrue(self.row_words().endswith(f" on this PC · {CREW_LOST_COPY}"), self.row_words())
        self.assertEqual(self.toasts, [], "nothing to press: no toast for it")
        self.look()
        self.assertEqual(self.sender.copy_state(ONE), ("lost", ""))

    def test_a_copy_that_comes_back_is_said_again(self):
        self.stopped_world()
        self.crew_row["available"] = False
        self.look()
        self.crew_row["available"] = True
        self.look()
        self.assertEqual(self.sender.copy_state(ONE), ("confirmed", ""))
        self.assertEqual([words[0] for words in self.toasts], ["Your crew has the last save of Island ✓"])
        self.assertIn("crew has a copy ✓", self.row_words())

    def test_a_list_that_says_nothing_about_this_save_changes_nothing(self):
        self.stopped_world()
        self.cloud.rows[ONE] = [self.crew_row]   # as the fakes of older tests list it: no row of the save itself
        self.crew_row["available"] = False
        self.look()
        self.assertEqual(self.sender.copy_state(ONE), ("confirmed", ""))
        self.cloud.down = True
        view_error = SimpleNamespace(
            available=True, draw=lambda: None, by_id=lambda: {}, ctx=SimpleNamespace(crew=self.crew, toast=None),
            social=SimpleNamespace(call=lambda path, body, then, _action: then(None, "No connection.", "network") or True))
        WebWorlds.check_seeds(view_error)
        self.assertEqual(self.sender.copy_state(ONE), ("confirmed", ""))

    def test_a_look_that_still_finds_it_keeps_when(self):
        self.stopped_world()
        first = self.log.confirmed[ONE]["at"]
        self.log.clock = lambda: first + SEEN_EVERY + 1
        self.look()
        self.assertEqual(self.log.confirmed[ONE]["at"], first + SEEN_EVERY + 1)

    def test_send_save_starts_from_a_clean_note(self):
        self.stopped_world()
        self.crew_row["available"] = False
        self.look()
        self.assertEqual(self.sender.send_to(ONE, ()), "")
        self.assertEqual((self.sender.lost, self.sender.done), ({}, {}))
        self.assertNotIn(self.sender.copy_state(ONE)[0], ("confirmed", "lost"))


class OneTruth(unittest.TestCase):
    def test_a_step_says_what_happened_then(self):
        from sharever_connect.handover_log import STEP_WORDS
        self.assertEqual((handover_panel.PANEL_WORDS["confirmed"], STEP_WORDS["confirmed"]),
                         ("Your crew got it", "Your crew got it ✓"))
        package = Path(__file__).resolve().parents[1] / "sharever_connect"
        for path in sorted(package.rglob("*.py")):
            self.assertFalse('"Your crew has it' in path.read_text(encoding="utf-8"), path.name)

    def test_the_dialog_has_no_has_from_the_log_alone(self):
        source = (Path(__file__).resolve().parents[1] / "sharever_connect" / "views" / "handover_panel.py").read_text(
            encoding="utf-8")
        line = source[source.index("    def crew_line("):source.index("    # Showing ---")]
        self.assertEqual(line.count("has_words("), 1, "said in one place")
        self.assertLess(line.index("now is not None and now[0]"), line.index("has_words("),
                        "and only from sharever.app's answer")


if __name__ == "__main__":
    unittest.main()
