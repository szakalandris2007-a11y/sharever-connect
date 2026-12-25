"""Bounded reader for the text KeyValues documents Steam publishes locally."""

import re

MAX_BYTES = 2 * 1024 * 1024
_TOKEN = re.compile(r'\s+|//[^\r\n]*|"(?P<quoted>(?:\\.|[^"\\])*)"|[{}]|(?P<bare>[^\s{}"]+)')
_ESCAPE = re.compile(r'\\([\\"])')


def parse_vdf(text):
    if len(text) > MAX_BYTES:
        raise ValueError("Steam metadata is too large")
    root = {}
    stack = [root]
    key = None
    offset = 0
    while offset < len(text):
        match = _TOKEN.match(text, offset)
        if match is None:
            raise ValueError("Invalid Steam metadata")
        offset = match.end()
        token = match.group()
        if token.isspace() or token.startswith("//"):
            continue
        current = stack[-1]
        if token == "{":
            if key is None or len(stack) >= 32:
                raise ValueError("Invalid Steam metadata nesting")
            child = {}
            current[key] = child
            stack.append(child)
            key = None
        elif token == "}":
            if key is not None or len(stack) == 1:
                raise ValueError("Unbalanced Steam metadata")
            stack.pop()
        else:
            value = match["quoted"]
            if value is not None:
                value = _ESCAPE.sub(r"\1", value)
            else:
                value = match["bare"]
            if key is None:
                key = value.casefold()
            else:
                current[key] = value
                key = None
    if len(stack) != 1 or key is not None:
        raise ValueError("Incomplete Steam metadata")
    return root


def read_vdf(path):
    with path.open("rb") as source:
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Steam metadata is too large")
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    return parse_vdf(data.decode(encoding))


def without_items(text, sections, item):
    """``text`` (a KeyValues document) without the blocks ``"<item>" { … }`` directly inside any of ``sections``;
    every other byte stays. Raises ValueError unless the result reads exactly like the original minus those."""
    expected = parse_vdf(text)
    wanted = {name.casefold() for name in sections}
    cuts, stack, key, key_at, offset = [], [], None, 0, 0
    while offset < len(text):
        match = _TOKEN.match(text, offset)
        token, start, offset = match.group(), offset, match.end()
        if token.isspace() or token.startswith("//"):
            continue
        if token == "{":
            stack.append((key, key_at))
            key = None
        elif token == "}":
            name, begins = stack.pop()
            if name == item and stack and stack[-1][0] in wanted:
                line = text.rfind("\n", 0, begins) + 1
                begins = line if not text[line:begins].strip() else begins
                rest = re.match(r"[ \t]*\r?\n", text[offset:])
                cuts.append((begins, offset + (rest.end() if rest else 0)))
        elif key is None:
            key, key_at = (match["quoted"] if match["quoted"] is not None else match["bare"]).casefold(), start
        else:
            key = None
    for begins, ends in reversed(cuts):
        text = text[:begins] + text[ends:]

    def drop(level):
        for name, inner in level.items():
            if isinstance(inner, dict):
                if name in wanted:
                    inner.pop(item, None)
                drop(inner)

    drop(expected)
    if parse_vdf(text) != expected:
        raise ValueError("Steam metadata couldn't be changed safely")
    return text
