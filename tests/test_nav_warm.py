"""The sidebar's icons are drawn ahead in their resting tones: a page change draws no SVG in its first frame
(the fade into Worlds once took 22.6 ms, Home's and Worlds' icons drawn cold inside it)."""
import unittest
from unittest.mock import patch

from sharever_connect import components, theme
from sharever_connect.views.common import HOME, WORLDS
from tests import test_shell_motion, test_ui


class NavWarmTests(test_shell_motion.ShellMotionTests):
    locals().update({n: None for n in dir(test_shell_motion.ShellMotionTests) if n.startswith("test_")})

    def test_a_page_change_draws_no_nav_icon_cold(self):
        theme._filled.clear()   # as on a fresh start: nothing drawn yet
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.show()
        self.addCleanup(window.hide)
        window.open_view(HOME)
        window.page_enter.tween.finish()
        self.pump(6)
        drawn = []
        real = theme.filled_pixmap

        def spy(name, tone, size, ratio=2.0):
            before = len(theme._filled)
            picture = real(name, tone, size, ratio)
            if len(theme._filled) != before:
                drawn.append((name, size))   # a page's own small icon may have the same name
            return picture

        with patch.object(theme, "filled_pixmap", spy):
            window.open_view(WORLDS)
            self.app.processEvents()
        nav = {(button.icon_name, button.ICON) for button in window.findChildren(components.NavButton)}
        self.assertTrue(nav)
        self.assertEqual([each for each in drawn if each in nav], [])

    def test_a_hover_draws_at_most_nine_tones_of_an_icon(self):
        self.assertEqual(components.HOVER_STEPS, 8)


if __name__ == "__main__":
    unittest.main()
