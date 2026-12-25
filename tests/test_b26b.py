"""build26b: a mod that Steam has finished says Installing (not a frozen download %), and a view with its own
render() no longer breaks the settings slide that takes its picture."""
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sharever_connect import components
from sharever_connect.server_preparation import Progress
from sharever_connect.views.common import SETTINGS
from tests import test_get_all_ready, test_ui
from tests.test_mods_page import PRIMAL


class InstallingEngine(test_get_all_ready.Engine):
    """Steam is done and the install is held: the report says Installing, as ark_workshop.acquire does."""

    def install(self, number, cancel, report, progress=None, keep=True):
        report(Progress("Downloading", detail=number))
        report(Progress("Installing", detail=number))
        return super().install(number, cancel, report, progress, keep)


class Installing(test_get_all_ready.Case):
    locals().update({n: None for n in dir(test_get_all_ready.Case) if n.startswith("test_")})

    def setUp(self):
        super().setUp()
        engine = InstallingEngine(present=self.engine.present)
        engine.gates[PRIMAL.id] = threading.Event()
        self.engine = engine
        self.model.engine = engine

    def test_the_job_says_installing_once_steam_is_done_and_a_new_mod_starts_fresh(self):
        self.assertTrue(self.model.download_list("list:x", (PRIMAL.id,), "Pack"))
        self.settle(lambda: self.model.job is not None and self.model.job.installing)
        job = self.model.job
        job.next_mod(1, "Next")
        self.assertFalse(job.installing, "the next mod starts as a download again")
        self.engine.gates[PRIMAL.id].set()

    def test_the_words_say_installing_not_a_download_percent(self):
        from sharever_connect.views import mods, mods_get_all, mods_ready
        # build27: the phases took the place of the flag; what the player sees is what is held here
        screen, bar = self.open()
        bar.start_button.click()
        self.settle(lambda: self.model.job is not None and self.model.job.installing)
        self.model.changed.emit()
        job = self.model.job
        self.assertEqual(self.status(screen, PRIMAL), "Installing")
        self.assertTrue(bar.line.text().startswith("Installing · 1 of 2"), bar.line.text())
        states = SimpleNamespace(job=job, error="")
        self.assertEqual(mods.mod_state_text(SimpleNamespace(id=PRIMAL.id, state="missing", size=1), states),
                         "Installing")
        ready = SimpleNamespace(kind=mods_ready.GETTING, job=job, steps=())
        self.assertTrue(mods_ready.card_words(ready)[2].startswith("Installing · 1 of 2"))
        self.assertIsInstance(bar, mods_get_all.GetAll)
        self.engine.gates[PRIMAL.id].set()


class SlideWithAShadowingView(test_ui.ScreenTests):
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def window(self):
        window = self.make(test_ui.IDLE)
        window.guide.close_guide()
        window.tour.hide()
        window.resize(1360, 900)
        window.show()
        for _ in range(6):
            self.app.processEvents()
        window.open_view(SETTINGS)
        for _ in range(6):
            self.app.processEvents()
        return window

    def test_a_page_whose_ancestor_has_its_own_render_still_slides(self):
        window = self.window()
        view = window.views[SETTINGS]
        key = next(iter(view.section_pages))
        with patch.object(type(view), "render", lambda self: None, create=True):
            view.open_section(key)   # ModsView.render() shadowed QWidget.render: TypeError in build26
        self.assertIs(view.pages.currentWidget(), view.section_pages[key])

    def test_a_slide_that_cannot_be_taken_is_left_out_and_the_click_still_works(self):
        window = self.window()
        view = window.views[SETTINGS]
        key = next(iter(view.section_pages))
        with patch.object(components.SwapSlide, "capture", side_effect=TypeError("boom")):
            view.open_section(key)
        self.assertIs(view.pages.currentWidget(), view.section_pages[key])


if __name__ == "__main__":
    unittest.main()
