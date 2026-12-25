"""Home's roadmap card (build13 plan, redrawn 20, 21 and 22 Dec): Games, Features and Community tabs. Read from
roadmap_data. 21 Dec, the owner: "more visuals, less text". Every item is an icon and a few words (the website's
whole title is its tooltip), grouped under a status pill: Available, Building, Planned.

22 Dec, the owner: the votes shown, not written. The four candidate games are tiles in one row (two by two in a
narrow card): a big icon, the name and one thumbs-up button with the count, filled crimson with a check once
voted. Each tile fills from the bottom with its share of the votes, and the leader wears a small "Top" badge.
The card folds like every other foldable card (FoldCard), and this PC remembers it folded."""

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QBoxLayout, QGridLayout, QHBoxLayout, QLabel, QSizePolicy,
                               QStackedWidget, QVBoxLayout, QWidget)

from ..components import (COLORS, TILE_MAX, FoldCard, IconTile, OneLine, Pill, divider, icon_pixmap, label,
                          link_line, plain_tip)
from ..plain_buttons import QPushButton
from ..roadmap_data import PARTS, STATUSES, load, load_footers, load_headings
from ..theme import TabStrip, Tween, font, mix
from ..painting import ends_painters

TITLES = {"games": "Games", "features": "Features", "community": "Community"}
TONES = {"available": "success", "done": "success", "next": "warning", "planned": "neutral", "candidate": "neutral"}
GROUPS = ("next", "planned", "available")     # a tab's groups, what is coming first ("done" goes with available)
EMPTY = "Nothing here yet."
TITLE = "What's coming"
# Votes (21 Dec, roadmap/list and roadmap/vote): the server's game ids and the tiles they belong to.
VOTE_IDS = {"minecraft_java": "Minecraft", "valheim": "Valheim", "palworld": "Palworld", "terraria": "Terraria"}
VOTE_BUSY = "Lots of votes just now. Try again in a few minutes."
VOTE_FAILED = "Your vote didn't go through. Try again."
VOTE_SAVED = "Vote saved ✓"
VOTE_REMOVED = "Vote removed"
TOP = "Top"
NOTE_MS = 2600          # how long "Vote saved ✓" stays
TWO_COLUMNS_FROM = 440  # the card's width from which a group's items sit two a line
FOUR_TILES_FROM = 468   # the card's width from which the four vote tiles sit in one row (else two by two)
TILE_MIN = 100          # a vote tile's narrowest
GLOW_MS = 1400          # the vote tiles' glow when Games' "Vote for the next game" brings you here
# Features → Planned ends with an open door (22 Dec, the owner's words).
MORE_TO_COME = "…and a lot more to come, as you and I build it together"
SHARE_IDEA = "Share an idea"
DISCORD = "uborka.a"


def voters_line(count):
    return f"{count} player{'s' if count != 1 else ''} voted"


def votes_line(count):
    return f"{count} vote{'s' if count != 1 else ''}"


class VoteButton(QPushButton):
    """One vote, drawn: a thumbs-up and the count. Not voted, an outline; voted, filled crimson with a check,
    popping once as it turns on. ``text()`` is the count ("" while the server holds it back). Any votable thing
    can use it; only the candidate games do today."""

    HEIGHT = 28
    INSET = 4          # room around the pill for the pop
    PAD = 11
    GLYPH = 14
    CHECK = 9

    def __init__(self, action=None):
        super().__init__()
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setProperty("vote", True)
        self.setProperty("voted", False)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setFont(font("button", self.font()))
        bold = QFont(self.font())
        bold.setWeight(QFont.Weight.DemiBold)
        self.setFont(bold)
        self.count = None
        self.hover = Tween(self, 0.0, "press")
        self.fill = Tween(self, 0.0, "press")    # 0 an outline, 1 filled crimson
        self.pop = Tween(self, 1.0, "press")     # 0 → 1 once as a vote turns on: a short scale bump
        for tween in (self.hover, self.fill, self.pop):
            tween.changed.connect(lambda _value: self.update())
        if action is not None:
            self.clicked.connect(action)

    @property
    def voted(self):
        return bool(self.property("voted"))

    def set_state(self, voted, count, animate=True):
        animate = animate and self.isVisible()
        turned_on = voted and not self.voted
        self.setChecked(voted)
        self.setProperty("voted", voted)
        self.count = count
        words = "" if count is None else str(count)
        if self.text() != words:
            self.setText(words)
            self.updateGeometry()
        self.fill.to(1.0 if voted else 0.0, animate=animate)
        if turned_on and animate:
            self.pop.stop()
            self.pop.value = self.pop.target = 0.0
            self.pop.to(1.0)
        elif not animate:
            self.pop.stop()
            self.pop.value = self.pop.target = 1.0
        self.update()

    def scale(self):
        return 1.0 + 0.1 * math.sin(math.pi * max(0.0, min(1.0, self.pop.value)))

    def sizeHint(self):
        words = QFontMetricsF(self.font()).horizontalAdvance(self.text()) if self.text() else 0
        width = 2 * (self.INSET + self.PAD) + self.GLYPH + (6 + words if words else 0) + 6 + self.CHECK
        return QSize(math.ceil(max(width, 64)), self.HEIGHT)

    def minimumSizeHint(self):
        return self.sizeHint()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.hover.to(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.hover.to(0.0)

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill, hover = self.fill.value, self.hover.value
        pill = QRectF(self.rect()).adjusted(self.INSET, 2, -self.INSET, -2)
        scale = self.scale()
        centre = pill.center()
        painter.translate(centre)
        painter.scale(scale, scale)
        painter.translate(-centre)
        radius = pill.height() / 2
        outline = QColor(255, 255, 255, round(10 * hover))
        crimson = QColor(COLORS["accentAction"]).lighter(100 + round(12 * hover))
        painter.setBrush(mix(outline, crimson, fill))
        edge = mix(QColor(255, 255, 255, round(40 + 40 * hover)), QColor(255, 255, 255, 0), fill)
        painter.setPen(QPen(edge, 1.2) if edge.alpha() else Qt.PenStyle.NoPen)
        painter.drawRoundedRect(pill.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
        # The content, centred: thumbs-up, count, then the check while voted.
        words = self.text()
        metrics = QFontMetricsF(self.font())
        word_width = metrics.horizontalAdvance(words) if words else 0.0
        content = self.GLYPH + (6 + word_width if words else 0) + (6 + self.CHECK) * fill   # the check slides in
        x = centre.x() - content / 2
        tone = mix(QColor(COLORS["secondary"]), QColor("#FFFFFF"), fill)
        thumb_off = icon_pixmap("thumbsup", COLORS["secondary"], self.GLYPH)
        thumb_on = icon_pixmap("thumbsup", "#FFFFFF", self.GLYPH)
        top = centre.y() - self.GLYPH / 2
        painter.setOpacity(1.0 - fill)
        painter.drawPixmap(QPointF(x, top), thumb_off)
        painter.setOpacity(fill)
        painter.drawPixmap(QPointF(x, top), thumb_on)
        painter.setOpacity(1.0)
        x += self.GLYPH
        if words:
            x += 6
            painter.setPen(mix(QColor(COLORS["text"]), QColor("#FFFFFF"), fill))
            painter.setFont(self.font())
            painter.drawText(QRectF(x, pill.top(), word_width + 2, pill.height()),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), words)
            x += word_width
        if fill > 0.01:
            x += 6
            path = QPainterPath()
            size = self.CHECK
            y = centre.y()
            path.moveTo(x, y)
            path.lineTo(x + size * 0.36, y + size * 0.36)
            path.lineTo(x + size, y - size * 0.42)
            pen = QPen(tone, 1.8)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setOpacity(min(1.0, fill))
            painter.drawPath(path)
        painter.end()


class TopBadge(QLabel):
    """The leading game's small "Top" badge: the word on a soft crimson chip, in the tile's corner."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFont(font("tag", self.font()))
        metrics = QFontMetricsF(self.font())
        self.setFixedSize(math.ceil(2 * 7 + metrics.horizontalAdvance(TOP)), 20)
        self.setAccessibleName("Most votes")
        self.hide()

    def text(self):
        return TOP

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        soft = QColor(COLORS["accent"])
        soft.setAlphaF(0.2)
        painter.setBrush(soft)
        rect = QRectF(self.rect())
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.setPen(QColor(COLORS["accentHighlight"]))
        painter.setFont(self.font())
        painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), TOP)
        painter.end()


class VoteTile(QWidget):
    """A candidate game: a big icon on a soft square, its name and, once votes are open, a VoteButton. Its
    background fills from the bottom with the game's share of all votes."""

    RADIUS = 12

    def __init__(self, item):
        super().__init__()
        self.item = item
        self.item_title = item.title
        self.vote = None
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.setMinimumWidth(TILE_MIN)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.share = Tween(self, 0.0, "bar")
        self.share.changed.connect(lambda _value: self.update())
        self.glow = Tween(self, 0.0, GLOW_MS)
        self.glow.changed.connect(lambda _value: self.update())
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 7)
        column.setSpacing(4)
        self.icon = IconTile(item.icon or "game", TILE_MAX)
        column.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignLeft)
        self.title_label = OneLine(item.title, "row-title")
        self.title_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        column.addWidget(self.title_label)
        self.slot = QHBoxLayout()
        self.slot.setContentsMargins(-VoteButton.INSET, 0, 0, 0)   # the pill lines up with the name
        self.slot.setSpacing(0)
        self.slot.addStretch(1)
        column.addLayout(self.slot)
        self.top_badge = TopBadge(self)
        self.setToolTip(plain_tip(item.line))
        self.setAccessibleName(f"{item.title}: {STATUSES[item.status]}")

    def add_vote(self, action):
        self.vote = VoteButton(action)
        self.slot.insertWidget(0, self.vote, 0, Qt.AlignmentFlag.AlignLeft)
        return self.vote

    def set_share(self, share, animate=True):
        self.share.to(max(0.0, min(1.0, float(share))), animate=animate and self.isVisible())

    def set_top(self, on):
        self.top_badge.setVisible(bool(on))
        self.place_badge()

    def place_badge(self):
        self.top_badge.move(self.width() - self.top_badge.width() - 6, 8)

    def light(self):
        """A short glow around the tile (Games → Vote for the next game), fading by itself."""
        self.glow.stop()
        self.glow.value = self.glow.target = 1.0
        self.update()
        self.glow.to(0.0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_badge()

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        shape = QPainterPath()
        shape.addRoundedRect(rect, self.RADIUS, self.RADIUS)
        painter.fillPath(shape, QColor(255, 255, 255, 8))
        share = self.share.value
        if share > 0.001:
            painter.save()
            painter.setClipPath(shape)
            height = rect.height() * share
            fill = QColor(COLORS["accent"])
            fill.setAlphaF(0.13)
            painter.fillRect(QRectF(rect.left(), rect.bottom() - height, rect.width(), height), fill)
            line = QColor(COLORS["accent"])
            line.setAlphaF(0.32)
            top, name, left = rect.bottom() - height, self.title_label.geometry(), rect.left()
            if name.top() <= top <= name.bottom():   # the level's edge never runs through the game's name
                left = name.left() + self.title_label.fontMetrics().horizontalAdvance(self.title_label.text()) + 6
            painter.fillRect(QRectF(left, top, max(0.0, rect.right() - left), 1.5), line)
            painter.restore()
        glow = self.glow.value
        edge = mix(QColor(255, 255, 255, 22), QColor(COLORS["accentHighlight"]), glow)
        painter.setPen(QPen(edge, 1 + 1.5 * glow))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(shape)
        painter.end()


class VotersChip(QWidget):
    """How many players have voted: a people icon and the number, on a soft chip."""

    def __init__(self):
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(9, 3, 10, 3)
        row.setSpacing(5)
        glyph = QLabel()
        glyph.setPixmap(icon_pixmap("users", COLORS["secondary"], 14))
        row.addWidget(glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        self.number = label("", "muted")
        row.addWidget(self.number, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_count(self, count):
        self.number.setText(str(count))
        self.setToolTip(voters_line(count))
        self.setAccessibleName(voters_line(count))

    @ends_painters
    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, 14))
        rect = QRectF(self.rect())
        painter.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        painter.end()


class TabPage(QWidget):
    """One tab's page. A stack's height-for-width is its tallest page's, so a page that isn't on show (its
    height Ignored, see show_part) asks for none: the Features page's wrapping last line made the Games tab
    as tall as Features."""

    def heightForWidth(self, width):   # noqa: N802
        if self.sizePolicy().verticalPolicy() == QSizePolicy.Policy.Ignored:
            return 0
        return super().heightForWidth(width)


class ItemTile(QWidget):
    """One item: its icon and a few words, the website's whole title as its tooltip. ``big``: on a soft ground of its
    own, for what is still to come."""

    def __init__(self, item, big=False):
        super().__init__()
        self.item, self.big = item, big
        row = QHBoxLayout(self)
        row.setContentsMargins(*((10, 9, 10, 9) if big else (0, 2, 0, 2)))
        row.setSpacing(10)
        self.icon = IconTile(item.icon or "spark", 34 if big else 26)
        row.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self.words = OneLine(item.label, "row-title")
        row.addWidget(self.words, 1, Qt.AlignmentFlag.AlignVCenter)
        tip = item.title if item.label != item.title else ""
        if item.line:
            tip = f"{tip}\n{item.line}" if tip else item.line
        self.setToolTip(plain_tip(tip))
        self.setAccessibleName(f"{item.title}: {STATUSES[item.status]}")

    @ends_painters
    def paintEvent(self, event):   # noqa: N802
        super().paintEvent(event)
        if self.big:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QPen(QColor(255, 255, 255, 22), 1))
            painter.setBrush(QColor(255, 255, 255, 8))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)


class RoadmapCard(QWidget):
    """``ui``: this PC's preferences, where the fold is remembered (roadmap_folded); None keeps it open."""

    def __init__(self, data=None, footers=None, headings=None, ui=None):
        super().__init__()
        self.ui = ui
        self.data = data if data is not None else load()
        self.footers = footers if footers is not None else (load_footers() if data is None else {})
        self.headings = headings if headings is not None else (load_headings() if data is None else {})
        self.grids = []          # (QGridLayout, [widgets], two-a-line columns) laid out with the card's width
        self.votes = {}
        self.tiles = {}
        self.footer_labels = {}
        self.candidate_layout = None
        self.vote_box = None
        self.more_line = None
        self.note_timer = QTimer(self)
        self.note_timer.setSingleShot(True)
        self.note_timer.timeout.connect(lambda: self.vote_note.hide())

        content = QWidget()
        content.setProperty("subrow", True)
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 8, 0, 0)
        body.setSpacing(8)
        self.top = top = QBoxLayout(QBoxLayout.Direction.LeftToRight)   # narrow: the vote line under the tabs
        top.setSpacing(10)
        self.tabs = TabStrip()
        for part in PARTS:
            tab = self.tabs.add(part, TITLES[part], lambda p=part: self.show_part(p))
            tab.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        top.addWidget(self.tabs, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.vote_info = QWidget()     # the Games tab's: a short note after a vote, and how many have voted
        info = QHBoxLayout(self.vote_info)
        info.setContentsMargins(0, 0, 0, 0)
        info.setSpacing(10)
        info.addStretch(1)
        self.vote_note = label("", "caption")
        self.vote_note.hide()
        info.addWidget(self.vote_note, 0, Qt.AlignmentFlag.AlignVCenter)
        self.voters = VotersChip()
        self.voters.hide()
        info.addWidget(self.voters, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addWidget(self.vote_info, 1)
        body.addLayout(top)

        self.pages = QStackedWidget()
        self.parts = {}
        for part in PARTS:
            page = TabPage()
            rows = QVBoxLayout(page)
            rows.setContentsMargins(0, 0, 0, 0)
            rows.setSpacing(12 if part == "games" else 6)
            items = self.data.get(part, ())
            if not items:
                rows.addWidget(label(EMPTY, "small"))
            candidates = [item for item in items if item.status == "candidate"]
            others = [item for item in items if item.status != "candidate"]
            blocks = []
            if candidates:
                blocks.append(self.candidate_grid(candidates))
            if part == "games":   # a game or two around the votes: a row each, its pill on the right
                working = [self.row(item) for item in others if item.status in ("available", "done")]
                blocks = working + blocks + [self.row(item) for item in others
                                             if item.status not in ("available", "done")]
                others = []
            for status in GROUPS:
                group = [item for item in others
                         if item.status == status or (status == "available" and item.status == "done")]
                if group:
                    blocks.append(self.group(status, group, more=part == "features" and status == "planned"))
            for index, block in enumerate(blocks):
                if index and part != "games":
                    rows.addWidget(divider())
                rows.addWidget(block)
            if self.footers.get(part):
                foot = label(self.footers[part], "caption", wrap=True)
                rows.addWidget(foot)
                self.footer_labels[part] = foot
            rows.addStretch(1)
            self.pages.addWidget(page)
            self.parts[part] = page
        body.addWidget(self.pages)

        self.fold = FoldCard("rocket", TITLE, rows=(content,), expanded=not self.remembered_folded(),
                             body_margins=(20, 0, 20, 14))
        self.title = self.fold.title
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.fold)
        outer.addStretch(0)
        self.fold.toggled.connect(self.folded_changed)
        self.fold.motion.opened.connect(lambda: self.fill_row(True))
        self.fill_row(self.fold.expanded)
        self.show_part("games", animate=False)

    # The fold ---------------------------------------------------------------------------------------
    @property
    def expanded(self):
        return self.fold.expanded

    def remembered_folded(self):
        return bool(getattr(self.ui, "roadmap_folded", False)) if self.ui is not None else False

    def set_expanded(self, expanded, animate=True):
        self.fold.set_expanded(expanded, animate)

    def folded_changed(self, expanded):
        if not expanded:
            self.fill_row(False)   # shut: as tall as its header, the row's room left empty under it
        if self.ui is not None and bool(getattr(self.ui, "roadmap_folded", False)) == expanded:
            self.ui.set(roadmap_folded=not expanded)

    def fill_row(self, on):
        """Open, the card fills its row beside Get ready to play (both end on one line); shut, its header alone."""
        outer = self.layout()
        outer.setStretch(0, 1 if on else 0)
        outer.setStretch(1, 0 if on else 1)

    # Building blocks ------------------------------------------------------------------------------
    def group(self, status, items, more=False):
        """One stage: its pill, then its items as icon tiles, two a line where there is room."""
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(0, 4, 0, 2)
        column.setSpacing(4)
        head = QHBoxLayout()
        head.addWidget(Pill(STATUSES[status], TONES[status]))
        head.addStretch(1)
        column.addLayout(head)
        grid = QGridLayout()
        big = status != "available"
        grid.setHorizontalSpacing(8 if big else 16)
        grid.setVerticalSpacing(8 if big else 0)
        tiles = [ItemTile(item, big) for item in items]
        self.grids.append((grid, tiles, 2))
        self.place(grid, tiles, 2)
        column.addLayout(grid)
        if more:
            column.addWidget(self.more_to_come())
        box.status, box.tiles = status, tiles
        return box

    def more_to_come(self):
        """Planned's last line: a sparkle, "…and a lot more to come", and a way to share an idea."""
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 4, 0, 2)
        row.setSpacing(10)
        line.glyph = QLabel()
        line.glyph.setFixedSize(26, 26)
        line.glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        line.glyph.setPixmap(icon_pixmap("spark", COLORS["accentHighlight"], 14))
        row.addWidget(line.glyph, 0, Qt.AlignmentFlag.AlignVCenter)
        line.words = label(MORE_TO_COME, "muted", wrap=True)
        row.addWidget(line.words, 1, Qt.AlignmentFlag.AlignVCenter)
        line.idea = link_line(SHARE_IDEA, self.share_idea, "Share an idea for Sharever")
        line.idea.setWordWrap(False)
        row.addWidget(line.idea, 0, Qt.AlignmentFlag.AlignVCenter)
        self.more_line = line
        return line

    def share_idea(self):
        """The window's Report a problem when there is one; else my Discord name, copied."""
        window = self.window()
        report = getattr(window, "report_problem", None)
        if callable(report):
            report()
            return
        QGuiApplication.clipboard().setText(DISCORD)
        idea = self.more_line.idea
        idea.setText(f"Copied: {DISCORD}")
        QTimer.singleShot(2400, idea, lambda: idea.setText(SHARE_IDEA))

    @staticmethod
    def row(item):
        """A game on its own line: its icon, a few words and its status pill."""
        line = ItemTile(item)
        line.layout().addWidget(Pill(STATUSES[item.status], TONES[item.status]), 0, Qt.AlignmentFlag.AlignVCenter)
        return line

    @staticmethod
    def place(grid, widgets, columns, most=2):
        for widget in widgets:
            grid.removeWidget(widget)
        for index, widget in enumerate(widgets):
            grid.addWidget(widget, index // columns, index % columns)
        for column in range(most):
            grid.setColumnStretch(column, 1 if column < columns else 0)

    def candidate_grid(self, candidates):
        """The games that could come next: a tile each, four in a row (two by two when narrow)."""
        box = QWidget()
        rows = QVBoxLayout(box)
        rows.setContentsMargins(0, 2, 0, 2)
        rows.setSpacing(0)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(8)
        self.candidate_order = [item.title for item in candidates]
        for item in candidates:
            self.tiles[item.title] = VoteTile(item)
        self.candidate_layout = grid
        widgets = [self.tiles[title] for title in self.candidate_order]
        self.grids.append((grid, widgets, 4))
        self.place(grid, widgets, self.tile_columns(), 4)
        rows.addLayout(grid)
        self.vote_box = box
        return box

    def tile_columns(self, width=None):
        width = self.width() if width is None else width
        count = len(getattr(self, "candidate_order", ()) or ()) or 4
        return min(count, 4) if width >= FOUR_TILES_FROM else min(count, 2)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        info = self.vote_info.sizeHint().width() if self.vote_info.isVisibleTo(self) else 0
        need = self.tabs.sizeHint().width() + self.top.spacing() + info + 2 * 20 + 4
        direction = (QBoxLayout.Direction.LeftToRight if self.width() >= need
                     else QBoxLayout.Direction.TopToBottom)
        if self.top.direction() != direction:
            self.top.setDirection(direction)
        columns = (2 if self.width() >= TWO_COLUMNS_FROM else 1, self.tile_columns())
        if getattr(self, "columns", None) != columns:
            self.columns = columns
            for grid, widgets, most in self.grids:
                self.place(grid, widgets, columns[1] if most == 4 else columns[0], most)

    # Votes ---------------------------------------------------------------------------------------
    def votes_live(self, social):
        """sharever.app's roadmap/list answered (its own probe): read the votes and show a toggle on each game."""
        self.social = social
        if not callable(getattr(social, "background", None)):
            return
        social.background(lambda: social.client.route("roadmap/list", {}), self._votes_read)

    def _votes_read(self, doc, error):
        if error is not None:
            if getattr(error, "status", None) == 404:
                self.votes_closed()
            return
        self.show_votes(doc)

    def show_votes(self, doc):
        """Each game's button and count from a roadmap/list (or roadmap/vote) reply. A count the server holds
        back (null) shows the thumbs-up alone, no number."""
        items = doc.get("items") if isinstance(doc, dict) else None
        if not isinstance(items, list):
            return
        self.votes = {}
        for raw in items:
            if not isinstance(raw, dict) or raw.get("id") not in VOTE_IDS:
                continue
            votes = raw.get("votes")
            self.votes[raw["id"]] = {"name": str(raw.get("name") or VOTE_IDS[raw["id"]])[:60],
                                     "votes": votes if type(votes) is int and votes >= 0 else None,
                                     "mine": raw.get("myVote") is True}
        voters = doc.get("voters")
        self.voter_count = voters if type(voters) is int and voters >= 0 else None
        self.paint_votes()
        foot = self.footer_labels.get("games")
        if foot is not None and self.votes:
            foot.hide()   # the votes are here: no "open here soon"

    def leader(self):
        """The game with strictly the most votes (more than none), or None on a tie or with no counts."""
        counted = sorted(((state["votes"] or 0, vote_id) for vote_id, state in self.votes.items()), reverse=True)
        if not counted or counted[0][0] <= 0 or (len(counted) > 1 and counted[1][0] == counted[0][0]):
            return None
        return counted[0][1]

    def paint_votes(self, animate=True):
        total = sum(state["votes"] or 0 for state in self.votes.values())
        leader = self.leader()
        for vote_id, state in self.votes.items():
            tile = self.tiles.get(VOTE_IDS[vote_id])
            if tile is not None:
                self.paint_vote(tile, vote_id, state, total, animate)
                tile.set_top(vote_id == leader)
        count = getattr(self, "voter_count", None)
        if count is not None:
            self.voters.set_count(count)
        self.voters.setVisible(count is not None)
        self.order_by_votes()

    def order_by_votes(self):
        """Most votes first; the file's order between equals (and while there are no counts)."""
        if not getattr(self, "candidate_order", None):
            return
        counts = {VOTE_IDS[vote_id]: state["votes"] for vote_id, state in self.votes.items()}
        order = sorted(self.candidate_order, key=lambda title: (-(counts.get(title) or 0),
                                                                self.candidate_order.index(title)))
        widgets = [self.tiles[title] for title in order]
        for index, (grid, old, most) in enumerate(self.grids):
            if grid is self.candidate_layout:
                if old != widgets:
                    self.grids[index] = (grid, widgets, most)
                    self.place(grid, widgets, self.tile_columns(), most)
                break

    def paint_vote(self, tile, vote_id, state, total=None, animate=True):
        tile.title_label.setText(state["name"])
        if tile.vote is None:
            tile.add_vote(lambda checked=False, v=vote_id: self.toggle_vote(v))
        tile.vote.set_state(state["mine"], state["votes"], animate)
        name, count = state["name"], state["votes"]
        said = f", {votes_line(count)}" if count is not None else ""
        tile.vote.setAccessibleName(f"{'Remove my vote for' if state['mine'] else 'Vote for'} {name}{said}")
        tile.vote.setToolTip("Remove my vote" if state["mine"] else "One vote per game, change it any time")
        tile.vote.show()
        if total is None:
            total = sum(s["votes"] or 0 for s in self.votes.values())
        tile.set_share((count or 0) / total if total else 0.0, animate)

    def say(self, words):
        self.vote_note.setText(words)
        self.vote_note.show()
        self.note_timer.start(NOTE_MS)

    def toggle_vote(self, vote_id):
        """Right away on screen, then sharever.app's answer replaces it; an error puts it back as it was."""
        state = self.votes.get(vote_id)
        social = getattr(self, "social", None)
        if state is None or social is None:
            return
        before = dict(state)
        on = not state["mine"]
        state["mine"] = on
        if state["votes"] is not None:
            state["votes"] = max(0, state["votes"] + (1 if on else -1))
        self.paint_votes()
        self.say(VOTE_SAVED if on else VOTE_REMOVED)

        def done(doc, error):
            if error is None:
                import logging
                logging.getLogger("sharever_connect.roadmap").info("roadmap/vote ok (%s)", "on" if on else "off")
                return self.show_votes(doc)
            self.votes[vote_id] = before
            self.paint_votes()
            if getattr(error, "status", None) == 404:
                return self.votes_closed()
            self.say(VOTE_BUSY if getattr(error, "code", "") == "rate_limited" else VOTE_FAILED)

        social.background(lambda: social.client.route("roadmap/vote", {"itemId": vote_id, "on": on}), done)

    def votes_closed(self):
        """The route went away (404): back to the line that votes open here soon."""
        for tile in self.tiles.values():
            if tile.vote is not None:
                tile.vote.hide()
            tile.set_share(0.0, animate=False)
            tile.set_top(False)
            tile.title_label.setText(tile.item_title)
        self.votes = {}
        self.voter_count = None
        self.voters.hide()
        self.order_by_votes()
        foot = self.footer_labels.get("games")
        if foot is not None:
            foot.setText(self.footers.get("games", ""))
            foot.show()

    # Showing ---------------------------------------------------------------------------------------
    def show_part(self, part, animate=True):
        """The card is as tall as the tab it shows (a stack is as tall as its tallest page: the Features tiles
        then pushed Home past the window on the Games tab)."""
        self.current = part
        self.tabs.select(part, animate)
        self.vote_info.setVisible(part == "games")
        for name, page in self.parts.items():
            policy = QSizePolicy.Policy.Preferred if name == part else QSizePolicy.Policy.Ignored
            page.setSizePolicy(QSizePolicy.Policy.Preferred, policy)
        self.pages.setCurrentWidget(self.parts[part])
        self.pages.updateGeometry()

    def open_votes(self):
        """Games' "Vote for the next game": open the card on its Games tab (unfolding it, a remembered fold
        too). Returns the vote tiles' box to scroll to, or None."""
        self.set_expanded(True, animate=False)
        self.show_part("games", animate=False)
        return self.vote_box

    def light_votes(self):
        """A short glow on each vote tile, fading by itself (never on hover alone)."""
        for tile in self.tiles.values():
            tile.light()
