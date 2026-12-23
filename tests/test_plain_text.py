"""Other people's words are shown as plain text (0.5.0 security): friend and crew names, community list titles
and descriptions, report replies, AI answers and AI source titles. Markup in the fake data must show exactly as
written, never as bold text, a picture or a link, and the only web links Connect opens are on its allowlist.
Local fakes only: nothing here reaches the network."""

import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import Qt as QtGui
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel, QTextEdit, QWidget

from sharever_connect.components import apply_theme

APP = QApplication.instance() or QApplication([])
LINK = '<a href="http://evil.example/x">x</a>'
PICTURE = '<img src="http://evil.example/p.png">'
BOLD = "<b>bold</b>"
MARKUP = f"{BOLD} {LINK} {PICTURE}"
MARKERS = ("evil.example", "<b>", "<img", "&lt;")


def shown_text(widget):
    if isinstance(widget, QLabel):
        return widget.text()
    if isinstance(widget, QAbstractButton):
        return widget.text()
    return widget.toPlainText()


def offenders(root):
    """Every label or text box under ``root`` that would draw markup from the data as markup, or lets a link in
    it be clicked."""
    found = []
    labels = root.findChildren(QLabel) + ([root] if isinstance(root, QLabel) else [])
    for widget in labels:
        text = widget.text()
        if not any(marker in text for marker in MARKERS[:3]):
            continue
        fmt = widget.textFormat()
        rich = fmt == Qt.TextFormat.RichText or (fmt == Qt.TextFormat.AutoText and QtGui.mightBeRichText(text))
        if rich and ("<a " in text or "<img" in text or "<b>" in text):
            found.append((type(widget).__name__, widget.objectName(), text[:80]))
        if widget.openExternalLinks() and "evil.example" in text and rich:
            found.append(("clickable", widget.objectName(), text[:80]))
    for widget in root.findChildren(QWidget) + [root]:
        tip = widget.toolTip()
        if any(marker in tip for marker in MARKERS[:3]) and QtGui.mightBeRichText(tip) and (
                "<a " in tip or "<img" in tip or "<b>" in tip):
            found.append(("tooltip", type(widget).__name__, tip[:80]))
    for box in root.findChildren(QTextEdit):
        html = box.toHtml()
        if "href=\"http://evil" in html or "<img src=\"http://evil" in html:
            found.append((type(box).__name__, box.objectName(), box.toPlainText()[:80]))
    return found


def literal_count(root):
    """How many widgets show the markup as its own characters (the data did reach the screen)."""
    widgets = root.findChildren(QLabel) + root.findChildren(QAbstractButton) + root.findChildren(QTextEdit)
    return sum(1 for widget in widgets if "<b>bold</b>" in shown_text(widget) or "evil.example" in shown_text(widget)
               or "<b>bold" in widget.accessibleName())


class Base(unittest.TestCase):
    def setUp(self):
        apply_theme(APP)

    def tearDown(self):
        import gc
        APP.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        gc.collect()

    def assert_plain(self, root, minimum=1):
        self.assertEqual(offenders(root), [])
        self.assertGreaterEqual(literal_count(root), minimum, "the markup reached the screen, as text")


class FriendsAndCrews(Base):
    def test_names_on_friends_requests_and_crews_show_literally(self):
        from tests import test_friends as friends
        from sharever_connect.social import Crew, Friends, Person

        class Odd(friends.FakeSocialClient):
            def __init__(self):
                super().__init__()
                self.state = Friends(
                    tuple(Person(person.user_id, f"{BOLD}{person.name}", person.handle, presence=person.presence)
                          for person in friends.people()),
                    (Person(friends.CARL, MARKUP, "carl", request_id=friends.REQ1,
                            created_at="2026-12-14T10:00:00Z"),), ())
                self.crew_list = (Crew(friends.CREW, MARKUP, "owner",
                                       (Person(friends.ME, "Me", "me", "owner"),
                                        Person(friends.ALEX, LINK, "alex", "member")),
                                       ((friends.WORLD, PICTURE),)),)

        case = friends.ScreenTests("run")
        case.app = APP
        self.addCleanup(case.doCleanups)
        window = case.make_window(client=Odd())
        view = case.open_friends(window)
        self.assert_plain(view)
        for tab in ("requests", "crews"):
            view.show_tab(tab)
            case.settle()
            self.assert_plain(view)


class CommunityLists(Base):
    def test_a_list_title_description_and_owner_show_literally(self):
        from tests import test_mods_community as community
        from sharever_connect.views import mods_community
        case = community.CommunityBase("run")
        case.setUp()
        self.addCleanup(case.doCleanups)
        made = case.public_list("bence", "Plain name")
        case.server.lists[made.id]["name"] = MARKUP
        case.server.lists[made.id]["description"] = MARKUP
        case.server.names["bence"] = BOLD
        case.open()
        card = case.panel.cards[0]
        self.assert_plain(case.panel)
        self.assertIsInstance(card, mods_community.CommunityCard)


class ReportReplies(Base):
    def test_a_reply_and_a_title_show_literally(self):
        from sharever_connect.reports import Entry
        from sharever_connect.views.reports_view import ReportsList
        entry = Entry("r" * 8, 1_700_000_000, MARKUP, "seen", replies=((1_700_000_100, MARKUP),))
        store = SimpleNamespace(seen_replies=lambda: {}, mark_replies_seen=lambda counts: None, load=lambda: [entry])
        model = SimpleNamespace(store=store, client=None, mine=lambda: [entry], is_admin=lambda: False,
                                everyone=lambda: [])
        view = ReportsList(model)
        self.addCleanup(view.deleteLater)
        self.assert_plain(view, 2)


class AiAnswers(Base):
    def test_a_help_answer_its_question_and_link_titles_show_literally(self):
        from sharever_connect.views import help as help_view
        from sharever_connect.views.help_api import Answer
        answer = Answer(MARKUP, f"{MARKUP}\n\n- {LINK}\n1. {PICTURE}", "ai",
                        ((MARKUP, "https://sharever.app/help"), ("Evil", "http://evil.example/x")))
        card = help_view.AnswerCard(answer, lambda *a: None)
        self.addCleanup(card.deleteLater)
        self.assert_plain(card, 3)
        opened = []
        with mock.patch.object(help_view.QDesktopServices, "openUrl", opened.append):
            for link in card.links:
                link.click()
        self.assertEqual([url.toString() for url in opened], ["https://sharever.app/help"])

    def test_a_doctor_finding_and_its_source_titles_show_literally(self):
        from sharever_connect.mods_api import Finding, Source
        from sharever_connect.views import mods_doctor
        sources = (Source(MARKUP, "https://steamcommunity.com/sharedfiles/filedetails/?id=1", 1, "q"),
                   Source(MARKUP, "https://evil.example/x", 3, "q"),
                   Source(LINK, "https://ark.wiki.gg/wiki/Mod:Primal_Fear", 3, "q"))
        finding = Finding("possible_issue", "ai", ("731604991",), MARKUP, MARKUP, None, sources)
        card = mods_doctor.FindingCard(finding, {})
        self.addCleanup(card.deleteLater)
        self.assert_plain(card, 3)
        self.assertEqual(len(card.sources.links), 2, "a source off the allowlist is not offered")
        opened = []
        with mock.patch.object(mods_doctor.QDesktopServices, "openUrl", opened.append):
            for link in card.sources.links:
                link.click()
            mods_doctor.open_source("https://evil.example/x")
        self.assertEqual(sorted(url.host() for url in opened), ["ark.wiki.gg", "steamcommunity.com"])


class LinkAllowlist(unittest.TestCase):
    def test_only_the_servers_research_domains_and_sharever_open(self):
        from sharever_connect.views.mods_doctor import source_host
        good = ("https://steamcommunity.com/sharedfiles/filedetails/?id=731604991",
                "https://www.steamcommunity.com/workshop/filedetails/discussion/731604991/1/",
                "https://ark.wiki.gg/wiki/Mod:Primal_Fear", "https://sharever.app/help",
                "https://help.sharever.app/x", "https://ark.fandom.com/wiki/Mods",
                "https://survivetheark.com/index.php?/forums/", "https://www.curseforge.com/ark/mods/x",
                "https://github.com/someone/mod/releases", "https://www.reddit.com/r/ARK/comments/x/")
        bad = ("https://evil.example/x", "http://steamcommunity.com/sharedfiles/filedetails/?id=1",
               "http://github.com/someone/mod", "https://github.com@evil.example/x",
               "https://github.com.evil.example/x", "https://gist.github.com/x", "https://old.reddit.com.evil.io/x",
               "https://evil.io/github.com/x", "https://fandom.com/wiki/x", "https://www.ark.fandom.com.x/y",
               "https://steamcommunity.com.evil.example/sharedfiles/",
               "https://evilsteamcommunity.com/sharedfiles/x", "https://a.com@steamcommunity.com/sharedfiles/x",
               "https://steamcommunity.com:444/sharedfiles/x", "https://ark.wiki.gg.evil.example/x",
               "javascript:alert(1)", "file:///C:/x", "", None)
        for url in good:
            with self.subTest(url=url):
                self.assertTrue(source_host(url))
        for url in bad:
            with self.subTest(url=url):
                self.assertEqual(source_host(url), "")

from tests import test_ui  # noqa: E402  (the Worlds page in a real window)

NAME = "<b>x</b>"     # a crew, member, host or world name that looks like markup
TITLE = "<i>y</i>"    # a world title that looks like markup


def tips(root):
    """Every tooltip on ``root`` and under it (buttons, labels and menu actions)."""
    from PySide6.QtGui import QAction
    widgets = [root] + root.findChildren(QWidget)
    return [w.toolTip() for w in widgets + root.findChildren(QAction) if w.toolTip()]


class TooltipNames(Base):
    """22 Dec review: names and titles in tooltips show as written. Qt draws a tooltip that looks like HTML as
    HTML, so each one goes through plain_tip: escaped, never bold or italic."""

    def assert_literal(self, tip, *words):
        from sharever_connect.components import plain_tip, tip_words
        self.assertTrue(tip, "the tooltip is set")
        if QtGui.mightBeRichText(tip):
            self.assertNotIn("<b>", tip)
            self.assertNotIn("<i>", tip)
            self.assertIn("&lt;", tip)
        shown = tip_words(tip)
        for word in words:
            self.assertIn(word, shown, "the name shows as its own characters")
        self.assertEqual(plain_tip(shown), tip, "the tip is plain_tip's form of its words")

    def test_member_and_host_names_in_network_rows(self):
        from PySide6.QtWidgets import QPushButton
        from sharever_connect.network_link import NetworkMember
        from sharever_connect.views.network import CrewWorldsCard, MemberRow
        row = MemberRow(NetworkMember(NAME, "connected", "direct", 38, 0, "good", is_host=True))
        self.addCleanup(row.deleteLater)
        self.assert_literal(row.host.toolTip(), NAME)
        join = QPushButton()
        self.addCleanup(join.deleteLater)
        CrewWorldsCard.update_join(join, SimpleNamespace(host_name=NAME, running=False, name=TITLE), False)
        self.assert_literal(join.toolTip(), NAME)
        friend = SimpleNamespace(host_name=NAME, running=True, name=TITLE, target=lambda: ("10.0.0.2", 7777))
        CrewWorldsCard.update_join(join, friend, False)
        self.assert_literal(join.toolTip(), TITLE)

    def test_web_world_names_in_start_stop_and_elsewhere_tips(self):
        from sharever_connect.views.web_worlds import WebWorlds
        host = QWidget()
        self.addCleanup(host.deleteLater)
        web = WebWorlds(SimpleNamespace(social=None, hosting=None, preparation=None, crew=None), host)
        base = {"worldId": "w", "name": TITLE, "hostName": NAME, "hostDeviceId": "d"}
        stop = web.play_button({**base, "status": "running", "hostIsThisDevice": True})
        self.assert_literal(stop.toolTip(), TITLE)
        elsewhere = web.play_button({**base, "status": "starting"})
        self.assert_literal(elsewhere.toolTip(), NAME)
        web.starting.add("w")
        here = web.play_button({**base, "status": "starting", "startingOn": {"deviceId": "me"},
                                "hostIsThisDevice": False})
        if here is not None:
            self.assert_literal(here.toolTip())
        web.starting.discard("w")
        web.found = {"w": True}
        found = web.play_button({**base, "status": "stopped"})
        self.assert_literal(found.toolTip(), TITLE)
        web.found = {}
        start = web.play_button({**base, "status": "stopped", "role": "owner"})
        self.assert_literal(start.toolTip())
        self.assertNotIn("<i>", start.toolTip())


class WorldsPageTips(test_ui.ScreenTests):
    """The Worlds page's crew name, world titles and crew copies, in a real window with fake data."""
    locals().update({n: None for n in dir(test_ui.ScreenTests) if n.startswith("test_")})

    def test_crew_name_and_titles_on_the_worlds_page(self):
        from sharever_connect.ark_worlds import World
        from sharever_connect.crew_hosting import CrewCopy
        from sharever_connect.views.common import WORLDS
        check = TooltipNames.assert_literal
        window = self.make(test_ui.IDLE)
        view = window.views[WORLDS]
        line = view.web_row({"worldId": "11111111-0000-4000-8000-000000000009", "name": TITLE, "crewName": NAME,
                             "mapId": "TheIsland", "status": "stopped", "role": "member", "hostName": NAME,
                             "hostDeviceId": "pc-2", "revision": 1})
        self.addCleanup(line.deleteLater)
        crew = [tip for tip in tips(line) if tip_words_of(tip).startswith("Crew: ")]
        self.assertEqual(len(crew), 1, "the crew name has its tooltip")
        check(self, crew[0], NAME)
        for tip in tips(line):
            check(self, tip)
        row = view.world_row(World("k" * 32, "TheIsland", TITLE, "x"), False, "Stopped", "")
        self.addCleanup(row.deleteLater)
        starts = [tip for tip in tips(row) if tip_words_of(tip).startswith("Start ")]
        self.assertTrue(starts, "Start has its tooltip")
        check(self, starts[0], TITLE)
        for tip in tips(row):
            check(self, tip)
        copy = CrewCopy("c" * 32, TITLE, "Ragnarok", None, 3, 4)
        window.ctx.crew = SimpleNamespace(available=True, starting=None, pulling=None, copies=lambda: [copy])
        self.assertFalse(view.web.available, "no sharever.app worlds here: crew copies show")
        view.crew_signature = None
        view.refresh_crew()
        continues = [tip for tip in tips(view.crew_card) if tip_words_of(tip).startswith("Continue ")]
        self.assertEqual(len(continues), 1, "Start here has its tooltip")
        check(self, continues[0], TITLE)


def tip_words_of(tip):
    from sharever_connect.components import tip_words
    return tip_words(tip)


class TooltipGuard(unittest.TestCase):
    """No new setToolTip shows text from elsewhere raw: its argument is a string, an UPPER_CASE constant,
    plain_tip(...), or a choice between those, unless it is on this list with the reason it is safe."""

    ALLOWED = {
        ("components.py", "text"): "set_tip: the helper; its callers pass plain_tip(...) or constants",
        ("components.py", "words"): "Search and icon buttons: the app's own words",
        ("components.py", "tip"): "LinkLine: the app's own words (Roadmap's share line)",
        ("popover.py", "action.toolTip() if action.toolTip() != action.text() else ''"):
            "copies a tooltip already set (escaping again would show the escape)",
        ("title_bar.py", "name"): "caption buttons: Minimize, Maximize, Restore, Close",
        ("views/admin_reports.py", "when(at)"): "a time the app formats",
        ("views/guide.py", "tip"): "the guide's own words",
        ("views/help.py", "line"): "Help's built-in answers",
        ("views/home.py", "self.line.text()"): "the tour's own words",
        ("views/home.py", "name"): "the tour's stops",
        ("views/hosting.py", "self.amount.text()"): "a percent and a speed the app formats",
        ("views/hosting.py", "tip"): "CPU, Memory and Disk hints",
        ("views/mods_admin.py", "f'Reported lists: {gate.open} waiting' if gate.open else 'Reported lists'"):
            "a count",
        ("views/network.py", "detail"): "warnings_text: the app's warning words and numbers",
        ("views/network.py", "transfer_tip(item)"): "six hex characters of a checksum",
        ("views/refresh_feedback.py", "getattr(self, 'tip', self.button.toolTip())"):
            "puts back the button's own tooltip",
        ("views/reports_view.py", "time.strftime('%d %b %Y, %H:%M', time.localtime(at)) if at else ''"):
            "a time the app formats",
        ("views/roadmap.py", "voters_line(count)"): "a count",
        ("views/settings.py", "sponsors_url"): "a fixed link (SUPPORT_LINKS)",
        ("views/settings.py", "tip"): "the auto stop hint",
        ("views/support.py", "f'Copy my Discord name ({name})'"): "the app's fixed Discord name",
        ("views/support.py", "f'{detail}. Opens {url}'"): "SUPPORT_LINKS and OPTIONS: fixed words and links",
        ("views/support.py", "f'Copy {SITE_LINK} to send to a friend'"): "a fixed link",
        ("views/support.py", "f'Opens {SOURCE_URL}'"): "a fixed link",
        ("views/world_page.py", "action.toolTip()"): "copies a tooltip already set",
        ("views/world_page.py", "item.why"): "the menu's own reasons",
        ("views/worlds.py", "tip"): "WhereRow: the delete dialog's own words",
        ("views/worlds.py", "mods.check.toolTip()"): "copies a tooltip already set",
        ("views/worlds.py", "blocked"): "delete_blocked_reason: the app's own words",
        ("views/worlds.py", "hint"): "PLAY_SWITCHES and quick fact hints: the app's own words",
        ("window.py", "f'Reported lists: {count} waiting' if count else 'Reported lists'"): "a count",
        ("window.py", "f'Worlds · {word} on this PC' if live else 'Worlds'"): "the app's status word",
        ("window.py", "f'Sharever Connect · {status}' if live else 'Sharever Connect'"):
            "the tray: Windows shows its tooltip as plain text, so escaping would show the escape",
        ("window.py", "words or name"): "sidebar page names",
        ("window.py", "('Expand' if icons else 'Collapse') + ' the sidebar'"): "the app's own words",
    }

    @staticmethod
    def safe(node):
        import ast
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return True
        if isinstance(node, ast.Name) and node.id.isupper():
            return True
        if isinstance(node, ast.IfExp):
            return TooltipGuard.safe(node.body) and TooltipGuard.safe(node.orelse)
        if isinstance(node, ast.BoolOp):
            return all(TooltipGuard.safe(value) for value in node.values)
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "plain_tip"

    def test_every_tooltip_from_elsewhere_goes_through_plain_tip(self):
        import ast
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / "sharever_connect"
        found, seen = [], set()
        for path in sorted(root.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "setToolTip" and node.args):
                    continue
                if self.safe(node.args[0]):
                    continue
                key = (path.relative_to(root).as_posix(), ast.unparse(node.args[0]))
                seen.add(key)
                if key not in self.ALLOWED:
                    found.append(f"{key[0]}:{node.lineno}: setToolTip({key[1]})")
        self.assertEqual(found, [], "wrap text from elsewhere in plain_tip, or add it here with its reason")
        self.assertEqual(sorted(set(self.ALLOWED) - seen), [], "an allowlist entry no longer used")

    def test_the_guard_catches_a_raw_name(self):
        import ast
        self.assertFalse(self.safe(ast.parse("f'Crew: {name}'", mode="eval").body))
        self.assertFalse(self.safe(ast.parse("world.title", mode="eval").body))
        self.assertTrue(self.safe(ast.parse("plain_tip(f'Crew: {name}')", mode="eval").body))
        self.assertTrue(self.safe(ast.parse("JOIN_TIP if x else 'Join'", mode="eval").body))

    def test_tip_words_undoes_plain_tip(self):
        from sharever_connect.components import plain_tip, tip_words
        for text in (NAME, TITLE, "Start <i>y</i> on this PC", "Plain words", "", "a\nb <b>c</b>"):
            with self.subTest(text=text):
                self.assertEqual(tip_words(plain_tip(text)), text)


if __name__ == "__main__":
    unittest.main()
