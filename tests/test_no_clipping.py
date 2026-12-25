"""No words cut anywhere in the app (build20, the owner: the account row's "Online" ran into the name after the
sidebar folded and unfolded, and the Invisible hint in the account menu was cut at the top and bottom; "this
kind of bug must not exist anywhere in the app").

Every visible label in the window, the sidebar folded and unfolded again, the account menu in each presence
mode, and the dialogs Connect opens on its own, at a narrow and a wide window:

- its words fit its height: a wrapping label gets heightForWidth(width), a one-line label the font's height
  per line (an eliding OneLine may be short of width, never of height);
- labels side by side in one layout don't overlap.

And every spin box, date box, combo box, line edit and text box wears the app's look (a style sheet rule with a
background and rounded corners), never Windows' own square box with its own arrows.

Scaling: QT_SCALE_FACTOR is read once per process, so each scale (100, 125, 150 and 200 %) runs in its own
small process, all at once, on the screen a PC at that scale usually has. Scaling the application font instead
would not do: the theme sets its sizes in px (components.apply_theme), so a bigger application font changes
almost none of the words on screen.
"""

import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Each scale with the screen it is on (physical pixels): 1080p at 100, 125 and 150 %, 4K at 200 %, and the short
# laptop screen, 1366x768, at 125 and 150 % (1093x614 and 911x512 to lay out in: a tall dialog must scroll).
SCREENS = (("1", 1920, 1080), ("1.25", 1920, 1080), ("1.5", 1920, 1080), ("2", 3840, 2160),
           ("1.25", 1366, 768), ("1.5", 1366, 768))
SIZES = ((820, 620), (1500, 960))   # under the compact breakpoint (icons only) and a wide window
MORE_SIZES = ((1024, 700), (1280, 800))   # a small laptop window and the screenshots' (every page, every tab)
SLACK = 0   # px: none; every scale fits exactly (the status line was 1 px short before build20's fix)
MARK = "NO-CLIPPING-RESULT "


# The check ---------------------------------------------------------------------------------------------------
def _name(widget):
    text = widget.text() if hasattr(widget, "text") else ""
    return f"{type(widget).__name__} {text[:50]!r}"


def _needed_height(label):
    """The height ``label``'s words need at its width, or None when it shows no plain words."""
    text = label.text()
    if not text or not label.pixmap().isNull() or label.textFormat() == 1 or text.lstrip().startswith("<"):
        return None
    if label.wordWrap():
        return label.heightForWidth(label.width())
    inner = label.contentsRect()
    lines = text.count("\n") + 1
    metrics = label.fontMetrics()
    need = metrics.height() + (lines - 1) * metrics.lineSpacing()
    return need + label.height() - inner.height()


def _shown(widget, root, tiny=False):
    """Visible inside ``root`` and not folded away: a closed group's rows sit in a box held shorter than they are
    (its maximum height), on purpose. Scrolled out of sight still counts: it is cut when scrolled to. ``tiny``:
    one squeezed to a sliver or nothing counts too (words with no room at all are cut the most)."""
    if not widget.isVisibleTo(root) or not tiny and (widget.width() <= 2 or widget.height() <= 2):
        return False
    child, parent = widget, widget.parentWidget()
    bottom = widget.height()
    while parent is not None and child is not root:
        if parent.objectName() == "qt_scrollarea_viewport":
            bottom = parent.height()   # anything in a scroll area can be scrolled to: from here, the area itself
        else:
            bottom += child.y()
        if parent.height() <= 2 or (parent.maximumHeight() < 16_777_215 and bottom > parent.height()):
            return False
        child, parent = parent, parent.parentWidget()
    return True


def clipped(root):
    """Every label under ``root`` (and ``root``) whose words are cut or run into a neighbour's."""
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QLabel, QLayout

    from sharever_connect.layouts import widget_at

    found = []
    labels = root.findChildren(QLabel)
    if isinstance(root, QLabel):
        labels.append(root)
    for label in labels:
        if not _shown(label, root):
            continue
        need = _needed_height(label)
        if need is not None and need > label.height() + SLACK:
            found.append(f"cut: {_name(label)} needs {need} px, has {label.height()}")
    for layout in [root.layout(), *root.findChildren(QLayout)]:
        if layout is None:
            continue
        boxes = []
        for index in range(layout.count()):
            widget = widget_at(layout, index)
            if isinstance(widget, QLabel) and _shown(widget, root) and widget.text():
                boxes.append((widget, QRect(widget.mapTo(root, widget.rect().topLeft()), widget.size())))
        for first in range(len(boxes)):
            for second in range(first + 1, len(boxes)):
                overlap = boxes[first][1].intersected(boxes[second][1])
                if overlap.width() > SLACK and overlap.height() > SLACK:
                    found.append(f"overlap: {_name(boxes[first][0])} and {_name(boxes[second][0])} "
                                 f"({overlap.width()}x{overlap.height()} px)")
    found.extend(cut_across(root))
    found.extend(too_wide(root))
    return found


def too_wide(root):
    """A page wider than the scroll area it sits in, when that area never scrolls across (the window holds every
    page so): its right edge is simply cut off (23 Dec: a mod list's screen was 816 px in a 735 px window, and
    "Check list", "Add mods" and each row's "Remove" lost their ends). The areas inside ``root`` and the ones
    holding it."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QScrollArea

    areas = [area for area in root.findChildren(QScrollArea) if area.isVisibleTo(root)]
    holder = root.parentWidget()
    while holder is not None:
        if isinstance(holder, QScrollArea):
            areas.append(holder)
        holder = holder.parentWidget()
    found = []
    for area in areas:
        page = area.widget()
        if page is None or not page.isVisibleTo(area) or area.viewport().width() <= 2:
            continue
        if area.horizontalScrollBarPolicy() != Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
            continue
        room = area.viewport().width()
        if page.width() > room + SLACK:
            found.append(f"too wide: {type(page).__name__} {page.objectName()!r} is {page.width()} px in a "
                         f"{room} px scroll area that never scrolls across (its minimum: "
                         f"{page.minimumSizeHint().width()} px)")
    return found


def _paints_itself(control):
    """A button whose class (Connect's own) draws it, not Qt's style: its own words, not the style's."""
    for kind in type(control).__mro__:
        if kind.__module__.startswith(("PySide6", "shiboken6")) or kind is object:
            return False
        if "paintEvent" in vars(kind):
            return True
    return False


def cut_across(root):
    """Words cut across, not only from below (22 Dec, the finished build's screenshots: "Add to wor", "380 MI",
    "Save a cop", "See what changed" losing the bottom of its "g", "Revision" without its number, "revis…"):

    - a button narrower or lower than its words, icon and padding need;
    - a one-line label narrower than its words (Qt cuts them where the label ends);
    - a OneLine ending in "…" where the design shows the whole words: only a name or a summary (property
      ``elides``) may end in "…", with the whole of it on hover;
    - a label or button its own parent cuts off (a box shorter or narrower than what it holds), short of a
      scroll area, which can be scrolled to it.

    Every kind of button with words (push, tool, check and radio buttons), and every one-line label that is not
    marked as allowed to end in "…" (property ``elides``): narrower than its sizeHint by more than 1 px is cut
    (23 Dec: "First report coming soon" got 147 of its 186 px, "Start from another server" 149 of 178)."""
    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QAbstractButton, QLabel

    from sharever_connect.components import OneLine

    found = []
    controls = root.findChildren(QAbstractButton)
    if isinstance(root, QAbstractButton):
        controls.append(root)
    for control in controls:
        if not control.text() or not _shown(control, root, tiny=True):
            continue
        if _paints_itself(control):
            continue   # it draws itself (the sidebar's rows): its own words, not the style's
        hint = control.sizeHint()
        if callable(getattr(control, "wordWrap", None)) and control.wordWrap():
            # its words wrap (components.WrapLink): as tall as they need at its width; its label is checked below
            hint = QSize(control.minimumSizeHint().width(), control.heightForWidth(control.width()))
        if control.width() + SLACK < hint.width() or control.height() + SLACK < hint.height():
            found.append(f"cut button: {_name(control)} needs {hint.width()}x{hint.height()} px, has "
                         f"{control.width()}x{control.height()}")
    labels = root.findChildren(QLabel)
    if isinstance(root, QLabel):
        labels.append(root)
    for widget in labels:
        if not widget.text() or not _shown(widget, root, tiny=True) or not widget.pixmap().isNull():
            continue
        if isinstance(widget, OneLine):
            if widget.shown_text() != widget.text() and not widget.property("elides"):
                found.append(f"elided: {_name(widget)} shows {widget.shown_text()!r} in {widget.width()} px")
        elif not widget.wordWrap() and widget.textFormat() != 1 and not widget.text().lstrip().startswith("<"):
            need = widget.minimumSizeHint().width()
            if widget.width() + SLACK < need:
                found.append(f"cut across: {_name(widget)} needs {need} px, has {widget.width()}")
            elif not widget.property("elides") and widget.sizeHint().width() > widget.width() + 1:
                found.append(f"cut across: {_name(widget)} needs {widget.sizeHint().width()} px, has "
                             f"{widget.width()}")
    for widget in controls + labels:
        if widget.text() and _shown(widget, root):
            where = _cut_by_parent(widget, root)
            if where:
                found.append(f"cut by its box: {_name(widget)} {where}")
    return found


def _cut_by_parent(widget, root):
    """How a box between ``widget`` and ``root`` cuts it off, or "" when none does. A scroll area's viewport ends
    the walk (scrolled to, it shows the rest), and so does a folding group held shorter on purpose."""
    from PySide6.QtCore import QRect, Qt
    rect, child = QRect(widget.rect()), widget
    while child is not root:
        parent = child.parentWidget()
        if parent is None or parent.isWindow():
            return ""
        rect = rect.translated(child.pos())
        if parent.objectName() == "qt_scrollarea_viewport":
            area = parent.parentWidget()
            across = getattr(area, "horizontalScrollBarPolicy", lambda: None)()
            if across == Qt.ScrollBarPolicy.ScrollBarAlwaysOff and rect.right() >= parent.width() + SLACK > 0 \
                    and rect.left() < parent.width():
                return (f"(past the right edge of a scroll area that never scrolls across: {rect.right() + 1} of "
                        f"{parent.width()} px)")
            return ""
        if parent.maximumHeight() < 16_777_215 and rect.bottom() > parent.height():
            return ""   # a folding box (see _shown)
        inside = rect.intersected(parent.rect())
        if inside != rect and not inside.isEmpty():
            return (f"({type(parent).__name__} {parent.objectName()!r} {parent.width()}x{parent.height()} shows "
                    f"{inside.width()}x{inside.height()} of {rect.width()}x{rect.height()})")
        child = parent
    return ""


def one_scroll(panel):
    """The Builder's pack scrolls with the page, never in a box of its own inside it (22 Dec), and the chat has
    no empty band above its first message."""
    from PySide6.QtWidgets import QScrollArea
    found = []
    pack = getattr(panel, "pack_card", None)
    for area in pack.findChildren(QScrollArea) if pack is not None else ():
        if area.isVisibleTo(panel) and area.verticalScrollBar().maximum() > 0:
            found.append(f"the pack scrolls inside the page ({area.verticalScrollBar().maximum()} px)")
    chat = getattr(panel, "scroll", None)
    holder = chat.widget() if chat is not None else None
    if holder is not None and chat.isVisibleTo(panel):
        layout = holder.layout()
        used = layout.totalHeightForWidth(holder.width()) if layout.hasHeightForWidth() else \
            layout.totalSizeHint().height()
        empty = chat.viewport().height() - used
        if empty > 48:
            found.append(f"the chat has an empty band of {empty} px above its messages")
    return found


# Native controls in the app's look -----------------------------------------------------------------------------
def _rules(sheet):
    """(last compound selector, body) for every rule of a Qt style sheet."""
    import re
    sheet = re.sub(r"/\*.*?\*/", "", sheet, flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", sheet):
        for selector in selectors.split(","):
            parts = selector.strip().split()
            if parts:
                yield parts[-1], body


def _matches(compound, widget, classes):
    """``compound`` (Type#name[prop="value"], no :state or ::part) picks ``widget``."""
    import re
    if ":" in compound:
        return False
    found = re.fullmatch(r"([A-Za-z_*][\w]*)?(#[\w-]+)?((?:\[[^\]]+\])*)", compound)
    if found is None:
        return False
    kind, name, props = found.groups()
    if kind and kind != "*" and kind not in classes:
        return False
    if name and name[1:] != widget.objectName():
        return False
    for key, value in re.findall(r"\[\s*([\w-]+)\s*=\s*\"?([^\"\]]*)\"?\s*\]", props or ""):
        if str(widget.property(key)).lower() != value.lower():
            return False
    return True


def unstyled(widgets, app_sheet):
    """Every spin box, date box, combo box, line edit and text box among ``widgets`` that no style sheet rule
    gives the app's look (a background and rounded corners): Windows' own square box with its own arrows."""
    from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit
    found = []
    for widget in widgets:
        if not isinstance(widget, (QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit)):
            continue
        parent = widget.parentWidget()
        if isinstance(widget, QLineEdit) and isinstance(parent, (QAbstractSpinBox, QComboBox)):
            continue   # the box's own editor: the box is checked
        classes, meta = set(), widget.metaObject()
        while meta is not None:
            classes.add(meta.className())
            meta = meta.superClass()
        classes.add(type(widget).__name__)
        sheets, holder = [app_sheet], widget
        while holder is not None:
            sheets.append(holder.styleSheet())
            holder = holder.parentWidget()
        bodies = [body for sheet in sheets for compound, body in _rules(sheet) if _matches(compound, widget, classes)]
        if not any("border-radius" in body for body in bodies) or not any("background" in body for body in bodies):
            where = parent.objectName() or type(parent).__name__ if parent is not None else "no parent"
            found.append(f"unstyled {type(widget).__name__} {widget.accessibleName()!r} in {where}")
    return found


def unstyled_bars(widgets, app_sheet):
    """Every scroll bar that can show (its area may scroll that way) in the app's thin look: a rule of its own
    orientation with its thickness, and no arrow buttons at its ends (add-line and sub-line 0). 22 Dec: the
    Save copies lines box showed Windows' own bar across, with its arrows."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QAbstractScrollArea, QScrollBar
    found = []
    for bar in widgets:
        if not isinstance(bar, QScrollBar):
            continue
        across = bar.orientation() == Qt.Orientation.Horizontal
        way, thick, end = ("horizontal", "height", "width") if across else ("vertical", "width", "height")
        area = bar.parentWidget()
        while area is not None and not isinstance(area, QAbstractScrollArea):
            area = area.parentWidget()
        if area is not None:
            policy = area.horizontalScrollBarPolicy() if across else area.verticalScrollBarPolicy()
            if policy == Qt.ScrollBarPolicy.ScrollBarAlwaysOff:
                continue   # it never shows
        sheets, holder = [app_sheet], bar
        while holder is not None:
            sheets.append(holder.styleSheet())
            holder = holder.parentWidget()
        rules = [(compound, body) for sheet in sheets for compound, body in _rules(sheet)]
        own = [body for compound, body in rules if compound == f"QScrollBar:{way}"]
        ends = [body for compound, body in rules if compound in (f"QScrollBar::add-line:{way}",
                                                                 f"QScrollBar::sub-line:{way}")]
        if not any(f"{thick}:" in body for body in own) or not any(f"{end}: 0" in body for body in ends):
            where = area.objectName() or type(area).__name__ if area is not None else "no area"
            found.append(f"unstyled {way} scroll bar (Windows' own, with arrows) in {where}")
    return sorted(set(found))


def unstyled_corner(app_sheet):
    """Where a scroll area's two bars meet, the app's style draws the corner (22 Dec, shot 12: a faint unstyled
    square in the Save copies lines box). One rule for every scroll area."""
    bodies = [body for compound, body in _rules(app_sheet) if compound == "QAbstractScrollArea::corner"]
    return [] if any("background" in body for body in bodies) else ["no QAbstractScrollArea::corner rule: the "
                                                                    "corner between two scroll bars is unstyled"]


# One scale, in this process ------------------------------------------------------------------------------------
def walk():
    """Build the window with the test fakes and check every part; a list of problems."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import socket
    from unittest.mock import patch

    # No network: pages that look things up (Steam's mod details) find nothing, as offline.
    def offline(*_args, **_kwargs):
        raise OSError("no network in this test")
    patch.object(socket.socket, "connect", offline).start()
    patch.object(socket, "create_connection", offline).start()

    from PySide6.QtWidgets import QApplication, QDialog, QWidget

    from sharever_connect.components import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    from sharever_connect.social_qt import SocialModel
    from sharever_connect.views.common import NEW_WORLD
    from tests.test_social import FakeClient, session
    from tests.test_ui import IDLE, ScreenTests

    def settle(seconds=0.0):
        from PySide6.QtCore import QEvent
        end = time.perf_counter() + seconds
        app.processEvents()
        while time.perf_counter() < end:
            app.processEvents()
        app.processEvents()
        # Layouts done to the end: a page shown at a new width can take a few passes (Home's vote tiles going two
        # by two), and at 200 % one paint can use up the whole wait above. What never settles is still found.
        for _ in range(8):
            app.sendPostedEvents(None, QEvent.Type.LayoutRequest)

    problems, opened = [], []

    def check(where, root):
        problems.extend(f"{where}: {problem}" for problem in clipped(root))

    model = SocialModel(FakeClient(), session(6))
    screens = ScreenTests("run")
    screens.app = app
    try:
        # Started folded (kept from the last run): the account's words were first measured while hidden.
        import tempfile
        from sharever_connect.local import Paths, Preferences, PreferencesStore
        folder = Path(tempfile.mkdtemp(prefix="no-clipping-"))
        paths = Paths(folder)
        paths.create()
        PreferencesStore(paths.state / "p.json").save(Preferences(sidebar_collapsed=True))
        window = screens.make(IDLE, social=model, folder=folder)
        window.guide.close_guide()

        def settle_fold():
            end = time.perf_counter() + 10
            while time.perf_counter() < end and (window.fold_cover is not None
                                                 or window.sidebar.width() not in (68, 280)):
                app.processEvents()
            settle(0.05)

        window.resize(*SIZES[-1])
        settle_fold()
        for width, height in SIZES:
            at = f"{width}x{height}"
            window.resize(width, height)
            settle(0.05)
            for key, view in enumerate(window.views):
                name = type(view).__name__
                if key == NEW_WORLD:
                    window.views[NEW_WORLD].start()
                try:
                    window.open_view(key)
                except Exception as error:   # a page that needs more than the fakes give: not this test's subject
                    problems.append(f"{name} at {at}: could not open ({error!r})")
                    continue
                window.page_enter.end()
                settle(0.05)
                check(f"{name} at {at}", view)
            check(f"sidebar at {at}", window.sidebar)
            if width >= 940:
                # Unfolded (it started folded), folded, and unfolded again: it stays unfolded for the menu.
                for turn in range(3 if window.preferences.sidebar_collapsed else 2):
                    window.toggle_sidebar()
                    settle_fold()
                    state = ("folded" if window.preferences.sidebar_collapsed else "unfolded") + f" (turn {turn + 1})"
                    check(f"sidebar {state} at {at}", window.sidebar)
                    check(f"top bar {state} at {at}", window.top_bar)
            # An admin's Reported lists row with its badge (fed as the admin model will feed it).
            window.use_reported_count(lambda: 12)
            window.update_reported_lists = lambda: window.reported_action.setVisible(True)   # as for an admin
            for mode in ("online", "invisible", "offline"):
                model.session.presence_mode = mode
                window.update_account()
                check(f"sidebar ({mode}) at {at}", window.sidebar)
                window.show_account_menu()
                window.account_menu.motion.finish()
                settle(0.05)
                check(f"account menu ({mode}) at {at}", window.account_menu)
                problems.extend(f"account menu ({mode}) at {at}: {problem}" for problem in menu_rows(window))
                window.account_menu.close_popup(animate=False)
                settle()

        # The 23 Dec click-through's sizes: every page, each Friends tab and each New world step (Support's
        # "First report coming soon" and step 2's "Start from another server" were cut at 1280x800, Crews' "Join
        # with a code" line at 1024x700, none of them at the two sizes above).
        from sharever_connect.views.common import FRIENDS as FRIENDS_PAGE
        for width, height in MORE_SIZES:
            at = f"{width}x{height}"
            window.resize(width, height)
            settle(0.05)
            for key, view in enumerate(window.views):
                name = type(view).__name__
                if key == NEW_WORLD:
                    view.start()
                try:
                    window.open_view(key)
                except Exception as error:   # noqa: BLE001 - reported, not hidden
                    problems.append(f"{name} at {at}: could not open ({error!r})")
                    continue
                window.page_enter.end()
                settle(0.05)
                check(f"{name} at {at}", view)
                if key == FRIENDS_PAGE:
                    for tab in list(getattr(view, "panels", {})):
                        view.show_tab(tab)
                        settle(0.05)
                        check(f"{name} {tab} tab at {at}", view)
                    view.show_tab("friends")
                elif key == NEW_WORLD:
                    view.maps.set_open(True, animate=False)
                    settle(0.05)
                    check(f"{name} with every map at {at}", view)
                    view.maps.set_open(False, animate=False)
                    check("New world's bar at " + at, window.create_strip)
                    view.show_part("name")
        window.resize(*SIZES[-1])
        settle(0.05)
        walk_friends(app, settle, check, problems)

        def shown(dialog, *_args):
            QWidget.show(dialog)
            getattr(getattr(dialog, "arrival", None), "finish", lambda: None)()
            settle(0.05)
            where = f"dialog {getattr(getattr(dialog, 'heading', None), 'text', dialog.windowTitle)()!r}"
            check(where, dialog)
            problems.extend(f"{where}: {problem}" for problem in fits_screen(dialog))
            opened.append(type(dialog).__name__)
            dialog.reject()
            settle()
            return 0

        def try_open(name, opener):
            try:
                opener()
            except Exception as error:   # noqa: BLE001 - reported, not hidden
                problems.append(f"{name}: could not open ({error!r})")
            settle()

        from tests.test_ui import WORLD_LIST
        from sharever_connect.views.common import FRIENDS, WORLDS
        world = WORLD_LIST[0]
        views = window.views
        window.resize(*SIZES[-1])
        settle(0.05)
        from sharever_connect.world_access import Access
        if not hasattr(screens.hosting, "world_access"):   # the fake host: what the real one answers for a world
            screens.hosting.world_access = lambda _world: Access(max_players=10)
        from sharever_connect.views.mods_import import ImportSource
        from sharever_connect.views.profiles_view import LibraryDialog, PasteDialog
        from sharever_connect.views.world_share import SetupDialog

        def import_pasted():
            source = ImportSource(window)
            source.pick("paste")
            source.exec()

        def pc_profiles():
            import tempfile
            from pathlib import Path
            from sharever_connect.ark_profiles import Library, Profile
            with tempfile.TemporaryDirectory() as folder:
                library = Library(Path(folder))
                library.save(Profile(mods=(("731604991", "Structures Plus", True),)), "world", "Weekend on Ragnarok")
                LibraryDialog(window, library, share=lambda *_words: None).exec()

        from sharever_connect.views.worlds import DeleteWorldDialog
        with patch.object(QDialog, "exec", shown), patch.object(QDialog, "open", shown):
            for name, opener in (
                    ("About", window.show_about), ("Report a problem", window.report_problem),
                    ("Sign out", window.ask_sign_out),
                    ("World details", lambda: views[WORLDS].show_details(world)),
                    ("Delete a world", lambda: DeleteWorldDialog(window, world).exec()),
                    ("Server password and players", lambda: views[WORLDS].edit_access(world)),
                    ("Backups", lambda: views[WORLDS].show_backups(world)),
                    ("Start a crew", views[FRIENDS].start_crew), ("Join a crew", views[FRIENDS].join_crew),
                    ("Add a friend", views[FRIENDS].open_add_friend),
                    ("Paste settings", lambda: PasteDialog(window).exec()),
                    ("Import, pasted settings", import_pasted),
                    ("Share a world's setup", lambda: SetupDialog(window, "Island Crew").exec()),
                    ("Profiles on this PC", pc_profiles)):
                try_open(name, opener)
            from types import SimpleNamespace
            from sharever_connect.views.worlds import AccessDialog
            shown(AccessDialog(window, SimpleNamespace(title="Island Crew", studio=False), Access(max_players=10)))
            mods_view = walk_mods(app, settle, check, try_open, problems)

        # Every native input control in the app wears the app's look, not Windows' own. New world's settings
        # (number boxes) and the Builder (Players, Size) are opened so their controls exist; one fresh box of
        # each kind stands for any added later.
        from PySide6.QtWidgets import (QComboBox, QDateEdit, QDoubleSpinBox, QLineEdit, QPlainTextEdit, QSpinBox,
                                       QTextEdit, QTimeEdit)
        create = window.views[NEW_WORLD]
        window.open_view(NEW_WORLD)
        create.show_part("play")
        create.adjust.set_expanded(True, animate=False)
        for category in ("Taming", "Stats", "Server"):
            create.editor.open_category(category)
            settle(0.05)
        if mods_view is not None:
            try_open("Build a pack", mods_view.ai.open_builder)
        fresh = [kind() for kind in (QSpinBox, QDoubleSpinBox, QDateEdit, QTimeEdit, QComboBox, QLineEdit,
                                     QPlainTextEdit, QTextEdit)]
        from sharever_connect.views.local_lines import lines_box
        fresh.append(lines_box("[/Game/PrimalEarth/CoreBlueprints/TestGameMode.TestGameMode_C] "
                               "ConfigOverrideSupplyCrateItems=(SupplyCrateClassString=\"x\")\n" * 30, 120))
        for box in fresh:
            box.setParent(window.stack)
        import shiboken6
        controls = [widget for widget in app.allWidgets() if shiboken6.isValid(widget)]
        problems.extend(unstyled(controls, app.styleSheet()))
        problems.extend(unstyled_bars(controls, app.styleSheet()))
        problems.extend(unstyled_corner(app.styleSheet()))
        # The Builder's Players and Size are the app's styled selects (theme.Select, a QComboBox) since the pack
        # chat's brief; a number box would do as well.
        named = {widget.accessibleName() for widget in controls if isinstance(widget, (QSpinBox, QComboBox))}
        for wanted in BUILDER_BOXES:
            if wanted not in named:
                problems.append(f"the Builder's {wanted!r} box was not there to check")
        for box in fresh:
            box.deleteLater()
        problems.extend(f"a dialog that should have opened did not: {name}" for name in EXPECTED_DIALOGS
                        if name not in opened)
    finally:
        screens.doCleanups()
        model.close()
    return problems


def walk_friends(app, settle, check, problems):
    """Friends with everything on it, from the Friends tests' fake (tests/test_friends.py): friends playing and
    hosting, requests, a crew with its members, the host setting and the Start a crew and Join with a code cards
    side by side (23 Dec: Join's line was cut to "Paste the invite code a crew's owner…" at 1024x700). Each tab at
    every size checked."""
    from sharever_connect.social_qt import SocialModel
    from sharever_connect.views.common import FRIENDS
    from tests.test_friends import FakeSocialClient, session
    from tests.test_ui import IDLE, ScreenTests

    social = SocialModel(FakeSocialClient(), session())
    screens = ScreenTests("run")
    screens.app = app
    try:
        window = screens.make(IDLE, social=social)
        window.guide.close_guide()
        feed = window.friends_feed
        feed.stop()
        window.open_view(FRIENDS)
        window.page_enter.end()
        for _ in range(4):
            feed.tick()
            settle(0.1)
        view = window.views[FRIENDS]
        if not getattr(view, "crews_panel", None) or "crews" not in view.panels:
            problems.append("Friends: no Crews tab to check")
            return
        for width, height in SIZES + MORE_SIZES:
            at = f"{width}x{height}"
            window.resize(width, height)
            settle(0.05)
            for tab in list(view.panels):
                view.show_tab(tab)
                settle(0.05)
                check(f"Friends with a crew, {tab} tab at {at}", view)
    except Exception as error:   # noqa: BLE001 - reported, not hidden
        import traceback
        problems.append(f"Friends with a crew: could not walk ({error!r})\n{traceback.format_exc()}")
    finally:
        screens.doCleanups()
        social.close()


def menu_rows(window):
    """Board M21: each of the three choices shows its own line under it; the badge shows the count."""
    from sharever_connect import presence
    from sharever_connect.popover import MenuRow
    rows = {row.action.text(): row for row in window.account_menu.findChildren(MenuRow) if row.isVisibleTo(window.account_menu)}
    found = []
    for mode, words in presence.WORDS.items():
        row = rows.get(words)
        if row is None or not row.detail.isVisibleTo(row) or row.detail.text() != presence.DETAILS[mode]:
            found.append(f"{words} has no line of its own under it")
    reported = rows.get("Reported lists")
    if reported is None or not reported.badge.isVisibleTo(reported) or reported.badge.text() != "12":
        found.append("Reported lists shows no badge with its count")
    return found


EMPTY_BAND = 40   # px a dialog may be taller than what it shows


def fits_screen(dialog):
    """A dialog is never taller than 90 % of its screen, never much taller than what it shows (22 Dec: the Share
    dialog had ~100 px of nothing above and below its title), and its buttons are whole and inside it."""
    from PySide6.QtWidgets import QApplication, QPushButton
    found = []
    screen = (dialog.screen() or QApplication.primaryScreen()).availableGeometry()
    if dialog.height() > int(screen.height() * 0.9) + 1:
        found.append(f"taller than the screen allows ({dialog.height()} px of {screen.height()})")
    scroller = getattr(dialog, "scroller", None)
    layout = dialog.layout()
    if scroller is None and layout is not None and layout.hasHeightForWidth():
        need = layout.totalHeightForWidth(dialog.width())
        if 0 < need < dialog.height() - EMPTY_BAND:
            found.append(f"{dialog.height() - need} px of empty space: {dialog.height()} px tall for {need} px of "
                         f"content")
    for control in dialog.findChildren(QPushButton):
        if not control.isVisibleTo(dialog) or (scroller is not None and scroller.isAncestorOf(control)):
            continue
        box = control.geometry().translated(control.parentWidget().mapTo(dialog, control.pos()) - control.pos())
        if not dialog.rect().contains(box):
            found.append(f"button {control.text() or control.accessibleName()!r} is cut ({box.getRect()} in "
                         f"{dialog.width()}x{dialog.height()})")
    return found


KEEP = []   # the Mods page's window, alive until the process ends
BUILDER_BOXES = ("Players", "At most how many mods")
EXPECTED_DIALOGS = ("NewListDialog", "NameDialog", "ShareDialog", "CodeDialog", "UseInWorld", "PublishDialog", "AccessDialog")


def walk_mods(app, settle, check, try_open, problems):
    """The Mods page on its own with the fake mods server (tests/fake_mods_server.py): each tab, a list's
    screen, the Builder, the Doctor, Community, and its main dialogs. The page, or None when it can't be built."""
    from types import SimpleNamespace
    from unittest import mock

    from PySide6.QtWidgets import QWidget

    from sharever_connect.mods_api import ModEntry, ModsApi
    from tests.test_mods_builder import BuilderFakeServer as FakeModsServer   # a fuller Builder answer

    def now(owner, key, work, done):
        done(work())

    try:
        from sharever_connect.views import mods_page
        for name in ("mods_page", "mods_community", "mods_admin", "mods_builder", "mods_doctor", "mods_list",
                     "mods_dialogs", "mod_sheet", "workshop_results"):
            module = __import__(f"sharever_connect.views.{name}", fromlist=["x"])
            if hasattr(module, "read_later"):
                mock.patch.object(module, "read_later", now).start()
        pictures = mock.MagicMock()
        pictures.cached.return_value = None
        mock.patch("sharever_connect.mod_pictures.shared", return_value=pictures).start()
        server = FakeModsServer(user="me", name="Mazsolka", friends={"bence"})
        server.names.update(bence="Bence", lilla="Lilla")
        world = "0b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f10"
        server.worlds[world] = {}
        api = ModsApi(server.post)
        s_plus, primal = ModEntry("731604991", "Structures Plus (S+)"), ModEntry("839162288", "Primal Fear")
        for owner, name in (("bence", "Primal Fear, the full set with every add-on"), ("lilla", "Cozy builders")):
            server.user = owner
            made = api.save(name=name, mods=[primal, s_plus], tags=["creatures", "building"])
            api.publish(made.id)
        server.user = "me"
        mine = api.save(name="Primal Sunday with the friends from the Friday server", mods=[primal, s_plus])
        features = SimpleNamespace(live=True, admin=False, has=lambda name: name == "modlists")

        def world_call(path, body, callback, _words=""):
            if path == "worlds/get":
                callback({"worldId": body["worldId"], "revision": 1, "mods": []}, None, None)
            else:
                callback({"revision": 2}, None, None)
            return True

        ctx = SimpleNamespace(social=SimpleNamespace(features=features, client=SimpleNamespace(mods_post=server.post)),
                              toast=lambda *a, **k: None)
        model = mods_page.ModsModel(ctx, worlds=lambda: [(world, "Primal Sunday")], world_call=world_call)
        view = mods_page.ModsView(ctx, model)
    except Exception as error:   # noqa: BLE001 - another part's change: reported, not hidden
        problems.append(f"Mods page: could not build ({error!r})")
        return None
    host = QWidget()
    host.setObjectName("modsHost")
    KEEP.append(host)
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QScrollArea, QVBoxLayout
    # In a scroll area as the window holds each page (window.py): it scrolls down, never across, so a page wider
    # than the window is cut at its right edge
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    from sharever_connect.components import stable_gutter
    stable_gutter(scroll)
    scroll.setWidget(view)
    outer = QVBoxLayout(host)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.addWidget(scroll)
    host.show()
    for width, height in SIZES:
        at = f"{width}x{height}"
        host.resize(width - (68 if width < 940 else 280), height - 60)   # the room the window gives the page
        settle(0.05)
        for tab in ("browse", "mine", "following", "community"):
            try_open(f"Mods {tab} tab", lambda t=tab: view.show_tab(t))
            settle(0.05)
            check(f"Mods {tab} tab at {at}", view)
    view.show_tab("mine")
    item = next(iter(getattr(model.lists.get("mine"), "lists", ()) or ()), None)
    if item is None:
        problems.append("Mods: My lists showed no list")
        return view
    try_open("Mods: a list's screen", lambda: view.open_list(item))
    check("Mods: a list's screen", view)
    try_open("Mods: back", view.close_list)
    try_open("Mods: Builder", view.ai.open_builder)
    check("Mods: Builder start", view)
    try_open("Mods: back from the Builder", view.ai.close)
    try_open("Mods: Doctor", lambda: view.ai.open_doctor(item))
    check("Mods: Doctor", view)
    try_open("Mods: back from the Doctor", view.ai.close)
    full = api.get(mine.id)
    try_open("Mods: New list", view.start_list)
    try_open("Mods: Rename", lambda: view.rename(item))
    try_open("Mods: Share", lambda: view.share(item))
    try_open("Mods: Enter a code", view.open_code)
    try_open("Mods: Use in a world", lambda: view.use_in_world(full))
    community = getattr(view, "community", None)
    if community is None:
        problems.append("Mods: no Community panel")
    else:
        try_open("Mods: Publish", community.open_publish)
    try:
        walk_mods_full(view, model, server, api, host, settle, check, try_open, problems)
    except Exception as error:   # noqa: BLE001 - reported, not hidden
        import traceback
        problems.append(f"Mods with everything on them: could not walk ({error!r})\n{traceback.format_exc()}")
    return view


class NoPage:
    """The keyless Workshop page in the server's place: never asked here (no network)."""

    def search(self, text):
        from sharever_connect import workshop_search as ws
        raise ws.SearchUnavailable("not in this test")

    def lookup(self, ids):
        return {}

    def items(self, ids):
        return {}


def walk_mods_full(view, model, server, api, host, settle, check, try_open, problems):
    """The Mods screens with everything on them, as the finished build's screenshots showed them (22 Dec: "380 MB"
    cut to "380 MI", "Save a cop", a history row's "Revision" without its number): Browse's cards with an Installed
    pill and a word search, a mod's details sheet with every field (narrow and wide), My lists with a list that
    is shared, followed and used in a world, that list's screen and History, Community with other people's
    cards, and the Builder with a pack. Each at the narrow and the wide window."""
    from sharever_connect import workshop_search as ws
    from sharever_connect.mods_api import ModEntry
    from sharever_connect.views import mod_sheet, mods_list

    eternal, primal, s_plus = (ModEntry("893735676", "ARK Eternal"), ModEntry("839162288", "Primal Fear"),
                               ModEntry("731604991", "Structures Plus (S+)"))
    spyglass, storage = ModEntry("1404697612", "Awesome Spyglass!"), ModEntry("1609138312", "Dino Storage v2")
    trio = "4c7d1e2f-3a4b-4c5d-8e6f-7a8b9c0d1e2f"
    server.worlds[trio] = {}
    named = dict(model.worlds())
    named[trio] = "Ragnarok Trio"
    model._worlds = lambda: list(named.items())
    rag = api.save(name="Ragnarok Primal Fear", mods=[eternal, primal, s_plus], visibility="link")
    api.save(name="Ragnarok Primal Fear", mods=[eternal, primal, s_plus, spyglass], list_id=rag.id,
             expected_revision=1)
    api.save(name="Ragnarok Primal Fear", mods=[eternal, primal, s_plus, spyglass, storage], list_id=rag.id,
             expected_revision=2, description="Harder dinos and easy building for three friends on Ragnarok.")
    # This PC: two of the five ready, with Steam's sizes (the info strip's "On this PC")
    from types import SimpleNamespace
    from sharever_connect.client_mods import MISSING, ModInfo
    from tests.test_mods_lists_boards import FakeEngine
    sizes = {eternal.id: 310, primal.id: 2970, s_plus.id: 48, spyglass.id: 12, storage.id: 30}
    view.ctx.client_mods = SimpleNamespace(
        details={mod_id: ModInfo(mod_id, "", size * 1024 ** 2, "v1", 1766275200) for mod_id, size in sizes.items()},
        fetch=lambda ids: {}, engine=FakeEngine({spyglass.id: MISSING, storage.id: MISSING, s_plus.id: MISSING}),
        names={}, sync=SimpleNamespace(hosts={}))
    for follower in ("bence", "lilla", "tamas", "nora"):
        server.follows[(follower, rag.id)] = 3
    server.sizes[rag.id] = int(3.3 * 1024 ** 3)
    model.remember_link(trio, rag.id, revision=2, sync="follow")
    model.reload(("mine",))
    settle(0.05)

    # Browse: the server's Workshop, one mod on this PC
    search = view.search
    search._workshop = ws.ServerWorkshop(server.route, NoPage())
    search.installed = lambda mod_id: mod_id == s_plus.id
    full = ws.WorkshopItem("1681125667", "Primal Fear Extinction Expansion", "Pikkon38", 250_000, 380 * 1024 ** 2,
                           int(time.time() - 10 * 86400), "", tags=("Creatures", "Mod"), votes_up=900,
                           votes_down=100, vote_score=0.9, favorites=12_000,
                           summary="Adds the Primal Fear tiers to the creatures of Extinction.",
                           description="Adds the Primal Fear tiers to the creatures of Extinction. " * 4,
                           requires=(primal.id,))

    class Lookup:
        def items(self, ids):
            return {full.id: full} if full.id in ids else {}

    widths = []
    for width, height in (SIZES[0], (1280, 800), SIZES[-1]):   # and the 1280x800 of the screenshots
        at = f"{width}x{height}"
        host.resize(width - (68 if width < 940 else 280), height - 60)
        settle(0.05)
        for tab in ("browse", "mine", "following", "community"):
            view.show_tab(tab)
            settle(0.1)
            code = view.ai.build_button   # the page's right edge: the same on every tab (22 Dec: Community's was 35 px out)
            widths.append((at, tab, code.mapTo(view, code.rect().topRight()).x()))
        view.show_tab("browse")
        search.field.setText("")
        search.restart()
        settle(0.2)
        check(f"Mods: Browse's cards at {at}", view)
        search.field.setText("dino")
        search.start()
        settle(0.2)
        check(f"Mods: a word search at {at}", view)
        if search.order.currentIndex() != -1:
            problems.append(f"Mods: a word search at {at}: an order still looks chosen")
        search.field.setText("")
        settle(0.05)
        # A mod's details, every field, on the sheet's narrowest and widest
        for room in (368, 1000):
            actions = view.sheet_actions()
            actions.workshop = Lookup()
            actions.installed = lambda mod_id: True
            sheet = mod_sheet.ModSheet.show_over(view, full, actions)
            settle(0.4)
            sheet.setGeometry(0, 0, room, height - 60)   # the page it covers that wide
            sheet.move_panel(1.0)
            settle(0.05)
            check(f"Mods: a mod's details sheet {sheet.panel.width()} px wide at {at}", sheet.panel)
            sheet.close_sheet()
            settle(0.4)
        host.resize(width - (68 if width < 940 else 280), height - 60)
        settle(0.05)
        view.show_tab("mine")
        settle(0.05)
        check(f"Mods: My lists with a shared list in a world at {at}", view)
        view.show_tab("community")
        settle(0.1)
        check(f"Mods: Community with other people's cards at {at}", view)
        item = next(entry for entry in model.lists["mine"].lists if entry.id == rag.id)
        view.show_tab("mine")
        view.open_list(item)
        settle(0.1)
        check(f"Mods: a list's screen with its info strip at {at}", view)
        screen = view.screen
        try_open(f"Mods: History at {at}", lambda: screen.tool_buttons["History"].click())
        try_open(f"Mods: Share at {at}", lambda: screen.tool_buttons["Share"].click())
        view.close_list()
        settle(0.05)
        panel = view.ai.open_builder()
        if panel is None:
            problems.append("Mods: the Builder did not open")
            continue
        panel.brief.wants.setText("Much harder dinos, easy building")
        panel.start_button.click()
        settle(0.1)
        check(f"Mods: the Builder with a pack at {at}", view)
        problems.extend(f"Mods: the Builder with a pack at {at}: {problem}" for problem in one_scroll(panel))
        view.ai.close()
        settle(0.05)
    for at in {at for at, _tab, _width in widths}:
        shown = {tab: width for where, tab, width in widths if where == at}
        if len(set(shown.values())) > 1:
            problems.append(f"Mods at {at}: the tabs are not one width (Enter a code's right edge: {shown})")
    from sharever_connect.views.mods_art import GAP, PictureCard
    # Narrowing the window with Browse open (build22 shot x15: two columns stayed at 1024 and cut the cards)
    from PySide6.QtWidgets import QScrollArea
    page_scroll = host.findChild(QScrollArea)
    view.show_tab("browse")
    search.field.setText("")
    search.restart()
    for width, height in ((1280, 800), (1024, 700), (900, 700)):
        host.resize(width - (68 if width < 940 else 280), height - 60)
        settle(0.1)
        at = f"{width}x{height}, narrowed"
        columns = search.column_count()
        # The new cards (0.5.6): a square picture, its name, two lines of facts and
        # Details under it, every card of a row equally high; as many columns as fit
        from PySide6.QtCore import QPoint
        fit = max(1, (page_scroll.viewport().width() + GAP) // (PictureCard.WIDTH + GAP))
        if not 1 <= columns <= fit:
            problems.append(f"Mods: Browse at {at} has {columns} columns where {fit} fit")
        if width >= 1280 and columns < 2:
            problems.append(f"Mods: Browse at {at} has one column")
        if not search.cards:
            problems.append(f"Mods: Browse at {at} shows no cards")
        heights = {}
        for card in search.cards[:8]:
            def at_(widget, card=card):
                return widget.mapTo(card, QPoint(0, 0))
            name = card.item.title
            heights.setdefault(card.y(), set()).add(card.height())
            if card.width() < PictureCard.WIDTH and columns > 1:
                problems.append(f"Mods: Browse at {at}: {name}'s card is {card.width()} px wide")
            rows = [card.picture, card.title, card.by, card.more]
            tops = [at_(row).y() for row in rows if row.isVisibleTo(card)]
            if tops != sorted(set(tops)):
                problems.append(f"Mods: Browse at {at}: {name}'s picture, name, facts and Details are not top to bottom")
            if abs(card.picture.width() - card.picture.height()) > 2:
                problems.append(f"Mods: Browse at {at}: {name}'s picture is not a square")
            if at_(card.more).y() + card.more.height() > card.height():
                problems.append(f"Mods: Browse at {at}: {name}'s Details is cut at the bottom")
        if any(len(high) > 1 for high in heights.values()):
            problems.append(f"Mods: Browse at {at}: the cards of a row are not one height ({heights})")
        if page_scroll is not None and view.width() > page_scroll.viewport().width():
            problems.append(f"Mods: Browse at {at}: the page is {view.width()} px in a "
                            f"{page_scroll.viewport().width()} px window")
        check(f"Mods: Browse at {at}", view)
    # A list's screen in the narrower windows (23 Dec: its seven tools in one row made the page 816 px wide in a
    # 735 px window at 1024x700, cutting "Check list", "Add mods" and each row's "Remove")
    view.show_tab("mine")
    item = next(entry for entry in model.lists["mine"].lists if entry.id == rag.id)
    view.open_list(item)
    for width, height in ((1280, 800), (1024, 700), (900, 700)):
        host.resize(width - (68 if width < 940 else 280), height - 60)
        settle(0.1)
        check(f"Mods: a list's screen at {width}x{height}", view)
    view.close_list()
    host.resize(SIZES[-1][0] - 280, SIZES[-1][1] - 60)
    settle(0.05)


# The test: every scale at once ------------------------------------------------------------------------------------
class NoClippingTests(unittest.TestCase):
    def test_no_words_are_cut_at_any_scale(self):
        from tempfile import TemporaryDirectory
        folder = Path(self.enterContext(TemporaryDirectory()))
        runs = {}
        for scale, width, height in SCREENS:
            name = f"{float(scale):.0%} on {width}x{height}"
            # The screen of a real PC at that scale (Qt's offscreen screen is 800x600 otherwise: at 200 % a
            # dialog, never taller than 90 % of the screen, had 270 px). The path is relative: a drive's ":"
            # would end the platform's argument.
            config = f"screen-{scale}-{width}.json"
            (folder / config).write_text(json.dumps({"screens": [
                {"name": "Screen", "x": 0, "y": 0, "width": width, "height": height,
                 "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}), encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={config}",
                   "QT_SCALE_FACTOR": scale, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
            errors = folder / f"err-{scale}-{width}.txt"
            err = errors.open("w", encoding="utf-8")
            self.addCleanup(err.close)
            runs[name] = (subprocess.Popen([sys.executable, "-m", "tests.test_no_clipping", "--walk"], cwd=folder,
                                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                                           text=True, encoding="utf-8", errors="replace"), err, errors)
        failures = []
        for name, (run, err, errors) in runs.items():
            out, _ = run.communicate(timeout=240)
            line = next((row for row in out.splitlines() if row.startswith(MARK)), None)
            if line is None:
                err.close()
                failures.append(f"{name}: no result (exit {run.returncode})\n"
                                f"{errors.read_text(encoding='utf-8')[-2000:]}")
                continue
            failures.extend(f"{name}: {problem}" for problem in json.loads(line[len(MARK):]))
        self.assertEqual(failures, [], "\n".join(failures))


if __name__ == "__main__":
    if "--walk" in sys.argv:
        found = walk()
        print(MARK + json.dumps(found), flush=True)
        os._exit(0)   # the temporary folders' log files are still open: no cleanup noise
    unittest.main()
