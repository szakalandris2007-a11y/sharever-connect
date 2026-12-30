"""The live line (live.py), kept connections (http_reuse) and the parts that read again when nudged. The line runs
against a small Supabase Realtime stand-in on this PC: real sockets, real WebSocket frames, no internet."""

import base64
import hashlib
import json
import socket
import struct
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from sharever_connect import live as L
from sharever_connect.friends_feed import CREWS_EVERY, FRIENDS_EVERY, FriendsFeed, LIVE_EVERY
from sharever_connect.http_reuse import KeepAlive
from sharever_connect.social import SocialClient, SocialError
from sharever_network.supervisor import LOOK_GAP

DEVICE = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
WORLD = "00000000-0000-4000-8000-000000000050"
TOPIC = "sv:" + "a" * 64


class Realtime:
    """One listening socket; every connection speaks just enough Phoenix."""

    def __init__(self):
        self.server = socket.create_server(("127.0.0.1", 0))
        self.lines, self.joins, self.paths = [], [], []
        self.refuse = self.silent = False
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(sock,), daemon=True).start()

    def serve(self, sock):
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                head += sock.recv(4096)
            self.paths.append(head.split(b" ")[1].decode())
            key = next(line.split(b": ")[1] for line in head.split(b"\r\n") if line.lower().startswith(b"sec-websocket-key"))
            accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest())
            sock.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            self.lines.append(sock)
            while True:
                message = json.loads(self.read(sock))
                if message["event"] == "phx_join":
                    self.joins.append(message)
                if not self.silent:
                    self.say(sock, message["topic"], "phx_reply",
                             {"status": "error" if self.refuse else "ok", "response": {}}, message["ref"])
        except (OSError, ValueError, StopIteration, struct.error):
            sock.close()

    @staticmethod
    def exact(sock, count):
        data = b""
        while len(data) < count:
            more = sock.recv(count - len(data))
            if not more:
                raise OSError("gone")
            data += more
        return data

    def read(self, sock):
        while True:
            first, second = self.exact(sock, 2)
            assert second & 0x80, "a client always masks"
            size = second & 0x7F
            if size == 126:
                size = struct.unpack(">H", self.exact(sock, 2))[0]
            mask, data = self.exact(sock, 4), self.exact(sock, size)
            if first & 0x0F == 1:
                return bytes(b ^ mask[i & 3] for i, b in enumerate(data))

    @staticmethod
    def frame(sock, data, opcode=1, last=True):
        size = len(data)
        head = bytes([(0x80 if last else 0) | opcode]) + (bytes([size]) if size < 126 else
                                                          bytes([126]) + struct.pack(">H", size))
        sock.sendall(head + data)

    def say(self, sock, topic, event, payload, ref=None):
        self.frame(sock, json.dumps({"topic": topic, "event": event, "payload": payload, "ref": ref}).encode())

    def nudge(self, kind, topic=TOPIC, **payload):
        for sock in list(self.lines):
            try:
                self.say(sock, "realtime:" + topic, "broadcast", {"event": kind, "payload": payload, "type": "broadcast"})
            except OSError:
                pass

    def open_socket(self, _host, _port):
        return socket.create_connection(self.server.getsockname())

    def close(self):
        self.server.close()
        for sock in self.lines:
            sock.close()


def wait(ready, seconds=5.0):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        app = QApplication.instance()
        if app is not None:
            app.processEvents()
        if ready():
            return True
        time.sleep(0.005)
    return False


class LineTests(unittest.TestCase):
    def setUp(self):
        self.server = Realtime()
        self.addCleanup(self.server.close)
        self.asked, self.came, self.states = [], [], []
        self.topic, self.trouble = TOPIC, None

        def ask(hello):
            self.asked.append(hello)
            if self.trouble is not None:
                raise self.trouble
            if hello:
                threading.Timer(0.02, lambda: self.server.nudge("hello", d=DEVICE)).start()
            return {"topic": self.topic, "url": "wss://realtime.example/realtime/v1/websocket", "key": "public"}

        self.line = L.LiveLine(ask, lambda *nudge: self.came.append(nudge), self.states.append,
                               connect=lambda url: L.WebSocket(url, open_socket=self.server.open_socket),
                               device=lambda: DEVICE)
        self.addCleanup(self.line.stop)

    def open(self):
        self.line.start()
        self.assertTrue(wait(lambda: self.states == [True]))

    def test_open_join_hello_then_nudges(self):
        self.open()
        self.assertEqual(self.asked, [False, True])
        self.assertIn("apikey=public", self.server.paths[0])
        self.assertEqual(self.server.joins[0]["topic"], "realtime:" + TOPIC)
        self.assertFalse(self.server.joins[0]["payload"]["config"]["private"])
        self.assertEqual(self.came, [("all", "", "")])   # what changed while there was no line
        started = time.monotonic()
        self.server.nudge("worlds", w=WORLD.upper())
        self.assertTrue(wait(lambda: len(self.came) == 2))
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(self.came[1], ("worlds", WORLD, ""))

    def test_another_pcs_hello_proves_nothing(self):
        def ask(hello):
            if hello:
                threading.Timer(0.02, lambda: self.server.nudge("hello", d=OTHER)).start()
            return {"topic": TOPIC, "url": "wss://x/s", "key": "k"}

        self.line.ask = ask
        self.line.start()
        self.assertTrue(wait(lambda: self.server.joins))
        self.assertFalse(wait(lambda: self.states, 0.4))

    def test_odd_messages_do_nothing(self):
        self.open()
        sock = self.server.lines[0]
        self.server.nudge("format-disk", w=WORLD)                       # an unknown kind
        self.server.nudge("worlds", topic="sv:" + "b" * 64, w=WORLD)     # another topic
        for raw in (b"[]", b"{", b'{"event":"broadcast","payload":5}', b"\xff\xfe"):
            self.server.frame(sock, raw)
        self.server.nudge("worlds", w="../../x", d=7)                    # an id that isn't one is dropped
        self.assertTrue(wait(lambda: len(self.came) == 2))
        self.assertEqual(self.came[1], ("worlds", "", ""))

    def test_a_message_in_two_frames_with_a_pause_and_a_ping(self):
        self.open()
        sock = self.server.lines[0]
        text = json.dumps({"topic": "realtime:" + TOPIC, "event": "broadcast", "ref": None,
                           "payload": {"event": "friends", "payload": {}}}).encode()
        self.server.frame(sock, text[:20], last=False)
        self.server.frame(sock, b"hi", opcode=9)
        time.sleep(1.2)   # longer than one look at the socket
        self.server.frame(sock, text[20:], opcode=0)
        self.assertTrue(wait(lambda: ("friends", "", "") in self.came))

    def test_lost_line_says_so_and_comes_back(self):
        with patch.object(L, "RETRY_FIRST", 0.1):
            self.open()
            self.server.lines[0].shutdown(socket.SHUT_RDWR)
            self.assertTrue(wait(lambda: self.states == [True, False, True]))
        self.assertEqual(self.came.count(("all", "", "")), 2)   # everything is read again: a nudge may be lost

    def test_a_new_topic_opens_a_new_line(self):
        self.open()
        self.topic = "sv:" + "c" * 64
        self.server.nudge("topic")
        self.assertTrue(wait(lambda: len(self.server.joins) == 2))
        self.assertEqual(self.server.joins[1]["topic"], "realtime:" + self.topic)

    def test_silence_ends_the_line(self):
        with patch.object(L, "BEAT_EVERY", 0.3), patch.object(L, "RETRY_FIRST", 60):
            self.open()
            self.server.silent = True
            self.assertTrue(wait(lambda: self.states == [True, False]))

    def test_no_live_line_on_the_website(self):
        self.trouble = L.Absent()
        self.line.start()
        self.assertTrue(wait(lambda: self.asked))
        time.sleep(0.1)
        self.assertEqual((self.asked, self.states, self.server.paths), ([False], [], []))

    def test_refused_join(self):
        self.server.refuse = True
        self.line.start()
        self.assertTrue(wait(lambda: self.server.joins))
        self.assertFalse(wait(lambda: self.states, 0.3))

    def test_only_tls(self):
        for url in ("ws://x/y", "https://x", "wss:///x"):
            with self.assertRaises(L.LineError):
                L.WebSocket(url)

    def test_stop_is_quick(self):
        self.open()
        self.line.stop()
        self.line.thread.join(2)
        self.assertFalse(self.line.thread.is_alive())


class QtCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])


class GateTests(QtCase):
    def test_first_at_once_the_rest_together_and_never_lost(self):
        ran = []
        gate = L.Gate(lambda: ran.append(time.monotonic()), 0.2)
        for _ in range(20):
            gate.ask()
        self.assertEqual(len(ran), 1)
        self.assertTrue(wait(lambda: len(ran) == 2, 2))
        self.assertFalse(wait(lambda: len(ran) > 2, 0.4))
        self.assertGreaterEqual(ran[1] - ran[0], 0.19)

    def test_not_now_is_tried_again_and_trouble_stays_inside(self):
        answers = [False, None]
        gate = L.Gate(lambda: answers.pop(0), 0.1)
        gate.ask()
        self.assertTrue(wait(lambda: not answers, 2))
        with self.assertLogs("sharever_connect.live", "ERROR"):
            L.Gate(lambda: 1 / 0, 0.1).ask()


class FakeLine:
    def __init__(self, ask, report, state, *, device):
        self.report, self.state, self.on, self.thread, self.calls = report, state, False, None, []

    def __getattr__(self, name):
        if name in ("start", "stop", "retry_now", "reopen"):
            return lambda: self.calls.append(name)
        raise AttributeError(name)


class LiveTests(QtCase):
    def make(self, client=None):
        live = L.Live(client or SimpleNamespace(), SimpleNamespace(device_id=DEVICE), line=FakeLine)
        self.addCleanup(live.close)
        return live

    def test_a_kind_reaches_its_reader_and_all_reaches_each_once(self):
        live, ran, told = self.make(), [], []
        live.when(("worlds", "crews"), lambda: ran.append("list"), 0.05)
        live.when(("friends",), lambda: ran.append("friends"), 0.05)
        live.nudged.connect(lambda kind, world: told.append((kind, world)))
        live.line.report("worlds", WORLD, "")
        self.assertTrue(wait(lambda: told))
        self.assertEqual((ran, told), (["list"], [("worlds", WORLD)]))
        time.sleep(0.1)
        ran.clear()
        live.refresh_all()
        self.assertEqual(sorted(ran), ["friends", "list"])

    def test_errors_become_absent_or_a_pause(self):
        def fail(code):
            def topic(_hello):
                raise SocialError(code)
            return self.make(SimpleNamespace(live_topic=topic))

        self.assertRaises(L.Absent, fail("not_found").ask, False)
        self.assertRaises(L.LineError, fail("rate_limited").ask, False)
        plain = self.make(SimpleNamespace(live_topic=lambda hello: {"topic": TOPIC, "url": "ws://x", "key": "k"}))
        self.assertRaises(L.LineError, plain.ask, False)

    def test_leaving_is_told_and_never_holds_the_quit(self):
        told = []
        self.make(SimpleNamespace(live_leave=lambda: told.append(1))).close(leave=True)
        self.assertEqual(told, [1])
        started = time.monotonic()
        self.make(SimpleNamespace(live_leave=lambda: time.sleep(4))).close(leave=True)
        self.assertLess(time.monotonic() - started, 3)


class AttachTests(QtCase):
    def setUp(self):
        self.calls = calls = []
        self.session = SimpleNamespace(device_id=DEVICE, report_now=lambda: calls.append("beat"))
        self.worker = SimpleNamespace(fetch_now=lambda: calls.append("fetch"))
        supervisor = SimpleNamespace(look_now=lambda world: calls.append(("look", world)))
        hosting = SimpleNamespace(network=SimpleNamespace(supervisor=supervisor), crew_fetching=False,
                                  refresh_crew_worlds=lambda force: calls.append("joinable") or True)
        feed = SimpleNamespace(friends_changed=lambda: calls.append("friends"), crews_changed=lambda: calls.append("crews"),
                               load_profile=lambda: calls.append("profile"))
        web = SimpleNamespace(read_again=lambda: calls.append("list"))
        ctx = SimpleNamespace(hosting=hosting, friends=feed, device=None,
                              crew=SimpleNamespace(jobs=SimpleNamespace(worker=self.worker)))
        self.live = L.attach(L.Live(SimpleNamespace(), self.session, line=FakeLine),
                             SimpleNamespace(ctx=ctx, views=(SimpleNamespace(), SimpleNamespace(web=web))))
        self.addCleanup(self.live.close)
        self.assertIs(ctx.live, self.live)

    def after(self, *nudge):
        self.calls.clear()
        self.live._take(*nudge)
        return self.calls

    def test_each_nudge_reads_what_it_should(self):
        self.assertEqual(self.after("friends", "", ""), ["friends"])
        self.assertEqual(self.after("worlds", WORLD, ""), ["list", "joinable"])
        self.assertEqual(self.after("commands", WORLD, DEVICE), ["fetch"])
        self.assertEqual(self.after("commands", WORLD, OTHER), [])            # another PC's work
        self.assertEqual(self.after("commands", WORLD, ""), ["beat"])         # a handover
        self.assertEqual(self.after("net", WORLD, OTHER), [("look", WORLD)])
        self.assertEqual(self.after("net", WORLD, DEVICE), [])                # this PC's own announce
        self.assertEqual(self.after("account", "", ""), ["beat", "profile"])

    def test_a_burst_is_one_read_now_and_one_later(self):
        self.calls.clear()
        for _ in range(30):
            self.live._take("friends", "", "")
        self.assertEqual(self.calls, ["friends"])
        self.assertTrue(self.live.gates["friends"][0].timer.isActive())


class FeedTests(QtCase):
    def feed(self):
        social = SimpleNamespace(client=SimpleNamespace(friends=None, crews=None), busy=0, available=True,
                                 changed=SimpleNamespace(connect=lambda _s: None), friends=None, crews=(), sent=[])
        social._submit = lambda work, done, read=False: social.sent.append(done) or True
        clock = SimpleNamespace(now=100.0)
        feed = FriendsFeed(social, now=lambda: clock.now)
        return feed, social, clock

    def test_a_nudge_reads_now_and_one_during_a_read_reads_again(self):
        feed, social, clock = self.feed()
        feed.friends_due = feed.crews_due = 500
        feed.friends_changed()
        self.assertTrue(feed.reading)
        self.assertEqual(len(social.sent), 1)
        feed.friends_changed()   # while that read is under way
        self.assertEqual((len(social.sent), feed.friends_due), (1, 0.0))   # due again: _next takes it

    def test_too_many_is_respected(self):
        feed, social, _clock = self.feed()
        feed.interval, feed.friends_due = 60, 500
        feed.friends_changed()
        self.assertEqual((social.sent, feed.friends_due), ([], 500))

    def test_slower_looks_only_while_the_line_is_proven(self):
        feed, _social, _clock = self.feed()
        self.assertEqual(feed.friends_every(), FRIENDS_EVERY)
        feed.live = lambda: True
        self.assertEqual(feed.friends_every(), LIVE_EVERY)
        self.assertGreater(CREWS_EVERY, 0)


class PageTests(QtCase):
    """The parts of a page that read again by themselves, and draw only when something changed."""

    def test_people_shows_who_joined_without_reopening(self):
        from tests.test_world_people_tab import FRIEND, OWNER, PLAYER, WORLD as HOME, PeopleSocial, WorldPeopleTab
        social = PeopleSocial((OWNER,))
        tab = WorldPeopleTab(("web", {"worldId": HOME, "role": "owner"}), social, social.call, lambda *_: None)
        self.addCleanup(tab.close)
        with patch("sharever_connect.views.world_people.PEOPLE_GAP", 0):
            tab.show()
            before = tab.members
            tab.nudged("members", HOME)
            self.assertIs(tab.members, before)   # nothing changed: not drawn again
            social.list = (OWNER, PLAYER)
            tab.nudged("members", OTHER)         # another world's change
            tab.nudged("worlds", HOME)
            self.assertEqual(len(tab.members), 1)
            tab.nudged("members", HOME)
            self.assertEqual([p.label for p in tab.members], [OWNER.label, PLAYER.label])
            tab.hide()
            social.list = (OWNER, PLAYER, FRIEND)
            tab.nudged("members", HOME)
            self.assertEqual(len(tab.members), 2)   # off screen: read when it shows again
            self.assertFalse(tab.again.isActive())
            tab.show()
            self.assertEqual(len(tab.members), 3)

    def test_people_nudges_close_together_are_not_lost(self):
        from tests.test_world_people_tab import OWNER, PLAYER, WORLD as HOME, PeopleSocial, WorldPeopleTab
        social = PeopleSocial((OWNER,))
        tab = WorldPeopleTab(("web", {"worldId": HOME, "role": "owner"}), social, social.call, lambda *_: None)
        self.addCleanup(tab.close)
        with patch("sharever_connect.views.world_people.PEOPLE_GAP", 0.3):
            tab.show()
            social.list = (OWNER, PLAYER)
            tab.nudged("members", HOME)
            self.assertTrue(wait(lambda: len(tab.members) == 2, 2))

    def test_who_plays_shows_by_itself(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from sharever_connect.player_history import PlayerHistory
        from tests.test_world_players import ANNA, BELA, FakeHost, WorldPlayers
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        host = FakeHost([ANNA])
        part = WorldPlayers(host, PlayerHistory(Path(folder.name) / "seen.json"), "island", True, lambda *_: None)
        self.addCleanup(part.close)
        part.show()
        drawn = []
        part.show_now = lambda: drawn.append(1)
        host.poll()
        self.assertEqual(drawn, [], "the same people: nothing drawn again")
        host.playing.append(BELA)
        host.poll()
        self.assertEqual((drawn, part.playing), ([1], [ANNA, BELA]))
        part.hide()
        host.playing.remove(ANNA)
        host.poll()
        self.assertEqual(drawn, [1], "nothing is drawn while the tab is away")
        part.show()
        self.assertEqual((drawn, part.playing), ([1, 1], [BELA]), "and it is right the moment it is back")

    def test_worlds_list_reads_on_a_nudge_and_looks_less_while_live(self):
        from PySide6.QtWidgets import QWidget
        from sharever_connect.views.web_worlds import LIST_GAP, LIVE_GAP, WebWorlds
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        web = WebWorlds(SimpleNamespace(social=None, hosting=None, preparation=None, crew=None), parent)
        self.assertIsNone(web.read_again())   # not linked: nothing to read, and no trying again
        reads = []
        with patch.object(WebWorlds, "available", True), patch.object(web, "load", lambda quiet=False: reads.append(1) or True):
            web.loaded_at = time.monotonic() - LIST_GAP - 1
            web.live = lambda: True
            web.refresh(load=True)
            self.assertEqual(reads, [])
            web.live = lambda: False
            web.refresh(load=True)
            self.assertEqual(reads, [1])
            self.assertIsNone(web.read_again())
            self.assertEqual(reads, [1, 1])
        self.assertGreater(LIVE_GAP, LIST_GAP)

    def test_a_list_nobody_asked_for_is_told_only_when_it_changed(self):
        from PySide6.QtWidgets import QWidget
        from sharever_connect.views.web_worlds import QUIET_MOST, WebWorlds
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        answers, told = [], []
        social = SimpleNamespace(call=lambda _path, _body, done, *_: answers.append(done) or True)
        web = WebWorlds(SimpleNamespace(social=social, hosting=None, preparation=None, crew=None), parent)
        web.changed.connect(lambda: told.append(web.loading))

        def answer(name=None, error=None):
            answers.pop()({"worlds": [{"worldId": WORLD, "name": name, "status": "offline"}]} if name else None, error,
                          "network" if error else "")
            seen, told[:] = list(told), []
            return seen

        with patch.object(WebWorlds, "available", True):
            self.assertTrue(web.load(quiet=True))         # the first list always shows that it loads
            self.assertEqual(answer("Island"), [True, False])
            self.assertTrue(web.load(quiet=True))
            self.assertFalse(web.loading)
            self.assertEqual(answer("Island"), [])        # as it was: nothing on screen moves
            web.load(quiet=True)
            self.assertEqual(answer("The Island"), [False])
            self.assertEqual(web.worlds[0]["name"], "The Island")
            web.load(quiet=True)
            self.assertFalse(web.load())                  # Refresh pressed meanwhile: it shows, and it ends
            self.assertTrue(web.loading)
            self.assertEqual(answer("The Island"), [True, False])
            web.load()
            self.assertEqual(answer("The Island"), [True, False])
            web.load(quiet=True)
            web.told_at -= QUIET_MOST + 1
            self.assertEqual(answer("The Island"), [False])
            web.load(quiet=True)
            self.assertEqual(answer(error="No connection"), [False])


class LaneTests(QtCase):
    """SocialModel: changes one after another, reads beside each other, and never an older state shown."""

    def model(self, client):
        from sharever_connect.social_qt import SocialModel
        from tests.test_friends import session
        client.probe_features = lambda: ("yes", "player")
        model = SocialModel(client, session(13))
        self.addCleanup(model.close)
        return model

    def test_a_slow_change_holds_no_other_page_up_but_a_later_read_waits_for_it(self):
        answer, got = threading.Event(), []
        self.addCleanup(answer.set)
        model = self.model(SimpleNamespace())
        early = threading.Event()
        model._submit(lambda: early.wait(3) and "early", lambda r, e: got.append(r), read=True)
        model._submit(lambda: answer.wait(3) and "change", lambda r, e: got.append(r))
        model._submit(lambda: "later", lambda r, e: got.append(r), read=True)
        early.set()
        self.assertTrue(wait(lambda: got == ["early"], 2))      # beside the change that still waits
        self.assertFalse(wait(lambda: len(got) > 1, 0.3))       # asked after the change: it must see it
        answer.set()
        self.assertTrue(wait(lambda: len(got) == 3, 2))

    def test_a_read_a_change_overtook_reads_again(self):
        site, reads, got = {"friends": 1}, [], []
        started, change_done = threading.Event(), threading.Event()
        model = self.model(SimpleNamespace())

        def read():
            seen = site["friends"]
            reads.append(seen)
            started.set()
            change_done.wait(3)
            return seen

        def change():
            site["friends"] = 2

        model._submit(read, lambda r, e: got.append(r), read=True)
        self.assertTrue(started.wait(2))
        model._submit(change, lambda r, e: change_done.set())
        self.assertTrue(wait(lambda: got, 3))
        self.assertEqual((reads, got), ([1, 2], [2]))

    def test_closing_with_a_change_waiting_leaves_no_thread_behind(self):
        hold = threading.Event()
        model = self.model(SimpleNamespace())
        model._submit(lambda: hold.wait(3), lambda *_: None)
        model._submit(lambda: 1, lambda *_: None)
        model._submit(lambda: 2, lambda *_: None, read=True)
        model.close()
        started = time.monotonic()
        model.readers.shutdown(wait=True)
        self.assertLess(time.monotonic() - started, 1.5)
        hold.set()

    def test_probes_run_once_and_beside_the_first_list(self):
        slow, asked, got = threading.Event(), [], []
        self.addCleanup(slow.set)
        client = SimpleNamespace(parity=lambda path, body: {"path": path})
        model = self.model(client)
        model.features.probe = lambda: asked.append(1) or slow.wait(3) and ("yes", "player")
        for _ in range(3):
            model.call("worlds/list", {}, lambda reply, *_: got.append(reply))
        self.assertTrue(wait(lambda: len(got) == 3, 2))
        self.assertEqual(asked, [1])


class OldAnswerTests(QtCase):
    def test_a_list_asked_earlier_never_says_a_newer_world_is_gone(self):
        from sharever_connect.social_qt import SocialModel
        from tests.test_friends import session
        model = SocialModel(SimpleNamespace(), session(13))
        self.addCleanup(model.close)
        model.account = lambda: "me"

        class Listed(dict):
            whole = True

        new, old = Listed(worlds=[{"worldId": WORLD}, {"worldId": OTHER}]), Listed(worlds=[{"worldId": WORLD}])
        model._took_worlds(new, "me", 20.0)
        model._took_worlds(old, "me", 10.0)
        self.assertFalse(model.gone_world(OTHER))
        model._took_worlds(old, "me", 30.0)
        self.assertTrue(model.gone_world(OTHER))


class RoomTests(unittest.TestCase):
    def client(self, *answers):
        self.calls = []

        def opener(request, timeout=None):
            self.calls.append(request.full_url)
            answer = answers[min(len(self.calls), len(answers)) - 1]
            if isinstance(answer, Exception):
                raise answer
            return answer

        return SocialClient("https://x", lambda: "t", opener=opener)

    def test_a_broken_connection_is_asked_once_more_for_a_read_only(self):
        client = self.client(urllib.error.URLError("reset"))
        self.assertRaises(SocialError, client.friends)
        self.assertEqual(len(self.calls), 2)
        self.calls.clear()
        with self.assertRaises(SocialError) as caught:
            client.respond(WORLD, True)
        self.assertEqual((caught.exception.code, len(self.calls)), ("network", 1))

    def test_a_refusal_is_not_asked_again(self):
        client = self.client(urllib.error.HTTPError("u", 429, "x", {}, None))
        self.assertRaises(SocialError, client.friends)
        self.assertEqual(len(self.calls), 1)

    def test_quiet_reads_leave_room_for_the_player(self):
        client = self.client(urllib.error.HTTPError("u", 403, "x", {}, None))
        for _ in range(20):
            self.assertTrue(client.room("social"))
            self.assertRaises(SocialError, client.friends)
        self.assertFalse(client.room("social"))
        self.assertTrue(client.room("parity"))
        client.sent["social"] = type(client.sent["social"])([time.monotonic() - 61] * 30)
        self.assertTrue(client.room("social"))


class SupervisorLookTests(unittest.TestCase):
    def test_look_now_brings_the_round_forward_at_most_every_few_seconds(self):
        from sharever_network.supervisor import NetworkSupervisor as Supervisor
        looks = Supervisor.__new__(Supervisor)
        looks._lock, looks._wake = threading.Lock(), threading.Event()
        far = time.monotonic() + 100
        looks._desired, looks._next, looks._look, looks._looked = {WORLD: {}}, {WORLD: far}, set(), {}
        self.assertFalse(looks.look_now(OTHER))
        self.assertTrue(looks.look_now(WORLD))
        self.assertLessEqual(looks._next[WORLD], time.monotonic())
        looks._next[WORLD] = far
        looks.look_now(WORLD)
        self.assertGreater(looks._next[WORLD], time.monotonic() + LOOK_GAP - 1)


class Site(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.seen.append(self.client_address)
        code = {"/e": 429, "/r": 302}.get(self.path, 200)
        body = b'{"path":"%s"}' % self.path.encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        if code == 302:
            self.send_header("Location", "/ok")
        self.end_headers()
        self.wfile.write(body)
        if self.path == "/bye":
            self.close_connection = True

    def log_message(self, *_):
        pass


class KeepAliveTests(unittest.TestCase):
    def setUp(self):
        self.site = ThreadingHTTPServer(("127.0.0.1", 0), Site)
        self.site.seen = []
        threading.Thread(target=self.site.serve_forever, daemon=True).start()
        self.addCleanup(self.site.server_close)
        self.addCleanup(self.site.shutdown)
        self.clock = 0.0
        self.opener = KeepAlive(connect=HTTPConnection, proxies=dict, now=lambda: self.clock)
        self.addCleanup(self.opener.close)

    def post(self, path, amount=4096):
        request = urllib.request.Request(f"https://127.0.0.1:{self.site.server_port}{path}", data=b"{}", method="POST")
        with self.opener(request, timeout=5) as answer:
            return answer.status, answer.read(amount)

    def test_one_connection_for_many_calls(self):
        for _ in range(3):
            self.assertEqual(self.post("/ok"), (200, b'{"path":"/ok"}'))
        self.assertEqual(len(set(self.site.seen)), 1)

    def test_errors_and_redirects_like_urllib_and_the_connection_stays(self):
        for path, code in (("/e", 429), ("/r", 302)):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.post(path)
            self.assertEqual((caught.exception.code, caught.exception.read()), (code, b'{"path":"%s"}' % path.encode()))
        self.post("/ok")
        self.assertEqual(len(self.site.seen), 3)   # the redirect was not followed
        self.assertEqual(len(set(self.site.seen)), 1)

    def test_a_closed_or_old_connection_is_not_used_again(self):
        self.post("/bye")
        time.sleep(0.05)
        self.post("/ok")
        self.clock = 100.0
        self.post("/ok")
        self.assertEqual((len(self.site.seen), len(set(self.site.seen))), (3, 3))

    def test_a_half_read_answer_closes_the_connection(self):
        self.post("/ok", amount=3)
        self.assertEqual(self.opener.idle, [])

    def test_no_connection_is_urlerror_and_a_proxy_goes_the_old_way(self):
        def refused(*_args, **_kwargs):
            raise ConnectionRefusedError

        self.opener.connect = refused
        self.assertRaises(urllib.error.URLError, self.post, "/ok")
        used = []
        self.opener.proxies = lambda: {"https": "http://proxy"}
        self.opener.fallback = lambda request, timeout=None: used.append(1) or (_ for _ in ()).throw(OSError())
        self.assertRaises(OSError, self.post, "/ok")
        self.assertEqual(used, [1])

    def test_sharever_network_keeps_its_connection_too(self):
        from sharever_network.backend import HttpBackend
        backend = HttpBackend("https://x", lambda: "t", opener=self.opener)
        backend.base = f"https://127.0.0.1:{self.site.server_port}/"
        for _ in range(3):
            backend.leave(WORLD)
        self.assertEqual((len(self.site.seen), len(set(self.site.seen))), (3, 1))

    def test_the_social_client_works_through_it(self):
        client = SocialClient("https://x", lambda: "t", opener=self.opener)
        client.base = f"https://127.0.0.1:{self.site.server_port}/"
        self.assertEqual(client.live_topic(True)["path"], "/live/topic")


if __name__ == "__main__":
    unittest.main()
