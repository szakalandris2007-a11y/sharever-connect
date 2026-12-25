"""build27's second review, mods part: what was changed on a list or a world and isn't saved yet stays, another PC's
edit is never written over unseen, an answer that comes late does nothing it shouldn't, and "ready" shows up by itself.
Fakes only: no network, no Steam, no ARK."""
import json
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import shiboken6
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import background, mod_sync, mods_follow
from sharever_connect.client_mods import MISSING, READY, UPDATE, ClientMods, ModInfo, fetch_details
from sharever_connect.mods_api import ModsApi
from sharever_connect.social_qt import PARITY_ERRORS
from sharever_connect.views import collection_link, mod_picker, mods_community, mods_follow as follow_view
from sharever_connect.views import mods_dialogs, mods_list, mods_page
from sharever_connect.views.mods_get_all import GetAll
from sharever_connect.views.world_mods import OTHER_MODS, STALE, WorldModsTab
from tests import test_mods_follow
from tests.fake_mods_server import FakeModsServer
from tests.test_client_mods import Reply, details_doc, item, make_game, put_mod
from tests.test_create_world import NEW_ID, FakeSocial as CreateSocial, Harness
from tests.test_mods_lists_boards import Boards, Provider
from tests.test_mods_page import ETERNAL, PRIMAL, S_PLUS, SPYGLASS, now
from tests.test_steam_get import A, B, QueueCase
from tests.test_world_mods_tab import EDITABLE
from tests.test_world_settings_tab import WORLD, FakeSocial

COLLECTION = "900000001"


class Held:
    """read_later for calls that are still on their way: ``release`` answers them, in order."""

    def __init__(self):
        self.calls = []

    def __call__(self, owner, key, work, done, failed=None):
        self.calls.append((work, done))

    def release(self):
        calls, self.calls = self.calls, []
        for work, done in calls:
            done(work())


# A Steam collection link ---------------------------------------------------------------------------------------
class CollectionDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, send):
        self.parent, self.saved = QWidget(), []
        self.addCleanup(self.parent.deleteLater)
        return collection_link.CollectionLink(self.parent, (("731604991", "S+"),), None,
                                              Provider(collections={COLLECTION: ["731604991"]}), send, self.saved.append)

    def test_a_look_up_that_ends_after_cancel_saves_nothing(self):
        held, sent = Held(), []
        dialog = self.dialog(lambda number, done: sent.append(number))
        dialog.field.setText(COLLECTION)
        with mock.patch.object(collection_link, "read_later", held):
            dialog.accept()
        dialog.reject()
        held.release()
        self.assertEqual((sent, self.saved), ([], []))

    def test_a_save_answered_after_the_dialog_is_gone_is_still_known(self):
        answers = []
        dialog = self.dialog(lambda number, done: answers.append(done))
        dialog.field.setText(COLLECTION)
        with mock.patch.object(collection_link, "read_later", now):
            dialog.accept()
        shiboken6.delete(dialog)
        answers[0]("")
        self.assertEqual(self.saved, [COLLECTION])


# A list's own screen -------------------------------------------------------------------------------------------
class ListSaves(Boards):
    def ids(self, made):
        return [mod["id"] for mod in self.server.lists[made.id]["mods"]]

    def drafted(self, screen):
        return [entry.id for entry in screen.draft]

    def add(self, screen, entry):
        self.assertTrue(screen.add_mod(NS(id=entry.id, title=entry.label)))

    def held_save(self, screen, press=None):
        held = Held()
        with mock.patch.object(mods_page, "read_later", held):
            (press or screen.save.click)()
        self.assertEqual(len(held.calls), 1)
        return held

    def test_a_change_made_while_a_save_is_on_its_way_stays(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        held = self.held_save(screen)
        self.add(screen, SPYGLASS)
        screen.description.setPlainText("For three friends")
        held.release()
        self.assertEqual(self.ids(made), [S_PLUS.id, PRIMAL.id, ETERNAL.id])
        self.assertEqual(self.drafted(screen), [S_PLUS.id, PRIMAL.id, ETERNAL.id, SPYGLASS.id])
        self.assertEqual(screen.description_now(), "For three friends")
        self.assertTrue(screen.save.isEnabled())
        screen.save.click()
        self.assertEqual(self.ids(made)[-1], SPYGLASS.id)
        self.assertEqual(self.server.lists[made.id]["description"], "For three friends")
        self.assertFalse(screen.save.isEnabled())

    def test_back_waits_for_a_save_on_its_way_then_closes(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        held = self.held_save(screen)
        self.assertFalse(screen.close_screen())
        self.assertIs(self.view.screen, screen)
        self.assertEqual(screen.note.text.text(), mods_list.LEAVING)
        held.release()
        self.assertIsNone(self.view.screen)
        self.assertEqual((self.confirms, len(self.ids(made))), ([], 3))

    def test_a_save_that_fails_while_leaving_asks_the_usual_question(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        self.answer = False
        self.server.fail["modlists/save"] = (500, {"error": "server_error"})
        held = self.held_save(screen)
        screen.close_screen()
        held.release()
        self.assertEqual(self.confirms, [("Leave without saving?", "Leave")])
        self.assertIs(self.view.screen, screen)
        self.assertIn(ETERNAL.id, self.drafted(screen))
        self.assertFalse(screen.leave_timer.isActive())
        self.answer = True
        self.assertTrue(screen.close_screen())

    def test_back_never_traps_the_player_when_no_answer_comes(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        self.held_save(screen)
        screen.close_screen()
        self.assertTrue(screen.leave_timer.isActive())
        screen.leave_timer.timeout.emit()
        self.assertEqual(self.confirms, [("Leave without saving?", "Leave")])
        self.assertIsNone(self.view.screen)

    def test_a_tab_pressed_during_the_save_opens_after_it(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        held = self.held_save(screen)
        self.view.show_tab("community")
        self.assertIs(self.view.screen, screen)
        held.release()
        self.assertEqual((self.view.screen, self.view.tab), (None, "community"))

    def test_a_save_answered_after_the_screen_is_gone(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        held = self.held_save(screen)
        self.view.screen = None
        shiboken6.delete(screen)
        held.release()
        self.assertEqual(self.toasts[-1], ("Changes saved", "Starter"))

    def test_a_collection_saved_after_the_screen_is_gone(self):
        self.server.collections_live = True
        self.server.collections[COLLECTION] = [S_PLUS.id, PRIMAL.id]
        made, screen = self.open_mine()
        with mock.patch("sharever_connect.workshop_search.provider", return_value=Provider()):
            screen.tool_buttons[collection_link.BUTTON].click()
        saved = self.last(collection_link.CollectionLink).saved
        self.view.screen = None
        shiboken6.delete(screen)
        saved(COLLECTION)
        self.assertEqual(self.toasts[-1][0], "Link saved")

    def test_a_rename_keeps_what_was_changed_while_it_was_on_its_way(self):
        made, screen = self.open_mine()
        held = Held()
        with mock.patch.object(mods_page, "read_later", held), \
                mock.patch.object(mods_dialogs.NameDialog, "ask", return_value="Evening"):
            screen.rename()
        self.add(screen, ETERNAL)
        held.release()
        self.assertEqual(screen.full.name, "Evening")
        self.assertIn(ETERNAL.id, self.drafted(screen))

    def publish(self, screen):
        screen.tool_buttons["Publish"].click()
        self.last(mods_community.PublishDialog).confirm_button.click()

    def test_publishing_and_taking_out_keep_what_isnt_saved(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        self.publish(screen)
        self.assertEqual(screen.full.visibility, "public")
        self.assertIn(ETERNAL.id, self.drafted(screen))
        self.assertTrue(screen.save.isEnabled())
        with mock.patch.object(mods_community.Dialog, "exec",
                               lambda dialog: mods_community.Dialog.DialogCode.Accepted):
            screen.tool_buttons["Unpublish"].click()
        self.assertNotEqual(screen.full.visibility, "public")
        self.assertIn(ETERNAL.id, self.drafted(screen))

    def test_publishing_never_puts_an_old_draft_on_another_pcs_version(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        self.new_revision(made.id, (S_PLUS, SPYGLASS))   # saved on another PC
        self.publish(screen)
        self.assertEqual((screen.full.revision, screen.full.visibility), (1, "public"))
        self.assertEqual(screen.note.text.text(), mods_list.NEWER_KEPT)
        self.assertIn(ETERNAL.id, self.drafted(screen))
        screen.save.click()
        self.last(mods_list.ConflictDialog)
        self.assertEqual(self.ids(made), [S_PLUS.id, SPYGLASS.id], "the other PC's version stays")

    def test_what_another_pc_changed_elsewhere_and_your_draft_go_together(self):
        made, screen = self.open_mine()
        screen.description.setPlainText("Mine")
        self.new_revision(made.id, (S_PLUS, SPYGLASS))
        screen.read_again()
        self.assertEqual((screen.full.revision, self.drafted(screen)), (2, [S_PLUS.id, SPYGLASS.id]))
        self.assertEqual(screen.description_now(), "Mine")
        screen.save.click()
        self.assertEqual((self.ids(made), self.server.lists[made.id]["description"]), ([S_PLUS.id, SPYGLASS.id], "Mine"))

    def test_share_never_takes_a_newer_version_under_an_old_draft(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        self.new_revision(made.id, (S_PLUS, SPYGLASS))
        screen.shared(self.api.get(made.id))
        self.assertEqual(screen.full.revision, 1, "the next save is refused, and asks")
        self.assertEqual(screen.note.text.text(), mods_list.NEWER_KEPT)

    def test_an_older_answer_never_replaces_a_newer_version(self):
        made, screen = self.open_mine()
        old = self.api.get(made.id)
        self.add(screen, ETERNAL)
        screen.save.click()
        screen.shared(old)
        self.assertEqual((screen.full.revision, len(screen.draft)), (2, 3))

    def test_a_copy_after_a_conflict_has_your_description(self):
        made, screen = self.open_mine()
        screen.description.setPlainText("Hard dinos")
        self.new_revision(made.id, (S_PLUS,))
        with mock.patch.object(mods_list.ConflictDialog, "exec", lambda dialog: setattr(dialog, "choice", "copy")):
            screen.save.click()
        copy = next(one for one in self.server.lists.values() if one["name"] == "Starter (my copy)")
        self.assertEqual(copy["description"], "Hard dinos")

    def test_going_back_to_an_earlier_version_says_that_your_changes_are_lost(self):
        made, screen = self.open_mine()
        self.add(screen, ETERNAL)
        said = []
        history = mods_list.HistoryDialog(self.view, screen)
        with mock.patch.object(mods_list, "confirm", lambda parent, title, detail, *a, **k: said.append(detail)):
            history.restore(1)
        self.assertIn("aren’t saved yet are lost", said[0])


# A world's Mods tab --------------------------------------------------------------------------------------------
class WorldTab(unittest.TestCase):
    THIRD = {"id": "880871931", "label": "Third", "enabled": True}

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tab(self, editable=EDITABLE, update=({"revision": 6}, None, None)):
        self.social = FakeSocial({"worlds/get": (dict(editable), None, None), "worlds/update": update})
        tab = WorldModsTab(("web", {"worldId": WORLD}), self.social.call, lambda *a: None, lookup=lambda ids: {})
        self.addCleanup(tab.close)
        return tab

    def elsewhere(self):
        """Another PC added a mod: what worlds/get says from now on."""
        self.social.replies["worlds/get"] = (dict(EDITABLE, revision=8, mods=EDITABLE["mods"] + [self.THIRD]), None, None)

    def test_the_lines_read_again_bring_another_pcs_mods(self):
        tab = self.tab()
        self.elsewhere()
        tab.read_lines()
        self.assertEqual((tab.revision, len(tab.picker.value())), (8, 3))
        self.assertFalse(tab.save.isEnabled())

    def test_unsaved_changes_never_drop_another_pcs_mod(self):
        tab = self.tab()
        tab.picker.remove("731604991")
        self.elsewhere()
        tab.read_lines()
        self.assertEqual(tab.revision, 5, "a save now is refused instead of taking the new mod out")
        self.assertEqual((tab.status.text(), len(tab.picker.value())), (OTHER_MODS, 1))
        tab.discard.click()
        self.assertEqual((tab.revision, len(tab.picker.value())), (8, 3))

    def test_the_lines_alone_changing_keep_the_unsaved_mods_at_the_new_revision(self):
        tab = self.tab()
        tab.picker.remove("731604991")
        self.social.replies["worlds/get"] = (dict(EDITABLE, revision=8, iniOverrides="a=1"), None, None)
        tab.read_lines()
        self.assertEqual((tab.revision, tab.ini, len(tab.picker.value())), (8, "a=1", 1))

    def test_discard_after_a_refused_save_goes_back_to_what_the_world_has(self):
        tab = self.tab(update=(None, PARITY_ERRORS["stale_revision"], "stale_revision"))
        tab.picker.remove("731604991")
        self.elsewhere()
        tab.save.click()
        self.assertEqual(tab.status.text(), STALE)
        tab.discard.click()
        self.assertEqual([mod[0] for mod in tab.picker.value()], ["731604991", "1404697612", "880871931"])

    def test_a_worlds_first_saved_mods_bring_the_collection_button(self):
        tab = self.tab(editable=dict(EDITABLE, mods=[], collectionId=None))
        self.assertTrue(tab.link.isHidden())
        tab.picker.field.setText("880871931")
        tab.picker.add_pasted()
        tab.save.click()
        self.assertFalse(tab.link.isHidden())


# Getting mods --------------------------------------------------------------------------------------------------
class ReadyByItself(QueueCase):
    def page(self):
        self.reads = []
        self.model.engine = NS()
        self.screen = NS(item=NS(id="x"), draft=[NS(id=A), NS(id=B)], name="Pack", holds_mods=lambda: True,
                         on_pc=NS(ready=0, total=2, states={A: MISSING, B: MISSING}), size_of=lambda _id: None,
                         read_on_pc=lambda force=False: self.reads.append(force))
        page = GetAll(self.screen, NS(client_mods=self.model))
        self.addCleanup(page.deleteLater)
        page.isVisible = lambda: True
        page.refresh()
        return page

    def test_the_list_looks_again_when_steam_has_them_and_while_ark_installs_them(self):
        page = self.page()
        self.assertFalse(page.settling.isActive())
        page.start()
        self.steam.looked(frozenset({A, B}))
        page.refresh()
        self.assertIsNone(self.steam.key)
        self.assertEqual(self.reads, [True])
        self.assertTrue(page.settling.isActive())
        page.settling.timeout.emit()
        self.assertEqual(self.reads, [True, True])
        page.isVisible = lambda: False
        page.settling.timeout.emit()
        self.assertEqual(self.reads, [True, True], "nothing is read for a page nobody sees")
        self.screen.on_pc = NS(ready=2, total=2, states={A: READY, B: READY})
        page.refresh()
        self.assertFalse(page.settling.isActive())

    def test_looking_again_ends(self):
        page = self.page()
        page.start()
        self.steam.looked(frozenset({A, B}))
        page.refresh()
        for _ in range(500):
            if page.settling.isActive():
                page.settling.timeout.emit()
        self.assertFalse(page.settling.isActive())
        self.assertLess(len(self.reads), 100)


class SteamAnswers(unittest.TestCase):
    def test_more_than_a_hundred_mods_are_all_asked_for(self):
        ids, asked = [str(700000000 + n) for n in range(150)], []

        def opener(request, timeout):
            form = urllib.parse.parse_qs(request.data.decode())
            part = [form[f"publishedfileids[{n}]"][0] for n in range(int(form["itemcount"][0]))]
            asked.append(len(part))
            return Reply(json.dumps(details_doc(*[item(number) for number in part])).encode())

        self.assertEqual(list(fetch_details(ids, opener=opener)), ids)
        self.assertEqual(asked, [100, 50])

        def once(request, timeout):
            if len(asked) > 2:
                raise OSError("offline")
            return opener(request, timeout)

        self.assertEqual(len(fetch_details(ids, opener=once)), 100, "what Steam did answer counts")

    def record(self, game, head, latest):
        workshop = game.parent.parent / "workshop"
        workshop.mkdir(parents=True, exist_ok=True)
        (workshop / "appworkshop_346110.acf").write_text(
            f'"AppWorkshop"\n{{\n{head}\n"WorkshopItemsInstalled"\n{{\n"{A}"\n{{\n"manifest" "11"\n}}\n}}\n'
            f'"WorkshopItemDetails"\n{{\n"{A}"\n{{\n"manifest" "11"\n"subscribedby" "1"\n{latest}\n}}\n}}\n}}\n',
            encoding="utf-8")

    def test_a_mod_steam_is_still_updating_isnt_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            game = make_game(folder)
            put_mod(game, A)
            mods = ClientMods(folder, game, through_steam=True)
            needs, newer = '"NeedsDownload" "1"', '"latest_manifest" "12"'
            for head, latest, expected in ((needs, newer, UPDATE), ('"NeedsUpdate" "1"', newer, UPDATE),
                                           (needs, "", READY), (needs, '"latest_manifest" "11"', READY),
                                           (needs, '"latest_manifest" "0"', READY), ("", newer, UPDATE)):
                with self.subTest(head=head, latest=latest):
                    self.record(game, head, latest)
                    self.assertEqual(mods.states([A], {A: ModInfo(A)})[0].state, expected)


# New world -----------------------------------------------------------------------------------------------------
class NewWorld(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_a_world_whose_answer_got_lost_is_linked_to_its_list_too(self):
        social = CreateSocial(answer=False, replies={"worlds/list": {"worlds": [
            {"worldId": NEW_ID, "name": "Island Crew", "role": "owner"}]}})
        harness = Harness(social)
        harness.view.name_field.setText("Island Crew")
        harness.view.show_part("who")
        harness.view.go_on()
        linked = []
        harness.view.link_list = linked.append
        harness.view.find_or_retry("Island Crew", None, False)
        self.assertEqual((linked, harness.page.created), ([NEW_ID], NEW_ID))

    def picker(self):
        """A picker whose list was pressed: its answer is still on its way."""
        server, self.held = FakeModsServer(), Held()
        made = ModsApi(server.post).save(name="Pack", mods=[S_PLUS])
        ctx = NS(social=NS(features=NS(has=lambda name: True), client=NS(mods_post=server.post)))
        with mock.patch.object(mods_page, "read_later", now), mock.patch.object(background, "read_later", now):
            picker = mod_picker.ModPicker(lookup=lambda ids: {}, search=False, lists=mod_picker.ListSource(ctx))
        self.addCleanup(picker.deleteLater)
        with mock.patch.object(mods_page, "read_later", self.held), \
                mock.patch.object(background, "read_later", self.held):
            picker.choice_rows[made.id].use.click()
        self.assertTrue(self.held.calls)
        return picker

    def test_a_list_that_arrives_while_the_world_is_created_changes_nothing(self):
        picker = self.picker()
        picker.setEnabled(False)
        self.held.release()
        self.assertEqual((picker.mods, picker.list_problem.text.text()), ([], mod_picker.LIST_FAILED))

    def test_a_list_that_arrives_after_the_form_was_emptied_changes_nothing(self):
        for empty in (lambda picker: picker.forget_list(), lambda picker: picker.set_mods_source("Mine")):
            picker = self.picker()
            empty(picker)
            self.held.release()
            self.assertEqual((picker.mods, picker.list_problem.text.text()), ([], ""))
        picker = self.picker()
        self.held.release()
        self.assertEqual([mod[0] for mod in picker.mods], [S_PLUS.id], "one that is still wanted is used")


# Followed lists ------------------------------------------------------------------------------------------------
class FollowStart(unittest.TestCase):
    WORLD_ROW = test_mods_follow.FollowAtStart.WORLD_ROW   # its fakes, not its tests
    setUp, link = test_mods_follow.FollowAtStart.setUp, test_mods_follow.FollowAtStart.link
    newer, run_step = test_mods_follow.FollowAtStart.newer, test_mods_follow.FollowAtStart.run_step

    def ask(self):
        """What the owner is asked before the start, answered yes."""
        asked = []

        def confirm(_self, found, added, removed, lost):
            asked.append([mod_id for mod_id, _name in removed])
            return True
        self.enterContext(mock.patch.object(follow_view.BeforeStart, "confirm_removal", confirm))
        return asked

    def test_a_mod_added_elsewhere_after_the_yes_is_asked_about_too(self):
        self.link()
        self.newer()
        self.social.mods = [S_PLUS.to_json(), SPYGLASS.to_json()]
        asked, call = self.ask(), self.social.call

        def meanwhile(path, body, callback, words=""):
            if path == "worlds/update" and self.social.stale:
                self.social.mods.append(ETERNAL.to_json())
            return call(path, body, callback, words)

        self.social.call, self.social.stale = meanwhile, 1
        self.run_step()
        self.assertEqual(asked, [[SPYGLASS.id], [SPYGLASS.id, ETERNAL.id]])

    def test_a_mod_the_list_turned_off_is_asked_about(self):
        self.link()
        self.newer()
        newest = self.server.lists[self.list_id]
        newest["mods"] = [{**S_PLUS.to_json(), "enabled": False}, PRIMAL.to_json()]
        newest["history"][newest["revision"]]["mods"] = newest["mods"]
        asked = self.ask()
        self.run_step()
        self.assertEqual(asked, [[S_PLUS.id]])


class KeptLists(Boards):
    def test_another_model_never_drops_the_lists_kept_on_this_pc(self):
        with tempfile.TemporaryDirectory() as folder:
            self.ctx.paths = NS(state=Path(folder))
            path = Path(folder) / mods_follow.CACHE_FILE
            kept = {f"0b6a9a1e-3c3f-4a55-9d3e-7d3c1b2a4f1{n}": {"name": "Kept", "revision": 1} for n in range(2)}
            path.write_text(json.dumps({"lists": kept}), encoding="utf-8")
            made, code = self.friends_list()
            self.api.follow(share_code=code)
            model = mods_page.ModsModel(self.ctx)          # what What changed on a world's page makes
            self.addCleanup(model.deleteLater)
            model.get(made.id, lambda _full: None)
            lists = json.loads(path.read_text(encoding="utf-8"))["lists"]
            self.assertEqual(set(lists), {*kept, made.id})


class DownloadFolder(unittest.TestCase):
    def test_a_folder_that_was_refused_isnt_used_after_a_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            home, chosen, said = Path(folder) / "home", Path(folder) / "big", []
            home.mkdir()
            free = []
            sync = NS(home=home, token="t", model=NS(set_tools=lambda target: bool(free), check=lambda: None),
                      failed_space={}, failed_short={})
            with mock.patch.object(mod_sync, "read_later", now), \
                    mock.patch.object(mod_sync, "check_folder", lambda folder, need: Path(folder) / mod_sync.DOWNLOADS):
                mod_sync.SmartSync.move_downloads(sync, chosen, 0, said.append)
                self.assertTrue(said[-1].startswith("Wait until the download finishes"))
                self.assertEqual(mod_sync.downloads_folder(home), home)
                free.append(True)
                mod_sync.SmartSync.move_downloads(sync, chosen, 0, said.append)
            self.assertEqual((said[-1], mod_sync.downloads_folder(home)), ("", chosen / mod_sync.DOWNLOADS))


if __name__ == "__main__":
    unittest.main()
