"""Every error Connect shows, by its code (Help plan, error registry v1).

The words live in assets/error-codes-v1.tsv; scripts/gen_error_registry.py turns that into error_codes_data.py,
and this module is the one way to read them. An error has a code ("SV-AUTH-001"), a weight (a line under a field,
a banner, or a dialog), a Help topic, a title, a body and the step offered (its button).

Two rules from the plan:

- The code is shown only when Sharever refused something or the failure came from outside Connect. A check
  Connect does itself before sending shows its words without a code (the log keeps the code).
- An unexpected error carries its operation id: the first 8 lowercase hex characters of the correlation id are
  shown, Copy gives the whole id.

Round-2 rows (things the server can't do yet) stay hidden until ``ROUND_TWO`` is on, so a screen can't offer
them by mistake."""

from __future__ import annotations

import logging
import re
import string
from dataclasses import dataclass

from .error_codes_data import CODES, LEGACY

log = logging.getLogger(__name__)

ROUND_TWO = False          # the server's round-2 changes are live: their rows may show
BUG = "SV-APP-999"         # anything that reaches the player without its own code
NBH = "‑"                  # a non-breaking hyphen: a code never wraps at its dashes
HEX = re.compile(r"[0-9a-f]")


class UnknownCode(KeyError):
    pass


class RoundTwo(LookupError):
    """A round-2 row asked for while ROUND_TWO is off."""


class MissingValue(KeyError):
    """A placeholder ({world}, {pc}, ...) that the caller didn't fill."""


@dataclass(frozen=True)
class Entry:
    code: str
    area: str
    weight: str          # "line", "banner" or "dialog"
    round: str           # "1", "1 only" or "2"
    topic: str           # the Help topic: Help opens its article
    when: str            # for the log and the planning side, never shown
    title: str
    body: str
    button: str          # the step offered, "" for none
    placeholders: tuple
    status: str

    @property
    def round_two(self):
        return self.round.strip() == "2"


def _entry(code):
    try:
        return Entry(code, *CODES[code])
    except KeyError:
        raise UnknownCode(code) from None


def entry(code, *, round_two=None):
    """The registry row for ``code``. A round-2 row raises RoundTwo unless ROUND_TWO (or ``round_two``) is on."""
    row = _entry(code)
    if row.round_two and not (ROUND_TWO if round_two is None else round_two):
        raise RoundTwo(code)
    return row


def exists(code):
    return code in CODES


def fields(text):
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def fill(text, values):
    """``text`` with its {placeholders} filled from ``values``; a missing one raises MissingValue."""
    needed = fields(text)
    missing = needed - set(values)
    if missing:
        raise MissingValue(", ".join(sorted(missing)))
    return text.format(**{name: values[name] for name in needed})


@dataclass(frozen=True)
class Shown:
    """One error, filled in, as a screen shows it."""
    code: str            # "" when Connect's own check found it: the words show, the code only goes to the log
    title: str
    body: str
    button: str
    weight: str
    topic: str

    @property
    def text(self):
        return " ".join(part for part in (self.title, self.body) if part)

    def line(self):
        """The words, with the code at the end (kept on one line) when it is shown."""
        if not self.code:
            return self.text
        return f"{self.text} ({self.code.replace('-', NBH)})"


def show(code, /, *, own_check=False, round_two=None, **values):
    """``code`` filled in. ``own_check``: Connect found it before asking Sharever, so no code is shown."""
    row = entry(code, round_two=round_two)
    if own_check:
        log.info("error %s (own check)", code)
    return Shown("" if own_check else code, fill(row.title, values), fill(row.body, values),
                 fill(row.button, values), row.weight, row.topic)


def short_op(correlation_id):
    """The operation id shown with an unexpected error: its first 8 lowercase hex characters."""
    return "".join(HEX.findall(str(correlation_id).lower()))[:8]


def bug(where, correlation_id, *, version="", date=""):
    """SV-APP-999: something reached the player without its own code. It is logged as a bug, with the id."""
    log.error("BUG %s in %s op=%s", BUG, where, correlation_id)
    return show(BUG, op=short_op(correlation_id), version=version, date=date)


def legacy(old):
    """An old short code (0.4.x, "C10") -> its new code, or "log only" / "false hit", or None."""
    value = LEGACY.get(old)
    return value[0] if value else None


def topic(code):
    return _entry(code).topic
