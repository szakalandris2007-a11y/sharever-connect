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


def title_warning(title):
    """True when ``title`` carries one of WORDS as a whole word."""
    return isinstance(title, str) and _PATTERN.search(title) is not None
