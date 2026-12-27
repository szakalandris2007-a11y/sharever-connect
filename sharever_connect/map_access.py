"""Can this PC's ARK play a world's map? (0.4.9)

Official maps come as Steam DLC of ARK: Survival Evolved, free (The Center, Ragnarok, Valguero, Crystal
Isles, Lost Island, Fjordur) or paid (Scorched Earth, Aberration, Extinction, Genesis Part 1 and 2). Steam
installs a DLC map's files (its own depot, listed with a "dlcappid" in ARK's appmanifest) only when the
account owns that DLC and it is turned on. So the local signal is the map's package in ARK's Content
folder, read only when Steam says ARK is fully installed. Anything less certain is "Can't check" and
never blocks anything. The dedicated server (Steam app 376030) has every official map for free: hosting
never needs the DLC.
"""

import logging
from pathlib import Path

from .ark_worlds import MAPS, _MAP_PACKAGES

log = logging.getLogger(__name__)

PAID = {"ScorchedEarth_P", "Aberration_P", "Extinction", "Genesis", "Gen2"}
HAS, MISSING, UNKNOWN = "has", "missing", "unknown"
FULLY_INSTALLED = 4      # Steam's StateFlags for an app that's installed and up to date


def map_title(map_id):
    entry = MAPS.get(map_id)
    return entry[0] if entry else (map_id or "this map")


def client_map(map_id, client_root=None, manifest=None):
    """HAS, MISSING or UNKNOWN: whether this PC's ARK has ``map_id``'s files. ``client_root`` is ARK's
    folder (None when ARK isn't found), ``manifest`` ARK's appmanifest state (dict) when known."""
    package = _MAP_PACKAGES.get(map_id)
    if package is None or client_root is None:
        return UNKNOWN
    if (Path(client_root) / "ShooterGame" / "Content" / package).is_file():
        return HAS
    try:
        installed = int((manifest or {}).get("stateflags", 0)) & FULLY_INSTALLED
    except (TypeError, ValueError):
        installed = 0
    return MISSING if installed else UNKNOWN


def find_client():
    """(ARK's folder, its appmanifest state) or (None, None). Reads files only. Also an ARK the player pointed at in
    Settings (Locate…): without those folders the check said "can't check" for the very ARK Settings showed."""
    from .game_discovery import ASE_CLIENT, discover, located, read_manifest
    clients = [item for item in discover(manual=located()).installations
               if item.kind == "client" and item.app_id == ASE_CLIENT]
    clients.sort(key=lambda item: item.branch != "public")
    if not clients:
        return None, None
    root = clients[0].root
    return root, read_manifest(root.parent.parent, ASE_CLIENT)


def map_problem(map_id, world_name, state):
    """The words before Join (or Start when this PC also plays), or "" when nothing needs saying."""
    title = map_title(map_id)
    if state == MISSING and map_id in PAID:
        return (f"{world_name} uses {title}, a paid ARK map this PC doesn’t have. Buy it on Steam to join. Hosting "
                "works without it.")
    if state == MISSING:
        return (f"{world_name} uses {title}, a free ARK map that isn’t installed here. Turn it on in Steam (ARK → "
                "Properties → DLC), let it download, then join.")
    return ""


def check_map(map_id, world_name, root_and_manifest=None):
    """(state, words) for ``map_id``, logged with a code: M30 has it, M31 missing, M32 can't check."""
    try:
        root, manifest = root_and_manifest if root_and_manifest is not None else find_client()
        state = client_map(map_id, root, manifest)
    except Exception:   # noqa: BLE001 - a check must never stop a join
        state = UNKNOWN
    code = {HAS: "M30", MISSING: "M31", UNKNOWN: "M32"}[state]
    log.info("Map check for %s (%s): %s (code %s)", map_id or "unknown map",
             "paid DLC" if map_id in PAID else "free", {HAS: "this PC's ARK has it", MISSING: "not on this PC",
                                                       UNKNOWN: "can't check"}[state], code)
    return state, map_problem(map_id, world_name, state)
