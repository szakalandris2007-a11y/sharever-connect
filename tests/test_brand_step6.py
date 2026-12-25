"""Mossort step 6: the Sharever icon drawn for each size, the .ico built from those drawings, the top bar's
logo, and the review points folded in (Running tag, Right now, the title bar switch, About)."""

import struct
import sys
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QLabel, QWidget

from sharever_connect import brand, title_bar
from sharever_connect.local import valid_preference
from sharever_connect.views.common import HOME, HOSTING, SETTINGS, SUPPORT, WORLDS
from tests import test_ui

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "sharever_connect" / "assets"


def ico_entries(path):
    data = path.read_bytes()
    _, kind, count = struct.unpack_from("<HHH", data, 0)
    sizes = []
    for index in range(count):
        width = struct.unpack_from("<B", data, 6 + 16 * index)[0]
        sizes.append(width or 256)
    return kind, sizes


class BrandTests(test_ui.ScreenTests):
    def test_each_size_comes_from_its_own_drawing(self):
        self.assertEqual([brand.drawing_for(size) for size in (16, 20, 24)], [brand.TINY] * 3)
        self.assertEqual([brand.drawing_for(size) for size in (32, 40)], [brand.SMALL] * 2)
        self.assertEqual([brand.drawing_for(size) for size in (44, 48, 64, 128, 256)], [brand.LARGE] * 5)
        for name in (brand.LARGE, brand.SMALL, brand.TINY, "sharever-mark-flat.svg"):
            text = (ASSETS / name).read_text(encoding="utf-8")
            self.assertIn('viewBox="0 0 256 256"', text)
            self.assertIn('aria-label="Sharever"', text)

    def test_the_ico_has_every_size_and_each_is_drawn_not_scaled(self):
        kind, sizes = ico_entries(ASSETS / "sharever.ico")
        self.assertEqual(kind, 1)
        self.assertEqual(sizes, list(brand.ICO_SIZES))
        from PySide6.QtGui import QIcon
        icon = QIcon(str(ASSETS / "sharever.ico"))
        for size in brand.ICO_SIZES:
            from_ico = icon.pixmap(size, size).toImage().convertToFormat(QImage.Format.Format_ARGB32)
            drawn = brand.render(size).convertToFormat(QImage.Format.Format_ARGB32)
            self.assertEqual(from_ico.size(), drawn.size(), size)
            centre = size // 2
            self.assertEqual(from_ico.pixelColor(centre, centre).name(), drawn.pixelColor(centre, centre).name(), size)

    def test_the_large_icon_is_cut_to_its_tile(self):
        image = brand.render(256)
        # Nothing shows outside the rounded tile; the tile and its red layers inside it stay.
        self.assertEqual(image.pixelColor(2, 253).alpha(), 0)
        self.assertEqual(image.pixelColor(253, 253).alpha(), 0)
        self.assertEqual(image.pixelColor(128, 240).alpha(), 255)
        self.assertGreater(image.pixelColor(128, 96).red(), image.pixelColor(128, 96).blue())   # the top layer
        self.assertNotIn("wave", (brand.ASSETS / brand.LARGE).read_text(encoding="utf-8").lower())
        self.assertEqual(image.pixelColor(30, 30).alpha(), 255)

    def test_the_top_bar_shows_the_icon_at_44(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        logo = window.logo
        self.assertEqual((logo.width(), logo.height()), (44, 44))
        pixmap = logo.pixmap()
        self.assertEqual(round(pixmap.width() / pixmap.devicePixelRatio()), 44)
        self.assertEqual(logo.accessibleName(), "Sharever")
        self.assertEqual((window.wordmark.text(), window.badge.text()), ("sharever.", "Connect"))

    def test_the_tray_icon_keeps_its_dot_at_every_size(self):
        from sharever_connect.window import TRAY_SIZES, tray_icon
        icon = tray_icon(self.make(test_ui.IDLE).app_icon, "success")
        for size in TRAY_SIZES:
            image = icon.pixmap(size, size).toImage()
            self.assertEqual(image.width(), size)
            dot = image.pixelColor(round(25 * size / 32), round(25 * size / 32))
            self.assertGreater(dot.green(), dot.red(), size)

    # Review points folded into step 6 ---------------------------------------------------------
    def test_a_running_worlds_card_says_running(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        for _ in range(6):
            self.app.processEvents()
        card = view.rows_by_key()[window.views[HOSTING].running_key()]
        self.assertEqual(card.tag.text.text(), "Running")   # short beside the name; the line under it says where

    def test_cards_of_a_line_share_its_height(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        for _ in range(10):
            self.app.processEvents()
        cards = list(view.rows_by_key().values())
        self.assertGreaterEqual(len(cards), 2)
        self.assertEqual(cards[0].y(), cards[1].y())
        self.assertEqual(cards[0].height(), cards[1].height())
        self.assertEqual(cards[0].action.mapTo(cards[0], cards[0].action.rect().bottomLeft()).y(),
                         cards[1].action.mapTo(cards[1], cards[1].action.rect().bottomLeft()).y())

    def test_right_now_always_has_status_and_latest_save(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        page = window.views[HOSTING]
        other = next(k for k in view.rows_by_key() if k != page.running_key())
        view.select(other)
        # Round 2: the latest save is one of the quick facts, always there.
        tiles = {w.property("quickFact"): w.text() for w in page.overview.findChildren(QLabel)
                 if w.property("quickFact")}
        self.assertEqual(list(tiles), ["People", "Saves", "Mods", "Settings"])
        self.assertTrue(page.state.text.text(), "the header says how it is")
        self.assertTrue(tiles["Saves"])
        self.assertLessEqual(page.why.maximumWidth(), 420)   # round 3 banner: one short line under the buttons

    def test_start_hugs_its_words_over_a_wider_reason(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        window.resize(1360, 900)
        window.show()
        self.addCleanup(window.hide)
        view = window.views[WORLDS]
        window.open_view(WORLDS)
        page = window.views[HOSTING]
        view.select(next(k for k in view.rows_by_key() if k != page.running_key()))
        for _ in range(8):
            self.app.processEvents()
        self.assertFalse(page.why.isHidden())
        self.assertLess(page.main.width(), 200)
        self.assertLessEqual(abs(page.main.width() - page.main.sizeHint().width()), 2)
        left = lambda widget: widget.mapTo(page, widget.rect().topLeft()).x()
        # 0.5.6: a low banner, the button at its right and the reason under the world's name.
        self.assertGreater(left(page.main), left(page.why) + page.why.width())
        self.assertLessEqual(abs(left(page.why) - left(page.title)), 1)
        self.assertLessEqual(page.banner.height(), 130)
        window.resize(900, 640)   # both still fit: beside, so the banner stays low
        for _ in range(8):
            self.app.processEvents()
        self.assertGreater(left(page.main), left(page.why) + page.why.width())
        self.assertLessEqual(page.banner.height(), 130)
        window.resize(780, 600)   # narrower: under the words again
        for _ in range(8):
            self.app.processEvents()
        self.assertLessEqual(abs(left(page.actions) - left(page.title)), 1)

    def test_the_new_title_bar_is_a_settings_switch_from_the_next_start(self):
        self.assertTrue(valid_preference("custom_title_bar", True))
        with patch.dict("os.environ", {"SHAREVER_TITLE_BAR": ""}):
            self.assertFalse(title_bar.wanted(False))
        if sys.platform == "win32":
            self.assertTrue(title_bar.wanted(True))
            window = self.make(test_ui.IDLE)
            settings = window.views[SETTINGS]
            self.assertFalse(settings.title_bar.isChecked())
            settings.title_bar.setChecked(True)
            self.assertTrue(window.ui.custom_title_bar)
            self.assertIsNone(window.title_frame)   # applies the next time Connect starts

    def test_about_is_short_and_personal(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        texts = " ".join(w.text() for w in window.views[SUPPORT].findChildren(QLabel))
        self.assertNotIn("BEHIND THE MACHINE", texts)
        from sharever_connect.components import Dialog
        with patch.object(Dialog, "exec", return_value=0):
            window.show_about()
        about = " ".join(w.text() for w in window.about_dialog.findChildren(QLabel))
        # build13 feedback (the owner): version, made by one person with a lot of help from AI, free forever, open
        # source, and one button for the source and licenses.
        self.assertIn("Sharever Connect", about)
        self.assertIn("one person, with a lot of help from AI", about)
        self.assertIn("Free forever and open source (GPL-3.0)", about)
        self.assertEqual(window.about_dialog.source.text(), "Source and licenses")

    def test_home_pill_words_are_white_and_the_bar_has_the_play_icon(self):
        window = self.make(test_ui.LIVE)
        window.guide.close_guide()
        source = (ROOT / "sharever_connect" / "components.py").read_text(encoding="utf-8")
        self.assertIn('QLabel[role="pill"][big="true"] {{ font-size: 15px; color: {c[\'text\']}; }}', source)
        home = window.views[HOME]
        window.open_view(HOME)
        for _ in range(6):
            self.app.processEvents()
        # Round 2: no world rows on Home; the running world's slim bar carries the play button.
        # 0.5.6: it is on the big card.
        self.assertTrue(home.again.isVisibleTo(home))
        self.assertEqual(home.again.card.go.text(), "Join")
        self.assertFalse(home.again.card.go.icon().isNull())
        self.assertFalse(home.welcome.start.icon().isNull())


for _name in dir(test_ui.ScreenTests):
    if _name.startswith("test_") and _name not in BrandTests.__dict__:
        setattr(BrandTests, _name, None)
