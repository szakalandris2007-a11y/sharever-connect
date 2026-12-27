"""In-app problem reports (build13 plan, step 6), behind a hidden switch: SHAREVER_REPORTS=1.

A report is what happened, optionally what you expected, up to five pictures and, if you leave it on, Connect's
diagnostics. Everything written or attached goes through ``redact`` first: passwords, keys and tokens, email
addresses, IP addresses, Steam IDs, paths and this PC's own names never leave the PC. The pictures are the
player's own choice (a file, a paste, or a picture of Connect's own window) and are sent as they are.

Sending goes to a ``client`` (``send(payload) -> report id``, ``mine()``, ``everyone()``, ``role()``). Until
sharever.app takes reports, there is no client: the report stays on this PC, listed under My reports as not
sent. Nothing here logs what a report says."""

import base64
import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import assistant, event_log

SWITCH = "SHAREVER_REPORTS"
MAX_IMAGES = 5
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_TEXT = 4000
MAX_EXPECTED = 1000
MAX_DIAGNOSTICS = 20_000
KEEP = 50   # reports listed under My reports
NOT_KEPT = "Connect couldn’t save the report on this PC. Free some disk space and try again."
# Why it couldn't be sent. The form stays open with everything in it: 0.5.7 closed it and said "saved on this PC", and
# only the first line was (26 Dec).
NOT_SENT = {
    "network": "Couldn’t send it. Check your internet connection, then press Send again.",
    "unauthorized": "Couldn’t send it: this PC is signed out of Sharever. Sign in, then send it again.",
    "rate_limited": "That’s a lot of reports in one hour. Try again a little later.",
}
NOT_NOW = "Couldn’t send it: Sharever didn’t take it just now. Press Send again in a minute."
STATUSES = {"saved": "Saved on this PC, not sent", "sent": "Sent", "seen": "Seen", "fixed": "Fixed"}
_STATUS_OK = set(STATUSES)
_ID = re.compile(r"[A-Za-z0-9_-]{6,64}")
PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"


def enabled(environ=None):
    """The hidden switch: reports show only when SHAREVER_REPORTS is 1 (or on/yes/true)."""
    value = (environ if environ is not None else os.environ).get(SWITCH, "")
    return value.strip().lower() in ("1", "on", "yes", "true")


def redact(text, names=None):
    """``text`` with no passwords, keys, tokens, emails, IP addresses, Steam IDs, paths or PC names.

    Both of Connect's scrubbers run: the assistant's (secrets in key=value pairs, emails, paths, names) and the
    event log's (sign-in keys, hashes, IPv6). ``names`` replaces this PC's own names (tests)."""
    if not isinstance(text, str) or not text:
        return ""
    return event_log.redact(assistant.scrub(text, names))


def image_ok(data):
    return (isinstance(data, (bytes, bytearray)) and 0 < len(data) <= MAX_IMAGE_BYTES
            and (bytes(data[:8]) == PNG or bytes(data[:3]) == JPEG))


@dataclass
class Draft:
    text: str = ""
    expected: str = ""
    images: list = field(default_factory=list)   # PNG or JPEG bytes, at most MAX_IMAGES
    diagnostics: str | None = None               # None: not attached

    def add_image(self, data):
        """True when it was added: a PNG or JPEG under 4 MB, and fewer than five already."""
        if len(self.images) >= MAX_IMAGES or not image_ok(data):
            return False
        self.images.append(bytes(data))
        return True

    def problem(self):
        """Why it can't be sent yet, in words, or None."""
        text = self.text.strip()
        if not text:
            return "Write what happened first."
        if len(text) > MAX_TEXT:
            return f"Keep it under {MAX_TEXT} characters."
        if len(self.expected) > MAX_EXPECTED:
            return f"Keep what you expected under {MAX_EXPECTED} characters."
        return None


def payload(draft, version="", names=None):
    """What is sent: every word redacted, pictures as base64, diagnostics redacted and cut to size."""
    body = {"text": redact(draft.text.strip()[:MAX_TEXT], names),
            "expected": redact(draft.expected.strip()[:MAX_EXPECTED], names),
            "images": [base64.b64encode(data).decode("ascii") for data in draft.images[:MAX_IMAGES]
                       if image_ok(data)],
            "appVersion": str(version)[:32]}
    if draft.diagnostics is not None:
        body["diagnostics"] = redact(draft.diagnostics, names)[:MAX_DIAGNOSTICS]
    return body


@dataclass(frozen=True)
class Entry:
    """One report under My reports (or, for an admin, under Reports)."""
    report_id: str
    created: float
    title: str
    status: str = "saved"
    pictures: int = 0
    diagnostics: bool = False
    replies: tuple = ()     # ((time, text), ...): the owner's answers, oldest first

    @property
    def status_text(self):
        return STATUSES.get(self.status, "Sent")


def title_of(text, names=None):
    line = " ".join(redact(text, names).split())
    return line if len(line) <= 70 else line[:69].rstrip() + "…"


def entry_ok(raw):
    return (type(raw) is dict and type(raw.get("report_id")) is str and _ID.fullmatch(raw["report_id"])
            and type(raw.get("created")) in (int, float) and type(raw.get("title")) is str
            and len(raw["title"]) <= 80 and raw.get("status") in _STATUS_OK
            and type(raw.get("pictures")) is int and 0 <= raw["pictures"] <= MAX_IMAGES
            and type(raw.get("diagnostics")) is bool and replies_ok(raw.get("replies", ())))


def replies_ok(value):
    return type(value) in (list, tuple) and len(value) <= 50 and all(
        type(item) in (list, tuple) and len(item) == 2 and type(item[0]) in (int, float) and type(item[1]) is str
        and len(item[1]) <= 2000 for item in value)


def entry_from(raw):
    fields = dict(raw)
    fields["replies"] = tuple(tuple(item) for item in fields.get("replies", ()))
    return Entry(**fields)


class ReportStore:
    """My reports on this PC: a short list (id, time, a redacted title, status), never the pictures."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = raw.get("reports") if type(raw) is dict else None
        if type(items) is not list:
            return []
        return [entry_from(item) for item in items if entry_ok(item)][-KEEP:]

    def seen_replies(self):
        """{report id: how many of its replies were on screen}: a reply past that wears a dot."""
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        seen = raw.get("seen") if type(raw) is dict else None
        return {k: v for k, v in seen.items() if type(k) is str and type(v) is int} if type(seen) is dict else {}

    def mark_replies_seen(self, counts):
        seen = self.seen_replies()
        seen.update({k: v for k, v in counts.items() if v})
        self.save(self.load(), seen)

    def save(self, entries, seen=None):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        try:
            kept = entries[-KEEP:]
            seen = self.seen_replies() if seen is None else seen
            ids = {e.report_id for e in kept}
            temporary.write_text(json.dumps({"version": 1, "reports": [asdict(e) for e in kept],
                                             "seen": {k: v for k, v in seen.items() if k in ids}}),
                                 encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError:   # disk full or the folder locked: the old list stays whole, no half-written file left
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def add(self, entry):
        entries = self.load() + [entry]
        self.save(entries)
        return entries


class Reports:
    """Send a draft and list reports. ``client`` is None until sharever.app takes reports."""

    def __init__(self, store, client=None, version="", now=time.time, names=None):
        self.store = store
        self.client = client
        self.version = version
        self.now = now
        self.names = names

    @property
    def can_send(self):
        return self.client is not None

    def send(self, draft):
        """Returns (entry, error words or None), entry None when it couldn't be sent. Without a client the report is
        kept here, not sent."""
        problem = draft.problem()
        if problem:
            return None, problem
        body = payload(draft, self.version, self.names)
        status, report_id, error = "saved", "local-" + uuid.uuid4().hex[:12], None
        if self.client is not None:
            try:
                sent, why = self.client.send(body), ""
            except Exception as failure:   # the words only: no report text in the log
                sent, why = None, str(failure)
            if not isinstance(sent, str) or not _ID.fullmatch(sent):
                return None, NOT_SENT.get(why, NOT_NOW)
            status, report_id = "sent", sent
        left_out = body.get("left_out", 0) if status == "sent" else 0
        if left_out:
            error = "Sent, but without the picture." if left_out == 1 == len(body["images"]) else (
                "Sent, but not every picture went along.")
        entry = Entry(report_id, float(self.now()), title_of(draft.text, self.names) or "Report", status,
                      len(body["images"]) - left_out, "diagnostics" in body)
        try:
            self.store.add(entry)
        except OSError:   # disk full: say so in the dialog instead of an error escaping from Send
            if status == "sent":
                return entry, "Sent. Connect couldn’t keep it in your list on this PC: the disk may be full."
            return None, NOT_KEPT
        return entry, error

    def mine(self):
        """My reports, newest first: the server's word on status where it has one."""
        entries = {entry.report_id: entry for entry in self.store.load()}
        if self.client is not None:
            try:
                for raw in self.client.mine() or ():
                    if entry_ok(raw):
                        entries[raw["report_id"]] = entry_from(raw)
            except Exception:
                pass
        return sorted(entries.values(), key=lambda e: e.created, reverse=True)

    def is_admin(self):
        if self.client is None:
            return False
        try:
            return self.client.role() == "admin"
        except Exception:
            return False

    def everyone(self):
        """Every player's reports, for the admin page only; empty for anyone else."""
        if not self.is_admin():
            return []
        try:
            return sorted((entry_from(raw) for raw in self.client.everyone() or () if entry_ok(raw)),
                          key=lambda e: e.created, reverse=True)
        except Exception:
            return []
