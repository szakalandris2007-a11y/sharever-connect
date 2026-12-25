"""Joining a friend's world: sharever.app's short "not yet" is a calm wait, not a red error (0.3.9).

The state from the field: Test1's world runs (the site says running, canJoin is true), this PC joins,
and for the first seconds sharever.app answers the guest's network call with "forbidden" while netd
has no peers yet. That used to show red "Waiting for sharever.app to see the world running" at once.
"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect.local import Event
from sharever_connect.network_link import PROBLEMS, NetworkStatus, summarize
from sharever_connect.views import network as views

WORLD = "ea2be7cb-8e54-4330-93bb-650ae4854d58"


def field_status(code="forbidden", connected=False):
    """What netd and the supervisor report in that moment: a guest session, waiting for the host."""
    members = [{"name": "Test1", "state": "connected" if connected else "searching", "isHost": True,
                "worlds": [WORLD], "path": "direct" if connected else None}] if connected else []
    return summarize({"supervisor": {"state": "running", "worlds": [
                          {"worldId": WORLD, "role": "guest", "backendError": code}]},
                      "sessions": [{"worldId": WORLD, "role": "guest", "gameTraffic": "waiting_for_host"}],
                      "members": members})


class JoinWaitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def card(self, status, now=1000.0):
        evidence = SimpleNamespace(network=status)
        hosting = SimpleNamespace(evidence=evidence, joining=False, join_target=None, leave_friend=lambda: None)
        ctx = SimpleNamespace(hosting=hosting, diagnostics=MagicMock(), crew_worlds=None)
        card = views.VisitCard(ctx)
        self.addCleanup(card.deleteLater)
        return card, ctx

    def test_the_code_reaches_the_card_and_each_has_its_own_words(self):
        visit = field_status("forbidden").guest
        self.assertEqual(visit.backend_error, "forbidden")
        self.assertEqual(visit.problem, PROBLEMS["forbidden"])
        self.assertEqual(field_status("world_not_running").guest.problem, PROBLEMS["not_running"])
        self.assertIsNone(field_status(None).guest.backend_error)
        self.assertEqual(field_status("some text: with spaces").guest.backend_error, "backend")

    def test_not_allowed_is_said_at_once(self):
        # Since sharever.app 2.10, "forbidden" means this player isn't allowed in: no calm wait for that.
        card, ctx = self.card(field_status("forbidden"))
        with patch.object(views.time, "monotonic", return_value=1000.0):
            card.refresh()
        self.assertEqual(card.pill.text.text(), "Needs attention")
        self.assertIn("still invited", card.problem.text())

    def test_the_first_minute_is_a_calm_connecting(self):
        card, ctx = self.card(field_status("world_not_running"))
        with patch.object(views.time, "monotonic", return_value=1000.0):
            card.refresh()
        self.assertEqual(card.pill.text.text(), "Connecting…")
        self.assertFalse(card.problem.isVisibleTo(card))
        self.assertIn("usually under 30 seconds", card.meta.text())
        self.assertIn("10–30 seconds", card.meta.toolTip())
        self.assertTrue(card.now.grace.isActive())          # it looks again when the minute is up
        ctx.diagnostics.record.assert_called_once_with(Event.NETWORK_BACKEND, code="world_not_running", role="guest")

    def test_after_a_minute_it_says_what_is_wrong_and_what_to_do(self):
        card, ctx = self.card(field_status("world_not_running"))
        with patch.object(views.time, "monotonic", return_value=1000.0):
            card.refresh()
        with patch.object(views.time, "monotonic", return_value=1061.0):
            card.refresh()
        self.assertEqual(card.pill.text.text(), "Needs attention")
        self.assertTrue(card.problem.isVisibleTo(card))
        self.assertIn("leave and join again", card.problem.text())
        self.assertEqual(ctx.diagnostics.record.call_count, 1)   # the same answer is written once

    def test_once_linked_the_wait_is_over(self):
        card, ctx = self.card(field_status("forbidden"))
        with patch.object(views.time, "monotonic", return_value=1000.0):
            card.refresh()
        ctx.hosting.evidence.network = field_status(None, connected=True)
        with patch.object(views.time, "monotonic", return_value=1010.0):
            card.refresh()
        self.assertFalse(card.problem.isVisibleTo(card))
        self.assertNotIn("Getting the way in", card.meta.text())
        ctx.diagnostics.record.assert_called_with(Event.NETWORK_BACKEND, code="ok", role="guest")

    def test_a_waiting_guest_asks_the_site_again_sooner(self):
        from sharever_network import supervisor

        self.assertLess(supervisor.GUEST_WAIT_INTERVAL, supervisor.ERROR_INTERVAL)
        self.assertIn("forbidden", supervisor.GUEST_WAIT_CODES)

    def test_diagnostics_keep_only_the_code_and_role(self):
        import json
        import tempfile
        from pathlib import Path

        from sharever_connect.local import Diagnostics

        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        log = Diagnostics(folder / "connect.jsonl")
        log.record(Event.NETWORK_BACKEND, code="forbidden", role="guest")
        log.record(Event.NETWORK_BACKEND, code="<html>nope", role="someone")
        log.close()
        lines = [json.loads(line) for line in (folder / "connect.jsonl").read_text().splitlines()]
        self.assertEqual([(l["code"], l["role"]) for l in lines], [("forbidden", "guest"), ("unknown", None)])


if __name__ == "__main__":
    unittest.main()
