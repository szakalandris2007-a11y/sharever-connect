"""Parts of Connect that a page loads at its first use. Python reads and builds them on the UI thread, so the first click
that needed one paid for it (opening the first world held the page for 15 ms, 0.5.6). A world's page is loaded with the
window; the rest comes one at a time while nothing moves. tests/test_code_ahead.py keeps the lists whole."""

import importlib
import logging

log = logging.getLogger("sharever_connect")

WITH_THE_WINDOW = ("views.world_people", "views.world_players", "views.world_host", "views.world_saves_tab",
                   "views.world_settings", "views.world_mods", "views.world_menu", "views.world_tabs")
WHILE_NOTHING_MOVES = (
    "views.world_creatures", "views.damaged_save", "views.home_continue", "views.local_lines", "views.mods_host",
    "views.mods_builder", "views.mods_community", "views.mods_interrupted", "views.guides", "views.tour",
    "views.welcome", "views.roadmap", "views.holiday", "views.mods_follow", "views.save_menu", "views.start_guard",
    "views.firewall_first", "views.world_privacy",
    "views.send_save", "views.handover_panel", "views.free_memory", "views.join_gate", "views.join_check",
    "views.mods_ready", "views.mod_strip", "views.mod_sheet", "views.mod_gallery", "views.mods_list",
    "views.mods_list_settings", "views.mods_get_all", "views.mods_browse", "views.mods_import", "views.mods_kinds",
    "views.mod_form", "views.collection_link", "views.copy_mods", "views.paste_window", "views.profiles_view",
    "views.quick_world", "list_pictures", "views.picture_picker", "views.world_share", "views.crew_delete", "views.account",
    "views.signin", "views.reports_view", "views.admin_reports", "account_settings", "account_calls", "mod_sync",
    "host_updates_qt", "crew_checkpoints", "found_saves", "save_tools", "profile_in_world", "report_client",
)


def load(names):
    for name in names:
        try:
            importlib.import_module(f"{__package__}.{name}")
        except Exception:   # noqa: BLE001 - the page that needs it says so itself
            log.warning("Loading %s ahead failed", name, exc_info=True)


def load_the_rest(owner, done, names=WHILE_NOTHING_MOVES):
    """The rest, one at a time, each while nothing moves and no mouse button is down; then ``done()``."""
    import shiboken6
    from PySide6.QtCore import QTimer
    from .frame_clock import when_hands_off
    left = list(names)

    def one():
        if not shiboken6.isValid(owner):
            return
        if not left:
            return done()
        load([left.pop(0)])
        QTimer.singleShot(10, owner, lambda: when_hands_off("code ahead", one))

    when_hands_off("code ahead", one)
