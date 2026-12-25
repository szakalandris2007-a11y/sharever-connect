"""Sign-in and account errors as the player sees them: a code (SV-AUTH-nnn), the words and the step offered.

The words come from the error registry (error_registry). sharever.app's error word (a SocialError's ``code``) and the
operation it happened in give one ``SignInError``. There is no "Something went wrong": anything unexpected says what
Connect was doing, with the operation id for support."""

from __future__ import annotations

from dataclasses import dataclass

from . import error_registry
from .account_service import operation_id
from .error_registry import NBH


@dataclass(frozen=True)
class SignInError:
    code: str            # "SV-AUTH-001"
    text: str            # the words, without the code
    action: str = ""     # the step offered ("Send a new code", "Try again", ...); "" for none
    op: str = ""         # the whole operation id, for an unexpected answer (Copy gives this one)
    field: str = ""      # "name", "email", "code", ... the field to mark

    def line(self):
        """The words with the code at the end, the code kept on one line."""
        if not self.code:   # Connect's own check before sending: the words say what to change, no code
            return self.text
        return f"{self.text} ({self.code.replace('-', NBH)})"


# The field each code marks (the words and the step offered come from the error registry).
FIELDS = {"SV-AUTH-007": "email", "SV-AUTH-013": "code", "SV-AUTH-014": "code", "SV-AUTH-016": "code",
          "SV-AUTH-040": "name", "SV-AUTH-041": "name", "SV-AUTH-044": "email"}


def _registry_words():
    """code: (words, action, field), from the registry; {minutes} and {op} are filled in error_for."""
    words = {}
    for code in error_registry.CODES:
        if code.startswith("SV-AUTH-"):
            row = error_registry.entry(code)
            text = " ".join(part for part in (row.title, row.body) if part)
            words[code] = (text, row.button, FIELDS.get(code, ""))
    return words


WORDS = _registry_words()

# sharever.app's error word -> code, the same in every operation.
CODES = {"network": "SV-AUTH-030", "server_error": "SV-AUTH-031", "tls": "SV-AUTH-032", "bad_answer": "SV-AUTH-033",
         "rate_limited": "SV-AUTH-003", "busy": "SV-AUTH-009", "too_many_accounts": "SV-AUTH-011",
         "invalid_email": "SV-AUTH-007", "email_in_use": "SV-AUTH-044", "mail_failed": "SV-AUTH-015",
         "wrong_code": "SV-AUTH-013", "code_expired": "SV-AUTH-014", "invalid_name": "SV-AUTH-041",
         "name_taken": "SV-AUTH-040", "limit_reached": "SV-AUTH-021", "unauthorized": "SV-AUTH-060",
         "invalid_grant": "SV-AUTH-020", "world_running": "SV-AUTH-052",
         "running_world": "SV-AUTH-050", "sign_out_unreachable": "SV-AUTH-051"}

# The same word means something else in these operations.
BY_OPERATION = {
    ("send_code", "rate_limited"): "SV-AUTH-004",
    ("profile", "conflict"): "SV-AUTH-040", ("profile", "invalid_request"): "SV-AUTH-041",
    ("add_pc", "wrong_code"): "SV-AUTH-016", ("add_pc", "invalid_request"): "SV-AUTH-016",
    ("pairing", "pairing_expired"): "SV-AUTH-022", ("pairing", "pairing_refused"): "SV-AUTH-023",
    ("pairing", "start_rate_limited"): "SV-AUTH-024", ("pairing", "save_failed"): "SV-AUTH-026",
}


def error_for(kind, operation="", op="", *, minutes=None):
    """The SignInError for ``kind`` in ``operation`` ("create", "send_code", "pairing", "profile", ...)."""
    code = BY_OPERATION.get((operation, kind)) or CODES.get(kind)
    if code is None:   # anything else while this PC waits for its key: it couldn't be set up
        code = "SV-AUTH-020" if operation == "pairing" else "SV-AUTH-033"
    text, action, field = WORDS[code]
    # An unexpected answer keeps its operation id for Details and a report.
    shows_op = code == "SV-AUTH-033"
    text = error_registry.fill(text, {"minutes": minutes if minutes is not None else 10})
    return SignInError(code, text, action, (op or operation_id()) if shows_op else "", field)
