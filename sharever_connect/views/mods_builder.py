"""Modpack Builder (Mods 0.5.0, boards M16 and M24): a conversation that ends in a draft mod list.

First a short brief (how it should feel, the map, how many play, wishes, what to avoid, how many mods at most,
optionally a list to start from), then a chat through mods/build. Each answer may carry a pack: core mods and
optional ones the player switches on, each with its reason, size and sources. The pack is a draft until Save as
list; nothing downloads and no world changes here. A pick whose sources weren't checked can be looked up with
mods/research.

Every message and lookup costs the owner money, so each one is the player's own press (Send, Start building,
Look up), today's allowance is on screen as sharever.app last reported it, and the limits are said plainly:
what the Builder can't know, and that only the last 6 exchanges go with each message.

Also here: AiScreens, the Mods page's one hook for Mod Doctor and the Builder (a Check button on each list, a
Build a pack button in the head, and the two screens shown in the page's place with a way back).
"""

import logging
import time
from dataclasses import replace

import shiboken6
from PySide6.QtCore import QEvent, QObject, QPointF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QTextLayout, QTextOption
from PySide6.QtWidgets import (QApplication, QDialog, QFrame, QHBoxLayout, QLineEdit, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from .. import mods_ai, mods_api, pack_keeper
from ..background import read_later
from ..components import (COLORS, MOTION, UNLIMITED, AccordionRow, Activity, Dialog, FadeCover, OneLine, Reveal, SpillRow,
                          Toggle, breakable, label, reduces_motion, set_shown, stable_gutter, surface_colour)
from ..mods_ai import ALLOWANCE, STYLE_WORDS
from ..mods_api import MAX_MODS, MAX_TURNS, Conversation, ModEntry, ModsError, PackWarning
from ..painting import ends_painters
from ..theme import Select, SmoothScroll, TabStrip, Tween
from .mods_doctor import (Chip, FlowLayout, InfoLine, Sources, ai_chip, beta_chip, error_words, label_chip, quiet,
                          rows_widget, shown_sources, tool)
from .mods_parts import NO_LONGER_ON_STEAM, ModTile, fill_pictures, mod_name, set_tab_words
from ..layouts import layout_at, widget_at
from .builder_changes import ChangeLine, ReadDialog, ask_removal, without_words
from .builder_waits import CALLS_MOST, WAIT_MOST, WAITS_ITS_TURN, Lookups, Resend, seconds_of, too_fast

log = logging.getLogger("sharever.mods_builder")

TITLE = "Build a pack"
INTRO = "Describe the world. You get a draft mod list to change and save."
WRONG = "It can be wrong. Every mod lists where the facts come from."
CANT_KNOW = ("It can’t see this PC, your saves or changes on Steam after it looked. Sizes are Steam’s. "
             "Only the last 6 exchanges go with each message, and a pack ends after 12 messages.")
NOT_LIVE = "The Modpack Builder isn’t on Sharever yet. It turns on by itself when Sharever has it."
NO_PACK = "The pack shows here after the first answer."
NO_ANSWER = "The Builder couldn’t answer. Try again."
# These refusals say their own reason (not live yet, signed out, AI off); any other failed answer (a server error,
# an empty or unreadable reply) is NO_ANSWER with Try again. "Not so fast" waits calmly (builder_waits).
SAID_BY_ITS_OWN_WORDS = ("not_found", "unauthorized", "ai_unavailable", "invalid_request", "forbidden")
NOT_RESEARCHED = "Not researched"
DRAFT = "A draft until you save it. Nothing downloads and no world changes."
SAVED = "Saved as {name} under My lists."
SAVED_PICK = "Saved as {name} under My lists. To use it, pick it in New world under Mods."
NOT_CHECKED = "Steam couldn’t be checked just now, so nothing was saved. Try again in a moment."
FULL = "This pack conversation is full"
FULL_DETAIL = "The pack stays here: save it, or start a new pack."
FIRST_QUESTION = "What should the world feel like?"
RESEARCH_TOGGLE = "Look up sources"
RESEARCH_COST = "Slower · looks up each picked mod · 1 source lookup per mod"
# research26: an answer may list picks nobody has researched yet (research.notResearched, ids). With Look up
# sources on they are then looked up one by one, at most RESEARCH_AT_ONCE at a time, each on its own row.
RESEARCH_AT_ONCE = 2
SLOW_AFTER, STILL_WORKING = mods_ai.SLOW_AFTER, mods_ai.STILL_WORKING   # the Doctor waits the same way
LOOKING_UP = "Looking up sources…"
LOOKUP_FAILED = "Couldn’t look it up"
NO_LOOKUPS = "No lookups left today"
PLAYERS = tuple(range(1, 11))     # 10 stands for 10 or more
SIZES = (10, 15, 20, 30)
TOO_MANY = "A list or a world holds {most} mods. Take {over} out of the pack first."
NONE_ON_STEAM = "Steam doesn’t know any of these picks as an ARK mod, so nothing was saved."
# Starter ideas of an empty chat; after an answer only that answer's own, or the pack's (mods_ai.pack_suggestions)
SUGGESTIONS = ("Smaller download", "Fewer mods", "Easier for new players")
RESEARCH_DOES = "Looks for facts about this mod on its Workshop page, wikis and discussions, each with its source."
STYLE_DETAIL = {"relaxed": "Fast taming and breeding, few dangers", "balanced": "Close to official, a bit easier",
                "hardcore": "Harder creatures, slower progress"}
WIDE = 960   # the chat and the pack side by side from here, else one at a time, with tabs (24 Dec, the owner)
CHAT_LEAST, INPUT_LEAST = 420, 240   # the chat and its message box are never narrower
SCROLL_ROOM = 14   # room left of a scroll bar, so no line of text touches it
CHAT_TALL, CHAT_LOW = 460, 190   # the chat's messages scroll past this height; with the tabs in a low window sooner,
AROUND_CHAT = 372    # so the message box stays in sight: what stands above and under the messages takes this much
PLACE_MS = 120       # a place scrolled to is held this long while a new width or side is laid out
TOO_LONG = "That message and the chat so far are too long to send. Your message is back in the box: " \
           "shorten it, or start a new pack."
CREATE_NOT_CHECKED = "Steam couldn’t be checked just now, so no world was started. Try again in a moment."
# The answer in short parts (build26; 23 Dec, the owner: too much text). A text that needs FOLD_FROM lines or more shows
# its first SHOWN_LINES and More; a shorter one shows whole (24 Dec: More for a few words was only in the way).
SHOWN_LINES, FOLD_FROM = 2, 4
LINE_CHARS = 60      # a line's characters before a text has a width to be measured at
ORDER_SHOWN = 3      # the answer's load order shows this many; More opens the rest (the pack has it all)
CHIPS_SHOWN = 6      # a warning's mods as chips, then "+2 more"
CHIP_NAME = 32       # a mod's name on a chip, in characters
SIZE_COLUMN = 96     # every pick's size ends at one edge, so the switches stand in one column
LOAD_ORDER = "Load order"
ORDER_DRAG = "Drag to reorder. Saved in this order."
ORDER_PLAIN = "Saved in this order."
CORE_NOTE = "Always in"
# A warning's kind: its word, its icon and whether it is a real risk (amber) or a tip (neutral).
WARNING_LOOK = {"compatibility": ("Compatibility", "Puzzle", True), "performance": ("Performance", "Cpu", False),
                "server": ("Server", "Hosting", True), "outdated": ("Outdated", "Clock", True),
                "balance": ("Balance", "Chart", False), "other": ("Other", "Info", False)}
STYLE_SHEET = """
QFrame#packNote { background: rgba(255, 255, 255, 0.03); border: 1px solid rgba(255, 255, 255, 0.09);
  border-radius: 10px; }
QFrame#packNote[tone="risk"] { background: #1A150A; border: 1px solid #5A4614; }
QLabel#noteTitle { font-size: 13px; font-weight: 600; }
QFrame#orderRow { background: transparent; border: 0; }
QFrame#bubbleMine { background: #B3141F; border: 0; border-radius: 14px; }
QFrame#bubbleMine QLabel { color: #FFFFFF; }
QFrame#bubbleTheirs { background: #211C1D; border: 1px solid rgba(255, 255, 255, 0.09); border-radius: 14px; }
QFrame#bubbleNote { background: transparent; border: 0; }
QWidget#chatHolder { background: transparent; }
QScrollArea#chatScroll { background: transparent; border: 0; }
QLabel#doctorQuote { border-left: 2px solid rgba(255, 255, 255, 0.22); padding-left: 10px; }
"""


def plural(count, one, many=None):
    return f"{count} {one if count == 1 else many or one + 's'}"


def map_names():
    try:
        from ..ark_worlds import MAPS
        return {key: value[0] for key, value in MAPS.items()}
    except Exception:   # noqa: BLE001 - a missing catalogue leaves "Any map"
        return {}


# The brief ---------------------------------------------------------------------------------------------------------
class BriefCard(QFrame):
    """The start of the conversation (board M16): how the world should feel, then the map, players and size as
    styled selects of one height, wishes, what to avoid, a list to start from, whether to look up sources, and
    Start building with today's packs and messages left."""

    def __init__(self, maps, lists=()):
        super().__init__()
        self.setObjectName("card")
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 20, 24, 20)
        column.setSpacing(12)
        ask = QHBoxLayout()
        ask.setSpacing(0)
        self.question = Bubble(FIRST_QUESTION, mine=False)
        self.question.words.setWordWrap(False)   # one short line: never folded to the bubble's minimum width
        ask.addWidget(self.question, 0)
        ask.addStretch(1)
        column.addLayout(ask)
        from ..theme import TabStrip
        self.style_strip = TabStrip()
        self.play_style = "balanced"
        for key, words in STYLE_WORDS.items():
            self.style_strip.add(key, words, lambda k=key: self.pick_style(k))
        for tab in self.style_strip.tabs.values():
            quiet(tab)
        self.style_strip.select(self.play_style, animate=False)
        column.addWidget(self.style_strip, 0, Qt.AlignmentFlag.AlignLeft)
        self.style_line = label(STYLE_DETAIL[self.play_style], "small")
        column.addWidget(self.style_line)

        line = QHBoxLayout()
        line.setSpacing(12)
        self.map = self.select("Map", [("Any map", None)] + [(name, key) for key, name in maps.items()], None)
        self.players = self.select("Players", [(f"{count}+ players" if count == PLAYERS[-1] else
                                               f"{count} player" + ("" if count == 1 else "s"), count)
                                              for count in PLAYERS], 3)
        self.most = self.select("At most how many mods", [(f"Up to {size} mods", size) for size in SIZES], 15)
        for words, control in (("Map", self.map), ("Players", self.players), ("Size", self.most)):
            box = QVBoxLayout()
            box.setSpacing(4)
            box.addWidget(label(words, "small"))
            box.addWidget(control)
            line.addLayout(box, 1)
        column.addLayout(line)
        self.wants = QLineEdit()
        self.wants.setPlaceholderText("Wishes, for example: harder dinos, easy building")
        self.wants.setMaxLength(500)
        self.wants.setAccessibleName("Wishes")
        self.avoid = QLineEdit()
        self.avoid.setPlaceholderText("Avoid, for example: big downloads")
        self.avoid.setMaxLength(300)
        self.avoid.setAccessibleName("What to avoid")
        column.addWidget(self.wants)
        column.addWidget(self.avoid)
        self.start_from = self.select("Start from", [("Start fresh", None)] + [
            (f"Start from {words}", list_id) for list_id, words in lists], None)
        set_shown(self.start_from, bool(lists))
        column.addWidget(self.start_from)
        research = QHBoxLayout()
        research.setSpacing(10)
        self.research = Toggle(RESEARCH_TOGGLE)
        research.addWidget(self.research, 0, Qt.AlignmentFlag.AlignVCenter)
        research.addWidget(label(RESEARCH_TOGGLE, "body"), 0, Qt.AlignmentFlag.AlignVCenter)
        research.addWidget(label(RESEARCH_COST, "small"), 0, Qt.AlignmentFlag.AlignVCenter)
        research.addStretch(1)
        column.addLayout(research)
        # Start building sits in the card, on the content's left edge, with today's uses beside it (once).
        self.start_row = QWidget()
        start = QHBoxLayout(self.start_row)
        start.setContentsMargins(0, 4, 0, 0)
        start.setSpacing(12)
        self.start_layout = start
        column.addWidget(self.start_row)

    @staticmethod
    def select(name, items, current):
        """The app's styled select (theme.Select), as tall as every other field here."""
        control = quiet(Select())
        control.setAccessibleName(name)
        for words, data in items:
            control.addItem(words, data)
        index = control.findData(current)
        control.setCurrentIndex(max(index, 0))
        control.setFixedHeight(40)
        return control

    def pick_style(self, key):
        self.play_style = key
        self.style_strip.select(key)
        self.style_line.setText(STYLE_DETAIL[key])

    def value(self):
        return mods_ai.brief(style=self.play_style, map_id=self.map.currentData(), players=self.players.currentData(),
                             wants=self.wants.text(), avoid=self.avoid.text(), max_mods=self.most.currentData())


# The chat ----------------------------------------------------------------------------------------------------------
class Brief(QWidget):
    """A long text folded in place (24 Dec, the owner: the opened lines slid into each other, and the text went on in
    a second block). Closed, its first SHOWN_LINES lines, cut at a word with one "…", and More under them. Open,
    the same label holds the whole text, wrapped as one, and Less stands under it. The label itself grows and
    shrinks (the shared Reveal, down to the closed height), so what is below moves in the same motion and nothing
    is ever drawn over anything. A text that needs fewer than FOLD_FROM lines at its width is never folded. Plain
    text, always."""

    def __init__(self, text, role="body", bullet=False):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.whole = " ".join(text.split())
        self.measured = None    # the width it was last cut for
        self.opened = False     # what the player chose; kept while it is too wide to need folding
        self.dot = None
        if bullet:
            self.dot = label("•", role)
            row.addWidget(self.dot, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setSpacing(0)
        self.words = label("", role, wrap=True)
        self.words.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        column.addWidget(self.words)
        self.more = tool("More", self.toggle, "link", "Expand")
        self.more.setAccessibleName(f"More of: {self.whole[:60]}")
        column.addWidget(self.more, 0, Qt.AlignmentFlag.AlignLeft)
        row.addLayout(column, 1)
        self.motion = Reveal.of(self.words, floor=0)
        self.motion.closed.connect(self.show_words)
        self.motion.opened.connect(self.show_words)
        # before it has a width: about LINE_CHARS characters a line
        self.lead = self.whole
        if len(self.whole) > (FOLD_FROM - 1) * LINE_CHARS:
            self.lead = mods_ai.lead_of(self.whole, SHOWN_LINES * LINE_CHARS)[0]
        self.show_words()

    def text(self):
        return self.whole

    def wordWrap(self):   # noqa: N802 - as a label: its words wrap, never cut at the edge
        return self.words.wordWrap()

    @property
    def cut(self):
        """Its text is long enough at this width to be folded."""
        return self.lead != self.whole

    @property
    def open(self):
        return self.cut and self.opened

    def show_words(self):
        """At rest: the whole text or its lead, as tall as its words are."""
        words = self.lead if self.cut and not self.opened else self.whole
        if self.words.text() != words:
            self.words.setText(words)
        self.words.setMaximumHeight(UNLIMITED)
        set_shown(self.more, self.cut)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.measure()

    def measure(self):
        """Cut the lead for the width it has now."""
        width = self.width()
        if self.dot is not None:
            width -= self.dot.sizeHint().width() + self.layout().spacing()
        if width <= 1 or width == self.measured:
            return
        self.measured = width
        self.words.ensurePolished()
        self.lead = lead_at(self.whole, self.words.font(), width)
        if self.motion.running:
            # it goes on, between the heights of the new width: the label holds the whole text until it lands
            self.motion.floor = self.closed_height(width) if self.cut else self.words.heightForWidth(width)
            set_shown(self.more, self.cut)
            return
        self.show_words()

    def closed_height(self, width):
        """What the lead takes at ``width``, asked of the label itself."""
        words = self.words.text()
        self.words.setText(self.lead)
        height = self.words.heightForWidth(width)
        self.words.setText(words)
        return height

    def toggle(self):
        if not self.cut:
            return False
        self.opened = not self.opened
        if not self.motion.running:
            # the whole text from the first frame on, still as tall as the closed one (or as it stands open)
            self.motion.floor = self.words.height() if self.opened else self.closed_height(self.words.width())
            self.words.setMaximumHeight(self.words.height())
            self.words.setText(self.whole)
        self.motion.set_open(self.opened)
        self.more.setText("Less" if self.opened else "More")
        return self.opened


def line_ends(text, font, width, lines):
    """(how many lines ``text`` needs at ``width`` px in ``font``, counted up to ``lines`` + 1; the character its
    line ``lines`` ends at). Wrapped as the app's labels wrap it, long words too."""
    shown = breakable(text)
    layout = QTextLayout(shown, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WordWrap)
    layout.setTextOption(option)
    layout.beginLayout()
    count, end = 0, len(shown)
    while count <= lines:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(width)
        count += 1
        if count == lines:
            end = line.textStart() + line.textLength()
    layout.endLayout()
    return count, len(shown[:end].replace("\u200b", ""))


def lead_at(text, font, width):
    """What a folded ``text`` shows at ``width`` px: all of it when it needs fewer than FOLD_FROM lines, else its
    first SHOWN_LINES lines, ending at a word with "…"."""
    if line_ends(text, font, width, FOLD_FROM - 1)[0] < FOLD_FROM:
        return text
    end = line_ends(text, font, width, SHOWN_LINES)[1]
    while end > 1:
        cut = text.rfind(" ", 0, end)
        end = cut if cut > end // 2 else end - 1   # one long word: inside it
        lead = text[:end].rstrip(" ,;:.") + "…"
        if line_ends(lead, font, width, SHOWN_LINES)[0] <= SHOWN_LINES:
            return lead
    return text


class Bubble(QFrame):
    def __init__(self, text, mine, note=False):
        super().__init__()
        self.mine = mine
        self.setObjectName("bubbleNote" if note else "bubbleMine" if mine else "bubbleTheirs")
        column = self.column = QVBoxLayout(self)
        column.setContentsMargins(16, 10, 16, 11)
        column.setSpacing(4)
        if text is None:
            return   # an answer in parts (AnswerBubble) lays out its own words
        self.words = label(text, "warning-small" if note else "body", wrap=True)
        self.words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.words)


class OrderLine(QWidget):
    """One mod of the answer's load order: its number, its small picture and its name."""

    def __init__(self, number, mod_id, name):
        super().__init__()
        self.mod_id = mod_id
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.number = label(f"{number}.", "small")
        self.number.setFixedWidth(22)
        self.number.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.number)
        self.tile = ModTile(mod_id, 24)
        row.addWidget(self.tile)
        self.name = label(name, "body", wrap=True)
        row.addWidget(self.name, 1)


class AnswerBubble(Bubble):
    """The Builder's answer in parts (build26): a short bold summary, short points, the load order as a
    numbered list with each mod's small picture, then its questions. Anything longer is behind More."""

    def __init__(self, answer, questions=(), names=None, fallback=""):
        super().__init__(None, mine=False)
        names = names or {}
        column = self.column
        column.setSpacing(6)
        self.summary = None
        self.points, self.texts, self.order_lines, self.questions = [], [], [], []
        self.order_more = self.order_rest = None
        blocks = list(answer.blocks)
        if answer.summary:
            self.summary = Brief(answer.summary, "row-title")
            column.addWidget(self.summary)
            self.words = self.summary.words
        else:
            first = blocks.pop(0)[1] if blocks and blocks[0][0] == "text" else "" if blocks else fallback
            head = Brief(first) if first else None
            if head is not None:
                self.texts.append(head)
                column.addWidget(head)
            self.words = head.words if head is not None else label("", "body")
        self.words.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        for kind, words in blocks:
            part = Brief(words, bullet=kind == "point")
            (self.points if kind == "point" else self.texts).append(part)
            column.addWidget(part)
        order = [(mod_id, names[mod_id]) for mod_id in answer.load_order if mod_id in names]
        if order:
            self.order_title = label(f"{LOAD_ORDER.upper()} · {len(order)}", "caps")
            self.order_title.setContentsMargins(0, 6, 0, 0)
            column.addWidget(self.order_title)
            folded = None
            shown = len(order) if len(order) <= ORDER_SHOWN + 1 else ORDER_SHOWN
            for number, (mod_id, name) in enumerate(order, 1):
                line = OrderLine(number, mod_id, name)
                self.order_lines.append(line)
                if number <= shown:
                    column.addWidget(line)
                    continue
                if folded is None:
                    self.order_rest = QWidget()
                    folded = QVBoxLayout(self.order_rest)
                    folded.setContentsMargins(0, 0, 0, 0)
                    folded.setSpacing(column.spacing())
                folded.addWidget(line)
            if self.order_rest is not None:
                self.order_more = tool("More", self.toggle_order, "link", "Expand")
                self.order_more.setAccessibleName("More of the load order")
                self.order_rest.hide()
                column.addWidget(self.order_rest)
                column.addWidget(self.order_more, 0, Qt.AlignmentFlag.AlignLeft)   # under the rows, as a text's
        for words in questions:
            line = label(words, "body", wrap=True)
            line.setContentsMargins(0, 6 if not self.questions else 0, 0, 0)
            self.questions.append(line)
            column.addWidget(line)

    def motions(self):
        """The folds in it."""
        folds = [part.motion for part in (self.summary, *self.texts, *self.points) if part is not None]
        return folds + ([Reveal.of(self.order_rest)] if self.order_rest is not None else [])

    def toggle_order(self):
        motion = Reveal.of(self.order_rest)
        shown = self.order_rest.isHidden() or not motion.target
        motion.set_open(shown)
        self.order_more.setText("Less" if shown else "More")
        return shown


class SectionHead(QWidget):
    """A part of the pack: its name, how many mods it has, and a short note at the right."""

    def __init__(self, title, count, note=""):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 12, 0, 4)
        row.setSpacing(8)
        self.name = title
        self.title = label(title.upper(), "caps")
        row.addWidget(self.title)
        self.count = label(str(count), "badge")
        row.addWidget(self.count)
        row.addStretch(1)
        self.note = label(note, "small")
        row.addWidget(self.note)
        self.setAccessibleName(f"{title}: {plural(count, 'mod')}")

    def set(self, count, note):
        self.count.setText(str(count))
        self.note.setText(note)
        self.setAccessibleName(f"{self.name}: {plural(count, 'mod')}")

    def text(self):
        return f"{self.name} · {self.count.text()}"


class WarningCard(QFrame):
    """One thing to know about the pack, as a compact card: its kind (an icon with its word), a short bold
    title, its text (a long one folded, Brief), and the mods it is about as small chips. Amber only for a
    real risk; a tip is neutral."""

    def __init__(self, warning, names=None):
        super().__init__()
        names = names or {}
        self.warning = warning
        words, icon_name, risk = WARNING_LOOK.get(warning.kind, WARNING_LOOK["other"])
        self.risk = risk
        self.setObjectName("packNote")
        self.setProperty("tone", "risk" if risk else "tip")
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        self.kind = Chip(words, icon_name, "warning" if risk else "neutral")
        top.addWidget(self.kind, 0, Qt.AlignmentFlag.AlignTop)
        top.addStretch(1)
        column.addLayout(top)
        self.title = None
        if warning.title:
            self.title = label(warning.title, "body", wrap=True)
            self.title.setObjectName("noteTitle")
            column.addWidget(self.title)
        self.text = None
        if warning.text:
            self.text = Brief(warning.text, "muted")
            column.addWidget(self.text)
        self.chips = []
        mods = [mod_id for mod_id in warning.mods if mod_id in names]
        if mods:
            holder = QWidget()
            flow = FlowLayout(6)
            for mod_id in mods[:CHIPS_SHOWN]:
                name = names[mod_id]
                chip = label(name if len(name) <= CHIP_NAME else name[:CHIP_NAME - 1].rstrip() + "…", "tag")
                chip.setAccessibleName(f"About {name}")
                self.chips.append(chip)
                flow.addWidget(chip)
            if len(mods) > CHIPS_SHOWN:
                flow.addWidget(label(f"+{len(mods) - CHIPS_SHOWN} more", "tag"))
            holder.setLayout(flow)
            holder.setContentsMargins(0, 4, 0, 0)
            column.addWidget(holder)
        self.setAccessibleName(f"{words}: {warning.title or warning.text}"[:200])

    def wordWrap(self):   # noqa: N802 - as the label it replaced: its words wrap, never cut at the edge
        part = self.text.words if self.text is not None else self.title
        return part is not None and part.wordWrap()


class DragHandle(QWidget):
    """The six dots a row is dragged by (board M04). The mouse only: Up and Down stay for the rest."""

    def __init__(self, row):
        super().__init__()
        self.row = row
        self.setFixedSize(16, 28)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setAccessibleName(f"Drag to move {mod_name(row.entry)}")
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    @ends_painters
    def paintEvent(self, _event):   # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS.get("muted", "#8C8286")))
        for column in (5.0, 11.0):
            for line in (8.0, 14.0, 20.0):
                painter.drawEllipse(QPointF(column, line), 1.6, 1.6)
        painter.end()

    def mousePressEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.row.on_drag is not None:
            event.accept()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.row.on_drag("start", self.row, event.globalPosition())
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):   # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton and self.row.on_drag is not None:
            event.accept()
            self.row.on_drag("move", self.row, event.globalPosition())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):   # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.row.on_drag is not None:
            event.accept()
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.row.on_drag("drop", self.row, event.globalPosition())
            return
        super().mouseReleaseEvent(event)


class OrderRow(QFrame):
    """One mod of the pack's load order: the six dots it is dragged by, its place and its name."""

    def __init__(self, entry):
        super().__init__()
        self.entry = entry
        self.on_drag = None   # (what, row, global position): the order box's drag
        self.setObjectName("orderRow")
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.handle = DragHandle(self)
        row.addWidget(self.handle, 0, Qt.AlignmentFlag.AlignVCenter)
        self.place = label("", "small")
        self.place.setFixedWidth(22)
        self.place.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.place)
        self.name = OneLine(entry.label or f"Workshop mod {entry.id}", "body")
        self.name.setProperty("elides", True)   # the whole name is on its pick above
        row.addWidget(self.name, 1)


class OrderBox(QWidget):
    """The pack's load order (23 Dec, the owner: show the order and let it be changed): every mod of the draft,
    numbered as it will be saved, each dragged to another place by its six dots. The row stays put while it
    is dragged, one line shows where it lands, and the drop moves it once (as on a list's screen)."""

    def __init__(self, moved, details=None):
        super().__init__()
        self.moved_fn = moved   # moved(mod id, place among the rows): the panel changes the order
        self.details_fn = details   # details(mod id): a click on a row opens that mod's details sheet
        self.ids = ()
        self.rows = {}
        self.drag = None        # (mod id, the place it would go to) while a row is dragged
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        self.head = SectionHead(LOAD_ORDER, 0, ORDER_DRAG)
        column.addWidget(self.head)
        self.list = QVBoxLayout()
        self.list.setSpacing(2)
        column.addLayout(self.list)
        self.drop_line = QFrame(self)   # where a dragged row lands: one line, moved, never a re-layout
        self.drop_line.setObjectName("dropLine")
        self.drop_line.setStyleSheet(f"QFrame#dropLine {{ background: {COLORS.get('accentHighlight', '#E5484D')}; "
                                     "border: 0; border-radius: 1px; }")
        self.drop_line.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.drop_line.hide()

    def set(self, entries):
        """Show ``entries`` in their order. A row already there is kept and only takes its new place."""
        ids = tuple(entry.id for entry in entries)
        names = {entry.id: entry.label for entry in entries}
        if ids == self.ids and all(self.rows[mod_id].entry.label == names[mod_id] for mod_id in ids):
            return False
        for mod_id in [mod_id for mod_id in self.rows if mod_id not in names
                       or self.rows[mod_id].entry.label != names[mod_id]]:
            row = self.rows.pop(mod_id)
            self.list.removeWidget(row)
            row.hide()
            row.deleteLater()
        for index, entry in enumerate(entries):
            row = self.rows.get(entry.id)
            if row is None:
                row = self.rows[entry.id] = OrderRow(entry)
                row.on_drag = self.dragged
                if callable(self.details_fn):
                    from .mods_parts import RowClick
                    row.row_click = RowClick(row, lambda mod_id=entry.id: self.details_fn(mod_id))
            if self.list.indexOf(row) != index:
                self.list.removeWidget(row)
                self.list.insertWidget(index, row)
            row.place.setText(f"{index + 1}.")
            set_shown(row.handle, len(entries) > 1)
        self.ids = ids
        self.head.set(len(ids), ORDER_DRAG if len(ids) > 1 else ORDER_PLAIN)
        return True

    def names(self):
        return [self.rows[mod_id].name.text() for mod_id in self.ids]

    def drop_index(self, global_point):
        """The place (0 … count) a row dropped at ``global_point`` goes to: before the first row whose middle
        is below the pointer."""
        y = self.mapFromGlobal(global_point.toPoint()).y()
        for index, mod_id in enumerate(self.ids):
            if y < self.rows[mod_id].geometry().center().y():
                return index
        return len(self.ids)

    def show_drop_line(self, index):
        if not self.ids:
            return
        rows = [self.rows[mod_id].geometry() for mod_id in self.ids]
        y = rows[index].top() if index < len(rows) else rows[-1].bottom() + 1
        self.drop_line.setGeometry(rows[0].left(), max(0, y - 1), max(0, rows[0].width()), 2)
        self.drop_line.raise_()
        self.drop_line.show()

    def dragged(self, what, row, global_point):
        mod_id = row.entry.id
        if what == "start":
            self.drag = (mod_id, self.ids.index(mod_id) if mod_id in self.ids else 0)
            return
        if self.drag is None or self.drag[0] != mod_id:
            return
        index = self.drop_index(global_point)
        if what == "move":
            if index != self.drag[1]:
                self.drag = (mod_id, index)
                self.show_drop_line(index)
            return
        self.drag = None
        self.drop_line.hide()
        self.moved_fn(mod_id, index)


class ChatScroll(QScrollArea):
    """The chat's messages, as tall as they are up to ``cap`` px; only longer than that they scroll. A fixed
    height left an empty band above the first messages (22 Dec, the owner: empty space on the Builder)."""

    def __init__(self, cap):
        super().__init__()
        self.cap = cap
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        # The bar's room is always kept: a bar that came and went changed the width, the width the wrapped lines, and
        # those the bar again, round and round until Qt ran out of stack (24 Dec).
        stable_gutter(self)
        self.held = None         # (the message at the top, how far into it), or (None, 1.0) at the end
        self.settled = QTimer(self)
        self.settled.setSingleShot(True)
        self.settled.setInterval(PLACE_MS)
        self.settled.timeout.connect(self.let_go)
        self.verticalScrollBar().rangeChanged.connect(self.keep_place)
        self.verticalScrollBar().sliderPressed.connect(self.let_go)

    def set_cap(self, cap):
        if cap != self.cap:
            self.hold_place()
            self.cap = cap
            self.updateGeometry()

    # Its place while the width changes: the message at the top stays at the top, and the end stays the end.
    def hold_place(self):
        if self.held is None and self.widget() is not None:
            bar = self.verticalScrollBar()
            top = next((part for part in self.messages() if part.geometry().bottom() > bar.value()), None)
            if bar.value() >= bar.maximum():
                self.held = (None, 1.0)
            elif top is not None:
                self.held = (top, (bar.value() - top.y()) / max(1, top.height()))
        self.settled.start()

    def messages(self):
        """Its messages in their order, as they stand."""
        layout = self.widget().layout()
        lines = [layout_at(layout, index) for index in range(layout.count())]
        found = [widget_at(line, index) for line in lines if line is not None for index in range(line.count())]
        return [part for part in found if part is not None]

    def keep_place(self, *_range):
        if self.held is None:
            return
        part, share = self.held
        bar = self.verticalScrollBar()
        if part is None:
            bar.setValue(bar.maximum())
        elif shiboken6.isValid(part):
            bar.setValue(round(part.y() + share * part.height()))

    def let_go(self, *_args):
        self.held = None

    def wheelEvent(self, event):   # noqa: N802
        self.let_go()   # the player scrolls: his place from here
        super().wheelEvent(event)

    def to_end(self):
        self.let_go()
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def content_height(self):
        holder = self.widget()
        if holder is None:
            return 0
        layout = holder.layout()
        width = max(1, self.viewport().width())
        return layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else holder.sizeHint().height()

    def sizeHint(self):   # noqa: N802
        frame = 2 * self.frameWidth()
        return QSize(super().sizeHint().width(), min(self.content_height(), self.cap) + frame)

    def minimumSizeHint(self):   # noqa: N802
        return QSize(super().minimumSizeHint().width(), self.sizeHint().height())

    def settle(self, _value=None):
        """A text inside folds open or shut: the chat's own height, and all that stands below it on the page, move in
        that same frame. Left to Qt they came one pass later, drawn over what had moved already (24 Dec)."""
        self.updateGeometry()
        page = Reveal.of(self)   # only for the page's side of a fold: laid out and painted up to the page's scroll area
        page._settle()
        page._repaint_page()

    def setWidget(self, widget):   # noqa: N802
        super().setWidget(widget)
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):   # noqa: N802
        # A message added, or its words laid out once styled: the messages' own layout asks again, and the chat's
        # height follows at once (22 Dec, shot 09: it stayed 40 px tall until the window was resized).
        if watched is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self.updateGeometry()
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):   # noqa: N802
        new_width = event.oldSize().width() != event.size().width()
        if new_width:
            self.hold_place()
        super().resizeEvent(event)
        if new_width:
            self.updateGeometry()   # its words wrap anew: its height follows
            self.keep_place()


class ReasonLine(OneLine):
    """A pick's reason on one line, ending in "…" where it doesn't fit; the whole of it is inside the row then.
    ``on_cut`` is called when that changes with the width."""

    def __init__(self, text):
        super().__init__(" ".join(text.split()), "small")
        self.setProperty("elides", True)
        self.cut, self.on_cut = False, None   # not cut until it has a width to be cut at

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        cut = self.shown_text() != self.text()
        if cut != self.cut:
            self.cut = cut
            if self.on_cut is not None:
                self.on_cut()


class WarningNote(QWidget):
    """A warning of the pack inside the row of a mod it is about: its kind, its title and its whole text."""

    def __init__(self, warning):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        words, icon_name, self.risk = WARNING_LOOK.get(warning.kind, WARNING_LOOK["other"])
        self.chip = Chip(words, icon_name, "warning" if self.risk else "neutral")
        column.addWidget(self.chip)
        for text, name in ((warning.title, "noteTitle"), (warning.text, "")):
            if text:
                line = label(text, "body", wrap=True)
                line.setObjectName(name)
                column.addWidget(line)


class PickRow(AccordionRow):
    """One mod of the pack, a row that opens (24 Dec, the owner: the details as windows that open). Closed: its
    picture, name, size, the reason on one line, how many notes are inside, its own buttons (Details, Look up
    sources, an optional one's switch), and what must be seen without opening it: a real warning and a mod Steam
    doesn't have, each an icon with its words. Inside, made when it is first opened: the whole reason when its
    line is cut, the pack's warnings about it, what a lookup found, and its sources."""

    pictured = False   # the chat stands beside the pack: only the pack's own rows may move

    def __init__(self, pick, optional, on, toggled, researched, look_up, details=None, retry=None, warnings=(),
                 gone=False):
        self.pick = pick
        self.name = pick.title or f"Workshop mod {pick.id}"
        head = QWidget()
        super().__init__("", self.name, head=head, head_margins=(8, 10, 8, 10), body_margins=(56, 0, 8, 12))
        self.header.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.research = None
        self.warnings, self.gone = (), False
        self.filled = False      # its inside has been made
        self.sources = None      # its sources' links and quotes, once made
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        self.tile = ModTile(pick.id, 36)   # its Workshop picture once there
        row.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(2)
        row.addLayout(words, 1)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.title = label(self.name, "row-title", wrap=True)
        top.addWidget(self.title, 1, Qt.AlignmentFlag.AlignTop)
        size = self.size_label = label(mods_ai.size_words(pick.size_bytes) or "Size not known", "small")
        size.setMinimumWidth(SIZE_COLUMN)   # one edge for every size: the switches stand in one column
        size.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
        top.addWidget(size, 0, Qt.AlignmentFlag.AlignTop)
        self.switch = None
        if optional:
            self.switch = Toggle(f"Use {self.name}")
            self.switch.setChecked(on)
            self.switch.toggled.connect(lambda value: toggled(pick.id, value))
            top.addWidget(self.switch, 0, Qt.AlignmentFlag.AlignTop)
        words.addLayout(top)
        self.reason = None
        if pick.reason:
            self.reason = ReasonLine(pick.reason)
            self.reason.on_cut = self.show_reason
            words.addWidget(self.reason)
        self.alerts = QWidget()   # what must be seen on the closed row
        self.alert_flow = FlowLayout(6)
        self.alerts.setLayout(self.alert_flow)
        self.alerts.setContentsMargins(0, 4, 0, 2)
        self.alerts.hide()
        self.alert_chips = []
        words.addWidget(self.alerts)
        links = FlowLayout(14)   # they wrap in a narrow pack, never cut
        words.addLayout(links)
        self.count_label = label("", "small")
        self.count_label.hide()
        links.addWidget(self.count_label)
        self.details = None
        if callable(details):   # the mod's details sheet (views/mod_sheet.py)
            self.details = tool("Details", lambda checked=False: details(pick), "link", "Info")
            links.addWidget(self.details)
        self.look_up = None
        if not researched:
            self.look_up = tool("Look up sources…", lambda checked=False: look_up(pick), "link", "Search")
            links.addWidget(self.look_up)
        self.remove = None
        self.links = links
        for link in (self.details, self.look_up):
            if link is not None:   # the count stands on the same line as the row's buttons
                link.ensurePolished()
                self.count_label.setMinimumHeight(max(self.count_label.minimumHeight(), link.sizeHint().height()))
        # research26: this pick's lookup while it runs ("Looking up sources…", then "Still working…"), or that
        # it failed, with Try again for this pick alone.
        self.status_row = QWidget()
        status = QHBoxLayout(self.status_row)
        status.setContentsMargins(0, 0, 0, 0)
        status.setSpacing(10)
        self.status = label("", "small")
        status.addWidget(self.status, 0, Qt.AlignmentFlag.AlignVCenter)
        self.retry = tool("Try again", lambda checked=False: callable(retry) and retry(pick), "link", "Refresh")
        self.retry.hide()
        status.addWidget(self.retry, 0, Qt.AlignmentFlag.AlignVCenter)
        status.addStretch(1)
        self.status_row.hide()
        words.addWidget(self.status_row)
        self.inside = QVBoxLayout(self.body)
        self.inside.setContentsMargins(0, 0, 0, 0)
        self.inside.setSpacing(8)
        self.whole = None        # the whole reason, inside
        self.warning_notes = []
        self.claims = QVBoxLayout()
        self.claims.setSpacing(6)
        self.set_facts(warnings, gone)

    def offer_remove(self, remove):
        """Remove: the player takes this mod out of the pack himself."""
        self.remove = tool("Remove", lambda checked=False: remove(self.pick.id), "link", "Close")
        self.remove.setAccessibleName(f"Remove {self.name} from the pack")
        self.links.addWidget(self.remove)
        self.remove.ensurePolished()
        self.count_label.setMinimumHeight(max(self.count_label.minimumHeight(), self.remove.sizeHint().height()))

    @property
    def researched(self):
        return self.research is not None

    @property
    def notes(self):
        """How many notes are inside: warnings about it, what a lookup found (or that it found nothing), sources."""
        found = 0 if self.research is None else max(1, len(self.found_claims()))
        return len(self.warnings) + found + len(shown_sources(self.pick.sources))

    def found_claims(self):
        if self.research is None or self.research.no_sources:
            return ()
        return self.research.claims[:6]

    def set_facts(self, warnings=None, gone=None):
        """The pack's ``warnings`` (the ones about this mod are kept) and whether Steam doesn't have it. None:
        as it was."""
        mine = self.warnings if warnings is None else tuple(item for item in warnings if self.pick.id in item.mods)
        gone = self.gone if gone is None else bool(gone)
        changed = mine != self.warnings
        self.warnings, self.gone = mine, gone
        self.show_closed()
        if changed:
            self.fill_again()

    def show_closed(self):
        """What the closed row says about its inside: the count, the alerts, and the arrow when there is any."""
        count = self.notes
        words = plural(count, "note") if count else ""
        self.count_label.setText(words)
        set_shown(self.count_label, bool(count))
        alerts = [NO_LONGER_ON_STEAM] if self.gone else []
        for warning in self.warnings:
            look = WARNING_LOOK.get(warning.kind, WARNING_LOOK["other"])
            if look[2] and look[:2] not in alerts:
                alerts.append(look[:2])
        if alerts != [chip.look for chip in self.alert_chips]:
            for chip in self.alert_chips:
                self.alert_flow.removeWidget(chip)
                chip.hide()
                chip.deleteLater()
            self.alert_chips = []
            for look in alerts:
                chip = Chip(*look, "warning")
                chip.look = look
                self.alert_chips.append(chip)
                self.alert_flow.addWidget(chip)
            set_shown(self.alerts, bool(alerts))
        self.header.setAccessibleName(". ".join([self.name, *(look[0] for look in alerts), *([words] if words else [])]))
        self.set_openable(bool(count) or self.reason_cut)
        self.show_whole()

    @property
    def reason_cut(self):
        return self.reason is not None and self.reason.cut

    def show_reason(self):
        """The reason's line was cut, or fits again, with the width: only the arrow and the whole reason follow. A
        row open for nothing else stays open: a resize never folds anything."""
        self.set_openable(bool(self.notes) or self.reason_cut or self.expanded)
        self.show_whole()

    def show_whole(self):
        """The reason stands in the row once: on its line, or whole inside the open row, and then the line goes."""
        if self.whole is not None:
            inside = self.reason_cut or not self.notes
            set_shown(self.whole, inside)
            set_shown(self.reason, not (inside and self.expanded))

    def set_expanded(self, expanded, animate=True):
        if expanded and not self.header.live:
            return   # nothing to open
        if expanded and not self.filled:
            self.fill()
        super().set_expanded(expanded, animate)
        self.show_whole()

    def fill(self):
        """Make the inside: at the first opening, so a pack of 40 mods makes 40 light rows."""
        self.filled = True
        if self.reason is not None:
            self.whole = label(self.reason.text(), "body", wrap=True)
            self.inside.addWidget(self.whole)
            self.show_whole()
        self.warning_notes = [WarningNote(warning) for warning in self.warnings]
        if len(self.warning_notes) == 1 and self.warning_notes[0].risk:
            self.warning_notes[0].chip.hide()   # the row's head, right above, wears it already
        for note in self.warning_notes:
            self.inside.addWidget(note)
        self.claims = QVBoxLayout()
        self.claims.setSpacing(6)
        self.inside.addLayout(self.claims)
        claims = self.found_claims()
        if self.researched and not claims:
            self.claims.addWidget(label("No sources found. Too little is known to say anything.", "small", wrap=True))
        for claim in claims:
            self.claims.addWidget(ClaimLine(claim))
            self.claims.addWidget(Sources(claim.sources))
        if shown_sources(self.pick.sources):
            self.sources = Sources(self.pick.sources)
            self.inside.addWidget(self.sources)
        for part in self.body.findChildren(QWidget):
            part.ensurePolished()   # measured in its own font from the first frame on

    def fill_again(self):
        """What is inside changed: made anew when it has been opened (it stays open), else at the first opening."""
        if not self.filled:
            return
        while self.claims.count():
            self.claims.takeAt(0).widget().deleteLater()
        self.inside.removeItem(self.claims)
        for part in self.body.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            self.inside.removeWidget(part)
            part.hide()
            part.deleteLater()
        self.whole = self.sources = None
        self.filled = False
        if self.expanded:
            self.fill()

    def show_research(self, research):
        self.research = research
        self.fill_again()
        self.show_closed()
        self.set_status("")

    def set_status(self, words, failed=False):
        """What its lookup is doing: ``words`` while it waits or after it failed (then with Try again); "" when
        nothing runs, and Look up sources… is back unless it has been researched."""
        self.status.setText(words)
        set_shown(self.retry, bool(words) and failed)
        set_shown(self.status_row, bool(words))
        if self.look_up is not None:
            set_shown(self.look_up, not words and not self.researched)


class ClaimLine(QWidget):
    """A researched claim's words. With no verbatim quote behind any of its sources it carries the Possible issue
    label, and never more."""

    def __init__(self, claim):
        super().__init__()
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        self.chip = None
        if not claim.quoted:
            self.chip = label_chip("possible_issue")
            line.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignTop)
        self.words = label(mods_ai.said(claim.text, claim.source), "body", wrap=True)
        line.addWidget(self.words, 1)


class ResearchDialog(Dialog):
    def __init__(self, parent, name, line):
        super().__init__(parent, f"Look up {name}", confirm="Look up", header_icon="Search")
        self.body.addWidget(rows_widget((("What it does", RESEARCH_DOES), ("Uses", line))))
        self.body.addWidget(label(WRONG, "small", wrap=True))


class SaveDialog(Dialog):
    def __init__(self, parent, name, count):
        super().__init__(parent, "Save as list", plural(count, "mod"),
                         confirm="Save", header_icon="Save")
        self.name = QLineEdit(name[:80])
        self.name.setMaxLength(80)
        self.name.setAccessibleName("The list’s name")
        self.name.textChanged.connect(lambda text: self.confirm_button.setEnabled(bool(text.strip())))
        self.body.addWidget(self.name)


class DraftSubject:
    """The Builder's draft for Mod Doctor: checked as it is, changed only once it is a saved list."""

    where = "list"
    blocked = "Save the pack as a list first, then fix it there."
    can_edit = False

    def __init__(self, name, mods, map_id):
        self.name, self.mods, self.map_id = name, tuple(mods), map_id

    def apply(self, owner, mods, done):
        done(self.blocked, "")


ASK = "ask"   # a save that would lose mods waits for the player's yes


def with_needs(api, entries, steam, asked=()):
    """``entries`` (Steam-confirmed picks) with the mods they need (mods/lookup's requires) that aren't picks,
    each just above the first pick that needs it, once Steam confirms it as an ARK mod: (entries, how many
    added). A pick Steam already refused (in ``asked``) isn't asked about again. Blocking: off the UI thread."""
    own = {entry.id for entry in entries} | set(asked)
    wanted = list(dict.fromkeys(mod_id for entry in entries if entry.enabled for mod_id in steam.requires.get(entry.id, ())
                                if mod_id not in own))[:min(50, MAX_MODS - len(entries))]   # a full list loses nothing
    if not wanted:
        return entries, 0
    more = mods_ai.check_on_steam(api, wanted)
    needs = [ModEntry(mod_id, more.titles[mod_id][:120], True) for mod_id in wanted if more.confirmed(mod_id)]
    if not needs:
        return entries, 0
    from .mods_page import needs_first
    return needs_first(entries, needs, steam.requires), len(needs)


class BuilderPanel(QWidget):
    """Build a pack: the brief, then the chat beside the pack."""

    def __init__(self, api, toast=None, *, lists=(), fetch_list=None, saved=None, check=None, use=None,
                 create=None, pictures=None, clock=time.time, allowance=None, details=None, account=None):
        super().__init__()
        self.account_fn = account      # account(): who is signed in; nothing waits on into another account
        self.setStyleSheet(STYLE_SHEET)
        self.details_fn = details      # details(WorkshopItem): a pick's details sheet
        self.api, self.toast_fn, self.clock = api, toast, clock
        self.fetch_list, self.saved_fn, self.check_fn = fetch_list, saved, check
        self.use_fn = use              # use(saved list): the Mods page's Use in a world dialog
        self.create_fn = create        # create(name, entries): New world with the picks as an import
        self.pictures = pictures       # mod_pictures.Pictures: each pick's Workshop picture
        self.saved_list = None
        self.allowance = allowance or ALLOWANCE
        self.maps = map_names()
        self.conversation = Conversation()
        self.brief_doc = {}
        self.start_pack = ()         # the mods of the list the player started from, as they were in it
        self.start_name = ""
        self.aside = frozenset()     # a pack over pack_keeper.SEND_MOST: the mods the player kept from the Builder
        self.last_change = None      # (the pack before it, the pack_keeper.Change): Undo
        self.held_off = frozenset()  # the mods the player has off
        self.pack = None
        self.optional_on = set()
        # The load order: every pick's place, the optional ones too (mods_ai.load_order). The Builder sets it
        # from the answer's loadOrder; a drag in the pack's Load order changes it; Save as list, Use in a world
        # and Create a world carry the mods in exactly this order.
        self.order = ()
        self.server_order = ()
        self.order_moved = False     # the player dragged a mod: a late answer about needs never undoes that
        self.requires = {}           # id -> the ids it needs (mods/lookup), once asked
        self.requires_asked = False
        self.sections = {}
        self.warning_cards = []
        self.pack_warnings = ()      # the newest answer's warnings: also on the rows of the mods they name
        self.gone = set()            # the mods Steam doesn't have (any more) as an ARK mod
        self.researched = set()
        self.research_results = {}
        # research26: the lookups that follow an answer by themselves. research_ids: this answer's picks to look
        # up, in pack order; research_queue: those not started yet; research_running: id -> True for one of the
        # queue's (False for the player's own Look up); research_gen counts up whenever the queue is cancelled,
        # so an answer that comes late is dropped.
        self.research_gen = 0
        self.research_ids = ()
        self.research_queue = []
        self.research_running = {}
        self.research_failed = set()
        self.research_stopped = False
        self.lookups = Lookups(self, clock, self.check_account, self.pump_research)
        self.research_account = None
        self.sent_bubble, self.sent_account, self.sent_by_itself = None, None, False   # the newest message's
        self.closed = False
        self.waits = {}          # what is being waited for -> since when (self.clock)
        self.slow_timer = QTimer(self)
        self.slow_timer.setInterval(1000)
        self.slow_timer.timeout.connect(self.check_slow)
        self.busy = False
        self.messages = 0
        self.saved_name = ""
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)

        named = QHBoxLayout()
        named.setSpacing(12)
        self.heading = label(TITLE, "title")
        named.addWidget(self.heading, 0, Qt.AlignmentFlag.AlignVCenter)
        named.addWidget(ai_chip(), 0, Qt.AlignmentFlag.AlignVCenter)
        self.beta = beta_chip()
        named.addWidget(self.beta, 0, Qt.AlignmentFlag.AlignVCenter)
        named.addStretch()
        # The uses line drops under the title when both don't fit; it was cut in a small window (24 Dec).
        head = SpillRow(spacing=12, room=lambda: named.sizeHint().width())
        head.setContentsMargins(0, 0, SCROLL_ROOM, 0)   # the uses line keeps clear of the page's scroll bar
        head.set_words(named)
        self.count = label("", "small")
        head.addWidget(self.count)
        column.addLayout(head)
        self.intro = label(INTRO, "page-subtitle", wrap=True)
        column.addWidget(self.intro)

        self.brief = BriefCard(self.maps, lists)
        column.addWidget(self.brief)
        start = self.brief.start_layout
        self.start_button = tool("Start building", self.start, "primary", "Sparkle")
        start.addWidget(self.start_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.start_cost = label("", "small", wrap=True)
        start.addWidget(self.start_cost, 1, Qt.AlignmentFlag.AlignVCenter)
        self.start_row = self.brief.start_row
        self.problem = label("", "warning-small", wrap=True)
        self.problem.hide()
        column.addWidget(self.problem)

        self.columns = QHBoxLayout()
        self.columns.setContentsMargins(0, 0, 0, 0)   # the page's own edges, as the brief (22 Dec: 9 px in)
        self.columns.setSpacing(16)
        self.chat = self.make_chat()
        self.pack_card = self.make_pack()
        # Close to even, as on board M16: the pack needs room for its sizes and switches beside each pick.
        # Each as tall as it is: side by side, the shorter one never grows an empty band to match the other.
        self.columns.addWidget(self.chat, 11, Qt.AlignmentFlag.AlignTop)
        self.columns.addWidget(self.pack_card, 10, Qt.AlignmentFlag.AlignTop)
        self.work = QWidget()
        work = QVBoxLayout(self.work)
        work.setContentsMargins(0, 0, 0, 0)
        work.setSpacing(12)
        # In a window too narrow for both: one at a time. Only a press on a tab switches; a pack that came or
        # changed meanwhile puts a dot on Pack.
        self.tabs = TabStrip()
        for key, words in (("chat", "Chat"), ("pack", "Pack")):
            self.tabs.add(key, words, lambda k=key: self.show_side(k)).setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.side, self.pack_unseen = "chat", False
        self.tabs.select("chat", animate=False)
        self.tabs.hide()
        self.page_places = {}    # "both", "chat", "pack" -> where the page was scrolled to
        self.page_place = None   # the one being put back, until the page is laid out
        self.place_timer = QTimer(self)
        self.place_timer.setSingleShot(True)
        self.place_timer.setInterval(PLACE_MS)
        self.place_timer.timeout.connect(self.place_kept)
        work.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft)
        work.addLayout(self.columns)
        self.work.hide()
        column.addWidget(self.work)
        column.addStretch(1)
        self.redraw()
        mods_ai.read_limits(self, api, self.allowance, read_later, self.redraw)   # today's uses, free, when it answers

    # Parts -----------------------------------------------------------------------------------------------------
    def make_chat(self):
        card_ = QFrame()
        card_.setObjectName("card")
        card_.setMinimumWidth(CHAT_LEAST)
        column = QVBoxLayout(card_)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(12)
        top = QHBoxLayout()
        self.brief_line = label("", "small", wrap=True)
        top.addWidget(self.brief_line, 1)
        top.addWidget(tool("Start over", self.start_over, "ghost", "Refresh"))
        column.addLayout(top)
        self.scroll = ChatScroll(CHAT_TALL)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll.setObjectName("chatScroll")
        self.scroll.viewport().setAutoFillBackground(False)
        holder = QWidget()
        holder.setObjectName("chatHolder")
        self.bubbles = QVBoxLayout(holder)
        self.bubbles.setContentsMargins(0, 0, 6, 0)
        self.bubbles.setSpacing(10)
        self.bubbles.addStretch(1)
        self.scroll.setWidget(holder)
        column.addWidget(self.scroll)
        self.thinking = Activity("Waiting for the answer")
        self.thinking.hide()
        column.addWidget(self.thinking)
        self.still_working = label(STILL_WORKING, "small")   # the answer takes longer than SLOW_AFTER seconds
        self.still_working.hide()
        column.addWidget(self.still_working)
        # build26: the answer failed (an error, or the model's answer was dropped). The chat stays as it was,
        # the player's last message included; Try again sends that message once more.
        self.failed_row = QWidget()
        failed = QHBoxLayout(self.failed_row)
        failed.setContentsMargins(0, 0, 0, 0)
        failed.setSpacing(10)
        self.failed_line = label(NO_ANSWER, "field-error", wrap=True)
        failed.addWidget(self.failed_line, 1)
        self.retry_button = tool("Try again", self.try_again, "secondary", "Refresh")
        failed.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.failed_row.hide()
        self.failed_text = ""
        column.addWidget(self.failed_row)
        self.resend = Resend(self.clock, self.check_account, self.send_again, self.cancel_resend)
        column.addWidget(self.resend)
        # build27: the server's time ran out before the answer was whole. Calm, never an error: what came stays.
        self.partial_line = InfoLine(mods_ai.PARTIAL)
        self.partial_line.hide()
        column.addWidget(self.partial_line)
        # Things to say next: always the last answer's own (up to 3, new with every answer), else what the pack
        # itself asks for. They are gone while an answer is written, and one that was said doesn't come back.
        self.suggestions = QWidget()
        self.suggestion_flow = FlowLayout(8)
        self.suggestions.setLayout(self.suggestion_flow)
        self.suggestion_buttons, self.suggested = [], ()
        self.said, self.asking = set(), None     # what was sent in this chat (in plain form); the answer awaited
        self.steam_tags = {}                     # id -> its Steam tags, once Steam was asked about the pack
        self.writing = False                     # an answer is being written: the buttons are gone, their room stays
        self.arriving, self.arrival = [], None   # the covers of what fades in, and the tween that clears them
        self.show_suggestions(SUGGESTIONS)
        self.suggestions.hide()
        column.addWidget(self.suggestions)
        self.input_row = QWidget()
        line = QHBoxLayout(self.input_row)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(8)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Say what to change")
        self.input.setMaxLength(1000)
        self.input.setAccessibleName("Your message")
        self.input.setMinimumWidth(INPUT_LEAST)
        self.input.returnPressed.connect(self.send_typed)
        self.input.textChanged.connect(lambda _text: self.redraw())
        line.addWidget(self.input, 1)
        self.send_button = tool("Send", self.send_typed, "primary", "Upload")
        line.addWidget(self.send_button)
        column.addWidget(self.input_row)
        # After MAX_TURNS messages the conversation ends: the box closes, the pack stays and can be saved.
        self.full_row = QWidget()
        full = QHBoxLayout(self.full_row)
        full.setContentsMargins(0, 0, 0, 0)
        full.setSpacing(12)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.full_line = label(FULL, "row-title", wrap=True)
        words.addWidget(self.full_line)
        words.addWidget(label(FULL_DETAIL, "small", wrap=True))
        full.addLayout(words, 1)
        self.new_pack_button = tool("Start a new pack", self.start_over, "primary", "Plus")
        full.addWidget(self.new_pack_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.full_row.hide()
        column.addWidget(self.full_row)
        self.send_cost = label("", "small", wrap=True)
        column.addWidget(self.send_cost)
        column.addWidget(label(WRONG, "small", wrap=True))
        column.addWidget(label(CANT_KNOW, "small", wrap=True))
        return card_

    def make_pack(self):
        """The pack (boards M16, M24): its head, the picks and warnings, and the actions under them. It scrolls
        with the page, never in a box of its own inside it (22 Dec, the owner: one scroll)."""
        card_ = QFrame()
        card_.setObjectName("card")
        column = QVBoxLayout(card_)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(6)
        top = QHBoxLayout()
        top.addWidget(label("The pack", "row-title"))
        top.addStretch()
        self.pack_line = label("", "small")
        top.addWidget(self.pack_line)
        column.addLayout(top)
        self.pack_name = label("", "small", wrap=True)
        column.addWidget(self.pack_name)
        self.pack_note = label(NOT_RESEARCHED, "small")   # build26: the pack came without research
        self.pack_note.setAccessibleName("This pack: not researched")
        self.pack_note.hide()
        column.addWidget(self.pack_note)
        self.research_line = label("", "small", wrap=True)   # research26: "Researching 2 of 6…", above the picks
        self.research_line.setAccessibleName("Source lookups")
        self.research_line.hide()
        column.addWidget(self.research_line)
        self.change_line = ChangeLine(self.undo_change)   # "Added 3 · Removed 0", Undo
        column.addWidget(self.change_line)
        self.empty_pack = label(NO_PACK, "muted", wrap=True)
        column.addWidget(self.empty_pack)
        holder = QWidget()
        holder.setObjectName("chatHolder")
        self.pack_list = holder
        inner = QVBoxLayout(holder)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(6)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        inner.addLayout(self.rows)
        self.row_widgets = []
        self.order_box = OrderBox(self.move_mod, self.open_order_details if callable(self.details_fn) else None)
        self.order_box.hide()
        inner.addWidget(self.order_box)
        self.warnings = QVBoxLayout()
        self.warnings.setContentsMargins(0, 6, 0, 6)
        self.warnings.setSpacing(6)
        inner.addLayout(self.warnings)
        column.addWidget(holder)
        # Pinned at the bottom: what a draft is, then the actions.
        self.actions_box = QWidget()
        actions = QVBoxLayout(self.actions_box)
        actions.setContentsMargins(0, 8, 0, 0)
        actions.setSpacing(8)
        draft = QHBoxLayout()
        draft.setSpacing(10)
        self.draft = label(DRAFT, "small", wrap=True)
        draft.addWidget(self.draft, 1)
        self.check_button = tool("Check with Mod Doctor", self.check, "link", "Sparkle")
        draft.addWidget(self.check_button, 0, Qt.AlignmentFlag.AlignVCenter)
        actions.addLayout(draft)
        self.create_button = tool("Create a world with this", self.create_world, "primary", "Plus")
        actions.addWidget(self.create_button)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.save_button = tool("Save as list", self.save, "secondary", "Save")
        self.use_button = tool("Use in a world", self.use_saved, "secondary", "Worlds")
        buttons.addWidget(self.save_button, 1)
        buttons.addWidget(self.use_button, 1)
        actions.addLayout(buttons)
        self.saved_line = label("", "success-small", wrap=True)
        self.saved_line.hide()
        actions.addWidget(self.saved_line)
        column.addWidget(self.actions_box)
        return card_

    # Layout ----------------------------------------------------------------------------------------------------
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()

    def showEvent(self, event):
        super().showEvent(event)
        page = self.page_scroll()
        if page is not None and page is not self.page:
            self.page = page
            page.verticalScrollBar().rangeChanged.connect(self.page_changed)
        self.arrange()

    page = None

    @property
    def seen(self):
        """What stands on screen: "both", or the one the tabs show."""
        return self.side if self.tabbed else "both"

    tabbed = False

    def arrange(self):
        """Side by side, or one at a time with the tabs. Only what is shown changes: nothing is made anew, so what
        was typed, the open rows and the places scrolled to stay."""
        tabbed = self.width() < WIDE
        page = self.page_scroll()
        room = page.viewport().height() - AROUND_CHAT if tabbed and page is not None else CHAT_TALL
        if tabbed != self.tabbed:
            self.leave_place()
            self.tabbed = tabbed
            self.show_seen()
        self.scroll.set_cap(max(CHAT_LOW, min(CHAT_TALL, room)))

    def show_side(self, side):
        """A press on Chat or Pack."""
        if side != self.side:
            self.leave_place()
            self.side = side
            self.show_seen()
        self.tabs.select(side)

    def show_seen(self):
        seen = self.seen
        page = self.page_scroll()
        if page is not None:
            page.setUpdatesEnabled(False)   # shown once, laid out and in its place
        set_shown(self.tabs, self.tabbed)
        parts = [(self.chat, seen != "pack"), (self.pack_card, seen != "chat")]
        for card_, shown in sorted(parts, key=lambda part: part[1]):   # hidden first: never both in a narrow window
            set_shown(card_, shown)
        if seen != "chat":
            self.pack_unseen = False
        self.show_tab_words()
        if page is not None:
            self.go_to_place(self.page_places.get(seen))
            page.setUpdatesEnabled(True)

    def show_tab_words(self):
        count = len(self.entries()) if self.pack is not None else 0
        words = f"Pack ({count})" if count else "Pack"
        set_tab_words(self.tabs, "pack", words, dot=self.pack_unseen)
        self.tabs.tabs["pack"].setAccessibleName(words + (", changed" if self.pack_unseen else ""))

    def page_scroll(self):
        """The page's scroll area this panel stands in."""
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        return parent

    def leave_place(self):
        page = self.page_scroll()
        if page is not None and self.page_place is None:
            self.page_places[self.seen] = page.verticalScrollBar().value()

    def go_to_place(self, place):
        """The page back where it was scrolled to: now, and again as its height follows in the next passes."""
        bar = self.page_scroll().verticalScrollBar()
        self.page_place = bar.value() if place is None else place
        Reveal.of(self.work)._settle()   # as a fold does: laid out up to the page in this frame
        self.keep_place()
        self.place_timer.start()

    def keep_place(self):
        page = self.page_scroll()
        if self.page_place is not None and page is not None:
            page.verticalScrollBar().setValue(self.page_place)

    def page_changed(self, *_range):
        """The page got higher or lower, or what is on it did."""
        self.keep_place()
        self.arrange()

    def place_kept(self):
        self.page_place = None

    def toast(self, title, body=""):
        if callable(self.toast_fn):
            self.toast_fn(title, body)

    # Talking ---------------------------------------------------------------------------------------------------
    def start(self):
        """Start building: the brief becomes the first message (one of today's Builder messages)."""
        if self.busy or self.api is None or self.allowance.spent("build") or self.allowance.spent("packs"):
            return False
        self.brief_doc = self.brief.value()
        self.research_on = self.brief.research.isChecked()
        list_id = self.brief.start_from.currentData()
        first = self.brief.wants.text().strip() or "Build a pack from this brief."
        if list_id and callable(self.fetch_list):
            self.busy = True
            self.redraw()

            def got(found):
                self.busy = False
                if found is None:
                    self.say_problem("That list couldn’t be read. Try again in a moment.")
                    self.redraw()
                    return
                self.start_with(found.mods, found.name)
                if not self.choose_read():   # nothing was sent: the brief stays as it is
                    self.start_with(())
                    self.redraw()
                    return
                self.begin(first)
            self.fetch_list(list_id, got)
            return True
        self.begin(first)
        return True

    research_on = False

    def start_with(self, mods, name=""):
        """The mods the pack starts with (ModEntry, on or off): a list's, a world's or an import's."""
        self.start_pack, self.start_name = tuple(mods), name or ""
        self.gone = {entry.id for entry in self.start_pack if entry.unavailable}

    def state(self):
        """The pack as it is now (pack_keeper.State); before the first answer, what the player started from."""
        if self.pack is None:
            return pack_keeper.start_state(self.start_pack, self.start_name)
        return pack_keeper.State(self.pack, frozenset(self.optional_on), tuple(self.order), tuple(self.server_order),
                                 self.order_moved, self.held_off)

    def choose_read(self):
        """A pack with more mods than a message takes: the player says once which of them the Builder reads. False on
        Cancel: nothing may be sent."""
        entries = pack_keeper.everything(self.state())
        aside = self.aside & {entry.id for entry in entries}
        if len(entries) <= pack_keeper.SEND_MOST:
            aside = frozenset()
        elif len(entries) - len(aside) > pack_keeper.SEND_MOST:
            dialog = ReadDialog(self.window(), entries, aside)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return False
            aside = dialog.aside
        self.aside = aside
        return True

    def begin(self, first):
        self.brief.hide()
        self.start_row.hide()
        self.intro.hide()
        self.work.show()
        self.brief_line.setText(mods_ai.brief_words(self.brief_doc, self.maps))
        self.send(first)

    def suggest(self, words):
        """A suggestion is sent at once (build27, decided): it shows in the chat as the player's own message.
        One that can't go now (an answer is on its way, nothing left today) waits in the box instead."""
        if not self.send(words):
            self.input.setText(words)
            self.input.setFocus()

    def show_suggestions(self, words):
        """The buttons under the chat: ``words`` (mods_api.read_suggestions cleaned an answer's) but for what was
        said in this chat already. A click sends it."""
        words = tuple(said for said in words if self.plain(said) not in self.said)
        if words == self.suggested:
            return
        self.suggested = words
        while self.suggestion_flow.count():
            item = self.suggestion_flow.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self.suggestion_buttons = []
        for said in words:
            control = tool(said, lambda checked=False, w=said: self.suggest(w), "secondary")
            control.setAccessibleName(said)
            control.words = said
            self.suggestion_buttons.append(control)
            self.suggestion_flow.addWidget(control)
            control.setVisible(not self.writing)
        self.suggestions.updateGeometry()

    @staticmethod
    def plain(words):
        """Words to compare: without case and extra spaces."""
        return " ".join(words.split()).casefold()

    def show_writing(self):
        """While an answer is written the suggestions are gone, but their room stays (less what the waiting line
        takes): the message box doesn't move. With the answer they are back."""
        writing = "build" in self.waits
        if writing != self.writing:
            self.writing = writing
            room = 0
            if writing and self.suggestions.isVisibleTo(self):
                room = max(0, self.suggestions.height() - self.thinking.height() - self.chat.layout().spacing())
            self.suggestions.setMinimumHeight(room)
            for control in self.suggestion_buttons:
                control.setVisible(not writing)
        shown = bool(self.suggested) if not writing else self.suggestions.minimumHeight() > 0
        set_shown(self.suggestions, shown and self.messages > 0 and not self.conversation.full and not self.resend.waiting)

    def fade_in(self, *parts):
        """An answer and its suggestions come together: what is behind them clears off them, nothing moves."""
        self.arrived()
        for part in parts:
            if part is not self.suggestions:
                part.show()   # Qt would show a new message only in the next pass
        self.scroll.widget().layout().activate()
        self.scroll.settle()   # each has its place before it is covered
        self.to_bottom()
        parts = [part for part in parts if part.isVisible()]
        if not parts or reduces_motion():
            return
        self.arriving = [FadeCover(part, surface_colour(self.scroll)) for part in parts]
        self.arrival = Tween(self, 1.0, MOTION["fade"])
        self.arrival.changed.connect(self.clear_covers)
        self.arrival.finished.connect(self.arrived)
        self.arrival.to(0.0)

    def clear_covers(self, level):
        for cover in self.arriving:
            cover.follow()
            cover.set_level(level)

    def arrived(self):
        if self.arrival is not None:
            self.arrival.stop()
            self.arrival.deleteLater()
        for cover in self.arriving:
            cover.hide()
            cover.deleteLater()
        self.arriving, self.arrival = [], None

    def send_typed(self):
        text = self.input.text().strip()
        if not text:
            return
        self.input.clear()   # before sending: an answer that fails puts it back
        if not self.send(text):
            self.input.setText(text)

    def try_again(self):
        """Try again after an answer that failed: the same message, already in the chat, goes out once more."""
        text = self.failed_text
        return bool(text) and self.send(text, again=True)

    def show_failed(self, text=""):
        self.failed_text = text
        set_shown(self.failed_row, bool(text))

    # A message sharever.app put off (builder_waits.Resend) ------------------------------------------------------
    def account_now(self):
        return self.account_fn() if callable(self.account_fn) else None

    def check_account(self):
        """While something waits: signed out, or in to another account, and nothing goes on by itself."""
        if self.resend.waiting and self.account_now() != self.sent_account:
            self.cancel_resend()
        if self.lookups.hold.active and self.account_now() != self.research_account:
            self.cancel_research(everything=True)

    def put_off(self, text, error):
        """mods/build said "not so fast": the message goes once more by itself, or back in the box."""
        if self.closed:
            return
        seconds = seconds_of(error)
        if self.sent_by_itself or seconds > WAIT_MOST or self.account_now() != self.sent_account:
            self.resend.refused_again(seconds, self.back_in_box(text))
        else:
            self.resend.begin(text, seconds)
        self.redraw()

    def send_again(self):
        if self.account_now() != self.sent_account:
            self.cancel_resend()
        elif self.busy or QApplication.activeModalWidget() is not None:   # a save, or a dialog about this pack
            self.resend.hold_on()
        else:
            text = self.resend.clear()
            if not self.send(text, again=True, by_itself=True):
                self.back_in_box(text)

    def cancel_resend(self):
        text = self.resend.clear()
        if text:
            self.back_in_box(text)

    def back_in_box(self, text):
        """A message that didn't go is out of the chat and in the box again, before anything typed meanwhile."""
        typed = self.input.text().strip()
        both = text if typed in ("", text) else f"{text} {typed}"
        if len(both) > self.input.maxLength():
            return False   # no room for both: each stays where it is
        self.input.setText(both)
        bubble, self.sent_bubble = self.sent_bubble, None
        for index in range(self.bubbles.count()):
            line = layout_at(self.bubbles, index)
            if bubble is not None and line is not None and line.indexOf(bubble) >= 0:
                self.bubbles.takeAt(index)
                line.removeWidget(bubble)
                bubble.hide()
                bubble.deleteLater()
                self.scroll.updateGeometry()
                break
        return True

    def send(self, text, again=False, by_itself=False):
        if self.busy or self.api is None or not text.strip() or self.allowance.spent("build") \
                or self.conversation.full or not self.choose_read():
            return False
        waited = self.resend.clear()   # sent by hand meanwhile: the one that waited never goes by itself
        if waited and waited != text:
            self.back_in_box(waited)
        again = again or waited == text   # the same words sent by hand: they are in the chat already
        self.busy = True
        self.sent_account, self.sent_by_itself = self.account_now(), by_itself
        self.cancel_research()   # a new message: the lookups of the answer before it stop here
        self.wait("build")
        self.said.add(self.plain(text))
        self.show_suggestions(self.suggested)   # the one just said is gone from them for good
        if not again:
            self.sent_bubble = self.add_bubble(text, mine=True)   # a retry's message is in the chat already
        self.show_failed("")
        self.say_problem("")
        self.partial_line.hide()   # it spoke for the answer before this message
        api, conversation, brief = self.api, self.conversation, dict(self.brief_doc)
        current = [entry for entry in pack_keeper.everything(self.state()) if entry.id not in self.aside]
        research = self.research_on

        def work():
            try:
                return api.build(conversation, text, brief=brief, current_pack=current, research=research), None
            except ModsError as error:
                return None, error
            except Exception as error:   # noqa: BLE001 - Send must come back whatever went wrong
                log.info("mods/build failed: %s", type(error).__name__)
                return None, ModsError("server_error")

        asking = self.asking = object()

        def done(answer):
            if asking is self.asking:   # not one that came twice, or after Start over
                self.asking = None
                self.answered(text, *answer)
            elif conversation is not self.conversation:   # started over meanwhile: only the uses left count
                left = getattr(answer[0] or answer[1], "left", None)
                if left is not None:
                    self.allowance.note("build", left)
                    self.redraw()

        read_later(self, "build", work, done)
        self.redraw()
        return True

    def answered(self, text, reply, error):
        self.busy = False
        self.waited("build")
        if error is not None:
            log.info("mods/build failed: %s", error.code)
            if error.left is not None:
                self.allowance.note("build", error.left)
            if too_fast(error):
                self.put_off(text, error)
                return
            if mods_ai.monthly_limit(error):
                self.allowance.pause(error.resumes_at)
                words = self.allowance.paused_line()
            elif mods_ai.daily_limit(error) and error.field == "conversation":
                self.allowance.refused("packs", error, self.clock())
                words = f"{self.allowance.line('packs', self.clock())}. The pack so far stays here."
            elif error.code == "payload_too_large":
                words = TOO_LONG
                if not self.input.text():
                    self.input.setText(text)
            elif mods_ai.daily_limit(error):
                self.allowance.refused("build", error, self.clock())
                words = f"{self.allowance.line('build', self.clock())}. The pack so far stays here."
            elif error.code == "network":
                words = error_words(error).replace("Mod Doctor", "The Modpack Builder")
                words += " Your message is back in the box: press Send again."
                if not self.input.text():
                    self.input.setText(text)
            elif error.code in SAID_BY_ITS_OWN_WORDS:
                words = error_words(error).replace("Mod Doctor", "The Modpack Builder")
            else:
                # the server answered with an error, or dropped the model's answer (empty or invalid): one clear
                # line and Try again. Nothing in the chat is taken away.
                self.show_failed(text)
                self.redraw()
                QTimer.singleShot(0, self, self.to_bottom)
                return
            self.add_bubble(words, mine=False, note=True)
            self.redraw()
            return
        self.messages += 1
        if self.conversation.turns == 1:
            self.allowance.began()   # a new conversation: one of today's packs
        self.allowance.note("build", reply.left)
        answer = getattr(reply, "answer", None) or mods_api.read_answer({"warnings": list(reply.warnings)},
                                                                         reply.reply, reply.pack)
        before, change = self.state(), None
        if reply.pack is not None:   # the pack never gets shorter by itself: pack_keeper has the rule
            change = pack_keeper.merge(before, reply.pack, answer.load_order, text, unseen=self.aside,
                                       whole=not getattr(reply, "partial", False), requires=self.requires)
            if answer.load_order:
                answer = replace(answer, load_order=change.state.order)
        bubble = self.add_answer(answer, reply.questions, self.pick_names(change.state.pack if change else self.pack))
        self.researched |= set(reply.researched)
        if change is not None:
            self.show_state(change.state, reply.not_researched, getattr(reply, "none_researched", False))
            self.last_change = (before, change) if before.pack is not None else None
            self.change_line.show_change(change if self.last_change else None)
        self.show_warnings(answer.warnings)
        own = getattr(reply, "suggestions", ())   # none from an older server: what the pack itself asks for
        self.show_suggestions(own or mods_ai.pack_suggestions(self.pack, self.optional_on, self.requires, self.steam_tags))
        set_shown(self.partial_line, bool(getattr(reply, "partial", False)))
        self.redraw()
        self.fade_in(bubble, self.suggestions)
        if self.research_on and reply.pack is not None and reply.not_researched:
            # the answer is on screen; the picks it lists as not researched are looked up now, by themselves
            self.queue_research(reply.not_researched)

    @staticmethod
    def pick_names(pack):
        """Each pick's name by its id, for the answer's load order and a warning's chips."""
        return {pick.id: pick.title or f"Workshop mod {pick.id}"
                for pick in ((pack.core + pack.optional) if pack is not None else ())}

    def add_answer(self, answer, questions=(), names=None):
        """The Builder's answer as a message in parts: summary, points, load order, questions."""
        bubble = AnswerBubble(answer, questions, names, "Here is the pack.")
        for motion in bubble.motions():
            motion.progress.connect(self.scroll.settle)
        fill_pictures(self, self.pictures, [line.tile for line in bubble.order_lines])
        return self.place_bubble(bubble, mine=False)

    def add_bubble(self, text, mine, note=False):
        return self.place_bubble(Bubble(text, mine, note), mine)

    def place_bubble(self, bubble, mine):
        line = QHBoxLayout()
        line.setSpacing(0)
        if mine:
            line.addStretch(1)
            line.addWidget(bubble, 4)
        else:
            line.addWidget(bubble, 1)   # an answer's words get the chat's full width
        self.bubbles.addLayout(line)
        self.scroll.updateGeometry()   # as tall as its messages, up to its cap
        QTimer.singleShot(0, self, self.to_bottom)
        return bubble

    def to_bottom(self):
        self.scroll.to_end()

    def say_problem(self, words):
        self.problem.setText(words)
        set_shown(self.problem, bool(words))

    # The pack ----------------------------------------------------------------------------------------------------
    def show_state(self, state, not_researched=(), none_researched=False):
        self.optional_on, self.held_off = set(state.on), state.held_off
        self.show_pack(state.pack, not_researched, none_researched, state.server_order)
        self.order, self.server_order, self.order_moved = state.order, state.server_order, state.moved

    def show_by_hand(self, state):
        """The pack after Undo or Remove: what the last answer said about sources stays, and a mod that isn't in it any
        more isn't looked up."""
        noted = not self.pack_note.isHidden()
        self.show_state(state)
        set_shown(self.pack_note, noted)
        self.research_queue = [mod_id for mod_id in self.research_queue if mod_id in state.picks]
        self.research_ids = tuple(mod_id for mod_id in self.research_ids if mod_id in state.picks)
        self.show_research_line()
        self.change_line.show_change(self.last_change[1] if self.last_change else None)
        self.redraw()

    def undo_change(self):
        """Undo: the pack, its order and what was on, exactly as before the last change."""
        if self.busy or self.last_change is None:
            return False
        (before, _change), self.last_change = self.last_change, None
        self.show_by_hand(before)
        return True

    def remove_mod(self, mod_id):
        """Remove on a mod's row."""
        before = self.state()
        change = pack_keeper.without(before, mod_id)
        if self.busy or not change.removed:
            return False
        self.last_change = (before, change)
        self.show_by_hand(change.state)
        return True

    def show_pack(self, pack, not_researched=(), none_researched=False, load_order=()):
        old_on, old = self.optional_on, self.pack
        self.pack = pack
        if self.tabbed and self.side == "chat" and (
                old is None or [(p.id, p.title) for p in old.core + old.optional] != [
                    (p.id, p.title) for p in pack.core + pack.optional] or old.name != pack.name):
            self.pack_unseen = True
        self.optional_on = {pick.id for pick in pack.optional if pick.id in old_on}
        ids = {pick.id for pick in pack.core + pack.optional}
        # The same pack again, or with mods added: the open rows stay open. Any other pack starts closed.
        same = old is not None and {pick.id for pick in old.core + old.optional} <= ids
        opened = {row.pick.id: row for row in self.row_widgets if isinstance(row, PickRow) and row.expanded} \
            if same else {}
        if load_order or not (self.order_moved and set(self.order) == ids):
            # the Builder sets the order; with none from the server and the same mods, a dragged order stays
            self.server_order = tuple(load_order)
            self.order = mods_ai.load_order(pack, self.server_order, self.requires)
            self.order_moved = False
        unclear = set(not_researched)
        if none_researched:   # research.notResearched was true: the whole pack
            unclear |= {pick.id for pick in pack.core + pack.optional}
        set_shown(self.pack_note, bool(unclear))
        for old in self.row_widgets:
            self.rows.removeWidget(old)
            old.hide()
            old.deleteLater()
        self.row_widgets = []
        self.sections = {}
        for title, picks, optional in (("Core", pack.core, False), ("Optional", pack.optional, True)):
            if not picks:
                continue
            heading = self.sections[title] = SectionHead(title, len(picks), CORE_NOTE if not optional else "")
            self.row_widgets.append(heading)
            for pick in picks:
                checked = pick.id in self.researched or (pick.sources and pick.id not in unclear)
                row = PickRow(pick, optional, pick.id in self.optional_on, self.switch_optional, checked,
                              self.look_up, self.open_details if callable(self.details_fn) else None,
                              self.retry_research, self.pack_warnings, pick.id in self.gone)
                row.offer_remove(self.remove_mod)
                if pick.id in self.research_results:
                    row.show_research(self.research_results[pick.id])
                if pick.id in opened:
                    if row.reason is not None:   # it has no width yet: cut as it was, until it has one
                        row.reason.cut = opened[pick.id].reason_cut
                        row.show_reason()
                    row.set_expanded(True, animate=False)
                self.row_widgets.append(row)
                self.show_row_state(pick.id)
        for widget in self.row_widgets:
            self.rows.addWidget(widget)
        fill_pictures(self, self.pictures, [row.tile for row in self.row_widgets if isinstance(row, PickRow)])
        self.pack_name.setText(pack.name)
        self.forget_saved()

    def show_warnings(self, warnings):
        """What to know about the pack, as compact cards grouped by kind (in mods_api.WARNING_KINDS' order). A
        plain text is a card of kind Other."""
        while self.warnings.count():
            item = self.warnings.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        found = [item if isinstance(item, PackWarning) else PackWarning("other", "", str(item)) for item in warnings]
        found.sort(key=lambda item: mods_api.WARNING_KINDS.index(item.kind)
                   if item.kind in mods_api.WARNING_KINDS else len(mods_api.WARNING_KINDS))
        names = self.pick_names(self.pack)
        self.warning_cards = [WarningCard(item, names) for item in found]
        for card_ in self.warning_cards:
            self.warnings.addWidget(card_)
        self.pack_warnings = tuple(found)
        for row in self.row_widgets:
            if isinstance(row, PickRow):
                row.set_facts(warnings=found)

    def note_steam(self, asked, missing):
        """Steam answered about the picks ``asked`` and doesn't have ``missing`` as ARK mods: said on their rows."""
        self.gone = (self.gone - set(asked)) | set(missing)
        for row in self.row_widgets:
            if isinstance(row, PickRow):
                row.set_facts(gone=row.pick.id in self.gone)

    def switch_optional(self, mod_id, on):
        (self.optional_on.add if on else self.optional_on.discard)(mod_id)
        self.held_off = self.held_off - {mod_id} if on else self.held_off | {mod_id}
        if on and mod_id not in self.server_order:
            self.ask_requires()
        self.redraw()

    def ask_requires(self):
        """What the picks need (mods/lookup: free, no AI), asked once a pack, on the first optional mod switched
        on that the answer's load order doesn't place: it then goes right after the mods it needs."""
        if self.requires_asked or self.api is None or self.pack is None:
            return False
        self.requires_asked = True
        api, pack = self.api, self.pack
        ids = [pick.id for pick in pack.core + pack.optional]

        def done(steam):
            if steam is None or pack is not self.pack:
                return
            if steam.checked:
                self.note_steam(ids, steam.missing(ids))
                self.steam_tags = dict(steam.tags)
            if not steam.requires:
                return
            self.requires = dict(steam.requires)
            if not self.order_moved:
                self.order = mods_ai.load_order(pack, self.server_order, self.requires)
                self.redraw()

        read_later(self, "pack needs", lambda: mods_ai.check_on_steam(api, ids), done)
        return True

    def move_mod(self, mod_id, target):
        """A drag's drop in the pack's Load order: ``mod_id`` goes to place ``target`` (0-based, among the
        draft's mods as they stood)."""
        shown = [entry.id for entry in self.entries()]
        order = mods_ai.moved(self.order, shown, mod_id, target)
        if mod_id not in shown or order == tuple(self.order):
            return False
        self.order, self.order_moved = order, True
        self.forget_saved()
        self.redraw()
        return True

    def to_save(self, state=None, steam=None):
        """What a save or a new world gets: the mods that are on, and the player's own that are off."""
        return pack_keeper.to_save(state or self.state(), {entry.id for entry in self.start_pack}, steam)

    def goes(self, entries, kept):
        """(why, names) of what a save would lose: of the list the player started from, and of the pack."""
        there = {entry.id for entry in entries}
        out = [entry for entry in pack_keeper.lost(self.start_pack, kept) if entry.id not in there]
        return (("Not in the pack any more", [pack_keeper.name_of(entry) for entry in out]),
                ("Steam doesn’t have", [pack_keeper.name_of(entry) for entry in pack_keeper.lost(entries, kept)]))

    def may_go(self, what, confirm, parts):
        """Ask before mods go: True to go on, at once when none do."""
        count = sum(len(names) for _why, names in parts)
        note = f"Your list {self.start_name} stays as it is." if self.start_pack and self.start_name else ""
        return not count or ask_removal(self.window(), f"{what} {without_words(count)}?", confirm, parts, note)

    def entries(self):
        return mods_ai.in_order(mods_ai.pack_entries(self.pack, self.optional_on), self.order)

    def open_order_details(self, mod_id):
        """A click on a Load order row: the details sheet of that mod, named as its row is."""
        from ..workshop_search import WorkshopItem
        row = self.order_box.rows.get(mod_id)
        self.details_fn(WorkshopItem(mod_id, getattr(getattr(row, "entry", None), "label", "") or ""))

    def open_details(self, pick):
        from ..workshop_search import WorkshopItem
        self.details_fn(WorkshopItem(pick.id, pick.title or "", size=pick.size_bytes))

    def look_up(self, pick):
        """Look up sources for one pick: one of today's source lookups, after its own confirm."""
        if self.api is None or self.allowance.spent("research") or pick.id in self.research_results \
                or pick.id in self.research_running:
            return False
        dialog = ResearchDialog(self.window(), pick.title or f"Workshop mod {pick.id}",
                                self.allowance.line("research", self.clock()))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        if pick.id in self.research_results or pick.id in self.research_running:
            return False   # the queue came to it while the dialog was open
        self.start_or_wait(pick.id, queued=False)
        return True

    # Looking the picks up by themselves (research26) -------------------------------------------------------------
    def queue_research(self, ids):
        """Look up the picks in ``ids`` (an answer's research.notResearched) one by one, core first, at most
        RESEARCH_AT_ONCE at a time. No confirm each: Look up sources on the brief already said one lookup per
        mod. One that has its research already is left out."""
        if self.api is None or self.pack is None:
            return False
        wanted = set(ids)
        todo = [pick.id for pick in self.pack.core + self.pack.optional
                if pick.id in wanted and pick.id not in self.research_results]
        todo = list(dict.fromkeys(todo))
        if not todo:
            return False
        self.research_ids = tuple(todo)
        self.research_queue = [mod_id for mod_id in todo if mod_id not in self.research_running]
        self.research_failed, self.research_stopped = set(), False
        self.research_account = self.account_now()
        self.stop_waiting()   # what a lookup of the player's own left waiting: this queue has its own wait
        self.lookups.refusals = 0
        self.pack_note.hide()   # the line above the picks says how far the lookups are
        self.pump_research()
        return True

    def pump_research(self):
        """Start the next lookups of the queue, while there is room and today has lookups left."""
        if self.closed:
            return
        while self.research_queue and not self.research_stopped \
                and self.lookups.room(len(self.research_running), RESEARCH_AT_ONCE):
            if self.account_now() != self.research_account:
                self.cancel_research(everything=True)
                return
            if self.allowance.spent("research"):
                self.research_stopped = True   # none left today, or AI is paused: the rest stays not researched
                break
            mod_id = self.lookups.next_of(self.research_queue, self.research_ids, self.row_of)
            if mod_id is None:
                break   # asked for before a cancel and not answered yet: that answer comes here again
            self.research_queue.remove(mod_id)
            if mod_id not in self.research_results and mod_id not in self.research_running:
                self.run_research(mod_id, queued=True)
        if self.research_stopped:
            self.stop_waiting()
        self.show_research_line()

    def stop_waiting(self):
        for mod_id in self.lookups.clear():
            self.show_row_state(mod_id)

    def start_or_wait(self, mod_id, queued):
        """The player pressed Look up or Try again: at once when there is room, else next in the queue."""
        self.lookups.refusals, self.research_stopped = 0, False
        if mod_id in self.research_queue:
            self.research_queue.remove(mod_id)
        if self.lookups.room(len(self.research_running), CALLS_MOST) and mod_id not in self.lookups.under_way:
            self.run_research(mod_id, queued)
            return
        self.lookups.asked.add(mod_id)
        self.lookups.put_off.add(mod_id)
        self.back_in_queue(mod_id)

    def back_in_queue(self, mod_id):
        if not self.research_queue:
            self.research_account = self.account_now()
        if mod_id not in self.research_ids:
            self.research_ids += (mod_id,)
        self.research_queue.append(mod_id)
        self.research_failed.discard(mod_id)
        self.show_row_state(mod_id)
        self.show_research_line()

    def retry_research(self, pick):
        """Try again on a pick whose lookup failed: that pick alone."""
        if self.api is None or pick.id in self.research_results or pick.id in self.research_running:
            return False
        if self.allowance.spent("research"):
            self.research_stopped = True
            self.research_failed.discard(pick.id)
            self.show_row_state(pick.id)
            self.show_research_line()
            return False
        self.start_or_wait(pick.id, queued=pick.id in self.research_ids)
        self.show_research_line()
        return True

    def run_research(self, mod_id, queued):
        """One mods/research call for one mod. ``queued``: one of the queue's, dropped when the queue was
        cancelled meanwhile; the player's own Look up lands as long as the conversation is the same."""
        api, map_id = self.api, self.brief_doc.get("mapId")
        generation, conversation = self.research_gen, self.conversation
        account = self.account_now()
        self.lookups.started(mod_id)
        self.research_running[mod_id] = bool(queued)
        self.research_failed.discard(mod_id)
        self.wait(f"research {mod_id}")
        self.show_row_state(mod_id)

        def work():
            try:
                return api.research([mod_id], map_id=map_id), None
            except ModsError as error:
                return None, error
            except Exception as error:   # noqa: BLE001 - the row must come back whatever went wrong
                log.info("mods/research failed: %s", type(error).__name__)
                return None, ModsError("server_error")

        def done(answer):
            research, error = answer
            self.lookups.under_way.discard(mod_id)
            left = error.left if error is not None else research.left
            if left is not None:
                self.allowance.note("research", left)   # today's lookups are the account's, whatever is shown
            limit = error is not None and mods_ai.daily_limit(error)
            paused = error is not None and mods_ai.monthly_limit(error)
            if paused:
                self.allowance.pause(error.resumes_at)
            elif limit:
                self.allowance.refused("research", error, self.clock())
            if self.closed or conversation is not self.conversation or (queued and generation != self.research_gen):
                if not self.closed:   # late: its conversation or its queue is gone, so nothing of it is shown
                    self.pump_research()   # it only made room
                    self.redraw()
                return
            self.research_running.pop(mod_id, None)
            self.waited(f"research {mod_id}")
            if too_fast(error):
                if account == self.account_now() and self.lookups.refused(mod_id, error):
                    self.back_in_queue(mod_id)
                else:   # too often in a row, or signed out: it stops, each row's own Look up sources is back
                    self.research_queue = []
                    self.stop_waiting()
                    self.show_row_state(mod_id)
                self.pump_research()
                self.redraw()
                return
            self.lookups.refusals = 0
            if error is not None:
                log.info("mods/research failed: %s", error.code)
                if queued and (paused or limit):
                    self.research_stopped = True
                elif queued:
                    self.research_failed.add(mod_id)   # said on its row, with Try again
                elif paused:
                    self.toast("AI is paused", self.allowance.paused_line())
                elif limit:
                    self.toast(NO_LOOKUPS, self.allowance.line("research", self.clock()))
                else:
                    self.toast(LOOKUP_FAILED, error_words(error).replace("Mod Doctor", "Source lookup"))
            else:
                self.research_results[mod_id] = research
                row = self.row_of(mod_id)
                if row is not None:
                    row.show_research(research)
            self.show_row_state(mod_id)
            self.pump_research()
            self.redraw()

        read_later(self, f"research {mod_id}", work, done)

    def cancel_research(self, everything=False):
        """Stop the queue: nothing more starts, and a queued lookup that answers later is dropped. With
        ``everything`` (the conversation is cleared or the screen closes) the player's own lookups too."""
        self.research_gen += 1
        gone = [mod_id for mod_id, queued in self.research_running.items() if queued or everything]
        for mod_id in gone:
            del self.research_running[mod_id]
            self.waited(f"research {mod_id}")
        failed, self.research_failed = self.research_failed, set()
        self.research_ids, self.research_queue, self.research_stopped = (), [], False
        waited = self.lookups.clear()
        for mod_id in gone + sorted(failed | waited):
            self.show_row_state(mod_id)
        self.show_research_line()

    def close_research(self):
        """The Builder's screen closes: nothing more is looked up, and nothing that answers late is shown."""
        self.closed = True
        self.resend.clear()
        self.cancel_research(everything=True)
        self.slow_timer.stop()

    def row_of(self, mod_id):
        for row in self.row_widgets:
            if isinstance(row, PickRow) and row.pick.id == mod_id:
                return row
        return None

    def show_row_state(self, mod_id):
        row = self.row_of(mod_id)
        if row is None or mod_id in self.research_results:
            return
        if mod_id in self.research_running:
            row.set_status(STILL_WORKING if self.slow(f"research {mod_id}") else LOOKING_UP)
        elif mod_id in self.research_failed:
            row.set_status(LOOKUP_FAILED, failed=True)
        elif mod_id in self.lookups.put_off:
            row.set_status(WAITS_ITS_TURN)
        else:
            row.set_status("")

    def research_words(self):
        """The line above the picks: how far the lookups are, how they ended, or why they stopped early."""
        ids = self.research_ids
        if not ids:
            return ""
        missing = [mod_id for mod_id in ids if mod_id not in self.research_results]
        if self.research_stopped and missing:
            if self.allowance.paused:
                return f"{len(missing)} not researched. {self.allowance.paused_line()}"
            return f"{NO_LOOKUPS} · {len(missing)} not researched"
        if self.lookups.hold.active:   # sharever.app asked to wait a little
            return f"Researched {len(ids) - len(missing)} of {len(ids)}. The rest follows by itself."
        if self.research_queue or any(mod_id in self.research_running for mod_id in ids):
            return f"Researching {len(ids) - len(self.research_queue)} of {len(ids)}…"
        found = sum(1 for mod_id in ids if mod_id in self.research_results
                    and self.research_results[mod_id].claims and not self.research_results[mod_id].no_sources)
        left = len([mod_id for mod_id in missing if mod_id not in self.research_failed])
        return f"Sources found for {found} of {plural(len(ids), 'mod')}" + (f" · {left} not researched" if left else "")

    def show_research_line(self):
        words = self.research_words()
        self.research_line.setText(words)
        set_shown(self.research_line, bool(words))

    # Waiting -----------------------------------------------------------------------------------------------------
    def wait(self, key):
        """Something slow was asked for: after SLOW_AFTER seconds without its answer, Still working… shows."""
        self.waits[key] = self.clock()
        if not self.slow_timer.isActive():
            self.slow_timer.start()

    def waited(self, key):
        self.waits.pop(key, None)
        if not self.waits:
            self.slow_timer.stop()
        if key == "build":
            self.still_working.hide()

    def slow(self, key):
        return key in self.waits and self.clock() - self.waits[key] >= SLOW_AFTER

    def check_slow(self):
        """Once a second while something is waited for: what has taken SLOW_AFTER seconds says Still working…."""
        set_shown(self.still_working, self.slow("build") and self.work.isVisibleTo(self))
        for mod_id in list(self.research_running):
            if self.slow(f"research {mod_id}"):
                self.show_row_state(mod_id)

    # Leaving the draft ---------------------------------------------------------------------------------------------
    def save(self, then=None):
        """Save as list (its own dialog). ``then`` (the saved list) runs once it is saved: Use in a world."""
        entries = self.to_save() if self.entries() else ()
        if not entries or self.api is None or self.busy:
            return False
        if len(entries) > MAX_MODS:
            self.toast("The pack wasn’t saved", TOO_MANY.format(most=MAX_MODS, over=len(entries) - MAX_MODS))
            return False
        dialog = SaveDialog(self.window(), self.pack.name or "New pack", len(entries))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        name = dialog.name.text().strip()[:80]
        api, state = self.api, self.state()
        self.busy = True
        self.redraw()

        def work():
            # The AI's picks go in only once Steam (mods/lookup, free) confirms each as an ARK mod, under its title
            steam = mods_ai.check_on_steam(api, [entry.id for entry in entries])
            if not steam.checked:
                return None, None, ()
            confirmed = self.to_save(state, steam)
            left_out = pack_keeper.lost(entries, confirmed)
            missing.extend(steam.missing(entry.id for entry in entries))
            if not confirmed:
                return None, None, left_out
            confirmed, needed = with_needs(api, confirmed, steam, [entry.id for entry in entries])
            if any(names for _why, names in self.goes(entries, confirmed)):
                return confirmed, ASK, left_out, needed
            return send(confirmed, left_out, needed)

        missing = []

        def send(mods, left_out, needed):
            try:
                return api.save(name=name, mods=mods), None, left_out, needed
            except ModsError as error:
                return None, error, left_out

        def done(answer):
            if answer[1] is ASK:   # some mods would go: which ones, by name, and nothing is saved before his yes
                mods, _ask, left_out, needed = answer
                if self.may_go("Save", "Save", self.goes(entries, mods)):
                    read_later(self, "save pack", lambda: send(mods, left_out, needed), done)
                    return
                self.busy = False
                self.note_steam([entry.id for entry in entries], missing)
                self.redraw()
                return
            self.busy = False
            saved, error, left_out = answer[:3]
            if missing or saved is not None or error is not None:   # Steam answered
                self.note_steam([entry.id for entry in entries], missing)
            needed = answer[3] if len(answer) > 3 else 0
            if saved is None and error is None:
                self.toast("The pack wasn’t saved", NOT_CHECKED if not left_out else NONE_ON_STEAM)
            elif error is not None:
                log.info("Saving a built pack failed: %s", error.code)
                from .mods_page import error_text
                self.toast("The pack wasn’t saved", error_text(error))
            else:
                self.saved_name, self.saved_list = saved.name, saved
                self.saved_line.setText((SAVED if callable(self.use_fn) else SAVED_PICK).format(name=saved.name))
                self.saved_line.show()
                words = saved.name
                if left_out:
                    who = mods_ai.joined(f"Workshop mod {entry.id}" for entry in left_out)
                    words += f". Left out {who}: Steam doesn’t know " + ("it" if len(left_out) == 1 else "them") \
                        + " as an ARK mod."
                if needed:   # the picks' own needs went in with them, each above the pick that needs it
                    words += f". With {plural(needed, 'mod')} the picks need"
                self.toast("Saved to My lists", words)
                if callable(self.saved_fn):
                    self.saved_fn(saved)
                if callable(then):
                    then(saved)
            self.redraw()

        read_later(self, "save pack", work, done)
        return True

    def use_saved(self):
        """Use in a world: the Mods page's own Use in a world dialog, which links a world to a list. The draft
        is saved as a list first (its own dialog, only Steam-confirmed picks), then the dialog opens."""
        if not callable(self.use_fn):
            return False
        if self.saved_list is not None:
            self.use_fn(self.saved_list)
            return True
        return self.save(then=self.use_fn)

    def create_world(self):
        """Create a world with this: New world, with the Steam-confirmed picks handed to it as an import (its own
        review page decides). Nothing else of the draft goes along."""
        entries = self.to_save() if self.entries() else ()
        if not entries or self.api is None or self.busy or not callable(self.create_fn):
            return False
        if len(entries) > MAX_MODS:
            self.toast("No world was started", TOO_MANY.format(most=MAX_MODS, over=len(entries) - MAX_MODS))
            return False
        api, state = self.api, self.state()
        name = self.pack.name or "New pack"
        self.busy = True
        self.redraw()

        def work():
            steam = mods_ai.check_on_steam(api, [entry.id for entry in entries])
            if not steam.checked:
                return None, (), ()
            confirmed = self.to_save(state, steam)
            return confirmed, pack_keeper.lost(entries, confirmed), steam.missing(entry.id for entry in entries)

        def done(answer):
            self.busy = False
            confirmed, left_out, missing = answer
            if confirmed is not None:
                self.note_steam([entry.id for entry in entries], missing)
            self.redraw()
            if confirmed is None:
                self.toast("No world was started", CREATE_NOT_CHECKED)
            elif not confirmed:
                self.toast("No world was started", NONE_ON_STEAM.replace("nothing was saved", "no world was started"))
            elif self.may_go("Create a world", "Create", self.goes(entries, confirmed)):
                if left_out:
                    who = mods_ai.joined(f"Workshop mod {entry.id}" for entry in left_out)
                    self.toast("Some picks were left out", f"Steam doesn’t know {who} as an ARK mod.")
                self.create_fn(name, confirmed)

        read_later(self, "create from pack", work, done)
        return True

    def forget_saved(self):
        self.saved_list = None
        self.saved_line.hide()

    def check(self):
        entries = self.entries()
        if entries and callable(self.check_fn):
            self.check_fn(DraftSubject(self.pack.name or "The pack", entries, self.brief_doc.get("mapId")))

    def start_over(self):
        if self.busy and "build" not in self.waits:   # a save, or a list being read
            return
        if self.busy:   # the answer on its way belongs to the old conversation: it is dropped when it comes
            self.busy = False
            self.waited("build")
        self.resend.clear()
        self.sent_bubble = None
        self.cancel_research(everything=True)
        self.conversation = Conversation()
        self.pack, self.optional_on, self.messages = None, set(), 0
        self.research_results, self.researched = {}, set()
        self.start_with(())
        self.aside, self.held_off, self.last_change = frozenset(), frozenset(), None
        self.change_line.show_change(None)
        self.order, self.server_order, self.order_moved = (), (), False
        self.requires, self.requires_asked, self.sections = {}, False, {}
        self.gone = set()
        self.pack_unseen, self.page_places = False, {}
        self.show_side("chat")
        self.order_box.set(())
        self.show_failed("")
        self.partial_line.hide()
        self.arrived()
        self.said, self.asking, self.steam_tags = set(), None, {}
        self.show_suggestions(SUGGESTIONS)
        self.pack_note.hide()
        while self.bubbles.count() > 1:
            item = self.bubbles.takeAt(1)
            line = item.layout()
            while line is not None and line.count():
                part = line.takeAt(0)
                if part.widget() is not None:
                    part.widget().hide()
                    part.widget().deleteLater()
        self.scroll.updateGeometry()
        for old in self.row_widgets:
            old.hide()
            old.deleteLater()
        self.row_widgets = []
        self.show_warnings(())
        self.work.hide()
        self.brief.show()
        self.start_row.show()
        self.intro.show()
        self.forget_saved()
        self.redraw()

    # State -----------------------------------------------------------------------------------------------------
    def packs_words(self, now):
        """"2 of 3 packs left today" once sharever.app said; "" before (nothing is guessed)."""
        quota = self.allowance.quota("packs")
        if self.allowance.paused or quota.left is None:
            return ""
        return self.allowance.line("packs", now)

    def redraw(self):
        now = self.clock()
        line = self.allowance.line("build", now)
        paused = self.allowance.paused
        spent = self.allowance.spent("build")
        full = self.conversation.full
        ready = self.api is not None and not self.busy and not spent
        talking = self.work.isVisibleTo(self)
        # Today's uses are said once: beside Start building on the brief, in the head during the chat.
        turn = self.conversation.turns
        self.count.setText((f"Message {turn} of {MAX_TURNS} · " if turn else "") + line if talking else "")
        set_shown(self.count, talking)
        each = "Each message " + line[0].lower() + line[1:] if line.startswith("Uses") else line
        packs = "" if self.api is None else self.packs_words(now)
        self.start_cost.setText(NOT_LIVE if self.api is None else f"{packs} · {each}" if packs else each)
        self.start_button.setEnabled(ready and not self.allowance.spent("packs"))
        self.send_button.setEnabled(ready and not full and bool(self.input.text().strip()))
        self.input.setEnabled(self.api is not None and not full)
        set_shown(self.input_row, not full)
        set_shown(self.full_row, full)
        self.send_cost.setText(self.allowance.paused_line() if paused else "")
        set_shown(self.send_cost, paused and not full)
        set_shown(self.thinking, self.busy and self.work.isVisibleTo(self))
        has_pack = self.pack is not None
        set_shown(self.empty_pack, not has_pack)
        self.show_writing()
        entries = self.entries() if has_pack else ()
        self.pack_line.setText(mods_ai.pack_line(self.pack, self.optional_on) if has_pack else "")
        self.show_tab_words()
        set_shown(self.draft, has_pack)
        idle = bool(entries) and not self.busy and self.api is not None
        self.save_button.setEnabled(idle)
        self.use_button.setEnabled(idle)
        self.create_button.setEnabled(idle)
        set_shown(self.use_button, callable(self.use_fn))
        set_shown(self.create_button, callable(self.create_fn))
        set_shown(self.pack_list, has_pack)
        optional = self.sections.get("Optional")
        if optional is not None and has_pack:
            optional.set(len(self.pack.optional), f"{len(self.optional_on)} of {len(self.pack.optional)} on")
        self.change_line.undo_button.setEnabled(not self.busy)
        for row in self.row_widgets:
            if isinstance(row, PickRow):
                row.remove.setEnabled(not self.busy)
        self.order_box.set(entries)
        set_shown(self.order_box, bool(entries))
        self.check_button.setEnabled(bool(entries) and callable(self.check_fn))


def view_index():
    from .common import NEW_WORLD
    return NEW_WORLD


# The Mods page's hook ----------------------------------------------------------------------------------------------
class EscBack(QObject):
    """Esc on a Doctor or Builder screen (or a field in it that doesn't use Esc itself) goes back one screen."""

    def __init__(self, screen, back):
        super().__init__(screen)
        self.back = back
        screen.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape and not event.modifiers():
            if self.back():
                return True
        return False


class AiScreens:
    """Mod Doctor and the Builder on the Mods page: shown in the page's place, with a way back (the link, the
    mouse's back button). Installed by the page's "Mods part B hook"."""

    def __init__(self, view, actions):
        self.view = view
        self.screen = None
        self.build_button = tool("Build a pack", self.open_builder, "secondary", "Sparkle")
        actions.insertWidget(0, self.build_button)
        listed = view.more_for

        def more_for(scope, item):
            found = tuple(listed(scope, item))
            if item.kind in ("mods", "world") and item.mod_count and not item.gone:   # a gone list can't be read
                found = found[:1] + (("Check", lambda i=item: self.open_doctor(i)),) + found[1:]
            return found
        view.more_for = more_for
        before = getattr(view, "back_one", None)
        view.back_one = lambda: self.close() or bool(callable(before) and before())
        view.model.changed.connect(self.sync)
        self.sync()

    @property
    def api(self):
        model = self.view.model
        return model.api if model.live else None

    def sync(self):
        if shiboken6.isValid(self.build_button):   # the page may be closed while its model still hears of a change
            self.build_button.setEnabled(self.api is not None)

    def toast(self, title, body=""):
        self.view.toast(title, body)

    def lists(self):
        mine = self.view.model.lists.get("mine")
        found = []
        for item in mine.lists if mine is not None else ():
            if item.kind == "mods" and item.mod_count:
                found.append((item.id, f"{item.name} · {plural(item.mod_count, 'mod')}"))
        return found

    def fetch(self, list_id, done):
        api = self.api

        def work():
            try:
                return api.get(list_id)
            except ModsError:
                return None
        read_later(self.view, f"builder list {list_id}", work, done)

    def open_builder(self):
        if self.api is None:
            return None
        if self.view.model.lists.get("mine") is None:
            self.view.model.load("mine")
        use = getattr(self.view, "use_in_world", None)
        panel = BuilderPanel(self.api, self.toast, lists=self.lists(), fetch_list=self.fetch,
                             saved=lambda _list: self.view.model.reload(("mine",)), check=self.open_draft_doctor,
                             use=use if callable(use) else None,
                             create=self.create_world if self.new_world_view() is not None else None,
                             pictures=getattr(self.view, "pictures", None),
                             details=getattr(self.view, "open_mod", None),
                             account=getattr(getattr(getattr(self.view, "ctx", None), "social", None), "account", None))
        return self.show(panel, "Mods")

    def new_world_view(self):
        """The window's New world (create_world.CreateWorldView), or None outside the window (tests, a page alone)."""
        from .common import NEW_WORLD
        ctx = getattr(self.view, "ctx", None)
        views = getattr(getattr(ctx, "window", None), "views", None)
        if not views or len(views) <= NEW_WORLD or not hasattr(views[NEW_WORLD], "review") \
                or not callable(getattr(ctx, "open_view", None)):
            return None
        return views[NEW_WORLD]

    def create_world(self, name, entries):
        """New world with a pack's Steam-confirmed mods handed in as an import: New world's own review page
        shows them and its Use takes them. Nothing else is added to New world."""
        from ..ark_profiles import Profile
        view = self.new_world_view()
        if view is None or not entries:
            return False
        if hasattr(view, "start"):
            view.start()
        self.view.ctx.open_view(view_index())
        view.review(Profile(kind="mods", name=name[:80], source=name[:80],
                            mods=tuple((entry.id, entry.label, entry.enabled) for entry in entries)))
        return True

    def open_draft_doctor(self, subject):
        from .mods_doctor import DoctorPanel
        builder = self.screen.panel if self.screen is not None else None
        panel = DoctorPanel(subject, self.api, self.toast)
        return self.show(panel, "Build a pack", keep=builder)

    def open_mod_doctor(self, item, needs=()):
        """Check with Mod Doctor from a mod's details sheet: that mod and the mods it needs, the free rules
        check first, as for a list."""
        if self.api is None:
            from .mods_doctor import NOT_LIVE
            self.toast("Mod Doctor isn’t ready yet", NOT_LIVE)
            return None
        from .mod_sheet import ModSubject
        from .mods_doctor import DoctorPanel
        return self.show(DoctorPanel(ModSubject(item, needs), self.api, self.toast), "Mods")

    def open_doctor(self, item):
        api = self.api
        if api is None:
            return False

        def work():
            try:
                return api.get(item.id), None
            except ModsError as error:
                return None, error

        def done(answer):
            found, error = answer
            if error is not None:
                self.toast("Couldn’t open the list", error_words(error))
                return
            from .mods_doctor import DoctorPanel, ListSubject
            self.show(DoctorPanel(ListSubject(api, found, saved=lambda _full, _sent: self.view.lists_changed(("mine",))),
                                  api, self.toast), "Mods")

        read_later(self.view, f"doctor list {item.id}", work, done)
        return True

    def show(self, panel, back_words, keep=None):
        from ..pages import page
        outer = self.view.layout()
        home = widget_at(outer, 0)
        screen, layout = page(roomy=True)
        back = tool(back_words, self.close, "link", "Back")
        back.setAccessibleName(f"Back to {back_words}")
        layout.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(panel)
        layout.addStretch()
        screen.panel, screen.under = panel, None
        # Esc goes back like the link (and the mouse's back button). The screen takes focus as it opens and on
        # a click, so Esc reaches it even though its buttons never take focus; a typed field passes Esc on.
        screen.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        screen.esc = EscBack(screen, self.close)
        if self.screen is not None:
            if keep is not None:
                self.screen.hide()
                screen.under = self.screen   # back returns to the Builder with its chat
            else:
                self.drop(self.screen)
        home.hide()
        outer.addWidget(screen)
        self.screen = screen
        self.to_top()
        screen.setFocus(Qt.FocusReason.OtherFocusReason)
        return panel

    def drop(self, screen):
        while screen is not None:
            under = screen.under
            if isinstance(getattr(screen, "panel", None), BuilderPanel):
                screen.panel.close_research()   # the Builder closes: its lookups stop, a late one shows nowhere
            self.view.layout().removeWidget(screen)
            screen.hide()
            screen.deleteLater()
            screen = under

    def close(self):
        """Back one screen: from the Doctor of a draft to the Builder, else to the Mods page. False when the page
        itself is showing."""
        screen = self.screen
        if screen is None:
            return False
        under = screen.under
        screen.under = None
        self.drop(screen)
        if under is not None:
            under.show()
            self.screen = under
            under.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self.screen = None
            widget_at(self.view.layout(), 0).show()
            self.view.redraw()
        self.to_top()
        return True

    def to_top(self):
        parent = self.view.parentWidget()
        while parent is not None and not isinstance(parent, QScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            SmoothScroll.to_top(parent)
