"""The open-source rows in Settings > About: links, and the bundled license texts."""

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QPushButton

from sharever_connect.components import SettingRow, apply_theme
from sharever_connect.device_protocol import AGENT_VERSION
from sharever_connect.views import settings, support
from sharever_connect.views.common import SETTINGS, SUPPORT

TITLES = ["Source code", "Support Sharever", "Open-source licenses"]


class LicenseResolverTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_a_folder_is_found(self):
        (self.root / "Third-party licenses").mkdir()
        self.assertEqual(settings.find_licenses([self.root]), self.root / "Third-party licenses")

    def test_a_plain_licenses_folder_is_found(self):
        (self.root / "licenses").mkdir()
        self.assertEqual(settings.find_licenses([self.root]), self.root / "licenses")

    def test_a_notices_file_is_found(self):
        for name in settings.LICENSE_FILES:
            with self.subTest(name=name):
                path = self.root / name
                path.write_text("MIT", encoding="utf-8")
                self.assertEqual(settings.find_licenses([self.root]), path)
                path.unlink()

    def test_a_folder_wins_over_a_file_in_any_root(self):
        other = self.root / "other"
        other.mkdir()
        (self.root / "THIRD_PARTY_NOTICES.txt").write_text("x", encoding="utf-8")
        (other / "licenses").mkdir()
        self.assertEqual(settings.find_licenses([self.root, other]), other / "licenses")

    def test_a_file_named_like_the_folder_is_not_a_folder(self):
        (self.root / "licenses").write_text("x", encoding="utf-8")
        self.assertIsNone(settings.find_licenses([self.root]))

    def test_missing_is_none_and_never_raises(self):
        self.assertIsNone(settings.find_licenses([self.root]))
        self.assertIsNone(settings.find_licenses([self.root / "gone", "\0bad"]))
        with patch.object(settings, "license_roots", side_effect=OSError("no")):
            self.assertIsNone(settings.find_licenses())

    def test_roots_are_next_to_the_installed_app(self):
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "executable", str(self.root / "Sharever Connect.exe")):
            self.assertEqual(settings.license_roots(), [self.root.resolve()])

    def test_development_finds_the_repository_texts(self):
        found = settings.find_licenses()
        self.assertIsNotNone(found)
        self.assertEqual(found.name, "Third-party licenses")
        self.assertTrue((found / "GPL-3.0.txt").is_file())

    def test_open_uses_a_local_file_url_and_never_raises(self):
        folder = self.root / "licenses"
        with patch("sharever_connect.views.settings.QDesktopServices.openUrl", return_value=True) as opened:
            self.assertTrue(settings.open_licenses(folder))
        url = opened.call_args.args[0]
        self.assertTrue(url.isLocalFile())
        self.assertEqual(Path(url.toLocalFile()), folder)
        self.assertFalse(settings.open_licenses(None))
        with patch("sharever_connect.views.settings.QDesktopServices.openUrl", side_effect=RuntimeError("x")):
            self.assertFalse(settings.open_licenses(folder))


class OpenSourceRowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def test_urls_come_from_the_support_page(self):
        self.assertEqual(support.SOURCE_URL, "https://github.com/szakalandris2007-a11y/sharever-connect")
        self.assertEqual(support.SUPPORT_LINKS["github"], "https://github.com/sponsors/szakalandris2007-a11y")
        self.assertIs(settings.SOURCE_URL, support.SOURCE_URL)
        self.assertIs(settings.SUPPORT_LINKS, support.SUPPORT_LINKS)

    def test_rows_open_the_exact_urls(self):
        opened = []
        rows = settings.open_source_rows(opened.append, licenses=Path("."))
        self.assertEqual([row.title.text() for row in rows], TITLES)
        self.assertEqual(rows[0].detail.text(), f"Free software under GPL-3.0 · Version {AGENT_VERSION} · © 2026 Sharever")
        self.assertEqual(rows[1].detail.text(), "Sponsoring is a thank-you only. Everyone gets the same Sharever.")
        rows[0].button.click()
        rows[1].button.click()
        self.assertEqual(opened, [support.SOURCE_URL, support.SUPPORT_LINKS["github"]])

    def test_license_row_opens_what_was_found(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "licenses"
            folder.mkdir()
            rows = settings.open_source_rows(lambda url: None, licenses=folder)
            notices = rows[2]
            self.assertTrue(notices.isEnabled())
            with patch("sharever_connect.views.settings.QDesktopServices.openUrl", return_value=True) as opened:
                notices.button.click()
            self.assertEqual(Path(opened.call_args.args[0].toLocalFile()), folder)

    def test_missing_license_texts_leave_the_row_disabled(self):
        with patch.object(settings, "find_licenses", return_value=None):
            rows = settings.open_source_rows(lambda url: None)
        notices = rows[2]
        self.assertFalse(notices.isEnabled())
        self.assertFalse(notices.button.isEnabled())
        self.assertEqual(notices.toolTip(), "License texts weren’t found in this install. Reinstall Connect to get them back, or read them on GitHub.")
        with patch("sharever_connect.views.settings.QDesktopServices.openUrl") as opened:
            notices.button.click()  # disabled: nothing happens
        opened.assert_not_called()


class PageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        apply_theme(cls.app)

    def make(self):
        from tests.test_ui import IDLE, ScreenTests
        self.screens = ScreenTests("run")
        self.screens.app = self.app
        self.addCleanup(self.screens.doCleanups)
        window = self.screens.make(IDLE)
        window.guide.close_guide()
        from sharever_connect.views.common import SETTINGS as page
        window.views[page].resize(1200, 3600)
        for group in window.views[page].groups.values():   # round 2: the groups start closed
            group.set_expanded(True, animate=False)
        return window

    def check(self, page, rows):
        self.assertEqual([row.title.text() for row in rows], TITLES)
        for row in rows:
            self.assertTrue(row.isVisibleTo(page))
        with patch("sharever_connect.views.settings.QDesktopServices.openUrl", return_value=True) as opened:
            rows[0].button.click()
            rows[1].button.click()
        self.assertEqual([call.args[0].toString() for call in opened.call_args_list],
                         [support.SOURCE_URL, support.SUPPORT_LINKS["github"]])

    def test_settings_about_has_the_rows(self):
        window = self.make()
        page = window.views[SETTINGS]
        window.open_view(SETTINGS)
        page.open_section("privacy", open_groups=False)   # Remove Connect has its own card since 20 Dec
        self.check(page, page.open_source)

    def test_about_keeps_its_order(self):
        window = self.make()
        page = window.views[SETTINGS]
        titles = [row.title.text() for row in page.groups["About"].rows]
        start = titles.index("Source code")
        self.assertEqual(titles[start - 1], "Diagnostics")   # build13 plan: Privacy and data starts with it
        self.assertEqual(titles[start:start + 3], TITLES)

    def test_about_titles_are_not_repeated(self):
        window = self.make()
        page = window.views[SETTINGS]
        page.open_section("privacy", open_groups=False)
        rows = [row for row in page.findChildren(SettingRow) if row.isVisibleTo(page)]
        titles = [row.title.text() for row in rows]
        self.assertEqual(titles.count("Support Sharever"), 1)  # the GitHub Sponsors row
        self.assertNotIn("All ways to support", titles)   # Support Sharever is under Help & more (0.3.9)

    def test_support_page_is_unchanged(self):
        window = self.make()
        self.assertFalse(hasattr(window.views[SUPPORT], "open_source"))


if __name__ == "__main__":
    unittest.main()
