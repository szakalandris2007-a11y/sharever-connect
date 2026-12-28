"""Small shared wording helpers."""

import re

# Words that make a name a PC's own name already ("Laptop", "Gaming PC", "DESKTOP-4F2", "TEST-PC").
_PC_WORDS = re.compile(r"(^|[\s\-_])(pc|laptop|desktop|computer|notebook|workstation|rig|server)([\s\-_\d]|$)",
                       re.IGNORECASE)


NBSP = "\u00a0"


def short_day(moment):
    """"22 Dec" with a no-break space, so a wrapped notice never leaves the day at a line's end and the month at
    the next one's start (22 Dec, shot 17: "…DESKTOP-X1, 22 / Dec 14:32")."""
    return f"{moment.day}{NBSP}{moment.strftime('%b')}"


def saved_together(sentence):
    """A world's " · " sentence whose "saved 4 min ago" stays on one line when it wraps."""
    return " · ".join(part.replace(" ", NBSP) if part.startswith("saved ") else part for part in sentence.split(" · "))


def unbroken(text):
    """``text`` as a label that wraps shows it: a line never ends inside a name such as "ALEX-PC". Only for what is
    shown, never for a name that is stored or compared."""
    return (text or "").replace("-", "\u2011")


def pc_words(name, fallback="another PC"):
    """Whose PC, in words: "Anna’s PC" for a person, the name itself for a PC's own name ("Laptop", not
    "Laptop’s PC"; 0.4.8), or ``fallback`` without a name."""
    name = (name or "").strip() if isinstance(name, str) else ""
    if not name:
        return fallback
    return name if _PC_WORDS.search(name) else f"{name}’s PC"


def unnamed(text, names):
    """``text`` for the log: whose PC it is stays on the screen. ``names``: the people or PCs it may name."""
    for name in sorted({name.strip() for name in names if isinstance(name, str) and name.strip()}, key=len,
                       reverse=True):
        for words in (pc_words(name), name):
            text = re.sub(rf"(?<!\w){re.escape(words)}(?!\w)", "a crew PC", text, flags=re.IGNORECASE)
    return text
