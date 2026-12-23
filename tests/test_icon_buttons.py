"""Every small icon button wears its hover in the middle (23 Dec, the owner: a toast's close "x" sat at the right
edge of its hover, and the hover looked cut).

A small icon button is a button that shows an icon or a glyph and no words: a toast's and a dialog's close, a
"more" button, a row's arrows, the top bar's bell and menu, the folded sidebar's items, the title bar's three,
the password field's eye. For each one found on any screen (the window's pages, the menus, the dialogs, the
Mods screens, the toasts), from pictures of the button itself:

- the icon's box is found by drawing the button with and without its icon; the hover's shape by drawing it
  hovered and at rest, both without the icon;
- the icon's middle is within 1 px (of the scale) of the hover shape's middle, at rest and hovered;
- the hover shape sits evenly in the button (it isn't drawn from another box, or cut on one side), and no box
  around the button cuts the button itself;
- the button is the same size at rest, hovered and pressed.

Scaling: QT_SCALE_FACTOR is read once per process, so each scale (100, 150 and 200 %) runs in its own small
process, all at once, as tests/test_no_clipping.py does; the screens are that test's walk.
"""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCREENS = (("1", 1920, 1080), ("1.5", 1920, 1080), ("2", 3840, 2160))
MARK = "ICON-BUTTONS-RESULT "
SMALL = 72          # px: nothing larger on either side is a "small" button
TOLERANCE = 1.0     # px, times the scale
# Kinds that must be found, so the walk can't pass by seeing nothing: (what, how it is recognised)
EXPECTED = ("toast close", "dialog close", "top bar bell", "top bar menu", "title bar close", "more menu",
            "folded sidebar item", "password eye", "setup guide close", "picture remove", "setting reset")


# The check ---------------------------------------------------------------------------------------------------
def is_icon_button(control):
    """A small button showing an icon or a glyph and no words."""
    from PySide6.QtWidgets import QCheckBox, QRadioButton

    from sharever_connect.components import NavButton
    from sharever_connect.theme import SoftButton
    if isinstance(control, (QCheckBox, QRadioButton)) or control.metaObject().className() == "QLineEditIconButton":
        return False
    if control.width() > SMALL or control.height() > SMALL or control.width() < 4 or control.height() < 4:
        return False
    text = control.text().strip()
    if isinstance(control, NavButton):
        return control.compact and control.fold >= 1.0 and not control.isChecked()
    if isinstance(control, SoftButton):
        return bool(control.icon_name) and not text
    if any(child.isWidgetType() and type(child).__name__ not in ("Tint", "Spinner") and not child.isHidden()
           for child in control.children()):
        return False   # widgets laid out inside it: a row or a card, not an icon
    if not control.icon().isNull():
        return not text
    return 0 < len(text) <= 2 and not text.isalnum()


def describe(control):
    """Words for one button, and what tells two of the same kind apart from two different ones."""
    holders, parent = [], control.parentWidget()
    while parent is not None and len(holders) < 3:
        holders.append(parent.objectName() or type(parent).__name__)
        parent = parent.parentWidget()
    name = control.accessibleName() or control.toolTip() or getattr(control, "icon_name", None) or control.text()
    return (f"{type(control).__name__} {name!r} {control.width()}x{control.height()} in "
            f"{' < '.join(holders)}")


def picture(control):
    """The button alone, in device pixels, as (width, height, bytes of ARGB)."""
    from PySide6.QtGui import QImage
    image = control.grab().toImage().convertToFormat(QImage.Format.Format_ARGB32)
    return image.width(), image.height(), image.bytesPerLine(), bytes(image.constBits())


def changed_box(first, second, least):
    """The box (left, top, right, bottom; device pixels, inclusive) of what differs between two pictures by
    more than ``least`` (the four channels' differences added), or None."""
    width, height, line, a = first
    b = second[3]
    if (width, height) != second[:2]:
        return (0, 0, width - 1, height - 1)
    left = top = None
    right = bottom = -1
    for y in range(height):
        start = y * line
        row_a, row_b = a[start:start + width * 4], b[start:start + width * 4]
        if row_a == row_b:
            continue
        for x in range(width):
            at = x * 4
            if row_a[at:at + 4] != row_b[at:at + 4] and sum(
                    abs(row_a[at + k] - row_b[at + k]) for k in range(4)) > least:
                if left is None or x < left:
                    left = x
                if x > right:
                    right = x
                if top is None:
                    top = y
                bottom = y
    return None if left is None else (left, top, right, bottom)


def middle(box):
    return (box[0] + box[2] + 1) / 2, (box[1] + box[3] + 1) / 2


class Stripped:
    """The button without its icon or glyph for a moment (its size is not touched: nothing is laid out)."""

    def __init__(self, control):
        self.control = control

    def __enter__(self):
        from PySide6.QtGui import QIcon
        control = self.control
        self.custom = hasattr(control, "icon_name")
        if self.custom:
            self.kept = control.icon_name
            control.icon_name = None
        else:
            self.kept = (control.icon(), control.text())
            blocked = control.blockSignals(True)
            control.setIcon(QIcon())
            control.setText("")
            control.blockSignals(blocked)

    def __exit__(self, *_exc):
        control = self.control
        if self.custom:
            control.icon_name = self.kept
        else:
            blocked = control.blockSignals(True)
            control.setIcon(self.kept[0])
            control.setText(self.kept[1])
            control.blockSignals(blocked)
        control.update()


def set_hovered(control, on):
    """The button as under the pointer (or not), every fade landed."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QEnterEvent
    from PySide6.QtWidgets import QApplication

    from sharever_connect import pop
    control.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, on)
    if on:
        centre = QPointF(control.rect().center())
        QApplication.sendEvent(control, QEnterEvent(centre, centre, QPointF(control.mapToGlobal(centre.toPoint()))))
    else:
        QApplication.sendEvent(control, QEvent(QEvent.Type.Leave))
    control.setAttribute(Qt.WidgetAttribute.WA_UnderMouse, on)
    fade = getattr(control, "hover", None)
    if hasattr(fade, "to"):
        fade.to(1.0 if on else 0.0, animate=False)
        fade.value = fade.target = 1.0 if on else 0.0
    tint = pop.tint_of(control, create=False)
    if tint is not None:
        if tint.animation is not None:
            tint.animation.stop()
        tint.setGeometry(control.rect())
        tint.set_value(1.0 if on and control.isEnabled() else 0.0)
    control.update()


def set_pressed(control, on):
    control.setDown(on)
    press = getattr(control, "press", None)
    if hasattr(press, "to"):
        press.to(1.0 if on else 0.0, animate=False)
        press.value = press.target = 1.0 if on else 0.0
    control.update()


def check_button(control, root):
    """What is wrong with one icon button, as a list of words."""
    from tests.test_no_clipping import _cut_by_parent
    found = []
    ratio = control.devicePixelRatioF()
    allowed = TOLERANCE * ratio
    sizes = {"at rest": (control.size(), control.sizeHint())}
    rest = picture(control)
    with Stripped(control):
        bare = picture(control)
    set_hovered(control, True)
    try:
        sizes["hovered"] = (control.size(), control.sizeHint())
        hovered = picture(control)
        with Stripped(control):
            bare_hovered = picture(control)
        set_pressed(control, True)
        sizes["pressed"] = (control.size(), control.sizeHint())
        pressed = picture(control)
        with Stripped(control):
            bare_pressed = picture(control)
        set_pressed(control, False)
    finally:
        set_pressed(control, False)
        set_hovered(control, False)
    for state, (size, hint) in sizes.items():
        if (size, hint) != sizes["at rest"]:
            found.append(f"its size changes when {state}: {size.width()}x{size.height()} (hint {hint.width()}x"
                         f"{hint.height()}), at rest {sizes['at rest'][0].width()}x{sizes['at rest'][0].height()}")
    if not (rest[:2] == hovered[:2] == pressed[:2]):
        found.append(f"its picture changes size: {rest[:2]} at rest, {hovered[:2]} hovered, {pressed[:2]} pressed")
        return found
    whole = (0, 0, rest[0] - 1, rest[1] - 1)
    icon = changed_box(rest, bare, 24)
    if icon is None:
        return found + ["no icon found in its picture"]
    # The hover's shape: what the hover adds with no icon in the way; a button with none (the title bar's
    # minimise at rest has no fill and its hover fills it whole) wears the button's own box.
    shape = changed_box(bare_hovered, bare, 2) or whole
    for state, with_icon, without in (("at rest", rest, bare), ("hovered", hovered, bare_hovered),
                                      ("pressed", pressed, bare_pressed)):
        box = changed_box(with_icon, without, 24)
        if box is None:
            found.append(f"no icon drawn when {state}")
            continue
        (ix, iy), (sx, sy) = middle(box), middle(shape)
        if abs(ix - sx) > allowed or abs(iy - sy) > allowed:
            found.append(f"the icon is off the middle of its hover when {state}: {(ix - sx) / ratio:+.1f} px "
                         f"across, {(iy - sy) / ratio:+.1f} px down (icon {box}, hover {shape}, device px)")
    left, top = shape[0], shape[1]
    right, bottom = whole[2] - shape[2], whole[3] - shape[3]
    if abs(left - right) > allowed or abs(top - bottom) > allowed:
        found.append(f"the hover's shape is not even in the button: {left} px left, {right} right, {top} top, "
                     f"{bottom} bottom (device px)")
    cut = _cut_by_parent(control, root)
    if cut:
        found.append(f"cut by its box {cut}")
    return found


class Sweep:
    """Checks each kind of icon button once: the same class, name, size and place on a later screen is not
    drawn again."""

    def __init__(self):
        self.seen = {}

    def check(self, root):
        from PySide6.QtWidgets import QAbstractButton

        from tests.test_no_clipping import _shown
        found = []
        controls = root.findChildren(QAbstractButton)
        if isinstance(root, QAbstractButton):
            controls.append(root)
        for control in controls:
            if not _shown(control, root) or not control.isEnabled() or not is_icon_button(control):
                continue
            key = describe(control)
            if key in self.seen:
                continue
            problems = check_button(control, root)
            self.seen[key] = problems
            found.extend(f"icon button {key}: {problem}" for problem in problems)
        return found


def kinds_seen(seen):
    """Which of EXPECTED the walk met."""
    met = set()
    for key in seen:
        if "toast" in key and "Dismiss notification" in key:
            met.add("toast close")
        if "QPushButton 'Close'" in key and ("sheet" in key or "Dialog" in key):
            met.add("dialog close")
        if "IconButton 'Notifications" in key:
            met.add("top bar bell")
        if "IconButton 'Menu'" in key:
            met.add("top bar menu")
        if "CaptionButton 'Close'" in key:
            met.add("title bar close")
        if "'More" in key or "More'" in key:
            met.add("more menu")
        if key.startswith("NavButton"):
            met.add("folded sidebar item")
        if "password" in key.lower():
            met.add("password eye")
        if "'Close setup guide'" in key:
            met.add("setup guide close")
        if "'Remove this picture'" in key:
            met.add("picture remove")
        if "resetSetting" in key or "'Reset " in key:
            met.add("setting reset")
    return met


def first_line_middle(title, box):
    """How far down ``box`` the middle of ``title``'s first line of words is."""
    from PySide6.QtCore import QPoint
    from PySide6.QtGui import QFontMetricsF
    line = QFontMetricsF(title.font()).height()
    words = title.heightForWidth(title.width()) if title.wordWrap() else line
    spare = max(0.0, title.height() - words) / 2   # a label taller than its words holds them in its middle
    return title.mapTo(box, QPoint(0, 0)).y() + spare + line / 2


def close_placement(box, close, tile, title, top_too=True):
    """A toast's or a dialog's close (23 Dec, the owner: the toast's x floated between the title and the line
    under it, close to the right edge): as far from the right edge as the icon tile from the left, level with
    the title's first line, and (``top_too``) as far from the top as the tile."""
    from PySide6.QtCore import QPoint
    found = []
    at, tile_at = close.mapTo(box, QPoint(0, 0)), tile.mapTo(box, QPoint(0, 0))
    right, left = box.width() - at.x() - close.width(), tile_at.x()
    if abs(right - left) > TOLERANCE:
        found.append(f"the close is {right} px from the right edge, the icon tile {left} px from the left")
    if top_too and abs(at.y() - tile_at.y()) > TOLERANCE:
        found.append(f"the close is {at.y()} px from the top, the icon tile {tile_at.y()} px")
    middle_of_close, line = at.y() + close.height() / 2, first_line_middle(title, box)
    if abs(middle_of_close - line) > TOLERANCE:
        found.append(f"the close's middle is at {middle_of_close} px, the title line's at {line} px")
    return found


# One scale, in this process ------------------------------------------------------------------------------------
def extras(app, sweep, problems):
    """What the screens' walk doesn't put on screen: toasts, a dialog with its close, the title bar's buttons,
    the password field's eye, the guide and the welcome's close."""
    from PySide6.QtWidgets import QVBoxLayout, QWidget

    from sharever_connect import components
    from sharever_connect.title_bar import CaptionButtons

    def settle():
        from PySide6.QtCore import QEvent
        for _ in range(4):
            app.processEvents()
            app.sendPostedEvents(None, QEvent.Type.LayoutRequest)

    def check(where, root):
        problems.extend(f"{where}: {problem}" for problem in sweep.check(root))

    host = QWidget()
    host.setObjectName("toastArea")
    host.resize(900, 700)
    host.show()
    toasts = components.ToastHost(host)
    toasts.MAX = 9
    toasts.show("World saved")
    toasts.show("A friend wants to play", "Bence asked to join Ragnarok Trio.", "info",
                [("Accept", lambda: None), ("Not now", lambda: None)], primary=0)
    toasts.show("Couldn’t reach the server", "Check the internet connection, then try again. " * 3, "error")
    settle()
    for toast in toasts.toasts:
        toast.timeline.stop()
        toast.motion = None
        toast.setGraphicsEffect(None)
    settle()
    check("toasts", host)
    from PySide6.QtWidgets import QLabel
    toasts.show("A much longer title that takes two lines of the toast to say", "With a line under it.", "warning")
    toasts.show("Saved", "", "success", [("Open", lambda: None)])
    settle()
    for toast in toasts.toasts:
        toast.timeline.stop()
        toast.motion = None
        toast.setGraphicsEffect(None)
        alone = not toast.body_text and not toast.actions
        problems.extend(f"icon button: toast {toast.title_text!r}: {problem}" for problem in close_placement(
            toast, toast.close_button, toast.findChild(QLabel, "toastTile"), toast.title, top_too=not alone))
    if len(toasts.toasts) != 5:
        problems.append(f"icon button: {len(toasts.toasts)} toasts were there to place, not 5")
    if not all(toast.close_button.isVisibleTo(host) for toast in toasts.toasts):
        problems.append("toasts: a toast's close button was not shown")

    dialog = components.Dialog(host, "Add a friend", "Type a friend's name.", close_x=True)
    QWidget.show(dialog)
    dialog.arrival.finish()
    settle()
    check("dialog with a close", dialog)
    # the dialog's close is 32 px by its 36 px tile: level with it (and the title), so 2 px further from the top
    problems.extend(f"icon button: dialog with a close: {problem}" for problem in close_placement(
        dialog, dialog.close_x, dialog.tile, dialog.heading, top_too=False))
    tile_at, close_at = dialog.tile.mapTo(dialog, dialog.tile.rect().center()), dialog.close_x.mapTo(
        dialog, dialog.close_x.rect().center())
    if abs(tile_at.y() - close_at.y()) > TOLERANCE:
        problems.append(f"icon button: dialog with a close: the close's middle is at {close_at.y()} px, the "
                        f"icon tile's at {tile_at.y()} px")
    dialog.hide()

    bar = QWidget()
    bar.setObjectName("titleBarHost")
    row = QVBoxLayout(bar)
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(CaptionButtons(bar))
    bar.show()
    settle()
    check("title bar", bar)

    try:
        from sharever_connect.views import signin
        fields = QWidget()
        fields.setObjectName("signinHost")
        column = QVBoxLayout(fields)
        field = signin.PasswordField() if hasattr(signin, "PasswordField") else None
        if field is None:
            problems.append("icon button: no password field to check")
        else:
            column.addWidget(field)
            fields.resize(360, 80)
            fields.show()
            settle()
            check("password field", fields)
    except Exception as error:   # noqa: BLE001 - reported, not hidden
        import traceback
        problems.append(f"icon button: the password field could not be built ({error!r})\n{traceback.format_exc()}")
    keep = [host, bar]
    # The shared makers, as the screens use them: an icon alone from button(), each size of square_icon, and
    # the places that the walk above leaves closed or empty.
    made = QWidget()
    made.setObjectName("madeHost")
    column = QVBoxLayout(made)
    column.setContentsMargins(20, 20, 20, 20)
    for kind in ("ghost", "secondary", "primary", "danger"):
        for name in ("More", "Close", "Refresh", "ThumbUp", "ThumbDown", "Collapse", "Expand"):
            control = components.button("", None, kind, name)
            control.setAccessibleName(f"{kind} {name}")
            column.addWidget(control)
    for width, height in components.ICON_BOXES:
        control = components.square_icon(components.button("", None, "ghost", "More"), width, height)
        control.setAccessibleName(f"box {width}x{height}")
        column.addWidget(control)
        control = components.icon_button("Close", f"close {width}", size=width, icon_size=14) \
            if width == height else None
        if control is not None:
            column.addWidget(control)
    made.show()
    settle()
    check("the shared icon buttons", made)
    sizes = {(c.width(), c.height()) for c in made.findChildren(QWidget) if c.accessibleName().startswith("box ")}
    if sizes != set(components.ICON_BOXES):
        problems.append(f"icon button: square_icon's boxes came out as {sorted(sizes)}, not "
                        f"{sorted(components.ICON_BOXES)}")
    keep.append(made)

    def build(name, maker):
        try:
            root = maker()
            if root is None:
                return
            root.show()
            settle()
            check(name, root)
            keep.append(root)
        except Exception as error:   # noqa: BLE001 - reported, not hidden
            import traceback
            problems.append(f"icon button: {name} could not be built ({error!r})\n{traceback.format_exc()}")

    def picture_thumb():
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        from PySide6.QtGui import QImage

        from sharever_connect.views import reports_view
        image = QImage(64, 48, QImage.Format.Format_RGB32)
        image.fill(0x335577)
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.save(buffer, "PNG")
        buffer.close()
        return reports_view.Thumb(bytes(data), lambda *_a: None)

    def friends_more():
        from sharever_connect.views.friends import more_button
        box = QWidget()
        box.setObjectName("friendsMoreHost")
        QVBoxLayout(box).addWidget(more_button("Bence"))
        return box

    def guide_and_reset():
        """A window with the setup guide left open, and New world's settings open (each row's reset)."""
        from sharever_connect.social_qt import SocialModel
        from sharever_connect.views.common import NEW_WORLD
        from tests.test_social import FakeClient, session
        from tests.test_ui import IDLE, ScreenTests
        model = SocialModel(FakeClient(), session(6))
        screens = ScreenTests("run")
        screens.app = app
        try:
            window = screens.make(IDLE, social=model)
            window.resize(1500, 960)
            settle()
            check("the setup guide", window.guide)
            window.guide.close_guide()
            create = window.views[NEW_WORLD]
            create.start()
            window.open_view(NEW_WORLD)
            window.page_enter.end()
            create.show_step(1)
            create.adjust.set_expanded(True, animate=False)
            create.editor.open_category("Taming")
            settle()
            for reset in create.findChildren(QWidget, "resetSetting")[:3]:
                reset.setVisible(True)
            settle()
            check("New world's settings", create)
        finally:
            screens.doCleanups()
            model.close()

    build("a report's picture", picture_thumb)
    build("Friends' more", friends_more)
    build("the setup guide and a setting's reset", guide_and_reset)
    return keep


def walk():
    """Every screen of tests/test_no_clipping.py's walk, checking its icon buttons instead of its words."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from unittest.mock import patch

    from PySide6.QtWidgets import QApplication

    from sharever_connect import pop
    from sharever_connect.components import apply_theme
    from tests import test_no_clipping as screens

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    sweep = Sweep()
    problems = []
    nothing = lambda *_args, **_kwargs: []   # noqa: E731
    with patch.object(pop, "reduced", lambda: True), patch.object(screens, "clipped", sweep.check), \
            patch.object(screens, "fits_screen", nothing), patch.object(screens, "menu_rows", nothing), \
            patch.object(screens, "one_scroll", nothing), patch.object(screens, "unstyled", nothing), \
            patch.object(screens, "unstyled_bars", nothing), patch.object(screens, "unstyled_corner", nothing), \
            patch.object(screens, "BUILDER_BOXES", ()), patch.object(screens, "SIZES", ((820, 620), (1500, 960))), \
            patch.object(screens, "MORE_SIZES", ()):
        walked = screens.walk()
        problems.extend(problem for problem in walked if "icon button" in problem)
        keep = extras(app, sweep, problems)
    missing = [kind for kind in EXPECTED if kind not in kinds_seen(sweep.seen)]
    problems.extend(f"icon button: no {kind} was found to check" for kind in missing)
    del keep
    return problems, sorted(sweep.seen)


# The test: every scale at once ------------------------------------------------------------------------------------
class IconButtonTests(unittest.TestCase):
    def test_every_icon_sits_in_the_middle_of_its_hover_at_any_scale(self):
        from tempfile import TemporaryDirectory
        folder = Path(self.enterContext(TemporaryDirectory()))
        runs = {}
        for scale, width, height in SCREENS:
            name = f"{float(scale):.0%}"
            config = f"screen-{scale}-{width}.json"
            (folder / config).write_text(json.dumps({"screens": [
                {"name": "Screen", "x": 0, "y": 0, "width": width, "height": height,
                 "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}), encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={config}",
                   "QT_SCALE_FACTOR": scale, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(ROOT)}
            errors = folder / f"err-{scale}-{width}.txt"
            err = errors.open("w", encoding="utf-8")
            self.addCleanup(err.close)
            runs[name] = (subprocess.Popen([sys.executable, "-m", "tests.test_icon_buttons", "--walk"], cwd=folder,
                                           env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                                           text=True, encoding="utf-8", errors="replace"), err, errors)
        failures = []
        for name, (run, err, errors) in runs.items():
            out, _ = run.communicate(timeout=300)
            line = next((row for row in out.splitlines() if row.startswith(MARK)), None)
            if line is None:
                err.close()
                failures.append(f"{name}: no result (exit {run.returncode})\n"
                                f"{errors.read_text(encoding='utf-8')[-2000:]}")
                continue
            result = json.loads(line[len(MARK):])
            failures.extend(f"{name}: {problem}" for problem in result["problems"])
            self.assertGreaterEqual(len(result["seen"]), 20, f"{name}: only {len(result['seen'])} icon buttons seen")
        self.assertEqual(failures, [], "\n".join(failures))

    def test_the_check_catches_an_icon_off_its_hover(self):
        """The toast's close as it was fails: asked to be 26 x 26, the style sheet's least height made it 38
        tall and its 14 px of padding each side pushed the icon 8 px right, against the edge. The shared
        icon button passes."""
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from unittest.mock import patch

        from PySide6.QtCore import QSize
        from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

        from sharever_connect import components, pop
        app = QApplication.instance() or QApplication([])
        components.apply_theme(app)
        host = QWidget()
        box = QWidget(host)   # the toast's place: a box inside the window, with the toast's margins
        QHBoxLayout(host).addWidget(box)
        row = QHBoxLayout(box)
        row.setContentsMargins(14, 14, 8, 14)
        old = QPushButton()
        old.setProperty("kind", "ghost")
        old.setIcon(components.icon("Close", "secondary", 14))
        old.setIconSize(QSize(14, 14))
        old.setFixedSize(26, 26)
        new = components.icon_button("Close", "Close", size=26, icon_size=14)
        row.addWidget(old)
        row.addWidget(new)
        host.show()
        self.addCleanup(host.deleteLater)
        app.processEvents()
        with patch.object(pop, "reduced", lambda: True):
            self.assertTrue(is_icon_button(old))
            self.assertTrue(any("off the middle" in problem for problem in check_button(old, host)))
            self.assertEqual(check_button(new, host), [])
            # cut by its box: a button hanging out of the box that holds it
            new.move(box.width() - 10, new.y())
            self.assertTrue(any("cut by its box" in problem for problem in check_button(new, host)))


if __name__ == "__main__":
    if "--walk" in sys.argv:
        found, seen = walk()
        print(MARK + json.dumps({"problems": found, "seen": seen}), flush=True)
        os._exit(0)   # the temporary folders' log files are still open: no cleanup noise
    unittest.main()
