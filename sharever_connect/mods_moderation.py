"""Community moderation words for Mods 0.5.0 (boards M12, M13): the report reasons and their text.

modlists/report takes one reason text of up to 300 characters, so a report travels as "Choice" or
"Choice: the player's words"; the admin's Reported lists reads it back with split_reason. The routes themselves
(report, review, and the admin's admin-reported, admin-action, admin-block and admin-ignore) are in mods_api.
"""

import re

from .mods_api import REQUESTS

# Report reasons (board M12): the radio choice, then the optional words.
REASONS = (
    ("misleading", "Misleading name or text"),
    ("offensive", "Offensive"),
    ("spam", "Spam or advertising"),
    ("broken", "Broken or harmful mods"),
    ("other", "Something else"),
)
REASON_WORDS = dict(REASONS)
REASON_MAX = REQUESTS["modlists/report"]["properties"]["reason"]["maxLength"]   # the route's own limit (300)
# What a player may add after a reason's title: the reason's limit less the longest "Title: ", so every choice fits
WORDS_MAX = REASON_MAX - max(len(title) + 2 for _key, title in REASONS)


def report_reason(choice, words=""):
    """The one reason text modlists/report takes: the choice's words, then ": " and what the player added."""
    title = REASON_WORDS.get(choice)
    if title is None:
        raise ValueError(choice)
    words = " ".join((words or "").split())
    text = f"{title}: {words}" if words else title
    return text[:REASON_MAX]


def split_reason(text):
    """(choice words, the player's own words or "") from a report's reason; an unknown reason is all words."""
    text = text or ""
    for _key, title in REASONS:
        if text == title:
            return title, ""
        if text.startswith(title + ": "):
            return title, text[len(title) + 2:].strip()
    return "", text.strip()


# Links in a Community list's name or description (live 0078, SQL ml_has_url): sharever.app refuses them only
# for public lists (modlists/publish, and modlists/save on a list already public) with 400 invalid_request,
# field "description" (for either field: both are checked together), reason "no_links". Private, friends and
# code lists may hold links. Connect uses the server's own rule, word for word, so the two always agree.
LINK_RULE = (r"(https?:|ftp:|www\.|://|discord\.gg|"
             r"\b[a-z0-9-]{2,}\.(com|net|org|gg|io|ru|xyz|ly|me|co|app|link|info|biz)\b)")
_LINK = re.compile(LINK_RULE, re.IGNORECASE)
_HIDDEN_CHARS = dict.fromkeys(map(ord, "\u00ad\u200b\u200c\u200d\u2060\ufeff"))   # dropped by plain_text
LINK_WORDS = {"name": "Take the link out of the name. Community lists are plain text, without links.",
              "description": "Take the link out of the description. Community lists are plain text, without links.",
              "both": "Take the links out of the name and the description. Community lists are plain text, "
                      "without links."}


def has_link(text):
    """True when ``text`` holds what sharever.app counts as a link (LINK_RULE, any case)."""
    return bool(_LINK.search(text or ""))


def link_problem(name="", description=""):
    """What to say when a list's name or description holds a link, or "" when neither does."""
    where = [part for part, text in (("name", name), ("description", description)) if has_link(text)]
    return LINK_WORDS["both" if len(where) == 2 else where[0]] if where else ""


def plain_text(text, most, lines=False):
    """``text`` as plain words: no control or hidden characters, at most ``most`` long; with ``lines`` the line
    breaks stay (at most two in a row), otherwise every run of spaces is one."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").translate(_HIDDEN_CHARS)
    text = "".join(char if char == "\n" or char.isprintable() else " " for char in text)
    if lines:
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(line.split()) for line in text.split("\n"))).strip()
    else:
        text = " ".join(text.split())
    return text[:most]


def short_date(stamp):
    """"14 Dec" from an ISO time ("2026-12-14T…"); "" when it isn't one."""
    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", stamp or "")
    if not match:
        return ""
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    month = int(match.group(2))
    return f"{int(match.group(3))} {months[month - 1]}" if 1 <= month <= 12 else ""


__all__ = ["LINK_RULE", "LINK_WORDS", "REASONS", "REASON_MAX", "REASON_WORDS", "has_link", "link_problem", "plain_text",
           "report_reason", "short_date", "split_reason"]
