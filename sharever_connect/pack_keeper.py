"""The Builder's pack between two answers: it never gets shorter by itself, whatever sharever.app answers (24 Dec: a
list of 20 mods came back as 14). No Qt here.

The rule (merge). A mod that was in the pack and isn't in the answer stays, at its place and on or off as it was,
unless the message just sent asked for it:

* by name: "Remove Primal Fear", "Primal Fear should go", "take Primal Fear and S+ out", "remove 731604991".
  The mod's whole name (small and capital letters, marks and a part in brackets don't matter) or its Workshop number
  stands right beside a word for taking away, with only little words between, or in a list with one that does.
* by a general wish: "Fewer mods", "Smaller download", "at most 10 mods" (when the pack has more), "Remove the dino
  mods". Then whatever the answer left out goes, except a mod the same message wants to keep. An answer sharever.app
  had to cut short proves nothing: only a mod asked for by name goes then.

Everything else is a doubt, and in doubt the mod stays: its name alone, a part of its name, a question ("Is it better
without Primal Fear?"), "don't", "keep", "if", a name two mods share, words for taking away about something else. A mod
the Builder never got to see (more than SEND_MOST) and an answer with no mods at all take nothing away either.

On and off: a mod that was on stays on; only such a removal lets the answer turn a core mod into an optional one that is
off. A mod the player has off stays off until he turns it on, or names it and the answer puts it in the core.

The order (beside): the answer's loadOrder, without unknown and repeated ids; a mod it lacks goes right after the mod it
stood behind before.
"""

import re
from dataclasses import dataclass, replace

from . import mods_ai
from .mods_api import ModEntry, Pack, Pick

SEND_MOST = 60   # mods/build's currentPack takes no more


# The pack ----------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class State:
    """The whole draft at one moment: what Undo brings back."""

    pack: Pack | None = None
    on: frozenset = frozenset()         # the optional mods that are on (a core mod always is)
    order: tuple = ()                   # every mod's place, the ones that are off too
    server_order: tuple = ()            # the part of the order that a later look at Steam never changes
    moved: bool = False                 # the player dragged a mod
    held_off: frozenset = frozenset()   # the optional mods the player has off (a new suggestion isn't one yet)

    @property
    def picks(self):
        return {} if self.pack is None else {pick.id: pick for pick in reversed(self.pack.core + self.pack.optional)}


@dataclass(frozen=True)
class Change:
    state: State
    added: tuple = ()        # Picks
    removed: tuple = ()
    turned_off: tuple = ()

    @property
    def words(self):
        """ "Added 3 · Removed 0"."""
        return f"Added {len(self.added)} · Removed {len(self.removed)}" + (
            f" · Turned off {len(self.turned_off)}" if self.turned_off else "")

    @property
    def names(self):
        """Which mods went or are off now, or ""."""
        return " ".join(f"{words}: {mods_ai.joined(name_of(pick) for pick in picks)}." for words, picks in
                        (("Removed", self.removed), ("Turned off", self.turned_off)) if picks)


def name_of(mod):
    return getattr(mod, "title", None) or getattr(mod, "label", None) or f"Workshop mod {mod.id}"


def once(mods):
    """Each id once: the first one."""
    found = {}
    for item in mods:
        found.setdefault(item.id, item)
    return list(found.values())


def start_state(mods, name=""):
    """The pack a list, a world or an import starts with: every mod once, in its order; one that is off is an
    optional mod that is off."""
    mods = once(mods)
    if not mods:
        return State()
    picks = {entry.id: Pick(entry.id, entry.label or None, "", None, ()) for entry in mods}
    off = frozenset(entry.id for entry in mods if not entry.enabled)
    order = tuple(entry.id for entry in mods)
    return State(Pack(name, tuple(picks[i] for i in order if i not in off), tuple(picks[i] for i in order if i in off)),
                 frozenset(), order, order, False, off)


def everything(state):
    """Every mod of the pack in its order, on or off: what goes with a message."""
    if state.pack is None:
        return ()
    core = {pick.id for pick in state.pack.core}
    return mods_ai.in_order(tuple(ModEntry(pick.id, (pick.title or "")[:120], pick.id in core or pick.id in state.on)
                                  for pick in state.picks.values()), state.order)


def beside(new, old):
    """``new`` (ids) with each id of ``old`` it lacks right after the one it stood behind in ``old``; the first of
    them goes before the next one of ``old`` that is there. Each id once."""
    found = list(dict.fromkeys(new))
    old = list(dict.fromkeys(old))
    for index, mod_id in enumerate(old):
        if mod_id in found:
            continue
        if index:
            at = found.index(old[index - 1]) + 1   # there by now: ``old`` is gone through from its start
        else:
            at = next((found.index(later) for later in old if later in found), len(found))
        found.insert(at, mod_id)
    return tuple(found)


def without(state, mod_id):
    """The Change when the player takes ``mod_id`` out himself."""
    pick = state.picks.get(mod_id)
    if pick is None:
        return Change(state)

    def rest(ids):
        return tuple(item for item in ids if item != mod_id)

    pack = replace(state.pack, core=tuple(item for item in state.pack.core if item.id != mod_id),
                   optional=tuple(item for item in state.pack.optional if item.id != mod_id))
    return Change(replace(state, pack=pack, on=state.on - {mod_id}, order=rest(state.order),
                          server_order=rest(state.server_order), held_off=state.held_off - {mod_id}), (), (pick,))


def merge(before, answer, load_order=(), message="", *, unseen=(), whole=True, requires=None):
    """The Change from ``before`` (a State) with the answer's pack and loadOrder, after ``message``. ``unseen``: ids that
    didn't go with it; ``whole``: the answer wasn't cut short."""
    old = before.picks
    core = once(answer.core)
    optional = once(answer.core + answer.optional)[len(core):]
    new = {pick.id: known(pick, old.get(pick.id)) for pick in core + optional}
    if old and not new:
        return Change(before)
    said = asked(message, {mod_id: pick.title or "" for mod_id, pick in old.items()})

    def may_go(mod_id):
        return mod_id not in unseen and mod_id not in said.kept and (mod_id in said.named or (said.fewer and whole))

    gone = {mod_id for mod_id in old if mod_id not in new and may_go(mod_id)}
    old_core = [] if before.pack is None else [pick.id for pick in before.pack.core]
    old_optional = [] if before.pack is None else [pick.id for pick in before.pack.optional if pick.id not in old_core]
    stays_off = {pick.id for pick in core if pick.id in before.held_off and pick.id not in said.mentioned}
    core_ids = [pick.id for pick in core if pick.id not in stays_off]
    optional_ids = [pick.id for pick in optional] + [pick.id for pick in core if pick.id in stays_off]
    core_ids = beside(core_ids, [i for i in old_core if i not in gone and i not in optional_ids])
    optional_ids = beside(optional_ids, [i for i in old_optional if i not in gone and i not in core_ids])
    turned_off = [i for i in optional_ids if i in old_core and i in new and may_go(i)]
    on = frozenset(i for i in optional_ids if (i in old_core or i in before.on) and i not in turned_off)
    picks = {**old, **new}
    pack = replace(answer, core=tuple(picks[i] for i in core_ids), optional=tuple(picks[i] for i in optional_ids),
                   name=answer.name or (before.pack.name if before.pack is not None else ""))
    there = set(core_ids) | set(optional_ids)
    placed = beside([i for i in load_order if i in there], [i for i in before.order if i in there])
    order = mods_ai.load_order(pack, placed, requires)
    return Change(State(pack, on, order, placed, before.moved and order == before.order,
                        before.held_off & frozenset(optional_ids) - on),
                  tuple(picks[i] for i in order if i not in old),
                  tuple(old[i] for i in dict.fromkeys(before.order + tuple(old)) if i in gone),
                  tuple(picks[i] for i in turned_off))


def known(pick, before):
    """An answer's pick, with what it doesn't say from the one before it."""
    if before is None:
        return pick
    return replace(pick, title=pick.title or before.title, reason=pick.reason or before.reason,
                   size_bytes=before.size_bytes if pick.size_bytes is None else pick.size_bytes,
                   sources=pick.sources or before.sources)


# More than the Builder reads ---------------------------------------------------------------------------------------
def suggested_aside(entries, aside=()):
    """Which mods to leave out of the message, as a first choice: the ones chosen before, then the ones that are off,
    then the last of the order. () when all of them fit."""
    ids = [entry.id for entry in entries]
    over = len(ids) - SEND_MOST
    if over <= 0:
        return ()
    wanted = [i for i in ids if i in set(aside)] + [entry.id for entry in reversed(entries) if not entry.enabled] + ids[::-1]
    chosen = set(list(dict.fromkeys(wanted))[:max(over, len(set(ids) & set(aside)))])
    return tuple(i for i in ids if i in chosen)


# Leaving the Builder -----------------------------------------------------------------------------------------------
def to_save(state, own=(), steam=None):
    """The mods a save takes, in order: every one that is on, and the ones that are off of ``own`` (the list the player
    started from), still off. With ``steam`` (mods_ai.SteamCheck) a suggested mod Steam doesn't know stays out; one of
    ``own`` never does: the player had it before."""
    found = []
    for entry in everything(state):
        if not entry.enabled and entry.id not in own:
            continue
        if steam is not None and steam.confirmed(entry.id):
            entry = replace(entry, label=steam.titles[entry.id][:120])
        elif steam is not None and entry.id not in own:
            continue
        found.append(entry)
    return tuple(found)


def lost(before, after):
    """What of ``before`` (ModEntry) isn't in ``after``."""
    there = {entry.id for entry in after}
    return tuple(entry for entry in before if entry.id not in there)


def world_loses(now, mods):
    """The names a world loses when ``mods`` (ModEntry) take the place of ``now`` (worlds/get's mods): {id: name}. One
    that is only turned off counts too, as when a followed list changes: the world runs without it."""
    on = {entry.id: entry.enabled for entry in mods}
    found = {}
    for item in now if isinstance(now, list) else ():
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        name = str(item.get("label") or "")[:80] or f"Workshop mod {item['id']}"
        if item["id"] not in on:
            found[item["id"]] = name
        elif not on[item["id"]] and item.get("enabled") is not False:
            found[item["id"]] = f"{name} (turned off)"
    return found


def leaves_none(now, mods):
    """True when ``mods`` would empty a world or list that has mods (``now``): nothing Connect applies by itself may
    do that. Only the player, taking them out by hand in the Mods tab."""
    return bool(now) and not mods


# What a message asks for -------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Asked:
    named: frozenset = frozenset()       # to take away, by name or number
    kept: frozenset = frozenset()        # named where the message says no, keep, if … about it
    mentioned: frozenset = frozenset()   # named anywhere else
    fewer: bool = False                  # a general wish for fewer mods or a smaller download


# English, and the few Hungarian words for the same.
_TAKE = re.compile(
    r"\b(?:remov(?:e|ing|ed)|delet(?:e|ing|ed)|uninstall(?:ing|ed)?|exclud(?:e|ing)|ditch|drop(?:ping|ped)?(?! rates?\b)|"
    r"replac(?:e|ing)|get(?:ting)? rid of|instead of|without|no more(?! than\b)|(?:should|must|can|has to|have to) go|"
    r"(?:don't|dont|do not|no longer) (?:want|need)(?! (?:to|you)\b)|"
    r"(?:tak|leav|throw|kick|cut)(?:e|ing)?\b(?=.*\b(?:out|off|away)\b)|"
    r"(?:vedd|vegyed|szedd|hagyd|dobd) (?:ki|le)|kivenni|töröld|törölni|távolítsd el|cseréld|nem kell(?! \S*ni\b)|"
    r"nélkül|ne legyen)(?!\w)")
_DOUBT = re.compile(
    r"n't\b|\b(?:not|dont|never|no need|keep\w*|stay\w*|except|besides|apart from|other than|without \w+ing|if|whether|"
    r"unless|maybe|perhaps|might|should i|should we|why|what|how|ne|nem|ha|hagyd|marad\w*|kivéve|miért|mi)\b")
_POLITE = re.compile(r"\b(?:(?:can|could|would|will) (?:you|we)|please|pls|kérlek|légyszi\w*)\b")
_THINGS = r"(?:mods?|downloads?|packs?|(?:mod )?lists?|sizes?|mod\w*|letöltés\w*|csomag\w*)"
_FEWER = re.compile(
    r"\b(?:(?:fewer|less|too many|kevesebb|túl sok) (?:[^\W\d]+ ){0,2}mod(?:s|ot)?|"
    r"(?:smaller|lighter|slimmer|shorter|reduce|shrink|trim|cut down(?: on)?|kisebb) (?:[^\W\d]+ ){0,3}" + _THINGS + r"|"
    r"(?:the |this )?(?:downloads?|packs?|lists?|it|size) (?:is |are |a )?(?:bit |much )?"
    r"(?:smaller|lighter|shorter|too (?:big|large|heavy|long)))\b")
_MOST = re.compile(r"\b(?:only|just|max(?:imum)?(?: of)?|at most|up to|(?:no|not) more than|under|below|less than|fewer than|"
                   r"down to|limit (?:it |this )?to|legfeljebb) (\d{1,3}) ?(mods?|gb|gigabytes?)\b")
_MORE = re.compile(r"\b(?:add\w*|more(?! than\b)|extra|another|new)\b")
_GROUP = re.compile(r"\b(?:mods|ones|everything|duplicates|modokat)\b")
_POSSIBLE = re.compile(r"\bif (?:possible|you can|that's possible)\b")
_LITTLE = frozenset("""a an the also mod mods called named my our your this these those that it its it's them both all just only
    please pls now too as well completely entirely altogether again anymore any more from in of out off away pack list world i
    we want wanted would like to be is are should must has have need needs get got gets and or first thanks thank you really
    can could will for me us ki le el kérlek is az egy ezt azt ezeket azokat a modot modokat csomagból listából listáról
    benne belőle""".split())
_PARTS = re.compile(
    r"\s*(?P<list>,|:|&|/|\n|\b(?:and|or|és|vagy)\b)\s*|"
    r"(?P<cut>\b(?:but|because|since|so|then|while|with|by|that|which|however|de|mert|hogy|viszont)\b|[()–—|]|\s-\s)|"
    r"(?=\b(?:except|besides|apart from|other than|instead of|without|kivéve)\b)")
_MARK = 0xE000   # a name found in the message stands as one character of the private area from here on
_IS_MARK = re.compile("[\ue000-\uefff]")


def asked(message, names):
    """What ``message`` asks for about the pack's mods (``names``: id -> title). See the rule at the top."""
    text, found = marked(message, names)
    named, kept, mentioned, fewer = set(), set(), set(), False
    for sentence, question in sentences(text):
        polite = not question or bool(_POLITE.search(sentence))
        waiting, state = [], None   # names at a sentence's start whose word comes after them; the state a list goes on in
        for part, joined in parts(sentence):
            marks = _IS_MARK.findall(part)
            ids = [mod_id for mark in marks for mod_id in found[mark]]
            wish = _wish(part, len(names)) and polite
            rest = _FEWER.sub(" ", _MOST.sub(" ", part)) if wish else part
            words = _TAKE.sub(" ", rest)
            doubt = bool(_DOUBT.search(words)) or bool(re.search(r"\bwithout \w+ing\b", rest))
            takes = list(_TAKE.finditer(rest))
            names_only = not doubt and not takes and not wish and _little(part)
            mentioned.update(ids)
            if names_only:
                if joined and state == "take":
                    named.update(_sure(marks, found))
                elif joined and state == "keep":
                    kept.update(ids)
                elif state is None:
                    waiting += marks
                continue
            if doubt:
                state = "keep"
                kept.update(ids + [mod_id for mark in waiting for mod_id in found[mark]])
            elif takes and polite:
                state = "take"
                named.update(_sure(_beside_word(rest, takes), found))
                first = _IS_MARK.search(rest)
                if joined and _little(words) and (first is None or first.start() < takes[0].start()):
                    named.update(_sure(waiting, found))
                fewer = fewer or (not marks and bool(_GROUP.search(rest)))
            else:
                state = "other"
            fewer = fewer or (wish and not doubt)
            waiting = []
    return Asked(frozenset(named - kept), frozenset(kept), frozenset(mentioned - kept), fewer)


def _wish(part, count):
    if _FEWER.search(part):
        return True
    most = _MOST.search(part)
    if most is None or _MORE.search(part):
        return False
    return not most[2].startswith("mod") or int(most[1]) < count


def _little(words):
    """Only names and little words."""
    return all(word in _LITTLE for word in re.findall(r"[\w'+]+", words))


def _sure(marks, found):
    """The mods of the names that can only mean one."""
    return [found[mark][0] for mark in marks if len(found[mark]) == 1]


def _beside_word(part, takes):
    """The names in ``part`` right beside a word for taking away. With names on both sides, the ones after it."""
    sure = []
    for take in takes:
        before, after = part[:take.start()], part[take.end():]
        if _IS_MARK.search(after):
            for mark in _IS_MARK.finditer(after):
                follows = re.match(r"\s*([\w'+]+)", after[mark.end():])
                gap = re.findall(r"[\w'+]+", after[:mark.start()])
                if (all(word in _LITTLE for word in gap) or gap[-1] in ("mod", "mods", "called")) \
                        and (follows is None or follows[1] in _LITTLE):
                    sure.append(mark[0])
        elif _little(after):
            for mark in _IS_MARK.finditer(before):
                if _little(before[mark.end():]):
                    sure.append(mark[0])
    return sure


def sentences(text):
    """(a sentence, whether it is a question)."""
    for found in re.finditer(r"(.+?)([.!?;]+(?=\s|$)|$)", text, re.S):
        if found[1].strip():
            yield found[1], "?" in found[2]


def parts(sentence):
    """(a part of the sentence, whether a list mark joins it to the one before)."""
    at, joined = 0, True
    for cut in _PARTS.finditer(sentence):
        if cut.start() > at or cut.end() > cut.start():
            yield sentence[at:cut.start()], joined
            at, joined = cut.end(), cut["list"] is not None
    yield sentence[at:], joined


def forms(title):
    """The ways a player writes a mod's name, as (words, exact capitals), the whole name first: without a part in
    brackets, without a version at its end, and a short name in brackets ("S+"; one of letters alone only in capitals)."""
    def words(text):
        return tuple(re.findall(r"[^\W_]+\+*", text))

    whole = words(title)
    plain = words(re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", title))
    bare = plain
    while len(bare) > 1 and re.fullmatch(r"[vV]?\d+", bare[-1]):
        bare = bare[:-1]
    found = [(form, False) for form in dict.fromkeys((whole, plain, bare)) if sum(map(len, form)) >= 3
             and not all(word.casefold() in _LITTLE for word in form) and not _TAKE.search(" ".join(form).casefold())]
    for short in re.findall(r"[(\[]\s*([^\s()\[\]]{2,8})\s*[)\]]", title):
        if short.isupper() and words(short):
            found.append((words(short), "+" not in short))
    return found


def marked(message, names):
    """The message in small letters with each mod's name or number as one mark, and {mark: the ids it can mean}."""
    text = _IS_MARK.sub(" ", str(message)).replace("’", "'")
    text = re.sub(r"https?://\S*?[?&]id=(\d{5,12})\S*", r"\1", text)
    known_forms = {}   # (words, exact) -> {rank: ids}: a mod's whole name goes before another one's short name
    for mod_id, title in names.items():
        for rank, (words, exact) in enumerate(forms(title)):
            key = words if exact else tuple(word.casefold() for word in words)
            known_forms.setdefault((key, exact), {}).setdefault(min(rank, 1), []).append(mod_id)
    found = {}

    def mark(ids):
        sign = chr(_MARK + len(found))
        found[sign] = tuple(ids)
        return f" {sign} "

    for mod_id in names:
        text = re.sub(rf"(?<![\w]){mod_id}(?!\w)", lambda _match, i=mod_id: mark((i,)), text)
    for (words, exact), ranks in sorted(known_forms.items(), key=lambda item: -sum(map(len, item[0][0]))):
        ids = ranks[min(ranks)]
        pattern = r"[^\w+\ue000-\uefff]{0,3}".join(re.escape(word) for word in words)
        text = re.sub(rf"(?<![\w+]){pattern}(?:'s|-?[aeoö]?t)?(?![\w+])", lambda _match, i=ids: mark(i), text,
                      flags=0 if exact else re.IGNORECASE)
    text = _POSSIBLE.sub(" ", text.lower())
    return re.sub(r"[^\S\n]+", " ", text), found
