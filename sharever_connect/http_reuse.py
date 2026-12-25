"""One kept HTTPS connection for sharever.app's calls instead of a new one each time.

Every call used to open its own connection: a name lookup, TCP and TLS before the question itself, often longer than
the answer. ``KeepAlive`` is an ``opener`` for social.SocialClient with urllib's behaviour: an answer of 300 or more
raises HTTPError (a redirect is never followed: these calls carry the device token), anything else on the way
URLError. A call is never sent twice: a kept connection the other side has closed is noticed before it is used."""

import http.client
import io
import select
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from sharever_network.backend import open_without_redirects

IDLE_MAX = 45      # seconds an unused connection is kept
KEPT_MAX = 5         # as many as social_qt sends at once
ERROR_BODY = 65_536


class _Answer:
    def __init__(self, keeper, key, connection, response):
        self._keeper, self._key, self._connection, self._response = keeper, key, connection, response
        self.status = self.code = response.status
        self.headers = response.headers

    def read(self, amount=None):
        try:
            return self._response.read(amount)
        except http.client.HTTPException as error:   # cut off half way
            self._connection.close()
            raise urllib.error.URLError(error) from error

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        connection, self._connection = self._connection, None
        if connection is None:
            return
        if self._response.isclosed() and not self._response.will_close:
            self._keeper.keep(self._key, connection)
        else:
            connection.close()


class KeepAlive:
    def __init__(self, fallback=open_without_redirects, connect=http.client.HTTPSConnection, now=time.monotonic,
                 proxies=urllib.request.getproxies):
        self.fallback, self.connect, self.now, self.proxies = fallback, connect, now, proxies
        self.lock = threading.Lock()
        self.idle = []   # [(host, connection, kept at)]

    def keep(self, key, connection):
        with self.lock:
            self.idle.append((key, connection, self.now()))
            dropped, self.idle = self.idle[:-KEPT_MAX], self.idle[-KEPT_MAX:]
        for _key, old, _at in dropped:
            old.close()

    def take(self, key):
        """A kept connection to ``key`` that is still open, or None."""
        while True:
            with self.lock:
                found = next((item for item in reversed(self.idle) if item[0] == key), None)
                if found is None:
                    return None
                self.idle.remove(found)
            _key, connection, at = found
            if self.now() - at <= IDLE_MAX and connection.sock is not None and not _readable(connection.sock):
                return connection
            connection.close()   # too old, or the other side closed it (an end of stream waits to be read)

    def __call__(self, request, timeout=None):
        parts = urllib.parse.urlsplit(request.full_url)
        if parts.scheme != "https" or self.proxies().get("https"):
            return self.fallback(request, timeout=timeout)   # urllib knows how to go through a proxy
        connection = self.take(parts.netloc)
        try:
            if connection is None:
                connection = self.connect(parts.netloc, timeout=timeout)
            else:
                connection.sock.settimeout(timeout)
            headers = {name: value for name, value in request.header_items() if name.lower() != "connection"}
            connection.request(request.get_method(), parts.path + (f"?{parts.query}" if parts.query else ""),
                               body=request.data, headers=headers)
            response = connection.getresponse()
        except (OSError, http.client.HTTPException) as error:
            if connection is not None:
                connection.close()
            raise urllib.error.URLError(error) from error
        answer = _Answer(self, parts.netloc, connection, response)
        if response.status >= 300:
            try:
                with answer:
                    body = answer.read(ERROR_BODY)
            except OSError:
                body = b""
            raise urllib.error.HTTPError(request.full_url, response.status, response.reason, response.headers,
                                         io.BytesIO(body))
        return answer

    def close(self):
        with self.lock:
            idle, self.idle = self.idle, []
        for _key, connection, _at in idle:
            connection.close()


def _readable(sock):
    try:
        return bool(select.select([sock], [], [], 0)[0])
    except (OSError, ValueError):
        return True   # can't tell: not used again
