"""The Mods page's cards (0.5.6): a mod is a large picture, its name, who made it, two facts and Details. No description:
the owner, 25 Dec ("only a picture and a few facts: likes, size, who made it, category, whether it works").

The search, the pages and the reads are WorkshopResults' own. This is only how they look: the order in a short list
beside the search, one category at a time, and up to three cards a row. Everything else about a mod (its pictures, who
made it, your lists) is on its own sheet, which a press on the card opens."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor

from .. import workshop_search as ws
from ..components import plain_tip, set_shown
from ..mod_tags import shown_tags
from ..mod_warnings import warning_for
from ..theme import Select, SoftButton
from .mods_art import GAP, PictureCard, columns_for, side_for
from .workshop_results import BEST_MATCH, BLOCK, WorkshopResults

ORDERS = {"subscribed": "Popular", "trend": "Trending", "updated": "Updated", "newest": "New"}
PICTURE = 264          # what a card's picture is asked at; the card draws it as wide as itself
ADD, ADDED = "Add", "Added"
FIND = "Name, Steam link or ID"
NAME_LENGTH = 24       # of a world's name on a card's button


def card_facts(item):
    """"96% liked · 2.9 GB": how players voted on Steam and how big it is; without votes, "6.1M subs"."""
    liked = ws.shown_rating(item) or (f"{ws.shown_count(item.subscribers)} subs" if item.subscribers else "")
    return " · ".join(part for part in (liked, ws.shown_size(item.size)) if part)


def card_by(item):
    """"by Chris · Building": who made it and what kind of mod it is."""
    kinds = shown_tags(item.tags)
    return " · ".join(part for part in (f"by {item.author}" if item.author else "", kinds[0] if kinds else "") if part)


def in_worlds(names):
    """"In Ragnarok", or "In 2 of your worlds"; "" for none."""
    if not names:
        return ""
    name = names[0] if len(names[0]) <= NAME_LENGTH else names[0][:NAME_LENGTH - 1].rstrip() + "…"
    return f"In {name}" if len(names) == 1 else f"In {len(names)} of your worlds"


class Chip(SoftButton):
    """One category: white while it is on."""

    STYLES = {**SoftButton.STYLES, "glass": (17, 12, 8, "button")}

    def __init__(self, words, action):
        super().__init__(words, "glass")
        self.on = False
        self.setFixedHeight(34)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clicked.connect(lambda _checked=False: action())

    def colours(self):
        if self.on:
            white = QColor("#FFFFFF")
            return white, QColor("#EDEDED"), QColor("#DCDCDC"), None, None, QColor("#0B0B0C")
        return super().colours()

    def set_on(self, on):
        if on != self.on:
            self.on = on
            self.update()


class ModCard(PictureCard):
    """One mod: a press on its picture adds it, Details opens its sheet. ``worlds``: the names of your worlds it is
    in."""

    add = Signal(object)      # the WorkshopItem
    opened = Signal(object)
    world = Signal(object)    # never sent: the page's own Add asks where
    compact = False           # WorkshopResults remembers its own card's buttons by this

    def __init__(self, item, worlds=()):
        super().__init__(item.title, card_by(item), card_facts(item), lambda: self.opened.emit(self.item))
        self.item = item
        self.worlds = None
        self.warning = warning_for(item)
        if self.warning is not None:
            self.picture.set_tag((self.warning[0], "warning"))
            self.setToolTip(plain_tip(self.warning[1]))
            self.setAccessibleName(f"{self.accessibleName()}, {self.warning[0]}")
        self.picture.clicked.connect(lambda _checked=False: self.add.emit(self.item))
        self.set_worlds(worlds)

    def set_worlds(self, worlds):
        worlds = tuple(worlds)
        if worlds == self.worlds:
            return
        self.worlds = worlds
        self.button.setText(ADDED if worlds else ADD)
        self.button.set_done(ADDED if worlds else "")
        self.button.setToolTip(plain_tip(in_worlds(worlds)) if worlds else "")
        self.button.setAccessibleName(f"{self.item.title}: {in_worlds(worlds)}" if worlds else f"Add {self.item.title}")

    def set_in_list(self, _words):
        """Your lists are on the mod's sheet."""

    def set_installed(self, _installed):
        """So is whether this PC has it."""

    def show_picture(self, pixmap, fade=False):
        self.picture.set_picture(pixmap, fade)


class ModsGrid(WorkshopResults):
    """Browse on the Mods page. ``worlds_with(id)``: the names of your worlds that have the mod."""

    def __init__(self, worlds_with=None, **options):
        self.worlds_with = worlds_with or (lambda _mod_id: ())
        super().__init__(lambda _mod_id: False, browse=True, **options)
        self.side = PICTURE

    def build_browse(self, box):
        super().build_browse(box)
        box.setSpacing(14)
        for _host, grid in self.blocks:
            self.space(grid)
        self.blocks_box.setSpacing(GAP)
        self.field.setPlaceholderText(FIND)
        self.field.setAccessibleName(FIND)
        self.order = Select()
        self.order.setAccessibleName("Order")
        self.order.setPlaceholderText(BEST_MATCH)   # with words typed the best match comes first
        self.order.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.order.setFixedWidth(168)
        self.order.activated.connect(lambda index: self.pick_sort(self.order.itemData(index)))
        self.add_beside(self.order)

    def chip(self, words, action, tip=""):
        made = Chip(words, action)
        made.setAccessibleName(f"Show {words}")
        return made

    @staticmethod
    def mark(chip, on, words):
        chip.set_on(on)
        chip.setAccessibleName(f"Show {words}{', on' if on else ''}")

    def toggle_tag(self, tag):
        """One category at a time; the same one again shows all."""
        self.tags = () if self.tags == (tag,) else (tag,)
        self.restart()

    def update_controls(self):
        super().update_controls()
        self.sort_row.hide()
        if not hasattr(self, "order"):
            return   # still being made
        sorts = self.workshop.sorts()
        held = tuple(self.order.itemData(index) for index in range(self.order.count()))
        if held != tuple(sorts):
            self.order.clear()
            for key in sorts:
                self.order.addItem(ORDERS.get(key, key), key)
        typed = bool(ws.search_text(self.field.text()) or ws.pasted_id(self.field.text()))
        self.order.setCurrentIndex(-1 if typed or self.sort not in sorts else tuple(sorts).index(self.sort))
        self.order.setEnabled(bool(sorts) and not typed)
        set_shown(self.order, bool(sorts))

    # The cards ------------------------------------------------------------------------------------------------
    def make_card(self, item):
        card = ModCard(item, self.worlds_with(item.id))
        card.set_side(self.card_side())
        held = self.pictures.cached(item.id, self.side, self.devicePixelRatioF())
        if held is not None:
            card.show_picture(held)
            card.pictured = True
        card.add.connect(self.add.emit)
        card.opened.connect(self.opened.emit)
        self.card_ids[item.id] = card
        return card

    def refresh_added(self):
        super().refresh_added()
        for card in self.cards:
            card.set_worlds(self.worlds_with(card.item.id))

    def room(self):
        """The width the window gives the cards (a page that just narrowed is still wider than its window)."""
        width, scroll = self.width(), self._scroll
        page = scroll.widget() if scroll is not None else None
        return width - max(0, page.width() - scroll.viewport().width()) if page is not None else width

    def column_count(self):
        return columns_for(self.room())

    def card_side(self):
        return side_for(self.room(), self.columns or self.column_count())

    def fit_pictures(self):
        side = self.card_side()
        for card in self.cards:
            card.set_side(side)

    def check_columns(self):
        super().check_columns()
        self.fit_pictures()

    def place_cards(self):
        super().place_cards()
        self.fit_pictures()

    @staticmethod
    def space(grid):
        grid.setHorizontalSpacing(GAP)
        grid.setVerticalSpacing(GAP)

    def make_block(self):
        grid = super().make_block()
        self.space(grid)
        return grid

    def stretch_columns(self, grid):
        columns = self.columns or self.column_count()
        for column in range(BLOCK):
            grid.setColumnStretch(column, 1 if column < columns else 0)


__all__ = ["ModCard", "ModsGrid", "card_by", "card_facts", "in_worlds"]
