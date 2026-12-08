"""A short drop of the link to Sharever (Connect checking it at start, a slow reply while a world starts)
isn't shown as "Reconnecting" or logged as a lost connection."""

import os
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from sharever_connect.device_session import Connection, ConnectionState
from sharever_connect.views.state import LOST_GRACE, DeviceModel


class DeviceGraceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def make(self):
        self.clock = [100.0]
        self.recorded = []
        self.session = SimpleNamespace(connection=Connection(ConnectionState.LOST), on_change=None,
                                       device_name="PC", account_display_name="Sam")
        model = DeviceModel(self.session, self.recorded.append, clock=lambda: self.clock[0])
        return model

    def set(self, model, state):
        self.session.connection = Connection(state)
        model._update(self.session.connection)

    def test_checking_at_start_is_not_a_lost_connection(self):
        model = self.make()
        self.set(model, ConnectionState.LOST)
        self.assertEqual(model.summary()[0], "Connecting…")
        self.assertEqual(model.summary()[2], "neutral")
        self.set(model, ConnectionState.CONNECTED)
        self.assertEqual(self.recorded, [ConnectionState.CONNECTED])

    def test_a_short_drop_keeps_showing_connected(self):
        model = self.make()
        self.set(model, ConnectionState.CONNECTED)
        self.set(model, ConnectionState.LOST)
        self.assertEqual(model.summary()[0], "Connected")
        self.clock[0] += LOST_GRACE + 1
        self.assertEqual(model.summary()[:3:2], ("Reconnecting", "warning"))
        self.set(model, ConnectionState.CONNECTED)
        self.set(model, ConnectionState.LOST)
        self.assertEqual(model.summary()[0], "Connected")   # a new drop gets its own grace


if __name__ == "__main__":
    unittest.main()
