"""Sign-in errors as the player sees them: a code (SV-AUTH-nnn), the words and the step offered.

The codes are the sign-in plan's (rev 47); the words come from the error registry (error_registry). A kind from
account_auth (or from pairing) and the
operation it happened in give one ``SignInError``. There is no "Something went wrong":
anything unexpected says what Connect was doing, with the operation id for support."""

from __future__ import annotations

from dataclasses import dataclass

from . import error_registry
from .error_registry import NBH


@dataclass(frozen=True)
class SignInError:
    code: str            # "SV-AUTH-001"
    text: str            # the words, without the code
    action: str = ""     # the step offered ("Forgot password?", "Try again", ...); "" for none
    op: str = ""         # the whole operation id, for an unexpected answer (Copy gives this one)
    field: str = ""      # "email", "password", "new_password", "username", ... the field to mark

    def line(self):
        """The words with the code at the end, the code kept on one line."""
        if not self.code:   # Connect's own check before sending: the words say what to change, no code
            return self.text
        return f"{self.text} ({self.code.replace('-', NBH)})"


# The field each code marks (the words and the step offered come from the error registry).
FIELDS = {"SV-AUTH-001": "password", "SV-AUTH-005": "password", "SV-AUTH-006": "password", "SV-AUTH-007": "email",
          "SV-AUTH-008": "email", "SV-AUTH-013": "code", "SV-AUTH-014": "code", "SV-AUTH-040": "username",
          "SV-AUTH-041": "username", "SV-AUTH-042": "current_password", "SV-AUTH-043": "new_password",
          "SV-AUTH-044": "email"}


def _registry_words():
    """code: (words, action, field), from the registry; {minutes} and {op} are filled in error_for. The round-2
    code entry (SV-AUTH-013) is here too: its screens are behind their own flag."""
    words = {}
    for code in error_registry.CODES:
        if code.startswith("SV-AUTH-"):
            row = error_registry.entry(code, round_two=True)
            text = " ".join(part for part in (row.title, row.body) if part)
            words[code] = (text, row.button, FIELDS.get(code, ""))
    return words


WORDS = _registry_words()

# Kinds that mean the same in every operation.
CONNECTION = {"network": "SV-AUTH-030", "timeout": "SV-AUTH-030", "server_error": "SV-AUTH-031",
              "tls": "SV-AUTH-032", "bad_answer": "SV-AUTH-033", "redirect": "SV-AUTH-033"}

# kind -> code for the account calls (sign up, sign in, reset, change password, change e-mail).
ACCOUNT = {"invalid_credentials": "SV-AUTH-001", "email_not_confirmed": "SV-AUTH-002",
           "rate_limited": "SV-AUTH-003", "email_rate_limited": "SV-AUTH-004", "weak_password": "SV-AUTH-005",
           "leaked_password": "SV-AUTH-006", "invalid_email": "SV-AUTH-007", "user_exists": "SV-AUTH-008",
           "signup_disabled": "SV-AUTH-009", "suspended": "SV-AUTH-010"}

# The same kind means something else in these operations.
BY_OPERATION = {
    ("change_password", "invalid_credentials"): "SV-AUTH-042",
    ("change_password", "same_password"): "SV-AUTH-043",
    ("change_email", "user_exists"): "SV-AUTH-044",
    ("sign_out", "running_world"): "SV-AUTH-050",
    ("sign_out", "sign_out_unreachable"): "SV-AUTH-051",
}

# Linking this PC after signing in (rpc decide_pairing, pair/start, pair/redeem, saving the key).
PAIRING = {"device_limit": "SV-AUTH-021", "start_rate_limited": "SV-AUTH-024", "save_failed": "SV-AUTH-026",
           "rate_limited": "SV-AUTH-003"}


UNEXPECTED = ("SV-AUTH-033",)   # 020 keeps its id on the pairing (logged), as before


def error_for(kind, operation="", op="", *, min_password=8, minutes=None):
    """The SignInError for ``kind`` in ``operation`` ("sign_in", "sign_up", "pairing", ...)."""
    code = CONNECTION.get(kind)
    if code is None:
        code = BY_OPERATION.get((operation, kind))
    if code is None and operation == "pairing":
        code = PAIRING.get(kind, "SV-AUTH-020")   # anything else while linking: signed in, not linked
    if code is None:
        code = ACCOUNT.get(kind)
    if code is None:
        code = "SV-AUTH-020" if operation == "pairing" else "SV-AUTH-033"
    text, action, field = WORDS[code]
    # An unexpected answer keeps its operation id for Details and a report (registry v1, 15 Dec: 033 no
    # longer prints it in its words); a row that still has {op} shows it short.
    shows_op = "{op}" in text or code in UNEXPECTED
    if shows_op and not op:
        from .account_auth import operation_id
        op = operation_id()
    text = error_registry.fill(text, {"minutes": minutes if minutes is not None else 10,
                                      "op": error_registry.short_op(op)})
    return SignInError(code, text, action, op if shows_op else "", field)
