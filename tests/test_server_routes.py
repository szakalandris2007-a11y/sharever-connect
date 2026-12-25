"""The 21 Dec routes on sharever.app, each behind a probe of its own: mods/search and mods/lookup (the Steam Web
API through the server's key) and roadmap/list and roadmap/vote (game votes). reports/role answered 500 for a
day and turned the mod search and the per-mod settings off with it; now it can't."""

import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

from sharever_connect import workshop_search as ws
from sharever_connect.server_features import ServerFeatures
from sharever_connect.social import SocialError
from tests.test_social import client

ITEM = {"id": "731604991", "found": True, "title": "Structures Plus (S+)", "appId": 346110, "appMatches": True,
        "updatedAt": "2024-05-01T10:00:00Z", "sizeBytes": 123456789,
        "previewUrl": "https://images.steamusercontent.com/ugc/1/abc/", "banned": False}


class RouteProbeTests(unittest.TestCase):
    def test_each_route_has_its_own_yes_or_no(self):
        social, opener = client({"mods/lookup": {"items": [], "collection": None}, "roadmap/list": (404, {})})
        self.assertEqual(social.probe_route("mods"), "yes")
        self.assertEqual(opener.requests[0][:2], ("mods/lookup", {"gameId": "ark_se", "ids": ["839162288"]}))
        self.assertEqual(social.probe_route("roadmap"), "no")
        self.assertEqual(client({"mods/lookup": (500, {"error": "server_error"})})[0].probe_route("mods"), "unknown")
        self.assertEqual(client({"mods/lookup": OSError()})[0].probe_route("mods"), "unknown")
        social, opener = client({}, token=None)
        self.assertIsNone(social.probe_route("mods"))
        self.assertEqual(opener.requests, [])

    def test_a_500_from_reports_role_no_longer_turns_off_mods_or_their_settings(self):
        features = ServerFeatures(lambda: ("unknown", None), routes={"mods": lambda: "yes", "roadmap": lambda: "no"})
        features.check()
        self.assertFalse(features.available)
        self.assertTrue(features.has("mods"))
        self.assertFalse(features.has("roadmap"))
        self.assertTrue(features.overrides)
        body = {"name": "W", "iniOverrides": "[ServerSettings]\nX=1", "gameIniOverrides": ""}
        self.assertEqual(features.outgoing(body), body)
        self.assertFalse(features.settled, "the reports probe is asked again later")
        # Without a mods yes, overrides stay held as before.
        held = ServerFeatures(lambda: ("unknown", None), routes={"mods": lambda: "no"})
        held.check()
        self.assertNotIn("iniOverrides", held.outgoing(body))

    def test_an_unknown_route_is_asked_again_later_a_no_is_kept(self):
        now = [0.0]
        calls = []
        features = ServerFeatures(lambda: ("no", None), clock=lambda: now[0],
                                  routes={"mods": lambda: calls.append(1) or "unknown"})
        features.check()
        features.check()
        self.assertEqual(len(calls), 1)
        now[0] += 16 * 60
        features.check()
        self.assertEqual(len(calls), 2)


class FakeRoute:
    def __init__(self, replies):
        self.replies, self.asked = dict(replies), []

    def __call__(self, path, body):
        self.asked.append((path, body))
        reply = self.replies[path]
        if isinstance(reply, Exception):
            raise reply
        return reply


class Fallback(ws.WorkshopProvider):
    def __init__(self):
        self.searched, self.looked = [], []

    def search(self, text):
        self.searched.append(text)
        return ws.SearchPage(text, (ws.WorkshopItem("111111", "From the page"),), 1)

    def lookup(self, ids):
        self.looked.append(ids)
        return {"111111": "From Steam"}


class LongCollectionTests(unittest.TestCase):
    """sharever.app names at most 50 mods of a collection; a longer one comes whole, from Steam itself."""

    def make(self, count, whole):
        ids, asked = [str(700000000 + n) for n in range(count)], []
        route = FakeRoute({"mods/lookup": {"items": [], "collection": ids[:50]}})
        workshop = ws.ServerWorkshop(route, Fallback(), whole_collection=lambda number: asked.append(number) or whole)
        return workshop, ids, asked

    def test_a_long_collection_comes_whole(self):
        ids = [str(700000000 + n) for n in range(95)]
        workshop, _ids, asked = self.make(95, ids)
        self.assertEqual(workshop.collection("2087587842"), ids)
        self.assertEqual(asked, ["2087587842"])

    def test_a_short_one_asks_nothing_more(self):
        workshop, ids, asked = self.make(49, None)
        self.assertEqual((workshop.collection("2087587842"), asked), (ids, []))

    def test_without_steam_the_first_fifty_stay(self):
        workshop, ids, _asked = self.make(95, None)
        self.assertEqual(workshop.collection("2087587842"), ids[:50])

    def test_steams_answer_is_read_in_the_collections_order_without_inner_collections(self):
        from sharever_connect.client_mods import parse_collection
        children = [{"publishedfileid": "222222", "sortorder": 2, "filetype": 0},
                    {"publishedfileid": "333333", "sortorder": 3, "filetype": 2},
                    {"publishedfileid": "111111", "sortorder": 1, "filetype": 0}]
        doc = {"response": {"collectiondetails": [{"publishedfileid": "900001", "result": 1, "children": children}]}}
        self.assertEqual(list(parse_collection(doc, "900001")), ["111111", "222222"])
        self.assertIsNone(parse_collection(doc, "900002"))
        self.assertIsNone(parse_collection({"response": {"collectiondetails": [
            {"publishedfileid": "900001", "result": 9}]}}, "900001"))


class ServerWorkshopTests(unittest.TestCase):
    def make(self, replies):
        route, fallback = FakeRoute(replies), Fallback()
        return ws.ServerWorkshop(route, fallback), route, fallback

    def test_search_reads_the_servers_items(self):
        other = dict(ITEM, id="222222", appMatches=False)
        banned = dict(ITEM, id="333333", banned=True)
        missing = dict(ITEM, id="444444", found=False)
        workshop, route, fallback = self.make({"mods/search": {"items": [ITEM, other, banned, missing],
                                                               "hasNext": True}})
        page = workshop.search("  structures  ")
        self.assertEqual(route.asked, [("mods/search", {"gameId": "ark_se", "text": "structures",
                                                        "sort": "popular", "page": 1})])
        self.assertEqual([item.id for item in page.items], ["731604991"])
        item = page.items[0]
        self.assertEqual((item.title, item.size), ("Structures Plus (S+)", 123456789))
        self.assertTrue(item.preview_url.startswith("https://images.steamusercontent.com/"))
        self.assertEqual(item.updated, 1714557600)
        self.assertEqual(fallback.searched, [])
        workshop.search("Structures")   # a second time: the answer kept, nothing asked
        self.assertEqual(len(route.asked), 1)

    def test_steam_trouble_or_no_network_asks_the_page_instead(self):
        for error in (SocialError("server_error", 503), SocialError("network"), SocialError("server_error", 500)):
            workshop, _route, fallback = self.make({"mods/search": error})
            self.assertEqual(workshop.search("dino").items[0].title, "From the page")
            self.assertEqual(fallback.searched, ["dino"])

    def test_a_rate_limit_is_a_calm_line_not_a_fallback_loop(self):
        workshop, _route, fallback = self.make({"mods/search": SocialError("rate_limited", 429)})
        with self.assertRaises(ws.SearchUnavailable) as caught:
            workshop.search("dino")
        self.assertEqual(str(caught.exception), ws.RATE_LIMITED)
        self.assertEqual(fallback.searched, [])

    def test_a_404_hands_search_back_to_the_page_for_good(self):
        workshop, route, fallback = self.make({"mods/search": SocialError("not_found", 404)})
        workshop.search("dino")
        workshop.search("rex")
        self.assertEqual(len(route.asked), 1)
        self.assertEqual(fallback.searched, ["dino", "rex"])

    def test_lookup_and_collections(self):
        workshop, route, fallback = self.make({"mods/lookup": {"items": [ITEM], "collection": None}})
        self.assertEqual(workshop.lookup(["731604991", "731604991", "x"]), {"731604991": "Structures Plus (S+)"})
        self.assertEqual(route.asked[-1], ("mods/lookup", {"gameId": "ark_se", "ids": ["731604991"]}))
        workshop, route, fallback = self.make({"mods/lookup": {"items": [], "collection": ["731604991", "bad"]}})
        self.assertEqual(workshop.collection("1234567"), ["731604991"])
        self.assertEqual(route.asked[-1][1], {"gameId": "ark_se", "collectionId": "1234567"})
        workshop, _route, fallback = self.make({"mods/lookup": SocialError("network")})
        self.assertEqual(workshop.lookup(["111111"]), {"111111": "From Steam"})
        self.assertIsNone(workshop.collection("1234567"))

    def test_the_app_switches_to_the_server_once_its_probe_says_yes(self):
        with mock.patch.object(ws, "_server", None), mock.patch.object(ws, "_shared", None):
            self.assertIsInstance(ws.provider(), ws.SteamWorkshop)
            ws.use_server(FakeRoute({}))
            self.assertIsInstance(ws.provider(), ws.ServerWorkshop)
            self.assertIsInstance(ws.provider().fallback, ws.SteamWorkshop)


class FakeSocial:
    """background() runs at once; route() answers from a script of replies."""

    def __init__(self, replies):
        self.client = mock.Mock()
        self.replies = list(replies)
        self.client.route = self.route
        self.asked = []

    def route(self, path, body):
        self.asked.append((path, body))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def background(self, work, callback):
        try:
            result, error = work(), None
        except SocialError as caught:
            result, error = None, caught
        callback(result, error)
        return True


def listing(**mine):
    names = {"minecraft_java": "Minecraft: Java Edition", "valheim": "Valheim", "palworld": "Palworld",
             "terraria": "Terraria"}
    return {"items": [{"id": key, "name": name, "votes": mine.get(key + "_votes"),
                       "myVote": bool(mine.get(key))} for key, name in names.items()]}


class RoadmapVoteTests(unittest.TestCase):
    """22 Dec, the owner: the votes drawn, not written. A thumbs-up button with the count on each game's tile (filled
    crimson with a check once voted), the tile filling with its share, a Top badge on the leader, and a people
    chip with how many have voted."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def card(self):
        from sharever_connect.views.roadmap import RoadmapCard
        card = RoadmapCard()
        self.addCleanup(card.deleteLater)
        return card

    @staticmethod
    def order(card):
        grid = card.candidate_layout
        placed = []
        for index in range(grid.count()):
            row, column, _, _ = grid.getItemPosition(index)
            placed.append(((row, column), grid.itemAt(index).widget().item_title))
        return [title for _, title in sorted(placed)]

    def test_before_the_routes_are_live_the_footer_names_discord(self):
        card = self.card()
        self.assertTrue(all(tile.vote is None for tile in card.tiles.values()))
        self.assertTrue(all(tile.top_badge.isHidden() and tile.share.target == 0.0 for tile in card.tiles.values()))
        self.assertTrue(card.voters.isHidden())
        self.assertIn("Your pick? Tell me on Discord", card.footer_labels["games"].text())

    def test_a_toggle_per_game_names_as_given_and_no_count_while_hidden(self):
        from sharever_connect.views.roadmap import VoteButton
        card = self.card()
        social = FakeSocial([listing(valheim=True, valheim_votes=31)])
        card.votes_live(social)
        self.assertEqual(social.asked, [("roadmap/list", {})])
        mc, valheim = card.tiles["Minecraft"], card.tiles["Valheim"]
        self.assertIsInstance(mc.vote, VoteButton)
        self.assertEqual(mc.title_label.text(), "Minecraft: Java Edition")
        self.assertEqual(mc.vote.text(), "", "a null count shows the thumbs-up alone, not even 0")
        self.assertIsNone(mc.vote.count)
        self.assertFalse(mc.vote.voted or mc.vote.isChecked())
        self.assertEqual(mc.vote.fill.target, 0.0, "not voted: an outline")
        self.assertEqual(mc.share.target, 0.0)
        self.assertTrue(valheim.vote.voted, "voted: filled, so it reads at a glance")
        self.assertTrue(valheim.vote.property("voted"))
        self.assertEqual(valheim.vote.fill.target, 1.0)
        self.assertEqual(valheim.vote.text(), "31")
        self.assertTrue(valheim.vote.isChecked())
        self.assertEqual(valheim.vote.accessibleName(), "Remove my vote for Valheim, 31 votes")
        self.assertEqual(mc.vote.accessibleName(), "Vote for Minecraft: Java Edition")
        self.assertTrue(card.voters.isHidden(), "no voters count from the server: no chip")
        self.assertTrue(card.footer_labels["games"].isHidden(), "no 'open here soon' once votes are here")

    def test_counts_shares_and_most_votes_first(self):
        card = self.card()
        doc = listing(minecraft_java_votes=3, valheim_votes=9, palworld_votes=0, terraria_votes=9)
        doc["voters"] = 14
        card.votes_live(FakeSocial([doc]))
        self.assertEqual(self.order(card), ["Valheim", "Terraria", "Minecraft", "Palworld"],
                         "most first, file order on ties")
        self.assertEqual(card.tiles["Palworld"].vote.text(), "0")
        # Each tile fills from the bottom with its share of all the votes.
        self.assertEqual(card.tiles["Minecraft"].share.target, 3 / 21)
        self.assertEqual(card.tiles["Valheim"].share.target, 9 / 21)
        self.assertEqual(card.tiles["Palworld"].share.target, 0.0)
        self.assertTrue(all(tile.top_badge.isHidden() for tile in card.tiles.values()), "a tie has no Top")
        self.assertEqual(card.voters.number.text(), "14")
        self.assertEqual(card.voters.accessibleName(), "14 players voted")
        self.assertFalse(card.voters.isHidden())

    def test_the_leader_wears_top(self):
        from sharever_connect.views.roadmap import TOP
        card = self.card()
        card.votes_live(FakeSocial([listing(minecraft_java_votes=3, valheim_votes=1, palworld_votes=0,
                                            terraria_votes=2)]))
        tops = [title for title, tile in card.tiles.items() if not tile.top_badge.isHidden()]
        self.assertEqual(tops, ["Minecraft"])
        self.assertEqual(card.tiles["Minecraft"].top_badge.text(), TOP)
        self.assertEqual(self.order(card), ["Minecraft", "Terraria", "Valheim", "Palworld"])
        card = self.card()
        card.votes_live(FakeSocial([listing(minecraft_java_votes=0, valheim_votes=0)]))
        self.assertTrue(all(tile.top_badge.isHidden() for tile in card.tiles.values()), "no votes, no Top")

    def test_a_vote_says_so_and_removing_it_too(self):
        from sharever_connect.views.roadmap import VOTE_REMOVED, VOTE_SAVED
        card = self.card()
        social = FakeSocial([listing(valheim_votes=2), listing(valheim=True, valheim_votes=3),
                             listing(valheim_votes=2)])
        card.votes_live(social)
        card.tiles["Valheim"].vote.click()
        self.assertEqual(card.vote_note.text(), VOTE_SAVED)
        self.assertFalse(card.vote_note.isHidden())
        self.assertEqual(card.tiles["Valheim"].vote.text(), "3")
        self.assertTrue(card.tiles["Valheim"].vote.voted)
        card.tiles["Valheim"].vote.click()
        self.assertEqual(card.vote_note.text(), VOTE_REMOVED)
        self.assertEqual(card.tiles["Valheim"].vote.text(), "2")
        self.assertFalse(card.tiles["Valheim"].vote.property("voted"))
        self.assertEqual(card.tiles["Valheim"].vote.fill.target, 0.0)

    def test_a_vote_shows_at_once_then_the_servers_list_replaces_it(self):
        card = self.card()
        social = FakeSocial([listing(terraria_votes=40), listing(terraria=True, terraria_votes=42)])
        card.votes_live(social)
        seen = []
        original = social.background

        def watch(work, callback):
            vote = card.tiles["Terraria"].vote   # what the screen shows before the reply
            seen.append((vote.voted, vote.text(), vote.fill.target, vote.pop.target))
            return original(work, callback)

        social.background = watch
        card.tiles["Terraria"].vote.click()
        self.assertEqual(seen, [(True, "41", 1.0, 1.0)])
        self.assertEqual(social.asked[-1], ("roadmap/vote", {"itemId": "terraria", "on": True}))
        self.assertTrue(card.tiles["Terraria"].vote.voted)
        self.assertEqual(card.tiles["Terraria"].vote.text(), "42")

    def test_an_error_puts_it_back_and_says_so(self):
        from sharever_connect.views.roadmap import VOTE_BUSY, VOTE_FAILED
        for error, line in ((SocialError("rate_limited", 429), VOTE_BUSY),
                            (SocialError("server_error", 500), VOTE_FAILED),
                            (SocialError("network"), VOTE_FAILED)):
            card = self.card()
            card.votes_live(FakeSocial([listing(palworld_votes=None, terraria_votes=5), error, error]))
            card.tiles["Palworld"].vote.click()
            self.assertFalse(card.tiles["Palworld"].vote.voted)
            self.assertFalse(card.tiles["Palworld"].vote.isChecked())
            self.assertEqual(card.tiles["Palworld"].vote.text(), "")
            self.assertEqual(card.tiles["Palworld"].vote.fill.target, 0.0)
            self.assertEqual(card.vote_note.text(), line)
            card.tiles["Terraria"].vote.click()   # a counted one goes back to its number
            self.assertEqual(card.tiles["Terraria"].vote.text(), "5")
            self.assertEqual(card.tiles["Terraria"].share.target, 1.0)

    def test_a_404_closes_the_votes_again(self):
        card = self.card()
        card.votes_live(FakeSocial([listing(valheim_votes=4), SocialError("not_found", 404)]))
        self.assertFalse(card.tiles["Valheim"].top_badge.isHidden())
        card.tiles["Valheim"].vote.click()
        self.assertTrue(all(tile.vote.isHidden() for tile in card.tiles.values()))
        self.assertTrue(all(tile.top_badge.isHidden() and tile.share.target == 0.0 for tile in card.tiles.values()))
        self.assertTrue(card.voters.isHidden())
        self.assertEqual(card.tiles["Minecraft"].title_label.text(), "Minecraft")
        self.assertIn("Your pick? Tell me on Discord", card.footer_labels["games"].text())
        card = self.card()
        card.votes_live(FakeSocial([SocialError("not_found", 404)]))
        self.assertTrue(all(tile.vote is None for tile in card.tiles.values()))


if __name__ == "__main__":
    unittest.main()


class ProbeRequestTests(unittest.TestCase):
    """reports/role on the wire (21 Dec, 500 on the live site): exactly the contract's request, the same shape as
    the Friends calls that answer 200: POST <site>/api/public/connect/v1/reports/role, Device auth, JSON, {}."""

    def test_reports_role_request_matches_the_contract(self):
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        from sharever_connect.social import SocialClient
        seen = []

        class Echo(BaseHTTPRequestHandler):
            def do_POST(self):
                size = int(self.headers.get("Content-Length") or 0)
                seen.append((self.path, dict(self.headers), self.rfile.read(size)))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"role":"player"}')

            def log_message(self, *_):
                pass

        server = HTTPServer(("127.0.0.1", 0), Echo)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        token = "shvd_" + "0" * 64
        social = SocialClient(f"http://127.0.0.1:{server.server_port}", lambda: token)
        self.assertEqual(social.probe_features(), ("yes", "player"))
        try:
            social.friends()
        except Exception:   # noqa: BLE001 - only the request matters here
            pass
        (path, headers, body), (friends_path, friends_headers, friends_body) = seen
        self.assertEqual(path, "/api/public/connect/v1/reports/role")
        self.assertEqual(friends_path, "/api/public/connect/v1/social/friends")
        self.assertEqual(body, b"{}")
        self.assertEqual(headers["Authorization"], f"Device {token}")
        self.assertEqual(headers["Content-Type"], "application/json")
        drop = {"Host", "Content-Length"}
        self.assertEqual({k: v for k, v in headers.items() if k not in drop},
                         {k: v for k, v in friends_headers.items() if k not in drop})
