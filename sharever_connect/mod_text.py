"""A Workshop description made readable, without AI (23 Dec, the owner: "Mod ID:839162288 Get the Expansion Mods:
https://i.imgur.com/..." as one grey line). Steam descriptions are BBCode with picture links, a "Mod ID" line
and rows of "!!!!". ``clean_description`` turns one into blocks: short headings, paragraphs and bullet lists.

Nothing here is markup for Qt: every block is plain text, and the views show each one in a PlainText label. Web
addresses stay words (nothing opens from a description), and only the ones on the app's link allowlist
(mods_api.source_allowed, https, no port, no user info: the rule Mod Doctor's sources follow) stay at all.

Plain Python, no Qt, no network, no disk.
"""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass

from .mods_api import source_allowed

LIMIT = 4000          # the same cap workshop_search puts on a lookup's description
HEADING_MAX = 80
HEADING, PARAGRAPH, BULLETS = "heading", "paragraph", "bullets"


@dataclass(frozen=True)
class Block:
    kind: str             # HEADING | PARAGRAPH | BULLETS
    text: str = ""        # a heading's or a paragraph's words (a paragraph keeps its line breaks as "\n")
    items: tuple = ()     # a bullet list's lines


_H, _B = "\x01", "\x02"          # marks a heading line / a bullet line while the text is taken apart
_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u200b\u200c\u200e\u200f\u202a-\u202e\ufeff]")
_DROP_WHOLE = re.compile(r"\[(img|previewyoutube|video)\b[^\]]*\].*?\[/\1\]", re.I | re.S)
_URL_TAG = re.compile(r"\[url=[^\]]*\](.*?)\[/url\]", re.I | re.S)
_HEAD_TAG = re.compile(r"\[h[1-6]\](.*?)\[/h[1-6]\]", re.I | re.S)
_CELL_END = re.compile(r"\[/t[dh]\]\s*(?=\[t[dh]\b)", re.I)
_LINE_TAG = re.compile(r"\[/?(?:list|olist|table|tr|quote|hr|code)\b[^\]]*\]", re.I)
_ANY_TAG = re.compile(r"\[/?(?:b|i|u|s|strike|spoiler|noparse|code|quote|url|img|list|olist|\*|h[1-6]|hr|table|tr"
                      r"|td|th|center|left|right|indent|color|size|font|expand|previewyoutube|video)"
                      r"(?:=[^\]\n]*)?\]", re.I)
_URL = re.compile(r"(?:https?://|www\.)[^\s<>\[\]\"']+", re.I)
# An address written without "https://": a host with a path ("i.imgur.com/abc.png", "chat.gg/name")
_BARE_HOST = re.compile(r"(?<![\w@/.])(?:[a-z0-9-]+\.)+(?:com|net|org|gg|io|app|co|cc|me|tv|ly|be|sc|to)/[^\s\[\]]+",
                        re.I)
_IMAGE = re.compile(r"\.(?:png|jpe?g|gif|webp|bmp|svg)$", re.I)
_MOD_ID = re.compile(r"\b(?:mod|workshop)[ \t]*-?[ \t]*id[ \t]*(?:[:=#\-–]|is)?[ \t]*[0-9]{5,12}\b[ \t]*[.,;|]?",
                     re.I)
_RUN = re.compile(r"([!?])\1+")
_RULE = re.compile(r"^[\s\-=_*~#+.·•]{4,}$")
_BULLET = re.compile(r"^(?:[-*•·▪●◦‣►▶→]|\[\*\])[ \t]+(?=\S)")
_TRAIL = ".,;:!?)]}'\"…"


def _kept_address(url):
    """``url`` when it may stay as words: https, on the app's link allowlist, and not a picture."""
    if not url.lower().startswith("https://") or "\\" in url:
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return ""
    if not host or port is not None or parts.username is not None or "@" in parts.netloc:
        return ""
    if _IMAGE.search(parts.path) or not source_allowed(host, parts.path):
        return ""
    return url


def _addresses(line):
    """``line`` without its web addresses, except the allowlisted ones; and whether one was taken out."""
    removed = []

    def swap(match):
        url = match.group(0)
        tail = ""
        while url and url[-1] in _TRAIL:
            if url[-1] == ")" and url.count("(") >= url.count(")"):
                break
            url, tail = url[:-1], url[-1] + tail
        kept = _kept_address(url)
        if kept:
            return kept + tail
        removed.append(url)
        return tail if tail.strip(".,;:") else ""

    line = _BARE_HOST.sub(lambda match: removed.append(match.group(0)) or "", _URL.sub(swap, line))
    return line, bool(removed)


def _same(a, b):
    return re.sub(r"[\W_]+", "", a.casefold()) == re.sub(r"[\W_]+", "", b.casefold()) != ""


def _tidy(line):
    line = re.sub(r"\(\s*\)|\[\s*\]", "", _RUN.sub(r"\1", line))
    line = re.sub(r"[ \t]+", " ", line)
    return re.sub(r" +([,.;:!?])(?=\s|$)", r"\1", line).strip(" \t|")


def _lines(text):
    """The text as lines: BBCode turned into heading and bullet marks, line breaks and plain rows."""
    text = _CONTROL.sub(" ", text.replace("\r\n", "\n").replace("\r", "\n"))
    text = _DROP_WHOLE.sub(" ", text)
    text = _URL_TAG.sub(lambda match: match.group(1), text)
    text = _HEAD_TAG.sub(lambda match: "\n\n" + _H + " ".join(match.group(1).split()) + "\n\n", text)
    text = re.sub(r"\[\*\]", "\n" + _B, text)
    text = _CELL_END.sub(" | ", text)
    text = re.sub(r"\[/?(?:hr|table)\b[^\]]*\]", "\n\n", text, flags=re.I)
    text = re.sub(r"\[tr\b[^\]]*\]\s*", "", text, flags=re.I)   # a row ends at its [/tr]: one line a row
    text = _LINE_TAG.sub("\n", text)
    text = _ANY_TAG.sub("", text)
    return text.split("\n")


def clean_description(text, title=None, limit=LIMIT):
    """A Workshop description as a list of Blocks (headings, paragraphs, bullet lists), ready for plain labels.

    Line breaks and paragraphs are kept. Steam's BBCode becomes structure or goes; pictures, picture links and
    web addresses off the allowlist go; a "Mod ID: N" note and the mod's own title at the very start go;
    "!!!!" becomes "!"; blank lines are squeezed. At most ``limit`` letters come out in all."""
    if not isinstance(text, str) or not text.strip():
        return []
    rows = []                       # (kind, words) or None for a paragraph break
    for raw in _lines(text[:limit * 2]):
        raw = raw.strip()
        kind = PARAGRAPH
        if raw.startswith(_H):
            kind, raw = HEADING, raw[1:]
        elif raw.startswith(_B):
            kind, raw = BULLETS, raw[1:]
        raw = raw.replace(_H, " ").replace(_B, " ")
        if _RULE.match(raw):        # "=========", "- - - -": a divider drawn with letters
            raw = ""
        raw = _MOD_ID.sub(" ", raw)
        raw, lost = _addresses(raw)
        line = _tidy(raw)
        if kind == PARAGRAPH:
            found = _BULLET.match(line)
            if found:
                kind, line = BULLETS, line[found.end():].strip()
        if lost and line.endswith(":") and len(line) <= 60:
            line = ""               # "Get the pictures here:" with its address gone
        if not re.search(r"\w", line):
            line = ""               # only punctuation is left
        if kind == HEADING and len(line) > HEADING_MAX:
            kind = PARAGRAPH
        rows.append((kind, line) if line else None)
    rows = _without_title(rows, title)
    blocks, room = [], max(0, int(limit))
    for row in rows:
        if room <= 0:
            break
        if row is None:
            if blocks and blocks[-1] is not None:
                blocks.append(None)
            continue
        kind, line = row
        line = line[:room].rstrip()
        if not line:
            break
        room -= len(line)
        last = blocks[-1] if blocks else None
        if kind == HEADING:
            blocks.append(Block(HEADING, line))
            blocks.append(None)
        elif kind == BULLETS:
            if last is None and len(blocks) > 1 and blocks[-2].kind == BULLETS:
                blocks.pop()            # a blank line between two bullets: still one list
                last = blocks[-1]
            if last is not None and last.kind == BULLETS:
                blocks[-1] = Block(BULLETS, items=last.items + (line,))
            else:
                blocks.append(Block(BULLETS, items=(line,)))
        elif last is not None and last.kind == PARAGRAPH:
            blocks[-1] = Block(PARAGRAPH, last.text + "\n" + line)
        else:
            blocks.append(Block(PARAGRAPH, line))
    return [block for block in blocks if block is not None]


def _without_title(rows, title):
    """``rows`` without the mod's own title at the very start (the sheet's heading says it already)."""
    title = " ".join(str(title or "").split())
    first = next((index for index, row in enumerate(rows) if row is not None), None)
    if not title or first is None:
        return rows
    kind, line = rows[first]
    if _same(line, title):
        return rows[:first] + rows[first + 1:]
    if kind != BULLETS and line.casefold().startswith(title.casefold()):
        rest = re.match(r"\s*[:|–—\-!.]+\s+(?=[A-Z0-9])", line[len(title):])
        if rest:                    # "Primal Fear - The biggest ..." in one flattened line: a new sentence follows
            return rows[:first] + [(kind, line[len(title) + rest.end():])] + rows[first + 1:]
    return rows


def plain_text(blocks):
    """The blocks as one plain text: blank lines between blocks, "• " before a bullet line."""
    parts = []
    for block in blocks:
        parts.append("\n".join("• " + item for item in block.items) if block.kind == BULLETS else block.text)
    return "\n\n".join(parts)


def one_line(text, title=None, limit=200):
    """The first words of a description for a card's one grey line: cleaned as above, on one line."""
    for block in clean_description(text, title, limit * 3):
        if block.kind != HEADING:
            words = _URL.sub("", block.items[0] if block.kind == BULLETS else block.text)   # a card has no room
            words = _tidy(" ".join(words.split()))
            if re.search(r"\w", words):
                return words[:limit]
    return ""
