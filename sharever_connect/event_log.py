"""Structured log: every line one JSON record, safe to share with support.

Connect's modules log with ``logging.getLogger("sharever_connect.<component>")``. Until 0.4.8 nothing
kept those lines (a windowed app has no console). ``install(folder)`` writes them to
``logs/events.jsonl`` (rotated, 1 MiB × 3):

    {"at": "2026-12-11T02:40:12.123+00:00", "level": "warning", "component": "network",
     "message": "...", "corr": "c-3f2a9b1e", "world": "w-313dd61d", "device": "d-a1b2c3d4",
     "error": "OSError", "trace": ["...", ...]}

``corr`` ties the lines of one piece of work together (a command from sharever.app, a handover): see
``correlation()``. World and device ids are shortened to 8 characters. Every message and traceback
goes through ``redact()``: no e-mail addresses, IP addresses, Steam IDs, tokens or keys, and no
Windows user name in a path. ``collect()`` builds the "Save diagnostics" zip from these files.
"""

import json
import logging
import re
import threading
import time
import traceback
import zipfile
from contextlib import contextmanager
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .windows_version import windows_version

FILE = "events.jsonl"
LIMIT = 1024 * 1024
KEEP = 3
# Every first name Connect's modules log under. "sharever" was missing until 0.5.8: what 18 of them said, a failed Mods
# action among it, was kept nowhere (tests/test_event_log.py reads every module for a name that isn't here).
LOGGERS = ("sharever_connect", "sharever_network", "sharever")

_PATTERNS = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[email]"),
    # also as the end of a longer name: ServerAdminPassword=, relayTicket=, --api-key (but not "monkey: 3")
    (re.compile(r"(?i)\b([\w-]{0,40}(?:password|passwd|secret|token|ticket|[_-]key|(?-i:Key))|key)\b"
                r"([\"']?\s*[:=]\s*[\"']?)(?!<removed>|\[hidden\])[^\s\"',;]+"),
     r"\1\2[hidden]"),
    (re.compile(r"(?i)(--[\w-]*(?:password|passwd|secret|token|ticket|key)\s+)(?!-)[^\s\"',;]+"), r"\1[hidden]"),
    (re.compile(r"(?i)\bbearer\s+[^\s\"',;]+"), "Bearer [hidden]"),
    (re.compile(r"(?i)\b([0-9a-f]{8})-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b"), r"\1…"),
    (re.compile(r"\bshv[a-z]?_[A-Za-z0-9_-]{16,}"), "[token]"),
    (re.compile(r"\bsb_(?:publishable|secret)_[A-Za-z0-9_-]{8,}"), "[key]"),     # the sign-in service's keys
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), "[token]"),
    (re.compile(r"\b7656119\d{10}\b"), "[steam id]"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b"), "[ip]"),
    (re.compile(r"(?i)(?<![\w:])(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}(?![\w:])"), "[ip]"),
    (re.compile(r"(?i)(?<![\w:])(?:[0-9a-f]{1,4}:){1,7}:(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)?(?![\w:])"), "[ip]"),
    (re.compile(r"(?<![A-Za-z0-9+/])[A-Za-z0-9+/]{43}=(?![A-Za-z0-9+/=])"), "[key]"),   # WireGuard keys
    (re.compile(r"(?i)\b[0-9a-f]{40,}\b"), "[hex]"),                              # hashes, secrets
    (re.compile(r"(?i)([a-z]:[\\/]+(?:users|documents and settings)[\\/]+)[^\\/\"'\s]+"), r"\1[user]"),
    (re.compile(r"(?i)(/(?:home|users)/)[^/\"'\s]+"), r"\1[user]"),
)


def redact(text):
    """``text`` without personal data or secrets (see the module notes)."""
    text = str(text)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def short(value, prefix):
    value = re.sub(r"[^0-9a-fA-F]", "", str(value or ""))[:8].lower()
    return f"{prefix}-{value}" if value else None


_context = threading.local()


@contextmanager
def correlation(corr, *, world=None, device=None):
    """Lines logged on this thread inside the block carry ``corr`` (and the world/device, shortened)."""
    saved = getattr(_context, "value", None)
    _context.value = {"corr": short(corr, "c"), "world": short(world, "w"), "device": short(device, "d")}
    try:
        yield
    finally:
        _context.value = saved


def current():
    return dict(getattr(_context, "value", None) or {})


class JsonLines(logging.Handler):
    def __init__(self, path):
        super().__init__(logging.INFO)
        self.sink = RotatingFileHandler(path, maxBytes=LIMIT, backupCount=KEEP - 1, encoding="utf-8", delay=True)
        self.sink.setFormatter(logging.Formatter("%(message)s"))

    def record_for(self, record):
        component = record.name.split(".", 1)[1] if "." in record.name else record.name
        data = {
            "at": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "component": component,
            "message": redact(record.getMessage())[:2000],
        }
        data.update({key: value for key, value in current().items() if value})
        if record.exc_info and record.exc_info[0] is not None:
            data["error"] = record.exc_info[0].__name__
            lines = traceback.format_exception(*record.exc_info)
            data["trace"] = [redact(line.rstrip())[:400] for line in "".join(lines).splitlines()][-30:]
        return data

    def emit(self, record):
        try:
            line = json.dumps(self.record_for(record), ensure_ascii=False)
            self.sink.emit(logging.LogRecord(record.name, record.levelno, "", 0, line, (), None))
        except Exception:   # a log line must never break Connect
            self.handleError(record)

    def close(self):
        self.sink.close()
        super().close()


_installed = None


def install(folder):
    """Keep Connect's own log lines in ``folder/events.jsonl``. Returns the handler (once per process)."""
    global _installed
    if _installed is not None:
        return _installed
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    handler = JsonLines(folder / FILE)
    for name in LOGGERS:
        logger = logging.getLogger(name)
        logger.addHandler(handler)
        if logger.level == logging.NOTSET or logger.level > logging.INFO:
            logger.setLevel(logging.INFO)
    _installed = handler
    return handler


def uninstall():
    global _installed
    if _installed is None:
        return
    for name in LOGGERS:
        logging.getLogger(name).removeHandler(_installed)
    _installed.close()
    _installed = None


def recent(folder, limit=200, minimum="warning"):
    """The newest ``limit`` records at ``minimum`` level or above, newest first (for Diagnostics)."""
    order = {"debug": 0, "info": 1, "warning": 2, "error": 3, "critical": 4}
    floor = order.get(minimum, 0)
    records = []
    for path in sorted(Path(folder).glob(FILE + "*"), key=_age):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict) and order.get(data.get("level"), 0) >= floor:
                records.append(data)
    return list(reversed(records))[:limit]


def _age(path):
    suffix = path.name[len(FILE):].lstrip(".")
    return -int(suffix) if suffix.isdigit() else 0


TAIL = 2 * 1024 * 1024


def _tail(path, reach=None):
    with open(path, "rb") as source:
        source.seek(0, 2)
        size = source.tell()
        source.seek(max(0, size - (reach or TAIL)))
        data = source.read()
    return data.decode("utf-8", errors="replace")


def _cleaned(lines):
    """Every line redacted, with a breath after each hundred: thousands in one go keep Python from the window beside
    them, and whatever moves there stutters (25 Dec, a full log)."""
    for number, line in enumerate(lines, 1):
        yield redact(line)
        if number % 100 == 0:
            time.sleep(0.001)


FRAME = re.compile(r'^\s*File "(?:.*[\\/])?([^\\/"]+)", line (\d+)')


def recent_problems(folder, limit=30):
    """The newest warnings and errors in ``folder`` for Report a problem, oldest first: time, words, the kind of error
    and where in Connect it came from; one that came again and again is there once, with how often. Already redacted
    when written; no file or folder name goes along."""
    lines = []
    for name in (FILE + ".1", FILE):
        try:
            lines += _tail(Path(folder) / name, 128 * 1024).splitlines()
        except OSError:
            continue
    found, times = {}, {}      # {the words without the time: the newest one's time}, {the words: how often}
    for line in reversed(lines):
        try:
            data = json.loads(line)
            if data.get("level") not in ("warning", "error", "critical"):
                continue
            at, words = data["at"][5:16].replace("T", " "), f"{data['component']}: {data['message']}"
        except (ValueError, KeyError, TypeError, AttributeError):   # the first one is cut off
            continue
        trace = data.get("trace")
        if isinstance(trace, list) and trace:
            frames = [match for match in map(FRAME.match, map(str, trace)) if match]
            kind, _, said = str(trace[-1]).partition(": ")
            words += f" ({kind}"
            if kind.startswith("sharever_connect.") and kind.endswith("PrepareError"):   # Connect's own sentence: the cause
                words += f": {said.strip()[:200]}"
            number = re.search(r"\[(?:Errno|WinError) \d+\]", str(trace[-1]))
            words += (" " + number[0] if number else "") + (f" at {frames[-1][1]}:{frames[-1][2]}" if frames else "") + ")"
        words = re.sub(r"(?i)\b[a-z]:[\\/][^\"\n]*", "[path]", redact(words))[:380]
        if words not in found and len(found) == limit:
            break
        found.setdefault(words, at)
        times[words] = times.get(words, 0) + 1
    return [f"{at} {words}" + (f" ({times[words]} times)" if times[words] > 1 else "")
            for words, at in reversed(found.items())]


def collect(target, sources, report=""):
    """Write the "Save diagnostics" zip to ``target``: ``report`` (the Diagnostics checks) and the newest
    2 MiB of each source file, every line redacted. ``sources``: {name in the zip: path}. Missing files are
    listed, never an error. Returns the names written."""
    written = []
    missing = []
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        header = [f"Sharever Connect diagnostics · {datetime.now(timezone.utc).isoformat(timespec='seconds')}",
                  "Windows {0} · {2}".format(*windows_version()),
                  "Personal data and secrets are removed from every file in this zip.", ""]
        for name, path in sources.items():
            try:
                text = _tail(path)
            except OSError:
                missing.append(name)
                continue
            archive.writestr(name, "\n".join(_cleaned(text.splitlines())) + "\n")
            written.append(name)
        if missing:
            header += ["Not found on this PC: " + ", ".join(sorted(missing)), ""]
        archive.writestr("report.txt", "\n".join(header) + redact(report) + "\n")
    return ["report.txt"] + written
