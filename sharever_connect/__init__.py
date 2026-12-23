"""Sharever Connect Windows companion."""

SITE_ORIGIN = "https://sharever.app"
CONNECT_API_BASE = f"{SITE_ORIGIN}/api/public/connect/v1/"
# The website pages Connect still opens (21 Dec web cleanup): /link approves a PC (its code prefilled) and has
# the account's own part after sign-in; /reset-password is where a password-reset e-mail lands.
LINK_PATH = "/link"
ACCOUNT_PATH = "/link?account=1"   # username and Delete account, on the website for now (in-app later)
RESET_REDIRECT = f"{SITE_ORIGIN}/reset-password"


def link_path(code=None):
    """/link with this PC's pairing code exactly as pair/start gave it ("ABCD-2345"), or plain /link."""
    from urllib.parse import quote
    return LINK_PATH + (f"?code={quote(code, safe='-')}" if code else "")
# The sharever.app page that explains how Sharever works in detail (Home's "How it works in detail"). Empty
# until that page exists: the link stays hidden while it is.
HOW_IT_WORKS_PATH = ""
