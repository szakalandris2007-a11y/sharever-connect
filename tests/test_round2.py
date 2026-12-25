"""Round 2 looks: the colours, the filled icon set, the emblems in the deeper reds and the app icon."""
from dataclasses import replace
import json
import unittest
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "sharever_connect" / "assets"
ICON_NAMES = (
    "activity alert bell bolt book bug chat clock cloud code compass crown discord drive edit ext file folder game "
    "gear gift github globe handheart heart help history home image info laptop layers leaf link lock logout "
    "megaphone menu moon okc paw pc pkg play power puzzle refresh rocket save search send share shield spark star "
    "stop swap trash update user userplus users wave window wrench").split()


def painted(svg, size=48):
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    return renderer.isValid(), sum(1 for y in range(size) for x in range(size) if image.pixelColor(x, y).alpha())


class RoundTwoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_the_colours_come_from_the_tokens(self):
        tokens = json.loads((ASSETS / "DESIGN_TOKENS.json").read_text(encoding="utf-8"))
        colours, season = tokens["colors"], tokens["season"]
        self.assertEqual((colours["accent"], colours["accentAction"], colours["accentHighlight"]),
                         ("#E5202E", "#C81723", "#FF5A5F"))
        self.assertEqual((season["solidCard"], season["glass"], season["cardHover"], season["popup"]),
                         ("#171415", "#171415", "#221D1E", "#141416"))   # popups near-black (build13)
        self.assertEqual(season["glassBorder"], "rgba(255,255,255,0.09)")
        self.assertEqual(season["backgroundStops"][0][1], "#1A0A0C")
        self.assertEqual(season["navDivider"], "rgba(255,255,255,0.20)")
        self.assertEqual((colours["success"], colours["warning"], colours["error"]), ("#4ADE80", "#FBBF24", "#F87171"))
        sheet = (ROOT / "sharever_connect" / "components.py").read_text(encoding="utf-8")
        for old in ("230, 57, 70", "#1C1417", "rgba(28, 20, 23", "#E63946", "#CF2F3F"):
            self.assertNotIn(old, sheet, "no rosy outlines or old reds left in the stylesheet")

    def test_every_filled_icon_is_there_and_draws(self):
        for name in ICON_NAMES:
            with self.subTest(name):
                text = (ASSETS / "icons" / f"{name}.svg").read_text(encoding="utf-8")
                self.assertIn('viewBox="0 0 256 256"', text)
                self.assertIn('fill="currentColor"', text)
                valid, pixels = painted(text.replace("currentColor", "#FFFFFF"))
                self.assertTrue(valid)
                self.assertGreater(pixels, 40)
        self.assertIn("Copyright (c) 2023 Phosphor Icons", (ASSETS / "icons" / "LICENSE-phosphor.txt").read_text())
        notice = ROOT / "packaging" / "Third-party licenses" / "Phosphor-Icons-2.1.1-MIT.txt"
        self.assertTrue(notice.read_text(encoding="utf-8").startswith("Phosphor Icons 2.1.1 (MIT), https://phosphoricons.com"))

    def test_named_icons_draw_from_the_filled_set_and_line_glyphs_stay(self):
        from sharever_connect import theme
        self.assertEqual(theme.filled_name("Home"), "home")
        self.assertEqual(theme.filled_name("Support"), "heart")
        self.assertEqual(theme.filled_name("rocket"), "rocket")
        for line in ("Chevron", "Close", "Plus", "Check", "More", "Back"):
            self.assertIsNone(theme.filled_name(line), f"{line} stays a thin glyph")
        first = theme.glyph_pixmap("Home", "#FF5A5F", 20)
        self.assertIs(theme.glyph_pixmap("Home", "#FF5A5F", 20), first, "drawn once, then cached")
        self.assertEqual(round(first.width() / first.devicePixelRatio()), 20)

    def test_the_ten_emblems_are_in_the_deeper_reds(self):
        for kind in ("rex", "bronto", "mega", "para", "raptor"):
            for suffix in ("", "-small"):
                with self.subTest(kind + suffix):
                    text = (ASSETS / "emblems" / f"emblem-{kind}{suffix}.svg").read_text(encoding="utf-8")
                    self.assertIn('viewBox="0 0 256 256"', text)
                    self.assertNotIn("#E63946", text)
                    valid, pixels = painted(text, 64)
                    self.assertTrue(valid)
                    self.assertGreater(pixels, 400)

    def test_the_app_icon_has_no_wave_and_each_size_its_drawing(self):
        from sharever_connect import brand
        for drawing in (brand.LARGE, brand.SMALL, brand.TINY, "sharever-mark-flat.svg"):
            text = (ASSETS / drawing).read_text(encoding="utf-8")
            self.assertIn("#E5202E", text)
            self.assertNotIn("#E63946", text)
        self.assertEqual(brand.drawing_for(16), brand.TINY)
        self.assertEqual(brand.drawing_for(40), brand.SMALL)
        self.assertEqual(brand.drawing_for(48), brand.LARGE)
        data = (ASSETS / "sharever.ico").read_bytes()
        self.assertEqual(int.from_bytes(data[4:6], "little"), 9, "16 20 24 32 40 48 64 128 256")


class TopSearchTests(__import__("tests.test_shell_motion", fromlist=["x"]).ShellMotionTests):
    locals().update({n: None for n in dir(__import__("tests.test_shell_motion", fromlist=["x"]).ShellMotionTests)
                     if n.startswith("test_")})

    def test_the_search_is_a_field_with_results_grouped_under_it(self):
        from sharever_connect.views.common import SETTINGS
        window = self.window()
        window.resize(1360, 900)
        self.pump(4)
        field = window.search_field
        self.assertEqual((field.width(), field.height(), field.placeholderText()), (240, 36, "Search"))
        self.assertIn("QLineEdit#topSearch { background: #1F1A1B; border: 1px solid rgba(255, 255, 255, 0.12); "
                      "border-radius: 8px;", QApplication.instance().styleSheet())
        drop = window.search_panel
        report = self.enterContext(patch.object(type(window), "report_problem"))   # the real one is a modal dialog
        field.setText("update")
        self.pump(2)
        self.assertTrue(drop.isVisible())
        self.assertEqual(drop.width(), 640)
        host = drop.parentWidget()
        self.assertLessEqual(abs(drop.geometry().center().x() - host.rect().center().x()), 1, "in the middle (0.5.6)")
        self.assertEqual(drop.shade.geometry(), host.rect(), "over the darkened window")
        groups = [w.text() for w in drop.list.findChildren(QLabel) if w.objectName() == "searchGroup"]
        self.assertEqual(groups[0], "Help")
        self.assertEqual(drop.results[0].title_text, "Check for updates")
        field.setText("report a problem")
        self.pump(2)
        self.assertEqual((drop.results[0].title_text, drop.results[0].kind), ("Report a problem", "Do"))
        drop.results[0].click()
        self.pump(2)
        report.assert_called_once()
        self.assertFalse(drop.isVisible())
        self.assertEqual((field.text(), drop.typed.text()), ("", ""), "a chosen result clears the field")
        # Esc closes it; so does a click outside.
        field.setText("settings")
        self.assertTrue(drop.isVisible())
        from PySide6.QtGui import QKeyEvent
        drop.eventFilter(field, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.assertFalse(drop.isVisible())
        field.setText("settings")
        page = window.stack.currentWidget()
        centre = page.rect().center()
        QTest.mouseClick(page, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, centre)
        self.assertFalse(drop.isVisible())
        self.assertFalse(hasattr(window, "search_button"), "the centre palette is gone")


class SettingsGroupTests(TopSearchTests):
    locals().update({n: None for n in dir(TopSearchTests) if n.startswith("test_")})

    def settings(self):
        from sharever_connect.views.common import SETTINGS
        window = self.window()
        window.resize(1360, 900)
        window.open_view(SETTINGS)
        window.page_enter.tween.finish()
        self.pump(4)
        return window, window.views[SETTINGS]

    def test_each_group_has_a_tile_title_summary_and_chevron(self):
        from sharever_connect.components import FoldCard, IconTile
        _, page = self.settings()
        for group in page.cards:
            self.assertIsInstance(group, FoldCard)
            self.assertTrue(group.rows, f"{group.title.text()} holds rows")
            if page.places[group.title.text()] != "more":
                self.assertTrue(group.header.isHidden(), "an open card: its name is above it")
                continue
            self.assertEqual(group.tile.width(), 36)
            self.assertTrue(group.title.text())
            self.assertEqual(group.chevron.size().width(), 18)
            self.assertFalse(group.expanded)
            self.assertFalse(group.body.isVisible(), "closed: nothing inside shows")

    def test_a_summary_follows_its_settings(self):
        _, page = self.settings()
        group = page.groups["Other switches"]
        page.holiday.setChecked(True)
        self.assertEqual(group.summary.text(), "On: holiday messages")
        page.holiday.setChecked(False)
        self.assertNotIn("holiday", group.summary.text())
        page.holiday.setChecked(True)

    def test_check_for_updates_is_on_the_first_page(self):
        window, page = self.settings()
        self.assertTrue(page.check_button.isVisible())
        with patch.object(type(window), "check_updates") as opened:
            page.check_button.click()
            opened.assert_called_once()

    def test_a_header_click_opens_the_group_and_search_reaches_closed_ones(self):
        from sharever_connect import overlays
        window, page = self.settings()
        page.open_section("more")
        group = page.groups["ARK and server files"]
        group.header.clicked.emit()
        self.assertTrue(group.expanded)
        group.set_expanded(False, animate=False)
        page.close_section()
        self.assertIn("Server storage", [r[1] for r in overlays.find(window, "storage") if r[3] == "Setting"])
        window.search_field.setText("server storage")
        self.pump(2)
        next(r for r in window.search_panel.results if r.kind == "Setting").click()
        self.pump(2)
        self.assertTrue(group.expanded, "choosing a setting opens its group")
        self.assertEqual(page.section, "more", "and the page it is on")

    def test_the_search_brings_the_first_page_back(self):
        window, page = self.settings()
        page.open_section("more")
        window.search_field.setText("family sharing")
        self.pump(2)
        next(r for r in window.search_panel.results if r.kind == "Setting").click()
        self.pump(2)
        self.assertIsNone(page.section)

    def test_review_fixes(self):
        window, page = self.settings()
        texts = [w.text() for w in page.findChildren(QLabel)]
        self.assertNotIn("SETTINGS", [t.upper() for t in texts if w_is_eyebrow(page, t)], "no eyebrow")
        self.assertIn("Steam Family Sharing", [r.title.text() for r in page.groups["Hosting"].rows])
        page.open_section("more")
        about = page.groups["About Connect"]
        about.set_expanded(True, animate=False)
        self.pump(2)
        title_x = about.title.mapTo(about, about.title.rect().topLeft()).x()
        row = about.rows[0]
        self.assertEqual(row.glyph.mapTo(about, row.glyph.rect().topLeft()).x(), title_x,
                         "rows' pictures start under the group title")
        kinds = {row.button.property("kind") for row in about.rows}
        self.assertEqual(kinds, {"ghost"}, "every row's button is the same quiet one")

    def test_the_active_nav_item_follows_the_page(self):
        from sharever_connect.views.common import HELP, HOME, SETTINGS, WORLDS
        window = self.window()
        window.resize(1360, 900)
        self.pump(2)
        for index in (WORLDS, SETTINGS, HELP, HOME):
            window.open_view(index)
            window.pill.tween.finish()
            self.pump(2)
            self.assertEqual([page for page, item in window.nav.items() if item.isChecked()], [index])
            self.assertEqual(window.pill.geometry(), window.pill.target_rect(), "the pill sits on that item")

    def test_nav_glyphs_are_16_px_and_pictures_sit_on_the_warm_ground(self):
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QColor
        from sharever_connect.components import NavButton, picture_fill
        from sharever_connect.theme import glyph_pixmap
        pixmap = glyph_pixmap("Worlds", QColor("#FFFFFF"), NavButton.ICON)
        image, ratio = pixmap.toImage(), pixmap.devicePixelRatio()
        xs = [x for x in range(image.width()) for y in range(image.height()) if image.pixelColor(x, y).alpha() > 40]
        self.assertAlmostEqual((max(xs) - min(xs) + 1) / ratio, 16, delta=1)   # Mossort: WinUI 16 px
        stops = [(round(at, 2), colour.name()) for at, colour in picture_fill(QRectF(0, 0, 100, 60)).stops()]
        self.assertEqual(stops, [(0.0, "#3a1014"), (0.55, "#190a0b"), (1.0, "#0d0909")])

    def test_a_long_result_line_ends_in_an_ellipsis(self):
        from sharever_connect.overlays import ElidedLabel
        window = self.window()
        window.resize(1360, 900)
        self.pump(2)
        window.views[0].ctx.hosting.worlds = tuple(replace(world, title="A world with a long name " * 6)
                                                   for world in window.ctx.hosting.worlds)
        window.search_field.setText("long name")
        self.pump(3)
        lines = [w for w in window.search_panel.list.findChildren(ElidedLabel) if w.isVisible()]
        self.assertTrue(lines)
        for line in lines:
            self.assertLessEqual(line.fontMetrics().horizontalAdvance(line.text()), line.width() + 1)
            if line.text() != line.full:
                self.assertTrue(line.text().endswith("…"))
        self.assertTrue(any(line.text() != line.full for line in lines), "the long name is shortened")


def w_is_eyebrow(page, text):
    return any(w.text() == text and w.property("role") in ("eyebrow", "eyebrow-small")
               for w in page.findChildren(QLabel))


if __name__ == "__main__":
    unittest.main()


class IconSizeTests(unittest.TestCase):
    """build11 feedback: every icon was oversized. Mossort's sizes: a 16 px sidebar glyph, tiles at most 44 px with
    an 18 px glyph (16 px on smaller tiles), 14 px icons beside a button's words, 16 px on icon-only buttons."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_tiles_and_buttons(self):
        from sharever_connect.components import IconTile, button
        for asked, size, glyph in ((36, 36, 16), (40, 40, 16), (44, 44, 18), (52, 44, 18)):
            tile = IconTile("Play", asked)
            self.assertEqual((tile.width(), tile.glyph), (size, glyph), asked)
        self.assertEqual(button("Start", None, "primary", "Play").iconSize().height(), 14)
        self.assertEqual(button("", None, "ghost", "More").iconSize().toTuple(), (16, 16))
