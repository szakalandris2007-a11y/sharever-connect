"""A Worlds card's own button and its right-click menu (0.5.6).

The button is the world page's main button brought to the card: it opens the page and presses that button there,
so every check and question of a start is the same in both places. The menu holds the page's ⋯ menu and the ways
into its tabs."""

import logging

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QHBoxLayout

from ..components import button, icon, plain_tip
from ..popover import PopMenu
from .common import HOSTING
from .start_join import WORDS, words_for

log = logging.getLogger(__name__)

QUIET = ("Stop", "Leave", "Backups", "Open world")   # these stay on the world's page: a card only starts or joins
PARTS = (("People", "Users", "people"), ("Settings", "Settings", "settings"), ("Mods", "Puzzle", "mods"),
        ("Saves", "Save", "saves"))


def words(ctx, action):
    """The card's words for the world's main button, or "" when there is nothing to press now."""
    text = action.text() if action is not None else ""
    if not text or not action.isEnabled() or text.startswith(QUIET) or text.endswith("…") and text.startswith("Start"):
        return ""
    return words_for(ctx, text)


def page_of(ctx):
    views = getattr(getattr(ctx, "window", None), "views", None)
    page = views[HOSTING] if views else None
    return page if hasattr(page, "press_main") else None


def go(view, key, join=True):
    """Press the world's main button, on its page: what a start or a join asks for and its steps show there."""
    view.select(key)
    page = page_of(view.ctx)
    if page is None or page.key != key or page.cancels:
        return
    if page.is_live():
        # The page of a world running here has Live's own buttons in place of the main one, which is hidden: a card's
        # Join only opened the page (the owner, 25 Dec).
        can = getattr(getattr(page.card, "action", None), "isEnabled", lambda: False)()
    else:
        can = page.main.isEnabled() and not page.main.isHidden()
    if can:
        page.press_main(join)


def add_button(view, holder, box):
    """The one button at the foot of every card: start or join it, else open it (0.5.6: a card without one was shorter
    than the next). ``holder`` is the card's cell with its key and its unseen source button; its ``go`` is the start."""
    text = words(view.ctx, holder.action)
    holder.go = None
    leaving = holder.line.property("leaving")
    if leaving:
        from .save_first import DECIDE
        press = button(DECIDE, lambda: view.decide_leave(leaving), "secondary", "SignOut")
        press.setAccessibleName(f"{DECIDE}: {holder.title}")
    elif text:
        press = holder.go = button(text, lambda: go(view, holder.key), "primary",
                                   "Play" if text in (WORDS, "Start", "Join") else None)
        press.setAccessibleName(holder.action.accessibleName() or text)
    else:
        press = button("Open world", lambda: view.select(holder.key), "secondary")
        press.setAccessibleName(f"Open {holder.title}")
    press.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    foot = QHBoxLayout()
    foot.setContentsMargins(20, 2, 20, 0)
    foot.addWidget(press)
    foot.addStretch(1)
    box.addLayout(foot)


class _Card:
    """What the world page's menu needs to know, for a world whose page isn't open."""

    def __init__(self, view, holder):
        self.view, self.card, self.ctx = view, holder, view.ctx

    def window(self):
        return self.view.window()

    def worlds_view(self):
        return self.view

    def source(self):
        return getattr(self.card, "source", None)


def mine(source):
    """The player's own world: they invite to it."""
    kind, world = source
    return kind == "local" or world.get("role") in ("owner", None)


def open_tab(view, key, tab):
    view.select(key)
    page = page_of(view.ctx)
    if page is not None and page.key == key and tab in page.tabs_shown():
        page.show_tab(tab)


def menu_for(view, holder):
    """The right-click menu of a card: start, the page's parts, then what changes the world itself."""
    from . import world_menu
    menu = PopMenu(None, "worldCard")
    key, text = holder.key, words(view.ctx, holder.action)

    def add(name, picture, slot, tint="secondary"):
        action = menu.addAction(icon(picture, tint, 16), name)
        action.triggered.connect(lambda checked=False: slot())
        return action

    if text:
        add(text, "Play", lambda: go(view, key))
    if text == WORDS:
        add("Start without joining", "Play", lambda: go(view, key, join=False))
    page = page_of(view.ctx)
    shown = getattr(holder, "source", None) is not None and page is not None
    if shown:
        menu.addSeparator()
        for name, picture, tab in PARTS:
            if tab == "people" and mine(holder.source):
                name = "Invite friends"
            add(name, picture, lambda t=tab: open_tab(view, key, t))
    menu.addSeparator()
    badge = getattr(holder, "badge", None)
    if badge is not None:
        add("Change picture…", "edit", lambda: view.change_picture(key[1], badge))
    if shown:
        host = _Card(view, holder)
        actions = world_menu.WorldMenu(host)
        try:
            entries = world_menu.items(host.source(), actions.word(), view.ctx)
        except Exception:   # noqa: BLE001 - the rest of the menu still opens
            log.exception("A card's menu couldn't be filled")
            entries = ()
        for item, name in entries:
            if item.danger:
                menu.addSeparator()
            entry = add(item.text, item.icon, lambda n=name: actions.run(n),
                        "error" if item.danger and item.enabled else "secondary")
            entry.setEnabled(item.enabled)
            entry.setToolTip(plain_tip(item.why))
    return menu


def open_menu(view, holder, point):
    """The menu at the pointer (``point`` on the screen). One at a time; it goes when it has closed."""
    menu = menu_for(view, holder)
    window = view.window()
    menu.setParent(window)
    menu.hide()
    menu.closed.connect(menu.deleteLater)
    at = window.mapFromGlobal(point)
    menu.open(QRect(at, at + QPoint(0, 0)), align="left")
    view.card_menu = menu
    return menu
