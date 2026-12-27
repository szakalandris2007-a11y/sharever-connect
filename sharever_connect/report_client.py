"""The reports client for sharever.app's reports/* routes (docs/reports-contract.md; live since the server batch).

Connect turns it on by itself once the reports/role probe says the release is published (server_features); until
then a report is kept on this PC and Report a problem keeps its copy-and-save dialog. Every call is blocking: the
window runs them off the UI thread.

Pictures never travel in a JSON body. Each one asks reports/upload-url for a signed upload, then goes there with a
PUT that carries only the returned headers and Connect's name: the device credential never reaches the storage host, and only a
storage upload URL for the report pictures is accepted. Nothing here logs what a report says.
"""

import json
import logging
import re
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from urllib.parse import urlsplit

from .windows_version import windows_version

log = logging.getLogger("sharever_connect.report_client")

PATHS = ("reports/upload-url", "reports/create", "reports/mine", "reports/role", "reports/admin-list",
         "reports/admin-get", "reports/admin-status", "reports/admin-reply")
SERVER_STATUSES = ("new", "seen", "fixed", "closed")   # the admin's own words for a report's state
DOWNLOAD_PATH = "/storage/v1/object/sign/report-images/"
PICTURE_MAX = 4 * 1024 * 1024
REPLY_MAX = 2000
MAX_REPLY = 256 * 1024
UPLOAD_PATH = "/storage/v1/object/upload/sign/report-images/"
STATUS = {"new": "sent", "seen": "seen", "fixed": "fixed", "closed": "fixed"}
TIMEOUT = 20
PICTURE_TIMEOUT = 60      # a picture on its way up, and a report whose pictures sharever.app reads again
AGAIN_AFTER = 1.0         # seconds before a picture that broke off on the way is sent once more
USER_AGENT = "ShareverConnect"   # the guard before the storage answers 403 to Python's own name (26 Dec)
CREATE_BODY = 60 * 1024   # sharever.app takes 64 KiB for reports/create: room left for the JSON around it


class ReportsUnavailable(Exception):
    """A reports call didn't work; the words stay generic (the composer says the report is kept here)."""


def refusal_words(error):
    """What the log says of a storage that refused: the kind, the status and the storage's own short code ("403 1010",
    "400 InvalidSignature"), never an address or anything else of the answer."""
    words = [type(error).__name__, str(getattr(error, "code", "") or "")]
    try:
        said = error.read(2048).decode("utf-8", "replace") if isinstance(error, urllib.error.HTTPError) else ""
    except (OSError, ValueError):
        said = ""
    found = re.search(r"error code: (\d{3,5})\b", said) or re.search(r'"(?:error|code)"\s*:\s*"([A-Za-z_ ]{1,40})"', said)
    return " ".join(word for word in (*words, found.group(1) if found else "") if word)


def picture_type(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    return None


# The website's storage: Lovable serves it under its own name since December 2026. Only the first two were known, so
# every report with a picture failed (26 Dec).
STORAGE_HOSTS = (".supabase.co", ".supabase.in", ".lovable.cloud")


def upload_url_ok(url):
    """Only a storage upload URL for the report pictures: https, a storage host, the report-images bucket."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and not parts.username and not parts.password and parts.port in (None, 443)
            and host.endswith(STORAGE_HOSTS)
            and parts.path.startswith(UPLOAD_PATH) and ".." not in parts.path)


def picture_url_ok(url):
    """Only a signed storage URL for a report picture (an admin's viewer): https, a storage host, report-images."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and not parts.username and not parts.password and parts.port in (None, 443)
            and host.endswith(STORAGE_HOSTS)
            and parts.path.startswith(DOWNLOAD_PATH) and ".." not in parts.path)


def replies_of(raw):
    """[{at, text}] from sharever.app as ((time, text), ...), oldest first; anything malformed left out."""
    found = []
    for item in raw if isinstance(raw, list) else ():
        if isinstance(item, dict) and isinstance(item.get("text"), str) and item["text"].strip():
            found.append((timestamp(item.get("at")), item["text"].strip()[:REPLY_MAX]))
    return tuple(sorted(found)[:50])


def text_of(value, limit):
    return value[:limit] if isinstance(value, str) else ""


def os_words():
    try:
        return "Windows {0} ({1})".format(*windows_version())[:64]
    except Exception:
        return "Windows"


def timestamp(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def entry(raw):
    """A ReportSummary from sharever.app as reports.Entry fields, or None."""
    if not isinstance(raw, dict) or not isinstance(raw.get("reportId"), str):
        return None
    return {"report_id": raw["reportId"], "created": timestamp(raw.get("createdAt")),
            "title": str(raw.get("title") or "Report")[:80], "status": STATUS.get(raw.get("status"), "sent"),
            "pictures": max(0, min(5, int(raw.get("pictures") or 0))), "diagnostics": bool(raw.get("hasDiagnostics")),
            "replies": replies_of(raw.get("replies"))}


def admin_entry(raw):
    """A report in the admin's list: the summary with the server's own status word and who sent it."""
    found = entry(raw)
    if found is None:
        return None
    found["state"] = raw.get("status") if raw.get("status") in SERVER_STATUSES else "new"
    reporter = raw.get("reporter")
    if isinstance(reporter, dict):   # a display name only, never an id or an email
        reporter = reporter.get("displayName") or reporter.get("name")
    found["reporter"] = text_of(reporter, 60) or "A player"
    return found


class ReportsClient:
    """``send``, ``mine``, ``role`` and ``everyone`` as reports.Reports expects them. ``social`` is the
    SocialClient (its base URL, device token, opener and timeout); ``features`` gives the role the probe read."""

    def __init__(self, social, features=None, put=None, wait=time.sleep):
        self.social = social
        self.wait = wait
        self.features = features
        self.put = put or self._put

    def post(self, path, body, timeout=0):
        if path not in PATHS:
            raise ReportsUnavailable("invalid_request")
        try:
            token = self.social.token()
        except Exception:
            token = None
        if not isinstance(token, str) or not token:
            raise ReportsUnavailable("unauthorized")
        request = urllib.request.Request(
            self.social.base + path, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "Accept": "application/json",
                     "Authorization": f"Device {token}"})
        try:
            with self.social.opener(request, timeout=max(getattr(self.social, "timeout", TIMEOUT), timeout)) as response:
                raw = response.read(MAX_REPLY + 1)
        except urllib.error.HTTPError as error:
            log.info("%s %s", path, error.code)
            raise ReportsUnavailable({403: "forbidden", 404: "not_found", 409: "conflict", 413: "payload_too_large",
                                      429: "rate_limited"}.get(error.code, "server_error"))
        except (urllib.error.URLError, OSError, TimeoutError, ValueError):
            raise ReportsUnavailable("network") from None
        try:
            doc = json.loads(raw) if len(raw) <= MAX_REPLY else None
        except ValueError:
            doc = None
        if not isinstance(doc, dict) or doc.get("error"):
            raise ReportsUnavailable("bad_answer")
        log.info("%s ok", path)
        return doc

    @staticmethod
    def _put(url, data, headers):
        request = urllib.request.Request(url, data=data, method="PUT", headers={**headers, "User-Agent": USER_AGENT})
        opener = urllib.request.build_opener(urllib.request.HTTPSHandler())
        with opener.open(request, timeout=PICTURE_TIMEOUT) as response:
            if not 200 <= response.status < 300:
                raise ReportsUnavailable("upload")

    def upload(self, data):
        """One picture to the storage: its upload id. Tried once more when the way broke off, not when it was refused."""
        try:
            return self.upload_once(data)
        except ReportsUnavailable as error:
            if str(error) not in ("upload", "network", "server_error"):
                raise
        self.wait(AGAIN_AFTER)
        return self.upload_once(data)

    def upload_once(self, data):
        kind = picture_type(data)
        if kind is None:
            raise ReportsUnavailable("invalid_request")
        slot = self.post("reports/upload-url", {"contentType": kind, "bytes": len(data)})
        url, upload_id = slot.get("url"), slot.get("uploadId")
        headers = slot.get("headers") if isinstance(slot.get("headers"), dict) else {}
        if not isinstance(url, str) or not upload_url_ok(url) or not isinstance(upload_id, str):
            log.warning("A report picture's upload address was refused")
            raise ReportsUnavailable("bad_answer")
        # Only the returned headers, nothing that names the device or the account.
        headers = {str(k): str(v) for k, v in headers.items() if str(k).lower() not in ("authorization", "cookie")}
        headers.setdefault("Content-Type", kind)
        try:
            self.put(url, data, headers)
        except ReportsUnavailable:
            raise
        except Exception as error:
            log.warning("A report picture couldn't be uploaded (%s)", refusal_words(error))
            refused = isinstance(error, urllib.error.HTTPError) and error.code < 500
            raise ReportsUnavailable("refused" if refused else "upload") from None
        return upload_id

    def send(self, body):
        """reports.payload(...) to sharever.app; returns the report id. A picture that can't be uploaded never holds the
        words back: ``body["left_out"]`` says how many stayed here."""
        import base64
        uploads, body["left_out"] = [], 0
        for picture in (body.get("images") or ())[:5]:
            try:
                uploads.append(self.upload(base64.b64decode(picture)))
            except ReportsUnavailable as error:
                if str(error) in ("network", "unauthorized"):   # the words wouldn't get there either
                    raise
                body["left_out"] += 1
        request = {"clientReportId": str(uuid.uuid4()), "text": body["text"] or "Report",
                   "expected": body.get("expected") or "", "appVersion": str(body.get("appVersion") or "")[:32],
                   "os": os_words(), "uploads": uploads}
        if body.get("diagnostics"):
            request["diagnostics"] = body["diagnostics"]
            # Characters are capped already; text far from plain ASCII can still pass the server's byte limit.
            while len(json.dumps(request).encode("utf-8")) > CREATE_BODY and request["diagnostics"]:
                request["diagnostics"] = request["diagnostics"][:len(request["diagnostics"]) * 3 // 4]
            if not request["diagnostics"]:
                del request["diagnostics"]
        reply = self.create(request, body)
        report_id = reply.get("reportId")
        if not isinstance(report_id, str):
            raise ReportsUnavailable("bad_answer")
        return report_id

    def create(self, request, body):
        """reports/create. Asked again when no answer came (the same report's id: it is never there twice), and without
        the pictures when it is refused with them."""
        try:
            return self.post("reports/create", request, PICTURE_TIMEOUT if request["uploads"] else 0)
        except ReportsUnavailable as error:
            if str(error) not in ("network", "server_error") or not (request["uploads"] or str(error) == "network"):
                raise
            if str(error) == "server_error":
                log.warning("A report was refused with its pictures: sent without them")
                request["uploads"], body["left_out"] = [], len(body["images"])
        self.wait(AGAIN_AFTER)
        return self.post("reports/create", request)

    def mine(self):
        reply = self.post("reports/mine", {})
        return [item for item in (entry(raw) for raw in reply.get("reports") or ()) if item]

    def role(self):
        role = getattr(self.features, "role", None)
        if role in ("admin", "player"):
            return role   # the probe already asked: no second call
        return self.post("reports/role", {}).get("role")

    def everyone(self):
        reply = self.post("reports/admin-list", {})
        return [item for item in (entry(raw) for raw in reply.get("reports") or ()) if item]

    # The admin's reports (docs/reports-contract.md: admin-list, admin-get, admin-status, admin-reply) -------
    def admin_list(self, state=None, cursor=None):
        """One page of every player's reports: ([admin_entry], next cursor or None)."""
        body = {}
        if state in SERVER_STATUSES:
            body["status"] = state
        if isinstance(cursor, str) and cursor:
            body["cursor"] = cursor
        reply = self.post("reports/admin-list", body)
        items = [item for item in (admin_entry(raw) for raw in reply.get("reports") or ()) if item]
        following = reply.get("next")
        return items, following if isinstance(following, str) and following else None

    def admin_get(self, report_id):
        reply = self.post("reports/admin-get", {"reportId": report_id})
        found = admin_entry(reply)
        if found is None:
            raise ReportsUnavailable("bad_answer")
        diagnostics = reply.get("diagnostics")
        found.update({"text": text_of(reply.get("text"), 8000), "expected": text_of(reply.get("expected"), 2000),
                      "diagnostics": text_of(diagnostics, 200_000) if isinstance(diagnostics, str) else None,
                      "app_version": text_of(reply.get("appVersion"), 32), "os": text_of(reply.get("os"), 64),
                      "picture_urls": [url for url in (reply.get("pictureUrls") or ())[:5]
                                       if isinstance(url, str) and picture_url_ok(url)]})
        return found

    def admin_status(self, report_id, state):
        if state not in SERVER_STATUSES:
            raise ReportsUnavailable("invalid_request")
        self.post("reports/admin-status", {"reportId": report_id, "status": state})
        return True

    def admin_reply(self, report_id, text):
        text = (text or "").strip()
        if not 1 <= len(text) <= REPLY_MAX:
            raise ReportsUnavailable("invalid_request")
        self.post("reports/admin-reply", {"reportId": report_id, "text": text})
        return True

    @staticmethod
    def fetch_picture(url, opener=None):
        """A report picture from its signed URL (no device credential goes there): PNG or JPEG bytes."""
        if not picture_url_ok(url):
            raise ReportsUnavailable("invalid_request")
        request = urllib.request.Request(url, headers={"Accept": "image/png, image/jpeg", "User-Agent": USER_AGENT})
        opener = opener or urllib.request.build_opener(urllib.request.HTTPSHandler()).open
        try:
            with opener(request, timeout=TIMEOUT) as response:
                data = response.read(PICTURE_MAX + 1)
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as error:
            log.warning("A report picture couldn't be read (%s)", refusal_words(error))
            raise ReportsUnavailable("network") from None
        if len(data) > PICTURE_MAX or picture_type(data) is None:
            raise ReportsUnavailable("bad_answer")
        return data
