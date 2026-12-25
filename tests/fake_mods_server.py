"""A local stand-in for sharever.app's Mods 0.5.0 routes (migration 0078), for tests and for running the Mods page
without the live server. Nothing here talks to the network.

It keeps the rules the real server enforces, as read from contract-mods.ts, modlists.server.ts and 0078:
revisions and 409 conflicts on save, share codes, follows with "changed" until seen, the last 20 revisions,
publish limits (3 a day, 10 public, every mod verified on Steam), reports and reviews, a world's list link, the
running host's mods, and daily allowances for Doctor, Builder and research answered with 429 daily_limit.

``post(path, body, limit)`` has the same shape as the app's real one: a reply dict, or ModsError.
"""

import base64
import bisect
import copy
import hashlib
import itertools
import json
import re
import secrets
import uuid

from sharever_connect.mods_api import ModsError, SHARE_CODE, WORKSHOP_ID

INI_MAX = 204_800      # bytes of each of a profile's INI texts
FORBIDDEN = ("serverpassword", "serveradminpassword", "spectatorpassword", "rconenabled", "rconport")

CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DB_TAGS = ("qol", "pve", "pvp", "hardcore", "relaxed", "building", "creatures", "maps", "overhaul", "visuals",
           "performance", "economy")
KEEP_REVISIONS = 20
# Daily per account (contract 0078): 20 Doctor, 3 Deep, 20 Builder messages in 3 conversations, 6 research.
LIMITS = {"doctor": 20, "deep": 3, "build": 20, "conversations": 3, "research": 6, "publish": 3, "public": 10,
          "lists": 50, "reports": 5}
MONTHLY = "monthly_limit"   # the month's shared AI budget used up: 503 ai_unavailable with this reason
BUILD_BUDGET = 16_384       # mods/build: history + message + brief characters, else 413 field "history"
# whole bodies (social.SENT_LIMITS)
BODY_LIMIT = {"modlists/save": 450_000, "modlists/picture": 170_000, "mods/doctor": 65_536, "mods/build": 65_536}
HIDE_AFTER = 3          # counted reports on a public list before it hides itself (0078 modlist_report)
REPORTER_AGE_DAYS = 7  # an account's reports count toward hiding from this age (younger ones are kept, not counted)
ADMIN_PAGE = 50        # admin-reported items per page
STEAM_KNOWN = {   # what the fake Steam knows: id -> (title, appMatches, banned, requires)
    "731604991": ("Structures Plus (S+)", True, False, ()),
    "839162288": ("Primal Fear", True, False, ("893735676",)),
    "893735676": ("ARK Eternal", True, False, ()),
    "1404697612": ("Awesome Spyglass!", True, False, ()),
    "1609138312": ("Dino Storage v2", True, False, ()),
    "1111111111": ("Not an ARK item", False, False, ()),
    "2222222222": ("Removed by Steam", True, True, ()),
}
SEARCH_PAGE = 12
DESCRIBE_LIMIT = 30   # AI summaries a day (made-up; the real number comes in mods/limits)
NEW_SORTS = ("trend", "subscribed", "newest", "updated", "popular")
OLD_SORTS = ("popular", "newest", "updated")
# Steam's own tag names on the ARK: Survival Evolved Workshop (app 346110), exactly as items carry them; "Mod"
# is on every item. mods/search matches a tag exactly, as Steam's requiredtags does.
FAKE_TAGS = ("Creatures", "Structures", "Map", "Weapons", "Rebalancing", "Total Conversion", "Visuals/Sounds",
             "Outfits", "Game Modes")


def search_catalog(count=45):
    """What the fake Workshop lists for mods/search: the known ARK mods, then made-up ones, each with every
    field of website 2ff6ec9's items (made-up values; some counts null, as the real answer allows)."""
    known = [(mod_id, facts[0], facts[3]) for mod_id, facts in STEAM_KNOWN.items() if facts[1] and not facts[2]]
    rows = []
    for index in range(count):
        mod_id, title, requires = known[index] if index < len(known) else (str(3_000_000_000 + index),
                                                                             f"Test mod {index:02d}", ())
        tags = ["Mod", FAKE_TAGS[index % len(FAKE_TAGS)]] + ([FAKE_TAGS[(index + 2) % len(FAKE_TAGS)]]
                                                             if index % 3 == 0 else [])
        rows.append({
            "id": mod_id, "found": True, "title": title, "appId": 346110, "appMatches": True, "banned": False,
            "updatedAt": f"2026-{1 + index % 12:02d}-{1 + index % 28:02d}T10:00:00Z",
            "createdAt": f"20{15 + index % 10}-01-01T10:00:00Z", "sizeBytes": 1_000_000 * (index + 1),
            "previewUrl": f"https://images.steamusercontent.com/ugc/{mod_id}/fake/",
            "author": None if index % 7 == 6 else f"Maker {index}",
            "subscriptions": None if index % 9 == 8 else 1_000_000 - index * 20_000,
            "lifetimeSubscriptions": 2_000_000 - index * 30_000, "favorites": 5000 - index, "lifetimeFavorites": 9000,
            "views": 100_000 + index, "votesUp": 900 - index * 10, "votesDown": 10 + index, "voteScore": 0.9,
            "summary": f"{title}: a made-up summary.", "description": f"{title}: a made-up summary.",
            "tags": tags, "requires": list(requires),
            "trend": (index * 7) % count,   # the fake's own popularity order, not sent
        })
    return rows


# sharever.app's link rule (live 0078, SQL ml_has_url), on name and description together, any case: public lists
# only (modlists/publish, and modlists/save updating a list already public). Kept here as its own copy, apart
# from Connect's mods_moderation.LINK_RULE, so a test shows the two agree.
LINK = re.compile(r"(https?:|ftp:|www\.|://|discord\.gg|\b[a-z0-9-]{2,}\.(com|net|org|gg|io|ru|xyz|ly|me|co|app|link"
                  r"|info|biz)\b)", re.I)


def has_url(name, description):
    return bool(LINK.search(name or "") or LINK.search(description or ""))


NO_LINKS = {"field": "description", "reason": "no_links"}   # "description" for either field


class FakeModsServer:
    def __init__(self, user="me", name="Me", *, friends=(), now=None):
        self.user, self.names = user, {user: name}
        self.friends = set(friends)
        self.lists = {}          # id -> stored list (dict with owner, revisions)
        self.follows = {}        # (user, id) -> seen revision
        self.reports = []        # (list id, reason) as received
        self.report_log = []     # every report: {list, user, reason, at, counted, resolution}
        self.account_age_days = 30   # the calling account's age (its reports count from REPORTER_AGE_DAYS)
        self.account_ages = {}       # user -> account age in days, when one account differs from the rest
        self.admin = False       # the calling account may use the admin moderation routes
        self.review_notes = {}   # list id -> the owner's note when asking for a review
        self.blocked = set()     # owners whose publishing an admin blocked
        self.ignored = set()     # accounts whose reports no longer count
        self.send_owner_id = False   # admin-reported items carry ownerId (live after the 03ca12c Publish)
        self.owner_gone = set()      # list ids whose owner vanished: ownerId null
        self.limits_live = False     # mods/limits answers (live after the 22 Dec website publish)
        self.lookup_live = True      # mods/lookup answers (False: a 404, as on a server without it)
        # website a72fa68 (live after the owner's next Publish). False/None: the server before it.
        self.description_text = False    # mods/lookup items carry descriptionText
        self.describe_live = False       # mods/describe answers, and mods/limits carries "describe"
        self.describe_reason = None      # an aiReason every item gets instead of a summary
        self.describe_reply = None       # a whole reply sent as it is (malformed-reply tests)
        self.describe_wait = None        # a threading.Event the answer waits for (a slow reply)
        self.described = set()           # ids summarised already: "cached", free
        self.lookup_texts = {}           # id -> (description, descriptionText) a test gives a mod
        # id -> the extra pictures mods/lookup sends for it (website 064a8e1: "previews": [{url}], images only,
        # Steam's order, the main picture not among them, at most 20). Absent for a mod not here. A test may
        # put anything in (hostile entries) to see what Connect keeps.
        self.previews = {}
        self.previews_raw = False        # send ``previews`` exactly as given (more than 20, not a list)
        self.steam_gone = set()      # ids this fake Steam answers as not found
        # website 644e04b, live after the owner's next Publish: None leaves the fields out (as today)
        self.steam_sizes = None      # id -> bytes: modlists/list summaries carry sizeBytes (null if one is unknown)
        self.created_at = None       # user -> ISO time: admin-reported reports carry reporterCreatedAt (null if absent)
        self.worlds = {}         # worldId -> {"modlistId", "modlistRevision", "modlistSync", "host": {...}}
        self.used = {key: 0 for key in LIMITS}
        self.conversations = set()   # today's Builder conversation ids
        self.monthly_cap = False     # the month's shared AI budget is used up
        self.resumes_at = None       # the date the cap ends, sent as resumesAt when set (after 1dfd410 publishes)
        self.ai_down = None          # another ai_unavailable reason: "not_configured", "incomplete" or "error"
        self.calls = []          # (path, body) as received, for tests
        self.fail = {}           # path -> (status, body) answered once instead of the normal reply
        self.clock = itertools.count(1)
        self.offline = False
        self.search_old = False      # mods/search as before the 22 Dec Publish: 400 for trend, subscribed, tags
        # mods/search "total" (web 754aba8): True sends how many the list has (1200 at most), None sends null,
        # False leaves it out (a server before that), anything else is sent as it is (an odd answer)
        self.search_total = True
        self.collections = {}        # Steam collection id -> its item ids (mods/lookup collectionId)
        self.catalog = search_catalog()
        self.sizes = {}          # list id -> sizeBytes its summary carries (absent otherwise, as on older servers)
        self.revision_meta = False   # replies carry savedBy and savedAt for the revision read (additive)
        # website 2c1e4e9, live after the owner's next Publish (False: the old server, as today)
        self.history_live = False    # modlists/history answers (False: 404 with no body, the route isn't there)
        self.get_sizes = False       # modlists/get and modlists/revision carry sizeBytes as modlists/list does
        # web branch of 23 Dec, not published: modlists/collection, and collectionId on every list (null: none)
        self.collections_live = False
        # 0094: a list's own picture, its SHA-256 on every list and the admin's list (list_pictures.py)
        self.pictures_live = False
        self.picture_bytes = {}      # list id -> JPEG bytes
        self.picture_blocked = set()
        self.steam_down = False      # the site couldn't ask Steam about the collection
        self.saved_at = {}       # (list id, revision) -> when it was saved
        self.no_links = True     # a public list's description takes no links (invalid_request, reason no_links)

    # Plumbing --------------------------------------------------------------------------------------------
    def post(self, path, body, limit=1024 * 1024):
        self.calls.append((path, copy.deepcopy(body)))
        if self.offline:
            raise ModsError("network")
        if path in self.fail:
            status, answer = self.fail.pop(path)
            raise ModsError.from_answer(status, answer)
        handler = getattr(self, "do_" + path.replace("/", "_").replace("-", "_"), None)
        if handler is None:
            raise ModsError.from_answer(404, {"error": "not_found"})
        if len(json.dumps(body, ensure_ascii=False).encode()) > BODY_LIMIT.get(path, 16_384):   # UTF-8 bytes, as sent
            raise ModsError.from_answer(413, {"error": "payload_too_large"})
        reply = handler(copy.deepcopy(body))
        if isinstance(reply, tuple):
            raise ModsError.from_answer(*reply)
        text = json.dumps(reply)
        if len(text) > limit:
            raise ModsError("bad_answer")
        return json.loads(text)

    @staticmethod
    def err(status, code, **extra):
        return status, {"error": code, **extra}

    def stamp(self):
        return f"2026-12-21T12:{next(self.clock) % 60:02d}:00Z"

    def new_code(self):
        while True:
            code = "".join(secrets.choice(CODE_LETTERS) for _ in range(10))
            if not any(item.get("shareCode") == code for item in self.lists.values()):
                return code

    def can_read(self, item, code=None):
        if item["owner"] == self.user:
            return True
        if (self.user, item["id"]) in self.follows:   # 0078 test: a follower reads it without the code,
            return True                                # even once hidden
        if item.get("hidden"):
            return False
        visibility = item["visibility"]
        return (visibility == "public" or (visibility == "friends" and item["owner"] in self.friends)
                or (visibility in ("link", "friends", "public") and code is not None and code == item.get("shareCode")))

    def summary(self, item):
        mine = item["owner"] == self.user
        seen = self.follows.get((self.user, item["id"]))
        return {
            "id": item["id"], "kind": item["kind"], "name": item["name"], "gameId": item["gameId"],
            "modCount": len(item["mods"]), "revision": item["revision"], "visibility": item["visibility"],
            "shareCode": item.get("shareCode") if mine else None, "owner": self.names.get(item["owner"]),
            "mine": mine, "following": seen is not None, "changed": seen is not None and item["revision"] > seen,
            "followers": sum(1 for (_, pack) in self.follows if pack == item["id"])
            if mine or item["visibility"] == "public" else None,
            "tags": list(item["tags"]), "updatedAt": item["updatedAt"], "publishedAt": item.get("publishedAt"),
            "hidden": item.get("hidden") if mine else None,
            "seenRevision": seen,
            **({"sizeBytes": self.sizes[item["id"]]} if item["id"] in self.sizes else {}),
            **({"picture": self.picture_of(item)} if self.pictures_live else {}),
        }

    def picture_of(self, item):
        data = self.picture_bytes.get(item["id"])
        return hashlib.sha256(data).hexdigest() if data else None

    def size_of(self, mods):
        """sizeBytes for these mods: their sum, or None when one's size is unknown."""
        sizes = [self.steam_sizes.get(entry["id"]) for entry in mods]
        return None if None in sizes or len({entry["id"] for entry in mods}) > 300 else sum(sizes)

    def list_summary(self, item):
        """A modlists/list entry: the summary, with sizeBytes once the server sends it (get and revision too
        with ``get_sizes``)."""
        doc = self.summary(item)
        if self.steam_sizes is not None:
            doc["sizeBytes"] = self.size_of(item["mods"])
        return doc

    def full(self, item, revision=None):
        doc = self.summary(item)
        body = item if revision is None else item["history"][revision]
        doc.update(description=body["description"], mods=copy.deepcopy(body["mods"]),
                   settings=copy.deepcopy(body["settings"]), forkedFrom=item.get("forkedFrom"))
        if revision is not None:
            doc["revision"] = revision
        if self.collections_live:
            doc["collectionId"] = item.get("collectionId")
        if self.get_sizes and self.steam_sizes is not None:
            doc["sizeBytes"] = self.size_of(body["mods"])
        if self.revision_meta:
            number = revision or item["revision"]
            doc.update(savedBy=self.names.get(item["owner"]), savedAt=self.saved_at.get((item["id"], number)))
        return doc

    # Lists -----------------------------------------------------------------------------------------------
    def do_modlists_list(self, body):
        scope, page = body.get("scope"), body.get("page", 1)
        if scope not in ("mine", "following", "friends", "community"):
            return self.err(400, "invalid_request", field="scope")
        found = []
        for item in self.lists.values():
            if scope == "mine" and item["owner"] != self.user:
                continue
            if scope == "following" and (self.user, item["id"]) not in self.follows:
                continue
            if scope == "friends" and not (item["owner"] in self.friends and item["visibility"] in ("friends", "public")):
                continue
            if scope == "community" and (item["visibility"] != "public" or item.get("hidden")):
                continue
            if scope != "mine" and not self.can_read(item, item.get("shareCode") if scope == "following" else None):
                continue
            if body.get("tag") and body["tag"] not in item["tags"]:
                continue
            if body.get("kind") and body["kind"] != item["kind"]:
                continue
            if body.get("q") and body["q"].lower() not in item["name"].lower():
                continue
            found.append(item)
        found.sort(key=lambda item: item["updatedAt"], reverse=True)
        part = found[(page - 1) * 24:page * 24 + 1]
        return {"lists": [self.list_summary(item) for item in part[:24]],
                "nextPage": page + 1 if len(part) > 24 else None}

    def find(self, body):
        if body.get("id"):
            item = self.lists.get(body["id"])
            return item if item and self.can_read(item) else None
        for item in self.lists.values():
            if item.get("shareCode") and item["shareCode"] == body.get("shareCode") and self.can_read(item, item["shareCode"]):
                return item
        return None

    def do_modlists_get(self, body):
        if bool(body.get("id")) == bool(body.get("shareCode")):
            return self.err(400, "invalid_request")
        item = self.find(body)
        if item is None:
            return self.err(404, "not_found")
        revision = body.get("revision")
        if revision is not None and revision not in item["history"]:
            return self.err(404, "not_found", field="revision")
        return {"list": self.full(item, revision if revision != item["revision"] else None)}

    def do_modlists_revision(self, body):
        return self.do_modlists_get({"id": body.get("id"), "revision": body.get("revision")})

    @staticmethod
    def counts(older, newer):
        """modlists/history's counts of ``newer`` (a stored revision) against ``older`` (None: not kept)."""
        new_ids = [entry["id"] for entry in newer["mods"]]
        if older is None:
            return {"added": len(new_ids), "removed": 0, "moved": None, "toggled": None, "settingsChanged": None}
        old = {entry["id"]: entry for entry in older["mods"]}
        kept_old = [entry["id"] for entry in older["mods"] if entry["id"] in set(new_ids)]
        kept_new = [mod_id for mod_id in new_ids if mod_id in old]
        # moved: the fewest kept mods that change place (those outside the longest run still in order)
        at = {mod_id: index for index, mod_id in enumerate(kept_old)}
        tails = []
        for position in (at[mod_id] for mod_id in kept_new):
            spot = bisect.bisect_left(tails, position)
            tails[spot:spot + 1] = [position]
        moved = len(kept_new) - len(tails)
        toggled = sum(1 for entry in newer["mods"] if entry["id"] in old
                      and bool(entry.get("enabled", True)) != bool(old[entry["id"]].get("enabled", True)))
        return {"added": sum(1 for mod_id in new_ids if mod_id not in old),
                "removed": sum(1 for mod_id in old if mod_id not in set(new_ids)),
                "moved": moved, "toggled": toggled, "settingsChanged": older["settings"] != newer["settings"]}

    def do_modlists_history(self, body):
        if not self.history_live:
            raise ModsError.from_answer(404, {})   # a server without the route: 404, no error body
        limit = body.get("limit", 10)
        if not isinstance(body.get("id"), str) or type(limit) is not int or not 1 <= limit <= 20:
            return self.err(400, "invalid_request")
        item = self.find({"id": body["id"]})
        if item is None:
            return self.err(404, "not_found")
        kept = item["history"]
        revisions = []
        for number in sorted(kept, reverse=True)[:limit]:
            older = None if number == 1 else kept.get(number - 1)
            counts = self.counts({"mods": [], "settings": kept[number]["settings"]} if number == 1 else older,
                                 kept[number])
            if number == 1:
                counts.update(moved=0, toggled=0, settingsChanged=False)
            revisions.append({"revision": number, "savedAt": self.saved_at.get((item["id"], number)),
                              "savedBy": self.names.get(item["owner"]), **counts})
        return {"latestRevision": item["revision"], "revisions": revisions}

    @staticmethod
    def settings_refusal(settings):
        """The field the server's settings rules refuse, or None: only ini/gameIni/mapId; each INI text at most
        204,800 bytes, without a forbidden key, a key ending in URL or a value starting with http(s)://; mapId
        ^[A-Za-z0-9_]{1,64}$."""
        if not isinstance(settings, dict) or set(settings) - {"ini", "gameIni", "mapId"}:
            return "settings"
        for name in ("ini", "gameIni"):
            text = settings.get(name)
            if text is None:
                continue
            if not isinstance(text, str) or len(text.encode("utf-8")) > INI_MAX:
                return f"settings.{name}"
            for line in text.splitlines():
                line = line.strip()
                if not line or line.startswith((";", "#", "[")) or "=" not in line:
                    continue
                key, value = (part.strip() for part in line.split("=", 1))
                key = key.lstrip("+-.!").strip().lower()
                if key in FORBIDDEN or key.endswith("url") or value.lower().startswith(("http://", "https://")):
                    return f"settings.{name}"
        map_id = settings.get("mapId")
        if map_id is not None and not (isinstance(map_id, str) and re.fullmatch(r"[A-Za-z0-9_]{1,64}", map_id)):
            return "settings.mapId"
        return None

    def do_modlists_save(self, body):
        kind, mods, settings = body.get("kind", "mods"), body.get("mods", []), body.get("settings")
        name = (body.get("name") or "").strip()
        if kind not in ("mods", "settings", "world"):
            return self.err(400, "invalid_request", field="kind")
        if not 1 <= len(name) <= 80:
            return self.err(400, "invalid_request", field="name")
        if body.get("gameId") != "ark_se":
            return self.err(400, "invalid_request", field="gameId")
        ids = [entry.get("id") for entry in mods if isinstance(entry, dict)]
        if (len(ids) != len(mods) or len(set(ids)) != len(ids) or len(mods) > 200
                or not all(isinstance(i, str) and WORKSHOP_ID.fullmatch(i) for i in ids)
                or (kind == "mods" and not mods)):
            return self.err(400, "invalid_request", field="mods")
        if (kind == "mods") == (settings is not None):
            return self.err(400, "invalid_request", field="settings")
        if len(body.get("description", "")) > 600:
            return self.err(400, "invalid_request", field="description")
        updating = self.lists.get(body.get("id")) if body.get("id") else None
        if updating is not None and updating["visibility"] == "public" and has_url(name, body.get("description")):
            return self.err(400, "invalid_request", **NO_LINKS)
        if settings is not None:
            refused = self.settings_refusal(settings)
            if refused:
                return self.err(400, "invalid_request", field=refused)
        tags = body.get("tags", [])
        if len(tags) > 5 or any(tag not in DB_TAGS for tag in tags):
            return self.err(400, "invalid_request", field="tags")
        visibility = body.get("visibility", "private")
        if visibility not in ("private", "friends", "link"):
            return self.err(400, "invalid_request", field="visibility")
        content = {"description": body.get("description", ""), "mods": mods, "settings": settings}
        listed = self.lists.get(body.get("id")) if body.get("id") else None
        if (self.no_links and listed is not None and listed["visibility"] == "public"
                and re.search(r"https?://|www\.|\b[a-z0-9-]+\.(com|net|org|gg|io|app)\b", content["description"], re.I)):
            return self.err(400, "invalid_request", field="description", reason="no_links")
        if not body.get("id"):
            if sum(1 for item in self.lists.values() if item["owner"] == self.user) >= LIMITS["lists"]:
                return self.err(409, "limit_reached", field="lists")
            list_id = str(uuid.uuid4())
            item = {"id": list_id, "owner": self.user, "kind": kind, "name": name, "gameId": "ark_se", "revision": 1,
                    "visibility": visibility, "tags": tags, "updatedAt": self.stamp(), "publishedAt": None,
                    "forkedFrom": body.get("forkedFrom"), "history": {1: content}, **content,
                    "shareCode": self.new_code() if visibility != "private" else None}
            self.lists[list_id] = item
            self.saved_at[(list_id, 1)] = item["updatedAt"]
            return {"list": self.full(item)}
        item = self.lists.get(body["id"])
        if item is None or item["owner"] != self.user:
            return self.err(404, "not_found")
        if body.get("expectedRevision") != item["revision"]:
            return self.err(409, "conflict", revision=item["revision"])
        if item["kind"] != kind:
            return self.err(400, "invalid_request", field="kind")
        if item["gameId"] != body.get("gameId"):
            return self.err(400, "invalid_request", field="gameId")
        item.update(name=name, tags=tags, visibility=visibility if item["visibility"] != "public" else "public",
                    updatedAt=self.stamp(), **content)
        item["revision"] += 1
        item["history"][item["revision"]] = copy.deepcopy(content)
        self.saved_at[(item["id"], item["revision"])] = item["updatedAt"]
        for old in sorted(item["history"])[:-KEEP_REVISIONS]:
            del item["history"][old]
        if visibility != "private" and not item.get("shareCode"):
            item["shareCode"] = self.new_code()
        return {"list": self.full(item)}

    def mine(self, body):
        item = self.lists.get(body.get("id"))
        return item if item and item["owner"] == self.user else None

    def do_modlists_collection(self, body):
        if not self.collections_live:
            return self.err(404, "not_found")
        item, number = self.mine(body), body["collectionId"]
        if item is None:
            return self.err(404, "not_found")
        if number is not None and self.steam_down:
            return self.err(503, "steam_unavailable")
        if number is not None and number not in self.collections:
            return self.err(400, "invalid_request", field="collectionId", reason="not_a_public_collection")
        item["collectionId"] = number
        return {"ok": True, "collectionId": number, "items": list(self.collections.get(number, []))}

    def do_modlists_picture(self, body):
        item = self.mine(body)
        if not self.pictures_live or item is None:
            return self.err(404, "not_found")
        if body["jpeg"] is None:
            self.picture_bytes.pop(item["id"], None)
            return {"list": self.full(item)}
        if item["id"] in self.picture_blocked or item.get("hidden") or item["owner"] in self.blocked:
            return self.err(403, "forbidden", field="picture", reason="blocked")
        data = base64.b64decode(body["jpeg"])
        if not data.startswith(b"\xff\xd8\xff") or len(data) > 122_880:
            return self.err(400, "invalid_request", field="picture")
        self.picture_bytes[item["id"]] = data
        return {"list": self.full(item)}

    def do_modlists_pictures(self, body):
        if not self.pictures_live:
            return self.err(404, "not_found")
        found = [self.lists[key] for key in body["ids"] if key in self.lists and key in self.picture_bytes]
        return {"pictures": [{"id": item["id"], "sha": self.picture_of(item),
                              "jpeg": base64.b64encode(self.picture_bytes[item["id"]]).decode()}
                             for item in found if self.can_read(item, body.get("shareCode")) or self.admin]}

    def do_modlists_delete(self, body):
        item = self.mine(body)
        if item is None:
            return self.err(404, "not_found")
        # The follows stay, as on sharever.app: a follower's get, seen and worlds/modlist now answer not_found, and
        # the list no longer shows under following (Connect says "No longer shared" from what it kept).
        del self.lists[item["id"]]
        return {"ok": True}

    def do_modlists_share(self, body):
        item = self.mine(body)
        if item is None:
            return self.err(404, "not_found")
        if body.get("rotate") or not item.get("shareCode"):
            item["shareCode"] = self.new_code()
        if item["visibility"] == "private":
            item["visibility"] = "link"
        return {"shareCode": item["shareCode"], "visibility": item["visibility"]}

    def do_modlists_follow(self, body):
        if bool(body.get("id")) == bool(body.get("shareCode")):
            return self.err(400, "invalid_request")
        code = body.get("shareCode")
        if code is not None and not SHARE_CODE.fullmatch(code):
            return self.err(400, "invalid_request", field="shareCode")
        item = self.find(body)
        if item is None or item["owner"] == self.user:
            return self.err(404, "not_found")
        self.follows.setdefault((self.user, item["id"]), item["revision"])
        return {"ok": True, "id": item["id"]}

    def do_modlists_unfollow(self, body):
        self.follows.pop((self.user, body.get("id")), None)
        return {"ok": True}

    def do_modlists_seen(self, body):
        key = (self.user, body.get("id"))
        if key not in self.follows or body.get("id") not in self.lists:
            return self.err(404, "not_found")
        self.follows[key] = max(self.follows[key], body["revision"])
        return {"ok": True}

    def do_modlists_publish(self, body):
        item = self.mine(body)
        if item is None:
            return self.err(404, "not_found")
        unverified = [entry["id"] for entry in item["mods"]
                      if entry["id"] not in STEAM_KNOWN or not STEAM_KNOWN[entry["id"]][1] or STEAM_KNOWN[entry["id"]][2]]
        if unverified:
            return self.err(400, "invalid_request", field="mods", reason="not_verified", modIds=unverified)
        if has_url(item["name"], item["description"]):   # a private list may hold links; Community may not
            return self.err(400, "invalid_request", **NO_LINKS)
        if item["visibility"] == "public":
            return {"list": self.full(item)}
        if item["owner"] in self.blocked:
            return self.err(403, "forbidden", reason="blocked")
        if self.used["publish"] >= LIMITS["publish"]:
            return self.err(429, "daily_limit", retryAfterSec=3600, limit=LIMITS["publish"])
        if sum(1 for other in self.lists.values() if other["owner"] == self.user and other["visibility"] == "public") \
                >= LIMITS["public"]:
            return self.err(409, "limit_reached", field="public", limit=LIMITS["public"])
        self.used["publish"] += 1
        item.update(visibility="public", publishedAt=self.stamp(), shareCode=item.get("shareCode") or self.new_code())
        return {"list": self.full(item)}

    def do_modlists_unpublish(self, body):
        item = self.mine(body)
        if item is None:
            return self.err(404, "not_found")
        if item["visibility"] == "public":
            item.update(visibility="link", publishedAt=None)
        return {"list": self.full(item)}

    @staticmethod
    def user_id(user):
        """A stable account id for a fake user name (the live server sends uuids)."""
        return str(uuid.uuid5(uuid.NAMESPACE_URL, "fake-user:" + user))

    def user_of(self, user_id):
        users = {item["owner"] for item in self.lists.values()} | {r["user"] for r in self.report_log} | {self.user}
        return next((user for user in users if self.user_id(user) == user_id), None)

    def do_modlists_report(self, body):
        item = self.lists.get(body.get("id"))
        if item is None or item["visibility"] == "private" or item["owner"] == self.user or not self.can_read(
                item, item.get("shareCode")):
            return self.err(404, "not_found")
        if any(r["list"] == item["id"] and r["user"] == self.user for r in self.report_log):
            return {"ok": True}
        if self.used["reports"] >= LIMITS["reports"]:
            return self.err(429, "rate_limited", retryAfterSec=86400)
        self.used["reports"] += 1
        age = self.account_ages.get(self.user, self.account_age_days)
        self.reports.append((item["id"], body["reason"]))
        self.report_log.append({"list": item["id"], "user": self.user, "reason": body["reason"].strip(),
                                "at": self.stamp(), "counted": age >= REPORTER_AGE_DAYS and self.user not in self.ignored,
                                "resolution": "pending"})
        if item["visibility"] == "public" and not item.get("hidden") and not item.get("restoreImmune"):
            counted = sum(1 for r in self.report_log if r["list"] == item["id"] and r["counted"]
                          and r["resolution"] == "pending")
            if counted >= HIDE_AFTER:
                item["hidden"] = {"reason": "reports", "at": self.stamp(), "reviewAsked": False}
                self.review_notes.pop(item["id"], None)
        return {"ok": True}

    def do_modlists_review(self, body):
        item = self.mine(body)
        if item is None:
            return self.err(404, "not_found")
        if not item.get("hidden"):
            return self.err(400, "invalid_request", reason="not_hidden")
        if item["hidden"]["reviewAsked"]:
            return self.err(409, "conflict", reason="already_asked")
        item["hidden"]["reviewAsked"] = True
        self.review_notes[item["id"]] = body["note"]
        return {"ok": True}

    # Admin moderation (0078: admin-reported, admin-action, admin-block, admin-ignore) ---------------------
    def do_modlists_admin_reported(self, body):
        if not self.admin:
            return self.err(403, "forbidden")
        page = body.get("page", 1)
        items = []
        for item in self.lists.values():
            pending = [r for r in self.report_log if r["list"] == item["id"] and r["resolution"] == "pending"]
            if item["visibility"] == "private" or not (item.get("hidden") or pending):
                continue
            hidden = item.get("hidden")
            doc = {"id": item["id"], "kind": item["kind"], "name": item["name"], "description": item["description"],
                   "gameId": item["gameId"], "mods": copy.deepcopy(item["mods"]), "tags": list(item["tags"]),
                   "owner": self.names.get(item["owner"]), "ownerBlocked": item["owner"] in self.blocked,
                   "visibility": item["visibility"], "hidden": bool(hidden),
                   "hiddenReason": hidden["reason"] if hidden else None, "hiddenAt": hidden["at"] if hidden else None,
                   "reviewNote": self.review_notes.get(item["id"]),
                   "reviewAskedAt": self.stamp() if hidden and hidden["reviewAsked"] else None,
                   "reports": [{"reporter": self.names.get(r["user"], r["user"]), "reporterId": self.user_id(r["user"]),
                                "reason": r["reason"], "at": r["at"], "counted": r["counted"],
                                "ignored": r["user"] in self.ignored,
                                **({"reporterCreatedAt": self.created_at.get(r["user"])}
                                   if self.created_at is not None else {})} for r in reversed(pending)]}
            if self.pictures_live:
                doc["picture"] = self.picture_of(item)
            if self.send_owner_id:
                doc["ownerId"] = None if item["id"] in self.owner_gone else self.user_id(item["owner"])
            items.append(doc)
        return {"items": items[(page - 1) * ADMIN_PAGE:page * ADMIN_PAGE]}

    def do_modlists_admin_action(self, body):
        if not self.admin:
            return self.err(403, "forbidden")
        item = self.lists.get(body.get("id"))
        if item is None or item["visibility"] == "private":
            return self.err(404, "not_found")
        action, pending = body.get("action"), [r for r in self.report_log if r["list"] == item["id"]
                                                and r["resolution"] == "pending"]
        if action == "hide":
            if body.get("reason") not in ("reports", "rules", "spam"):
                return self.err(400, "invalid_request", field="reason")
            at = item["hidden"]["at"] if item.get("hidden") else self.stamp()
            item["hidden"] = {"reason": body["reason"], "at": at, "reviewAsked": False}
            item["restoreImmune"] = False
            for report in pending:
                report["resolution"] = "upheld"
        elif action == "keep_hidden":
            if not item.get("hidden"):
                return self.err(400, "invalid_request", reason="not_hidden")
            item["hidden"]["reviewAsked"] = False
            self.review_notes.pop(item["id"], None)
            for report in pending:
                report["resolution"] = "upheld"
        elif action == "remove_picture":
            self.picture_bytes.pop(item["id"], None)
            self.picture_blocked.add(item["id"])
        elif action == "restore":
            if item["owner"] in self.blocked:
                return self.err(409, "conflict", reason="owner_blocked")
            item["hidden"], item["restoreImmune"] = None, True
            self.review_notes.pop(item["id"], None)
            for report in pending:
                report["resolution"] = "rejected"
                if sum(1 for r in self.report_log if r["user"] == report["user"] and r["resolution"] == "rejected") >= 2:
                    self.ignored.add(report["user"])
        else:
            return self.err(400, "invalid_request", field="action")
        return {"ok": True}

    def do_modlists_admin_block(self, body):
        if not self.admin:
            return self.err(403, "forbidden")
        user = self.user_of(body.get("userId"))
        if user is None or user == self.user:
            return self.err(400, "invalid_request", field="userId")
        if body.get("on", True):
            if not (body.get("reason") or "").strip():
                return self.err(400, "invalid_request", field="reason")
            self.blocked.add(user)
            for item in self.lists.values():
                if item["owner"] == user and item["visibility"] == "public" and not item.get("hidden"):
                    item["hidden"] = {"reason": "blocked", "at": self.stamp(), "reviewAsked": False}
        else:
            self.blocked.discard(user)
        return {"ok": True}

    def do_modlists_admin_ignore(self, body):
        if not self.admin:
            return self.err(403, "forbidden")
        user = self.user_of(body.get("userId"))
        if user is None:
            return self.err(400, "invalid_request", field="userId")
        if body.get("on", True):
            self.ignored.add(user)
            for report in self.report_log:
                if report["user"] == user and report["resolution"] == "pending":
                    report["counted"] = False
        else:
            self.ignored.discard(user)
        return {"ok": True}

    # Worlds ----------------------------------------------------------------------------------------------
    def do_worlds_modlist(self, body):
        world = self.worlds.setdefault(body["worldId"], {})
        if body["modlistId"] is None:
            world.update(modlistId=None, modlistRevision=None, modlistSync=None)
            return {"ok": True, "modlistId": None}
        item = self.lists.get(body["modlistId"])
        if item is None or not self.can_read(item, item.get("shareCode")):
            return self.err(404, "not_found")
        if item["kind"] not in ("mods", "world"):   # a settings profile has no mods to link a world to
            return self.err(400, "invalid_request", field="modlistId", reason="kind")
        revision = body.get("modlistRevision", item["revision"])
        world.update(modlistId=item["id"], modlistRevision=revision, modlistSync=body.get("modlistSync", "follow"))
        return {"ok": True, "modlistId": item["id"], "modlistRevision": revision, "modlistSync": world["modlistSync"]}

    def do_worlds_host_mods(self, body):
        world = self.worlds.get(body["worldId"])
        if world is None:
            return self.err(404, "not_found")
        host = world.get("host") or {}
        return {"worldId": body["worldId"], "status": host.get("status", "stopped"), "current": bool(host.get("current")),
                "hostEpoch": host.get("hostEpoch"), "buildId": host.get("buildId"), "reportedAt": host.get("reportedAt"),
                "mods": host.get("mods", []), "modlistId": world.get("modlistId"),
                "modlistRevision": world.get("modlistRevision"), "modlistSync": world.get("modlistSync")}

    # Doctor, Builder, research ---------------------------------------------------------------------------
    def spend(self, key, units=1):
        if self.used[key] + units > LIMITS[key]:
            return self.err(429, "daily_limit", retryAfterSec=4 * 3600, limit=LIMITS[key])
        self.used[key] += units
        return None

    def do_mods_doctor(self, body):
        mods = body.get("mods") or []
        if not 1 <= len(mods) <= 200:
            return self.err(400, "invalid_request", field="mods")
        # build27 (web f7b4b71): the optional ``settings`` object, key -> value as Sharever writes them (a missing
        # key is ARK's default): at most 400 keys of 1 to 160 characters, each a yes/no, a number or a text of at
        # most 500. ``doctor_settings_live = False`` is the server before it, which refuses the unknown field.
        if "settings" in body:
            settings = body["settings"]
            if not getattr(self, "doctor_settings_live", True) or not isinstance(settings, dict) \
                    or len(settings) > 400 or any(
                        not 1 <= len(key) <= 160 or not isinstance(value, (bool, int, float, str))
                        or (isinstance(value, str) and len(value) > 500) for key, value in settings.items()):
                return self.err(400, "invalid_request", field="settings")
        facts, findings, present = [], [], {entry["id"] for entry in mods if entry.get("enabled", True)}
        for entry in mods:
            known = STEAM_KNOWN.get(entry["id"])
            facts.append({"id": entry["id"], "title": known[0] if known else None, "found": known is not None,
                          "appMatches": bool(known and known[1]), "banned": bool(known and known[2]),
                          "updatedAt": "2026-12-01T00:00:00Z" if known else None,
                          "requires": list(known[3]) if known else []})
            if known is None:
                findings.append(self.finding("verified_issue", [entry["id"]], "Not found on Steam", "redownload"))
            elif known[2]:
                findings.append(self.finding("verified_issue", [entry["id"]], "Removed from the Workshop", "remove"))
            elif not known[1]:
                findings.append(self.finding("verified_issue", [entry["id"]], "Not an ARK mod", "remove"))
            for needed in (known[3] if known else ()):
                if needed not in present:
                    findings.append(self.finding("verified_issue", [entry["id"], needed], "Needs another mod", "add",
                                                 [needed]))
        # build26 (website main 982b85b), all optional: with ``doctor_sources`` every finding says which check
        # found it and the answer says when each check ran; ``doctor_basis`` is the answer's basis object; with
        # ``doctor_not_enough`` an answer without findings is "unknown" with the "Not enough info" summary.
        sources = getattr(self, "doctor_sources", False)
        if sources:
            for finding in findings:
                finding["source"] = "rules"
        # build27: ``doctor_setting_keys`` (a list of catalog keys) adds a finding about settings, whose fix is
        # of kind "setting" and names them in settingKeys. It never names a mod to add.
        setting_keys = getattr(self, "doctor_setting_keys", None)
        if setting_keys is not None:
            findings.append({"label": "possible_issue", "origin": "rules", "modIds": [mods[0]["id"]],
                             "title": "A setting works against this mod", "detail": "",
                             "fix": {"kind": "setting", "modIds": [], "settingKeys": list(setting_keys)},
                             "sources": []})
        ai = "skipped"
        left = None
        # web bd1345c, on with ``doctor_stored``: an AI answer is kept per mods and kind, and the same ask gets
        # it back as "cached" with fromCache true and the time the AI really ran, using nothing of the day;
        # ``fresh: true`` skips the stored answer and uses one check. ``fresh`` must be a boolean.
        stored_on = getattr(self, "doctor_stored", False)
        if "fresh" in body and (not stored_on or not isinstance(body["fresh"], bool)):
            return self.err(400, "invalid_request", field="fresh")
        stored_key = (json.dumps(mods, sort_keys=True), bool(body.get("deep")), body.get("mapId"))
        kept = self.__dict__.setdefault("doctor_answers", {})
        if stored_on and body.get("ai", True) and not self.monthly_cap and not body.get("fresh") \
                and stored_key in kept:
            doc = copy.deepcopy(kept[stored_key])
            kind = "deep" if body.get("deep") else "doctor"
            doc.update(checkedAt=self.stamp(), ai="cached", fromCache=True, left=LIMITS[kind] - self.used[kind])
            return doc
        if body.get("ai", True) and self.monthly_cap:   # 0078: 200, AI unavailable, the rule findings included
            worst = findings[0]["label"] if findings else "no_known_issues"
            doc = {"checkedAt": self.stamp(), "ai": "unavailable", "aiReason": MONTHLY, "label": worst,
                   "summary": None, "findings": findings, "mods": facts, "left": None}
            if self.resumes_at:
                doc["resumesAt"] = self.resumes_at
            return doc
        if body.get("ai", True):
            kind = "deep" if body.get("deep") else "doctor"
            refusal = self.spend(kind)   # 0078: a used-up day is a 429 daily_limit for the whole check
            if refusal:
                return refusal
            ai, left = "used", LIMITS[kind] - self.used[kind]
        worst = findings[0]["label"] if findings else "no_known_issues"
        doc = {"checkedAt": self.stamp(), "ai": ai, "aiReason": None,
               "label": worst, "summary": None, "findings": findings, "mods": facts, "left": left}
        if sources:
            checks = self.__dict__.setdefault("doctor_checks", {})
            checks["rules"] = doc["checkedAt"]
            if ai == "used":
                checks["deep" if body.get("deep") else "quick"] = doc["checkedAt"]
            doc["checks"] = dict(checks)
        basis = getattr(self, "doctor_basis", None)
        if basis is not None:
            doc["basis"] = dict(basis)
        if getattr(self, "doctor_not_enough", False) and not findings:
            doc["label"] = "unknown"
            doc["summary"] = "Not enough info to judge: none of these mods has a description to read."
        if getattr(self, "doctor_partial", False):
            doc["partial"] = True   # build27: the time budget cut the check short; what is here is whole
        if stored_on:
            doc["fromCache"] = False
            doc.setdefault("checks", {})["rules"] = doc["checkedAt"]
            if ai == "used":
                doc["checks"]["deep" if body.get("deep") else "quick"] = doc["checkedAt"]
                kept[stored_key] = copy.deepcopy(doc)
        return doc

    @staticmethod
    def finding(label, ids, title, fix, fix_ids=None):
        return {"label": label, "origin": "rules", "modIds": ids, "title": title, "detail": "",
                "fix": {"kind": fix, "modIds": fix_ids or ids[:1]}, "sources": []}

    def do_mods_limits(self, body):
        """Today's AI allowance (free; 404 until the website publish that adds it)."""
        if not self.limits_live:
            return self.err(404, "not_found")
        if body:
            return self.err(400, "invalid_request")
        left = {key: max(0, LIMITS[key] - self.used[key]) for key in ("doctor", "deep", "build", "research")}
        doc = {"available": not self.monthly_cap, "resetsInSec": 4 * 3600,
               "doctor": {"left": left["doctor"], "limit": LIMITS["doctor"]},
               "deep": {"left": left["deep"], "limit": LIMITS["deep"]},
               "builder": {"left": left["build"], "limit": LIMITS["build"],
                           "conversationsLeft": max(0, LIMITS["conversations"] - len(self.conversations)),
                           "conversationsLimit": LIMITS["conversations"]},
               "research": {"left": left["research"], "limit": LIMITS["research"]}}
        doc["resumesAt"] = self.resumes_at if self.monthly_cap else None   # always there: a date or null
        if self.describe_live:
            doc["describe"] = {"left": max(0, DESCRIBE_LIMIT - self.used.get("describe", 0)),
                               "limit": DESCRIBE_LIMIT}
        return doc

    def do_mods_describe(self, body):
        """A mod's description as a short AI summary (website a72fa68): {gameId, ids: 1-5 Workshop ids} ->
        {items: [{id, sections: [{heading <= 40, text <= 500}] (at most 5) | null, ai, aiReason}], left,
        resumesAt?}. A summary made before is "cached" and free. 404 on a server before it."""
        if not self.describe_live:
            return self.err(404, "not_found")
        if set(body) != {"gameId", "ids"} or body.get("gameId") != "ark_se":
            return self.err(400, "invalid_request", field="gameId")
        ids = body.get("ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 5 or len(set(ids)) != len(ids) or not all(
                isinstance(i, str) and WORKSHOP_ID.fullmatch(i) for i in ids):
            return self.err(400, "invalid_request", field="ids")
        if self.describe_wait is not None:
            self.describe_wait.wait(5)
        if self.describe_reply is not None:
            return copy.deepcopy(self.describe_reply)
        items = []
        for mod_id in ids:
            known = None if mod_id in self.steam_gone else STEAM_KNOWN.get(mod_id)
            used = self.used.get("describe", 0)
            if known is None or not known[1] or known[2]:
                ai, reason = "skipped", "not_found"
            elif self.describe_reason:
                ai = "skipped" if self.describe_reason == "no_description" else "unavailable"
                reason = self.describe_reason
            elif mod_id in self.described:
                ai, reason = "cached", None
            elif self.monthly_cap:
                ai, reason = "unavailable", "monthly_limit"
            elif used >= DESCRIBE_LIMIT:
                ai, reason = "unavailable", "daily_limit"
            else:
                ai, reason = "used", None
                self.used["describe"] = used + 1
                self.described.add(mod_id)
            sections = None if reason else [
                {"heading": "What it does", "text": f"{known[0]} in a few made-up words."},
                {"heading": "Good to know", "text": "First line.\nSecond line."}]
            items.append({"id": mod_id, "sections": sections, "ai": ai, "aiReason": reason})
        doc = {"items": items, "left": max(0, DESCRIBE_LIMIT - self.used.get("describe", 0))}
        if self.monthly_cap and self.resumes_at:
            doc["resumesAt"] = self.resumes_at
        return doc

    def capped(self, key):
        """mods/build and mods/research while AI is off: 503 ai_unavailable, the reason in "reason" (monthly_limit
        at the cap, with resumesAt once published), and today's uses left."""
        left = max(0, LIMITS[key] - self.used[key])
        if self.monthly_cap:
            extra = {"resumesAt": self.resumes_at} if self.resumes_at else {}
            return self.err(503, "ai_unavailable", reason=MONTHLY, left=left, **extra)
        if self.ai_down:
            return self.err(503, "ai_unavailable", reason=self.ai_down, left=left)
        return None

    def do_mods_lookup(self, body):
        """Steam's facts for Workshop ids (21 Dec route; free): found, for ARK, banned, title."""
        if not self.lookup_live:
            return self.err(404, "not_found")
        if "collectionId" in body:   # a public Steam collection's item ids, in its order
            found = self.collections.get(body["collectionId"])
            return {"items": [], "collection": list(found) if found is not None else None}
        ids = body.get("ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 50 or not all(
                isinstance(i, str) and WORKSHOP_ID.fullmatch(i) for i in ids):
            return self.err(400, "invalid_request", field="ids")
        items = []
        for mod_id in ids:
            known = None if mod_id in self.steam_gone else STEAM_KNOWN.get(mod_id)
            item = {"id": mod_id, "found": known is not None, "title": known[0] if known else None,
                    "appMatches": bool(known and known[1]), "banned": bool(known and known[2]),
                    "sizeBytes": None, "updatedAt": None, "previewUrl": None}
            listed = next((row for row in self.catalog if row["id"] == mod_id), None)
            if known is not None and listed is not None:   # website 2ff6ec9's fields; the full text on lookup
                item.update({key: value for key, value in listed.items()
                             if key not in item and key != "trend"},
                            description=listed["summary"] + "\n\nThe full made-up description.")
                if mod_id in self.lookup_texts:
                    item["description"] = self.lookup_texts[mod_id][0]
                if self.description_text:   # the readable text: paragraphs, "• " lines, no pictures
                    item["descriptionText"] = self.lookup_texts.get(mod_id, (None, listed["summary"]
                                                                    + "\n\nHeading\n• one\n• two"))[1]
            if known is not None and mod_id in self.previews:
                sent = self.previews[mod_id]
                item["previews"] = sent[:20] if isinstance(sent, list) and not self.previews_raw else sent
            items.append(item)
        return {"items": items, "collection": None}

    def do_mods_search(self, body):
        """sharever.app's mods/search (website 38f8a06): text "" browses; sort orders a browse (ignored with
        text); tags must ALL be on an item; 12 a page, pages 1-100. With ``search_old`` it answers like the
        server before that Publish: sort popular/newest/updated only, 400 for trend, subscribed or tags."""
        if body.get("gameId") != "ark_se":
            return self.err(400, "invalid_request", field="gameId")
        text = body.get("text", "")
        if not isinstance(text, str) or len(text) > 100:
            return self.err(400, "invalid_request", field="text")
        sort = body.get("sort", "popular")
        if sort not in (OLD_SORTS if self.search_old else NEW_SORTS):
            return self.err(400, "invalid_request", field="sort")
        page = body.get("page", 1)
        if type(page) is not int or not 1 <= page <= 100:
            return self.err(400, "invalid_request", field="page")
        tags = body.get("tags")
        if tags is not None and (self.search_old or not isinstance(tags, list) or len(tags) > 5 or not all(
                isinstance(tag, str) and 1 <= len(tag) <= 40 for tag in tags)):
            return self.err(400, "invalid_request", field="tags")
        rows = [row for row in self.catalog if text.strip().casefold() in row["title"].casefold()
                and all(tag in row["tags"] for tag in tags or ())]
        if not text.strip():
            order = {"trend": lambda row: row["trend"],
                     "subscribed": lambda row: -(row["subscriptions"] or 0),
                     "popular": lambda row: -(row["subscriptions"] or 0),   # Steam query_type 9: most subscribed
                     "updated": lambda row: row["updatedAt"], "newest": lambda row: row["createdAt"]}[sort]
            rows.sort(key=order, reverse=sort in ("updated", "newest"))
        start = (page - 1) * SEARCH_PAGE
        shown = [{key: value for key, value in row.items() if key != "trend"}
                 for row in rows[start:start + SEARCH_PAGE]]
        answer = {"items": shown, "hasNext": start + SEARCH_PAGE < len(rows)}
        if self.search_total is True:
            answer["total"] = min(len(rows), 100 * SEARCH_PAGE)
        elif self.search_total is not False:
            answer["total"] = self.search_total
        return answer

    def route(self, path, body):
        """``post`` the way SocialClient.route answers (SocialError), for workshop_search.ServerWorkshop."""
        from sharever_connect.social import SocialError
        try:
            return self.post(path, body)
        except ModsError as error:
            raise SocialError(error.code, error.status) from None

    def start_build(self, body):
        """The checks every Builder message passes: the monthly cap, the request's own bounds, today's
        conversations (a new id past the third is a 429 daily_limit on "conversations"), then today's messages."""
        history = body.get("history", [])
        if not isinstance(history, list) or len(history) > 12 or any(
                not isinstance(turn, dict) or turn.get("role") not in ("user", "assistant")
                or not isinstance(turn.get("text"), str) or len(turn["text"]) > 2000 for turn in history):
            return self.err(400, "invalid_request", field="history")
        message = body.get("message")
        if not isinstance(message, str) or not 1 <= len(message) <= 1000:
            return self.err(400, "invalid_request", field="message")
        size = sum(len(json.dumps(part, ensure_ascii=False)) for part in (history, message, body.get("brief", {})))
        if size > BUILD_BUDGET:
            return self.err(413, "payload_too_large", field="history")
        refusal = self.capped("build")
        if refusal:
            return refusal
        conversation = body.get("conversationId")
        if conversation not in self.conversations and len(self.conversations) >= LIMITS["conversations"]:
            return self.err(429, "daily_limit", field="conversation", limit=LIMITS["conversations"])
        refusal = self.spend("build")
        if refusal:
            return refusal
        self.conversations.add(conversation)
        return None

    # build27 (web f7b4b71 + 4f3e860), every field optional (None here leaves it out, as the server before it):
    # ``build_suggestions``: up to 3 short things to say next, new with every answer (a callable gets the turn's
    # body); ``build_points``: the answer's points, which may now be only what changed, or empty;
    # ``build_partial``: partial true, the time budget cut the answer short.
    build_suggestions = None
    build_points = None
    build_partial = False

    def do_mods_build(self, body):
        doc = self.build_answer(body)
        if isinstance(doc, dict):
            said = self.build_suggestions(body) if callable(self.build_suggestions) else self.build_suggestions
            if said is not None:
                doc["suggestions"] = said
            if self.build_points is not None:
                doc["points"] = list(self.build_points)
            if self.build_partial:
                doc["partial"] = True
        return doc

    def build_answer(self, body):
        refusal = self.start_build(body)
        if refusal:
            return refusal
        core = [{"id": "731604991", "title": "Structures Plus (S+)", "reason": "Better building.", "sizeBytes": 1000,
                 "sources": [{"title": "Workshop page", "url": "https://steamcommunity.com/sharedfiles/filedetails/?id=731604991",
                              "tier": 1, "quote": "Structures Plus"}]}]
        if self.build_structured:
            return self.structured_build(core)
        if self.build_structured:
            return self.structured_build(core)
        return {"reply": "Here is a small start.", "questions": [], "warnings": [],
                "pack": {"name": "Starter", "core": core, "optional": []},
                # build26: notResearched is a list of ids, or true for the whole pack (``build_none_researched``)
                "research": {"done": [], "notResearched": True} if getattr(self, "build_none_researched", False)
                else self.build_research(body, ["731604991"]),
                "left": LIMITS["build"] - self.used["build"]}

    # research26 (website b814270): mods/build never starts research. With research: true it attaches what is
    # stored (``research_stored``: the ids mods/research answered about) as done and lists every other picked
    # id in notResearched; the app then asks mods/research for each. ``build_none_researched`` is the server
    # before that, which sent notResearched: true.
    def build_research(self, body, picked):
        stored = self.__dict__.setdefault("research_stored", set())
        if body.get("research") is not True:
            return {"done": [], "notResearched": list(picked)}
        return {"done": [mod_id for mod_id in picked if mod_id in stored],
                "notResearched": [mod_id for mod_id in picked if mod_id not in stored]}

    # build26: mods/build's structured reply (every field optional, English only): summary, points, loadOrder
    # (mod ids), warnings [{kind, title, text, mods: ids}] and a reason on each optional pick. The old text
    # (reply) still comes with it. Off by default: the server before that Publish sends reply and warnings only.
    build_structured = False

    def structured_build(self, core):
        optional = [{"id": "1404697612", "title": "Awesome Spyglass!", "reason": "Shows a creature's level before a fight.",
                     "sizeBytes": 48 * 1024 ** 2, "sources": []},
                    {"id": "1609138312", "title": "Dino Storage v2", "reason": "Keeps tames safe and the server light.",
                     "sizeBytes": None, "sources": []}]
        return {"reply": "Here is a small start. It keeps building easy.",
                "summary": "A small, safe start: 1 core mod and 2 optional ones.",
                "points": ["Building is easier with Structures Plus.", "Both optional mods are light.",
                           "Nothing here changes creatures."],
                "loadOrder": ["1609138312", "731604991", "1404697612"],
                "warnings": [
                    {"kind": "compatibility", "title": "Two stacking mods clash",
                     "text": "Dino Storage v2 and other storage mods change the same items. Use one of them.",
                     "mods": ["1609138312"]},
                    {"kind": "performance", "title": "Big bases load slowly",
                     "text": "Structures Plus bases with many parts take longer to load.", "mods": ["731604991"]},
                    {"kind": "server", "title": "Restart after adding", "text": "The world must restart once.",
                     "mods": []},
                    {"kind": "outdated", "title": "Not updated for a while",
                     "text": "Awesome Spyglass! was last updated long ago.", "mods": ["1404697612"]},
                    {"kind": "balance", "title": "Taming gets easier", "text": "Levels show before a fight.",
                     "mods": ["1404697612"]},
                    {"kind": "other", "title": "Sizes are Steam's", "text": "A size may differ once unpacked.",
                     "mods": []}],
                "questions": [],
                "pack": {"name": "Starter", "core": core, "optional": optional},
                "research": {"done": [], "notResearched": ["731604991"]},
                "left": LIMITS["build"] - self.used["build"]}

    # build26 (website dd2b93f): mods/build's structured reply, every field optional and English only: summary
    # (at most 2 sentences), points (up to 6 one-line bullets), loadOrder (every core and optional id, in load
    # order), warningItems [{kind: compat | performance | server | outdated | balance, title <= 60, text <= 240,
    # modIds}] and a reason on each optional pick. The old fields come with it as the fallback: reply (the
    # summary and "• " lines) and warnings (strings, "title: text"). Off by default: the server before that
    # Publish sends reply and warnings only.
    build_structured = False

    def structured_build(self, core):
        optional = [{"id": "1404697612", "title": "Awesome Spyglass!", "reason": "Shows a creature's level before a fight.",
                     "sizeBytes": 48 * 1024 ** 2, "sources": []},
                    {"id": "1609138312", "title": "Dino Storage v2", "reason": "Keeps tames safe and the server light.",
                     "sizeBytes": None, "sources": []}]
        summary = "A small, safe start: 1 core mod and 2 optional ones."
        points = ["Building is easier with Structures Plus.", "Both optional mods are light.",
                  "Nothing here changes creatures."]
        items = [{"kind": "compat", "title": "Two storage mods clash",
                  "text": "Dino Storage v2 and other storage mods change the same items. Use one of them.",
                  "modIds": ["1609138312"]},
                 {"kind": "performance", "title": "Big bases load slowly",
                  "text": "Structures Plus bases with many parts take longer to load.", "modIds": ["731604991"]},
                 {"kind": "server", "title": "Restart after adding", "text": "The world must restart once.",
                  "modIds": []},
                 {"kind": "outdated", "title": "Not updated for a while",
                  "text": "Awesome Spyglass! was last updated long ago.", "modIds": ["1404697612"]},
                 {"kind": "balance", "title": "Taming gets easier", "text": "Levels show before a fight.",
                  "modIds": ["1404697612"]}]
        return {"reply": "\n".join([summary] + [f"• {words}" for words in points]),
                "summary": summary, "points": points,
                "loadOrder": ["1609138312", "731604991", "1404697612"],
                "warningItems": items, "warnings": [f"{item['title']}: {item['text']}" for item in items],
                "questions": [],
                "pack": {"name": "Starter", "core": core, "optional": optional},
                "research": {"done": [], "notResearched": ["731604991"]},
                "left": LIMITS["build"] - self.used["build"]}

    def do_mods_research(self, body):
        ids = body.get("modIds")   # research26: one or two Workshop ids, one research allowance each
        if not isinstance(ids, list) or not 1 <= len(ids) <= 2 or len(set(map(str, ids))) != len(ids) \
                or not all(isinstance(mod_id, str) and mod_id.isdigit() and 5 <= len(mod_id) <= 12 for mod_id in ids):
            return self.err(400, "invalid_request", field="modIds")
        refusal = self.capped("research") or self.spend("research", len(ids))
        if refusal:
            return refusal
        self.__dict__.setdefault("research_stored", set()).update(ids if len(ids) == 1 else ())
        return {"scope": "pair" if len(body["modIds"]) == 2 else "mod", "key": "|".join(body["modIds"]), "claims": [],
                "noSources": True, "checkedAt": self.stamp(), "cached": False,
                "left": LIMITS["research"] - self.used["research"]}
