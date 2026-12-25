"""The Mods page's Community tab (0.5.0, boards M11 and M12): public lists and profiles anyone can find.

Laid out like Browse (0.5.7): search by name, one tag at a time, most followed or newest, and the same square cards. A
press on a card's picture follows the list; Details opens it, with its tags, Save a copy and Report. Your own lists
stand among the others, marked Yours; one that is hidden while reports are checked comes first, and its Details asks
for a review. Publish a list puts one of yours here; Unpublish, on the list's own screen, takes it out again.

Every call goes to sharever.app off the UI thread (background.read_later) and a failure says so calmly. Nothing
here changes a world: following a list never does. Nothing logs a list's name, a reason or a note.

The Mods page wires this in with one hook (``attach``): the tab's panel is this widget.
"""

import logging
import re
import time

from PySide6.QtCore import QObject, QPoint, QRect, QSize, QTimer, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QGridLayout, QHBoxLayout, QLabel, QLayout, QLineEdit,
                               QPlainTextEdit, QStyle, QStyleOptionComboBox, QVBoxLayout, QWidget,
                               QWidgetItem)

from ..background import NewestRead, read_later
from ..components import Dialog, Skeleton, button, chevron_icon, icon, label, plain_tip, set_shown
from .. import list_changes, list_pictures, mods_moderation
from ..mod_tags import LIST_TAG_WORDS, tag_label
from ..mods_api import REQUESTS, ModsApi, ModsError, TAGS
from ..mods_moderation import REASONS, link_problem, plain_text, report_reason, short_date
from .common import MODS
from ..plain_buttons import QRadioButton
from ..theme import Select
from .mods_art import GAP, PictureCard, columns_for, side_for
from .mods_dialogs import choice_rows, elide_choice
from .mods_parts import KIND_ICONS, KIND_WORDS, EmptyState, size_part

log = logging.getLogger("sharever.mods_community")

SORTS = (("followers", "Most followed"), ("newest", "Newest"))
TAG_WORDS = LIST_TAG_WORDS   # the one label map every tag is shown through (mod_tags)
TAG_MAX = 5              # modlists/save: at most 5 tags, from mods_api.TAGS
DESCRIPTION_MAX = 600    # modlists/save: description up to 600
NAME_MAX = 80
PICK_ROWS = 168          # the list choices' most height in Publish, so the fields under them fit
PUBLISH_PER_DAY = 3      # the server's rules (0078): publishes a day, lists in Community at once
PUBLIC_MAX = 10
FRESH_S = 120            # opening the tab again within this reads nothing new
MINE_FRESH_S = 60        # your own lists are read again with a filter change only when older than this
# The counters read each route's own limit (mods_api.REQUESTS): a report's words after its reason's title, and a
# review's note.
WORDS_MAX = mods_moderation.WORDS_MAX
NOTE_MAX = REQUESTS["modlists/review"]["properties"]["note"]["maxLength"]

NOT_YET = "Community lists aren’t on Sharever yet. They turn on by themselves when Sharever has them."
LOADING = "Loading Community…"
EMPTY = ("Globe", "No lists in Community yet", "Publish one of yours to be the first.")
NOTHING_FOUND = ("Search", "Nothing matches", "Try other words or another tag.")
FIND = "Find a list"
PUBLISH_DETAIL = ("Anyone can find it, follow it and save a copy. Every mod in it must be on the Steam Workshop. "
                  "Followers and worlds that use it don’t change.")
PUBLISH_RULES = f"Up to {PUBLISH_PER_DAY} publishes a day and {PUBLIC_MAX} lists in Community at once."
NOTHING_TO_PUBLISH = "Every list of yours is in Community already. Make a list under My lists first."
HIDDEN_LINE = "Out of Community while it is checked{reason}. It still works for you, your followers and your worlds."
# Why a list is hidden (0078 hidden.reason: reports | rules | spam | blocked); another word says nothing more.
HIDDEN_REASONS = {"reports": ". Players reported it", "rules": ". It doesn’t follow the Community rules",
                  "spam": ". It was marked as spam", "blocked": ". Publishing is blocked for your account"}
ASKED_LINE = "Review asked {when}. A notice arrives when it is decided."
# The owner's notice when one of their public lists is hidden after reports (22 Dec): once per hide.
UNDER_REVIEW = "Your list is under review"
UNDER_REVIEW_LINE = "{name} is hidden from Community until a moderator looks."
BACK_IN = "Back in Community"
BACK_IN_LINE = "Anyone can find and follow {name} again."
NOTICED_MAX = 20         # local.HIDDEN_NOTICED_LIMIT
DESCRIPTION_HINT = "What’s in it and who it’s for. Plain text, no links."
CHANGED_MEANWHILE = "This list changed meanwhile. Choose it again to see the newest version."
REVIEW_DETAIL = "{name} gets looked at by hand. Until then it stays out of Community."
NO_NOTE = "No note added."
REPORT_PRIVATE = "The owner doesn’t see who reported it."
REPORTED = "Reported. Thank you."
ERRORS = {"network": "Connect couldn’t reach Sharever. It tries again when you open this tab.",
          "unauthorized": "Sign in to your Sharever account to see Community lists.",
          "rate_limited": "Sharever asked Connect to slow down. Try again in a minute.",
          "not_found": "That list isn’t in Community any more."}
GENERIC = "Something went wrong on Sharever. Try again in a moment."


def error_text(error):
    return ERRORS.get(getattr(error, "code", ""), GENERIC)


def plural(count, word):
    return f"{count} {word}" + ("" if count == 1 else "s")


def report_error(error):
    """What a refused report says (board M12: the daily limit, a new account)."""
    code, reason = getattr(error, "code", ""), getattr(error, "reason", None)
    if code in ("daily_limit", "rate_limited") and getattr(error, "status", None) == 429:
        limit = getattr(error, "limit", None)
        return (f"{limit} reports a day is the limit. The next one is free tomorrow." if limit
                else "That’s today’s limit for reports. The next one is free tomorrow.")
    if code == "forbidden" or reason in ("account_too_new", "account_age", "too_new"):
        days = getattr(error, "limit", None)
        return (f"Reporting opens when an account is {days} days old." if days
                else "Reporting opens once an account is a few days old.")
    if code == "conflict":
        return "This list is reported from your account already."
    return error_text(error)


LINK_KEY = "\0link"   # in publish_error's names: what link_problem said about the list refused for a link


def publish_error(error, names=None):
    """What a refused publish says: the mods Steam couldn't confirm by name, or the limit that was reached."""
    names = names or {}
    code, reason, limit = getattr(error, "code", ""), getattr(error, "reason", None), getattr(error, "limit", None)
    if reason == "not_verified":
        ids = getattr(error, "mod_ids", ()) or ()
        shown = [names.get(mod_id) or mod_id for mod_id in ids[:4]]
        more = f" and {len(ids) - 4} more" if len(ids) > 4 else ""
        what = ", ".join(shown) + more if shown else "Some mods"
        return f"Steam couldn’t confirm {what}. Remove or replace {'it' if len(ids) == 1 else 'them'}, then publish."
    if code == "daily_limit":
        return f"{limit or PUBLISH_PER_DAY} publishes a day is the limit. Try again tomorrow."
    if code == "limit_reached":
        return f"{limit or PUBLIC_MAX} of your lists can be in Community at once. Unpublish one first."
    if reason == "no_links":   # field is always "description": the words say which field really has it
        return names.get(LINK_KEY) or ("Sharever found a link in the name or description. Take it out, "
                                       "then publish.")
    if code == "conflict":
        return CHANGED_MEANWHILE
    return error_text(error)


def review_error(error):
    reason = getattr(error, "reason", None)
    if reason == "already_asked":
        return "A review is asked already. A notice arrives when it is decided."
    if reason == "not_hidden":
        return "This list isn’t hidden any more."
    return error_text(error)


def card_by(item):
    """"by Bence · 12 followers"."""
    return " · ".join(part for part in (f"by {item.owner}" if item.owner and not item.mine else "",
                                        plural(item.followers, "follower") if item.followers is not None else "") if part)


def card_line(item):
    """"12 mods · 7.1 GB": the size when sharever.app knows it."""
    parts = [plural(item.mod_count, "mod") if item.kind != "settings" or item.mod_count else "Settings only"]
    size = size_part(item, parts)
    return " · ".join((*parts, size) if size else parts)


def own_line(item):
    """The words under one of your lists in Community: how it's doing, and while hidden what happens."""
    if item.hidden is None:
        bits = [plural(item.mod_count, "mod")] if item.kind != "settings" or item.mod_count else []
        if item.followers is not None:
            bits.append(plural(item.followers, "follower"))
        return " · ".join(bits)
    if item.hidden.review_asked:
        return ASKED_LINE.format(when=short_date(item.hidden.at) or "already")
    reason = item.hidden.reason
    return HIDDEN_LINE.format(reason=HIDDEN_REASONS.get(reason, ""))


def in_community(item):
    return item.visibility == "public" and item.hidden is None


# The model -------------------------------------------------------------------------------------------------------
class CommunityModel(QObject):
    """Community lists by the chosen search, kind, tag and sort, and your own lists, read off the UI thread."""

    changed = Signal()
    failed = Signal(str)                 # words for a toast
    others_changed = Signal(tuple)       # scopes the rest of the Mods page should read again

    def __init__(self, ctx, api=None):
        super().__init__()
        self.ctx = ctx
        self._api = api
        self.query, self.kind, self.tag, self.sort = "", "", "", "followers"
        self.lists, self.next_page, self.error = None, None, None
        self.mine, self.mine_error = None, None
        self.mine_at = None              # time.monotonic() your own lists were last read (None: read them again)
        self.loading = False
        self.loaded_at = None
        self.generation = 0
        self.busy = set()                # list ids with a call on its way
        self.reads = NewestRead(self, "community lists")   # a new search never waits for a slow old one
        list_changes.changes.changed.connect(self.list_changed)   # what a write did, on whichever page it was pressed

    @property
    def api(self):
        if self._api is None:
            client = getattr(getattr(self.ctx, "social", None), "client", None)
            post = getattr(client, "mods_post", None)
            if callable(post):
                self._api = ModsApi(post)
        return self._api

    @property
    def live(self):
        features = getattr(getattr(self.ctx, "social", None), "features", None)
        has = getattr(features, "has", None)
        return bool(callable(has) and has("modlists"))

    @property
    def filtered(self):
        return bool(self.query or self.kind or self.tag)

    def list_changed(self, list_id, now):
        """One of your lists was saved, published, unpublished, shared or deleted, here or on another page."""
        before = self.mine, self.lists
        if self.mine is not None:
            self.mine = list_changes.apply(self.mine, list_id, now, new=True)
        if self.lists is not None:
            self.lists = list_changes.apply(self.lists, list_id, now, in_community)
        self.mine_at = self.loaded_at = None   # read again when the tab is opened next
        if (self.mine, self.lists) != before:
            self.changed.emit()

    def shown(self):
        """The cards, in order: a list of yours that is hidden (it needs you), then Community as it answered. Yours
        that its answer doesn't have yet stand first too, while nothing is searched for."""
        lists = tuple(self.lists or ())
        if self.filtered:
            return lists
        there = {item.id for item in lists}
        return tuple(item for item in self.published() if item.id not in there) + lists

    def stale(self):
        return self.loaded_at is None or time.monotonic() - self.loaded_at > FRESH_S

    def set_filter(self, *, query=None, kind=None, tag=None, sort=None):
        before = (self.query, self.kind, self.tag, self.sort)
        if query is not None:
            self.query = " ".join(query.split())[:80]
        if kind is not None:
            self.kind = kind
        if tag is not None:
            self.tag = tag if tag in TAGS else ""
        if sort is not None:
            self.sort = sort
        if (self.query, self.kind, self.tag, self.sort) != before:
            self.lists, self.next_page, self.error = None, None, None   # never the old search's lists under the new
            self.load(mine=None)

    def load(self, more=False, mine=True):
        """The first page for the filters (or the next one with ``more``), and your own lists. ``mine`` None (a
        filter change): your lists only when they are older than MINE_FRESH_S or a change of yours made them
        stale (they used to be read again, up to three pages, on every filter change: 22 Dec review)."""
        api = self.api
        if api is None or not self.live:
            self.changed.emit()
            return False
        if more and not self.next_page:
            return False
        if not more:
            self.generation += 1
            if mine or self.mine_at is None or time.monotonic() - self.mine_at > MINE_FRESH_S:
                self.load_mine()
        generation, page, started = self.generation, (self.next_page if more else 1), list_changes.changes.serial
        query, kind, tag, sort = self.query, self.kind, self.tag, self.sort
        self.loading = True
        self.changed.emit()

        def work():
            try:
                return api.lists("community", q=query or None, kind=kind or None, tag=tag or None, sort=sort,
                                 page=page), None
            except ModsError as error:
                return None, error

        def done(answer):
            if generation != self.generation:
                return   # the filters changed while this was on its way
            found, error = answer
            self.loading = False
            if error is None:
                known = self.lists if more and self.lists is not None else ()
                seen = {item.id for item in known}
                self.lists = tuple(known) + tuple(
                    item for item in list_changes.catch_up(found.lists, started, in_community) if item.id not in seen)
                self.next_page, self.error = found.next_page, None
                self.loaded_at = time.monotonic()
            else:
                log.info("modlists/list (community) failed: %s", error.code)
                self.error = error_text(error)
            self.changed.emit()

        self.reads.ask(work, done, read_later)
        return True

    def load_mine(self):
        api, started = self.api, list_changes.changes.serial
        if api is None:
            return

        def work():
            try:
                found, page = [], 1
                while page and page <= 3:   # an account keeps at most 50 lists: three pages of 24
                    answer = api.lists("mine", page=page)
                    found.extend(answer.lists)
                    page = answer.next_page
                return tuple(found), None
            except ModsError as error:
                return None, error

        def done(answer):
            found, error = answer
            if error is None:
                found = list_changes.catch_up(found, started, new=True)
                self.mine, self.mine_error = found, None
                self.mine_at = time.monotonic()
                notice_hidden(self.ctx, found)
            else:
                log.info("modlists/list (mine) failed: %s", error.code)
                self.mine_error = error_text(error)
            self.changed.emit()

        read_later(self, "community mine", work, done)

    def published(self):
        """Your lists in Community: public, or hidden while reports are checked."""
        return tuple(item for item in self.mine or () if item.visibility == "public" or item.hidden is not None)

    def publishable(self):
        return tuple(item for item in self.mine or () if item.visibility != "public" and item.hidden is None)

    def act(self, key, item, call, then=None, fail=None, words=error_text):
        """``call(api)`` off the UI thread for ``item``; ``then(result)`` after, else ``fail(words)`` or a toast."""
        api = self.api
        if api is None or (item is not None and item.id in self.busy):
            return False
        if item is not None:
            self.busy.add(item.id)
            self.changed.emit()

        def work():
            try:
                return call(api), None
            except ModsError as error:
                return None, error

        def done(answer):
            result, error = answer
            if item is not None:
                self.busy.discard(item.id)
            if error is not None:
                log.info("A Community action (%s) failed: %s", key, error.code)
                text = words(error)
                (fail or self.failed.emit)(text)
                self.changed.emit()
                return
            if then is not None:
                then(result)
            self.changed.emit()

        read_later(self, f"community {key} {item.id if item is not None else ''}", work, done)
        return True

    def replace(self, item):
        """Show ``item``'s new state in place (Follow, Unfollow) without reading the page again."""
        if self.lists is not None:
            self.lists = tuple(item if old.id == item.id else old for old in self.lists)

    def follow(self, item, after=None):
        """``after()``: once it is followed (the list's own page reads itself again)."""
        from dataclasses import replace

        def then(_id):
            self.replace(replace(item, following=True, followers=(item.followers or 0) + 1
                                 if item.followers is not None else None))
            self.others_changed.emit(("following",))
            if after is not None:
                after()
        return self.act("follow", item, lambda api: api.follow(item.id), then)

    def unfollow(self, item):
        from dataclasses import replace

        def then(_result):
            self.replace(replace(item, following=False, followers=max(0, item.followers - 1)
                                 if item.followers is not None else None))
            self.others_changed.emit(("following",))
        return self.act("unfollow", item, lambda api: api.unfollow(item.id), then)

    def save_copy(self, item, then=None):
        def copy(api):
            full = api.get(item.id)
            return api.save(name=f"{full.name} (copy)"[:80], mods=full.mods, kind=full.kind,
                            description=full.description, settings=full.settings, forked_from=full.id,
                            game=full.game_id)

        def saved(made):
            self.load_mine()
            self.others_changed.emit(("mine",))
            if then is not None:
                then(made)
        return self.act("copy", item, copy, saved)

    def report(self, item, choice, words, then, fail):
        reason = report_reason(choice, words)
        return self.act("report", item, lambda api: api.report(item.id, reason), then, fail, report_error)

    def details(self, item, then, fail):
        """The whole list (its description) for Publish's fields."""
        return self.act("details", item, lambda api: api.get(item.id), then, fail)

    def publish(self, item, then, fail, edits=None):
        """Publish ``item``. ``edits`` {"full"?, "name", "description", "tags"}: saved first when they differ from
        the list (modlists/save at the revision read; "full" is read here when Publish didn't have it yet, and a
        None description keeps the list's), and "full" becomes the saved list."""
        names = {}

        def publish(api):
            try:
                return publish_it(api)
            except ModsError as error:
                if error.reason == "no_links" and edits and LINK_KEY not in names:
                    names[LINK_KEY] = link_problem(edits["name"], edits["description"] or "")
                raise

        def publish_it(api):
            if edits:
                full = edits.get("full") or api.get(item.id)
                edits["full"] = full
                description = full.description if edits["description"] is None else edits["description"]
                wanted = (edits["name"], description, tuple(edits["tags"]))
                if wanted != (full.name, full.description, tuple(full.tags)):
                    edits["full"] = api.save(
                        name=wanted[0], mods=full.mods, list_id=full.id, expected_revision=full.revision,
                        kind=full.kind, description=wanted[1], settings=full.settings, tags=list(wanted[2]),
                        visibility=full.visibility if full.visibility != "public" else None, game=full.game_id)
            try:
                return api.publish(item.id)
            except ModsError as error:
                if error.reason == "not_verified" and error.mod_ids:
                    try:   # the names of the mods Steam couldn't confirm, from the list itself
                        names.update({entry.id: entry.label for entry in api.get(item.id).mods if entry.label})
                    except ModsError:
                        pass
                if error.reason == "no_links":   # the server names "description" for both: find the field
                    try:
                        full = api.get(item.id)
                        names[LINK_KEY] = link_problem(full.name, full.description)
                    except ModsError:
                        pass
                raise

        def published(_result):
            self.load()
            self.others_changed.emit(("mine",))
            then()
        return self.act("publish", item, publish, published, fail, lambda error: publish_error(error, names))

    def unpublish(self, item, then=None):
        def done(_result):
            self.load()
            self.others_changed.emit(("mine",))
            if then is not None:
                then()
        return self.act("unpublish", item, lambda api: api.unpublish(item.id), done)

    def ask_review(self, item, note, then, fail):
        note = " ".join((note or "").split())[:NOTE_MAX] or NO_NOTE

        def asked(_result):
            self.load_mine()
            then()
        return self.act("review", item, lambda api: api.ask_review(item.id, note), asked, fail, review_error)


class Flow(QLayout):
    """Widgets left to right, wrapping to the next line when the row is full (the tag buttons).

    Its height is the wrapped height at the width it was last given (heightForWidth), in its minimum size too: a
    layout above it that only reads minimum sizes (a page as tall as its minimum, a dialog) then makes room for
    every row, never squeezing what sits under it. A new width that changes the rows asks the layouts above for
    a new size."""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self.items = []
        self.tail = None   # one more item after them, not counted (ChipRow's More)
        self.gap = spacing
        self.width_seen = 0
        self.height_seen = 0
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):   # noqa: N802 - Qt's name
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, index):   # noqa: N802
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):   # noqa: N802
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def expandingDirections(self):   # noqa: N802
        return Qt.Orientation(0)

    def hasHeightForWidth(self):   # noqa: N802
        return True

    def heightForWidth(self, width):   # noqa: N802
        return self.arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect):   # noqa: N802
        super().setGeometry(rect)
        height = self.arrange(rect, move=True)
        if rect.width() != self.width_seen or height != self.height_seen:
            grew = height != self.height_seen
            self.width_seen, self.height_seen = rect.width(), height
            host = self.parentWidget()
            if grew and host is not None:
                host.updateGeometry()   # the rows changed: the layouts above read the new height

    def sizeHint(self):   # noqa: N802
        return self.minimumSize()

    def minimumSize(self):   # noqa: N802
        size = QSize()
        for item in self.items:
            size = size.expandedTo(item.minimumSize())
        if self.width_seen > 0:
            size.setHeight(max(size.height(), self.heightForWidth(max(self.width_seen, size.width()))))
        return size

    def arrange(self, rect, move):
        x, y, line, placed = rect.x(), rect.y(), 0, []

        def put():   # one line's items, each in the middle of its height
            for item, left, hint in placed:
                item.setGeometry(QRect(QPoint(left, y + (line - hint.height()) // 2), hint))
            placed.clear()
        for item in (*self.items, *((self.tail,) if self.tail is not None else ())):
            if item.isEmpty():   # a hidden chip takes no room
                continue
            hint = item.sizeHint()
            if x > rect.x() and x + hint.width() > rect.right() + 1:
                put()
                x, y, line = rect.x(), y + line + self.gap, 0
            if move:
                placed.append((item, x, hint))
            x += hint.width() + self.gap
            line = max(line, hint.height())
        put()
        return y + line - rect.y()


class ChipRow(QWidget):
    """Chips to choose from on one line. Those that don't fit wait behind More at its end, which shows them all (and
    Less puts them back); in a small window two or three rows of chips left room for one row of cards. The first chip
    and the chosen ones are always in sight: ``chosen(chip)`` says which are."""

    def __init__(self, spacing=6, chosen=lambda chip: False):
        super().__init__()
        self.flow = Flow(self, spacing)
        self.chosen = chosen
        self.open = False
        self.more = button("More", self.turn, "ghost")
        self.more.setIcon(chevron_icon(90))
        self.more.setLayoutDirection(Qt.LayoutDirection.RightToLeft)   # the arrow after the word
        self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.more.setParent(self)
        self.more.hide()
        self.flow.tail = QWidgetItem(self.more)

    def turn(self):
        self.open = not self.open
        self.more.setText("Less" if self.open else "More")
        self.more.setIcon(chevron_icon(270 if self.open else 90))
        self.fit()

    def chips(self):
        return [item.widget() for item in self.flow.items if item.widget() is not None]

    def fit(self):
        """Which chips show at this width."""
        chips, gap = self.chips(), self.flow.gap
        widths = [chip.sizeHint().width() for chip in chips]
        over = sum(widths) + gap * (len(widths) - 1) > self.width()
        shown = set(range(len(chips)))
        if over and not self.open:
            shown = {index for index, chip in enumerate(chips) if not index or self.chosen(chip)}
            room = self.width() - self.more.sizeHint().width() - sum(widths[index] + gap for index in shown)
            for index, width in enumerate(widths):
                if index in shown:
                    continue
                if width + gap > room:
                    break   # in their order: a short one further on doesn't jump the line
                room -= width + gap
                shown.add(index)
        for index, chip in enumerate(chips):
            set_shown(chip, index in shown)
        set_shown(self.more, over)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.fit()


# Cards -----------------------------------------------------------------------------------------------------------
class SortSelect(Select):
    """Community's order as the app's framed dropdown; ``text()`` is the chosen order's words. As wide as its
    longest order needs: Qt's own width left the theme's padding out, and "Most followed" was cut to "Most follow…"."""

    def sizeHint(self):   # noqa: N802
        size = super().sizeHint()
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.rect = QRect(QPoint(0, 0), size)
        room = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                           QStyle.SubControl.SC_ComboBoxEditField, self).width() - 2
        longest = max((self.fontMetrics().horizontalAdvance(self.itemText(i)) for i in range(self.count())), default=0)
        return QSize(size.width() + max(0, longest + 2 - room), size.height())

    def minimumSizeHint(self):   # noqa: N802
        return self.sizeHint()

    def text(self):
        return self.currentText()


class CommunityCard(PictureCard):
    """One public list, the same card as a mod's: a press on its picture follows it, Details opens it (its tags, Save a
    copy and Report are there)."""

    def __init__(self, item, panel):
        super().__init__(item.name, card_by(item), card_line(item), lambda: panel.open_card(item),
                         red=KIND_ICONS.get(item.kind, "Puzzle"))
        self.item = item
        self.name = self.title
        list_pictures.shared().want(self.picture, panel.model.api, item)
        following = item.following and not item.mine
        words = "Yours" if item.mine else "Following" if following else "Follow"
        self.picture.setText(words)
        self.picture.setAccessibleName(f"{words}: {item.name}")
        self.picture.set_done("Yours" if item.mine and item.hidden is None else "Following" if following else "",
                              offers=words == "Follow")
        if item.hidden is not None:
            self.picture.set_tag(("Under review", "warning"))
            self.setToolTip(plain_tip(own_line(item)))
            self.setAccessibleName(f"{self.accessibleName()}, Under review. {own_line(item)}")
        self.picture.clicked.connect(lambda _checked=False: panel.model.follow(item) if words == "Follow"
                                     else panel.open_card(item))
        self.setEnabled(item.id not in panel.model.busy)


# The panel -------------------------------------------------------------------------------------------------------
class CardGrid(QWidget):
    """The cards' place: it can get as narrow as one card, or a window made narrower would keep its columns and cut the
    last one (0.5.6)."""

    def minimumSizeHint(self):   # noqa: N802
        return QSize(CommunityCard.WIDTH, super().minimumSizeHint().height())


class CommunityPanel(QWidget):
    """The Community tab's content."""

    def __init__(self, ctx, model=None, toast=None):
        super().__init__()
        self.ctx = ctx
        self.model = model or CommunityModel(ctx)
        self.toast_fn = toast
        self.open_list = None   # (list) -> None: the Mods page opens a list's mods on its own screen
        self.model.changed.connect(self.redraw)
        # A method, not a lambda: the model's connection to a lambda that holds this page kept the page (and its
        # window) alive after it was deleted.
        self.model.failed.connect(self.model_failed)
        self.reload_page = None   # (scope) -> None: the Mods page reloads its own tabs after a follow or a copy
        self.model.others_changed.connect(self.others_changed)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)

        self.bar = QHBoxLayout()
        self.bar.setSpacing(10)
        self.search = QLineEdit()
        self.search.setPlaceholderText(FIND)
        self.search.setAccessibleName("Search Community lists")
        self.search.setMaxLength(80)
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("Search", "secondary", 16), QLineEdit.ActionPosition.LeadingPosition)
        self.typing = QTimer(self)
        self.typing.setSingleShot(True)
        self.typing.setInterval(350)
        self.typing.timeout.connect(lambda: self.model.set_filter(query=self.search.text()))
        self.search.textChanged.connect(lambda _text: self.typing.start())
        self.search.returnPressed.connect(lambda: (self.typing.stop(),
                                                   self.model.set_filter(query=self.search.text())))
        self.bar.addWidget(self.search, 1)
        self.sort_button = SortSelect()
        self.sort_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for key, words in SORTS:
            self.sort_button.addItem(words, key)
        self.sort_button.setCurrentIndex([key for key, _ in SORTS].index(self.model.sort))
        self.sort_button.activated.connect(lambda index: self.model.set_filter(sort=self.sort_button.itemData(index)))
        self.bar.addWidget(self.sort_button)
        self.publish_button = button("Publish a list", self.open_publish, "secondary", "Upload")
        self.publish_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.bar.addWidget(self.publish_button)
        column.addLayout(self.bar)
        from .mods_grid import Chip   # the same chips as Browse's
        self.tag_host = ChipRow(chosen=lambda chip: chip.on)
        self.all_chip = Chip("All", lambda: self.pick_tag(""))
        self.all_chip.setAccessibleName("Show all")
        self.tag_host.flow.addWidget(self.all_chip)
        self.tag_buttons = {}
        for tag in TAGS:
            control = self.tag_buttons[tag] = Chip(tag_label(tag), lambda t=tag: self.pick_tag(t))
            self.tag_host.flow.addWidget(control)
        column.addWidget(self.tag_host)

        # The Mods page's own states (part A): a skeleton while loading, a calm card for the rest
        self.skeleton = Skeleton(3, LOADING)
        self.skeleton.hide()
        column.addWidget(self.skeleton)
        self.state = EmptyState()
        self.state.hide()
        column.addWidget(self.state)
        self.note = label("", "muted", wrap=True)   # a failed "Show more" under cards already shown
        column.addWidget(self.note)
        self.grid_host = CardGrid()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(GAP)
        self.grid.setVerticalSpacing(GAP)
        column.addWidget(self.grid_host)
        self.more = button("Show more", lambda: self.model.load(more=True), "secondary")
        self.more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        column.addWidget(self.more, 0, Qt.AlignmentFlag.AlignHCenter)
        column.addStretch(1)   # room left over stays under everything, never a band between the rows (M11)
        self.cards = []
        self.shown, self.columns = None, 0
        self.redraw()

    # Plumbing --------------------------------------------------------------------------------------------------
    def model_failed(self, words):
        self.toast("Couldn’t do that", words)

    def others_changed(self, scopes):
        if callable(self.reload_page):
            for scope in scopes:
                self.reload_page(scope)

    def toast(self, title, body=""):
        show = self.toast_fn or getattr(self.ctx, "toast", None)
        if callable(show):
            show(title, body)

    def showEvent(self, event):
        super().showEvent(event)
        if self.model.live and (self.model.stale() or self.model.lists is None) and not self.model.loading:
            self.model.load()
        else:
            self.redraw()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.column_count() != self.columns:
            self.place_cards()
        else:
            self.fit_pictures()

    def fit_pictures(self):
        side = side_for(self.width(), self.columns)
        for card_ in self.cards:
            card_.set_side(side)

    def column_count(self):
        return columns_for(self.width())

    def open_card(self, item):
        """A card's Details: the list on its own screen, or the review's question while one of yours is hidden."""
        if item.hidden is not None and not item.hidden.review_asked:
            self.ask_review(item)
        elif callable(self.open_list):
            self.open_list(item)

    # Filters ---------------------------------------------------------------------------------------------------
    def pick_tag(self, tag):
        self.model.set_filter(tag="" if self.model.tag == tag else tag)

    def next_sort(self):
        keys = [key for key, _ in SORTS]
        self.model.set_filter(sort=keys[(keys.index(self.model.sort) + 1) % len(keys)])

    def clear_filters(self):
        """Nothing matches: back to every list (search, kind and tag cleared; the order stays)."""
        self.typing.stop()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.model.set_filter(query="", kind="", tag="")

    # Drawing ---------------------------------------------------------------------------------------------------
    def redraw(self):
        model = self.model
        live = model.live
        for control in (self.search, self.sort_button, self.all_chip, *self.tag_buttons.values()):
            control.setEnabled(live)
        self.all_chip.set_on(not model.tag)
        for tag, control in self.tag_buttons.items():
            control.set_on(model.tag == tag)
            control.setAccessibleName(f"Show {tag_label(tag)}" + (", on" if model.tag == tag else ""))
        set_shown(self.publish_button, live and bool(model.publishable()))
        self.tag_host.fit()
        sort_words = dict(SORTS)[model.sort]
        index = [key for key, _ in SORTS].index(model.sort)
        if self.sort_button.currentIndex() != index:
            self.sort_button.setCurrentIndex(index)
        self.sort_button.setAccessibleName(f"Sorted by {sort_words.lower()}. Change the order")
        state, words = None, ""
        if not live:
            state = ("Info", "Not on Sharever yet", NOT_YET, ())
        elif model.error and model.lists is None:
            title = "You are offline" if model.error == ERRORS["network"] else "Sharever isn’t answering"
            state = ("Alert", title, model.error, (("Try again", lambda: self.model.load(), "primary", "Refresh"),))
        elif model.lists is not None and not model.shown():
            state = ((*NOTHING_FOUND, (("Clear the filters", self.clear_filters, "secondary", "Close"),))
                     if model.filtered else (*EMPTY, (("Publish a list", self.open_publish, "primary", "Upload"),)
                                             if model.publishable() else ()))
        elif model.lists is not None:
            words = model.error or ""
        loading = live and state is None and model.lists is None
        set_shown(self.skeleton, loading)
        items = model.shown() if live and model.lists is not None else ()
        set_shown(self.state, state is not None)
        if state is not None:
            self.state.set(*state)
        self.note.setText(words)
        set_shown(self.note, bool(words))
        signature = (items, frozenset(model.busy))
        if signature != self.shown:
            self.shown = signature
            for old in self.cards:
                self.grid.removeWidget(old)
                old.hide()
                old.deleteLater()
            self.cards = [CommunityCard(item, self) for item in items]
            self.place_cards()
        set_shown(self.more, bool(live and model.next_page and model.lists))
        self.more.setEnabled(not model.loading)

    def place_cards(self):
        self.columns = self.column_count()
        for index, card_ in enumerate(self.cards):
            self.grid.addWidget(card_, index // self.columns, index % self.columns)
        for column_ in range(6):
            self.grid.setColumnStretch(column_, 1 if column_ < self.columns else 0)
        self.fit_pictures()

    # Actions ---------------------------------------------------------------------------------------------------
    def save_copy(self, item):
        self.model.save_copy(item, lambda made: self.toast("Copy saved", f"{made.name} is under My lists."))

    def report(self, item):
        ReportDialog(self.window(), self.model, item, self.toast).exec()

    def ask_review(self, item):
        ReviewDialog(self.window(), self.model, item, self.toast).exec()

    def open_publish(self):
        PublishDialog(self.window(), self.model, self.toast).exec()

    def unpublish(self, item, then=None):
        """``then()`` after it is out (a list's own screen reads itself again)."""
        sure = Dialog(self.window(), f"Take {item.name} out of Community?",
                      "It stays yours and keeps working for your followers and worlds. Publish it again any time.",
                      confirm="Unpublish", header_icon="Upload")
        if sure.exec() == Dialog.DialogCode.Accepted:
            self.model.unpublish(item, lambda: (self.toast("Out of Community", item.name),
                                                then() if then is not None else None))


# Dialogs ---------------------------------------------------------------------------------------------------------
class Counter(QLabel):
    """"74 / 300" over a text field."""

    def __init__(self, most):
        super().__init__(f"0 / {most}")
        self.most = most
        self.setProperty("role", "small")
        self.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    def count(self, text):
        self.setText(f"{len(text)} / {self.most}")


def field_head(words, counter):
    row = QHBoxLayout()
    row.addWidget(label(words, "row-title"))
    row.addStretch()
    row.addWidget(counter)
    return row


class SendingDialog(Dialog):
    """A dialog whose confirm sends something: it stays open while it goes, shows a refusal in place, and closes
    once it went."""

    def __init__(self, parent, title, detail, confirm, glyph, why=""):
        super().__init__(parent, title, detail, confirm=confirm, header_icon=glyph, why=why)
        self.problem = label("", "warning-small", wrap=True)
        self.problem.hide()
        self.sending = False

    def add_problem_line(self):
        self.body.addWidget(self.problem)

    def accept(self):
        if self.sending:
            return
        self.problem.hide()
        self.sending = True
        self.confirm_button.setEnabled(False)
        if not self.send():   # nothing went (no choice yet, or a call on its way)
            self.sending = False
            self.confirm_button.setEnabled(True)

    def refused(self, words):
        self.sending = False
        self.confirm_button.setEnabled(True)
        self.problem.setText(words)
        self.problem.show()
        self.fit()

    def sent(self):
        self.sending = False
        super().accept()

    def send(self):   # pragma: no cover - every dialog says what it sends
        raise NotImplementedError


class ReportDialog(SendingDialog):
    """Report a list (board M12): one reason, a few words if you like, and who reported it stays private."""

    def __init__(self, parent, model, item, toast):
        super().__init__(parent, f"Report “{item.name}”", "", "Report", "Alert")
        self.model, self.item, self.toast = model, item, toast
        self.choices = QButtonGroup(self)
        for key, words in REASONS:
            choice = QRadioButton(words)
            choice.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            choice.setProperty("reason", key)
            self.choices.addButton(choice)
            self.body.addWidget(choice)
        self.choices.buttonToggled.connect(lambda *_: self.confirm_button.setEnabled(self.choice() is not None))
        self.counter = Counter(WORDS_MAX)
        self.body.addSpacing(4)
        self.body.addLayout(field_head("What is wrong? (optional)", self.counter))
        self.words = QLineEdit()
        self.words.setPlaceholderText("Add a few words")
        self.words.setAccessibleName("What is wrong (optional)")
        self.words.setMaxLength(WORDS_MAX)
        self.words.textChanged.connect(self.counter.count)
        self.body.addWidget(self.words)
        self.body.addWidget(label(REPORT_PRIVATE, "small", wrap=True))
        self.add_problem_line()
        self.confirm_button.setEnabled(False)   # a reason first: no report goes out on a default

    def choice(self):
        chosen = self.choices.checkedButton()
        return chosen.property("reason") if chosen is not None else None

    def send(self):
        choice = self.choice()
        if choice is None:
            return False
        return self.model.report(self.item, choice, self.words.text(), lambda _r: self.done_reporting(),
                                 self.refused)

    def done_reporting(self):
        self.toast(REPORTED, self.item.name)
        self.sent()


class ReviewDialog(SendingDialog):
    """Ask for review of your hidden list (board M12), with a note if you like."""

    def __init__(self, parent, model, item, toast):
        super().__init__(parent, "Ask for review", "", "Send", "Chat",
                         why=REVIEW_DETAIL.format(name=item.name))
        self.model, self.item, self.toast = model, item, toast
        self.counter = Counter(NOTE_MAX)
        self.body.addLayout(field_head("Anything to add? (optional)", self.counter))
        self.note = QPlainTextEdit()
        self.note.setAccessibleName("Anything to add (optional)")
        self.note.setPlaceholderText("For example: the name says exactly what is in it.")
        self.note.setFixedHeight(76)
        self.note.setTabChangesFocus(True)
        self.note.textChanged.connect(self.trim)
        self.body.addWidget(self.note)
        self.add_problem_line()

    def trim(self):
        text = self.note.toPlainText()
        if len(text) > NOTE_MAX:
            self.note.setPlainText(text[:NOTE_MAX])
            cursor = self.note.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.note.setTextCursor(cursor)
            return
        self.counter.count(text)

    def send(self):
        return self.model.ask_review(self.item, self.note.toPlainText(), self.done_asking, self.refused)

    def done_asking(self):
        self.toast("Review asked", "A notice arrives when it is decided.")
        self.sent()


class TagPicker(QWidget):
    """Tags for a list at Publish: the ones Community offers today (mods_api.TAGS), at most TAG_MAX. A chosen tag
    lights up; once TAG_MAX are chosen the others are off until one is taken away."""

    changed = Signal()

    def __init__(self, chosen=()):
        super().__init__()
        flow = Flow(self, spacing=6)
        self.chosen = []
        self.buttons = {}
        for tag in TAGS:
            control = button(tag_label(tag), lambda checked=False, t=tag: self.toggle(t), "secondary")
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self.buttons[tag] = control
            flow.addWidget(control)
        self.set(chosen)

    def set(self, tags):
        self.chosen = list(dict.fromkeys(tag for tag in tags if tag in TAGS))[:TAG_MAX]
        self.show_state()

    def toggle(self, tag):
        """Choose ``tag`` or take it away; False when it can't be chosen (not offered, or TAG_MAX already)."""
        if tag in self.chosen:
            self.chosen.remove(tag)
        elif tag in TAGS and len(self.chosen) < TAG_MAX:
            self.chosen.append(tag)
        else:
            return False
        self.show_state()
        self.changed.emit()
        return True

    def show_state(self):
        full = len(self.chosen) >= TAG_MAX
        for tag, control in self.buttons.items():
            picked = tag in self.chosen
            kind = "primary" if picked else "secondary"
            if control.property("kind") != kind:
                control.setProperty("kind", kind)
                control.style().unpolish(control)
                control.style().polish(control)
            control.setEnabled(picked or not full)
            control.setAccessibleName(f"Tag: {tag_label(tag)}" + (", chosen" if picked else ""))


class PublishDialog(SendingDialog):
    """Publish one of your lists to Community: which one, then its name, a description and up to five tags (saved
    with it, plain text without links), what publishing means, and the server's limits. ``item``: a list's own
    screen publishes that one (it is the only choice, chosen); ``after()`` runs once it is in."""

    def __init__(self, parent, model, toast, item=None, after=None):
        super().__init__(parent, "Publish to Community", "", "Publish", "Upload", why=PUBLISH_DETAIL)
        self.model, self.toast, self.after = model, toast, after
        self.only = item
        self.item, self.full, self.edits = None, None, None
        self.choices = QButtonGroup(self)
        lists = (item,) if item is not None else model.publishable()
        for item in lists:
            choice = QRadioButton()
            choice.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            elide_choice(choice, f"{item.name}  ·  {KIND_WORDS.get(item.kind, 'List')}")
            choice.setProperty("listId", item.id)
            self.choices.addButton(choice)
        if lists:
            self.rows = choice_rows(self.choices.buttons(), PICK_ROWS)
            self.body.addWidget(self.rows)
        if not lists:
            self.body.addWidget(label(NOTHING_TO_PUBLISH, "muted", wrap=True))

        # What Community shows of it: name, description, tags
        self.details = QWidget()
        fields = QVBoxLayout(self.details)
        fields.setContentsMargins(0, 4, 0, 0)
        fields.setSpacing(6)
        self.name_counter = Counter(NAME_MAX)
        fields.addLayout(field_head("Name", self.name_counter))
        self.name = QLineEdit()
        self.name.setMaxLength(NAME_MAX)
        self.name.setAccessibleName("The list’s name in Community")
        self.name.textChanged.connect(self.check)
        fields.addWidget(self.name)
        self.description_counter = Counter(DESCRIPTION_MAX)
        fields.addSpacing(4)
        fields.addLayout(field_head("Description (optional)", self.description_counter))
        self.description = QPlainTextEdit()
        self.description.setAccessibleName("Description (optional)")
        self.description.setPlaceholderText(DESCRIPTION_HINT)
        self.description.setFixedHeight(76)
        self.description.setTabChangesFocus(True)
        self.description.textChanged.connect(self.trim)
        fields.addWidget(self.description)
        self.tag_counter = Counter(TAG_MAX)
        fields.addSpacing(4)
        fields.addLayout(field_head(f"Tags (up to {TAG_MAX})", self.tag_counter))
        self.tags = TagPicker()
        self.tags.changed.connect(self.check)
        fields.addWidget(self.tags)
        self.link = label("", "warning-small", wrap=True)   # a link in the name or description, said in place
        self.link.hide()
        fields.addWidget(self.link)
        self.details.hide()
        self.body.addWidget(self.details)
        self.body.addWidget(label(PUBLISH_RULES, "small"))
        self.choices.buttonToggled.connect(lambda _button, on: on and self.picked())
        self.add_problem_line()
        self.confirm_button.setEnabled(False)
        if self.only is not None:
            self.choices.buttons()[0].setChecked(True)

    def chosen(self):
        picked = self.choices.checkedButton()
        if picked is None:
            return None
        if self.only is not None:
            return self.only if self.only.id == picked.property("listId") else None
        return next((item for item in self.model.publishable() if item.id == picked.property("listId")), None)

    def picked(self):
        """A list was chosen: its fields, filled once the whole list (its description) is read."""
        item = self.chosen()
        self.item, self.full = item, None
        self.problem.hide()
        set_shown(self.details, item is not None)
        if item is None:
            return self.check()
        self.name.setText(item.name)
        self.tags.set(getattr(item, "tags", ()))
        self.description.setPlainText("")
        self.description.setEnabled(False)   # until the list is read; Publish meanwhile keeps its description
        self.check()
        details = getattr(self.model, "details", None)
        if callable(details):
            details(item, lambda full, i=item: self.loaded(i, full), lambda words, i=item: self.load_failed(i, words))
        self.fit_later()

    def loaded(self, item, full):
        if self.item is None or self.item.id != item.id:
            return   # another list was chosen meanwhile
        self.full = full
        if self.name.text() == item.name:   # not changed meanwhile
            self.name.setText(full.name)
        if tuple(self.tags.chosen) == tuple(getattr(item, "tags", ())):
            self.tags.set(full.tags)
        self.description.setPlainText(full.description)
        self.description.setEnabled(True)
        self.check()

    def load_failed(self, item, words):
        """The description couldn't be read: Publish still works and keeps the description the list has."""
        if self.item is not None and self.item.id == item.id:
            self.description.setPlaceholderText("Couldn’t read the description. Publishing keeps it as it is.")

    def trim(self):
        text = self.description.toPlainText()
        if len(text) > DESCRIPTION_MAX:
            self.description.setPlainText(text[:DESCRIPTION_MAX])
            cursor = self.description.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.description.setTextCursor(cursor)
            return
        self.check()

    def values(self):
        """(name, description, tags) as they would be saved: plain text, without control characters."""
        return (plain_text(self.name.text(), NAME_MAX),
                plain_text(self.description.toPlainText(), DESCRIPTION_MAX, lines=True), tuple(self.tags.chosen))

    def check(self):
        """Counts, a link said in place, and Publish only for a read list with a name and no links."""
        name, description, tags = self.values()
        self.name_counter.count(self.name.text())
        self.description_counter.count(self.description.toPlainText())
        self.tag_counter.count("x" * len(tags))
        problem = link_problem(name, description)
        if problem != self.link.text() or self.link.isHidden() == bool(problem):
            self.link.setText(problem)
            set_shown(self.link, bool(problem))
            self.fit_later()
        self.confirm_button.setEnabled(self.item is not None and bool(name) and not problem and not self.sending)
        return problem

    def fit_later(self):
        if self.isVisible():
            self.fit()

    def send(self):
        item = self.chosen()
        if item is None or self.check():
            return False
        self.item = item
        name, description, tags = self.values()
        if self.edits is None or self.edits.get("full") is None or self.edits["full"].id != item.id:
            self.edits = {"full": self.full}
        self.edits.update(name=name, description=description if self.full is not None else None, tags=tags)
        return self.model.publish(item, self.done_publishing, self.refused, self.edits)

    def done_publishing(self):
        self.toast("In Community", self.edits["name"] if self.edits else self.item.name)
        self.sent()
        if self.after is not None:
            self.after()


# The owner's notice when a list of theirs is hidden after reports ---------------------------------------------
_SESSION_NOTICED = []   # without preferences (no window): this run only


BACK = ".back"   # a remembered hide whose "back in Community" was said too


def hidden_key(item):
    """"<list id>@<when it was hidden>": one per hide, so a list hidden again later is announced again."""
    at = re.sub(r"[^0-9A-Za-z:.+\-]", "", item.hidden.at)[:40 - len(BACK)] or "0"
    return f"{item.id}@{at}"


def notice_hidden(ctx, lists):
    """The owner's notices about their Community lists (views/notify.py), each once, remembered in the preferences
    across restarts:

    - hidden after reports: "<list> is under review", with Ask for review (a review asked already: no notice);
    - back in Community after a hide Connect saw (a review restored it): "<list> is back in Community", once per
      restore.

    Every hide of yours is remembered, whatever its reason, so its restore can be told. Returns the lists
    announced."""
    notifier, ui = getattr(ctx, "notifier", None), getattr(ctx, "ui", None)
    mine = [item for item in lists or () if getattr(item, "mine", False)]
    if not mine:
        return []
    stored = getattr(ui, "mods_hidden_noticed", None) if ui is not None else None
    known = list(stored if isinstance(stored, (list, tuple)) else _SESSION_NOTICED)
    said = []
    from .notify import Note, named
    for item in mine:
        if item.hidden is None:
            continue
        key = hidden_key(item)
        if key in known or key + BACK in known:
            continue
        if item.hidden.reason == "reports" and not item.hidden.review_asked:
            if notifier is None:
                continue   # nowhere to say it yet: said when there is
            notifier.emit(Note("mods_review", UNDER_REVIEW, UNDER_REVIEW_LINE.format(name=named(item.name)), "warning",
                               "Ask for review", lambda i=item: open_review(ctx, i), MODS))
            said.append(item)
        known.append(key)
    shown = {item.id: item for item in mine}
    for index, key in enumerate(known):
        item = shown.get(key.split("@", 1)[0])
        if key.endswith(BACK) or item is None or item.hidden is not None or item.visibility != "public":
            continue
        if notifier is None:
            continue
        notifier.emit(Note("mods_restored", BACK_IN, BACK_IN_LINE.format(name=named(item.name)), "success", page=MODS))
        known[index] = key + BACK
        said.append(item)
    known = known[-NOTICED_MAX:]
    if ui is not None and stored is not None:
        if tuple(known) != tuple(stored):
            try:
                ui.set(mods_hidden_noticed=tuple(known))
            except ValueError:
                log.info("The hidden-list notices couldn't be remembered")
    else:
        _SESSION_NOTICED[:] = known
    return said


def open_review(ctx, item):
    """The notice's Ask for review: Mods, its Community tab, and the review dialog for the list (unless it is
    back in Community or a review is asked already: then the tab says where it stands)."""
    open_view = getattr(ctx, "open_view", None)
    if callable(open_view):
        open_view(MODS)
    views = getattr(getattr(ctx, "window", None), "views", None)
    view = views[MODS] if isinstance(views, (list, tuple)) and len(views) > MODS else None
    panel = getattr(view, "community", None)
    if panel is None:
        return False
    if callable(getattr(view, "show_tab", None)):
        view.show_tab("community")
    current = next((mine for mine in panel.model.mine or () if mine.id == item.id), item)
    if current.hidden is None or current.hidden.review_asked:
        panel.model.load_mine()
        return False
    panel.ask_review(current)
    return True


# The Mods page's hook ----------------------------------------------------------------------------------------
def attach(view, layout):
    """Put the Community panel in the Mods page as its Community tab (``view.panels["community"]``), and let a
    follow or a copy made here refresh the page's own tabs."""
    panel = CommunityPanel(view.ctx, toast=getattr(view, "toast", None))
    panels = getattr(view, "panels", None)
    old = panels.get("community") if isinstance(panels, dict) else None
    index = layout.indexOf(old) if old is not None else -1
    if old is not None:
        old.hide()
    if index >= 0:
        layout.insertWidget(index + 1, panel)
    else:
        layout.addWidget(panel)
    if isinstance(panels, dict):
        panels["community"] = panel
    set_shown(panel, getattr(view, "tab", None) == "community")

    # The page's own load, kept on the panel (see CommunityPanel.others_changed): a closure over the page
    # connected to the model kept the page alive after it was deleted.
    panel.reload_page = getattr(getattr(view, "model", None), "load", None)
    opener = getattr(view, "open_list", None)
    if callable(opener):
        panel.open_list = lambda item: opener(item, back_words="Community")
    view.community = panel
    return panel
