"""What the Builder suggests to say next (24 Dec, the owner: the questions change with the topic, always the most
current). They belong to the last answer, are gone while one is written and come with it; one that was said doesn't
come back; and an answer without any (an older server) leaves only what the pack itself asks for, from what is
really known. Made-up packs; nothing is called."""

import unittest
from unittest import mock

from sharever_connect import mods_ai, mods_api
from sharever_connect.mods_api import Pack, Pick
from sharever_connect.views import mods_builder
from tests.fake_mods_server import FakeModsServer
from tests.test_builder_rows import APP
from tests.test_mods_builder import BuilderTestCase

GB = 1024 ** 3


def pick(number, size=None):
    return Pick(str(600_000_000 + number), f"Mod {number}", "", size, ())


def pack(*sizes):
    return Pack("A pack", tuple(pick(n, size) for n, size in enumerate(sizes)), ())


class SuggestionCase(BuilderTestCase):
    def setUp(self):
        super().setUp()
        self.server = FakeModsServer()
        self.api = mods_api.ModsApi(self.server.post)

    def started(self, *turns):
        """A chat whose answers bring ``turns``, one after the other (then none)."""
        self.turns = list(turns)
        self.server.build_suggestions = lambda body: self.turns.pop(0) if self.turns else None
        panel = self.builder()
        panel.resize(1180, 900)
        panel.show()
        self.addCleanup(panel.deleteLater)
        panel.start_button.click()
        return panel

    def later(self):
        """From here answers come when the test says so: the list of [work, done] waited for."""
        waiting = []
        patch = mock.patch.object(mods_builder, "read_later", lambda owner, key, work, done: waiting.append((work, done)))
        patch.start()
        self.addCleanup(patch.stop)
        return waiting

    @staticmethod
    def said(panel):
        """What the player sees to press."""
        return [control.words for control in panel.suggestion_buttons if control.isVisibleTo(panel)]

    @staticmethod
    def say(panel, words):
        panel.input.setText(words)
        panel.send_button.click()

    @staticmethod
    def settle():
        for _ in range(4):
            APP.processEvents()


class TheLastAnswers(SuggestionCase):
    def test_each_answer_brings_its_own_and_none_means_none(self):
        panel = self.started(["Add a map mod", "Fewer mods"], ["Easier taming"], None)
        self.assertEqual(self.said(panel), ["Add a map mod", "Fewer mods"])
        self.say(panel, "Something else")
        self.assertEqual(self.said(panel), ["Easier taming"])
        self.say(panel, "And again")
        self.assertEqual(self.said(panel), [])
        self.assertFalse(panel.suggestions.isVisibleTo(panel), "no empty gap")

    def test_a_late_answer_after_start_over_brings_nothing(self):
        panel = self.started(["Add a map mod"], ["Easier taming"])
        waiting = self.later()
        self.say(panel, "Something else")
        work, done = waiting.pop()
        answer = work()
        panel.busy = False   # however it came to it: the chat was started over before the answer landed
        panel.waited("build")
        panel.start_over()
        done(answer)
        self.assertEqual((self.said(panel), panel.messages, panel.pack), ([], 0, None))
        self.assertEqual(panel.suggested, mods_builder.SUGGESTIONS, "an empty chat's starter ideas")

    def test_an_answer_that_comes_twice_counts_once(self):
        panel = self.started(["Add a map mod"], ["Easier taming"], ["Third"])
        waiting = self.later()
        self.say(panel, "Something else")
        work, done = waiting.pop()
        answer = work()
        done(answer)
        self.assertEqual(self.said(panel), ["Easier taming"])
        self.say(panel, "One more")
        done(answer)   # the old one again, while the next is on its way
        self.assertEqual(self.said(panel), [])
        self.assertTrue(panel.busy)
        work, done = waiting.pop()
        done(work())
        self.assertEqual(self.said(panel), ["Third"])

    def test_after_a_failed_answer_the_last_answers_own_are_back(self):
        panel = self.started(["Add a map mod", "Fewer mods"])
        waiting = self.later()
        panel.suggestion_buttons[0].click()
        self.assertEqual(self.said(panel), [])
        _work, done = waiting.pop()
        done((None, mods_api.ModsError("server_error")))
        self.assertEqual(self.said(panel), ["Fewer mods"], "but for the one that was said")

    def test_a_message_that_waits_to_go_again_shows_none(self):
        panel = self.started(["Add a map mod"])
        waiting = self.later()
        self.say(panel, "Something else")
        _work, done = waiting.pop()
        done((None, mods_api.ModsError("rate_limited", retry_after=40)))
        self.assertTrue(panel.resend.waiting)
        self.assertEqual(self.said(panel), [])


class WhileItIsWritten(SuggestionCase):
    def test_they_go_and_come_without_a_jump(self):
        panel = self.started(["Add a map mod", "Fewer mods"], ["Easier taming"])
        self.settle()
        waiting = self.later()
        chat, box = panel.scroll.y(), panel.input_row.y()
        with mock.patch.object(panel.scroll, "set_cap"):
            panel.scroll.setFixedHeight(panel.scroll.height())   # only the suggestions may change something here
            self.say(panel, "Something else")
            self.settle()
            self.assertEqual(self.said(panel), [], "gone while the answer is written")
            self.assertEqual((panel.scroll.y(), panel.input_row.y()), (chat, box))
            work, done = waiting.pop()
            done(work())
            self.settle()
            self.assertEqual(self.said(panel), ["Easier taming"])
            self.assertEqual((panel.scroll.y(), panel.input_row.y()), (chat, box))

    def test_they_fade_in_with_the_answer(self):
        with mock.patch.object(mods_builder, "reduces_motion", lambda: False), \
                mock.patch("sharever_connect.theme.reduces_motion", lambda: False):
            panel = self.started(["Add a map mod"], ["Easier taming"])
            self.say(panel, "Something else")
            bubble = panel.scroll.messages()[-1]
            self.assertEqual([cover.widget for cover in panel.arriving], [bubble, panel.suggestions])
            self.assertEqual([cover.geometry() for cover in panel.arriving],
                             [bubble.geometry(), panel.suggestions.geometry()])
            self.assertEqual(panel.arrival.name, mods_builder.MOTION["fade"])
            panel.clear_covers(0.4)
            self.assertEqual({cover.level for cover in panel.arriving}, {0.4}, "together")
            panel.arrived()
            self.assertEqual(panel.arriving, [])

    def test_less_motion_shows_them_at_once(self):
        with mock.patch.object(mods_builder, "reduces_motion", lambda: True):
            panel = self.started(["Add a map mod"])
        self.assertEqual(panel.arriving, [])
        self.assertEqual(self.said(panel), ["Add a map mod"])


class Once(SuggestionCase):
    def test_one_that_was_said_never_comes_back_in_this_chat(self):
        panel = self.started(["Add a map mod", "Fewer mods"], ["add  a MAP mod", "Fewer mods", "Third"], ["THIRD", "Fourth"])
        panel.suggestion_buttons[0].click()
        self.assertEqual(self.said(panel), ["Fewer mods", "Third"])
        self.say(panel, " third ")   # typed counts as said too
        self.assertEqual(self.said(panel), ["Fourth"])
        panel.start_over()
        self.turns = [["Add a map mod"]]
        panel.start_button.click()
        self.assertEqual(self.said(panel), ["Add a map mod"], "a new chat starts afresh")


class FromThePack(SuggestionCase):
    def own(self, *args, **kwargs):
        return mods_ai.pack_suggestions(*args, **kwargs)

    def test_only_what_is_really_so(self):
        small, big, unknown = pack(GB, GB), pack(6 * GB, 5 * GB), pack(None, None)
        self.assertEqual(self.own(None), ())
        self.assertEqual(self.own(small), ())
        self.assertEqual(self.own(unknown), (), "a size nobody knows is not a big one")
        self.assertEqual(self.own(big), (mods_ai.SAY_SMALLER,))
        first, second = (item.id for item in small.core)
        self.assertEqual(self.own(small, requires={first: (second,)}), (), "what it needs is in the pack")
        self.assertEqual(self.own(small, requires={first: ("999",)}), (mods_ai.SAY_NEEDS,))
        self.assertEqual(self.own(small, requires={"888": ("999",)}), (), "another pack's mod")
        self.assertEqual(self.own(small, tags={first: ("Creatures",)}), (), "one mod's kind isn't known")
        self.assertEqual(self.own(small, tags={first: ("Creatures",), second: ("Mod", "Structures")}), ())
        self.assertEqual(self.own(small, tags={first: ("Creatures",), second: ("Mod",)}), (mods_ai.SAY_BUILDING,))

    def test_an_optional_mod_counts_when_it_is_on(self):
        found = Pack("A pack", (pick(1, 6 * GB),), (pick(2, 6 * GB),))
        self.assertEqual(self.own(found), ())
        self.assertEqual(self.own(found, {pick(2).id}), (mods_ai.SAY_SMALLER,))

    def test_the_words_are_short_and_plain(self):
        for words in (mods_ai.SAY_SMALLER, mods_ai.SAY_NEEDS, mods_ai.SAY_BUILDING):
            self.assertLessEqual(len(words), 40)
            self.assertEqual(mods_api.read_suggestions([words]), (words,))

    def test_they_stand_in_only_for_an_answer_that_brought_none(self):
        self.enterContext(mock.patch.object(mods_ai, "BIG_DOWNLOAD", 1))
        panel = self.started(["Add a map mod"], None, None)
        self.assertEqual(self.said(panel), ["Add a map mod"])
        self.say(panel, "Something else")
        self.assertEqual(self.said(panel), [mods_ai.SAY_SMALLER])
        panel.suggestion_buttons[0].click()
        self.assertEqual(self.said(panel), [], "said already")

    def test_steam_says_what_kind_a_mod_is(self):
        found = {"id": "600000001", "title": "Mod 1", "found": True, "appMatches": True, "tags": ["Mod", "Creatures"]}
        api = mock.Mock(_post_raw=lambda *args, **kwargs: {"items": [found, {**found, "id": "600000002", "tags": None}]})
        steam = mods_ai.check_on_steam(api, ["600000001", "600000002"])
        self.assertEqual(steam.tags, {"600000001": ("Mod", "Creatures")})


if __name__ == "__main__":
    unittest.main()
