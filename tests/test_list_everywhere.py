"""0.5.3 (his test of 24 Dec): a list deleted under My lists still stood in Community, with an Unpublish that failed.
What happens to a list shows on every page at once, one that is gone already counts as done, and your own lists never
stand under From other players."""

import os
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sharever_connect import list_changes
from sharever_connect.mods_api import ModsApi, ModsError
from sharever_connect.refresh_all import AppRefresh
from sharever_connect.views import mod_picker, mods_community, mods_dialogs, mods_page
from sharever_connect.views.common import MODS
from tests.test_mods_community import PRIMAL, S_PLUS, Base, accept_dialogs


class Everywhere(Base):
    def setUp(self):
        super().setUp()
        pictures = mock.MagicMock()
        pictures.cached.return_value = None
        self.enterContext(mock.patch("sharever_connect.mod_pictures.shared", return_value=pictures))
        self.enterContext(mock.patch.object(mod_picker, "read_later", lambda _o, _k, work, done: done(work()), create=True))
        self.mine = self.public_list("me", "Ragnarok test")
        self.kept = self.public_list("me", "Other of mine")
        self.others = self.public_list("bence", "Primal pack")
        self.view = mods_page.ModsView(self.ctx)
        self.view.resize(1180, 820)
        self.view.show_tab("mine")
        self.view.model.load("mine")
        self.community = self.view.community
        self.community.model.load()
        self.picker = mods_page.ModsModel(self.ctx)   # as New world's and a world's Mods tab keep one of their own
        self.picker.load("mine")

    def names(self):
        """(My lists, yours in Community, other players' there, a picker)"""
        return tuple(sorted(names) for names in (
            [item.name for item in self.view.model.lists["mine"].lists],
            [card.item.name for card in self.community.cards if card.item.mine],
            [card.item.name for card in self.community.cards if not card.item.mine],
            [item.name for item in self.picker.lists["mine"].lists]))

    def test_at_first(self):
        both = ["Other of mine", "Ragnarok test"]
        self.assertEqual(self.names(), (both, both, ["Primal pack"], both), "yours and theirs, each once")

    def test_a_delete_under_my_lists_shows_everywhere_at_once(self):
        said = []
        with mock.patch.object(mods_page, "confirm", lambda _p, _t, words, *a, **k: said.append(words) or True):
            self.view.delete(next(item for item in self.view.model.lists["mine"].lists if item.id == self.mine.id))
        self.assertIn("It also goes from Community.", said[0])
        self.assertEqual(self.names(), (["Other of mine"], ["Other of mine"], ["Primal pack"], ["Other of mine"]))
        self.assertTrue(self.community.model.stale(), "and Community reads again when it opens")

    def test_the_question_names_community_only_for_a_list_in_it(self):
        private = self.api.save(name="Just mine", mods=[S_PLUS])
        self.assertNotIn("Community", mods_page.delete_words(private))

    def test_unpublish_of_a_list_deleted_elsewhere_counts_as_done(self):
        del self.server.lists[self.mine.id]   # on the website, or on another PC
        own = next(card for card in self.community.cards if card.item.id == self.mine.id)
        with accept_dialogs():
            self.community.unpublish(own.item)
        self.assertEqual(self.names(), (["Other of mine"], ["Other of mine"], ["Primal pack"], ["Other of mine"]))
        self.assertEqual(self.toasts, [("Out of Community", "Ragnarok test")], "no error")

    def test_delete_of_a_list_deleted_elsewhere_counts_as_done(self):
        del self.server.lists[self.mine.id]
        item = next(item for item in self.view.model.lists["mine"].lists if item.id == self.mine.id)
        with mock.patch.object(mods_page, "confirm", lambda *a, **k: True):
            self.view.delete(item)
        self.assertEqual(self.toasts, [("List deleted", "Ragnarok test")])
        self.assertEqual(self.names()[0], ["Other of mine"])

    def test_any_other_refusal_is_still_an_error_and_changes_nothing(self):
        before = self.names()
        with mock.patch.object(self.server, "do_modlists_delete", lambda _body: self.server.err(500, "server_error")):
            with self.assertRaises(ModsError):
                self.api.delete(self.mine.id)
        self.assertEqual(self.names(), before)

    def test_unpublish_publish_and_rename_show_everywhere(self):
        self.api.unpublish(self.mine.id)
        both = ["Other of mine", "Ragnarok test"]
        self.assertEqual(self.names(), (both, ["Other of mine"], ["Primal pack"], both))
        self.api.publish(self.mine.id)
        self.assertEqual(self.names()[1], both)
        full = self.api.get(self.mine.id)
        self.api.save(name="Renamed", mods=full.mods, list_id=full.id, expected_revision=full.revision)
        names = self.names()
        self.assertTrue(all("Renamed" in names[part] and "Ragnarok test" not in names[part] for part in (0, 1, 3)), names)

    def test_a_new_list_is_in_every_picker(self):
        self.api.save(name="Brand new", mods=[S_PLUS, PRIMAL])
        self.assertIn("Brand new", self.names()[0])
        self.assertIn("Brand new", self.names()[3])

    def test_an_answer_that_was_on_its_way_doesnt_bring_it_back(self):
        for module, model, read in ((mods_page, self.view.model, lambda: self.view.model.load("mine")),
                                    (mods_community, self.community.model, self.community.model.load)):
            with self.subTest(module=module.__name__):
                gone, late = self.public_list("me", "Gone soon"), []
                with mock.patch.object(module, "read_later", lambda _o, _k, work, done: late.append((done, work()))):
                    read()
                    ModsApi(self.server.post).delete(gone.id)
                for done, answer in late:
                    done(answer)
                self.assertFalse(any("Gone soon" in part for part in self.names()), self.names())

    def test_share_dialog_of_a_list_deleted_elsewhere_closes(self):
        full, said = self.api.get(self.mine.id), []
        dialog = mods_dialogs.ShareDialog(self.view, self.view.model, full, lambda *words: said.append(words))
        closed = []
        dialog.rejected.connect(lambda: closed.append(True))
        del self.server.lists[self.mine.id]
        with mock.patch.object(mods_dialogs, "confirm", lambda *a, **k: True):
            dialog.unpublish_list()
        self.assertEqual((said, closed), ([("List deleted already", "Ragnarok test isn’t on Sharever any more.")], [True]))

    def test_refresh_reads_community_when_it_is_open(self):
        self.view.show_tab("community")
        window = SimpleNamespace(views={MODS: self.view}, stack=SimpleNamespace(currentIndex=lambda: MODS))
        refresh = SimpleNamespace(window=window, asked=[])
        refresh.follow = lambda name, model, load, loading, error: refresh.asked.append((name, model, load(), error()))
        self.server.calls.clear()
        AppRefresh.read_lists(refresh)
        self.assertEqual(refresh.asked, [("lists", self.community.model, True, None)])
        scopes = [body["scope"] for path, body in self.server.calls if path == "modlists/list"]
        self.assertEqual(sorted(scopes), ["community", "mine"])


class Parts(unittest.TestCase):
    def test_a_page_that_never_read_its_lists_stays_unread(self):
        model = mods_page.ModsModel(SimpleNamespace(social=None))
        list_changes.changes.tell("0b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f11", None)
        self.assertIsNone(model.lists["mine"])


if __name__ == "__main__":
    unittest.main()
