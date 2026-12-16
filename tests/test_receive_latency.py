"""While a crew save comes in, the UI thread is never blocked for 50 ms or more (0.4.9 hotspot): a measure of
the PC's speed, so it runs with the frame tests (strict in the PC's release gate, informational on GitHub)."""
import unittest

from tests import test_receive_smooth


class ReceiveLatencyTests(test_receive_smooth.SmoothReceiveTests):
    measures_latency = True


for _name in dir(test_receive_smooth.SmoothReceiveTests):
    if _name.startswith("test_") and _name != "test_the_ui_thread_is_never_blocked_and_no_busy_cursor":
        setattr(ReceiveLatencyTests, _name, None)


if __name__ == "__main__":
    unittest.main()
