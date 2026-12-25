"""Mods whose own title says they may not work (23 Dec, the owner: Browse lists mods named "Discontinued", "[BROKEN]"
or "Testing" beside the rest). The rule list lives here only: Browse's cards show LABEL on such a mod, and
Details says HINT. It reads the title alone, so it is a hint and never a verdict."""

import re

LABEL = "May not work"
HINT = "The title says this mod may be discontinued or still in testing."

# Whole words or phrases, any case; spaces, "-" or "_" may sit between a phrase's words. Add one here and both
# places follow.
WORDS = ("discontinued", "broken", "deprecated", "outdated", "do not use", "test", "testing")

# A word counts only when no letter or digit touches it: "[BROKEN]", "(Testing)" and "Test_build" do,
# "Testament", "Contest" and "Latest" don't.
_PATTERN = re.compile(
    r"(?<![^\W_])(?:" + "|".join(r"[\s_-]+".join(map(re.escape, words.split())) for words in WORDS) + r")(?![^\W_])",
    re.IGNORECASE)


# 0.5.7: and what the maker's own words under the title say of this very mod. Only a plain "this mod is …": a sentence
# about another mod, or about something the mod no longer does, is not one.
STOPPED = "Not updated any more"
STOPPED_HINT = "Its maker says they no longer update this mod. It may still work."
_STOPPED = re.compile(
    r"\bthis mod (?:is|has been|will be)(?: now| officially)? (?:(?:no longer|not) (?:being |going to be |be )?"
    r"(?:actively )?(?:supported|updated|maintained|developed|worked on)|discontinued|abandoned|deprecated|retired)\b"
    r"|\bdevelopment (?:is |has been |has )?(?:halted|stopped|ended|discontinued)\b", re.IGNORECASE)


def warning_for(item):
    """(label, hint) of what a mod's own maker says about whether it still works, or None: Steam itself has no such
    answer, so Connect never says that a mod works."""
    title = getattr(item, "title", "")
    if isinstance(title, str) and _STOPPED.search(title):
        return STOPPED, STOPPED_HINT
    if title_warning(title):
        return LABEL, HINT
    words = " ".join(str(getattr(item, name, "") or "") for name in ("summary", "description"))
    return (STOPPED, STOPPED_HINT) if _STOPPED.search(words) else None


def title_warning(title):
    """True when ``title`` carries one of WORDS as a whole word."""
    return isinstance(title, str) and _PATTERN.search(title) is not None
