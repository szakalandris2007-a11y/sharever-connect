"""Right before Join: look again, now, at what the world runs and what this PC has (0.5.6).

What the cards show can be minutes old: the list is read every 10 minutes, the host's report every 5, Steam's
versions every 15. A mod updated in between made "Ready to join" wrong. So Join asks all three again and waits a few
seconds for the answers. Without them it goes by what is known, as before: a check never blocks Join by itself.

Also the words for the mods that Steam or ARK still has to finish, for the world's card and the questions."""

import logging

from PySide6.QtCore import QEventLoop, Qt, QTimer
from PySide6.QtWidgets import QApplication

from ..client_mods import DOWNLOAD, INSTALL, REPAIR, UPDATE

log = logging.getLogger(__name__)
WAIT_MS = 7000


def look_again(ctx, world_id, wait=WAIT_MS):
    """True when the answers are in, False when Join goes by what was known. The window keeps painting; clicks
    wait, so Join can't be pressed twice."""
    model = getattr(ctx, "client_mods", None)
    ask = getattr(model, "look_for_join", None)
    if not callable(ask) or getattr(model, "through_steam", False) is not True:
        return False
    loop, answer = QEventLoop(), []

    def done():
        answer.append(True)
        loop.quit()

    if not ask(world_id, done):
        return False
    if not answer:
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(wait)
        QApplication.setOverrideCursor(Qt.CursorShape.BusyCursor)
        try:
            loop.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        finally:
            QApplication.restoreOverrideCursor()
            timer.stop()
    if not answer:
        log.warning("Join goes by an older look at the mods: no answer in time (code M72)")
    return bool(answer)


def waiting_words(steps, names):
    """(pill, sentence, detail, repair) for mods the player's Steam has but ARK can't use yet. ``steps`` have
    title, id, action and why; ``names(titles)`` joins titles. The first thing that has to happen comes first."""
    def of(*whys):
        return [step for step in steps if step.why in whys]

    def titles(found):
        return names([step.title or f"Mod {step.id}" for step in found])

    def count(found):
        return f"{len(found)} mod" + ("" if len(found) == 1 else "s")

    broken, loading, waiting = of(REPAIR), of(DOWNLOAD), of(INSTALL, "")
    if broken:
        it = "it" if len(broken) == 1 else "them"
        return (f"{count(broken)} to repair", f"ARK’s copy of {titles(broken)} is damaged. Repair removes it, and "
                                              f"ARK installs {it} again from Steam.", "", True)
    if loading:
        newer = [step for step in loading if step.action == UPDATE]
        if len(newer) == len(loading):
            what = f"Steam has a newer version of {titles(loading)}."
        else:
            what = f"Steam is still downloading {titles(loading)}."
        return (f"Steam has {count(loading)} to download", what + " You can see it under Downloads in Steam.",
                "If nothing moves there, open ARK: Steam finishes its mods first.", False)
    return (f"ARK has {count(waiting)} to install", f"Steam has {titles(waiting)}. Open ARK and wait in its main menu "
            "until it’s done.", "", False)
