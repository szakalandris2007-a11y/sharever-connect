"""BattlEye, ARK's anti-cheat, as one switch among a world's settings (0.5.7).

It is no ARK setting but a start option: a world runs without BattlEye when ``-NoBattlEye`` is among its ``launch``
flags on sharever.app. New worlds start without it: only invited people reach a world, and BattlEye takes a PC that
is busy loading many mods for one that hangs ("You have been kicked by BattlEye. Reason 'Client not responding'",
25 Dec 2026, at mod 17 of 21). The board (views/settings_board) shows ``KEY`` like any other setting; it is never
sent among the settings.
"""

from .ark_catalog import Setting

KEY, FLAG = "@BattlEye", "-NoBattlEye"
HELP = ("On: ARK’s anti-cheat checks everyone who joins. It can kick people while many mods load.\n"
        "Off: no checks, and nobody is kicked by it.")
SETTING = Setting(KEY, "boolean", "", "", "BattlEye anti-cheat", "Server", "quick", HELP, "False", False)


def flags_of(launch):
    flags = launch.get("flags") if isinstance(launch, dict) else None
    return [flag for flag in flags if isinstance(flag, str)] if isinstance(flags, list) else []


def in_launch(launch):
    """Whether a world with these start options runs with BattlEye."""
    return FLAG.casefold() not in {flag.casefold() for flag in flags_of(launch)}


def launch_with(launch, on):
    """The world's start options with BattlEye on or off; every other option stays as it was."""
    kept = [flag for flag in flags_of(launch) if flag.casefold() != FLAG.casefold()]
    return {"branch": "public", "flags": kept if on else [*kept, FLAG]}
