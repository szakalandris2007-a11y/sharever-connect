"""Checks sharever.app for a newer Connect, downloads it on request and hands it to Windows Installer.

States: "none" (no newer version known), "available", "downloading", "ready" (verified file on disk),
"failed" (with ``problem``). Nothing downloads or installs until the user asks.
"""

import logging
import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

from .device_protocol import AGENT_VERSION
from .updates import MANIFEST_LIMIT, UPDATE_URL, UpdateError, file_matches, last_install, newer, parse_manifest
from .views.feed import fetching_allowed

CHECK_SECONDS = 6 * 3600
FIRST_CHECK_MS = 15_000
TIMEOUT_MS = 10_000
DOWNLOAD_STALL_MS = 60_000

log = logging.getLogger("sharever_connect.update")


def what_went_wrong(reply):
    """For the log: Qt's name of a failed answer and the site's own number, never the address."""
    from PySide6.QtNetwork import QNetworkRequest

    status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    return f"{reply.error().name}, HTTP {status}" if status else reply.error().name


class UpdateModel(QObject):
    changed = Signal()

    def __init__(self, folder=None, parent=None, *, fetch=None, current=AGENT_VERSION):
        super().__init__(parent)
        self.folder = Path(folder) if folder else None
        self.current = current
        self.fetch_enabled = fetching_allowed() if fetch is None else fetch
        self.update = None
        self.state = "none"
        self.problem = ""
        self.progress = 0.0
        self.file = None
        self.manager = None
        self.reply = None
        self.download = None
        self.part = None
        self.received = 0
        self.last_check = 0.0
        # The last check's outcome while no newer version is known, for Settings → About:
        # "" (not checked yet), "checking", "current", "unpublished" (no update file on sharever.app yet)
        # or "failed" (with ``check_problem``).
        self.checked = ""
        self.check_problem = ""
        self.tidy()
        self.timer = QTimer(self)
        self.timer.setInterval(CHECK_SECONDS * 1000)
        self.timer.timeout.connect(self.check)
        if self.fetch_enabled:
            self.timer.start()
            QTimer.singleShot(FIRST_CHECK_MS, self, self.check)

    # Housekeeping ----------------------------------------------------------------------------
    def tidy(self):
        """Delete downloads for this version or older: they were installed or are out of date."""
        if self.folder is None or not self.folder.is_dir():
            return
        last_install(self.folder)
        for path in self.folder.glob("Sharever-Connect-Setup-x64-*.msi*"):
            version = path.name[len("Sharever-Connect-Setup-x64-"):].split(".msi")[0]
            if path.suffix == ".part" or not newer(version, self.current):
                try:
                    path.unlink()
                except OSError:
                    pass

    def _set(self, state, problem=""):
        self.state, self.problem = state, problem
        self.changed.emit()

    def _manager(self):
        if self.manager is None:
            from PySide6.QtNetwork import QNetworkAccessManager

            self.manager = QNetworkAccessManager(self)
        return self.manager

    def _request(self, url, timeout):
        from PySide6.QtNetwork import QNetworkRequest

        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(timeout)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        return request

    # Checking --------------------------------------------------------------------------------
    def check(self):
        if not self.fetch_enabled or self.reply is not None or self.state in ("downloading", "ready"):
            return False
        self.last_check = time.monotonic()
        request = self._request(UPDATE_URL, TIMEOUT_MS)
        request.setRawHeader(b"Accept", b"application/json")
        self.reply = self._manager().get(request)
        self.reply.finished.connect(self._checked)
        self._checked_as("checking")
        return True

    def _checked_as(self, outcome, problem=""):
        if (outcome, problem) != (self.checked, self.check_problem):
            self.checked, self.check_problem = outcome, problem
            self.changed.emit()

    def _checked(self):
        reply, self.reply = self.reply, None
        if reply is None:
            return
        try:
            from PySide6.QtNetwork import QNetworkReply

            error = reply.error()
            if error != QNetworkReply.NetworkError.NoError:
                log.warning("The check for a newer Connect failed (%s)", what_went_wrong(reply))
            if error == QNetworkReply.NetworkError.NoError:
                self.accept(bytes(reply.read(MANIFEST_LIMIT + 1)))
            elif error == QNetworkReply.NetworkError.ContentNotFoundError:
                self._checked_as("unpublished")
            elif error in (QNetworkReply.NetworkError.TimeoutError, QNetworkReply.NetworkError.OperationCanceledError):
                self._checked_as("failed", "Sharever didn’t answer in time")
            elif error in (QNetworkReply.NetworkError.HostNotFoundError,
                           QNetworkReply.NetworkError.ConnectionRefusedError,
                           QNetworkReply.NetworkError.TemporaryNetworkFailureError,
                           QNetworkReply.NetworkError.NetworkSessionFailedError):
                self._checked_as("failed", "no connection to Sharever")
            else:
                self._checked_as("failed", "Sharever answered with an error")
        finally:
            reply.deleteLater()

    def accept(self, data):
        """Use a manifest (raw bytes). Returns True when it offers a newer, signed Connect."""
        try:
            update = parse_manifest(data)
        except UpdateError as error:
            log.warning("The update information wasn't accepted: %s", error)
            self._checked_as("failed", "the update information wasn’t signed by Sharever")
            return False
        log.info("Checked for a newer Connect: %s is the newest", update.version)
        if not newer(update.version, self.current):
            self._checked_as("current")
            return False
        self.checked, self.check_problem = "current", ""
        if update != self.update:
            self.update, self.progress = update, 0.0
            ready = self.folder / update.file_name if self.folder else None
            if ready is not None and file_matches(ready, update):
                self.file = ready
                self._set("ready")
            else:
                self._set("available")
        return True

    # Downloading -----------------------------------------------------------------------------
    def start_download(self):
        update = self.update
        if update is None or self.state in ("downloading", "ready") or self.folder is None:
            return False
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.part = (self.folder / (update.file_name + ".part")).open("wb")
        except OSError as error:
            log.warning("The update couldn't be saved (%s, %s)", type(error).__name__, error.errno)
            self._set("failed", "Connect couldn’t save the update. Check that your drive has free space.")
            return False
        self.received, self.progress, self.cancelled = 0, 0.0, False
        self.download = self._manager().get(self._request(update.url, DOWNLOAD_STALL_MS))
        self.download.readyRead.connect(self._receive)
        self.download.downloadProgress.connect(self._progress)
        self.download.finished.connect(self._downloaded)
        self._set("downloading")
        return True

    def _receive(self):
        reply = self.download
        if reply is None or self.part is None:
            return
        data = bytes(reply.readAll())
        self.received += len(data)
        if self.received > self.update.size:
            reply.abort()
            return
        try:
            self.part.write(data)
        except OSError as error:
            log.warning("The update couldn't be saved (%s, %s)", type(error).__name__, error.errno)
            reply.abort()

    def _progress(self, received, total):
        if self.update is not None and self.update.size:
            self.progress = min(1.0, received / self.update.size)
            self.changed.emit()

    def _close_part(self):
        if self.part is not None:
            try:
                self.part.close()
            except OSError:
                pass
            self.part = None

    def _downloaded(self):
        reply, self.download = self.download, None
        if reply is None:
            return
        update = self.update
        part = self.folder / (update.file_name + ".part")
        final = self.folder / update.file_name
        try:
            from PySide6.QtNetwork import QNetworkReply

            self._receive()
            ok = reply.error() == QNetworkReply.NetworkError.NoError
            stopped = "" if ok else what_went_wrong(reply)
        finally:
            reply.deleteLater()
            self._close_part()
        if ok and file_matches(part, update):
            try:
                part.replace(final)
            except OSError as error:
                ok, stopped = False, f"{type(error).__name__}, {error.errno}"
            else:
                self.file, self.progress = final, 1.0
                self._set("ready")
                return
        try:
            part.unlink()
        except OSError:
            pass
        if getattr(self, "cancelled", False):   # the user's Cancel: back to offering it, nothing went wrong
            self.cancelled, self.progress = False, 0.0
            self._set("available")
            return
        log.warning("The update download failed (%s)", stopped or "not the published file")
        if ok:   # it arrived whole but its size or SHA-256 isn't what the signed manifest says
            self._set("failed", "The download didn’t match what Sharever published, so Connect didn’t keep it. Try "
                                "again in a moment.")
        else:
            self._set("failed", "The update download stopped. Check your internet connection and try again.")

    def cancel(self):
        if self.download is not None:
            self.cancelled = True
            self.download.abort()

    def close(self):
        self.timer.stop()
        for reply in (self.reply, self.download):
            if reply is not None:
                reply.abort()
        self._close_part()

    @property
    def version(self):
        return self.update.version if self.update else None

    def summary(self):
        """(title, detail) for Settings → About."""
        if self.update is None:
            detail = {
                "checking": "Checking for updates…",
                "current": "You’re up to date.",
                "unpublished": "No update published yet. You have the newest version.",
                "failed": f"Couldn’t check for updates: {self.check_problem}. Try again in a moment.",
            }.get(self.checked, "Free and community-driven · Windows")
            return f"Sharever Connect {self.current}", detail
        title = f"Sharever Connect {self.update.version} is available"
        if self.state == "downloading":
            return title, f"Downloading… {int(self.progress * 100)}%"
        if self.state == "ready":
            return title, "Ready. Connect closes, installs it and opens again."
        if self.state == "failed":
            return title, self.problem
        return title, f"You have {self.current}. " + (self.update.notes or "Your link and settings stay as they are.")

