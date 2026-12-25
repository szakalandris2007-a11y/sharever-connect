"""Round 3 design call: the hero words sit on a scrim baked into the card's picture, and every line of them
keeps at least 4.5:1 against the brightest pixel under its letters, at 827, 975 and 1180 px cards."""

import unittest

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from sharever_connect import components, hero_art
from sharever_connect.views import support, welcome

WIDTHS = (827, 975, 1180)


def luminance(rgb):
    def channel(value):
        value /= 255
        return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def ratio(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def worst_contrast(label, background, origin):
    """The lowest contrast between the label's letters and the brightest card pixel under any of them."""
    size = label.size()
    letters = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    letters.fill(Qt.GlobalColor.transparent)
    painter = QPainter(letters)
    label.render(painter, QPoint(0, 0), renderFlags=label.RenderFlag.DrawChildren)
    painter.end()
    from collections import Counter
    solid, covered = Counter(), []
    for y in range(size.height()):
        for x in range(size.width()):
            pixel = letters.pixelColor(x, y)
            if pixel.alpha() == 0:
                continue
            if pixel.alpha() >= 200:
                solid[pixel.rgba()] += 1
            if pixel.alpha() >= 128:
                covered.append((x, y, pixel.rgba()))
    if not solid:
        return None
    ink = QColor.fromRgba(solid.most_common(1)[0][0])   # the letters' colour (an emoji has its own colours)
    near = lambda rgba: max(abs(a - b) for a, b in zip(QColor.fromRgba(rgba).getRgb(), ink.getRgb())) <= 24
    under = [background.pixelColor(origin.x() + x, origin.y() + y) for x, y, rgba in covered if near(rgba)]
    if not under:
        return None
    worst = 99.0
    for bg in under:
        # The text as drawn over this pixel (its own alpha, e.g. white at 90 %).
        a = ink.alphaF()
        mixed = tuple(round(c * a + d * (1 - a)) for c, d in zip(ink.getRgb()[:3], bg.getRgb()[:3]))
        worst = min(worst, ratio(mixed, bg.getRgb()[:3]))
    return worst


class HeroContrastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        components.apply_theme(cls.app)

    def setUp(self):
        if hero_art.ART not in hero_art.PAINTED:
            self.skipTest("the painted art is not on")

    def check(self, card, labels, page, text_right):
        background = hero_art.picture(hero_art.ART, page, card.width(), card.height(), 1.0, text_right)
        self.assertIsNotNone(background, f"{page} {card.width()}: no picture")
        image = background.toImage()
        for label in labels:
            if not label.isVisible() or not label.text():
                continue
            origin = label.mapTo(card, QPoint(0, 0))
            worst = worst_contrast(label, image, origin)
            self.assertIsNotNone(worst)
            self.assertGreaterEqual(worst, 4.5, f"{page} card {card.width()} px: {label.text()[:40]!r} "
                                                f"is {worst:.2f}:1 at its worst pixel")

    def test_home(self):
        hero = welcome.WelcomeHero(None, lambda: None, lambda: None)
        hero.show()
        try:
            for width in WIDTHS:
                hero.resize(width, hero.heightForWidth(width) if hero.hasHeightForWidth() else hero.sizeHint().height())
                self.app.processEvents()
                self.assertEqual(hero.card.width(), width)
                self.assertTrue(hero.card.art_shown)
                labels = [hero.eyebrow, hero.title, hero.line, hero.note]
                self.check(hero.card, labels, "home", welcome.TEXT_RIGHT)
        finally:
            hero.hide()

    def test_support(self):
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(0, 0, 0, 0)
        view = support.SupportView(None)
        layout.addWidget(view)
        holder.show()
        try:
            for width in WIDTHS:
                holder.resize(width + 2 * 48, 1000)
                self.app.processEvents()
                card = view.hero
                margins = card.layout().contentsMargins()
                labels = [w for w in card.findChildren(QLabel) if w.text() and w.objectName() != "hint"]   # it has a ground
                self.check(card, labels, "support", margins.left() + card.text.width())
        finally:
            holder.hide()

    def test_the_note_is_white_not_muted(self):
        hero = welcome.WelcomeHero(None, lambda: None, lambda: None)
        hero.show()
        hero.resize(975, 300)
        self.app.processEvents()
        colour = hero.note.palette().color(hero.note.foregroundRole())
        letters = QImage(hero.note.size(), QImage.Format.Format_ARGB32_Premultiplied)
        letters.fill(Qt.GlobalColor.transparent)
        painter = QPainter(letters)
        hero.note.render(painter, QPoint(0, 0), renderFlags=hero.note.RenderFlag.DrawChildren)
        painter.end()
        solid = [letters.pixelColor(x, y) for y in range(letters.height()) for x in range(letters.width())
                 if letters.pixelColor(x, y).alpha() >= 225]
        self.assertTrue(solid)
        self.assertGreaterEqual(min(c.red() for c in solid[:50]), 250, colour.name())
        hero.hide()


if __name__ == "__main__":
    unittest.main()
