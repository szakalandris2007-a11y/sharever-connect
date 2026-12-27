"""Sharever Help on sharever.app for the Help page: search, the Help assistant and its feedback.

The page talks only to a HelpBackend (search, ask, feedback, cancel; state, result and error).
EngineHelpBackend runs everything as HostingJobs jobs (``search``, ``ask``, ``help_feedback``),
which call sharever.app through assistant.AssistantClient on a thread of their own.

The redaction and context rules (``build_context``, ``log_tail``, ``scrub``, ``request_body`` and the
allowlists) live in sharever_connect.assistant and are only re-exported here: one copy. Everything that
comes back is plain text, and links are kept only when they point to https://sharever.app.
Nothing here logs a token, a question or an answer.
"""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

from PySide6.QtCore import QObject, Signal

from .. import SITE_ORIGIN
from ..background import NewestRead
from ..assistant import (  # noqa: F401  (re-exported for the Help page)
    AssistantClient, CODE, FIREWALL, HOSTING_STATES, LOG_MAX, MOD_LIMIT, PAGES, PATHS, QUERY_MAX, QUESTION_MAX, SEARCH_LIMIT,
    SETTINGS_LIMIT, allowed_link, build_context, clean_settings, log_tail, pc_report, request_body, scrub, valid_conversation)

BROWSE_URL = f"{SITE_ORIGIN}/help"
QUERY_MIN = 2
ANSWER_MAX = 1200
SNIPPET_MAX = 240

# Words the page shows. Friendly, short, plain.
OFFLINE = "Can’t reach Sharever right now. Check your internet and try again."
COMING_SOON = "Sharever Help is coming soon."
RELINK = "Sign in again to ask Sharever Help."
FALLBACKS = {
    "daily_limit": "You’ve used today’s questions. They reset {when}. The articles still work.",
    "monthly_limit": "Sharever Help is used up for this month. The articles still work, or ask on Discord: "
                     "uborka.a.",
    "unauthorized": RELINK,
    "invalid_request": "Couldn’t send that. Try a shorter question or untick world info.",
    "too_large": "Couldn’t send that. Try a shorter question or untick world info.",
    "ai_unavailable": "Sharever Help isn’t available right now. The articles still work.",
    "rate_limited": "Lots of questions right now. Try again in a moment.",
    "not_found": COMING_SOON,
    "offline": OFFLINE,
    "failed": "Something went wrong on Sharever’s side. Try again in a few minutes.",
}
STATUS_ERRORS = {429: "daily_limit", 503: "monthly_limit", 401: "unauthorized", 400: "invalid_request",
                 413: "too_large", 502: "ai_unavailable", 404: "not_found"}


# Plain text ----------------------------------------------------------------------------------
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f​-‏‪-‮⁦-⁩]")


def plain(value, limit):
    """A trimmed plain-text string, or "" when ``value`` isn't one."""
    if not isinstance(value, str):
        return ""
    return _CONTROL.sub("", value).strip()[:limit]


READY_ANSWER = "Ready answer · no AI"
AI_ANSWER = "AI answer · can be wrong"
_NUMBERED = re.compile(r"^(\d{1,2})[.)]\s+(.*)$")
_RUN_ON = re.compile(r"\s+(?=\d{1,2}[.)]\s)")


def split_run_on(line):
    """ "1. a 2. b 3. c" on one line (build18: answers came that way) as its numbered parts; any other line
    alone. Only a run that counts up from its first number splits, so "version 2. Then" stays whole."""
    first = _NUMBERED.match(line)
    if not first:
        return [line]
    parts = _RUN_ON.split(line)
    numbers = [_NUMBERED.match(part) for part in parts]
    if len(parts) < 2 or not all(numbers):
        return [line]
    start = int(numbers[0].group(1))
    if [int(n.group(1)) for n in numbers] != list(range(start, start + len(parts))):
        return [line]
    return parts


def text_blocks(answer):
    """The answer as ("p" | "li" | "ol", text) blocks: blank lines split paragraphs, "- " starts a bullet and
    "1. " a numbered step (the page numbers a run of them itself)."""
    blocks, paragraph = [], []

    def close():
        if paragraph:
            blocks.append(("p", " ".join(paragraph)))
            paragraph.clear()

    for raw in answer.splitlines():
        for line in split_run_on(raw.strip()):
            numbered = _NUMBERED.match(line)
            if not line:
                close()
            elif line.startswith(("- ", "• ", "* ")):
                close()
                blocks.append(("li", line[2:].strip()))
            elif numbered:
                close()
                blocks.append(("ol", numbered.group(2).strip()))
            else:
                paragraph.append(line)
    close()
    return blocks


# Results -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class SearchResult:
    id: str
    title: str
    snippet: str
    url: str


@dataclass(frozen=True)
class Answer:
    question: str
    text: str
    source: str                   # "faq" | "ai"
    links: tuple = ()             # ((title, url), ...)
    conversation_id: str | None = None
    daily_left: int | None = None
    monthly_left_percent: float | None = None

    @property
    def source_line(self):
        """The chip on top of the answer (build18, the owner: say plainly whether AI wrote it, like the website)."""
        return READY_ANSWER if self.source == "faq" else AI_ANSWER

    @property
    def quota_line(self):
        if not isinstance(self.daily_left, int):
            return ""
        return f"{self.daily_left} {'question' if self.daily_left == 1 else 'questions'} left today"

    @property
    def budget_low(self):
        return isinstance(self.monthly_left_percent, (int, float)) and self.monthly_left_percent < 10


@dataclass(frozen=True)
class HelpError:
    kind: str                     # a FALLBACKS key, or "unavailable" (the job couldn't run here)
    message: str

    @property
    def relink(self):
        return self.kind == "unauthorized"

    @property
    def dark(self):
        """The assistant isn't live (or can't run) yet: show "coming soon" and keep the help pages."""
        return self.kind in ("not_found", "unavailable")


def parse_search(status, doc):
    """[SearchResult] from a 200 reply, or None for anything else (the page then offers the help site)."""
    if status != 200 or not isinstance(doc, dict) or not isinstance(doc.get("results"), list):
        return None
    results = []
    for item in doc["results"][:SEARCH_LIMIT]:
        if not isinstance(item, dict):
            continue
        title, url = plain(item.get("title"), 120), item.get("url")
        if not title or not allowed_link(url):
            continue
        results.append(SearchResult(plain(item.get("id"), 64), title, plain(item.get("snippet"), SNIPPET_MAX), url))
    return results


def parse_answer(question, doc):
    """Answer from a 200 reply, or None when it's not the agreed shape."""
    if not isinstance(doc, dict):
        return None
    text = plain(doc.get("answer"), ANSWER_MAX)
    if not text:
        return None
    links = []
    for item in doc.get("links") if isinstance(doc.get("links"), list) else ():
        if isinstance(item, dict) and allowed_link(item.get("url")):
            links.append((plain(item.get("title"), 80) or "Open link", item["url"]))
    quota = doc.get("quota") if isinstance(doc.get("quota"), dict) else {}
    daily = quota.get("dailyLeft")
    monthly = quota.get("monthlyLeftPercent")
    return Answer(question, text, "faq" if doc.get("source") == "faq" else "ai", tuple(links[:3]),
                  valid_conversation(doc.get("conversationId")),
                  daily if type(daily) is int and daily >= 0 else None,
                  monthly if type(monthly) in (int, float) and 0 <= monthly <= 100 else None)


def until_text(resets_at, now=None):
    """"in 3 h", "in 20 min", "tomorrow": when a limit resets, from an ISO time. "tomorrow" when unknown."""
    try:
        when = datetime.fromisoformat(str(resets_at).replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
    except ValueError:
        return "tomorrow"
    seconds = (when - (now or datetime.now(timezone.utc))).total_seconds()
    if seconds <= 60:
        return "in a minute"
    if seconds < 3600:
        return f"in {round(seconds / 60)} min"
    if seconds < 20 * 3600:
        return f"in {round(seconds / 3600)} h"
    return "tomorrow"


def parse_error(status, doc, now=None):
    """HelpError for a failed ask. ``status`` 0 means the request never got an answer."""
    if status == 0:
        return HelpError("offline", OFFLINE)
    doc = doc if isinstance(doc, dict) else {}
    code = doc.get("error") if isinstance(doc.get("error"), str) else ""
    kind = code if code in FALLBACKS else STATUS_ERRORS.get(status, "failed")
    if status == 404:
        kind = "not_found"  # an endpoint that isn't there yet always means "coming soon"
    if kind == "not_found":
        return HelpError(kind, COMING_SOON)
    message = plain(doc.get("message"), 300)
    if not message:
        message = FALLBACKS[kind].format(when=until_text(doc.get("resetsAt"), now))
    return HelpError(kind, message)


# Backends ------------------------------------------------------------------------------------
class HelpBackend(QObject):
    """What the Help page talks to. One search and one ask at a time; ``changed`` after each step.

    search_state / ask_state: "idle" | "busy" | "done" | "failed".
    results: [SearchResult] or None when search is unavailable. answer: Answer. error: HelpError.
    """

    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.search_state = self.ask_state = "idle"
        self.results = None
        self.query = ""
        self.answer = None
        self.error = None
        self.question = ""

    # Subclasses start the request and call the matching _searched / _answered later.
    def search(self, query):
        raise NotImplementedError

    def ask(self, question, context=None, conversation_id=None):
        raise NotImplementedError

    def feedback(self, conversation_id, helpful):
        pass

    def cancel(self):
        pass

    @property
    def can_ask(self):
        return True

    def _searched(self, query, status, doc):
        if query != self.query:
            return  # an older search finished after a newer one started
        self.results = parse_search(status, doc)
        self.search_state = "done" if self.results is not None else "failed"
        self.changed.emit()

    def _answered(self, question, status, doc):
        answer = parse_answer(question, doc) if status == 200 else None
        # Which kind of answer came, never what was asked or said (build18: there was no way to tell from the
        # log whether Sharever Help's AI answered at all).
        kind = "none" if answer is None else ("ready answer" if answer.source == "faq" else "ai")
        logging.getLogger("sharever_connect.help").info("help/ask %s (%s)", status, kind)
        if answer is not None:
            self.answer, self.error, self.ask_state = answer, None, "done"
        else:
            self.answer = None
            self.error = parse_error(status, doc) if status != 200 else HelpError("failed", FALLBACKS["failed"])
            self.ask_state = "failed"
        self.changed.emit()


class EngineHelpBackend(HelpBackend):
    """Runs search, ask and feedback as HostingJobs jobs.

    Their callbacks come back on the UI thread with (status, doc); status 0 means no answer came back
    (offline). A job that can't run returns False and never calls back: search then falls back to the
    help site, and ask shows "coming soon". Without HostingJobs nothing runs at all.
    """

    def __init__(self, hosting, parent=None):
        super().__init__(parent)
        self.hosting = hosting
        self.asking = 0
        self.searching = NewestRead(self, "help search")

    @property
    def can_ask(self):
        if self.hosting is None:
            return False
        try:
            return bool(self.hosting.can_ask())
        except Exception:
            return False

    def search(self, query):
        query = query.strip()[:QUERY_MAX]
        self.query, self.search_state = query, "busy"
        site = getattr(self.hosting, "assistant", None)
        if isinstance(site, AssistantClient) and not getattr(self.hosting, "closed", False):
            # Its own thread per search: HostingJobs has two for everything asked of the site, so two slow old
            # searches (or a long question) held up the new one.
            def work():
                try:
                    return site.search(query)
                except Exception:   # noqa: BLE001 - no answer is an answer: the page says the site is away
                    return 0, None

            self.searching.ask(work, lambda reply: self._searched(query, *reply))
            return
        search = getattr(self.hosting, "search", None)   # an engine without help search: the site is "away"
        started = callable(search) and search(query, lambda status, doc: self._searched(query, status, doc))
        if not started:
            self._searched(query, 0, None)  # search unavailable: the page offers the help site

    def ask(self, question, context=None, conversation_id=None):
        self.asking += 1
        ticket = self.asking
        self.question, self.ask_state = question, "busy"
        self.changed.emit()

        def done(status, doc):
            if ticket == self.asking:
                self._answered(question, status, doc)

        started = self.hosting is not None and self.hosting.ask(question, context, conversation_id, done)
        if not started and ticket == self.asking:
            self.answer, self.error, self.ask_state = None, HelpError("unavailable", COMING_SOON), "failed"
            self.changed.emit()

    def feedback(self, conversation_id, helpful):
        if self.hosting is not None:
            self.hosting.help_feedback(conversation_id, helpful)

    def cancel(self):
        self.asking += 1
        if self.ask_state == "busy":
            self.ask_state = "idle"
            self.changed.emit()


def backend_for(ctx, parent=None):
    """The Help page's backend: HostingJobs' own jobs."""
    return EngineHelpBackend(ctx.hosting, parent)
