"""Ask Sharever on sharever.app: help-page search, the Help assistant and its feedback.

The Help page (views/help.py) builds what may be sent with ``build_context`` and reads replies itself;
HostingJobs runs the calls (``search``, ``ask``, ``help_feedback``) on a thread of its own through
``AssistantClient`` and hands back ``(status, doc)``: the HTTP status (0 when no answer came back)
and the parsed JSON reply or None.

* search: GET /api/public/help/search?q=&limit=, no sign-in.
* ask: POST /api/public/connect/v1/assistant/ask with the device credential (``Device shvd_…``).
* feedback: POST /api/public/connect/v1/assistant/feedback.

Everything that leaves this PC goes through ``build_context`` / ``sanitize_context`` and
``request_body``: allowlisted fields only (gameplay settings come from ARK Studio's catalog: numbers
and switches, never names, messages, passwords, ports or paths), with passwords and other secrets,
tokens, Steam IDs, emails, IP addresses, paths, the Windows username and the PC name stripped from
every string. Nothing here logs a token, a question, an answer or the context.

The redaction and context rules started as the Help page's temporary client (views/help_api.py) and
live here now, so there is one copy.
"""

import getpass
import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request

from sharever_network.backend import open_without_redirects
import uuid
from collections import deque
from urllib.parse import urlsplit

from . import CONNECT_API_BASE, SITE_ORIGIN

SEARCH_URL = f"{SITE_ORIGIN}/api/public/help/search"
ASK_URL = CONNECT_API_BASE + "assistant/ask"
FEEDBACK_URL = CONNECT_API_BASE + "assistant/feedback"
TIMEOUT = 20.0
ASK_TIMEOUT = 45.0   # an answer that is thought through takes longer than a search
MAX_BODY = 16 * 1024
MAX_REPLY = 64 * 1024
QUESTION_MAX = 1000
QUERY_MAX = 200
SEARCH_LIMIT = 5
LOG_MAX = 8000
MOD_LIMIT = 50
SETTINGS_LIMIT = 100
SITE_HOSTS = ("sharever.app",)


# Links ---------------------------------------------------------------------------------------
def allowed_link(url):
    """True for https links to sharever.app (or a subdomain), without a port or login. No Discord links: there
    is no Sharever Discord server yet, only my Discord name (21 Dec)."""
    if not isinstance(url, str) or len(url) > 500:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or port is not None or parts.username or parts.password or "\\" in url:
        return False
    return any(host == allowed or host.endswith("." + allowed) for allowed in SITE_HOSTS)


def valid_conversation(value):
    try:
        return str(uuid.UUID(str(value))) if value is not None else None
    except ValueError:
        return None


# Redaction -----------------------------------------------------------------------------------
SECRET_KEY = re.compile(r"password|token|secret|key|credential|^rcon", re.IGNORECASE)
_SECRET_PAIR = re.compile(
    r"(?i)([\"']?\b[\w.\-]*(?:password|rcon|token|secret|apikey|api_key|api-token|credential)[\w.\-]*[\"']?\s*[=:]\s*)"
    r"(\"[^\"]*\"|'[^']*'|[^\s,;&\"']+)")
_TOKENS = re.compile(r"\b(?:shv[a-z]?_[A-Za-z0-9_\-]{8,}|Bearer\s+\S+|Device\s+shv\S+|Basic\s+[A-Za-z0-9+/=]{8,})",
                     re.IGNORECASE)
_LONG_SECRET = re.compile(r"\b(?:[0-9A-Fa-f]{32,}|[A-Za-z0-9+/_\-]{40,}={0,2})(?![\w+/=-])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_STEAM = re.compile(r"(?<!\d)7656\d{13}(?!\d)")
_UNC = re.compile(r"\\\\[^\s\\/:*?\"<>|]+(?:\\[^\s\\/:*?\"<>|]*)*")
_WINDOWS_PATH = re.compile(r"\b[A-Za-z]:[\\/](?:[^\s\\/:*?\"<>|]+[\\/]?)*")
_UNIX_PATH = re.compile(r"(?<![\w.:/])(?:~|/)(?:[\w.\-]+/?)+")
_IPV4 = re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])")
_H = r"[0-9A-Fa-f]{1,4}"
_IPV6 = re.compile(rf"(?<![\w:])(?:(?:{_H}:){{7}}{_H}|(?:{_H}(?::{_H})*)?::(?:{_H}(?::{_H})*)?)(?:%\w+)?(?![\w:])")
_BACKSLASH = re.compile(r"[^\s\"'<>|]*\\[^\s\"'<>|]*")   # what's left of a path with spaces in it


def local_names():
    """The Windows username and this PC's name (3+ characters each): stripped from everything sent."""
    names = set()
    for read in (getpass.getuser, lambda: os.environ.get("USERNAME"), lambda: os.environ.get("COMPUTERNAME"),
                 socket.gethostname):
        try:
            value = read()
        except Exception:
            continue
        if isinstance(value, str) and len(value.strip()) >= 3:
            names.add(value.strip())
            names.add(value.strip().split(".")[0])  # a host name with a domain: its first label too
    return {name for name in names if len(name) >= 3}


def scrub(text, username=None):
    """``text`` without secrets, tokens, emails, Steam IDs, paths, IP addresses, the username or PC name.

    ``username`` replaces the names this PC reports (tests); a set of names is accepted too.
    """
    if not isinstance(text, str) or not text:
        return ""
    text = _TOKENS.sub("[token]", text)
    text = _SECRET_PAIR.sub(lambda match: match.group(1) + "[secret]", text)
    text = _EMAIL.sub("[email]", text)
    text = _UNC.sub("[path]", text)
    text = _WINDOWS_PATH.sub("[path]", text)
    text = _BACKSLASH.sub("[path]", text)
    text = _UNIX_PATH.sub("[path]", text)
    text = _STEAM.sub("[steam id]", text)
    text = _IPV4.sub("[address]", text)
    text = _IPV6.sub("[address]", text)
    text = _LONG_SECRET.sub("[token]", text)
    names = local_names() if username is None else ({username} if isinstance(username, str) else set(username))
    for name in sorted((name for name in names if name), key=len, reverse=True):
        text = re.sub(re.escape(name), "[user]", text, flags=re.IGNORECASE)
    return text


def _setting_keys():
    """Casefolded ARK Studio keys for gameplay numbers and switches; protected and secret-like keys left out."""
    try:
        from .ark_studio_config import _PROTECTED, CATALOG
    except Exception:
        return {}
    return {item["key"].casefold(): item["key"] for item in CATALOG["settings"]
            if item.get("type") in ("float", "integer", "boolean") and item["key"].casefold() not in _PROTECTED
            and not SECRET_KEY.search(item["key"])}


SETTING_KEYS = _setting_keys()
_NUMBER = re.compile(r"(?i)true|false|-?\d{1,12}(?:\.\d{1,6})?")


def clean_settings(settings, username=None):
    """World settings that are safe to share: allowlisted gameplay keys with number or switch values.

    Never a string other than a plain number or True/False, so nothing needs scrubbing (``username`` is
    accepted for the Help page's older call)."""
    cleaned = {}
    for key, value in (settings.items() if isinstance(settings, dict) else ()):
        name = SETTING_KEYS.get(key.casefold()) if isinstance(key, str) else None
        if name is None:
            continue
        if isinstance(value, bool) or (isinstance(value, (int, float)) and abs(value) < 1e12):
            cleaned[name] = value
        elif isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
            cleaned[name] = value.strip()
        if len(cleaned) >= SETTINGS_LIMIT:
            break
    return cleaned


MOD_ID = re.compile(r"[0-9]{5,12}")
HOSTING_STATES = ("stopped", "checking", "preparing", "starting", "hosting", "saving", "stopping",
                  "needs_attention")
FIREWALL = ("unknown", "ok", "needs_permission", "asking", "declined")
PATHS = ("direct", "relay", "none")
PAGES = ("home", "worlds", "hosting", "settings", "diagnostics", "support", "games", "news", "help")
CODE = re.compile(r"[a-z0-9][a-z0-9_.\-]{0,63}")
VERSION = re.compile(r"[0-9]+(?:\.[0-9]+){1,3}(?:[-+][A-Za-z0-9.]{1,20})?")

# Diagnostics events that may go into logTail, and the fields each line keeps.
LOG_EVENTS = frozenset((
    "app_started", "app_activated", "window_hidden_to_tray", "app_exit", "preferences_read_failed",
    "preferences_write_failed", "web_open_failed", "host_status_unavailable", "device_waiting",
    "device_connected", "device_connection_lost", "device_reconnect_required", "ark_join",
))


def log_tail(path, username=None, limit=LOG_MAX):
    """Recent allowlisted Diagnostics events as "time event [stage]" lines, newest last, at most ``limit``."""
    try:
        with open(path, encoding="utf-8", errors="replace") as source:
            lines = deque(source, maxlen=200)
    except (OSError, TypeError):
        return ""
    kept = []
    for line in lines:
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if not isinstance(data, dict) or data.get("event") not in LOG_EVENTS:
            continue
        at = data.get("at") if isinstance(data.get("at"), str) and len(data["at"]) <= 40 else ""
        stage = data.get("stage") if isinstance(data.get("stage"), str) and CODE.fullmatch(data["stage"]) else ""
        kept.append(" ".join(part for part in (at, data["event"], stage) if part))
    text = scrub("\n".join(kept), username)
    return text[-limit:].lstrip("\n") if len(text) > limit else text


_SECONDS = re.compile(r"(?<![\w:])((?:\d{4}-\d\d-\d\d[T ])?\d{1,2}:\d\d):\d\d(?:\.\d+)?(?:[+-]\d\d:\d\d|Z)?(?![\w:])")


def pc_report(text, names=(), username=None, limit=LOG_MAX):
    """What Ask Sharever may read of this PC's checks and log: ``text`` scrubbed, without ``names`` (worlds, players,
    crews, PCs), the newest ``limit`` characters. Times lose their seconds: sharever.app up to 0.5.7's took
    "12:00:00+00:00" for an address and refused the whole question."""
    text = scrub(text, username)
    for name in sorted({name.strip() for name in names if isinstance(name, str) and len(name.strip()) > 2}, key=len,
                       reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "[name]", text)
    text = _SECONDS.sub(r"\1", text).replace("::", ":")
    return text[-limit:].lstrip("\n") if len(text) > limit else text


def build_context(info, include, username=None):
    """The ``context`` to send, or None. Only allowlisted fields, and nothing at all unless ``include``.

    ``info``: appVersion, page, hostingState, problemCode, firewall, networkPath, map, modIds,
    settings, logTail (whatever the page knows; anything else is ignored).
    """
    if not include or not isinstance(info, dict):
        return None
    context = {}
    version = info.get("appVersion")
    if isinstance(version, str) and VERSION.fullmatch(version):
        context["appVersion"] = version
    for key, allowed in (("page", PAGES), ("hostingState", HOSTING_STATES), ("firewall", FIREWALL),
                         ("networkPath", PATHS)):
        if info.get(key) in allowed:
            context[key] = info[key]
    code = info.get("problemCode")
    if isinstance(code, str) and CODE.fullmatch(code):
        context["problemCode"] = code
    world = {}
    map_id = info.get("map")
    if isinstance(map_id, str) and re.fullmatch(r"[A-Za-z0-9_]{1,64}", map_id):
        world["map"] = map_id
    mods = [mod for mod in info.get("modIds") or () if isinstance(mod, str) and MOD_ID.fullmatch(mod)]
    if mods:
        world["modIds"] = mods[:MOD_LIMIT]
    settings = clean_settings(info.get("settings"))
    if settings:
        world["settings"] = settings
    if world:
        context["world"] = world
    tail = info.get("logTail")
    if isinstance(tail, str) and tail:
        context["logTail"] = scrub(tail, username)[-LOG_MAX:]
    return context or None


def sanitize_context(context, username=None):
    """Run an already built ``context`` through ``build_context`` again (the engine never trusts the page)."""
    if not isinstance(context, dict):
        return None
    world = context.get("world") if isinstance(context.get("world"), dict) else {}
    info = {key: value for key, value in context.items() if key != "world"}
    info.update({"map": world.get("map"), "modIds": world.get("modIds"), "settings": world.get("settings")})
    return build_context(info, True, username)


def clean_question(question):
    """The question as sent: trimmed, at most QUESTION_MAX, tokens and secret values removed."""
    question = question.strip() if isinstance(question, str) else ""
    return _SECRET_PAIR.sub(lambda match: match.group(1) + "[secret]", _TOKENS.sub("[token]", question))[:QUESTION_MAX]


def request_body(question, conversation_id=None, context=None):
    """The ask body as bytes, at most MAX_BODY: logTail is trimmed first, then world details are dropped."""
    body = {"question": clean_question(question)}
    conversation = valid_conversation(conversation_id)
    if conversation:
        body["conversationId"] = conversation
    if context:
        body["context"] = json.loads(json.dumps(context))

    def encoded():
        return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    data = encoded()
    context = body.get("context") or {}
    while len(data) > MAX_BODY and context.get("logTail"):
        excess = len(data) - MAX_BODY
        tail = context["logTail"]
        keep = max(0, len(tail) - max(excess, len(tail) // 4, 64))
        if keep:
            context["logTail"] = tail[-keep:]
        else:
            del context["logTail"]
        data = encoded()
    for key in ("settings", "modIds"):
        if len(data) > MAX_BODY and key in context.get("world", {}):
            del context["world"][key]
            data = encoded()
    if len(data) > MAX_BODY:
        body.pop("context", None)
        data = encoded()
    return data


# Transport -----------------------------------------------------------------------------------
class AssistantClient:
    """Blocking calls returning ``(status, doc)``; status 0 when no HTTP answer came back.

    ``token()`` returns the device token or None; ``opener`` is urllib's (a fake in tests).
    """

    def __init__(self, token, opener=open_without_redirects, timeout=TIMEOUT):
        self.token, self.opener, self.timeout = token, opener, timeout

    def device_token(self):
        try:
            token = self.token()
        except Exception:
            return None
        return token if isinstance(token, str) and token else None

    def _call(self, url, data=None, token=None, timeout=None):
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = f"Device {token}"
        request = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET",
                                         headers=headers)
        try:
            with self.opener(request, timeout=timeout or self.timeout) as response:
                status, raw = response.status, response.read(MAX_REPLY + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            try:
                raw = error.read(MAX_REPLY + 1)
            except OSError:
                raw = b""
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            return 0, None
        try:
            doc = json.loads(raw) if raw and len(raw) <= MAX_REPLY else None
        except ValueError:
            doc = None
        return status, doc

    def search(self, query, limit=SEARCH_LIMIT):
        query = query.strip()[:QUERY_MAX] if isinstance(query, str) else ""
        params = urllib.parse.urlencode({"q": query, "limit": max(1, min(int(limit), 10))})
        return self._call(f"{SEARCH_URL}?{params}")

    def ask(self, question, context=None, conversation_id=None):
        token = self.device_token()
        if token is None:
            return 401, {"error": "unauthorized"}
        return self._call(ASK_URL, request_body(question, conversation_id, sanitize_context(context)), token,
                          max(self.timeout, ASK_TIMEOUT))

    def feedback(self, conversation_id, helpful):
        conversation, token = valid_conversation(conversation_id), self.device_token()
        if conversation is None or token is None:
            return 0, None
        body = json.dumps({"conversationId": conversation, "helpful": bool(helpful)}).encode("utf-8")
        return self._call(FEEDBACK_URL, body, token)
