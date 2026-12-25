"""One matching rule for every search over what this PC already holds: settings, worlds, friends, lists, places.

What is typed is split at its spaces: the words may stand in any order and apart, and all of them must be there.
Case, accents ("\u00e1" finds "a" and the other way round) and the kind of apostrophe never count. A name written
without its spaces is found too ("theisland" finds "The Island", "dino count" finds DinoCountMultiplier).

``rank`` says how well one thing matches (0 best, None not at all): its name first, then its other names (ARK's
own name, a username, a map), then its longer text. ``search`` gives the matches, best first; equals keep the
order they came in. Plain Python, no Qt.
"""

import re
import unicodedata
from functools import lru_cache

# Letters that have no accent to take off, but a plain letter people type for them
PLAIN = str.maketrans({"\u00f8": "o", "\u0142": "l", "\u0111": "d", "\u0131": "i", "\u00e6": "ae", "\u0153": "oe",
                       "\u2019": "'", "\u2018": "'", "\u00b4": "'", "`": "'"})
EXACT, STARTS, WORD, INSIDE, SPREAD, OTHER, OTHER_SPREAD, ANYWHERE = range(8)


@lru_cache(maxsize=16384)
def fold(text):
    """``text`` as it is compared: small letters, no accents, one kind of apostrophe, single spaces."""
    text = unicodedata.normalize("NFKD", str(text or "").casefold().translate(PLAIN))
    kept = "".join(letter for letter in text if not unicodedata.combining(letter)
                   and unicodedata.category(letter) != "Cf")
    return " ".join(kept.casefold().translate(PLAIN).split())


@lru_cache(maxsize=16384)
def squeeze(text):
    """``text`` folded, letters and digits only: "Auto Engrams!" and "auto-engrams" are the same."""
    return re.sub(r"[\W_]+", "", fold(text))


@lru_cache(maxsize=16384)
def _from_words(text):
    """``text`` squeezed, from the start of each of its words on: "the island" gives theisland and island."""
    pieces = [piece for piece in re.split(r"[\W_]+", fold(text)) if piece]
    return tuple("".join(pieces[index:]) for index in range(len(pieces)))


def words_of(typed):
    """The words of a search. Signs alone ("-") don't count, unless nothing else was typed."""
    words = fold(typed).split()
    return [word for word in words if squeeze(word)] or words


def _in_name(word, name):
    """``word`` in ``name``, or written there with a space or a sign in it (from the start of a word only)."""
    if word in fold(name):
        return True
    tight = squeeze(word)
    return len(tight) > 1 and any(run.startswith(tight) for run in _from_words(name))


def _in_other(word, other):
    if other.isdigit():   # a number (a Workshop id): from its start and at least four digits, or "3" finds them all
        return len(word) >= 4 and other.startswith(word)
    tight = squeeze(word)
    return word in fold(other) or len(tight) > 1 and tight in squeeze(other)


def rank(typed, name, others=(), text=""):
    """How well a thing called ``name`` answers ``typed`` (0 best), or None when it doesn't, or nothing is typed."""
    words = words_of(typed)
    if not words:
        return None
    phrase, plain = " ".join(words), fold(name)
    if plain and (plain == phrase or squeeze(phrase) and squeeze(name) == squeeze(phrase)):
        return EXACT
    if plain.startswith(phrase):
        return STARTS
    if re.search(r"(?<!\w)" + re.escape(phrase), plain):
        return WORD
    if _in_name(phrase, name):
        return INSIDE
    if all(_in_name(word, name) for word in words):
        return SPREAD
    others = [other for other in others if other]
    if any(_in_other(phrase, other) for other in others):
        return OTHER
    if any(all(_in_other(word, other) for word in words) for other in others):
        return OTHER_SPREAD
    long = fold(text)
    if all(_in_name(word, name) or word in long or any(_in_other(word, other) for other in others)
           for word in words):
        return ANYWHERE
    return None


def matches(typed, name, others=(), text=""):
    """For a filter: True when ``typed`` finds it, or when nothing is typed."""
    return not words_of(typed) or rank(typed, name, others, text) is not None


def search(items, typed, names):
    """The ``items`` that ``typed`` finds, best first. ``names(item)`` gives (name, other names, longer text)."""
    ranked = [(rank(typed, *names(item)), item) for item in items]
    return [item for _place, item in sorted((pair for pair in ranked if pair[0] is not None),
                                            key=lambda pair: pair[0])]
