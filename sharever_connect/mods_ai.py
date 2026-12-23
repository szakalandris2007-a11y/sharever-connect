"""What Mod Doctor and the Modpack Builder decide without any window (Mods 0.5.0, part B).

The six Doctor labels as a picture (icon, word, tone), each fix's plan (what changes, when, the list before and
after) and the fix applied to a list of ModEntry, today's AI allowance as sharever.app last reported it, a server
log cleaned before it may be sent, and the Builder's brief and pack in the shapes mods_api sends.

Nothing here talks to the disk, and only check_on_steam talks to the network (mods/lookup, free, called by a
window off the UI thread before AI-suggested ids join a list). AI costs the owner money: nothing here ever
starts an AI call, it only says honestly what one would use.
"""

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone

from .mods_api import AI_UNAVAILABLE, LABELS, LOG_MAX, MONTHLY, STYLES, ModEntry, ModsError

log = logging.getLogger("sharever.mods_ai")

# The six labels, worst first: (word, icon, tone). Every label differs in word and icon, never in colour alone.
LOOK = {
    "verified_issue": ("Verified issue", "Alert", "error"),
    "documented_conflict": ("Documented conflict", "Book", "warning"),
    "likely_issue": ("Likely issue", "Activity", "warning"),
    "possible_issue": ("Possible issue", "Info", "neutral"),
    "no_known_issues": ("No known issues", "Check", "success"),
    "unknown": ("Unknown", "More", "neutral"),
}
assert tuple(LOOK) == LABELS
RANK = {label: index for index, label in enumerate(LABELS)}

# A fix's button ends in "…": it always opens a preview first (board M15).
FIX_BUTTON = {"add": ("Add what is missing…", "Plus"), "remove": ("Remove…", "Close"),
              "disable": ("Turn off for now…", "Stop"), "reorder": ("Fix the order…", "Refresh"),
              "redownload": ("Download again…", "Download")}
NOT_FOUND_BUTTON = ("Remove from list…", "Close")     # a mod Steam doesn't have: never "Download again"
SOURCE_WORDS = {1: "Workshop page", 2: "Author’s notes", 3: "Wiki", 4: "Discussion", 5: "Community"}


def not_on_steam(mod_ids, facts=()):
    """True when Steam's data says none of ``mod_ids`` exists on the Workshop any more (ModFacts.found False)."""
    found = {fact.id: fact.found for fact in facts}
    ids = [mod_id for mod_id in mod_ids]
    return bool(ids) and all(found.get(mod_id) is False for mod_id in ids)


def effective_fix(fix, facts=()):
    """The fix a finding offers: "Download again" for a mod Steam no longer has can't help, so it becomes
    "Remove from list…" (board M15)."""
    if fix is not None and fix.kind == "redownload" and not_on_steam(fix.mod_ids, facts):
        from .mods_api import Fix
        return Fix("remove", tuple(fix.mod_ids))
    return fix


def fix_button(fix, facts=()):
    """(words, icon) of a fix's button, or None when it has none."""
    if fix is None or fix.kind not in FIX_BUTTON:
        return None
    if fix.kind == "remove" and not_on_steam(fix.mod_ids, facts):
        return NOT_FOUND_BUTTON
    return FIX_BUTTON[fix.kind]


def label_words(label):
    return LOOK.get(label, LOOK["unknown"])[0]


# Names ---------------------------------------------------------------------------------------------------------
def names(mods, facts=()):
    """{id: name}: Steam's title when the Doctor read one, else the list's own label, else the Workshop id."""
    found = {entry.id: entry.label for entry in mods if entry.label}
    for fact in facts:
        if fact.title:
            found[fact.id] = fact.title
    return found


def name_of(mod_id, known):
    return known.get(mod_id) or f"Workshop mod {mod_id}"


def joined(items):
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


# Which check found it, and when each one ran (build26) --------------------------------------------------------------
CHECK_WORDS = {"rules": "Rules", "quick": "Quick AI check", "deep": "Deep check", "research": "Research",
                "log": "Server log"}
RAN_WORDS = (("rules", "Rules check"), ("quick", "Quick check"), ("deep", "Deep check"),
             ("research", "Research"))
NOT_ENOUGH = "Not enough info to judge"
NOT_ENOUGH_LOOK = (NOT_ENOUGH, "Help", "neutral")   # grey, its own icon: never the green "No known issues"
NOT_ENOUGH_LINE = "Too little is known about {it} to judge. That is not a clean result."


def source_of(finding, asked=""):
    """The check a finding came from: the server's word (rules, quick, deep, research, log); "" when it sent one
    this build doesn't know; and with none at all (an older server) what the app knows: Steam's rules, or the AI
    check that was asked for."""
    source = getattr(finding, "source", None)
    if source is not None:
        return source if source in CHECK_WORDS else ""
    if finding.origin == "rules":
        return "rules"
    return "deep" if asked == "deep" else "quick"


def source_words(finding, asked=""):
    """ "Rules", "Quick AI check", "Deep check", "Research" or "Server log"; "" for a source nobody knows."""
    return CHECK_WORDS.get(source_of(finding, asked), "")


def not_enough(result):
    """Too little to go on: the answer's label is "unknown" and its summary starts "Not enough info to judge".
    Nothing of it is shown as clean."""
    from .mods_api import NOT_ENOUGH as starts
    summary = getattr(result, "summary", None) or ""
    return getattr(result, "label", "") == "unknown" and summary.strip().casefold().startswith(starts)


def basis_words(basis):
    """ "Read 14 of 16 descriptions · no research · no log" from a Doctor answer's basis; "" without one. A part
    the server didn't send is left out. ``researched`` and ``log`` are a yes/no or a count."""
    if basis is None:
        return ""
    parts = []
    if basis.with_text is not None and basis.mods is not None:
        parts.append(f"Read {basis.with_text} of {basis.mods} description" + ("" if basis.mods == 1 else "s"))
    elif basis.with_text is not None:
        parts.append(f"Read {basis.with_text} description" + ("" if basis.with_text == 1 else "s"))
    researched = basis.researched
    if researched is not None:
        if researched is True:
            parts.append("research read")
        elif not researched:
            parts.append("no research")
        else:
            parts.append(f"research on {researched} mod" + ("" if researched == 1 else "s"))
    if basis.log is not None:
        parts.append("server log read" if basis.log else "no log")
    return " · ".join(parts)


def clock_words(stamp, now=None):
    """ "12:01" for an ISO time today (this PC's clock), "Dec 3, 12:01" for another day; "" if unreadable."""
    if not isinstance(stamp, str) or not stamp:
        return ""
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    when = when.astimezone()
    now = (now or datetime.now(timezone.utc)).astimezone()
    clock = when.strftime("%H:%M")
    return clock if when.date() == now.date() else f"{when.strftime('%b')} {when.day}, {clock}"


def ran_words(times, now=None):
    """ "Rules check 12:00 · Quick check 12:01 · Deep check 12:03" from {check: ISO time}: only the checks that
    ran, each with its time."""
    parts = []
    for check, words in RAN_WORDS:
        clock = clock_words((times or {}).get(check), now)
        if clock:
            parts.append(f"{words} {clock}")
    return " · ".join(parts)


def _moment(when):
    try:
        return datetime.fromisoformat(str(when).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return float("-inf")


def check_times(result, before=None):
    """{check: ISO time} after ``result``: only the times the server itself sent (also for a check that ran
    earlier), added to the ones from earlier answers. A server that sends none gets no line."""
    times = dict(before or {})
    sent = dict(getattr(result, "checks", ()) or ())
    for check, when in sent.items():   # the latest of each kind: an older answer arriving late doesn't win
        if check in dict(RAN_WORDS) and when and (check not in times or _moment(when) >= _moment(times[check])):
            times[check] = when
    return times


# Grouping a Doctor answer ----------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Groups:
    findings: tuple          # worst first, as the server sent them within a label
    clean: tuple             # ids checked with nothing found
    unknown: tuple           # ids Steam had nothing on and no finding names
    counts: dict


def group(result, mods):
    """The Doctor's findings worst first, plus the mods no finding names: checked and clean, or unknown."""
    findings = tuple(sorted(result.findings, key=lambda item: RANK.get(item.label, len(LABELS))))
    named = {mod_id for item in findings for mod_id in item.mod_ids}
    facts = {fact.id: fact for fact in result.mods}
    clean, unknown = [], []
    for entry in mods:
        if entry.id in named:
            continue
        fact = facts.get(entry.id)
        (clean if fact is not None and fact.found else unknown).append(entry.id)
    counts = {label: 0 for label in LABELS}
    for item in findings:
        counts[item.label] += 1
    counts["no_known_issues"] += len(clean)
    counts["unknown"] += len(unknown)
    return Groups(findings, tuple(clean), tuple(unknown), counts)


# Fixes -----------------------------------------------------------------------------------------------------------
def apply_fix(mods, fix, facts=(), steam=None):
    """The list after ``fix``: a new tuple of ModEntry, or None when the fix changes nothing in a list
    (download again, nothing to do, or the mods it names are not in the list any more). With ``steam`` (a
    SteamCheck), an "add" fix adds only the ids Steam confirmed as ARK mods, under Steam's title."""
    mods = tuple(mods)
    ids = [entry.id for entry in mods]
    targets = [mod_id for mod_id in fix.mod_ids]
    if fix.kind == "remove":
        after = tuple(entry for entry in mods if entry.id not in targets)
    elif fix.kind == "disable":
        after = tuple(ModEntry(entry.id, entry.label, False) if entry.id in targets else entry for entry in mods)
    elif fix.kind == "add":
        after = list(mods)
        known = names(mods, facts)
        needs = {fact.id: fact.requires for fact in facts}
        for mod_id in targets:
            if mod_id in ids:   # there but off: turn it on
                index = ids.index(mod_id)
                after[index] = ModEntry(mod_id, after[index].label, True)
                continue
            if steam is not None and not steam.confirmed(mod_id):
                continue   # an id Steam didn't confirm as an ARK mod is never added
            # A mod loads before the mods that need it: above the first one that requires it.
            place = next((index for index, entry in enumerate(after) if mod_id in needs.get(entry.id, ())), None)
            title = steam.titles[mod_id] if steam is not None else known.get(mod_id, "")
            entry = ModEntry(mod_id, title[:120], True)
            after.insert(len(after) if place is None else place, entry)
        after = tuple(after)
    elif fix.kind == "reorder":
        wanted = [mod_id for mod_id in dict.fromkeys(targets) if mod_id in ids]
        slots = sorted(ids.index(mod_id) for mod_id in wanted)
        after = list(mods)
        for slot, mod_id in zip(slots, wanted):
            after[slot] = mods[ids.index(mod_id)]
        after = tuple(after)
    else:
        return None
    return after if after != mods else None


@dataclass(frozen=True)
class Plan:
    """A fix's preview: title, icon, rows of (what, words), the list before and after (order fixes) and the
    confirm button's words. ``after`` None: nothing in the list changes."""
    title: str
    icon: str
    rows: tuple
    confirm: str
    after: tuple | None
    before: tuple = ()
    destructive: bool = False
    blocked: str = ""   # why the confirm stays off (an "add" Steam didn't confirm); "" when it may run
    acts: bool = False  # the confirm does something outside the list (a roll back), though ``after`` is None


# Steam's word on ids before they are added -------------------------------------------------------------------------
LOOKUP_ROUTE = "mods/lookup"
NOT_CHECKED = "Steam couldn’t be checked just now, so nothing new is added. Try again in a moment."
NOT_ON_STEAM = "Steam doesn’t know {who} as an ARK mod, so {it} can’t be added."


@dataclass(frozen=True)
class SteamCheck:
    """What mods/lookup said about ids an AI suggested: ``titles`` holds the ones Steam knows as ARK mods (found,
    for ARK, not banned) under Steam's title. ``checked`` False: sharever.app couldn't be asked (offline, no
    route), so none of them may be added."""
    titles: dict
    checked: bool = True
    requires: dict = field(default_factory=dict)   # id -> the Workshop ids it needs (mods/lookup's requires)

    def confirmed(self, mod_id):
        return self.checked and mod_id in self.titles

    def missing(self, ids):
        return [mod_id for mod_id in dict.fromkeys(ids) if not self.confirmed(mod_id)]


def check_on_steam(api, ids):
    """Ask mods/lookup about ``ids``: a SteamCheck. Blocking: call it off the UI thread (background.read_later).
    Anything but a readable answer is an unchecked SteamCheck, never a yes."""
    from .mods_api import GAME, REPLY_LIMIT, WORKSHOP_ID
    from .workshop_search import server_item
    ids = [mod_id for mod_id in dict.fromkeys(str(i) for i in ids)]
    wanted = [mod_id for mod_id in ids if WORKSHOP_ID.fullmatch(mod_id)]
    if not ids:
        return SteamCheck({})
    post = getattr(api, "_post_raw", None)
    if not callable(post):
        return SteamCheck({}, False)
    titles, requires = {}, {}
    try:
        for start in range(0, len(wanted), 50):
            doc = post(LOOKUP_ROUTE, {"gameId": GAME, "ids": wanted[start:start + 50]}, REPLY_LIMIT)
            items = doc.get("items") if isinstance(doc, dict) and "error" not in doc else None
            if not isinstance(items, list):
                return SteamCheck({}, False)
            for raw in items:
                item = server_item(raw)
                if item is not None and item.id in wanted:
                    titles[item.id] = item.title
                    if item.requires:
                        requires[item.id] = tuple(item.requires)
        from .workshop_search import remember_titles
        remember_titles(titles)
    except Exception as error:   # noqa: BLE001 - offline, a 404 or a bad answer: unchecked, nothing is added
        log.info("mods/lookup failed: %s", getattr(error, "code", type(error).__name__))
        return SteamCheck({}, False)
    return SteamCheck(titles, True, requires)


LIST_WHEN = "Now, in this list. A world that follows it changes only when its creator applies the new version."
WORLD_WHEN = "At the world’s next start, once you press Save changes."


SAVE_FIRST_RUNNING = "The world is saved and the save is checked."
SAVE_FIRST_STOPPED = "Nothing to save: the world is stopped, and its last save stays as it is."
SAVE_SAFE = "Not touched. Only the mod’s files are fetched again: the world’s save stays exactly as it is."
STOP_FIRST = "Stop the world first. Its mods only change while it is stopped."


def plan(fix, mods, facts=(), *, where="list", steam=None, saves=(), running=False, size=None):
    """The preview of ``fix`` on ``mods`` (a list's or a world's, ``where``). An "add" with ``steam`` (a
    SteamCheck of the ids not in the list yet) names them by Steam's titles, and is blocked when Steam couldn't
    be asked or doesn't know one of them as an ARK mod. ``saves``: ids of mods that keep data in a save of their
    own (mod_saves.owners): a world turns one off only after a checked save. ``running``: the world runs now.
    ``size``: the download size of a mod fetched again, when known."""
    fix = effective_fix(fix, facts)
    known = names(mods, facts)
    if steam is not None:
        known.update(steam.titles)
    who = joined(name_of(mod_id, known) for mod_id in fix.mod_ids) or "this mod"
    after = apply_fix(mods, fix, facts, steam)
    when = WORLD_WHEN if where == "world" else LIST_WHEN
    if fix.kind == "add":
        present = {entry.id for entry in mods}
        missing = steam.missing(i for i in fix.mod_ids if i not in present) if steam is not None else []
        if missing:
            if not steam.checked:
                reason = NOT_CHECKED
            else:
                reason = NOT_ON_STEAM.format(who=joined(f"Workshop mod {mod_id}" for mod_id in missing),
                                             it="it" if len(missing) == 1 else "they")
            rows = (("What changes", "Nothing, until Steam confirms each mod to add."),)
            return Plan("Add what is missing", "Plus", rows, "Add", None, blocked=reason)
        placed = []
        for mod_id in fix.mod_ids:
            if after is None or mod_id not in [entry.id for entry in after]:
                continue
            order = [entry.id for entry in after]
            index = order.index(mod_id)
            below = name_of(order[index + 1], known) if index + 1 < len(order) else None
            placed.append(f"{name_of(mod_id, known)} is added" + (f" above {below}." if below else " at the end."))
        rows = (("What changes", " ".join(placed) or f"{who} is already on."),
                ("Download", "The host’s Connect gets it for the server. Each player gets it in Steam."),
                ("When", when))
        return Plan("Add what is missing", "Plus", rows, "Add", after)
    if fix.kind == "remove" and not_on_steam(fix.mod_ids, facts):
        rows = (("What changes", f"{who} is taken off the list. Steam doesn’t have it any more, so it can’t be "
                                 "downloaded again."),
                ("In the game", "A world that already used it can lose what came from it."),
                ("When", when))
        return Plan(f"Remove {who} from the list", "Close", rows, "Remove", after, destructive=True)
    if fix.kind == "remove":
        rows = (("What changes", f"{who} is taken off the list."),
                ("In the game", "A world that already used it can lose what came from it."),
                ("When", when))
        return Plan(f"Remove {who}", "Close", rows, "Remove", after, destructive=True)
    if fix.kind == "disable" and where == "world" and set(fix.mod_ids) & set(saves):
        rows = (("First", SAVE_FIRST_RUNNING if running else SAVE_FIRST_STOPPED),
                ("What changes", f"{who} stays on the list, switched off."),
                ("In the game", "Things that come from this mod can be missing until it is back on."),
                ("When", "At the next start, once you press Save changes."))
        return Plan(f"Turn off {who} for now", "Stop", rows, "Save, then turn off", after)
    if fix.kind == "disable":
        rows = (("What changes", f"{who} stays on the list, switched off."),
                ("In the game", "Things that come from it can be missing until it is back on."),
                ("When", when))
        return Plan(f"Turn off {who} for now", "Stop", rows, "Turn off", after)
    if fix.kind == "reorder":
        moved = [entry for entry in (after or ())]
        first = next((entry.id for entry, old in zip(moved, mods) if entry.id != old.id), None)
        words = (f"{name_of(first, known)} moves up to load first." if first else "The order already matches.")
        rows = (("What changes", words), ("When", when + " Nothing downloads."))
        return Plan("Fix the order", "Refresh", rows, "Fix the order", after, before=tuple(mods))
    if fix.kind == "redownload":
        fetched = f"{who} is removed from this PC and downloaded again" + (f", {size_words(size)}." if size
                                                                             else ".")
        rows = (("What changes", "Nothing in the list. " + fetched),
                ("Your save", SAVE_SAFE),
                ("Where", "In Steam, on each PC with the mod: unsubscribe from it, then subscribe again, while ARK is closed."))
        return Plan(f"Download {who} again", "Download", rows, "Close", None)
    return Plan("Nothing to fix", "Info", (("What changes", "Nothing."),), "Close", None)


def rollback_plan(who, since="", *, running=False):
    """Board M15's safe roll back: the kept older files go back in place (mod_store, no download). Only ever while
    the world is stopped: running, the confirm stays off and says why."""
    rows = (("What changes", f"The files from {since}, kept on this PC, are put back." if since
             else "The files from before the update, kept on this PC, are put back."),
            ("Your save", "Not touched."),
            ("Players", "Get the same files when they join."),
            ("When", "Now. The world has to be stopped."))
    return Plan(f"Roll back {who}", "Back", rows, "Roll back", None, blocked=STOP_FIRST if running else "",
                acts=True)


def limit_state(allowance, now=None, *, today=None):
    """(icon, words) for board M22's "AI is paused" and "the day's checks are used up", else None."""
    if not allowance.available:
        return "Stop", "AI checks are paused for this month. The rules still run."
    quota = allowance.quota("ai", today)
    if quota.left == 0:
        if quota.limit:
            return "Clock", f"{quota.limit} of {quota.limit} AI checks used today. The rules still run."
        return "Clock", "Today’s AI checks are used up. The rules still run."
    return None


# Today's allowance -----------------------------------------------------------------------------------------------
KINDS = ("ai", "deep", "build", "research", "packs")
NOUN = {"ai": ("AI check", "AI checks"), "deep": ("deep check", "deep checks"),
        "build": ("Builder message", "Builder messages"), "research": ("source lookup", "source lookups"),
        "packs": ("pack", "packs")}   # packs: Builder conversations a day
PAUSED = "AI is paused{until}. Everything else works."


def paused_words(resumes_at=None):
    """"AI is paused until 1 January. Everything else works.", without the date when the server gave none."""
    until = ""
    if resumes_at:
        try:
            when = date.fromisoformat(resumes_at[:10])
            until = f" until {when.day} {when.strftime('%B')}"
        except ValueError:
            until = ""
    return PAUSED.format(until=until)


@dataclass
class Quota:
    left: int | None = None     # what sharever.app last said, None before it said anything today
    limit: int | None = None
    back_at: float | None = None   # time.time() when a daily limit ends, from retryAfterSec


@dataclass
class Allowance:
    """Today's AI allowance, as sharever.app last reported it (kept for this run of Connect only). Nothing is
    guessed: before the first answer of the day the app only says what one use costs."""
    day: date = field(default_factory=date.today)
    quotas: dict = field(default_factory=lambda: {kind: Quota() for kind in KINDS})
    available: bool = True          # False: the month's shared AI budget is used up (mods/limits or a cap said so)
    limits_live: bool | None = None  # mods/limits answers (None not asked yet; False: not on this server)
    resumes_at: str | None = None    # while paused: the date AI comes back, when the server said
    # mods/limits carries "describe" (None not known yet; False: a server before mods/describe, never asked)
    describe_live: bool | None = None

    def quota(self, kind, today=None):
        today = today or date.today()
        if today != self.day:
            self.day, self.quotas = today, {name: Quota() for name in KINDS}
        return self.quotas[kind]

    def note(self, kind, left, *, today=None):
        if type(left) is int and left >= 0:
            quota = self.quota(kind, today)
            quota.left = left
            if left > 0:
                quota.back_at = None

    def apply(self, limits, now, *, today=None):
        """What mods/limits said: every kind's uses left and daily limit, and whether AI runs this month."""
        self.available = limits.available
        self.resumes_at = None if limits.available else getattr(limits, "resumes_at", None)
        self.describe_live = getattr(limits, "describe", None) is not None
        packs = self.quota("packs", today)
        packs.left, packs.limit = limits.conversations_left, limits.conversations_limit
        if packs.left is not None and packs.limit is not None:
            packs.left = min(packs.left, packs.limit)
        for kind, key in LIMIT_KEYS.items():
            part = limits.kinds.get(key)
            if part is None:
                continue
            quota = self.quota(kind, today)
            quota.left, quota.limit = part.left, part.limit
            quota.back_at = now + limits.resets_in if part.left == 0 and limits.resets_in else None

    def refused(self, kind, error, now, *, today=None):
        """A 429 daily_limit: none left, and when more come if the server said."""
        quota = self.quota(kind, today)
        quota.left = 0
        if getattr(error, "limit", None) is not None:
            quota.limit = error.limit
        retry = getattr(error, "retry_after", None)
        quota.back_at = now + retry if retry else None

    def pause(self, resumes_at=None):
        """The month's shared AI budget is used up (a monthly_limit answer): every AI button stops."""
        self.available = False
        self.resumes_at = resumes_at or self.resumes_at

    @property
    def paused(self):
        return not self.available

    def paused_line(self):
        return paused_words(self.resumes_at)

    def began(self, today=None):
        """A new Builder conversation got its first answer: one of today's packs is used."""
        quota = self.quota("packs", today)
        if quota.left is not None:
            quota.left = max(0, quota.left - 1)

    def spent(self, kind, today=None):
        quota = self.quota(kind, today)
        return quota.left == 0 or not self.available

    def line(self, kind, now, *, today=None):
        """"3 AI checks left today", "No AI checks left today · more in about 4 h", or what one use costs; while
        the month's AI budget is used up, the one paused line."""
        quota = self.quota(kind, today)
        one, many = NOUN[kind]
        if not self.available:
            return self.paused_line()
        if quota.left is None:
            return f"Uses 1 of today’s {many}"
        if quota.left == 0:
            more = ""
            if quota.back_at is not None and quota.back_at > now:
                hours = max(1, round((quota.back_at - now) / 3600))
                more = f" · more in about {hours} h"
            return f"No {many} left today{more}"
        total = f" of {quota.limit}" if quota.limit and quota.limit >= quota.left else ""
        return f"{quota.left}{total} {one if quota.left == 1 and not total else many} left today"


ALLOWANCE = Allowance()

AI_SUMMARY = "AI summary · can be wrong"
SUMMARY_PAUSED = "AI summaries are paused for today."
SUMMARIES_KEPT = 200


class Describer:
    """A mod's AI summary for its Details sheet (mods/describe), and only there: Browse's cards never ask.

    ``ask(mod_id)`` blocks: call it off the UI thread. It answers a mods_api.Described, or None when there is
    nothing to show (no sharever.app, a server without the route, a reply Connect can't read, no network): the
    sheet then shows the original text and says nothing. A summary read once is kept for this run; a server
    that answered 403/404, or whose mods/limits has no "describe", isn't asked again this run."""

    def __init__(self, api, allowance=None):
        self.api = api                  # () -> ModsApi or None
        self.allowance = allowance if allowance is not None else ALLOWANCE
        self.gone = False
        self.kept = {}

    def ready(self):
        """Worth asking: sharever.app is there and nothing said this server has no summaries."""
        return not self.gone and self.allowance.describe_live is not False and self.api() is not None

    def cached(self, mod_id):
        return self.kept.get(str(mod_id))

    @staticmethod
    def note(word):
        """Once per run on the contract log: how the first mods/describe call went, as one fixed word."""
        from .social import note_once
        note_once("mods/describe", f"mods/describe: {word}")

    def ask(self, mod_id):
        mod_id = str(mod_id)
        if mod_id in self.kept:
            return self.kept[mod_id]
        if not self.ready():
            return None
        api = self.api()
        try:
            found = api.describe([mod_id]).get(mod_id)
        except ModsError as error:
            if error.status in (403, 404):
                self.gone = True
            log.info("mods/describe failed: %s", error.code)
            status = error.status
            self.note("network" if status is None and error.code == "network" else "not_found" if status == 404
                      else "client_error" if status is not None and 400 <= status < 500 else "server_error")
            return None
        except Exception as error:   # noqa: BLE001 - the sheet shows the original text
            log.info("mods/describe failed: %s", type(error).__name__)
            return None
        self.note("ok")
        if found is not None and found.sections:
            self.kept[mod_id] = found
            while len(self.kept) > SUMMARIES_KEPT:
                self.kept.pop(next(iter(self.kept)))
        return found
LIMIT_KEYS = {"ai": "doctor", "deep": "deep", "build": "builder", "research": "research"}   # Allowance -> mods/limits


def read_limits(owner, api, allowance, later, then):
    """Ask mods/limits (free, no AI call) off the UI thread with ``later`` (background.read_later), put the answer in
    ``allowance`` and call ``then``. A server without the route (403/404) is not asked again this run; until it
    answers, the allowance goes by the `left` in each Doctor, Builder and research answer."""
    if api is None or allowance.limits_live is False or not hasattr(api, "limits"):
        return False

    def work():
        try:
            return api.limits(), None
        except ModsError as error:
            return None, error

    def done(answer):
        limits, error = answer
        if error is None:
            allowance.limits_live = True
            allowance.apply(limits, time.time())
        elif error.status in (403, 404):
            allowance.limits_live = False
        then()

    later(owner, "ai limits", work, done)
    return True


def daily_limit(error):
    return isinstance(error, ModsError) and error.code == "daily_limit"


def monthly_limit(error):
    """The month's shared AI budget is used up: 503 ai_unavailable with reason monthly_limit (mods/build,
    mods/research). Its other reasons (not_configured, incomplete, error) are not the cap."""
    return isinstance(error, ModsError) and error.code == AI_UNAVAILABLE and error.reason == MONTHLY


# A server log, cleaned before it may be sent ----------------------------------------------------------------------
_PLAYER_LINE = re.compile(r"(joined this ARK|left this ARK|was killed|Tribe |tamed a|\bSteamID\b|"
                          r"\bAdminCmd\b|\bChat\b|\[chat\]|:\s*\".*\"$)", re.IGNORECASE)
_SESSION = re.compile(r"(SessionName=)[^?\"\r\n]*?(?=\?|\s+-\w|\"|$)", re.IGNORECASE)   # spaces too
_ADDRESS = re.compile(r"(?<![\d.])\d{1,3}(?:\.\d{1,3}){3}(?::\d{1,5})?(?![\d.])")
# 0.5.0 security: any password-like key's value (ServerAdminPassword, ServerPassword, SpectatorPassword, an RCON
# password), as key=value on a line or ?Key=value inside the launch command line.
_LOG_SECRET = re.compile(r"(?i)(\b\w*(?:password|passwd|pwd)\s*[=:]\s*)(\"[^\"]*\"|[^?\s\"&,;]*)")
# C:\Users\<name>\... keeps the rest of the path (it tells which mod file), never the name.
_USER_PATH = re.compile(r"(?i)\b([a-z]:[\\/]+(?:users|documents and settings)[\\/]+)"
                        r"(?:[^\\/\r\n\"'?<>|]+?(?=[\\/])|[^\\/\s\"'?<>|]+)")
_STEAM_ID = re.compile(r"(?<!\d)7656119\d{10}(?!\d)")


def redact_log_line(line, names=None):
    """One server-log line with no secrets: password values (also ?Key=value in the command line), the user
    name in C:\\Users\\<name>, IPv4 and IPv6 addresses, 17-digit Steam ids, e-mails, tokens and this PC's names.
    Running it twice changes nothing more."""
    from . import assistant, event_log
    from .ark_hosting import redact_log   # loaded with the app anyway; not at import, it is a big module
    line = _LOG_SECRET.sub(lambda match: match.group(1) + "<removed>", redact_log(str(line)))
    line = _SESSION.sub(lambda match: match.group(1) + "<name removed>", line)
    line = _USER_PATH.sub(lambda match: match.group(1) + "<user>", line)
    line = _STEAM_ID.sub("<steam id>", line)
    line = _ADDRESS.sub("<address>", line)
    line = assistant._IPV6.sub("<address>", line)
    line = assistant._EMAIL.sub("<email>", line)
    line = assistant._TOKENS.sub("<token>", line)
    line = assistant._LONG_SECRET.sub("<token>", line)
    line = event_log.redact(line)   # what the diagnostics log hides too (sign-in keys, hashes)
    line = _USER_PATH.sub(lambda match: match.group(1) + "<user>", line)
    names = assistant.local_names() if names is None else ({names} if isinstance(names, str) else set(names))
    for name in sorted((name for name in names if name and len(name) >= 3), key=len, reverse=True):
        if name.lower() not in ("user", "users", "address", "removed"):
            line = re.sub(re.escape(name), "<pc>", line, flags=re.IGNORECASE)
    return line


def redact_log_text(text, names=None):
    """Every line of ``text`` through redact_log_line (mods_api.doctor runs it again before sending)."""
    if not isinstance(text, str):
        return ""
    return "\n".join(redact_log_line(line, names) for line in text.split("\n"))


@dataclass(frozen=True)
class CleanLog:
    text: str            # exactly what would be sent
    dropped: int         # lines left out because they named players or chat
    cut: bool            # the start was left out to stay under LOG_MAX


def clean_log(text, names=None):
    """A pasted server log as it may leave this PC: passwords, keys, paths, addresses, Steam ids and this PC's
    names removed; lines about players (joins, chat, tribes, kills) left out; the last LOG_MAX bytes kept,
    because the end is where a world stops."""
    if not isinstance(text, str):
        return CleanLog("", 0, False)
    kept, dropped = [], 0
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not line.strip():
            continue
        if _PLAYER_LINE.search(line):
            dropped += 1
            continue
        kept.append(redact_log_line(line, names)[:400])
    cut = False
    while kept and len("\n".join(kept).encode("utf-8")) > LOG_MAX:
        kept.pop(0)
        cut = True
    return CleanLog("\n".join(kept), dropped, cut)


def size_words(size):
    """1.0 KB under a megabyte, else MB or GB with one decimal."""
    if size is None:
        return ""
    if size < 1024 * 1024:
        return f"{max(size, 1) / 1024:.1f} KB" if size else "0 KB"
    if size < 1024 ** 3:
        return f"{size / 1024 ** 2:.0f} MB"
    return f"{size / 1024 ** 3:.1f} GB"


# Time words -------------------------------------------------------------------------------------------------------
def ago(stamp, now=None):
    """"just now", "12 minutes ago", "3 h ago" or the day, from an ISO time the server sent; "" if unreadable."""
    if not isinstance(stamp, str) or not stamp:
        return ""
    try:
        when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    now = now or datetime.now(timezone.utc)
    seconds = (now - when).total_seconds()
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{round(seconds / 60)} minutes ago"
    if seconds < 86400:
        return f"{round(seconds / 3600)} h ago"
    from .words import short_day
    return f"on {short_day(when)}"


# The Builder ------------------------------------------------------------------------------------------------------
STYLE_WORDS = {"relaxed": "Relaxed", "balanced": "Balanced", "hardcore": "Hardcore"}
assert tuple(STYLE_WORDS) == STYLES
MAP_ID = re.compile(r"[A-Za-z0-9_]{1,64}")


def brief(*, style=None, map_id=None, players=None, wants="", avoid="", max_mods=None, must_have=()):
    """The brief mods/build takes: only what was chosen, each field inside the contract's bounds."""
    doc = {}
    if isinstance(map_id, str) and MAP_ID.fullmatch(map_id):
        doc["mapId"] = map_id
    if type(players) is int and 1 <= players <= 100:
        doc["players"] = players
    if style in STYLES:
        doc["style"] = style
    if isinstance(wants, str) and wants.strip():
        doc["wants"] = wants.strip()[:500]
    if isinstance(avoid, str) and avoid.strip():
        doc["avoid"] = avoid.strip()[:300]
    ids = [mod_id for mod_id in dict.fromkeys(must_have) if isinstance(mod_id, str) and re.fullmatch(r"\d{5,12}", mod_id)]
    if ids:
        doc["mustHave"] = ids[:10]
    if type(max_mods) is int and 5 <= max_mods <= 30:
        doc["maxMods"] = max_mods
    return doc


def brief_words(doc, map_names=None):
    """"Ragnarok · 3 players · Balanced · up to 15 mods" for the line above the chat."""
    parts = []
    if doc.get("mapId"):
        parts.append((map_names or {}).get(doc["mapId"], doc["mapId"]))
    if doc.get("players"):
        parts.append(f"{doc['players']} player" + ("" if doc["players"] == 1 else "s"))
    if doc.get("style"):
        parts.append(STYLE_WORDS[doc["style"]])
    if doc.get("maxMods"):
        parts.append(f"up to {doc['maxMods']} mods")
    return " · ".join(parts) or "Any map · any style"


def pack_entries(pack, optional_on=(), steam=None):
    """The draft list: the core picks, then the optional ones switched on, each once. With ``steam`` (a
    SteamCheck), only the picks Steam confirmed as ARK mods, under Steam's titles."""
    if pack is None:
        return ()
    chosen, seen = [], set()
    for pick in tuple(pack.core) + tuple(item for item in pack.optional if item.id in set(optional_on)):
        if pick.id not in seen:
            seen.add(pick.id)
            if steam is not None and not steam.confirmed(pick.id):
                continue
            title = steam.titles[pick.id] if steam is not None else (pick.title or "")
            chosen.append(ModEntry(pick.id, title[:120], True))
    return tuple(chosen[:200])


def load_order(pack, server_order=(), requires=None):
    """Every pick's place in the load order, the optional ones too (switched on, a pick is already in its
    place): the server's order first; a core pick it left out goes after the last core pick placed; an optional
    one it left out goes right after the last mod it needs (``requires``: id -> ids), else right after the core
    picks. Never just at the end."""
    if pack is None:
        return ()
    requires = requires or {}
    core = list(dict.fromkeys(pick.id for pick in pack.core))
    optional = [mod_id for mod_id in dict.fromkeys(pick.id for pick in pack.optional) if mod_id not in core]
    known = set(core) | set(optional)
    order = [mod_id for mod_id in dict.fromkeys(server_order) if mod_id in known]
    last = {}   # what a rule below last put after a mod (or after the core picks): the next one follows it

    def after_core():
        return max((order.index(mod_id) + 1 for mod_id in core if mod_id in order), default=0)

    for mod_id in core:
        if mod_id not in order:
            order.insert(after_core(), mod_id)
    for mod_id in optional:
        if mod_id not in order:
            needs = [need for need in requires.get(mod_id, ()) if need in order]
            after = max(needs, key=order.index) if needs else None   # None: the core picks
            at = order.index(last[after]) + 1 if after in last else order.index(after) + 1 if after else after_core()
            order.insert(at, mod_id)
            last[after] = mod_id
    return tuple(order)


def in_order(entries, order):
    """``entries`` in ``order`` (ids); one the order doesn't name keeps its turn after the others."""
    place = {mod_id: index for index, mod_id in enumerate(order)}
    return tuple(sorted(entries, key=lambda entry: place.get(entry.id, len(place))))


def moved(order, shown, mod_id, target):
    """``order`` (every pick) after ``mod_id`` is dropped at place ``target`` (0-based) among ``shown`` (the
    ids in the draft, in order, as they were before the move)."""
    rest = [item for item in shown if item != mod_id]
    target = max(0, min(len(rest), target - (1 if mod_id in shown and shown.index(mod_id) < target else 0)))
    full = [item for item in order if item != mod_id]
    if target < len(rest):
        at = full.index(rest[target]) if rest[target] in full else len(full)
    else:
        at = full.index(rest[-1]) + 1 if rest and rest[-1] in full else len(full)
    full.insert(at, mod_id)
    return tuple(full)


def lead_of(text, limit):
    """(lead, rest) of a text: the lead is at most ``limit`` characters, ending at a sentence when one ends in
    its second half, else at a word with "…"; the rest is what a press on More shows. ("…" starts a rest cut
    inside a sentence.)"""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text, ""
    cut = max(text.rfind(mark, 0, limit) for mark in (". ", "! ", "? "))
    if cut >= limit // 2:
        return text[:cut + 1], text[cut + 2:].strip()
    cut = text.rfind(" ", 0, limit)
    if cut < limit // 2:
        cut = limit - 1   # one long word
    return text[:cut].rstrip(" ,;:") + "…", "…" + text[cut:].strip()


def pack_size(pack, optional_on=()):
    """(bytes known, every size known) of the draft list."""
    picks = [pick for pick in (pack.core if pack else ())] + [
        pick for pick in (pack.optional if pack else ()) if pick.id in set(optional_on)]
    total = sum(pick.size_bytes or 0 for pick in picks)
    return total, all(pick.size_bytes is not None for pick in picks)


def pack_line(pack, optional_on=()):
    count = len(pack_entries(pack, optional_on))
    total, whole = pack_size(pack, optional_on)
    words = f"{count} mod" + ("" if count == 1 else "s")
    if total:
        words += f" · {size_words(total)}" + ("" if whole else " and more")
    elif count:
        words += " · size not known"
    return words
