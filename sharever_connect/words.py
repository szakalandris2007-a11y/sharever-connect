"""Small shared wording helpers."""

import re

# Words that make a name a PC's own name already ("Laptop", "Gaming PC", "DESKTOP-4F2", "TEST-PC").
_PC_WORDS = re.compile(r"(^|[\s\-_])(pc|laptop|desktop|computer|notebook|workstation|rig|server)([\s\-_\d]|$)",
                       re.IGNORECASE)


def pc_words(name, fallback="another PC"):
    """Whose PC, in words: "Anna’s PC" for a person, the name itself for a PC's own name ("Laptop", not
    "Laptop’s PC"; 0.4.8), or ``fallback`` without a name."""
    name = (name or "").strip() if isinstance(name, str) else ""
    if not name:
        return fallback
    return name if _PC_WORDS.search(name) else f"{name}’s PC"
