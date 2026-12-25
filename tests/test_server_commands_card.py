"""What the creator can do in a running world from its Live tab (Respawn now, Time of day, ARK commands): who sees it, when it is off and why, the questions it asks, and what it says
about an answer. The hosting jobs are fakes: nothing is sent anywhere."""

import unittest
import uuid
from dataclasses import replace
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QWidget

from sharever_connect import server_commands
from sharever_connect.ark_hosting import Phase
from sharever_connect.ark_worlds import World
from sharever_connect.components import Dialog
from sharever_connect.server_commands import Outcome, Result
from sharever_connect.views import server_commands as card_module
from sharever_connect.views.common import HOME, HOSTING, WORLDS
from tests import layout_fit, test_ui
from tests.test_ui import IDLE, LIVE

WEB = "6f1c3f8e-0000-4000-8000-000000000001"


class CardTests(test_ui.ScreenTests):
    locals().update({name: None for name in dir(test_ui.ScreenTests) if name.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.sent = []       # (command, done) of every command that would have gone out
        self.enterContext(patch.object(server_commands, "submit", self.submit))
        self.toasts = []

    def submit(self, hosting, command, done):
        self.sent.append((command, done))
        hosting.busy = True
        return True

    def answer(self, result, index=-1):
        self.hosting.busy = False
        self.sent[index][1](result)
        self.hosting.changed.emit()
        self.app.processEvents()

    def page(self, evidence=LIVE, worlds=None, width=1280, height=820):
        window = self.make(evidence)
        self.hosting.submit = lambda *a, **k: True
        self.hosting.engine.worlds = worlds if worlds is not None else {world.key: world for world in test_ui.WORLD_LIST}
        window.ctx.toast = lambda *a, **k: self.toasts.append(a)
        window.resize(width, height)
        window.open_view(HOSTING)
        self.observe(evidence)
        commands = window.views[HOSTING].commands
        commands.typed.set_expanded(True, animate=False)
        return window, commands

    def shown(self, window, card):
        seen = {part.isVisibleTo(window.views[HOSTING]) for part in (card.wipe, card.time, card.typed)}
        self.assertEqual(len(seen), 1, "all of it or nothing")
        return seen.pop()

    def web_world(self, window, role):
        """The running world is a web one, and sharever.app's list says ``role`` (None: not in it)."""
        key = uuid.UUID(WEB).hex
        self.hosting.engine.worlds = {key: World(key, "TheIsland", "Island Crew", "x", studio=True)}
        listed = [] if role is None else [{"worldId": WEB, "name": "Island Crew", "role": role}]
        with patch.object(window.views[WORLDS].web, "worlds", listed):
            self.observe(replace(LIVE, world=key))
            return window.views[HOSTING].commands.blocked()

    def test_only_the_creator_on_the_pc_that_runs_it(self):
        window, card = self.page()
        self.assertTrue(self.shown(window, card))   # a world that lives on this PC
        self.assertTrue(card.send.isEnabled())
        self.assertEqual(self.web_world(window, "owner"), (True, ""))
        self.assertEqual(self.web_world(window, None), (True, card_module.UNKNOWN_OWNER))
        self.assertFalse(card.send.isEnabled())
        for role in ("admin", "player", "crew"):
            self.assertFalse(self.web_world(window, role)[0])
            self.assertFalse(self.shown(window, card))
        self.observe(IDLE)
        self.assertFalse(self.shown(window, card))

    def test_off_with_a_reason_while_the_world_starts_stops_or_saves(self):
        window, card = self.page()
        for phase, words in ((Phase.RUNNING, "still starting"), (Phase.SAVING, "is saving"),
                             (Phase.STOPPING, "is stopping"), (Phase.ATTENTION, "isn’t answering")):
            with self.subTest(phase):
                self.observe(replace(LIVE, phase=phase))
                self.assertIn(words, card.note.text())
                self.assertFalse(any(control.isEnabled() for control in card.controls))
                card.line.setText("ListPlayers")
                card.send_typed()   # Enter that was already on its way
        self.hosting.busy = True
        self.observe(LIVE)
        self.assertEqual(card.note.text(), card_module.BUSY)
        self.assertEqual(self.sent, [])
        self.hosting.busy = False
        self.observe(LIVE)
        self.assertEqual(card.note.text(), "")
        self.assertTrue(card.note.isHidden())
        self.assertTrue(all(control.isEnabled() for control in card.controls))

    def test_the_wipe_asks_first_and_cancel_is_the_safe_choice(self):
        window, card = self.page()
        asked = []

        def ask(dialog):
            asked.append((dialog.heading.text(), dialog.detail.text(), dialog.cancel_button.isDefault()))
            return answer

        with patch.object(Dialog, "exec", ask):
            answer = Dialog.DialogCode.Rejected
            card.wipe.click()
            self.assertEqual(self.sent, [])
            answer = Dialog.DialogCode.Accepted
            card.wipe.click()
        self.assertEqual([command.text for command, _ in self.sent], ["DestroyWildDinos"])
        title, detail, safe = asked[0]
        self.assertTrue(safe)
        for words in ("wild creature", "Tamed ones stay", "come back over time", "saves the world first"):
            self.assertIn(words, detail)
        self.assertEqual(card.at.text.text(), card_module.SAVING_FIRST)
        self.assertIs(card.at, card.places[server_commands.Kind.WIPE], "said where it was pressed")
        self.assertFalse(card.wipe.isEnabled())
        self.answer(Result(Outcome.SILENT, saved=True))
        self.assertEqual(card.at.title.text(), "Sent")
        self.assertIn("doesn’t say whether it worked", card.at.text.text())
        self.assertIn("wild creatures should be gone", card.at.text.text())
        self.assertIn("saved right before", card.at.text.text())
        self.assertTrue(card.wipe.isEnabled())

    def test_a_world_that_stopped_while_the_question_was_open_gets_nothing(self):
        window, card = self.page()

        def ask(dialog):
            self.hosting.evidence = replace(LIVE, phase=Phase.STOPPING)
            return Dialog.DialogCode.Accepted

        with patch.object(Dialog, "exec", ask):
            card.wipe.click()
        self.assertEqual(self.sent, [])
        self.assertEqual(card.at.title.text(), "Not sent")

    def test_the_time_goes_out_checked_and_once(self):
        window, card = self.page()
        card.clock.setText("25:00")
        card.set_clock.click()
        self.assertEqual((card.at.title.text(), card.at.text.text()), ("Not sent", server_commands.BAD_TIME))
        card.clock.setText("8:30")
        card.clock.returnPressed.emit()
        card.clock.returnPressed.emit()
        card.set_clock.click()
        self.assertEqual([command.text for command, _ in self.sent], ["SetTimeOfDay 08:30"])

    def test_a_typed_command_and_its_answer_as_plain_text(self):
        window, card = self.page()
        card.line.setText("  ")
        card.line.returnPressed.emit()
        card.line.setText("cheat doexit")
        card.line.returnPressed.emit()
        self.assertEqual((card.at.title.text(), card.at.text.text()), ("Not sent", server_commands.USE_STOP))
        self.assertEqual(self.sent, [])
        self.assertEqual(card.line.text(), "cheat doexit", "a refused line stays to be corrected")
        card.line.setText("ListPlayers")
        card.line.returnPressed.emit()
        self.assertEqual(card.at.text.text(), card_module.SENDING)
        self.answer(Result(Outcome.ANSWERED, answer="0. <b>Anna</b>, 1", cut=True))
        self.assertEqual(card.at.title.text(), "Sent. ARK answered:")
        self.assertEqual(card.at.answer.text(), "0. <b>Anna</b>, 1")
        self.assertIs(card.at.answer.textFormat(), Qt.TextFormat.PlainText)
        self.assertIn("Only the start", card.at.text.text())
        self.assertEqual(card.line.text(), "")
        self.assertEqual(self.toasts, [])

    def test_a_long_paste_is_refused_never_cut(self):
        window, card = self.page()
        card.line.setText("ServerChat " + "x" * 300)
        card.send.click()
        self.assertEqual(card.at.text.text(), server_commands.ONE_LINE)

    def test_a_typed_destructive_command_asks_by_name(self):
        window, card = self.page()
        asked = []
        with patch.object(Dialog, "exec", lambda dialog: asked.append(dialog.detail.text())
                          or Dialog.DialogCode.Accepted):
            card.line.setText("cheat DestroyTribeIdDinos 1234")
            card.send.click()
        self.assertIn("DestroyTribeIdDinos can remove things", asked[0])
        self.assertIn("saves the world first", asked[0])
        self.answer(Result(Outcome.NOT_SAVED, problem="ARK didn’t confirm the save."))
        self.assertEqual(card.at.title.text(), "Not sent")
        self.assertIn("The command wasn’t sent", card.at.text.text())
        self.assertEqual(card.line.text(), "cheat DestroyTribeIdDinos 1234")

    def test_a_lost_answer_says_it_may_have_worked(self):
        window, card = self.page()
        card.clock.setText("08:00")
        card.set_clock.click()
        self.answer(Result(Outcome.LOST))
        self.assertEqual(card.at.title.text(), "No answer from ARK")
        self.assertIn("may have worked", card.at.text.text())
        self.assertEqual(len(self.sent), 1)

    def test_no_outcome_says_done(self):
        for command in (server_commands.wipe_wild_dinos(), server_commands.time_of_day("8:00"),
                        server_commands.typed("ListPlayers")):
            for outcome in Outcome:
                title, text = card_module.words(command, Result(outcome, problem="Why."))
                self.assertNotRegex(f"{title} {text}".lower(), r"\bdone\b|success")
                self.assertEqual(title.startswith("Sent"), outcome in (Outcome.ANSWERED, Outcome.SILENT))

    def test_the_world_ending_takes_the_answer_away(self):
        window, card = self.page()
        card.line.setText("ListPlayers")
        card.send.click()
        self.answer(Result(Outcome.ANSWERED, answer="0. Anna, 1"))
        self.observe(IDLE)
        self.assertEqual((card.at.answer.text(), card.at.title.text()), ("", ""))
        self.observe(LIVE)
        card.line.setText("ListPlayers")
        card.send.click()
        self.hosting.evidence = IDLE
        self.answer(Result(Outcome.LOST))   # the world ended while the command was out
        self.assertIsNone(card.sending)
        self.assertEqual(card.at.title.text(), "")
        self.assertEqual(self.toasts[-1][0], "No answer from ARK")

    def test_on_another_page_a_note_tells_without_arks_words(self):
        window, card = self.page()
        card.line.setText("ListPlayers")
        card.send.click()
        window.open_view(HOME)
        self.app.processEvents()
        self.answer(Result(Outcome.ANSWERED, answer="0. Anna, 1"))
        self.assertIn("Live tab", self.toasts[-1][1])
        self.assertNotIn("Anna", str(self.toasts))
        self.assertEqual(card.at.answer.text(), "0. Anna, 1")

    def test_an_answer_after_the_page_is_gone_is_left_alone(self):
        from sharever_connect.views.server_commands import ServerCommands
        window, _ = self.page()
        card = ServerCommands(window.ctx)
        card.refresh()
        card.line.setText("ListPlayers")
        card.send_typed()
        card.deleteLater()
        self.app.sendPostedEvents(card, QEvent.Type.DeferredDelete.value)
        self.answer(Result(Outcome.LOST))
        self.assertIsNone(card.sending)

    def test_nothing_is_cut_and_only_the_fields_take_tab(self):
        for width, height in ((1136, 600), (1360, 900)):
            window, card = self.page(width=width, height=height)
            card.say("Sent. ARK answered:", card_module.SILENT + card_module.LOOK[server_commands.Kind.WIPE], "x" * 400)
            for _ in range(5):
                self.app.processEvents()
            with self.subTest(width):
                card.typed.set_expanded(True, animate=False)
                self.app.processEvents()
                parts = (card.time, card.typed, window.views[HOSTING].hosting_view.respawn)
                self.assertEqual([layout_fit.problems(part) for part in parts], [[], [], []])
                stray = [w for part in parts for w in part.findChildren(QWidget) if w.focusPolicy() & Qt.FocusPolicy.TabFocus
                         and w not in (card.clock, card.line)]
                self.assertEqual(stray, [])
            self.retire(window)


if __name__ == "__main__":
    unittest.main()
