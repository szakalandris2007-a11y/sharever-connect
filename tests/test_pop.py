"""Hover grows, a click pops (build9 feedback, design spec A). The layout never moves and nothing re-polishes."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

from sharever_connect import pop
from sharever_connect.components import button
from tests.test_settings_crash import Base


class Counter(QObject):
    def __init__(self):
        super().__init__()
        self.seen = {QEvent.Type.Polish: 0, QEvent.Type.LayoutRequest: 0, QEvent.Type.StyleChange: 0}

    def eventFilter(self, _watched, event):
        if event.type() in self.seen:
            self.seen[event.type()] += 1
        return False


def enter(widget):
    centre = QPointF(widget.width() / 2, widget.height() / 2)
    QApplication.sendEvent(widget, QEnterEvent(centre, centre, widget.mapToGlobal(centre)))


def leave(widget):
    QApplication.sendEvent(widget, QEvent(QEvent.Type.Leave))


def mouse(widget, kind, inside=True):
    point = QPointF(widget.width() / 2, widget.height() / 2) if inside else QPointF(-50, -50)
    buttons = Qt.MouseButton.LeftButton if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton
    QApplication.sendEvent(widget, QMouseEvent(kind, point, widget.mapToGlobal(point), Qt.MouseButton.LeftButton,
                                               buttons, Qt.KeyboardModifier.NoModifier))


class PopTests(Base):
    def setUp(self):
        # The growing itself, for a control that asks for it: buttons no longer grow by default (build13).
        growing = patch.object(pop, "GROW_BUTTONS", True)
        growing.start()
        self.addCleanup(growing.stop)
        pop.install(QApplication.instance())
        self.host = QWidget()
        row = QHBoxLayout(self.host)
        self.plain = button("Start", None, "primary")
        self.icon = QPushButton()
        self.icon.setIcon(self.style_icon())
        self.nav = button("Worlds", None, "nav")
        for item in (self.plain, self.icon, self.nav):
            row.addWidget(item)
        self.host.resize(500, 120)
        self.host.show()
        self.addCleanup(self.host.close)
        self.pump(2)
        self.motion = patch.object(pop, "reduced", return_value=False)
        self.motion.start()
        self.addCleanup(self.motion.stop)

    def style_icon(self):
        from sharever_connect.components import icon
        return icon("More", "secondary", 16)

    def finish(self, control):
        animation = control._pop.animation
        if animation is not None:
            animation.setCurrentTime(animation.duration())
        self.pump(1)

    def test_kinds_get_their_sizes_and_quiet_kinds_get_none(self):
        for control in (self.plain, self.icon, self.nav):
            self.assertIsNone(getattr(control, "_pop", None), "no Pop until the pointer reaches it (startup)")
            enter(control)
            leave(control)
        self.assertEqual(self.plain._pop.kind, "button")
        self.assertEqual(self.icon._pop.kind, "icon")
        self.assertIsNone(getattr(self.nav, "_pop", None), "sidebar and folding rows only fade")
        self.assertEqual(pop.SCALES["button"], (1.03, 0.97))
        self.assertEqual(pop.SCALES["icon"], (1.08, 0.92))
        self.assertEqual(pop.SCALES["card"], (1.012, 0.99))

    def test_hover_grows_press_shrinks_release_pops_and_settles(self):
        control = self.plain
        enter(control)
        self.assertEqual(control._pop.animation.duration(), pop.HOVER_IN_MS)
        self.finish(control)
        self.assertAlmostEqual(control._pop.value, 1.03, places=3)
        self.assertIsInstance(control.graphicsEffect(), pop.PopEffect)
        mouse(control, QEvent.Type.MouseButtonPress)
        self.assertEqual(control._pop.animation.duration(), pop.PRESS_MS)
        self.finish(control)
        self.assertAlmostEqual(control._pop.value, 0.97, places=3)
        mouse(control, QEvent.Type.MouseButtonRelease)
        animation = control._pop.animation
        self.assertEqual(animation.duration(), pop.RELEASE_MS)
        animation.setCurrentTime(round(pop.RELEASE_MS * 0.4))
        self.assertGreater(control._pop.value, 1.04, "the pop goes past the hover size")
        self.finish(control)
        self.assertAlmostEqual(control._pop.value, 1.03, places=3)
        leave(control)
        self.assertEqual(control._pop.animation.duration(), pop.HOVER_OUT_MS)
        self.finish(control)
        self.assertEqual(control._pop.value, 1.0)
        self.assertIsNone(control.graphicsEffect(), "no effect left on a resting control")

    def test_a_release_outside_settles_at_rest(self):
        control = self.icon
        enter(control)
        mouse(control, QEvent.Type.MouseButtonPress)
        self.finish(control)
        self.assertAlmostEqual(control._pop.value, 0.92, places=3)
        mouse(control, QEvent.Type.MouseButtonRelease, inside=False)
        self.finish(control)
        self.assertEqual(control._pop.value, 1.0)

    def test_hover_and_press_never_move_the_layout_or_restyle(self):
        control = self.plain
        counter = Counter()
        for widget in (control, self.host, self.icon):
            widget.installEventFilter(counter)
        geometry = (control.geometry(), self.icon.geometry())
        enter(control)
        self.finish(control)
        mouse(control, QEvent.Type.MouseButtonPress)
        self.finish(control)
        mouse(control, QEvent.Type.MouseButtonRelease)
        self.finish(control)
        leave(control)
        self.finish(control)
        self.pump(2)
        self.assertEqual(counter.seen, {QEvent.Type.Polish: 0, QEvent.Type.LayoutRequest: 0,
                                        QEvent.Type.StyleChange: 0})
        self.assertEqual((control.geometry(), self.icon.geometry()), geometry)

    def test_the_grown_face_is_painted_larger_around_the_centre(self):
        control = self.icon   # 1.08: about 2 px past each edge
        before = self.host.grab().toImage()
        enter(control)
        self.finish(control)
        after = self.host.grab().toImage()
        area = control.geometry()
        ratio = before.devicePixelRatio()
        outside = 0
        for y in range(area.top(), area.bottom() + 1):
            for x in (area.left() - 2, area.left() - 1, area.right() + 1, area.right() + 2):
                point = (round(x * ratio), round(y * ratio))
                outside += before.pixelColor(*point) != after.pixelColor(*point)
        self.assertGreater(outside, 0, "the face reaches past its own rect")
        leave(control)
        self.finish(control)

    def test_no_scaling_when_windows_animations_are_off(self):
        self.motion.stop()
        with patch.object(pop, "reduced", return_value=True):
            enter(self.plain)
            self.assertIsNone(self.plain._pop.animation)
            self.assertEqual(self.plain._pop.value, 1.0)
            self.assertIsNone(self.plain.graphicsEffect())
        self.motion.start()

    def test_another_effect_on_the_control_is_left_alone(self):
        from PySide6.QtWidgets import QGraphicsOpacityEffect
        fade = QGraphicsOpacityEffect(self.plain)
        self.plain.setGraphicsEffect(fade)
        enter(self.plain)
        self.finish(self.plain)
        self.assertIs(self.plain.graphicsEffect(), fade)
        leave(self.plain)
        self.finish(self.plain)
        self.assertIs(self.plain.graphicsEffect(), fade)
        self.plain.setGraphicsEffect(None)

    def test_hiding_mid_hover_resets_it(self):
        enter(self.plain)
        self.finish(self.plain)
        self.plain.hide()
        self.assertEqual(self.plain._pop.value, 1.0)
        self.assertIsNone(self.plain.graphicsEffect())
        self.plain.show()

    def test_a_wide_card_frame_stays_inside_the_240_hz_budget(self):
        import time
        from PySide6.QtGui import QImage
        card = QPushButton("A wide card")
        card.pop_kind = "card"
        card.setFixedSize(1180, 224)
        self.host.layout().addWidget(card)
        self.host.resize(1300, 300)
        self.pump(2)
        enter(card)
        self.assertLessEqual(card._pop.hover_scale, 1 + 8 / 1180 + 1e-6, "never more than 4 px past a side")
        image = QImage(2400, 600, QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(2)
        card._pop.set_value(1.003)
        card.render(image)   # the first frame draws the face
        slowest = 0.0
        for step in range(20):
            card._pop.set_value(1.0 + 0.0003 * (step % 10 + 1))
            started = time.perf_counter()
            card.render(image)
            slowest = max(slowest, time.perf_counter() - started)
        self.assertLess(slowest * 1000, 4.0)
        leave(card)
        self.finish(card)


class CornerTests(Base):
    """build11: a rounded button turned square while it grew; the face kept the control's window background."""

    def setUp(self):
        # The growing itself, for a control that asks for it: buttons no longer grow by default (build13).
        growing = patch.object(pop, "GROW_BUTTONS", True)
        growing.start()
        self.addCleanup(growing.stop)
        pop.install(QApplication.instance())
        self.host = QWidget()
        self.host.setObjectName("cornerHost")
        self.host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.host.setStyleSheet("QWidget#cornerHost { background: #00ff00; }")
        row = QHBoxLayout(self.host)
        row.setContentsMargins(30, 30, 30, 30)
        self.controls = [button("Start a world", None, "primary"), button("Join", None, "secondary")]
        for control in self.controls:
            row.addWidget(control)
        self.host.resize(460, 120)
        self.host.show()
        self.addCleanup(self.host.close)
        self.pump(3)
        self.motion = patch.object(pop, "reduced", return_value=False)
        self.motion.start()
        self.addCleanup(self.motion.stop)

    def corners_clear(self, control, scale):
        """The pixel 1 px inside each corner of the control's rect at ``scale`` is the background (outside its
        radius), and its centre is not."""
        if control._pop.animation is not None:
            control._pop.animation.stop()   # the hover's own motion would set its scale over this one (19 Dec:
            # the clock now ticks with each refresh, so it got a step in during the pump below)
        control._pop.set_value(scale)
        self.pump(2)
        image = self.host.grab().toImage()
        box = control.geometry()
        centre = box.center()
        half_w, half_h = box.width() * scale / 2, box.height() * scale / 2
        left, right = round(centre.x() - half_w) + 1, round(centre.x() + half_w) - 2
        top, bottom = round(centre.y() - half_h) + 1, round(centre.y() + half_h) - 2
        for x, y in ((left, top), (right, top), (left, bottom), (right, bottom)):
            colour = image.pixelColor(x, y)
            self.assertGreater(colour.green(), 200, f"{control.text()} at {scale}: corner ({x}, {y}) {colour.name()}")
            self.assertLess(colour.red(), 60, f"{control.text()} at {scale}: corner ({x}, {y}) {colour.name()}")
        self.assertNotEqual(image.pixelColor(centre.x(), centre.y()).name(), "#00ff00")

    def test_rounded_controls_keep_their_corners_at_every_scale(self):
        for control in self.controls:
            enter(control)
            for scale in (1.0, control._pop.hover_scale, control._pop.press_scale, control._pop.peak):
                self.corners_clear(control, scale)
            leave(control)


class EdgeTests(Base):
    """build12: Home's red Start a world sat flush at its row's edge, so the grown face was cut flat on two
    sides and spilled out on the others. A control with no room grows inside its own shape instead."""

    def setUp(self):
        # The growing itself, for a control that asks for it: buttons no longer grow by default (build13).
        growing = patch.object(pop, "GROW_BUTTONS", True)
        growing.start()
        self.addCleanup(growing.stop)
        pop.install(QApplication.instance())
        self.host = QWidget()
        row = QHBoxLayout(self.host)
        row.setContentsMargins(0, 0, 0, 0)
        self.flush = button("Start a world", None, "primary")
        row.addWidget(self.flush)
        row.addStretch(1)
        self.host.resize(400, self.flush.sizeHint().height())
        self.host.show()
        self.addCleanup(self.host.close)
        self.pump(2)

    def test_a_control_with_no_room_grows_inside_its_shape(self):
        self.assertEqual(pop.room(self.flush), (0, 0))
        before = self.host.grab().toImage()
        enter(self.flush)
        animation = self.flush._pop.animation
        animation.setCurrentTime(animation.duration())
        self.pump(1)
        self.assertTrue(self.flush._pop.inside)
        self.assertGreater(self.flush._pop.value, 1.0, "it still answers the pointer")
        after = self.host.grab().toImage()
        area = self.flush.geometry()
        ratio = before.devicePixelRatio()
        changed_edge = changed_inside = 0
        for y in range(area.top() + 1, area.bottom()):
            for x in range(area.right() + 1, min(area.right() + 4, self.host.width())):
                point = (round(x * ratio), round(y * ratio))
                changed_edge += before.pixelColor(*point) != after.pixelColor(*point)
        for x in range(area.left() + 1, area.right()):
            for y in (area.top(), area.bottom()):   # its top and bottom edge keep their colour
                point = (round(x * ratio), round(y * ratio))
                changed_edge += abs(before.pixelColor(*point).red() - after.pixelColor(*point).red()) > 40
        for y in range(area.top() + 8, area.bottom() - 8):
            for x in range(area.left() + 20, area.right() - 20):
                point = (round(x * ratio), round(y * ratio))
                changed_inside += before.pixelColor(*point) != after.pixelColor(*point)
        self.assertEqual(changed_edge, 0, "nothing past its own shape")
        self.assertGreater(changed_inside, 0, "its words grow")
        leave(self.flush)


if __name__ == "__main__":
    unittest.main()


class NoGrowTests(Base):
    """build13 (the owner): no growing hover on buttons, pills, icon buttons or cards; their own quiet tint and a
    darker press instead, no change of size. The sidebar and the folding groups' headers keep their fades."""

    def test_buttons_pills_icons_and_cards_never_grow(self):
        pop.install(QApplication.instance())
        host = QWidget()
        row = QHBoxLayout(host)
        controls = [button("Start", None, "primary"), button("Settings", None, "secondary"),
                    button("Remove…", None, "danger"), button("", None, "ghost", "More")]
        card = QPushButton("World")
        card.setProperty("kind", "card")
        controls.append(card)
        for control in controls:
            row.addWidget(control)
        host.resize(700, 80)
        host.show()
        self.addCleanup(host.deleteLater)
        QApplication.processEvents()
        for control in controls:
            self.assertIsNone(pop.kind_of(control), control.text() or control.toolTip())
            sizes = control.geometry()
            enter(control)
            mouse(control, QEvent.Type.MouseButtonPress)
            QApplication.processEvents()
            self.assertIsNone(control.graphicsEffect(), "nothing scales it")
            self.assertEqual(control.geometry(), sizes)
            mouse(control, QEvent.Type.MouseButtonRelease)
            leave(control)
        self.assertIsNotNone(pop.kind_of(type("Asks", (QPushButton,), {"pop_kind": "button"})("x")),
                             "a control that asks to grow still can")


class TintTests(unittest.TestCase):
    """build13 feedback (the owner): hover everywhere like the sidebar, a calm tint fading in about 120 ms, with no
    scaling. A button gets a see-through layer whose tint fades in on Enter and out on Leave; its size never
    changes and no graphics effect is set on it."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_button_tints_in_and_out_without_changing_size(self):
        import time
        from unittest.mock import patch
        self.enterContext(patch("sharever_connect.pop.reduced", return_value=False))
        pop.install(QApplication.instance())
        host = QWidget()
        row = QHBoxLayout(host)
        control = button("Settings", None, "secondary")
        row.addWidget(control)
        host.resize(300, 80)
        host.show()
        self.addCleanup(host.deleteLater)
        QApplication.processEvents()
        sizes = control.geometry()
        enter(control)
        tint = pop.tint_of(control, create=False)
        self.assertIsNotNone(tint, "hover adds the tint layer")
        values, started = [], time.perf_counter()
        while time.perf_counter() - started < 0.4:
            QApplication.processEvents()
            values.append(tint.value)
        self.assertGreater(len(set(values)), 3, "it fades, frame by frame")
        self.assertAlmostEqual(values[-1], 1.0, places=3)
        self.assertEqual(values, sorted(values), "only ever in")
        self.assertIsNone(control.graphicsEffect())
        self.assertEqual(control.geometry(), sizes)
        leave(control)
        started = time.perf_counter()
        while time.perf_counter() - started < 0.4:
            QApplication.processEvents()
        self.assertEqual(tint.value, 0.0)
        self.assertFalse(tint.isVisible())

    def test_the_sidebar_and_fold_headers_keep_their_own_fades(self):
        for kind in ("nav", "disclosure", "link", "toast-action"):
            control = button("x", None, kind)
            self.addCleanup(control.deleteLater)
            self.assertFalse(pop.tints(control), kind)
