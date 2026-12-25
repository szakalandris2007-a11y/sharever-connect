"""Which Windows this is, without asking Windows' management service (WMI).

Python 3.12's platform module asks it for the version, and it can answer very late: the first press on Save diagnostics
held the whole window for 6 to 24 seconds (25 Dec, 5 of 12 runs). What is needed is known in this process already."""

import os
import socket
import sys


def windows_version():
    """("11", "10.0.26300", "AMD64"): the name's number, the full version and the processor."""
    ask = getattr(sys, "getwindowsversion", None)
    if ask is None:   # the tests elsewhere
        import platform
        return platform.release(), platform.version(), platform.machine()
    found = ask()
    release = "11" if found.major == 10 and found.build >= 22000 else str(found.major)
    machine = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE", "")
    return release, f"{found.major}.{found.minor}.{found.build}", machine


def computer_name():
    """This PC's own name, or "" when Windows doesn't say."""
    try:
        return socket.gethostname()
    except OSError:
        return ""
