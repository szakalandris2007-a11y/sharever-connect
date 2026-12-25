"""Whether sharever.app has published the reports, mods and INI-override release (server batch, 20 Dec).

One probe per app start (SocialClient.probe_features): a yes is kept for the session, a no or an unknown is
asked again on the next start (an unknown also after RETRY_S). Until it is a yes, Connect sends no INI override
fields in worlds/create or worlds/update (the live schema refuses them), and reports/* and mods/* are treated as
not there yet, quietly, with today's behaviour kept.

21 Dec: mods/* and roadmap/* have probes of their own (``routes``): reports/role answered 500 for a day, and that
turned the mod search and the per-mod settings off with it. A yes from mods/lookup is enough for the INI overrides
too: they shipped in the same release.
"""

import logging
import threading
import time

log = logging.getLogger("sharever_connect.server_features")

RETRY_S = 15 * 60
OVERRIDE_FIELDS = ("iniOverrides", "gameIniOverrides")


class RouteProbe:
    """One route's own yes/no, asked like the reports probe: a yes or a no is kept, an unknown asked again after
    RETRY_S, nothing kept while this PC isn't connected (None)."""

    def __init__(self, name, probe, clock):
        self.name, self.probe, self.clock = name, probe, clock
        self.state, self.asked_at = None, None

    def check(self):
        if self.state in ("yes", "no"):
            return self.state
        if self.state == "unknown" and self.clock() - self.asked_at < RETRY_S:
            return self.state
        try:
            state = self.probe()
        except Exception:   # noqa: BLE001 - a probe never breaks anything
            state = "unknown"
        if state is None:
            return None
        self.state, self.asked_at = (state if state in ("yes", "no") else "unknown"), self.clock()
        log.info("Server %s: %s", self.name, self.state)
        return self.state


class ServerFeatures:
    def __init__(self, probe, clock=time.monotonic, routes=None):
        self.probe, self.clock = probe, clock
        self.state, self.role, self.asked_at = None, None, None
        self.lock = threading.Lock()
        self.routes = {name: RouteProbe(name, fn, clock) for name, fn in (routes or {}).items()}

    def has(self, name):
        """True once ``name``'s own probe ("mods", "roadmap") said yes."""
        route = self.routes.get(name)
        return route is not None and route.state == "yes"

    @property
    def settled(self):
        """Nothing left to ask this start: every probe said yes or no."""
        return self.state in ("yes", "no") and all(r.state in ("yes", "no") for r in self.routes.values())

    def check(self):
        """Every probe that has no answer yet (blocking: off the UI thread). Returns the reports probe's state."""
        state = self.check_reports()
        with self.lock:
            for route in self.routes.values():
                route.check()
        return state

    def check_reports(self):
        """Ask once (or again after an unknown, RETRY_S later). Blocking: call it off the UI thread."""
        with self.lock:
            if self.state in ("yes", "no"):
                return self.state
            if self.state == "unknown" and self.clock() - self.asked_at < RETRY_S:
                return self.state
            try:
                state, role = self.probe()
            except Exception:   # noqa: BLE001 - a probe never breaks anything
                state, role = "unknown", None
            if state is None:
                # Not asked: the device wasn't connected yet (build15 asked at start, before the link was up,
                # and then waited 15 minutes). The next social call asks.
                return None
            self.state, self.role, self.asked_at = state, role, self.clock()
            log.info("Server release: %s", state)
            return state

    def ask_again(self):
        """Try again, pressed by the player: what got no answer is asked at the next ``check``, not RETRY_S later."""
        for asked in (self, *self.routes.values()):
            if asked.state == "unknown":
                asked.state = None

    @property
    def available(self):
        return self.state == "yes"

    @property
    def admin(self):
        """True only for a Sharever admin (the report inbox)."""
        return self.state == "yes" and self.role == "admin"

    @property
    def overrides(self):
        """The INI override fields are accepted: the reports probe or the mods probe said yes (one release)."""
        return self.available or self.has("mods")

    def outgoing(self, body):
        """``body`` without INI override fields unless the release is confirmed."""
        if self.overrides or not any(key in body for key in OVERRIDE_FIELDS):
            return body
        return {key: value for key, value in body.items() if key not in OVERRIDE_FIELDS}
