"""Round 3 hero art: one switch for Home and Support, anchored right and bottom, scaled only up and never
stretched, clipped to the card, hidden on narrow cards. The default (version 4) is painted PNGs with their glow
and left fade in the file; the earlier SVG arts stay as options."""

import unittest
from unittest.mock import patch

from sharever_connect import hero_art
from tests.test_settings_crash import Base


def plain_card(colour, tolerance=3):
    """The card's own colour (#171415), give or take the dither."""
    return all(abs(a - b) <= tolerance for a, b in zip((colour.red(), colour.green(), colour.blue()),
                                                       (0x17, 0x14, 0x15)))


class HeroArtTests(Base):
    def setUp(self):
        super().setUp()
        hero_art._pictures.clear()

    def test_every_art_draws_for_both_pages(self):
        for art in ("ark", "dusk", "dusk1", "bighead"):
            for page in ("home", "support"):
                with self.subTest(art=art, page=page):
                    self.assertIsNotNone(hero_art.picture(art, page, 1180, 232, 1.0))
        for page in ("home", "support"):
            self.assertTrue(hero_art.renderer("dusk1", page).isValid())

    def test_the_painted_art_has_a_file_at_every_scale(self):
        for page in ("home", "support"):
            for art in hero_art.PAINTED:
                for scale in hero_art.PNG_SCALES:
                    path = hero_art.HERO_PNGS / f"art-{page}-{art}@{scale:g}x.png"
                    self.assertTrue(path.is_file(), path.name)

    def test_the_file_is_picked_at_or_above_the_size_needed(self):
        self.assertTrue(hero_art.png_path("dusk", "home", 1.0).name.endswith("@1x.png"))
        self.assertTrue(hero_art.png_path("dusk", "home", 1.25).name.endswith("@1.5x.png"))
        self.assertTrue(hero_art.png_path("dusk", "home", 1.5).name.endswith("@1.5x.png"))
        self.assertTrue(hero_art.png_path("dusk", "home", 2.2).name.endswith("@3x.png"))
        self.assertTrue(hero_art.png_path("dusk", "home", 4.0).name.endswith("@3x.png"), "the largest")
        self.assertIsNone(hero_art.png_path("dusk1", "home", 1.0), "the SVG arts have no files")

    def test_a_file_is_used_one_to_one_or_scaled_down_never_up(self):
        loaded = []
        real = hero_art.painted_image

        def spy(art, page, width, height):
            loaded.append((hero_art.png_path(art, page, height / hero_art.BASE_HEIGHT).name, width, height))
            return real(art, page, width, height)

        with patch.object(hero_art, "painted_image", spy):
            hero_art.picture("dusk", "home", 1180, 232, 1.5)
            hero_art.picture("dusk", "home", 1180, 300, 1.5)
        self.assertEqual(loaded[0], ("art-home-dusk@1.5x.png", 1050, 348))
        name, width, height = loaded[1]
        self.assertEqual(name, "art-home-dusk@2x.png")
        self.assertLessEqual(height, 464)

    def test_narrow_cards_and_the_current_art_draw_nothing_here(self):
        self.assertIsNone(hero_art.picture("dusk", "home", 819, 232, 1.0))
        self.assertIsNone(hero_art.picture("current", "home", 1180, 232, 1.0))

    def test_the_left_of_the_art_fades_into_the_card_and_its_right_shows_the_art(self):
        for art in ("ark", "dusk", "dusk1"):
            with self.subTest(art):
                image = hero_art.picture(art, "support", 1180, 232, 1.0).toImage()
                art_left = 1180 - 700
                self.assertTrue(plain_card(image.pixelColor(art_left - 40, 200), 12), "the card left of the art")
                self.assertFalse(plain_card(image.pixelColor(1180 - 120, 200), 12), "the art at the right")

    def test_a_taller_card_scales_the_art_up_keeping_its_shape(self):
        tall = hero_art.picture("dusk1", "home", 1600, 348, 1.0).toImage()
        art_left = round(1600 - 700 * 348 / 232)
        self.assertTrue(plain_card(tall.pixelColor(art_left - 4, 340)))
        self.assertFalse(plain_card(tall.pixelColor(1600 - 40, 345)))

    def test_drawn_once_per_size(self):
        first = hero_art.picture("dusk", "home", 1180, 232, 1.0)
        self.assertIs(hero_art.picture("dusk", "home", 1180, 232, 1.0), first)

    def test_the_painted_art_fills_a_shorter_card_whole(self):
        # Support's card is 196 px: the picture shrinks to it, so its top (the heart) is never cut off.
        loaded = []
        real = hero_art.painted_image

        def spy(art, page, width, height):
            loaded.append((width, height))
            return real(art, page, width, height)

        with patch.object(hero_art, "painted_image", spy):
            self.assertIsNotNone(hero_art.picture("ark", "support", 1000, 196, 1.0))
        self.assertEqual(loaded, [(round(700 * 196 / 232), 196)])

    def test_the_switch_defaults_to_the_ark_art(self):
        self.assertIn(hero_art.ART, hero_art.ARTS)
        self.assertEqual(hero_art.ART, "ark")
        self.assertEqual(hero_art.PAINTED, ("ark", "dusk"))


if __name__ == "__main__":
    unittest.main()
