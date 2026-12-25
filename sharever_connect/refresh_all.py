"""The top bar's Refresh: one press reads once everything sharever.app sends this PC: the worlds, friends with
their requests, the crews, your profile, and on Mods the list that is open. It uses the reads the pages have, checks
the link (DeviceSession.check_now) and looks at the notifications again.

The site allows 30 calls a minute for each device. One run is about five, so one runs at a time and there is a rest
of REST_S between two; a press in the rest reads nothing and shows how the last one ended. After "too many requests"
nothing is sent until the pause is over. The worlds' mods are one more call for each world: read again at most every
MODS_S (a world whose mods changed is read again by its entry in the worlds list anyway).
"""

import logging
import time

from PySide6.QtCore import QObject

from .device_session import ConnectionState
from .friends_feed import BACKOFF_MAX
from .social import SocialError, message
from .views.common import MODS, WORLDS
from .views.refresh_feedback import IconRefreshFeedback

log = logging.getLogger(__name__)

REST_S = 10
MODS_S = 60
SIGNED_OUT = "Sign in to Sharever first."
NO_LINK = "Connect can’t reach Sharever right now. Check your internet connection. Connect tries again by itself."
SLOW_DOWN = "Too many requests at once. Try again in {left}."


class AppRefresh(QObject):
    def __init__(self, window, button, now=time.monotonic):
        super().__init__(button)
        self.window, self.now = window, now
        self.feedback = IconRefreshFeedback(button, failed=self.say_failure, code="L01")
        self.run = 0             # each press that reads has its own number: a late answer of an older one is dropped
        self.pending = set()     # what this run still waits for
        self.errors = []         # its failures' words, in the order they came
        self.rest_until = 0.0
        self.paused_until = 0.0  # after "too many requests"
        self.mods_at = None      # when every world's mods were last read again
        self.follows = {}        # name -> (signal, slot) joined for this run

    # What stands in the way ------------------------------------------------------------------------
    def missing(self):
        """What is missing before anything can be read, in words, or ""."""
        window = self.window
        social = getattr(window.ctx, "social", None)
        connection = getattr(getattr(window, "device_session", None), "connection", None)
        if connection is not None and connection.state is ConnectionState.LOST:
            return NO_LINK
        if social is None or getattr(social, "client", None) is None or not social.linked:
            return SIGNED_OUT
        return social.gate()

    def pause_left(self):
        feed = getattr(self.window.ctx, "friends", None)
        waits = feed.backing_off() if feed is not None else 0
        return max(waits, self.paused_until - self.now(), 0)

    # A press ---------------------------------------------------------------------------------------
    def press(self):
        """True when it reads."""
        feedback = self.feedback
        if feedback.running:
            return False
        said = self.missing()
        if said:
            self.tell("Nothing to refresh yet" if said == SIGNED_OUT else "Couldn’t refresh", said)
            return False
        left = self.pause_left()
        if left > 0:
            self.tell("Couldn’t refresh", SLOW_DOWN.format(
                left="a minute" if left > 50 else f"{max(1, round(left))} seconds"))
            return False
        if self.now() < self.rest_until:
            feedback.again(*feedback.last)
            return False
        return feedback.start(self.read)

    def read(self):
        self.run += 1
        self.unfollow()
        self.pending, self.errors = {"start"}, []   # "start": nothing ends before everything was asked for
        window, ctx = self.window, self.window.ctx
        check = getattr(getattr(window, "device_session", None), "check_now", None)
        if callable(check):
            check()
        self.read_worlds()
        feed = getattr(ctx, "friends", None)
        if feed is not None:
            self.pending.add("friends")
            if not feed.refresh(self.ender("friends")):
                self.end("friends", SocialError("network"))
            if feed.parity:
                self.pending.add("profile")
                feed.load_profile(self.ender("profile"))
        self.read_lists()
        self.end("start")
        return True

    def read_worlds(self):
        web = getattr(self.window.views[WORLDS], "web", None)
        if web is None:
            return
        mods = getattr(self.window.ctx, "client_mods", None)
        if callable(getattr(mods, "forget", None)) and (self.mods_at is None or self.now() - self.mods_at >= MODS_S):
            self.mods_at = self.now()
            mods.forget()
        slow = message(SocialError("rate_limited"))
        self.follow("worlds", web, web.load, lambda: web.loading,
                    lambda: SocialError("rate_limited") if web.error == slow else web.error)

    def read_lists(self):
        """On Mods, the open tab's lists too: what is on screen is what Refresh is pressed for."""
        view = self.window.views[MODS]
        model = getattr(view, "model", None)
        if self.window.stack.currentIndex() != MODS or model is None or not model.live:
            return
        scope = view.tab
        if scope in ("mine", "following"):
            self.follow("lists", model, lambda: model.load(scope), lambda: scope in model.loading,
                        lambda: SocialError("rate_limited") if model.error_codes.get(scope) == "rate_limited"
                        else model.errors.get(scope))
        elif scope == "community" and getattr(view, "community", None) is not None:
            public = view.community.model
            self.follow("lists", public, public.load, lambda: public.loading, lambda: public.error)

    # Its parts -------------------------------------------------------------------------------------
    def follow(self, name, source, load, loading, error):
        """``load()`` a model that says ``changed`` and is ``loading()`` meanwhile; one on its way is waited for."""
        self.pending.add(name)
        run = self.run

        def look(*_):
            if run == self.run and name in self.pending and not loading():
                self.end(name, error())

        source.changed.connect(look)
        self.follows[name] = (source.changed, look)
        if not load() and not loading() and name in self.pending:
            self.end(name, SocialError("network"))

    def ender(self, name):
        run = self.run
        return lambda error=None: self.end(name, error) if run == self.run else None

    def end(self, name, error=None):
        if name not in self.pending:
            return
        self.pending.discard(name)
        if error:
            if getattr(error, "code", None) == "rate_limited":
                self.paused_until = self.now() + BACKOFF_MAX
            words = error if isinstance(error, str) else message(error, "refresh")
            if words not in self.errors:
                self.errors.append(words)
            log.info("Refresh: %s couldn't be read (%s)", name, getattr(error, "code", "error"))
        if self.pending:
            return
        self.unfollow()
        notifier = getattr(self.window.ctx, "notifier", None)
        if notifier is not None:
            notifier.check()
        self.rest_until = self.now() + REST_S
        self.feedback.finish(self.errors[0] if self.errors else None)

    def unfollow(self):
        for signal, slot in self.follows.values():
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):   # the model went, or it was never joined
                pass
        self.follows = {}

    # Words -----------------------------------------------------------------------------------------
    def say_failure(self, words):
        self.run += 1   # given up on (no answer for a minute), or over: a late answer changes nothing
        self.pending = set()
        self.unfollow()
        title, _, detail = words.partition(": ")
        self.tell(title, detail or "Try again in a moment.")

    def tell(self, title, detail):
        """On screen, not in the bell: it answers a press."""
        self.window.toasts.show(title, detail, "warning")
