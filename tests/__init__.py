"""Sharever Connect test suite; `python -m unittest` from the repository root runs it."""

import os

# The Games and News feed never goes to the network from tests.
os.environ.setdefault("SHAREVER_FEED_FETCH", "0")
