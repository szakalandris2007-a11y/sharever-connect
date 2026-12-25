"""Mod Doctor (Mods 0.5.0, boards M14 and M15): what is known about the mods of a list or a world.

The free rules check (``ai=False``: Steam's data, nothing from today's allowance) runs as the Doctor opens. AI
runs only when the player presses Check with AI or Deep check, and the cost is always on screen first: today's
allowance as sharever.app last reported it, or what one check uses before it has said. Every finding shows its
label as an icon, a word and a tone, where it came from (Steam's data or an AI answer) and its sources.

A fix's button ends in "…": it opens a preview with What changes and When, and only its confirm button changes
anything. A list is saved through modlists/save at its revision (a stale one reloads and says so); a world's
mods go into its Mods tab as unsaved changes, kept with the tab's own Save changes. Nothing changes silently.
Nothing logs a list's name, a mod's name or a log's text.
"""

import logging
import time
from dataclasses import replace
from types import SimpleNamespace

import shiboken6
from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFont
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QLayout, QPlainTextEdit, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from .. import mods_ai, mods_api
from ..background import read_later
from ..components import LARGE, MEDIUM, Activity, Dialog, RoundTag, WrapLink, button, icon_pixmap, label, set_shown
from .mods_parts import StateCard
from ..mods_ai import ALLOWANCE, FIX_BUTTON, LOOK, SOURCE_WORDS
from ..mods_api import LABELS, MAX_MODS, ModEntry, ModsError, Settings
from ..pack_keeper import leaves_none

log = logging.getLogger("sharever.mods_doctor")

TITLE = "Mod Doctor"
AI_NOTE = "AI answers can be wrong. Open the sources to check them."
FREE = "Rules checks are free"
NOT_LIVE = "Mod Doctor isn’t on Sharever yet. It turns on by itself when Sharever has it."
NO_MODS = "This list has no mods to check."
TOO_MANY = f"A check takes up to {MAX_MODS} mods."
SAVED = "Saved result"
AGAIN = "Check again"
SETTLED = ("Settled", "Check", "success")   # an order finding whose order already fits
CLEAN_LINE = "Checked, nothing found. That is no guarantee."
UNKNOWN_LINE = "Steam has nothing on {it}. Too little is known to say anything."
LOG_SENT = "Sent only with your next Check with AI or Deep check."
DEEP_DOES = "Reads each mod’s Workshop page, change notes and discussions, and looks for pairs that clash."
SCROLL_ROOM = 14   # px between the dialog's content and its scroll bar (as the Builder's)
QUOTE_STYLE = "QLabel#doctorQuote { border-left: 2px solid rgba(255, 255, 255, 0.22); padding-left: 10px; }"
ERRORS = {"network": "Connect couldn’t reach Sharever.",
          "unauthorized": "Sign in to your Sharever account to check mods.",
          "rate_limited": "Sharever asked Connect to slow down. Try again in a minute.",
          "payload_too_large": "That is more than one check can take.",
          "ai_unavailable": "AI isn’t available right now. Try again later.",
          "invalid_request": "Sharever couldn’t read this list. Check that every mod is a Workshop id."}


def error_words(error):
    code = getattr(error, "code", "")
    if code == "not_found":
        return NOT_LIVE
    return ERRORS.get(code, "Something went wrong on Sharever. Try again in a moment.")


def quiet(control):
    """No Tab focus ring on a new control (the app is driven by the mouse, typing, Enter and Esc)."""
    control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return control


def tool(words, action, kind="secondary", icon_name=None):
    return quiet(button(words, action, kind, icon_name))


def source_host(url):
    """The host a source really opens ("steamcommunity.com"), or "" when it may not be opened: not https, no
    host, a port, user info that could make it look like another site (https://a.com@b.com), or a site off
    mods_api.SOURCE_HOSTS (the server's research domains and sharever.app)."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return ""
    address = QUrl(url, QUrl.ParsingMode.StrictMode)
    if not address.isValid() or address.scheme() != "https" or address.userInfo() or "@" in url.split("/")[2]:
        return ""
    if address.port() != -1 or "\\" in url or not mods_api.source_allowed(address.host(), address.path()):
        return ""
    host = address.host().lower()
    return host[4:] if host.startswith("www.") else host


def open_source(url):
    if source_host(url):
        QDesktopServices.openUrl(QUrl(url))


# Small parts ------------------------------------------------------------------------------------------------------
class FlowLayout(QLayout):
    """Chips left to right, wrapping onto the next line when the row is full."""

    def __init__(self, spacing=8):
        super().__init__()
        self.items = []
        self.gap = spacing
        self.heights, self.least = {}, None   # worked out once, until something in it changes (invalidate)
        self.setContentsMargins(0, 0, 0, 0)

    def invalidate(self):
        # Qt asks a row's height hundreds of times for one frame of a fold (40 rows in the Builder's pack)
        self.heights, self.least = {}, None
        super().invalidate()

    def addItem(self, item):
        self.items.append(item)
        self.invalidate()

    def count(self):
        return len(self.items)

    def itemAt(self, index):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):
        item = self.items.pop(index) if 0 <= index < len(self.items) else None
        self.invalidate()
        return item

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        if width not in self.heights:
            margins = self.contentsMargins()
            inner = width - margins.left() - margins.right()
            self.heights[width] = (self.arrange(QRect(0, 0, inner, 0), move=False) + margins.top()
                                   + margins.bottom())
        return self.heights[width]

    def setGeometry(self, rect):
        super().setGeometry(rect)
        margins = self.contentsMargins()
        self.arrange(rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom()), move=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        """The widest item whole (a button's words are never cut: 22 Dec), and the margins."""
        if self.least is not None:
            return QSize(self.least)
        size = QSize()
        for item in self.items:
            if item.widget() is None or not item.widget().isHidden():
                size = size.expandedTo(item.sizeHint())
        margins = self.contentsMargins()
        self.least = size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())
        return QSize(self.least)

    def arrange(self, rect, move):
        x, y, line = rect.x(), rect.y(), 0
        for item in self.items:
            if item.widget() is not None and item.widget().isHidden():
                continue
            hint = item.sizeHint()
            if x > rect.x() and x + hint.width() > rect.right() + 1:
                x, y, line = rect.x(), y + line + self.gap, 0
            if move:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self.gap
            line = max(line, hint.height())
        return y + line - rect.y()


class Chip(RoundTag):
    """A label as the app's pill: its icon and its word (and a count), tinted by its tone."""

    def __init__(self, words, icon_name, tone, count=None):
        super().__init__()
        self.setProperty("tone", tone)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(9, 3, 11, 3)
        row.setSpacing(6)
        glyph = QLabel()
        tint = {"neutral": "secondary", "accent": "accentHighlight"}.get(tone, tone)
        glyph.setPixmap(icon_pixmap(icon_name, tint, 13))
        glyph.setFixedSize(13, 13)
        row.addWidget(glyph)
        text = f"{words}  {count}" if count is not None else words
        self.text = label(text, "pill")
        self.text.setProperty("tone", tone)
        row.addWidget(self.text)
        self.words = text
        self.setAccessibleName(text)


def label_chip(label_, count=None):
    words, icon_name, tone = LOOK.get(label_, LOOK["unknown"])
    chip = Chip(words, icon_name, tone, count)
    chip.label = label_
    return chip


def ai_chip():
    return Chip("AI", "Sparkle", "accent")


BETA = "Beta"


def beta_chip():
    """ "Beta" beside an AI screen's title: the app's calm tag, never red."""
    chip = label(BETA, "tag")
    chip.setAccessibleName("Beta: still being tested")
    chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return chip


def not_enough_chip(count=None):
    """ "Not enough info to judge": neutral grey with its own icon, in place of the green "No known issues"."""
    chip = Chip(*mods_ai.NOT_ENOUGH_LOOK, count)
    chip.label = "not_enough_info"
    return chip


class InfoLine(QWidget):
    """A calm line: the Info icon and its words, in the small grey of a note. Never a warning's colour (build27:
    "Partly done · research continues in the background" is news, not a problem)."""

    def __init__(self, words=""):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        glyph = QLabel()
        glyph.setPixmap(icon_pixmap("Info", "secondary", 13))
        glyph.setFixedSize(13, 13)
        row.addWidget(glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        self.words = label(words, "small", wrap=True)
        row.addWidget(self.words, 1)
        self.setAccessibleName(words)

    def text(self):
        return self.words.text()


def shown_sources(sources):
    """The sources that show: one that hides its address is left out, and each address shows once."""
    kept, seen = [], set()
    for source in sources:
        if source_host(source.url) and source.url not in seen:
            seen.add(source.url)
            kept.append(source)
    return kept


class Sources(QWidget):
    """A finding's, a claim's or a pick's sources: each one a link to open it, with its verbatim quote right
    under it behind a thin bar. A source without a quote shows only its link."""

    def __init__(self, sources, quotes=True):
        super().__init__()
        kept = shown_sources(sources)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)   # the same gap between every two sources, quote or not
        self.links, self.quotes = [], []
        for source in kept:
            words = f"{source.title or SOURCE_WORDS.get(source.tier, 'Source')} · {source_host(source.url)}"
            part = QWidget()
            lines = QVBoxLayout(part)
            lines.setContentsMargins(0, 0, 0, 0)
            lines.setSpacing(2)
            link = quiet(WrapLink(words, lambda checked=False, url=source.url: open_source(url), "External"))
            link.setAccessibleName(f"Open {words}")
            link.url = source.url
            self.links.append(link)
            lines.addWidget(link, 0, Qt.AlignmentFlag.AlignLeft)
            if quotes and source.quote:
                quote = label(f"“{source.quote}”", "small", wrap=True)
                quote.setObjectName("doctorQuote")
                quote.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self.quotes.append(quote)
                lines.addWidget(quote)
            column.addWidget(part)


# Findings ---------------------------------------------------------------------------------------------------------
class FindingCard(QFrame):
    def __init__(self, finding, known, on_fix=None, facts=(), on_rollback=None, rollback=(), asked="",
                 on_show=None, on_setting=None, order="", rivals=2, on_again=None, note=""):
        """``order``: what an order finding is worth on the list as it is now (mods_ai.order_state). ``on_again``: Check
        again (free), in place of a fix without an order. ``note``: why there is no button, for a finding Connect can't
        fix itself."""
        super().__init__()
        self.finding = finding
        self.settled = order == "fits"
        self.setObjectName("card")
        column = QVBoxLayout(self)
        column.setContentsMargins(22, 18, 22, 18)
        column.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.chip = Chip(*SETTLED) if self.settled else label_chip(finding.label)
        top.addWidget(self.chip)
        if finding.origin == "ai":
            top.addWidget(ai_chip())
        # build26: which check found it, in words (Rules, Quick AI check, Deep check, Research, Server log);
        # nothing for a source this build doesn't know
        self.source = label(mods_ai.source_words(finding, asked), "small")
        self.source.setAccessibleName(f"Found by: {self.source.text()}" if self.source.text() else "")
        top.addWidget(self.source, 0, Qt.AlignmentFlag.AlignVCenter)
        set_shown(self.source, bool(self.source.text()))
        top.addStretch()
        column.addLayout(top)
        self.title = label(finding.title, "row-title", wrap=True)
        column.addWidget(self.title)
        if finding.detail:
            column.addWidget(label(finding.detail, "body", wrap=True))
        mods = [mods_ai.name_of(mod_id, known) for mod_id in finding.mod_ids]
        if mods:
            self.mods = label(" · ".join(mods[:6]) + (f" and {len(mods) - 6} more" if len(mods) > 6 else ""),
                              "small", wrap=True)
            column.addWidget(self.mods)
        if finding.sources:
            self.sources = Sources(finding.sources)
            column.addWidget(self.sources)
        self.order_line = None
        if order not in ("", "fix"):
            said = (mods_ai.ORDER_FITS if self.settled else mods_ai.both_ask(order, rivals) if order in mods_ai.BOTH_ASK
                    else mods_ai.AGAIN_WHY[order])
            self.order_line = label(said, "body", wrap=True)
            column.addWidget(self.order_line)
        self.note = label(note, "body", wrap=True) if note else None
        if note:
            column.addWidget(self.note)
        self.fix = self.rollback = self.again = None
        fix = mods_ai.effective_fix(finding.fix, facts)   # a mod Steam no longer has: Remove, never Download
        shown = mods_ai.fix_button(fix, facts)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        if shown is not None and on_fix is not None and order in ("", "fix"):
            words, icon_name = shown
            self.fix = tool(words, lambda checked=False: on_fix(finding), "primary" if finding.label == "verified_issue"
                            else "secondary", icon_name)
            buttons.addWidget(self.fix)
        if order in mods_ai.AGAIN_WHY and on_again is not None:
            self.again = tool(AGAIN, lambda checked=False: on_again(finding), "secondary", "Refresh")
            buttons.addWidget(self.again)
        self.show_row = None
        if fix is not None and fix.kind == "reorder" and fix.mod_ids and on_show is not None \
                and not self.settled:
            # build26: look first. The list opens at that mod's row, lit for a moment; nothing moves until the
            # fix itself is pressed.
            self.show_row = tool("Show in list", lambda checked=False: on_show(finding), "secondary", "Search")
            buttons.addWidget(self.show_row)
        self.setting = None
        if fix is not None and fix.kind == "setting" and on_setting is not None:
            # build27: a finding about a setting. Its one button opens that setting where this subject's settings
            # are changed; nothing is changed from here, and it never offers "Add what is missing…".
            words, icon_name = mods_ai.SETTING_BUTTON
            self.setting = tool(words, lambda checked=False: on_setting(finding), "secondary", icon_name)
            buttons.addWidget(self.setting)
        if on_rollback is not None and set(finding.mod_ids) & set(rollback):
            # the older files of a mod this finding names are kept on this PC: a safe way back (board M15)
            self.rollback = tool("Roll back…", lambda checked=False: on_rollback(finding), "secondary", "Back")
            buttons.addWidget(self.rollback)
        if buttons.count():
            buttons.addStretch()
            column.addLayout(buttons)
        self.setAccessibleName(f"{self.chip.words}: {finding.title}")


class GroupCard(QFrame):
    """The mods no finding names: clean ones together, unknown ones together."""

    def __init__(self, label_, ids, known, not_enough=False):
        super().__init__()
        self.setObjectName("card")
        self.label = label_
        self.not_enough = bool(not_enough) and label_ == "no_known_issues"
        column = QVBoxLayout(self)
        column.setContentsMargins(22, 18, 22, 18)
        column.setSpacing(8)
        top = QHBoxLayout()
        # build26: with too little to go on the server says so, and nothing here is shown as clean (green)
        self.chip = not_enough_chip() if self.not_enough else label_chip(label_)
        top.addWidget(self.chip)
        top.addStretch()
        column.addLayout(top)
        count = len(ids)
        mods = [mods_ai.name_of(mod_id, known) for mod_id in ids]
        title = mods[0] if count == 1 else f"{count} mods"
        column.addWidget(label(title, "row-title", wrap=True))
        if count > 1:
            column.addWidget(label(" · ".join(mods[:12]) + (f" and {count - 12} more" if count > 12 else ""),
                                   "small", wrap=True))
        it = "it" if count == 1 else "them"
        words = (mods_ai.NOT_ENOUGH_LINE.format(it=it) if self.not_enough else CLEAN_LINE
                 if label_ == "no_known_issues" else UNKNOWN_LINE.format(it=it))
        self.line = label(words, "body", wrap=True)
        column.addWidget(self.line)


# What the Doctor works on -------------------------------------------------------------------------------------------
NOT_SAVED = "Not saved yet: press Save changes under Mods."
NEXT_START = "It counts from the world’s next start."
RUNS_NOW = "The world is running, so it counts from its next start."


def setting_known(keys, map_id):
    """True when Connect's settings editors have one of ``keys`` on ``map_id``: only then can Open setting show it."""
    from .settings_editor import named_settings
    from .world_settings import shared_catalog
    return bool(named_settings(shared_catalog().form(map_id or None), keys))


NONE_LEFT = "That would leave no mods at all, so nothing changed. Take them out by hand if you want that."


class ListSubject:
    """A shared list: fixes are saved with modlists/save at the list's revision."""

    where = "list"
    blocked = "Only the list’s owner can change it. Save a copy of it to fix your own."

    def __init__(self, api, item, screen=None, back=None, saved=None):
        self.api, self.item = api, item
        self.saved = saved   # saved(list, sent): what else shows this list hears of it (``sent`` as ListScreen.take)
        self.screen, self.back = screen, back   # the list's own screen, and the way back to it (build26)

    @property
    def shows_rows(self):
        return self.screen is not None and callable(getattr(self.screen, "highlight_row", None))

    def show_row(self, mod_id):
        """Back to the list's page, at ``mod_id``'s row, lit for a moment. Nothing in the list changes."""
        if not self.shows_rows:
            return False
        if callable(self.back):
            self.back()
        return bool(self.screen.highlight_row(mod_id))

    # build27: what the list or profile sets goes with each check, and a finding about a setting opens it ----
    def held(self):
        """The profile's settings as its page shows them now (unsaved changes included), else as it was read."""
        now = getattr(self.screen, "settings_now", None)
        held = now() if callable(now) and shiboken6.isValid(self.screen) else None
        return held if isinstance(held, Settings) else self.item.settings

    @property
    def settings(self):
        """{key: value} of the catalog settings a world or settings profile sets (a missing key is ARK's
        default); None for a mod list, which has no settings."""
        held = self.held()
        if not isinstance(held, Settings):
            return None
        from .mods_kinds import read_settings
        return read_settings(held.ini, held.game_ini)[0]

    @property
    def shows_settings(self):
        return self.can_edit and self.screen is not None and shiboken6.isValid(self.screen) \
            and callable(getattr(getattr(self.screen, "settings_card", None), "highlight_settings", None))

    def open_settings(self, keys):
        """Back to the profile's page, at its Settings card, with ``keys`` lit in the editor for a moment. Nothing
        in the profile changes. None when this list has no settings card."""
        if not self.shows_settings:
            return None
        if callable(self.back):
            self.back()
        self.screen.show_part("settings")
        return self.screen.settings_card.highlight_settings(keys)

    def has_setting(self, keys):
        return setting_known(keys, self.map_id)

    @property
    def name(self):
        return self.item.name

    @property
    def mods(self):
        return tuple(self.item.mods)

    @property
    def map_id(self):
        return self.item.settings.map_id if isinstance(self.item.settings, Settings) else None

    @property
    def can_edit(self):
        return bool(self.item.mine)

    def apply(self, owner, mods, done):
        """Save ``mods`` off the UI thread; ``done(problem words or None, note)`` on the UI thread."""
        if len(self.mods) > 1 and leaves_none(self.mods, mods):   # the only mod, named and confirmed, may go
            return done(NONE_LEFT, "")
        api, item = self.api, self.item

        def work():
            try:
                saved = api.save(name=item.name, mods=tuple(mods), list_id=item.id, expected_revision=item.revision,
                                 kind=item.kind, description=item.description, settings=item.settings,
                                 tags=item.tags, game=item.game_id,
                                 # a save without it makes the list private again: keep who sees it
                                 visibility=item.visibility if item.visibility in ("friends", "link") else None)
                return saved, None
            except ModsError as error:
                if error.code == "conflict":
                    try:
                        return api.get(item.id), error
                    except ModsError:
                        pass
                return None, error

        def finish(answer):
            found, error = answer
            if found is not None:
                self.item = found
                if callable(self.saved):   # the list's page and My lists still had the version before the fix
                    self.saved(found, (tuple(item.mods), item.settings, item.description) if error is None else None)
            if error is None:
                done(None, "Saved to the list.")
            elif error.code == "conflict":
                done("This list changed meanwhile. Connect loaded its newest version: check the fix again.", "")
            else:
                log.info("Saving a Doctor fix failed: %s", error.code)
                done(error_words(error), "")

        read_later(owner, "doctor fix", work, finish)


class WorldTabSubject:
    """A world's Mods tab: a fix becomes the tab's unsaved change, kept with its own Save changes."""

    where = "world"

    def __init__(self, tab, ctx=None):
        self.tab, self.ctx = tab, ctx
        from .world_mods import READ_ONLY
        self.blocked = READ_ONLY

    @property
    def world(self):
        world = self.tab.source[1] if isinstance(getattr(self.tab, "source", None), tuple) else {}
        return world if isinstance(world, dict) else {}

    @property
    def world_id(self):
        return str(getattr(self.tab, "world_id", "") or self.world.get("worldId") or "")

    @property
    def name(self):
        world = self.tab.source[1] if isinstance(getattr(self.tab, "source", None), tuple) else {}
        title = world.get("name") or world.get("title") if isinstance(world, dict) else None
        return title if isinstance(title, str) and title.strip() else "This world"

    @property
    def mods(self):
        return tuple(ModEntry(mod_id, (title or "")[:120], bool(on)) for mod_id, title, on in self.tab.picker.value())

    @property
    def map_id(self):
        world = self.tab.source[1] if isinstance(getattr(self.tab, "source", None), tuple) else {}
        value = world.get("mapId") if isinstance(world, dict) else None
        return value if isinstance(value, str) and mods_ai.MAP_ID.fullmatch(value) else None

    @property
    def can_edit(self):
        return bool(self.tab.can_edit)

    # build27: the world's settings go with each check, and a finding about a setting opens its Settings tab ---
    def page(self):
        """The world's page the Mods tab sits in (it has the tabs and, once opened, the Settings tab), or None."""
        parent = getattr(self.tab, "parentWidget", None)
        widget = parent() if callable(parent) and shiboken6.isValid(self.tab) else None
        while widget is not None and not callable(getattr(widget, "show_tab", None)):
            widget = widget.parentWidget()
        return widget

    @property
    def settings(self):
        """{key: value} as sharever.app keeps them for this world (a missing key is ARK's default): the open
        Settings tab's, with what is changed there and not saved yet, else what the Mods tab read. None before
        either has read them."""
        from .settings_editor import REMOVED
        tab = getattr(self.page(), "settings_tab", None)
        if tab is not None and getattr(tab, "revision", None) is not None and isinstance(tab.base, dict):
            now = {**tab.base, **getattr(tab, "edits", {})}
            return {key: value for key, value in now.items() if value is not REMOVED}
        held = getattr(self.tab, "settings", None)
        return dict(held) if isinstance(held, dict) else None

    @property
    def shows_settings(self):
        return self.page() is not None

    def has_setting(self, keys):
        from ..parity import SECRET_KEYS
        return setting_known([key for key in keys if key not in SECRET_KEYS], self.map_id)

    def open_settings(self, keys):
        """The world's Settings tab, with ``keys`` lit for a moment (once the tab has read the world's settings).
        Nothing changes. None when the tab can't be opened from here."""
        page = self.page()
        if page is None:
            return None
        page.show_tab("settings")
        light = getattr(getattr(page, "settings_tab", None), "highlight_settings", None)
        if not callable(light):
            return None
        light(keys)
        return True

    def apply(self, owner, mods, done):
        if len(self.mods) > 1 and leaves_none(self.mods, mods):   # the only mod, named and confirmed, may go
            return done(NONE_LEFT, "")
        self.tab.picker.set_mods(tuple((entry.id, entry.label, entry.enabled) for entry in mods))
        done(None, f"{NOT_SAVED} {RUNS_NOW if self.runs() else NEXT_START}")

    # Board M15's fixes outside the list: a roll back and a save first --------------------------------------
    def updates(self):
        """HostUpdates of a world this PC hosts (its kept files), else None."""
        updates = getattr(self.ctx, "host_updates", None)
        return updates if updates is not None and self.world_id in getattr(updates, "facts", {}) else None

    def running(self):
        updates = self.updates()
        if updates is not None and (updates.running_here(self.world_id) or updates.busy_here()):
            return True
        return self.world.get("status") in ("running", "starting", "preparing", "stopping")

    def runs(self):
        """"here" while this world itself runs on this PC, "elsewhere" on another one, else ""."""
        updates = self.updates()
        if updates is not None and updates.running_here(self.world_id):
            return "here"
        return "elsewhere" if self.world.get("status") in ("running", "live", "starting", "stopping") else ""

    def rollback_versions(self):
        """{mod id: (version, day)}: mods of this world whose files from before their last update are kept here."""
        updates = self.updates()
        if updates is None:
            return {}
        from ..host_updates_qt import day_text
        facts = updates.facts[self.world_id]
        found = {}
        for entry in self.mods:
            change = facts.history.get(entry.id)
            if change and not change["back"] and (entry.id, change["from"]) in facts.kept:
                found[entry.id] = (change["from"], day_text(change["fromAt"]))
        return found

    def roll_back(self, versions):
        updates = self.updates()
        return bool(updates is not None and updates.roll_back_to(self.world_id, versions))

    def save_first(self):
        """"Save, then turn off": a world running on this PC is saved (and the save checked) first. True when a
        save was asked for; a stopped world's last save stays as it is."""
        updates = self.updates()
        hosting = getattr(self.ctx, "hosting", None)
        if updates is None or not updates.running_here(self.world_id) or not callable(getattr(hosting, "save", None)):
            return False
        return bool(hosting.save())


# Dialogs ----------------------------------------------------------------------------------------------------------
def rows_widget(rows):
    """"What changes / When" rows: the question on the left, the answer beside it."""
    holder = QWidget()
    grid = QVBoxLayout(holder)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(8)
    for key, words in rows:
        line = QHBoxLayout()
        line.setSpacing(16)
        what = label(key, "muted")
        what.setFixedWidth(118)
        what.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        line.addWidget(what, 0, Qt.AlignmentFlag.AlignTop)
        answer = label(words, "body", wrap=True)
        answer.setObjectName("planAnswer")
        line.addWidget(answer, 1)
        grid.addLayout(line)
    return holder


BOX_ROWS = 8


def box_rows(mods, low, high, spots):
    """[(number, entry), ...] an order box shows: places ``low`` to ``high``, or when that is too long the mods at
    ``spots`` with their neighbours, so a mod that moves is in both boxes however far it goes."""
    shown = range(low, high) if high - low <= BOX_ROWS else sorted(
        {place for spot in spots for place in (spot - 1, spot, spot + 1) if 0 <= place < len(mods)})[:BOX_ROWS]
    return [(place + 1, mods[place]) for place in shown]


def order_box(title, mods, known, moved):
    box = QFrame()
    box.setObjectName("card")
    column = QVBoxLayout(box)
    column.setContentsMargins(14, 10, 14, 12)
    column.setSpacing(4)
    column.addWidget(label(title, "small"))
    last = None
    for number, entry in mods:
        if last is not None and number != last + 1:
            column.addWidget(label("…", "small"))
        last = number
        line = label(f"{number}  {mods_ai.name_of(entry.id, known)}", "body", wrap=True)
        if entry.id in moved:
            font = QFont(line.font())
            font.setWeight(QFont.Weight.DemiBold)
            line.setFont(font)
        column.addWidget(line)
    column.addStretch(1)   # beside a taller box its lines stay together at the top
    return box


class FixDialog(Dialog):
    """A fix's preview (board M15): what changes, when, and for an order fix the list now and after."""

    ORDER_WIDTH = MEDIUM   # two lists side by side: room for a long word in each

    def __init__(self, parent, plan, known, *, allowed=True, blocked=""):
        if not allowed:
            super().__init__(parent, plan.title, blocked, confirm="Close", cancel=None, header_icon="Lock")
            self.plan = plan
            return
        changes = plan.after is not None or bool(plan.blocked) or plan.acts
        super().__init__(parent, plan.title, confirm=plan.confirm if changes else "Close",
                         cancel="Cancel" if changes else None, destructive=plan.destructive and changes,
                         header_icon=plan.icon)
        self.plan = plan
        self.reason = None
        if plan.blocked:
            # Add stays off until Steam confirms every new mod: the line under it says why
            self.confirm_button.setEnabled(False)
            self.confirm_button.setDefault(False)
            self.reason = label(plan.blocked, "small", wrap=True)
            self.body.addWidget(self.reason)
        if plan.before and plan.after:
            self.setMinimumWidth(self.ORDER_WIDTH)
            changed = [index for index, (a, b) in enumerate(zip(plan.before, plan.after)) if a.id != b.id]
            low, high = max(0, changed[0] - 1), min(len(plan.before), changed[-1] + 2)
            moved = {move[0] for move in plan.moves}
            shown = plan.moves[:mods_ai.MOVES_SHOWN]
            line = QHBoxLayout()
            line.setSpacing(10)
            line.addWidget(order_box("Now", box_rows(plan.before, low, high, [start - 1 for _id, start, _end in shown]),
                                     known, moved), 1)
            arrow = QLabel()
            arrow.setPixmap(icon_pixmap("Chevron", "secondary", 16))
            line.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
            line.addWidget(order_box("After", box_rows(plan.after, low, high, [end - 1 for _id, _start, end in shown]),
                                     known, moved), 1)
            self.body.addLayout(line)
        self.body.addWidget(rows_widget(plan.rows))


class DeepDialog(Dialog):
    def __init__(self, parent, line, log_size):
        super().__init__(parent, "Deep check", confirm="Run deep check", header_icon="Search")
        rows = (("What it does", DEEP_DOES), ("Uses", line),
                ("Server log", f"Sent with it, {mods_ai.size_words(log_size)}." if log_size
                 else "None. Add one first to check why a world stopped."))
        self.body.addWidget(rows_widget(rows))
        self.body.addWidget(label(AI_NOTE, "small", wrap=True))


class LogDialog(Dialog):
    """Add server log (board M15): paste it, and see exactly what would be sent before attaching it."""

    WIDTH = MEDIUM
    MAX_WIDTH = MEDIUM

    def __init__(self, parent, text=""):
        super().__init__(parent, "Add server log", confirm="Attach", header_icon="Document")
        self.setMinimumWidth(self.WIDTH)
        self.cleaned = mods_ai.clean_log("")
        self.paste = QPlainTextEdit()
        self.paste.setPlaceholderText("Paste the end of the server log here")
        self.paste.setAccessibleName("The server log")
        self.paste.setFixedHeight(96)
        self.body.addWidget(self.paste)
        self.body.addWidget(label("This is exactly what gets sent:", "small"))
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setObjectName("logPreview")
        from ..components import MONO_FAMILY
        self.preview.setStyleSheet(f'QPlainTextEdit {{ font-family: "{MONO_FAMILY}"; font-size: 12px; }}')
        self.preview.setAccessibleName("What gets sent")
        self.preview.setFixedHeight(150)
        quiet(self.preview)
        self.body.addWidget(self.preview)
        self.size_label = label("", "small", wrap=True)
        self.body.addWidget(self.size_label)
        self.paste.textChanged.connect(self.update_preview)
        self.paste.setPlainText(text)
        self.update_preview()

    def update_preview(self):
        self.cleaned = mods_ai.clean_log(self.paste.toPlainText())
        self.preview.setPlainText(self.cleaned.text)
        size = len(self.cleaned.text.encode("utf-8"))
        words = (f"{mods_ai.size_words(size)} of 8 KB. Names, folders and addresses are removed on this PC first."
                 if size else "Nothing to send yet.")
        if self.cleaned.dropped:
            words += f" {self.cleaned.dropped} line{'s' if self.cleaned.dropped != 1 else ''} about players left out."
        if self.cleaned.cut:
            words += " Only the end is kept."
        self.size_label.setText(words + " " + LOG_SENT if size else words)
        self.confirm_button.setEnabled(bool(size))


# The Doctor ---------------------------------------------------------------------------------------------------------
STILL_THERE = "But the new check still finds the same problem, so this didn’t solve it."
ONLY_AI = "The free check can’t tell if that solved it. Check with AI to find out."
NOT_LOOKED = "It couldn’t be checked again just now."
NOT_WHOLE = "Your mods aren’t what this fix planned. Look at them before you go on."
UNDONE = "Undone. Your mods are as they were before that fix."


CARD_BUTTONS = ("fix", "rollback", "show_row", "setting", "again")


def same_as(finding):
    """What makes two findings the same one in two answers: the kind of fix and the mods it is for."""
    fix = finding.fix
    return fix.kind if fix is not None else "", frozenset(fix.mod_ids if fix is not None and fix.mod_ids
                                                          else finding.mod_ids)


def loading(mods):
    """What a check looks at: which mods, in what order, on or off (names come and go)."""
    return [(entry.id, entry.enabled) for entry in mods]


class DoctorPanel(QWidget):
    """Mod Doctor on one subject: the head (title, what ran, the three actions, today's allowance), the label
    counts, the findings and the honest footer."""

    def __init__(self, subject, api, toast=None, *, clock=time.time, allowance=None, start=True):
        super().__init__()
        self.setStyleSheet(QUOTE_STYLE)
        self.subject, self.api = subject, api
        self.toast_fn = toast
        self.clock = clock
        self.allowance = allowance or ALLOWANCE
        self.result = None
        self.mods = subject.mods
        self.busy = None          # "rules" | "ai" | "deep" while a check runs
        self.looking = False      # an "add" fix's ids are being looked up on Steam before its preview
        self.last = (False, False)
        self.older = set()        # the AI's findings kept past a free check, from before the mods changed
        self.undo_action = None
        self.server_log = ""
        self.notice_words = ""
        # build27: a check that takes longer than SLOW_AFTER seconds says Still working… (as the Builder does)
        self.waiting_since = None
        self.slow_timer = QTimer(self)
        self.slow_timer.setInterval(1000)
        self.slow_timer.timeout.connect(self.check_slow)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)

        head = QHBoxLayout()
        head.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(6)
        self.heading = label(TITLE, "title")
        named = QHBoxLayout()
        named.setSpacing(12)
        named.addWidget(self.heading, 0, Qt.AlignmentFlag.AlignVCenter)
        self.beta = beta_chip()
        named.addWidget(self.beta, 0, Qt.AlignmentFlag.AlignVCenter)
        named.addStretch(1)
        words.addLayout(named)
        self.meta = label("", "page-subtitle", wrap=True)
        words.addWidget(self.meta)
        # web bd1345c: a stored answer says so, with when the AI really ran, and offers a new check at its cost
        self.saved_row = QWidget()
        saved = QHBoxLayout(self.saved_row)
        saved.setContentsMargins(0, 0, 0, 0)
        saved.setSpacing(10)
        self.saved_line = label("", "small")
        saved.addWidget(self.saved_line, 0, Qt.AlignmentFlag.AlignVCenter)
        self.again = tool(AGAIN, self.check_again, "secondary", "Refresh")
        saved.addWidget(self.again, 0, Qt.AlignmentFlag.AlignVCenter)
        self.again_cost = label("", "small", wrap=True)
        saved.addWidget(self.again_cost, 1, Qt.AlignmentFlag.AlignVCenter)
        self.saved_row.hide()
        words.addWidget(self.saved_row)
        self.ran = label("", "small", wrap=True)   # build26: "Quick check 12:01 · Deep check 12:03", when sent
        self.ran.hide()
        words.addWidget(self.ran)
        self.basis = label("", "small", wrap=True)   # "Read 14 of 16 descriptions · no research · no log"
        self.basis.hide()
        words.addWidget(self.basis)
        head.addLayout(words, 1)
        actions = FlowLayout(10)
        self.ai_button = tool("Check with AI", self.check_ai, "primary", "Sparkle")
        self.deep_button = tool("Deep check", self.check_deep, "secondary", "Search")
        self.log_button = tool("Add server log", self.add_log, "secondary", "Document")
        for control in (self.ai_button, self.deep_button, self.log_button):
            actions.addWidget(control)
        self.actions = QWidget()
        self.actions.setLayout(actions)
        self.actions.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        column.addLayout(head)
        column.addWidget(self.actions)
        self.cost = label("", "small", wrap=True)
        column.addWidget(self.cost)
        self.limit_state = StateCard()   # board M22: AI paused for the month, or the day's checks used up
        column.addWidget(self.limit_state)

        self.chips_box = QWidget()
        self.chips = FlowLayout(8)
        self.chips_box.setLayout(self.chips)
        column.addWidget(self.chips_box)
        self.activity = Activity("Checking")
        self.activity.hide()
        column.addWidget(self.activity)
        self.status = label("", "muted", wrap=True)
        self.status.hide()
        column.addWidget(self.status)
        self.still_working = label(mods_ai.STILL_WORKING, "small")
        self.still_working.hide()
        column.addWidget(self.still_working)
        self.retry = tool("Try again", self.try_again, "secondary", "Refresh")
        self.retry.hide()
        column.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignLeft)
        self.notice = label("", "warning-small", wrap=True)
        self.notice.hide()
        column.addWidget(self.notice)
        # What the last fix changed, with Undo where this place has one. It stays while the free check looks again,
        # and says so when that check still finds the same.
        self.outcome_row = QWidget()
        outcome = QHBoxLayout(self.outcome_row)
        outcome.setContentsMargins(0, 0, 0, 0)
        outcome.setSpacing(10)
        self.outcome = label("", "body", wrap=True)
        outcome.addWidget(self.outcome, 1)
        self.undo = tool("Undo", self.undo_fix, "secondary", "Back")
        self.undo.setAccessibleName("Undo Mod Doctor’s last change")
        outcome.addWidget(self.undo, 0, Qt.AlignmentFlag.AlignTop)
        self.outcome_row.hide()
        column.addWidget(self.outcome_row)
        # build27: the server's time ran out before everything was looked at. Calm, never an error: every
        # finding that came is below.
        self.partial_line = InfoLine(mods_ai.PARTIAL)
        self.partial_line.hide()
        column.addWidget(self.partial_line)
        self.cards_box = QVBoxLayout()
        self.cards_box.setSpacing(12)
        column.addLayout(self.cards_box)
        self.cards = []

        column.addStretch(1)
        foot = QHBoxLayout()
        foot.setSpacing(10)
        foot.addWidget(ai_chip(), 0, Qt.AlignmentFlag.AlignVCenter)
        foot.addWidget(label(AI_NOTE, "small", wrap=True), 1)
        column.addLayout(foot)
        self.redraw()
        mods_ai.read_limits(self, api, self.allowance, read_later, self.redraw)   # today's uses, free, when it answers
        if start:
            self.check_rules()

    # Calls -----------------------------------------------------------------------------------------------------
    def toast(self, title, body=""):
        if callable(self.toast_fn):
            self.toast_fn(title, body)

    def check_rules(self):
        """The free rules check: Steam's data only, nothing from today's allowance."""
        return self.run(False, False)

    def check_ai(self):
        """Check with AI: only ever from the player's press."""
        if self.allowance.spent("ai"):
            return False
        return self.run(True, False)

    def check_deep(self):
        if self.allowance.spent("deep") or self.busy:
            return False
        dialog = DeepDialog(self.window(), self.allowance.line("deep", self.clock()),
                            len(self.server_log.encode("utf-8")))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        return self.run(True, True)

    def check_again(self):
        """Check again on a stored answer: the same check with ``fresh``, which uses one check of the day (the
        words beside the button say so before the press)."""
        if not self.saved or self.busy or self.allowance.spent("ai") \
                or (self.saved_deep and self.allowance.spent("deep")):
            return False
        return self.run(True, self.saved_deep, fresh=True)

    def try_again(self):
        """The check that failed, once more. With mods that changed since the last answer: the free check."""
        self.looks_again = self.fixed is not None
        if self.stale():
            self.mods, self.last = self.subject.mods, (False, False)
        try:
            return self.run(*self.last)
        finally:
            self.looks_again = False

    def run(self, ai, deep, fresh=False):
        if self.busy or self.api is None:
            return False
        mods = tuple(self.mods)
        if not mods:
            self.result = None   # the last mod went: nothing is left of what was found
            self.fill()
            self.show_status(NO_MODS)
            return False
        if len(mods) > MAX_MODS:
            self.show_status(TOO_MANY)
            return False
        self.busy = "deep" if deep else "ai" if ai else "rules"
        self.last = (ai, deep, fresh)
        of_ai = self.fixed is not None and self.fixed.finding.origin == "ai"
        if not (self.looks_again or ai and of_ai):   # this check has nothing to say about the last fix
            self.fixed = None
            self.say("")
        api, map_id, server_log = self.api, self.subject.map_id, self.server_log if ai else None
        # Only named when there is something to name: older api stand-ins take neither argument.
        more = {"fresh": True} if fresh else {}
        settings = self.subject_settings()
        if settings is not None:
            more["settings"] = settings   # what the world, list or profile sets (build27); none for a mod list
        self.notice_words = ""
        self.wait()
        self.redraw()

        def work():
            try:
                return api.doctor(mods, ai=ai, deep=deep, map_id=map_id, log=server_log or None, **more), None
            except ModsError as error:
                return None, error

        read_later(self, "doctor", work, lambda answer: self.answered(mods, ai, deep, *answer))
        return True

    def subject_settings(self):
        """{key: value} the checked world, list or profile sets, inside mods/doctor's bounds; None for a subject
        without settings (a mod list, a draft, one mod)."""
        try:
            held = getattr(self.subject, "settings", None)
        except Exception:   # noqa: BLE001 - a check never fails because the settings couldn't be read
            log.warning("A Doctor check couldn't read the settings")
            return None
        return mods_api.doctor_settings(held)

    # Waiting -----------------------------------------------------------------------------------------------------
    def wait(self):
        """A check went out: after SLOW_AFTER seconds without its answer, Still working… shows."""
        self.waiting_since = self.clock()
        if not self.slow_timer.isActive():
            self.slow_timer.start()

    def waited(self):
        self.waiting_since = None
        self.slow_timer.stop()
        self.still_working.hide()

    def slow(self):
        return self.waiting_since is not None and self.clock() - self.waiting_since >= mods_ai.SLOW_AFTER

    def check_slow(self):
        """Once a second while a check is out."""
        set_shown(self.still_working, self.busy is not None and self.slow())

    def answered(self, mods, ai, deep, result, error):
        self.busy = None
        self.waited()
        kind = "deep" if deep else "ai"
        if error is not None:
            log.info("mods/doctor failed: %s", error.code)
            if self.fixed is not None:
                self.say(f"{self.fixed.words} {NOT_LOOKED}", self.fixed.undo)
            if mods_ai.daily_limit(error):
                self.allowance.refused(kind, error, self.clock())
                self.notice_words = f"{self.allowance.line(kind, self.clock())}. The rules check is still here."
                self.redraw()
                return
            if mods_ai.monthly_limit(error):
                self.allowance.pause(error.resumes_at)   # said once, under the AI buttons (render)
                self.redraw()
                return
            self.show_status(error_words(error), retry=error.code not in ("not_found", "invalid_request"))
            return
        self.status_words = ""
        if result.ai in ("used", "cached"):
            self.allowance.note(kind, result.left)   # a deep check's left is deep checks left
            self.server_log = ""   # it went with this check
        elif ai and result.ai == "unavailable":
            if result.ai_reason == mods_api.MONTHLY:
                self.allowance.pause(result.resumes_at)   # said once, under the AI buttons; rules check below
            elif result.ai_reason == "daily_limit":
                self.allowance.refused(kind, ModsError("daily_limit"), self.clock())
                self.notice_words = f"{self.allowance.line(kind, self.clock())}. The rules check below is complete."
            else:
                self.notice_words = "AI isn’t available right now. The rules check below is complete."
        kept = () if ai else self.kept_findings(mods)
        if kept:   # the free check doesn't look at them: they stay, with when the AI found them
            result = replace(result, findings=result.findings + kept, asked=self.result.asked)
        else:
            self.older = set()
        self.result = result
        self.checked_mods = mods
        self.judge(ai)
        self.remember()
        self.rules_at = result.checked_at
        if result.ai in ("used", "cached"):
            # when the AI really ran (checks.deep/quick; a cached answer's own time), not the reply's time
            sent = dict(result.checks or ())
            # fromCache says it; a server that doesn't send it yet says the same with ai "cached"
            stored = getattr(result, "from_cache", None)
            self.saved = stored is True or (stored is None and result.ai == "cached")
            self.saved_deep = deep
            # a stored answer's reply time is never shown as when the AI checked: without checks.* no time
            self.ai_at = (sent.get(result.asked) or sent.get("deep") or sent.get("quick")
                          or ("" if self.saved or result.ai == "cached" else result.checked_at))
        elif not kept:
            # No AI answer in this result (a rules check, or Check again that came back unavailable): the cards
            # below are this result's alone, so "Saved result" and the AI's time go with the answer they named.
            self.saved, self.saved_deep, self.ai_at = False, False, ""
        self.check_times = mods_ai.check_times(result, self.check_times)
        self.fill()
        self.redraw()

    # The order -------------------------------------------------------------------------------------------------
    def order_of(self, finding):
        return mods_ai.order_state(finding, self.mods, self.checked_mods,
                                   self.result.findings if self.result is not None else ())

    def order_again(self, _finding=None):
        """Check again on an order finding whose new order didn't come: the free check."""
        if self.busy:
            return False
        self.mods = self.subject.mods
        return self.check_rules()

    def settled(self):
        """The order findings of the newest answer that the list as it is now already fits."""
        return tuple(item for item in (self.result.findings if self.result is not None else ())
                     if self.order_of(item) == "fits")

    def remember(self):
        """A mod's details sheet shows what the newest answer found under Known issues for a day."""
        from .mod_sheet import remember_doctor
        settled = self.settled()
        remember_doctor(replace(self.result, findings=tuple(item for item in self.result.findings
                                                            if item not in settled)), self.checked_mods)

    def order_changed(self):
        """The list isn't the one that was checked any more: its order findings are worked out again."""
        if self.result is not None:
            self.remember()
            self.fill()
            self.redraw()

    # After a fix -----------------------------------------------------------------------------------------------
    fixed = None            # the fix just made: its finding, what it changed (words), its Undo, True when whole
    looks_again = False     # the check going out is the one after that fix

    def say(self, words, undo=None):
        """The line about the last fix; "" takes it away."""
        self.outcome.setText(words)
        self.undo_action = undo
        set_shown(self.undo, bool(words) and callable(undo))
        set_shown(self.outcome_row, bool(words))

    def undo_fix(self):
        """Undo, where the place the mods are in has one (New world): the mods as they were before the fix."""
        undo, self.fixed = self.undo_action, None
        if self.busy or not callable(undo):
            return False
        undo()
        self.mods = self.subject.mods
        self.order_changed()
        self.check_rules()
        self.say(UNDONE)
        return True

    def kept_findings(self, mods):
        """What the AI found before and nobody has dealt with, for a free check's answer: that check can't say
        anything about it, so it never makes it vanish as if it were solved. Left out: the finding just fixed, and
        one whose mods are all gone."""
        old = self.result.findings if self.result is not None else ()
        listed = {entry.id for entry in mods}
        kept = tuple(item for item in old if item.origin == "ai"
                     and not (self.fixed is not None and item == self.fixed.finding)
                     and (not item.mod_ids or listed & set(item.mod_ids)))
        self.older = {item for item in kept if item in self.older or loading(mods) != loading(self.checked_mods)}
        return kept

    def judge(self, ai):
        """The check after a fix answered: is the finding really gone? Said beside what the fix changed."""
        fixed = self.fixed
        if fixed is None:
            return
        if any(same_as(item) == same_as(fixed.finding) and self.order_of(item) != "fits"
               for item in self.result.findings):
            self.say(f"{fixed.words} {STILL_THERE}", fixed.undo)
        elif fixed.finding.origin == "ai" and not ai:
            self.say(f"{fixed.words} {ONLY_AI}", fixed.undo)
        else:
            self.say(fixed.words, fixed.undo)

    # Showing ---------------------------------------------------------------------------------------------------
    status_words = ""
    rules_at = ""
    ai_at = ""
    saved = False           # the AI answer on screen is a stored one (fromCache true)
    saved_deep = False      # and it was a Deep check's
    retry_shown = False
    checked_mods = ()
    check_times = None      # {"rules" | "quick" | "deep": ISO time}: which checks ran on this subject, and when

    def show_status(self, words, retry=False):
        self.busy = None
        self.waited()
        self.status_words = words
        self.retry_shown = retry
        self.redraw()

    def meta_text(self):
        count = len(self.mods)
        parts = [f"{count} mod" + ("" if count == 1 else "s")]
        if self.busy == "rules":
            parts.append("checking…")
        elif self.rules_at and "rules" not in self.check_times:   # else the line under it says when each check ran
            parts.append(f"rules ran {mods_ai.ago(self.rules_at)}")
        if self.busy in ("ai", "deep"):
            parts.append("AI is checking…")
        elif self.ai_at and not self.saved and not {"quick", "deep"} & set(self.check_times):   # a stored answer has its own line (saved_words)
            parts.append(f"AI checked {mods_ai.ago(self.ai_at)}")
        return f"{self.subject.name} · " + " · ".join(parts)

    def saved_words(self):
        """"Saved result · checked 3 h ago": the time the AI really ran, or no time when the server sent none."""
        when = mods_ai.ago(self.ai_at)
        return f"{SAVED} · checked {when}" if when else SAVED

    def again_words(self, now):
        """What Check again costs, before the press: one of today's checks, and how many are left when known."""
        kind = "deep" if self.saved_deep else "ai"
        if self.allowance.paused or self.allowance.spent(kind) or self.allowance.spent("ai"):
            return self.allowance.line(kind if self.allowance.spent(kind) else "ai", now)
        left = self.allowance.quota(kind).left
        words = f"Uses 1 of today’s {mods_ai.NOUN[kind][1]}"
        return words if left is None else f"{words} · {left} left"

    def redraw(self):
        now = self.clock()
        self.meta.setText(self.meta_text())
        ran = mods_ai.ran_words(self.check_times)
        if self.ran.text() != ran:
            self.ran.setText(ran)
            self.ran.setAccessibleName(f"Checks that ran: {ran}" if ran else "")
        set_shown(self.ran, bool(ran))
        shown = self.saved and self.busy not in ("ai", "deep")
        if shown:
            self.saved_line.setText(self.saved_words())
            self.again_cost.setText(self.again_words(now))
            kind = "deep" if self.saved_deep else "ai"
            self.again.setEnabled(self.busy is None and self.api is not None and bool(self.mods)
                                  and not self.allowance.spent("ai") and not self.allowance.spent(kind))
        set_shown(self.saved_row, shown)
        basis = mods_ai.basis_words(getattr(self.result, "basis", None))
        if self.basis.text() != basis:
            self.basis.setText(basis)
        set_shown(self.basis, bool(basis))
        idle = self.busy is None and self.api is not None and bool(self.mods)
        self.ai_button.setEnabled(idle and not self.allowance.spent("ai"))
        self.deep_button.setEnabled(idle and not self.allowance.spent("deep") and not self.allowance.spent("ai"))
        self.log_button.setEnabled(self.busy is None)
        self.undo.setEnabled(self.busy is None)
        stale = self.stale()
        for card_ in self.cards:
            # what was found on the mods as they were is never done to the mods as they are: off until a new answer
            for name in CARD_BUTTONS:
                if getattr(card_, name, None) is not None:
                    getattr(card_, name).setEnabled(self.busy is None and (not stale or name == "again"))
        size = len(self.server_log.encode("utf-8"))
        self.log_button.setText(f"Server log · {mods_ai.size_words(size)}" if size else "Add server log")
        deep = self.allowance.line("deep", now)
        if self.allowance.paused:
            self.cost.setText(f"{FREE} · {self.allowance.paused_line()}")
        else:
            # "3 of 3 deep checks left today" names the button itself; what one use costs doesn't
            deep = f"Deep check: {deep[0].lower()}{deep[1:]}" if deep.startswith("Uses") else deep
            self.cost.setText(f"{FREE} · {self.allowance.line('ai', now)} · {deep}")
        state = mods_ai.limit_state(self.allowance, now)
        self.limit_state.set(*(state or ("Info", "")))
        set_shown(self.activity, self.busy is not None)
        busy_words = {"rules": "Checking the mods against Steam…", "ai": "Checking with AI…",
                      "deep": "Deep check running. It can take a minute…"}.get(self.busy, "")
        words = busy_words or self.status_words or (mods_ai.ORDER_CHANGED if stale else "")
        self.status.setText(words)
        set_shown(self.status, bool(words))
        self.retry.setText(AGAIN if stale else "Try again")
        set_shown(self.retry, (stale or bool(self.status_words) and self.retry_shown) and self.busy is None)
        self.notice.setText(self.notice_words)
        set_shown(self.notice, bool(self.notice_words))
        # the newest answer was cut short: said until the next answer, not while a new check runs
        set_shown(self.partial_line, bool(getattr(self.result, "partial", False)) and self.busy is None
                  and not self.status_words)

    def fill(self):
        """Cards for the newest answer, built once per answer."""
        for old in self.cards:
            self.cards_box.removeWidget(old)
            old.hide()
            old.deleteLater()
        while self.chips.count():
            item = self.chips.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self.cards = []
        result = self.result
        if result is None:
            return
        mods = self.checked_mods
        groups = mods_ai.group(result, mods, self.settled())
        known = mods_ai.names(mods, result.mods)
        self.known = known
        not_enough = mods_ai.not_enough(result)
        for label_ in LABELS:
            if groups.counts[label_]:
                # Findings are counted as findings; what these two hold are mods, and say so
                count = groups.counts[label_]
                if label_ in ("no_known_issues", "unknown"):
                    count = f"{count} of {len(mods)} mod{'' if len(mods) == 1 else 's'}"
                chip = (not_enough_chip(count) if not_enough and label_ == "no_known_issues"
                        else label_chip(label_, count))
                self.chips.addWidget(chip)
        if not_enough and not groups.counts["no_known_issues"]:
            self.chips.addWidget(not_enough_chip())   # said once, also when every mod has a finding
        # The answer's own words speak of its findings: with every one of them settled they would still tell of a problem
        if result.summary and (groups.findings or not_enough or not groups.settled):
            summary = label(result.summary, "body", wrap=True)
            summary.setObjectName("doctorSummary")
            self.cards.append(summary)
        rollback = self.rollback_versions()
        for finding in groups.findings + groups.settled:
            note = self.no_button(finding)
            old = finding in self.older
            self.cards.append(FindingCard(finding, known, None if note or mods_ai.only_says(finding) else self.open_fix,
                                          result.mods,
                                          self.open_rollback if rollback and not old else None, rollback,
                                          asked=getattr(result, "asked", ""),
                                          on_show=self.show_row if getattr(self.subject, "shows_rows", False)
                                          and not old else None,
                                          on_setting=self.open_setting if self.shows_settings() and not note
                                          else None, note=note, order=self.order_of(finding),
                                          rivals=len(mods_ai.rivals(finding, self.mods, mods, result.findings)),
                                          on_again=None if self.stale() else self.order_again))
        if groups.unknown:
            self.cards.append(GroupCard("unknown", groups.unknown, known))
        if groups.clean:
            self.cards.append(GroupCard("no_known_issues", groups.clean, known, not_enough=not_enough))
        for card_ in self.cards:
            self.cards_box.addWidget(card_)
        self.chips_box.updateGeometry()

    # Fixes ------------------------------------------------------------------------------------------------------
    def no_button(self, finding):
        """Why a finding has no fix button though the check named a fix: Connect can't do it, or it is done. "" when
        its button does what it says. (An order finding has its own words: mods_ai.order_state.)"""
        if self.order_of(finding) == "fits":
            return ""
        if finding in self.older:
            return mods_ai.OLDER
        facts = self.result.mods if self.result is not None else ()
        fix = mods_ai.effective_fix(finding.fix, facts)
        kind = fix.kind if fix is not None else ""
        if kind == "redownload":
            return mods_ai.GET_AGAIN
        if kind == "setting":
            known = getattr(self.subject, "has_setting", None)
            return "" if not self.shows_settings() or not callable(known) or known(fix.setting_keys) \
                else mods_ai.NOT_IN_EDITOR
        if kind in ("add", "remove", "disable") and mods_ai.apply_fix(self.mods, fix, facts) is None:
            return mods_ai.ALREADY
        needs = mods_ai.needed_by(self.mods, fix, facts) if fix is not None else ()
        return mods_ai.NEEDED.format(who=mods_ai.name_of(needs[0], mods_ai.names(self.mods, facts))) if needs else ""

    def stale(self):
        """The mods aren't the ones the findings on screen were made for: changed since, or no answer yet after a
        fix. Then no finding can be pressed, only Check again."""
        return self.result is not None and loading(self.mods) != loading(self.checked_mods)

    def old_card(self, finding):
        """True, and said, when a finding was pressed that was made for other mods than there are now."""
        self.mods = self.subject.mods
        if not self.stale():
            return False
        if self.order_of(finding) == "fits":
            self.toast("Nothing to fix", mods_ai.ORDER_FITS)
        else:
            self.toast("Nothing was changed", f"{mods_ai.ORDER_CHANGED} Check again first.")
        self.order_changed()
        return True

    def open_fix(self, finding):
        """A fix's preview. An "add" first asks Steam (mods/lookup, free, off the UI thread) about the ids not in
        the list yet: an AI may name a mod that doesn't exist, isn't for ARK or was banned."""
        if self.busy or self.looking or mods_ai.only_says(finding) or self.old_card(finding):
            return False
        present = {entry.id for entry in self.mods}
        new = [mod_id for mod_id in finding.fix.mod_ids if mod_id not in present]
        if finding.fix.kind != "add" or not new or not self.subject.can_edit:
            return self.show_fix(finding)
        self.looking = True
        api = self.api

        def done(steam):
            self.looking = False
            self.show_fix(finding, steam)

        read_later(self, "fix lookup", lambda: mods_ai.check_on_steam(api, new), done)
        return True

    def show_row(self, finding):
        """Show in list, on an order finding: the list's page at the row of the mod that should move."""
        fix = finding.fix
        if self.busy or fix is None or not fix.mod_ids or self.old_card(finding):
            return False
        edge = mods_ai.order_edge(finding, self.checked_mods)
        moves = mods_ai.plan(fix, self.mods, about=finding.mod_ids).moves
        who = edge[0] if edge else moves[0][0] if moves else fix.mod_ids[0]
        return bool(self.subject_call("show_row", who, default=False))

    def shows_settings(self):
        """This subject has a place where its settings are changed, and it can be opened from here (not a mod
        list, a Builder draft or one mod: those findings show without the button)."""
        try:
            return bool(getattr(self.subject, "shows_settings", False))
        except Exception:   # noqa: BLE001 - as subject_call: a fact that can't be read is a no
            return False

    def open_setting(self, finding):
        """Open setting, on a finding about a setting: the place this subject's settings are changed (a world's
        Settings tab, a profile's settings editor), with the settings the finding names lit for a moment. One
        that isn't in the editor opens it unlit, with a line saying so. Nothing is changed."""
        fix = finding.fix
        if self.busy or fix is None or fix.kind != "setting" or self.old_card(finding):
            return False
        over = self.window()   # the Doctor over a world's page is a dialog: it closes once the tab is open
        if self.subject_call("open_settings", tuple(fix.setting_keys), default=None) is None:
            return False
        if isinstance(over, QDialog) and shiboken6.isValid(over):
            over.accept()
        return True

    def subject_call(self, name, *args, default=None):
        method = getattr(self.subject, name, None)
        if not callable(method):
            return default
        try:
            return method(*args)
        except Exception:   # noqa: BLE001 - a fix never fails because a fact couldn't be read
            log.warning("A Doctor fix couldn't read %s", name)
            return default

    def rollback_versions(self):
        return self.subject_call("rollback_versions", default={}) or {}

    def show_fix(self, finding, steam=None):
        from .. import mod_saves
        facts = self.result.mods if self.result is not None else ()
        fix = mods_ai.effective_fix(finding.fix, facts)
        if self.old_card(finding) or self.no_button(finding) or fix.kind == "reorder" and self.order_of(finding) != "fix":
            return False
        runs = self.subject_call("runs", default="")
        plan = mods_ai.plan(fix, self.mods, facts, where=self.subject.where, steam=steam, saves=mod_saves.owners(),
                            running=runs == "here", elsewhere=runs == "elsewhere", about=finding.mod_ids)
        known = mods_ai.names(self.mods, facts)
        if steam is not None:
            known.update(steam.titles)
        dialog = FixDialog(self.window(), plan, known, allowed=self.subject.can_edit, blocked=self.subject.blocked)
        if (dialog.exec() != QDialog.DialogCode.Accepted or not self.subject.can_edit or plan.after is None
                or plan.blocked):
            return False
        if plan.confirm == "Save, then turn off" and runs == "here":
            if not self.subject_call("save_first", default=False):
                self.refused(mods_ai.SAVE_FAILED)
                return False
            self.toast("Saving the world", "Then the mod is turned off for its next start.")
        self.busy = "rules"
        self.redraw()
        undo = self.subject_call("undo")
        self.subject.apply(self, plan.after, lambda problem, note: self.applied(plan, problem, note, finding, known,
                                                                                undo))
        return True

    def open_rollback(self, finding):
        """Roll back… (board M15): a preview first, the owner only, and only while the world is stopped."""
        if self.busy or self.looking or self.old_card(finding):
            return False
        kept = self.rollback_versions()
        versions = {mod_id: kept[mod_id] for mod_id in finding.mod_ids if mod_id in kept}
        if not versions:
            return False
        facts = self.result.mods if self.result is not None else ()
        known = mods_ai.names(self.mods, facts)
        who = mods_ai.joined(mods_ai.name_of(mod_id, known) for mod_id in versions)
        days = {day for _version, day in versions.values()}
        plan = mods_ai.rollback_plan(who, days.pop() if len(days) == 1 else "",
                                     running=bool(self.subject_call("running", default=False)))
        dialog = FixDialog(self.window(), plan, known, allowed=self.subject.can_edit, blocked=self.subject.blocked)
        if dialog.exec() != QDialog.DialogCode.Accepted or not self.subject.can_edit or plan.blocked:
            return False
        if not self.subject_call("roll_back", {mod_id: version for mod_id, (version, _) in versions.items()},
                                 default=False):
            self.refused("The roll back can’t start now. Stop the world and try again.")
            return False
        self.toast(f"Rolling back {who}", "No download: the kept files are checked, then put back.")
        return True

    def refused(self, problem):
        """A fix that didn't happen: said over the page, and above the findings until the next check."""
        self.toast("Nothing was changed", problem)
        self.say(f"Nothing was changed. {problem}")

    def applied(self, plan, problem, note, finding, known, undo=None):
        """``finding``'s fix came back. What is said is what the list has now, never what was planned."""
        self.busy = None
        before, self.mods = self.mods, self.subject.mods
        if self.mods != before:
            self.order_changed()   # also when the check below can't reach sharever.app
        if problem:
            if self.order_of(finding) == "fits":   # the newest list has that order already
                self.toast("Nothing to fix", mods_ai.ORDER_FITS)
                self.say("")
            else:
                self.refused(problem)
            self.redraw()
            if self.stale():   # the newest version was read instead: look at that one
                self.look_again()
            return
        words = mods_ai.change_words(before, self.mods, known, finding.mod_ids)
        if loading(self.mods) == loading(plan.after):
            self.toast(plan.confirm, note)
            words = f"{words} {note}"
        else:
            self.toast("Not all of it was changed", NOT_WHOLE)
            words = f"{words} {NOT_WHOLE}".strip()
        self.fixed = SimpleNamespace(finding=finding, words=words, undo=undo)
        self.say(words, undo)
        self.look_again()

    def look_again(self):
        """The free check on the mods as they are now, by itself after every change. The old findings can't be pressed
        until it answers, and what was said about the change stays."""
        self.looks_again = True
        self.check_rules()
        self.looks_again = False

    # Server log -----------------------------------------------------------------------------------------------
    def add_log(self):
        dialog = LogDialog(self.window(), self.server_log)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.server_log = dialog.cleaned.text
        self.redraw()


class DoctorDialog(Dialog):
    """The Doctor over a world's page: the same panel, scrolling inside a wide dialog."""

    WIDTH = LARGE
    TALL, SHORT = 520, 220   # the panel's own scrolling part: as it should be, and at the least

    def __init__(self, parent, subject, api, toast=None):
        super().__init__(parent, f"Mod Doctor · {subject.name}", confirm="Close", cancel=None, header_icon="Sparkle",
                         close_x=True)
        self.setMinimumWidth(self.WIDTH)
        self.panel = DoctorPanel(subject, api, toast)
        self.panel.heading.hide()
        # The dialog's own colour, as its other scrolling dialogs (22 Dec, shot 10: the viewport filled itself with
        # the window's darker colour, a well inside the dialog), the content clear of the scroll bar
        self.scroll = scroll = QScrollArea()
        scroll.setObjectName("dialogScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.viewport().setAutoFillBackground(False)
        holder = QWidget()
        holder.setObjectName("dialogContent")
        inset = QVBoxLayout(holder)
        inset.setContentsMargins(0, 0, SCROLL_ROOM, 0)
        inset.setSpacing(0)
        inset.addWidget(self.panel)
        scroll.setWidget(holder)
        holder.setAutoFillBackground(False)   # setWidget turns it on: the window's colour again
        scroll.setMinimumHeight(self.TALL)
        self.body.addWidget(scroll)

    def fit(self):
        """On a small screen the panel's part gets shorter: the dialog scrolling too showed two bars side by side."""
        if self.scroller is None and hasattr(self, "scroll"):
            screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
            self.scroll.setMinimumHeight(self.TALL)
            self.scroll.setMaximumHeight(16777215)
            self.flush_layouts()
            self.layout().invalidate()
            over = self._needed(self.layout(), max(self.width(), self.WIDTH)) - self.room(screen)
            if over > 0:
                # exactly that: with many findings the panel would like more than its least height
                self.scroll.setFixedHeight(max(self.SHORT, self.TALL - over))
        super().fit()


def api_for(ctx):
    """ModsApi for ``ctx`` while sharever.app has the 0.5.0 routes, else None."""
    from ..mods_api import ModsApi
    social = getattr(ctx, "social", None)
    features = getattr(social, "features", None)
    has = getattr(features, "has", None)
    post = getattr(getattr(social, "client", None), "mods_post", None)
    if not (callable(has) and has("modlists") and callable(post)):
        return None
    return ModsApi(post)


def open_for_world_tab(tab):
    """Check with Mod Doctor from a world's Mods tab; fixes become the tab's unsaved changes."""
    menu = getattr(tab.call, "__self__", None)
    ctx = getattr(menu, "ctx", None)
    api = api_for(ctx)
    toast = getattr(tab, "toast", None)
    if api is None:
        if callable(toast):
            toast("Mod Doctor isn’t ready yet", NOT_LIVE)
        return None
    dialog = DoctorDialog(tab.window(), WorldTabSubject(tab, ctx), api, lambda title, body="": toast(title, body))
    dialog.exec()
    return dialog
