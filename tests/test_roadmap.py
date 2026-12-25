"""Home's roadmap (build13 plan, redrawn 20 and 22 Dec): Games, Features and Community from one local file; the
games tab names only the four candidates the owner picked, as vote tiles; the card folds like every foldable card."""
import json
import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from sharever_connect import roadmap_data
from sharever_connect.views.roadmap import RoadmapCard


class RoadmapDataTests(unittest.TestCase):
    def test_the_bundled_file(self):
        data = roadmap_data.load()
        self.assertEqual(list(data), ["games", "features", "community"])
        self.assertTrue(all(data[part] for part in data))
        games = [item.title for item in data["games"] if item.status == "candidate"]
        self.assertEqual(games, ["Minecraft", "Valheim", "Palworld", "Terraria"],
                         "the owner's four candidates (20 Dec), nothing else named")
        self.assertTrue(all(item.icon for part in data for item in data[part]))

    def test_the_same_words_as_the_websites_roadmap(self):
        """21 Dec: the app and sharever.app show one roadmap, word for word, in three stages."""
        data = roadmap_data.load()
        stage = {"available": "today", "done": "today", "next": "now", "planned": "later"}
        found = {}
        for part in data:
            for item in data[part]:
                if item.status != "candidate":
                    found.setdefault(stage[item.status], []).append(item.title)
        self.assertEqual(found["today"], [
            "ARK worlds (Steam) on your own PCs", "Friends join, no port forwarding",
            "Worlds, friends and crews, all in one app", "Sign in with just a name, right in the app",
            "Your crew carries a world on from the latest save", "Workshop mod search and per-mod settings",
            "Settings profiles and import (ZIP or INI)", "Saves, backups and Recently deleted", "Appear offline",
            "Quick help in the app, with an AI helper", "Send a problem report from the app",
            "Open source (GPL-3.0)", "A Mods page with mod lists you can share and follow",
            "Leaving offers to send your newest save or keep a copy", "Mod downloads show progress and time left",
            "Suggestions", "Vote for the next games, in the app"])   # no Discord server yet: it waits under Later
        self.assertNotIn("now", found)   # 0.5.3 brings both that were being built
        self.assertEqual(found["later"], ["Any LAN game together", "ARK from the Epic Games Store",
                                          "Easy settings for more mods, added over time",
                                          "Send your own files to friends, PC to PC (whole worlds too)",
                                          "A Sharever Discord server"])
        self.assertEqual(roadmap_data.load_headings()["candidates"],
                         "Next, by your vote: Minecraft, Valheim, Palworld, Terraria, with their own servers and mods")
        # The pills (21 Dec, the owner): Available, Building, Planned; never "Later".
        self.assertEqual(roadmap_data.STATUSES["next"], "Building")
        self.assertEqual(roadmap_data.STATUSES["planned"], "Planned")
        self.assertNotIn("Later", roadmap_data.STATUSES.values())

    def test_every_item_shows_a_few_words_and_an_icon(self):
        """21 Dec, the owner: "more visuals, less text": at most five words on screen, the website's title kept."""
        for part, items in roadmap_data.load().items():
            for item in items:
                self.assertLessEqual(len(item.label.split()), 5, item.label)
                self.assertTrue(item.icon, item.title)
        lan = next(i for i in roadmap_data.load()["games"] if i.title == "Any LAN game together")
        self.assertEqual((lan.label, lan.line), ("Any LAN game", "Virtual LAN for co-op games"))

    def test_malformed_items_are_left_out(self):
        data = roadmap_data.parse({"games": [{"title": "A", "status": "soon"}, {"status": "planned"}, "x",
                                             {"title": "  B  ", "status": "planned", "line": 5}],
                                   "features": "nope"})
        self.assertEqual(data["games"], (roadmap_data.Item("B", "", "planned", "game"),))
        self.assertEqual(data["features"], ())

    def test_a_broken_file_gives_empty_lists(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roadmap.json"
            path.write_text("{", encoding="utf-8")
            self.assertEqual(roadmap_data.load(path), {"games": (), "features": (), "community": ()})


class RoadmapCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_three_tabs_and_no_votes(self):
        card = RoadmapCard()
        self.addCleanup(card.deleteLater)
        self.assertEqual([b.text() for b in card.tabs.tabs.values()], ["Games", "Features", "Community"])
        self.assertEqual(card.current, "games")
        card.tabs.tabs["community"].click()
        self.assertIs(card.pages.currentWidget(), card.parts["community"])
        names = [b.text().lower() for b in card.findChildren(QPushButton)]
        self.assertFalse([n for n in names if "vote" in n or "upvote" in n], "voting stays hidden")
        texts = " ".join(w.text() for w in card.findChildren(QLabel))
        self.assertIn("Minecraft", texts)
        self.assertIn("Your pick? Tell me on Discord", texts)
        # Features: a tile per item (icon and a few words) under each stage's pill, no dot-separated lines.
        from sharever_connect.components import Pill
        from sharever_connect.views.roadmap import ItemTile
        features = card.parts["features"]
        pills = [p.text.text() for p in features.findChildren(Pill)]
        self.assertEqual(pills, ["Planned", "Available"], "what is coming first; a stage with nothing in it has no pill")
        tiles = features.findChildren(ItemTile)
        self.assertEqual(len(tiles), len(roadmap_data.load()["features"]))
        self.assertTrue(all(t.icon.pixmap() is not None and t.words.text() for t in tiles))
        self.assertFalse([w.text() for w in features.findChildren(QLabel) if " · " in w.text()])
        files = next(t for t in tiles if t.item.title.startswith("Send your own files"))
        self.assertIn("Send your own files to friends, PC to PC (whole worlds too)", files.toolTip())
        every = " ".join(w.text() for w in card.findChildren(QLabel)) + " ".join(
            p.text.text() for p in card.findChildren(Pill))
        self.assertNotIn("Later", every)

    def test_every_game_shows_its_name_at_any_width_votes_or_not(self):
        # 21 Dec: in a narrow card the names vanished and only the icons stayed.
        for width in (380, 480, 700):
            card = RoadmapCard()
            self.addCleanup(card.deleteLater)
            from PySide6.QtWidgets import QLayout
            card.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
            card.resize(width, 400)
            card.show()
            for _ in range(4):
                self.app.processEvents()
            for title, tile in card.tiles.items():
                self.assertGreater(tile.title_label.width(), 40, (width, title))
                self.assertTrue(tile.title_label.shown_text().startswith(title[:3]), (width, title))
            card.hide()

    def test_two_a_line_when_wide_one_when_narrow(self):
        from sharever_connect.views.roadmap import ItemTile
        card = RoadmapCard()
        self.addCleanup(card.deleteLater)
        card.show_part("features", animate=False)
        from PySide6.QtWidgets import QLayout
        card.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)   # a window this narrow, here
        for width, columns in ((700, 2), (380, 1)):
            card.resize(width, 600)
            card.show()
            self.app.processEvents()
            tiles = card.parts["features"].findChildren(ItemTile)
            for big in (True, False):   # what is to come stands on grounds of its own, a little closer together
                self.assertEqual(len({t.x() for t in tiles if t.big is big}), columns, (width, big))
        card.hide()

    def test_whats_coming_folds_like_every_foldable_card_and_this_pc_remembers(self):
        """22 Dec, the owner: it folds the usual way (FoldCard: the whole header, the chevron, Reveal), and the tabs
        live inside it."""
        from types import SimpleNamespace
        from sharever_connect.components import FoldCard
        from sharever_connect.local import Preferences, valid_preference
        card = RoadmapCard()   # no preferences: open, and nothing remembered
        self.addCleanup(card.deleteLater)
        self.assertIsInstance(card.fold, FoldCard)
        self.assertTrue(card.expanded)
        self.assertEqual(card.fold.title.text(), "What's coming")
        self.assertTrue(card.fold.body.isAncestorOf(card.tabs), "the tabs are inside the fold")
        self.assertTrue(card.fold.body.isAncestorOf(card.pages))
        card.fold.header.clicked.emit()
        self.assertFalse(card.expanded)
        card.fold.header.clicked.emit()
        self.assertTrue(card.expanded)

        class Ui(SimpleNamespace):
            def set(self, **values):
                self.__dict__.update(values)

        ui = Ui(roadmap_folded=False)
        card = RoadmapCard(ui=ui)
        self.addCleanup(card.deleteLater)
        self.assertTrue(card.expanded)
        card.fold.header.clicked.emit()
        self.assertTrue(ui.roadmap_folded, "folded on this PC")
        again = RoadmapCard(ui=ui)
        self.addCleanup(again.deleteLater)
        self.assertFalse(again.expanded, "remembered folded")
        self.assertEqual(again.fold.header.accessibleDescription(), "Closed")
        again.fold.header.clicked.emit()
        self.assertFalse(ui.roadmap_folded)
        self.assertFalse(Preferences().roadmap_folded)
        self.assertTrue(valid_preference("roadmap_folded", True))
        self.assertFalse(valid_preference("roadmap_folded", "yes"))
        self.assertFalse(valid_preference("roadmap_folded", 1))

    def test_the_vote_tiles_sit_four_in_a_row_or_two_by_two(self):
        from PySide6.QtWidgets import QLayout
        from sharever_connect.components import TILE_MAX
        from sharever_connect.views.roadmap import FOUR_TILES_FROM, VoteTile
        card = RoadmapCard()
        self.addCleanup(card.deleteLater)
        card.layout().setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.assertTrue(all(isinstance(t, VoteTile) for t in card.tiles.values()))
        self.assertTrue(all(t.icon.width() == TILE_MAX for t in card.tiles.values()), "the big icon tile")
        for width, columns, rows in ((FOUR_TILES_FROM, 4, 1), (720, 4, 1), (FOUR_TILES_FROM - 1, 2, 2),
                                     (380, 2, 2)):
            card.resize(width, 500)
            card.show()
            for _ in range(3):
                self.app.processEvents()
            tiles = list(card.tiles.values())
            self.assertEqual(len({t.x() for t in tiles}), columns, width)
            self.assertEqual(len({t.y() for t in tiles}), rows, width)
            widths = [t.width() for t in tiles]
            self.assertLessEqual(max(widths) - min(widths), 1, f"equal tiles at {width} (a pixel of rounding)")
            self.assertGreaterEqual(min(widths), 100 if columns == 4 else 150, width)
            self.assertTrue(all(t.geometry().right() < card.width() for t in tiles), width)
        card.hide()

    def test_the_vote_button_draws_its_state(self):
        from sharever_connect.views.roadmap import VoteButton
        from PySide6.QtCore import Qt
        button = VoteButton()
        self.addCleanup(button.deleteLater)
        self.assertEqual(button.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertTrue(button.isCheckable())
        button.set_state(False, 3, animate=False)
        self.assertEqual((button.text(), button.voted, button.isChecked(), button.fill.value), ("3", False, False, 0.0))
        button.set_state(True, 4, animate=False)
        self.assertEqual((button.text(), button.voted, button.isChecked(), button.fill.value), ("4", True, True, 1.0))
        self.assertEqual(button.scale(), 1.0, "no pop without motion")
        button.set_state(True, None, animate=False)
        self.assertEqual(button.text(), "", "a count held back: the thumbs-up alone")
        self.assertGreaterEqual(button.sizeHint().width(), 64)
        wide = VoteButton()
        self.addCleanup(wide.deleteLater)
        wide.set_state(False, 1234, animate=False)
        self.assertGreater(wide.sizeHint().width(), button.sizeHint().width(), "room for the number")
        # Shown, turning on pops once (the app's press motion) and fills.
        from unittest.mock import patch
        with patch("sharever_connect.components.reduces_motion", return_value=False):
            shown = VoteButton()
            self.addCleanup(shown.deleteLater)
            shown.show()
            shown.set_state(False, 0, animate=False)
            shown.set_state(True, 1)
            self.assertEqual((shown.pop.target, shown.fill.target), (1.0, 1.0))
            self.assertEqual(shown.pop.name, "press")
            self.assertTrue(shown.pop.running)
            shown.hide()

    def test_features_planned_ends_with_more_to_come(self):
        from unittest.mock import Mock
        from sharever_connect.views.roadmap import MORE_TO_COME, SHARE_IDEA
        self.assertEqual(MORE_TO_COME, "…and a lot more to come, as you and I build it together")
        card = RoadmapCard()
        self.addCleanup(card.deleteLater)
        planned = [box for box in card.parts["features"].findChildren(QWidget)
                   if getattr(box, "status", None) == "planned"]
        self.assertEqual(len(planned), 1)
        line = card.more_line
        self.assertTrue(planned[0].isAncestorOf(line), "the Planned group's last line")
        column = planned[0].layout()
        self.assertIs(column.itemAt(column.count() - 1).widget(), line)
        self.assertEqual(line.words.text(), MORE_TO_COME)
        self.assertFalse(line.glyph.pixmap().isNull(), "a small sparkle")
        self.assertEqual(line.idea.text(), SHARE_IDEA)
        self.assertNotIn("http", line.words.text() + line.idea.text() + line.idea.toolTip())
        # No window with a report: my Discord name is copied.
        line.idea.clicked.emit()
        self.assertEqual(QApplication.clipboard().text(), "uborka.a")
        self.assertIn("uborka.a", line.idea.text())
        # The window's Report a problem when it has one.
        card.report_problem = Mock()
        line.idea.clicked.emit()
        card.report_problem.assert_called_once()

    def test_open_votes_unfolds_on_games_and_lights_the_tiles(self):
        card = RoadmapCard()
        self.addCleanup(card.deleteLater)
        card.set_expanded(False, animate=False)
        card.show_part("community", animate=False)
        box = card.open_votes()
        self.assertTrue(card.expanded)
        self.assertEqual(card.current, "games")
        self.assertIs(card.pages.currentWidget(), card.parts["games"])
        self.assertTrue(all(box.isAncestorOf(tile) for tile in card.tiles.values()))
        card.light_votes()
        for tile in card.tiles.values():
            self.assertEqual(tile.glow.target, 0.0, "it fades by itself")
            self.assertIn(tile.glow.value, (0.0, 1.0))

    def test_an_empty_part_says_so(self):
        card = RoadmapCard(roadmap_data.parse({}))
        self.addCleanup(card.deleteLater)
        self.assertIn("Nothing here yet.", [w.text() for w in card.parts["games"].findChildren(QLabel)])


if __name__ == "__main__":
    unittest.main()
