"""One press that repairs what an error names, or takes the player to the only place that can (0.5.6).

An error used to say what to do and leave the player to find where. ``repair(ctx, words)`` gives the button for it:
(its words, what it does), or None where nothing helps but the words. Every error message and the card of a start that
failed ask here, so an error with the same cure gets the same button everywhere. It never stops, deletes or closes
anything by itself.
"""

import os
import re

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from ..ark_worlds import CHECK_TITLE


def windows_page(address):
    """Open a page of Windows' own settings."""
    return QDesktopServices.openUrl(QUrl(address))


def check_files(ctx):
    from .common import SETTINGS
    ctx.window.take_me_there(SETTINGS, f"setting:{CHECK_TITLE}")


def show_ark(ctx):
    from ..ark_join import show_ark as show
    show()


def go_online(ctx):
    from .web_worlds import go_online as online
    online(ctx)


# (what the error says, the button, what it does, on Windows only), the first that fits
CURES = (
    (re.compile(re.escape(CHECK_TITLE)), CHECK_TITLE, check_files, False),
    (re.compile(r"free (up )?(some )?(disk )?space|free up [\d.]+ [GM]B|isn’t enough (free )?space", re.I), "Free up space",
     lambda ctx: windows_page("ms-settings:storagesense"), True),
    (re.compile(r"Windows Firewall"), "Open Windows Firewall",
     lambda ctx: windows_page("windowsdefender://network/"), True),
    (re.compile(r"\bSign in (to Sharever )?(again|first)"), "Sign in", lambda ctx: ctx.window.request_signin(), False),
    (re.compile(r"\bClose ARK\b"), "Show ARK", show_ark, True),
    (re.compile(r"\bGo online (first|to)\b"), "Go online", go_online, False),
)


def repair(ctx, words):
    """(button, action) for an error's ``words``, or None."""
    if getattr(ctx, "window", None) is None:
        return None
    for says, button, act, windows in CURES:
        if says.search(words or "") and (os.name == "nt" or not windows):
            return button, lambda act=act: act(ctx)
    return None
