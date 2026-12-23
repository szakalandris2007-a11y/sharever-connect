"""Qt HTTPS transport with explicit timeouts, origin and response bounds."""

import math
import time

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

from . import CONNECT_API_BASE
from .device_protocol import CLAIM_RESPONSE_LIMIT, ProtocolError, Reply, decode_reply, encode_request

_REPLY_LIMIT = CLAIM_RESPONSE_LIMIT
_TIMEOUT_MS = 12_000


class DeviceQt(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.manager = QNetworkAccessManager(self)

    def warm_up(self):
        """Open the HTTPS connection to sharever.app ahead (name lookup, TCP and TLS on Qt's network thread),
        so the first heartbeat, sent once the window is built, doesn't wait for the handshake (startup)."""
        url = QUrl(CONNECT_API_BASE)
        if url.scheme() == "https" and url.host():
            self.manager.connectToHostEncrypted(url.host(), url.port(443))

    def after(self, seconds, callback):
        timer = QTimer(self)
        timer.setSingleShot(True)
        deadline = time.monotonic() + seconds

        def arm():
            remaining = deadline - time.monotonic()
            timer.start(min(2_000_000_000, max(0, math.ceil(remaining * 1000))))

        def fire():
            if time.monotonic() < deadline:
                arm()
            else:
                timer.deleteLater()
                callback()

        def cancel():
            timer.stop()
            timer.deleteLater()

        timer.timeout.connect(fire)
        arm()
        return cancel

    def request(self, endpoint, payload, token, callback):
        try:
            data = encode_request(endpoint, payload)
        except ProtocolError:
            return self.after(0, lambda: callback(Reply(error="protocol_error")))
        request = QNetworkRequest(QUrl(CONNECT_API_BASE + endpoint))
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/json")
        request.setRawHeader(b"Accept", b"application/json")
        request.setRawHeader(b"Cache-Control", b"no-store")
        attribute = QNetworkRequest.Attribute
        request.setAttribute(attribute.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
        request.setAttribute(attribute.CacheLoadControlAttribute, QNetworkRequest.CacheLoadControl.AlwaysNetwork)
        request.setAttribute(attribute.CacheSaveControlAttribute, False)
        request.setAttribute(attribute.CookieLoadControlAttribute, QNetworkRequest.LoadControl.Manual)
        request.setAttribute(attribute.CookieSaveControlAttribute, QNetworkRequest.LoadControl.Manual)
        request.setAttribute(attribute.AuthenticationReuseAttribute, QNetworkRequest.LoadControl.Manual)
        if token:
            request.setRawHeader(b"Authorization", b"Device " + token.encode("ascii"))

        reply = self.manager.post(request, data)
        reply.setReadBufferSize(64 * 1024)
        timer = QTimer(reply)
        timer.setSingleShot(True)
        raw = bytearray()
        canceled = False
        too_large = False

        def read():
            nonlocal too_large
            available = reply.bytesAvailable()
            if available > _REPLY_LIMIT - len(raw):
                too_large = True
                if reply.isRunning():
                    reply.abort()
            elif available:
                raw.extend(reply.read(available).data())

        def finished():
            timer.stop()
            try:
                if canceled:
                    return
                read()
                status = reply.attribute(attribute.HttpStatusCodeAttribute) or 0
                headers = {bytes(name).decode("latin-1").lower(): bytes(value).decode("latin-1")
                           for name, value in reply.rawHeaderPairs()}
                # HTTP status is still useful if Qt surfaced a content error as a network error.
                if too_large and status not in (401, 429):
                    result = Reply(status, error="protocol_error")
                elif status == 200 and reply.error() != reply.NetworkError.NoError:
                    result = Reply(status)
                else:
                    result = decode_reply(endpoint, status, headers, raw, time.time())
                callback(result)
            finally:
                raw.clear()
                reply.deleteLater()

        def cancel():
            nonlocal canceled
            canceled = True
            reply.abort()

        reply.readyRead.connect(read)
        reply.finished.connect(finished)
        timer.timeout.connect(reply.abort)
        timer.start(_TIMEOUT_MS)
        return cancel
