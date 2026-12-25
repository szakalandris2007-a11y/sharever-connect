"""Sharever Connect Windows companion."""

import tempfile

# When Windows refuses to write into a folder, Python takes it for "that name is taken" and tries 2,147,483,647 others:
# Connect hung for good. A hundred random names are plenty, and then the refusal comes out as the OSError it is.
tempfile.TMP_MAX = 100

SITE_ORIGIN = "https://sharever.app"
CONNECT_API_BASE = f"{SITE_ORIGIN}/api/public/connect/v1/"
# The website page Connect still opens: /link approves a PC with its code prefilled (Google, for older accounts).
LINK_PATH = "/link"
ACCOUNT_PATH = LINK_PATH + "?account=1"   # delete the account there, until the app itself can


def link_path(code=None):
    """/link with this PC's pairing code exactly as pair/start gave it ("ABCD-2345"), or plain /link."""
    from urllib.parse import quote
    return LINK_PATH + (f"?code={quote(code, safe='-')}" if code else "")
# The sharever.app page that explains how Sharever works in detail (Home's "How it works in detail"). Empty
# until that page exists: the link stays hidden while it is.
HOW_IT_WORKS_PATH = ""
