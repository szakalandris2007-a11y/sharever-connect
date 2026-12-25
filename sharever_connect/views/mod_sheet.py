"""A mod's details as a side sheet (board M02; 22 Dec, the owner: the old Details "is nothing", the Mods page has to
be much better than the Steam Workshop).

The sheet slides in from the right over the page it was opened from (Browse's cards, a list's rows, a Builder
pick, a world's Mods tab) and Esc, the mouse's back button, Close or a press beside it closes it. It shows only
what is known: a field the server didn't send is simply not there, never a placeholder.

- the picture, the name, who made it, its tags;
- its other pictures (mods/lookup's previews) as a strip of thumbnails, each opening large (mod_gallery); no strip
  and no gap for a mod without any;
- the facts: size, when Steam last changed it ("Up to date" when the copy on this PC is that one, else how many
  days ago), subscribers, the rating as stars with its votes, favourites;
- the summary, and Read more for the full Workshop text (mods/lookup, asked once off the UI thread as it opens);
- Needs: the mods it requires, whether each is on this PC or in a list of yours, and "Add with it", so Add to
  list and Add to world add them together;
- Known issues: what a recent Mod Doctor check said about it (remember_doctor) and what Connect's own mod notes
  say (mod_descriptor), with Check with Mod Doctor; nothing here costs an AI call;
- Settings: how many of its settings Connect can change;
- Add to list, Add to world, Open on Steam (Steam's own page) and Copy ID.

Every read (the lookup, the mod notes, the copy on this PC) runs off the UI thread. While the sheet slides, the
page under it is one still picture, so the slide never repaints the page."""

import logging
import threading
import time
from dataclasses import fields, replace
from pathlib import Path

from PySide6.QtCore import QAbstractAnimation, QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QApplication, QBoxLayout, QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import workshop_search as ws
from ..background import read_later
from ..components import (OneLine, Pill, SpillRow, Toggle, button, divider, label, motion_ms, plain_tip,
                          set_shown)
from ..mod_progress import size_words
from ..mod_tags import shown_tags
from ..mod_text import BULLETS, HEADING, PARAGRAPH, Block, clean_description, plain_text
from ..mods_ai import AI_SUMMARY, SUMMARY_PAUSED
from .mods_parts import ModTile, NoteLine, fill_pictures, plural, when
from ..painting import ends_painters

log = logging.getLogger("sharever.mod_sheet")

STEAM_PAGE = "https://steamcommunity.com/sharedfiles/filedetails/?id={id}"
WIDTH = 480              # the sheet's width; a narrower page gives it most of its width
STACK_BELOW = 420        # a sheet narrower than this has its name and pills under the picture, not beside it
PICTURE = 136            # the big picture (Steam sends 160 px: it stays sharp)
DOCTOR_FRESH_S = 24 * 3600   # a Doctor check this recent still speaks for a mod
MAX_NEEDS = 12
# The page under the sliding sheet is one still picture, taken once just after it opens (the first frame shows the
# live page under the same dim, so the click that opens it never waits for a picture) and used again as it closes. Its
# pixels are at most STILL_PIXELS (scaled down past that: dimmed under the sheet, nobody reads it); a page bigger
# than PLAIN_FROM device pixels (a 1440p or 4K window) slides over a plain dim instead, as even a scaled picture of it took
# longer than a frame (22 Dec review: a whole-page grab cost tens of ms at 4K, on open and again on close).
STILL_PIXELS = 1_000_000
PLAIN_FROM = 3_000_000
SLIDE = "step"           # the motion token the slide uses (230 ms, as a step arriving)
NOTHING_KNOWN = "Nothing is known about problems with it yet. A Mod Doctor rules check is free."
DOCTOR_CLEAN = "Mod Doctor found nothing on it {ago}. That is not a guarantee."
NOT_INSTALLED = "Not on this PC"


# What is shown ----------------------------------------------------------------------------------------------------
def merged(item, full):
    """``item`` with every field ``full`` (the lookup's item) knows; a field it lacks keeps ``item``'s."""
    if full is None:
        return item
    changes = {}
    for field in fields(item):
        value = getattr(full, field.name)
        if value not in (None, "", ()):
            changes[field.name] = value
    return replace(item, **changes)


def rating(item):
    """(score 0-1, votes or None) from Steam's voteScore, else from its up and down votes; None when neither."""
    up, down = getattr(item, "votes_up", None), getattr(item, "votes_down", None)
    votes = up + down if isinstance(up, int) and isinstance(down, int) else None
    score = getattr(item, "vote_score", None)
    if isinstance(score, float):
        return score, votes
    if votes:
        return up / votes, votes
    return None


def days_words(stamp, now=None):
    days = max(0, int(((now or time.time()) - stamp) // 86400))
    return "Updated today" if days == 0 else "Updated yesterday" if days == 1 else f"Updated {days} days ago"


def freshness(updated, here=None, now=None):
    """Under "Updated <date>": "Up to date" when the copy on this PC is Steam's newest (the same version as
    Connect's receipt says, or files written after Steam's update), else how long ago Steam changed it. ``here``
    is (installed at, same version or None) for a mod on this PC, None for one that isn't."""
    if not updated:
        return ""
    if here is not None:
        at, same = here
        if same is True or (same is None and at is not None and at >= updated):
            return "Up to date"
    return days_words(updated, now)


def fact_cells(item, here=None, now=None, disk=None):
    """[(value, caption, under)] for the facts row: only what the item really has. ``disk``: the bytes it takes
    unpacked, where that was measured on this PC (ClientModsModel.disk_size)."""
    cells = []
    size = ws.shown_size(item.size)
    if size:
        cells.append((size, "Size", f"{ws.shown_size(disk)} on disk" if disk else ""))
    if item.updated:
        day = when(item.updated)
        if day:
            cells.append((day, "Updated", freshness(item.updated, here, now)))
    if item.subscribers is not None:
        cells.append((ws.shown_count(item.subscribers), "Subscribers", ""))
    rated = rating(item)
    if rated is not None:
        score, votes = rated
        cells.append((("stars", score), "Rating", f"{votes:,} votes" if votes else ""))
    if item.favorites is not None:
        cells.append((ws.shown_count(item.favorites), "Favorites", ""))
    return cells


FACTS = ("Size", "Updated", "Subscribers", "Rating", "Favorites")   # the facts box's five cells, in this order


def short_date(stamp, now=None):
    """A date short enough for a facts cell: "Today", "2 Dec", or "Dec 2025" for another year."""
    from datetime import datetime, timezone
    try:
        moment = datetime.fromtimestamp(stamp, timezone.utc).astimezone()
    except (ValueError, OverflowError, OSError, TypeError):
        return ""
    today = (datetime.fromtimestamp(now, timezone.utc) if now else datetime.now(timezone.utc)).astimezone()
    if moment.date() == today.date():
        return "Today"
    from ..words import short_day
    return short_day(moment) if moment.year == today.year else f"{moment:%b} {moment.year}"


def short_ago(words):
    """freshness()'s words without "Updated" (the cell's own label says it), long spans in months and years:
    "Up to date", "today", "yesterday", "10 days ago", "3 months ago", "2 years ago"."""
    if not words.startswith("Updated "):
        return words
    rest = words[len("Updated "):]
    days = rest.split(" ", 1)[0]
    if not days.isdigit() or int(days) < 60:
        return rest
    days = int(days)
    if days < 730:
        return f"{days // 30} months ago"
    return f"{days // 365} years ago"


def shown_facts(item, here=None, now=None, disk=None):
    """{caption: (shown value, shown line under it, the whole of it for a tooltip)} for the facts box: fact_cells
    made short enough for five even cells (12.3K, "2 Dec", "10 days ago"). A fact the item lacks has no entry."""
    shown = {}
    for value, caption, under in fact_cells(item, here, now, disk):
        whole = size_words(item.size, disk) if caption == "Size" and under else ""
        if caption == "Updated":
            whole = f"{value} · {under}" if under else value
            value, under = short_date(item.updated, now) or value, short_ago(under)
            if value == "Today" and under == "today":
                under = ""
        elif caption == "Subscribers":
            whole = f"{item.subscribers:,} subscribers"
        elif caption == "Favorites":
            whole = f"{item.favorites:,} favorites"
        elif caption == "Rating" and under:
            votes = rating(item)[1]
            whole, under = under, f"{ws.shown_count(votes)} votes"
        shown[caption] = (value, under, whole)
    return shown


# What Connect knows without asking anyone -------------------------------------------------------------------------
def asset_facts(mod_id):
    """What Connect's own mod notes (mod_descriptor) say about ``mod_id``: {settings, requires, notes:
    [(chip words, text)]}, or {} when they don't describe it. Reads the files: off the UI thread."""
    from ..mod_descriptor import described, mods
    mod, info = mods().get(str(mod_id)), described().get(str(mod_id))
    if not isinstance(mod, dict):
        return {}
    notes = []
    rule = mod.get("loadOrderRule")
    if isinstance(rule, dict) and isinstance(rule.get("text"), str) and rule["text"].strip():
        notes.append(("Load order", rule["text"].strip()))
    if info is not None and info.in_game_note:
        notes.append(("In the game", info.in_game_note))
    requires = tuple(str(entry.get("workshopId")) for entry in mod.get("requires") or ()
                     if isinstance(entry, dict) and entry.get("workshopId"))
    names = {str(entry.get("workshopId")): str(entry.get("name") or "") for entry in mod.get("requires") or ()
             if isinstance(entry, dict) and entry.get("workshopId")}
    return {"settings": len(info.fields) if info is not None else 0, "requires": requires, "names": names,
            "notes": tuple(notes), "no_settings": info.no_settings if info is not None else ""}


_doctor = {}            # mod id -> (when, (Finding, ...)) from the newest Doctor answer that checked it
_doctor_lock = threading.Lock()


def remember_doctor(result, mods, now=None):
    """Keep what a Doctor answer said about each mod it checked (the Doctor calls this as an answer arrives)."""
    at = now or time.time()
    with _doctor_lock:
        for entry in mods or ():
            mod_id = getattr(entry, "id", entry)
            found = tuple(finding for finding in getattr(result, "findings", ()) if mod_id in finding.mod_ids
                          and finding.label not in ("no_known_issues", "unknown"))
            _doctor[str(mod_id)] = (at, found)


def doctor_findings(mod_id, now=None):
    """(checked at, findings) from a Doctor check of the last DOCTOR_FRESH_S, or None."""
    with _doctor_lock:
        known = _doctor.get(str(mod_id))
    if known is None or (now or time.time()) - known[0] > DOCTOR_FRESH_S:
        return None
    return known


def installed_here(client_mods, mod_id):
    """(the time its files on this PC were written, whether Connect's receipt has Steam's newest version or None)
    for ``mod_id``, or None. Reads ARK's Mods folder: off the UI thread."""
    from ..mods_api import workshop_id
    if client_mods is None or workshop_id(mod_id) is None:   # never part of a path unless it is a Workshop id
        return None
    try:
        engine = client_mods._engine() if callable(getattr(client_mods, "_engine", None)) else None
        folder = getattr(engine, "folder", None)
        at = None
        if folder is not None:
            try:
                at = (Path(folder) / f"{mod_id}.mod").stat().st_mtime
            except OSError:
                at = None
        same = None
        receipt = engine.receipt(mod_id) if engine is not None and hasattr(engine, "receipt") else None
        info = (getattr(client_mods, "details", None) or {}).get(mod_id)
        if isinstance(receipt, dict) and getattr(info, "version", None):
            same = receipt.get("version") == info.version
        return at, same
    except Exception as error:   # noqa: BLE001 - the copy on this PC is a nicety, never a failure
        log.info("The copy of a mod on this PC couldn't be read: %s", type(error).__name__)
        return None


class ModSubject:
    """Check with Mod Doctor from a mod's sheet: the mod and the mods it needs, as one list to check. Nothing of
    yours changes from here: a fix says to add the mod to a list first."""

    where = "list"
    blocked = "This check is for one mod. Add it to a list to fix things there."
    can_edit = False
    map_id = None

    def __init__(self, item, needs=()):
        from ..mods_api import ModEntry
        self.item = item
        self.mods = tuple(ModEntry(need.id, (need.title or "")[:120]) for need in needs if need.id != item.id) + (
            ModEntry(item.id, (item.title or "")[:120]),)

    @property
    def name(self):
        return self.item.title or f"Mod {self.item.id}"

    def apply(self, owner, mods, done):
        done(self.blocked, "")


# What the sheet can do --------------------------------------------------------------------------------------------
class SheetActions:
    """What the page that opens the sheet lets it do. A missing action hides its button.

    add_to_list(item, needs) / add_to_world(item, needs) / doctor(item, needs): ``needs`` the WorkshopItems the
    player kept "Add with it" on. in_lists(id) -> your lists' names holding it; installed(id) -> on this PC."""

    def __init__(self, *, add_to_list=None, add_to_world=None, doctor=None, in_lists=None, installed=None,
                 client_mods=None, workshop=None, pictures=None, toast=None, describer=None):
        self.describer = describer   # mods_ai.Describer: the AI summary; None shows only the original text
        self.add_to_list, self.add_to_world, self.doctor = add_to_list, add_to_world, doctor
        self.in_lists = in_lists or (lambda _mod_id: [])
        self.installed = installed or (lambda _mod_id: False)
        self.client_mods, self.workshop, self.pictures = client_mods, workshop, pictures
        self.toast = toast


def host_for(anchor):
    """What the sheet covers: the page's scroll area (the page and not the sidebar), else the window."""
    widget = anchor
    while widget is not None and not isinstance(widget, QScrollArea):
        widget = widget.parentWidget()
    return widget if widget is not None else anchor.window()


def mods_view(ctx):
    """The Mods page (it lends a sheet opened elsewhere its Add to list, Add to world and Mod Doctor), or None."""
    views = getattr(getattr(ctx, "window", None), "views", None) or ()
    return next((view for view in views if callable(getattr(view, "sheet_actions", None))), None)


def open_for(anchor, item, ctx=None):
    """A mod's details sheet over ``anchor``'s page, from outside the Mods page (a world's Mods tab): with the
    Mods page's actions when it is there, else only what this PC knows."""
    view = mods_view(ctx)
    if view is not None:
        actions = view.sheet_actions()
    else:
        from .. import mod_pictures
        client_mods = getattr(ctx, "client_mods", None)
        actions = SheetActions(installed=lambda mod_id: any(entry[0] == mod_id for entry in getattr(
            client_mods, "inventory", None) or ()), client_mods=client_mods, pictures=mod_pictures.shared(),
            toast=getattr(ctx, "toast", None))
    return ModSheet.show_over(anchor, item, actions)


class Stars(QWidget):
    """Five stars, filled to ``score`` (0-1) by halves, in the warning gold."""

    SIZE = 12   # a star's side with room for all five; smaller in a narrower cell, never cut
    GAP = 2

    def __init__(self, score):
        super().__init__()
        self.score = max(0.0, min(1.0, float(score)))
        self.halves = round(self.score * 10)
        self.setFixedHeight(self.SIZE)
        self.setMaximumWidth(5 * self.SIZE + 4 * self.GAP)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(f"{self.halves / 2:g} of 5 stars")

    def sizeHint(self):   # noqa: N802
        return QSize(5 * self.SIZE + 4 * self.GAP, self.SIZE)

    def minimumSizeHint(self):   # noqa: N802
        return QSize(0, self.SIZE)

    def side(self):
        """A star's side at this width."""
        return max(1.0, min(float(self.SIZE), (self.width() - 4 * self.GAP) / 5))

    @staticmethod
    def star(x, size):
        import math
        path = QPainterPath()
        middle, outer, inner = QPointF(x + size / 2, size / 2), size / 2, size / 4.6
        for point in range(10):
            radius = outer if point % 2 == 0 else inner
            angle = -math.pi / 2 + point * math.pi / 5
            spot = QPointF(middle.x() + radius * math.cos(angle), middle.y() + radius * math.sin(angle))
            path.lineTo(spot) if point else path.moveTo(spot)
        path.closeSubpath()
        return path

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        from .mods_parts import tint
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        gold, empty = tint("warning"), QColor(255, 255, 255, 46)
        side = self.side()
        painter.translate(0, (self.height() - side) / 2)
        for index in range(5):
            x = index * (side + self.GAP)
            path = self.star(x, side)
            painter.fillPath(path, empty)
            filled = max(0, min(2, self.halves - 2 * index))
            if filled:
                painter.save()
                painter.setClipRect(QRectF(x, 0, side * filled / 2, side))
                painter.fillPath(path, gold)
                painter.restore()


class Panel(QFrame):
    """The sheet's card: the dialogs' near-black, a hairline on its left edge."""

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        from ..theme import color
        painter = QPainter(self)
        painter.fillRect(self.rect(), color("dialog"))
        painter.setPen(QPen(color("dialogBorder"), 1))
        painter.drawLine(0, 0, 0, self.height())


def eyebrow(words):
    return label(words.upper(), "eyebrow")


def chip(words):
    widget = label(words, "chip")
    widget.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return widget


class AboutText(QWidget):
    """A mod's description as mod_text's blocks: bold short headings, paragraphs with room between them, and
    bullet lines. Every line is its own PlainText label (other people's text is never markup), and no link in
    it can be pressed. ``text()`` is all of it as plain text."""

    def __init__(self, blocks):
        super().__init__()
        self.blocks = list(blocks)
        self.labels = []
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        for index, block in enumerate(self.blocks):
            if block.kind == HEADING:
                if index:
                    column.addSpacing(6)
                column.addWidget(self.words(block.text, "row-title"))
            elif block.kind == BULLETS:
                rows = QVBoxLayout()
                rows.setSpacing(4)
                for item in block.items:
                    row = QHBoxLayout()
                    row.setSpacing(8)
                    row.setContentsMargins(4, 0, 0, 0)
                    row.addWidget(self.words("•", "body", wrap=False), 0, Qt.AlignmentFlag.AlignTop)
                    row.addWidget(self.words(item, "body"), 1)
                    rows.addLayout(row)
                column.addLayout(rows)
            else:
                column.addWidget(self.words(block.text, "body"))
        self.setAccessibleName(self.text()[:300])

    def words(self, text, role, wrap=True):
        line = label(text, role, wrap=wrap)
        line.setTextFormat(Qt.TextFormat.PlainText)   # links stay words: nothing opens from here
        line.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.labels.append(line)
        return line

    def text(self):
        return plain_text(self.blocks)


class SummaryBars(QWidget):
    """Three still grey bars where the AI summary will be: calm, nothing moves, nothing is painted per frame."""

    BAR, GAP = 12, 10

    def __init__(self):
        super().__init__()
        self.setFixedHeight(3 * self.BAR + 2 * self.GAP)
        self.setAccessibleName("Loading the summary")

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 24))
        for row, share in enumerate((1.0, 0.92, 0.6)):
            painter.drawRoundedRect(QRectF(0, row * (self.BAR + self.GAP), self.width() * share, self.BAR), 5, 5)


class ModSheet(QWidget):
    """One mod's details over a page. ``item`` a WorkshopItem (a list's row gives only its id and name: the rest
    arrives with the lookup); ``actions`` a SheetActions. Open with ``open()``; ``close_sheet()`` closes it."""

    closed = Signal()

    def __init__(self, host, item, actions=None, *, clock=time.time):
        super().__init__(host)
        self.setObjectName("modSheetLayer")
        self.host, self.item, self.actions, self.clock = host, item, actions or SheetActions(), clock
        self.shown_item = item
        self.full = None             # the lookup's item (its full description), once read
        self.loaded = False
        self.needs = {}              # required id -> WorkshopItem (title from the lookup)
        self.need_ids = tuple(item.requires)
        self.notes = {}              # asset_facts
        self.here = None             # installed_here
        self.expanded = False
        # The AI summary (mods/describe), asked once as the sheet opens and only here: None until it arrives or
        # when there is none; while ``summary_loading`` three grey bars hold its place
        describer = self.actions.describer
        self.summary = describer.cached(item.id) if describer is not None else None
        self.summary_loading = bool(describer is not None and self.summary is None and describer.ready())
        self.original_open = False
        self.keep = {}               # required id -> "Add with it" switch
        self.page_bar = None         # the page's scroll bar, under the sheet while it is open
        self.backdrop = None         # the page under it as one still, dimmed picture while it slides
        self.still = None            # that picture, taken as it opened and used again as it closes
        self.closing = False
        self.slide = None
        self.focus_before = None     # what had the keyboard focus before the sheet took it: it gets it back
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"Details of {item.title or item.id}")
        self.panel = Panel(self)
        self.panel.setObjectName("modSheet")
        column = QVBoxLayout(self.panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(24, 20, 16, 4)
        head.addStretch()
        self.close_button = button("Close", self.close_sheet, "ghost", "Close")
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        head.addWidget(self.close_button)
        column.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; }")
        column.addWidget(self.scroll, 1)
        # A line where the scrolling ends: the words under it are scrolled, never half a heading sitting on the
        # buttons (22 Dec, shot 16)
        self.footer_rule = divider()
        column.addWidget(self.footer_rule)
        # The buttons wrap onto a second row on a narrow sheet: a word is never cut (22 Dec, "Add to wor")
        from .mods_doctor import FlowLayout
        foot = FlowLayout(8)
        foot.setContentsMargins(24, 14, 24, 20)
        acts = self.actions
        self.add_button = button("Add to list", lambda: self.run(acts.add_to_list), "primary", "Plus")
        self.world_button = button("Add to world", lambda: self.run(acts.add_to_world), "secondary", "Worlds")
        self.steam_button = button("Open on Steam", self.open_steam, "ghost", "External")
        # Copy ID beside the ID, quiet: in the footer it wrapped alone onto a second row (22 Dec, shot 02)
        self.copy_button = button("Copy ID", self.copy_id, "ghost", "Copy")
        self.copy_button.setProperty("scale", "small")
        self.copy_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for control in (self.add_button, self.world_button, self.steam_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            foot.addWidget(control)
        set_shown(self.add_button, acts.add_to_list is not None)
        set_shown(self.world_button, acts.add_to_world is not None)
        column.addLayout(foot)
        self.confirm_button = self.add_button   # the sheet's main action (the old Details dialog's name)
        # The top: picture, name, who made it, its badges and tags; built once (the picture keeps its place)
        self.top = QWidget()
        # The words beside the picture; under it on a narrow sheet, where beside it they had no room (22 Dec)
        top = self.top_row = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.top)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(16)
        self.picture = ModTile(item.id, PICTURE)
        self.picture.setProperty("big", True)   # the faint square a picture waits in, as in the results
        top.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        words = QVBoxLayout()
        words.setSpacing(4)
        self.heading = label(item.title or f"Mod {item.id}", "dialog-title", wrap=True)
        words.addWidget(self.heading)
        self.by = label("", "small", wrap=True)
        words.addWidget(self.by)
        self.id_line = label(f"ID {item.id}", "small")
        id_row = QHBoxLayout()
        id_row.setSpacing(6)
        id_row.addWidget(self.id_line, 0, Qt.AlignmentFlag.AlignVCenter)
        id_row.addWidget(self.copy_button, 0, Qt.AlignmentFlag.AlignVCenter)
        id_row.addStretch()
        words.addLayout(id_row)
        from .mods_doctor import FlowLayout
        self.badges = FlowLayout(6)   # one under the other beside a big picture on a narrow sheet
        self.installed_pill = Pill("Installed on this PC", "success")
        self.lists_pill = Pill("", "neutral")
        self.badges.addWidget(self.installed_pill)
        self.badges.addWidget(self.lists_pill)
        words.addSpacing(4)
        words.addLayout(self.badges)
        words.addStretch()
        top.addLayout(words, 1)
        self.body = None
        self.gallery = None          # the strip of its other pictures (mod_gallery), kept across renders
        self.viewer = None           # one of them opened large
        self.redraw()
        self.picture_wanted()
        self.load()
        if self.summary_loading:
            read_later(self, "mod summary", lambda: describer.ask(item.id), self.summary_arrived)

    def summary_arrived(self, found):
        self.summary_loading = False
        self.summary = found
        self.redraw()

    # Opening and closing ----------------------------------------------------------------------------------------
    @classmethod
    def show_over(cls, anchor, item, actions=None, **kwargs):
        sheet = cls(host_for(anchor), item, actions, **kwargs)
        sheet.open()
        return sheet

    def open(self):
        self.follow_host()
        self.host.installEventFilter(self)
        if isinstance(self.host, QScrollArea):   # Qt puts a page's scroll bar on top each time the page is laid out
            self.page_bar = self.host.verticalScrollBar().parentWidget()
            self.page_bar.installEventFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)   # Esc and the mouse's back button close the sheet first
        length = motion_ms(SLIDE)
        if length and self.host.isVisible():
            self.still = self.backdrop = None
            QTimer.singleShot(0, self.catch_still)
        before = self.host.window().focusWidget()   # the window's own, active or not
        self.focus_before = before if before is not None and before is not self and not self.isAncestorOf(before) \
            else None
        self.show()
        self.raise_()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.move_panel(0.0 if length and self.host.isVisible() else 1.0)
        if length and self.host.isVisible():
            self.animate(0.0, 1.0, length, self.opened)
        else:
            self.opened()

    def opened(self):
        self.backdrop = None   # the page under it lives again (its pictures keep arriving)
        self.update()

    def close_sheet(self):
        if self.closing:
            return True
        self.close_viewer()
        self.closing = True
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.host.removeEventFilter(self)
        if self.page_bar is not None:
            self.page_bar.removeEventFilter(self)
        self.give_back_focus()
        length = motion_ms(SLIDE)
        if length and self.isVisible():
            still = self.still
            # The picture taken as it opened, if the page is still that size (no second grab); else a plain dim
            self.backdrop = still if still is not None and self.still_size == self.host.size() else None
            self.update()
            self.animate(1.0, 0.0, length, self.finish)
        else:
            self.finish()
        return True

    def give_back_focus(self):
        """The keyboard focus back to what had it before the sheet opened, or to nothing; never left to Qt, which
        hands it to the next field in line when the sheet hides: the top bar's Search (22 Dec: its "Ctrl+K" hint
        gone, a caret blinking)."""
        import shiboken6

        from ..overlays import TopSearch
        focused = self.window().focusWidget()
        if focused is None or not (focused is self or self.isAncestorOf(focused)):
            return
        before = self.focus_before
        self.focus_before = None
        if before is not None and shiboken6.isValid(before) and before.isVisible() and before.isEnabled() \
                and not isinstance(before, TopSearch):
            before.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            focused.clearFocus()

    def finish(self):
        self.give_back_focus()
        self.hide()
        self.closed.emit()
        self.deleteLater()

    def animate(self, start, end, length, then):
        from ..frame_clock import ClockAnimation   # the display clock, not Qt's 60 Hz animation timer
        from ..theme import soft_ease
        self.slide = ClockAnimation(self)
        self.slide.setDuration(length)
        self.slide.setStartValue(start)
        self.slide.setEndValue(end)
        self.slide.setEasingCurve(soft_ease())
        self.slide.valueChanged.connect(lambda value: self.move_panel(float(value)))
        self.slide.finished.connect(then)
        self.slide.start()

    still_size = None

    def catch_still(self):
        """The still, in the event after the opening click; the slide uses it from then on (and closing again)."""
        import shiboken6
        if not shiboken6.isValid(self) or self.closing or self.still is not None or not self.isVisible():
            return
        self.still = self.take_still()
        if self.slide is not None and self.slide.state() == QAbstractAnimation.State.Running:
            self.backdrop = self.still
            self.update()

    @ends_painters
    def take_still(self):
        """The visible page under the sheet as one dimmed picture, at most STILL_PIXELS, or None for a plain dim
        (a page bigger than PLAIN_FROM device pixels)."""
        from PySide6.QtCore import QPoint
        from PySide6.QtGui import QPixmap
        host = self.host
        ratio = host.devicePixelRatioF()
        pixels = host.width() * host.height() * ratio * ratio
        self.still_size = host.size()
        if pixels <= 0 or pixels > PLAIN_FROM:
            return None
        from PySide6.QtGui import QRegion
        scale = min(1.0, (STILL_PIXELS / pixels) ** 0.5)
        picture = QPixmap(max(1, round(host.width() * ratio * scale)), max(1, round(host.height() * ratio * scale)))
        picture.fill(QColor(0, 0, 0))
        painter = QPainter(picture)
        painter.scale(ratio * scale, ratio * scale)
        # The page without the sheet (already shown over it): its background, then each of its other children
        host.render(painter, QPoint(), QRegion(), QWidget.RenderFlag.DrawWindowBackground)
        for child in host.children():
            if isinstance(child, QWidget) and child is not self and child.isVisible() and not child.isWindow():
                child.render(painter, child.pos(), QRegion(),
                             QWidget.RenderFlag.DrawWindowBackground | QWidget.RenderFlag.DrawChildren)
        painter.end()
        return self.dimmed(picture)

    @staticmethod
    @ends_painters
    def dimmed(picture):
        painter = QPainter(picture)
        painter.fillRect(picture.rect(), QColor(0, 0, 0, 128))
        painter.end()
        return picture

    def width_for(self):
        return min(WIDTH, max(320, self.width() - 48))

    def move_panel(self, shown):
        width = self.width_for()
        direction = QBoxLayout.Direction.LeftToRight if width >= STACK_BELOW else QBoxLayout.Direction.TopToBottom
        if self.top_row.direction() != direction:
            self.top_row.setDirection(direction)
        x = self.width() - round(width * shown)
        before = self.panel.geometry()
        self.panel.setGeometry(QRect(x, 0, width, self.height()))
        self.update(before.united(self.panel.geometry()))   # only where the panel was and is: the rest is still

    def follow_host(self):
        self.setGeometry(self.host.rect())
        if self.viewer is not None:
            self.viewer.setGeometry(self.rect())
        self.move_panel(1.0 if self.slide is None or self.slide.state() != QAbstractAnimation.State.Running else
                        float(self.slide.currentValue()))

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        painter = QPainter(self)
        if self.backdrop is not None:
            painter.drawPixmap(self.rect(), self.backdrop)
        else:
            painter.fillRect(self.rect(), QColor(0, 0, 0, 128))

    def mousePressEvent(self, event):   # noqa: N802
        if not self.panel.geometry().contains(event.position().toPoint()):
            event.accept()
            self.close_sheet()
            return
        super().mousePressEvent(event)

    def keyPressEvent(self, event):   # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.close_sheet()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched, event):   # noqa: N802
        kind = event.type()
        if watched is self.host and kind == QEvent.Type.Resize:
            self.follow_host()
            return False
        if watched is self.page_bar and kind == QEvent.Type.ZOrderChange:
            self.raise_()   # over the page's bar again: it showed beside the sheet's own
            return False
        if self.closing or not self.isVisible() or QApplication.activeModalWidget() is not None:
            return False   # a dialog opened from the sheet takes Esc for itself
        if kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and not event.modifiers():
            if isinstance(watched, QWidget) and watched.window() is self.window():
                self.close_viewer() or self.close_sheet()   # a picture opened large closes first
                return True
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.BackButton:
            if isinstance(watched, QWidget) and watched.window() is self.window():
                self.close_viewer() or self.close_sheet()
                return True
        return False

    # Its other pictures ----------------------------------------------------------------------------------------
    def gallery_part(self, item):
        """The strip for ``item``'s extra pictures, built once and kept while they are the same (a render never
        loads them again); None, and nothing in its place, for a mod without any."""
        import shiboken6
        previews = tuple(getattr(item, "previews", ()) or ())
        old = self.gallery if self.gallery is not None and shiboken6.isValid(self.gallery) else None
        if old is not None and previews and old.previews == previews:
            return old
        if old is not None:
            old.hide()
            old.setParent(None)
            old.deleteLater()
        self.gallery = None
        if not previews or self.actions.pictures is None:
            return None
        from .mod_gallery import PreviewStrip
        self.gallery = PreviewStrip(item.id, previews, self.actions.pictures)
        self.gallery.opened.connect(self.open_picture)
        return self.gallery

    def open_picture(self, index):
        from .mod_gallery import PreviewViewer
        strip = self.gallery
        if strip is None or self.closing:
            return None
        self.close_viewer()
        self.viewer = PreviewViewer(self, strip.mod_id, strip.previews, strip.pictures, index)
        self.viewer.closed.connect(self.viewer_closed)
        return self.viewer

    def viewer_closed(self):
        self.viewer = None

    def close_viewer(self):
        """Close the picture opened large; True when there was one."""
        viewer, self.viewer = self.viewer, None
        if viewer is None:
            return False
        viewer.close_viewer()
        return True

    # Reading ---------------------------------------------------------------------------------------------------
    def load(self):
        """One read as the sheet opens: the mod's lookup (with its full text and what it needs), the needed mods'
        names, Connect's notes on it and the copy on this PC."""
        item, actions = self.item, self.actions
        workshop = actions.workshop or ws.provider()
        client_mods = actions.client_mods

        def work():
            found = {}
            try:
                found = workshop.items([item.id] + [i for i in item.requires if i != item.id][:MAX_NEEDS]) or {}
            except Exception as error:   # noqa: BLE001 - the sheet shows what it has
                log.info("A mod's lookup failed: %s", type(error).__name__)
            full = found.get(item.id)
            notes = asset_facts(item.id)
            needs = tuple(dict.fromkeys(tuple(full.requires if full is not None else ()) + tuple(item.requires)
                                        + tuple(notes.get("requires", ()))))
            needs = tuple(i for i in needs if i != item.id)[:MAX_NEEDS]
            missing = [i for i in needs if i not in found]
            if missing:
                try:
                    found.update(workshop.items(missing) or {})
                except Exception as error:   # noqa: BLE001
                    log.info("A needed mod's lookup failed: %s", type(error).__name__)
            return full, needs, {i: found[i] for i in needs if i in found}, notes, installed_here(client_mods,
                                                                                                   item.id)

        read_later(self, "mod sheet", work, self.arrived)

    def arrived(self, answer):
        full, needs, named, notes, here = answer
        self.loaded = True
        self.full = full
        self.shown_item = merged(self.item, full)
        self.need_ids = needs
        names = notes.get("names", {}) if notes else {}
        self.needs = {mod_id: named.get(mod_id) or ws.WorkshopItem(mod_id, names.get(mod_id, ""))
                      for mod_id in needs}
        self.notes = notes or {}
        self.here = here
        self.redraw()
        self.picture_wanted()

    # Showing ---------------------------------------------------------------------------------------------------
    def picture_wanted(self):
        pictures = self.actions.pictures
        if pictures is None or self.picture.has_picture:
            return
        ratio = self.devicePixelRatioF()
        held = pictures.cached(self.item.id, PICTURE, ratio)
        if held is not None:
            self.picture.show_picture(held)
            return
        url = self.shown_item.preview_url
        if url:
            pictures.want(self, [(self.item.id, url)], PICTURE, ratio,
                          lambda _id, pixmap: self.picture.show_picture(pixmap, fade=True))

    def redraw(self):
        item = self.shown_item
        actions = self.actions
        self.heading.setText(item.title or f"Mod {item.id}")
        self.by.setText(f"by {item.author}" if item.author else "")
        set_shown(self.by, bool(item.author))
        installed = bool(actions.installed(item.id))
        set_shown(self.installed_pill, installed)
        holding = list(actions.in_lists(item.id) or ())
        self.lists_pill.set(f"In {plural(len(holding), 'list')} of yours" if holding else "", "success")
        set_shown(self.lists_pill, bool(holding))
        body = QWidget()
        body.setObjectName("sheetBody")
        body.setStyleSheet("QWidget#sheetBody { background: transparent; }")
        column = QVBoxLayout(body)
        column.setContentsMargins(24, 4, 24, 12)
        column.setSpacing(18)
        column.addWidget(self.top)
        self.top.show()
        self.tags = None
        if item.tags:
            from .mods_doctor import FlowLayout
            flow = FlowLayout(6)
            holder = QWidget()
            holder.setLayout(flow)
            for words in shown_tags(item.tags):   # the shared words ("Balance tweaks"), never "Mod"
                flow.addWidget(chip(words))
            if flow.count():
                self.tags = holder
                column.addWidget(holder)
        strip = self.gallery_part(item)
        if strip is not None:
            column.addWidget(strip)
            strip.show()
        self.facts = self.facts_row(item, installed)
        if self.facts is not None:
            column.addWidget(self.facts)
        # One calm line when the title itself says so (mod_warnings: Discontinued, Broken, Testing…)
        from ..mod_warnings import HINT, title_warning
        self.title_hint = None
        if title_warning(item.title):
            self.title_hint = NoteLine("Alert", HINT, "warning")
            column.addWidget(self.title_hint)
        self.description(column, item)
        self.needs_part(column)
        self.issues_part(column)
        count = self.notes.get("settings", 0) if self.notes else 0
        words = f"{plural(count, 'setting')} you can change in Connect" if count else \
            self.notes.get("no_settings", "") if self.notes else ""
        self.settings_line = None
        if words:
            column.addWidget(eyebrow("Settings"))
            self.settings_line = NoteLine("Settings", words, "secondary")
            column.addWidget(self.settings_line)
        column.addStretch()
        old = self.scroll.takeWidget()
        self.scroll.setWidget(body)
        self.body = body
        if old is not None:
            old.hide()
            old.deleteLater()

    def facts_row(self, item, installed):
        """The facts box (23 Dec, the owner: "sometimes Favorites is on a second row, the columns jump, words run
        over"): always one row of five cells of one width (Size, Updated, Subscribers, Rating, Favorites) and one
        height, whatever the mod and however wide the sheet. In a cell: its grey label, the value under it, and a
        grey line under that (how fresh, how many votes). Numbers are short (12.3K); words that still don't fit
        end in "…" with the whole on hover. A fact Steam didn't give leaves its cell empty, in its place: nothing
        is made up, and no cell ever moves. No box at all for a mod nothing is known about."""
        here = self.here if installed else None
        look = getattr(self.actions.client_mods, "disk_size", None)
        disk = look(item.id) if callable(look) else None
        cells = fact_cells(item, here, self.clock(), disk)
        if not cells:
            return None
        shown = shown_facts(item, here, self.clock(), disk)
        self.fact_labels = {caption: (value, under) for value, caption, under in cells}
        self.fact_boxes = {}
        holder = QFrame()
        holder.setObjectName("card")
        holder.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(holder)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(8)
        heights = [OneLine("Ag", role).sizeHint().height() for role in ("small", "row-title", "small")]
        for caption in FACTS:
            value, under, whole = shown.get(caption, ("", "", ""))
            box = QWidget()
            box.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)   # five even cells, always
            cell = QVBoxLayout(box)
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(2)
            lines = [OneLine(caption if caption in shown else "", "small"),
                     OneLine("" if isinstance(value, tuple) else value, "row-title"),
                     OneLine(under.replace(" months ago", " mo ago"), "small")]   # the long form is on hover
            for line, height in zip(lines, heights):
                line.setProperty("elides", True)   # the last resort: "…" and the whole on hover
                line.setFixedHeight(height)
            if isinstance(value, tuple):   # the rating's stars in the value's place, the same height
                stars = QHBoxLayout(lines[1])
                stars.setContentsMargins(0, 0, 0, 0)
                stars.addWidget(Stars(value[1]), 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                stars.addStretch()
            if under == "Up to date":
                from .mods_parts import tint
                lines[2].setStyleSheet(f"color: {tint('good').name()};")
            for line in lines:
                cell.addWidget(line)
            if whole:
                box.setToolTip(plain_tip(whole))
            row.addWidget(box, 1)
            self.fact_boxes[caption] = (box, *lines)
        return holder

    def description(self, column, item):
        # The Workshop text cleaned into headings, paragraphs and bullets (mod_text): pure string work. A new
        # server's descriptionText (paragraphs, "• " lines) is used when it came, cleaned all the same.
        short = clean_description(item.summary, item.title, 600)
        source = (self.full.description_text or self.full.description) if self.full is not None else ""
        whole = clean_description(source, item.title)
        summary, full = plain_text(short), plain_text(whole)
        self.read_more = self.about = None
        self.ai_label = self.ai_bars = self.ai_text = self.original_button = self.ai_note = None
        found = self.summary
        if self.summary_loading or (found is not None and found.sections):
            part = QVBoxLayout()
            part.setSpacing(10)
            self.ai_label = label(AI_SUMMARY, "small")
            part.addWidget(self.ai_label)
            if self.summary_loading:
                self.ai_bars = SummaryBars()
                part.addWidget(self.ai_bars)
            else:
                blocks = []
                for heading, text in found.sections:
                    blocks += [Block(HEADING, heading), Block(PARAGRAPH, text)]
                self.ai_text = AboutText(blocks)
                part.addWidget(self.ai_text)
            if summary or full:   # the original stays one press away, cleaned
                self.original_button = button("Hide original" if self.original_open else "Show original",
                                              self.toggle_original, "link",
                                              "Collapse" if self.original_open else "Expand")
                self.original_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                part.addWidget(self.original_button, 0, Qt.AlignmentFlag.AlignLeft)
                if self.original_open:
                    self.about = AboutText(whole or short)
                    part.addWidget(self.about)
            column.addLayout(part)
            return
        if not summary and not full:
            return
        self.about = AboutText(whole if self.expanded and full else short or whole)
        column.addWidget(self.about)
        if found is not None and found.paused:
            self.ai_note = label(SUMMARY_PAUSED, "small", wrap=True)
            column.addWidget(self.ai_note)
        if full and summary and len(full) > len(summary) + 8:
            self.read_more = button("Show less" if self.expanded else "Read more", self.toggle_more, "link",
                                    "Collapse" if self.expanded else "Expand")
            self.read_more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            column.addWidget(self.read_more, 0, Qt.AlignmentFlag.AlignLeft)

    def toggle_original(self):
        self.original_open = not self.original_open
        self.redraw()

    def toggle_more(self):
        self.expanded = not self.expanded
        self.redraw()

    def needs_part(self, column):
        self.need_rows = {}
        if not self.need_ids:
            return
        column.addWidget(eyebrow("Needs"))
        tiles = []
        for mod_id in self.need_ids:
            need = self.needs.get(mod_id) or ws.WorkshopItem(mod_id, "")
            box = QFrame()
            box.setObjectName("card")
            # The pills and the switch go under the name when the sheet is narrow: the name was "…" (22 Dec)
            row = SpillRow(box, spacing=12, room=230)
            row.setContentsMargins(14, 10, 14, 10)
            head = QHBoxLayout()
            head.setSpacing(12)
            tile = ModTile(mod_id, 36)
            tiles.append(tile)
            head.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
            words = QVBoxLayout()
            words.setSpacing(1)
            name = label(need.title or f"Mod {mod_id}", "row-title", wrap=True)
            words.addWidget(name)
            words.addWidget(label("Has to load above this mod", "small", wrap=True))
            head.addLayout(words, 1)
            row.set_words(head)
            if self.actions.installed(mod_id):
                row.addWidget(Pill("Installed", "success"))
            if self.actions.in_lists(mod_id):
                row.addWidget(Pill("In your list", "neutral"))
            if self.actions.add_to_list is not None or self.actions.add_to_world is not None:
                keep = self.keep.get(mod_id)
                switch = Toggle(f"Add {need.title or mod_id} with this mod")
                switch.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                switch.setChecked(True if keep is None else keep.isChecked())
                self.keep[mod_id] = switch
                pair = QWidget()
                both = QHBoxLayout(pair)
                both.setContentsMargins(0, 0, 0, 0)
                both.setSpacing(8)
                both.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
                row.addWidget(pair)
            self.need_rows[mod_id] = box
            column.addWidget(box)
        fill_pictures(self, self.actions.pictures, tiles)

    def chosen_needs(self):
        """The needed mods to add with this one: those whose "Add with it" is on, in order."""
        return [self.needs.get(mod_id) or ws.WorkshopItem(mod_id, "") for mod_id in self.need_ids
                if mod_id not in self.keep or self.keep[mod_id].isChecked()]

    def issues_part(self, column):
        title = eyebrow("Known issues")
        head = SpillRow(spacing=10, room=lambda: title.sizeHint().width())
        head.set_words(title)
        self.doctor_button = None
        if self.actions.doctor is not None:
            self.doctor_button = button("Check with Mod Doctor", lambda: self.run(self.actions.doctor),
                                        "secondary", "Sparkle")
            self.doctor_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            head.addWidget(self.doctor_button)
        column.addLayout(head)
        self.issue_cards = []
        checked = doctor_findings(self.item.id, self.clock())
        for finding in checked[1] if checked else ():
            self.issue_cards.append(self.issue_card(finding=finding))
        for words, text in self.notes.get("notes", ()) if self.notes else ():
            self.issue_cards.append(self.issue_card(words=words, text=text))
        for card_ in self.issue_cards:
            column.addWidget(card_)
        if self.issue_cards:
            self.issues_line = None
            return
        if checked:
            from .. import mods_ai
            words = DOCTOR_CLEAN.format(ago=mods_ai.ago(time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                                      time.gmtime(checked[0]))))
        else:
            words = NOTHING_KNOWN if self.loaded else ""
        self.issues_line = label(words, "small", wrap=True)
        set_shown(self.issues_line, bool(words))
        column.addWidget(self.issues_line)

    def issue_card(self, finding=None, words="", text=""):
        box = QFrame()
        box.setObjectName("card")
        column = QVBoxLayout(box)
        column.setContentsMargins(16, 12, 16, 12)
        column.setSpacing(6)
        top = QHBoxLayout()
        top.setSpacing(6)
        if finding is not None:
            from .mods_doctor import ai_chip, label_chip
            top.addWidget(label_chip(finding.label))
            if finding.origin == "ai":
                top.addWidget(ai_chip())
        else:
            from .mods_doctor import Chip
            top.addWidget(Chip(words, "Info", "neutral"))
        top.addStretch()
        column.addLayout(top)
        if finding is not None:
            column.addWidget(label(finding.title, "row-title", wrap=True))
            if finding.detail:
                column.addWidget(label(finding.detail, "body", wrap=True))
        else:
            column.addWidget(label(text, "body", wrap=True))
        box.issue = finding.title if finding is not None else words
        return box

    # Actions ---------------------------------------------------------------------------------------------------
    def run(self, action):
        """Add to list, Add to world or Check with Mod Doctor, with the needed mods kept on. The sheet closes
        first, so the dialog or screen it opens is in front."""
        if action is None:
            return
        item, needs = self.shown_item, self.chosen_needs()
        self.close_sheet()
        action(item, needs)

    def open_steam(self):
        from ..mods_api import workshop_id
        if workshop_id(self.item.id) is not None:
            QDesktopServices.openUrl(QUrl(STEAM_PAGE.format(id=self.item.id)))

    def copy_id(self):
        QGuiApplication.clipboard().setText(self.item.id)
        if callable(self.actions.toast):
            self.actions.toast("ID copied", f"{self.item.id}: {self.shown_item.title or 'Workshop item'}")

    def fit(self):
        """The old Details dialog's call: the sheet sizes itself to the page it covers."""
        self.follow_host()


__all__ = ["ModSheet", "ModSubject", "SheetActions", "asset_facts", "doctor_findings", "fact_cells", "freshness", "host_for",
           "installed_here", "merged", "rating", "remember_doctor"]
