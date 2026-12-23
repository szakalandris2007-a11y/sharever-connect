"""What the Support page shows: support received, how much of Sharever's monthly costs it covers, the costs
themselves and the supporters who want to be named.

All support goes to keeping Sharever running (the owner, 19 Dec). One file holds it
all (assets/support.json), in the shape the server will send it later, so real figures can come from
sharever.app without a redesign. Nothing here is ever made up: a missing figure is None and the page says it
is coming. Shape (schema 1):

    {"schema": 1, "currency": "EUR" | null,
     "totals": {"received": number | null, "this_month": number | null, "as_of": "YYYY-MM-DD" | null},
     "costs": [{"name": str, "what": str, "monthly": number | null}],
     "supporters": [{"name": str}]}
"""

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

BUNDLED = Path(__file__).resolve().parent / "assets" / "support.json"
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Cost:
    name: str
    what: str = ""
    monthly: float | None = None


@dataclass(frozen=True)
class SupportData:
    currency: str | None = None
    received: float | None = None
    this_month: float | None = None
    as_of: str | None = None
    costs: tuple = ()
    supporters: tuple = field(default_factory=tuple)

    @property
    def reported(self):
        """True once there is a real figure for what came in."""
        return self.received is not None and self.received > 0

    @property
    def costs_total(self):
        """The monthly total, or None while any cost's amount is still to come."""
        if not self.costs or any(cost.monthly is None for cost in self.costs):
            return None
        return sum(cost.monthly for cost in self.costs)

    @property
    def covered(self):
        """The share of this month's costs that this month's support covers (0..1), or None while either is
        unknown."""
        total = self.costs_total
        if self.this_month is None or not total:
            return None
        return min(1.0, self.this_month / total)

    def money(self, amount):
        if amount is None:
            return None
        text = f"{amount:,.2f}".rstrip("0").rstrip(".") if amount % 1 else f"{amount:,.0f}"
        return f"{text} {self.currency}" if self.currency else text


def _number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def parse(raw):
    """A SupportData from the file's (or later the server's) JSON; anything malformed is left out, not guessed."""
    if not isinstance(raw, dict):
        return SupportData()
    totals = raw.get("totals") if isinstance(raw.get("totals"), dict) else {}
    items = lambda key: [item for item in raw.get(key) or () if isinstance(item, dict)]
    return SupportData(
        currency=_text(raw.get("currency")) or None,
        received=_number(totals.get("received")),
        this_month=_number(totals.get("this_month")),
        as_of=_text(totals.get("as_of")) or None,
        costs=tuple(Cost(_text(c.get("name")), _text(c.get("what")), _number(c.get("monthly")))
                    for c in items("costs") if _text(c.get("name"))),
        supporters=tuple(_text(s.get("name")) for s in items("supporters") if _text(s.get("name"))),
    )


def load(path=BUNDLED):
    try:
        return parse(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        log.warning("Couldn't read the support figures: %s", type(error).__name__)
        return SupportData()
