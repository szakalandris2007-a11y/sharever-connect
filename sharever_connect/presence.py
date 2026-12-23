"""How friends see you (0.5.0, board M21): Online, Invisible or Offline.

Until 0.5.0 there were two choices, Online and Appear offline (contract 2.6 presence/set appearOffline). 0.5.0 adds
Invisible: friends see you as offline, but this PC still hosts, takes over and joins worlds as when online. Offline
stays what Appear offline always was: friends see you as offline and your PCs don't host or join.

The three modes are offered only while the heartbeat carries ``presenceMode`` (the site's sign that it takes
presence/set ``{"mode": …}``); an older site keeps the two-choice menu and ``appearOffline``. Whatever the mode,
``session.appear_offline`` is True only for Offline, so the hosting and joining checks that read it treat
Invisible as online.
"""

MODES = ("online", "invisible", "offline")
WORDS = {"online": "Online", "invisible": "Invisible", "offline": "Offline"}
# The footer under the name: the two-choice menu keeps its words (Appear offline).
LEGACY_WORDS = {"online": "Online", "offline": "Appear offline"}
DETAILS = {
    "online": "Friends see you and what you play.",
    "invisible": "You look offline to everyone. Hosting and joining still work.",
    "offline": "Friends see you as offline. Your PCs don’t host or join until you go online.",
}
TONES = {"online": "success", "invisible": "neutral", "offline": "neutral"}


def modes_live(session):
    """True while the heartbeat carries presenceMode: the three-choice menu."""
    return getattr(session, "presence_mode", None) in MODES


def current(session):
    """The mode now: presenceMode when the site sends it, else what appearOffline means ("offline" or
    "online")."""
    mode = getattr(session, "presence_mode", None)
    if mode in MODES:
        return mode
    return "offline" if getattr(session, "appear_offline", None) is True else "online"


def footer_word(session):
    mode = current(session)
    return WORDS[mode] if modes_live(session) else LEGACY_WORDS.get(mode, "Online")


def keep(session, mode):
    """What a presence/set answer means for this session until the next heartbeat says it again."""
    if mode not in MODES:
        return
    if modes_live(session):
        session.presence_mode = mode
    session.appear_offline = mode == "offline"
