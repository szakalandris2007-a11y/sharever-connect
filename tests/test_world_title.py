import unittest
from pathlib import Path
from types import SimpleNamespace

from sharever_connect.ark_worlds import World
from sharever_connect.views.state import HostingView

LOCAL, STUDIO = "a" * 32, "b" * 32


class WorldTitleTests(unittest.TestCase):
    def view(self, world):
        local = World(LOCAL, "TheIsland", "The Island", "C:/install")
        studio = World(STUDIO, "TheIsland", "Connect 030 Live Test", "C:/install", studio=True, managed_epoch=1)
        jobs = SimpleNamespace(worlds=(local,), evidence=SimpleNamespace(world=world),
                               engine=SimpleNamespace(worlds={LOCAL: local, STUDIO: studio}))
        return HostingView(jobs, None)

    def test_a_running_studio_world_shows_its_own_name(self):
        self.assertEqual(self.view(STUDIO).world_title(), "Connect 030 Live Test")
        self.assertEqual(self.view(LOCAL).world_title(), "The Island")
        self.assertEqual(self.view("c" * 32).world_title(), "Local world")
        self.assertEqual(self.view(None).world_title(), "")


class StudioStartTitleTests(unittest.TestCase):
    def start(self, existing, title):
        from contextlib import nullcontext
        from unittest.mock import MagicMock, patch

        from sharever_connect import ark_hosting
        from sharever_connect.ark_studio_config import Scope

        host = ark_hosting.ArkHosting.__new__(ark_hosting.ArkHosting)
        host.worlds = {} if existing is None else {STUDIO: existing}
        host.run, host.build_note = None, ""
        host.path = Path("C:/no-such-folder/worlds.json")
        launched = []
        host._launch = lambda world, *args, **kwargs: launched.append(world)
        host._need_idle = host.observe = host._emit = lambda *args, **kwargs: None
        host._superseded = lambda scope: False
        host.web_deleted = lambda world_id: False
        request = SimpleNamespace(preparation=SimpleNamespace(map_id="TheIsland"))
        scope = Scope("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", 3, 1)
        with patch.multiple(ark_hosting, windows_supported=lambda: True, check_install=MagicMock(),
                            uses_executable=lambda _: False, install_lock=lambda _: nullcontext(),
                            WorldConfigs=MagicMock(), StudioEngine=MagicMock(), build_note=lambda _: ""), \
                patch.object(ark_hosting.Start, "parse", return_value=request):
            host.start_studio("C:/install", scope, {}, title)
        return launched[0]

    def test_the_sites_world_name_titles_a_studio_world(self):
        existing = World(STUDIO, "TheIsland", "Sharever world", "C:/install", studio=True, managed_epoch=1)
        self.assertEqual(self.start(None, "Live Test").title, "Live Test")
        self.assertEqual(self.start(existing, "Renamed").title, "Renamed")
        renamed = World(STUDIO, "TheIsland", "Renamed", "C:/install", studio=True, managed_epoch=1)
        self.assertEqual(self.start(renamed, "Sharever world").title, "Renamed")  # no name sent: keep it
        self.assertEqual(self.start(None, "Sharever world").title, "Sharever world")


if __name__ == "__main__":
    unittest.main()
