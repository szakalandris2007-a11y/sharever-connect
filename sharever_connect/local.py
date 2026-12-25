"""Per-user preferences and deliberately allowlisted diagnostic events."""

import json
import re
import logging
import os
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tempfile import NamedTemporaryFile


@dataclass(frozen=True)
class Paths:
    root: Path

    @classmethod
    def for_user(cls):
        return cls(Path(os.environ["LOCALAPPDATA"]) / "Sharever" / "Connect")

    @property
    def state(self):
        return self.root / "state"

    @property
    def logs(self):
        return self.root / "logs"

    @property
    def runtime(self):
        return self.root / "runtime"

    def create(self):
        for folder in (self.state, self.logs, self.runtime):
            folder.mkdir(parents=True, exist_ok=True)


AUTO_STOP_CHOICES = (15, 30, 60, 120)
NEWS_ID = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")   # the feed's id format (views/feed.py)
NEWS_LIMIT = 200
# World pictures (round 2, step 9): the emblems a world can wear, and how many worlds are remembered.
PICTURE_NAMES = ("rex", "bronto", "para", "raptor", "mega")
PICTURES_LIMIT = 100
PICTURE_KEY_MAX = 200
HIDDEN_NOTICED_LIMIT = 20   # the newest hides kept (about 1.3 KB of the 16 KB preferences file)
HIDDEN_NOTICED_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}@[0-9A-Za-z:.+\-]{1,40}")


@dataclass(frozen=True)
class Preferences:
    reduce_motion: bool = False
    keep_in_tray: bool = True
    # Notifications, setup progress and auto-stop (until 0.3.0 these lived in connect-ui.json).
    notifications: bool = True
    notify_players: bool = True
    guide_step: int = 0               # index into the setup guide's steps
    guide_closed: bool = False        # finished or skipped: don't open the guide on launch again
    setup_hidden: bool = False        # the Home "Get set up" card was hidden
    ready_done: bool = False          # Home's "Get ready to play" was finished once: it never comes back
    welcomed: bool = False
    # The Sharever tour (views/tour.py, build13 plan): where it was left, finished once, offered once on launch.
    tour_step: int = 0
    tour_done: bool = False
    tour_offered: bool = False
    backup_offered: bool = False      # the backup e-mail was offered once, when there was a world to lose
    folded_crews: tuple = ()          # Friends → Crews: the crews folded shut on this PC (build13 plan)
    folded_games: tuple = ()          # Games: the game cards folded shut on this PC (the owner, 21 Dec)
    roadmap_folded: bool = False      # Home's What's coming folded shut on this PC (the owner, 22 Dec)
    last_world: str | None = None     # the world's name that last ran here, for Home's "Welcome back"
    invited: bool = False             # copied an invite, or a friend has played on a world here
    hosted: bool = False              # a world has been hosted from this PC
    auto_stop: bool = False
    auto_stop_minutes: int = 30
    idle_world: str | None = None     # world key that has had nobody playing since idle_since (epoch seconds)
    idle_since: float | None = None
    auto_shutdown_pc: bool = False    # after an idle auto-stop: shut this PC down (power.py, HostingJobs)
    server_window: bool = False       # start ARK with its window shown instead of hidden (0.4.8)
    sidebar_collapsed: bool = False   # the sidebar shows icons only (build13, the owner), kept across restarts
    # "Keep running when the lid is closed while hosting" (keep_awake.LidWhileHosting): "ask" until the
    # player answered the one-time tip, then "yes" or "no". lid_restore holds the plan's own (AC, DC) lid
    # action while Connect changed it, so it comes back even after a crash.
    lid_while_hosting: str = "ask"
    lid_restore: tuple | None = None
    # News (until 0.3.0 in connect-news.json): ids opened on the News page, and ids ever loaded.
    # news_known is None until a feed was first seen; that first feed is a baseline with no "What's new".
    news_seen: tuple = ()
    news_known: tuple | None = None
    # "Later" on the update popup for this version: not asked again for it (Settings still offers it).
    update_later: str | None = None
    # Holiday messages on Home (views/holiday.py): shown at all, and the seasons closed ("teaser-2026").
    holiday_messages: bool = True
    holiday_dismissed: tuple = ()
    # Settings → App → "Try the new title bar" (Mossort step 5): Connect's top bar as the window's title bar,
    # from the next start. Off until it has passed the manual checklist (docs/title-bar-checklist.md).
    custom_title_bar: bool = False
    # World pictures chosen on this PC (world id -> emblem name); a world without an entry wears the rex.
    world_pictures: dict = field(default_factory=dict)
    # Mods Community (22 Dec): "<list id>@<hidden at>" for each hide of your public lists already announced, so
    # a list hidden after reports gets its notice once per hide, not on every refresh.
    mods_hidden_noticed: tuple = ()


DEFAULTS = asdict(Preferences())


def news_ids(ids):
    """``ids`` as stored: sorted, unique, at most NEWS_LIMIT."""
    return tuple(sorted(set(ids)))[-NEWS_LIMIT:]


def valid_preference(key, value):
    if key not in DEFAULTS:
        return False
    if key == "auto_stop_minutes":
        return type(value) is int and value in AUTO_STOP_CHOICES
    if key == "guide_step":
        return type(value) is int and 0 <= value < 32
    if key == "tour_step":
        return type(value) is int and 0 <= value < 64
    if key in ("folded_crews", "folded_games"):
        return type(value) in (list, tuple) and len(value) <= 100 and all(
            type(item) is str and 0 < len(item) <= 100 for item in value)
    if key == "last_world":
        return value is None or (type(value) is str and 0 < len(value) <= 80)
    if key == "idle_world":
        return value is None or (type(value) is str and 0 < len(value) <= 200)
    if key == "update_later":
        return value is None or (type(value) is str and re.fullmatch(r"[0-9]{1,4}(\.[0-9]{1,4}){2}", value) is not None)
    if key == "idle_since":
        return value is None or (type(value) in (int, float) and value > 0)
    if key == "lid_while_hosting":
        return value in ("ask", "yes", "no")
    if key == "lid_restore":
        return value is None or (type(value) in (list, tuple) and len(value) == 2
                                 and all(type(item) is int and 0 <= item <= 3 for item in value))
    if key == "holiday_dismissed":
        return type(value) in (list, tuple) and len(value) <= 40 and all(
            type(item) is str and re.fullmatch(r"[a-z]{3,12}-[0-9]{4}", item) for item in value)
    if key == "mods_hidden_noticed":
        return type(value) in (list, tuple) and len(value) <= HIDDEN_NOTICED_LIMIT and all(
            type(item) is str and HIDDEN_NOTICED_ID.fullmatch(item) for item in value)
    if key == "world_pictures":
        return (type(value) is dict and len(value) <= PICTURES_LIMIT
                and all(type(world) is str and 0 < len(world) <= PICTURE_KEY_MAX and name in PICTURE_NAMES
                        for world, name in value.items()))
    if key in ("news_seen", "news_known"):
        return (value is None and key == "news_known") or (
            type(value) in (list, tuple) and len(value) <= NEWS_LIMIT
            and all(type(item) is str and NEWS_ID.fullmatch(item) for item in value))
    return type(value) is type(DEFAULTS[key])


class StateError(Exception):
    pass


class PreferencesStore:
    """preferences.json: a strict, versioned document written atomically.

    Connect 0.2.x kept notification, setup-guide and auto-stop values in connect-ui.json next to
    this file, and News read state in connect-news.json. load() moves them in once: values the
    preferences document doesn't have yet are taken from the old files, the merged document is saved,
    and only then are the old files removed. An old file that can't be read is left alone; one that
    can be read but holds nothing valid is dropped.
    """

    VERSION = 1
    LEGACY_UI = "connect-ui.json"
    LEGACY_NEWS = "connect-news.json"

    def __init__(self, path: Path):
        self.path = path

    @property
    def legacy_path(self):
        return self.path.with_name(self.LEGACY_UI)

    @property
    def legacy_news_path(self):
        return self.path.with_name(self.LEGACY_NEWS)

    def load(self):
        stored = self._read()
        values = {**DEFAULTS, **stored}
        found = []
        for path, legacy in ((self.legacy_path, self._read_legacy()), (self.legacy_news_path, self._read_news())):
            if legacy is not None:
                values.update({key: value for key, value in legacy.items() if key not in stored})
                found.append(path)
        preferences = Preferences(**values)
        if found:
            try:
                self.save(preferences)
                for path in found:
                    path.unlink(missing_ok=True)
            except (OSError, StateError):
                pass  # the old files stay and are read again next time
        return preferences

    def _read(self):
        try:
            with self.path.open("rb") as source:
                data = source.read(16_385)
        except FileNotFoundError:
            return {}
        except OSError as error:
            raise StateError from error
        try:
            if len(data) > 16_384:
                raise ValueError
            doc = json.loads(data)
            if type(doc) is not dict or type(doc.get("version")) is not int or doc["version"] != self.VERSION:
                raise ValueError
            values = doc["preferences"]
            if type(values) is not dict:
                raise ValueError
            known = {key: value for key, value in values.items() if key in DEFAULTS}
            if not all(valid_preference(key, value) for key, value in known.items()):
                raise ValueError
            return {key: news_ids(value) if key.startswith("news_") and value is not None
                    else tuple(value) if key in ("holiday_dismissed", "folded_crews", "folded_games",
                                                 "mods_hidden_noticed") or (key == "lid_restore"
                                                                        and value is not None)
                    else value
                    for key, value in known.items()}
        except (ValueError, KeyError) as error:
            raise StateError from error

    def _read_legacy(self):
        """Valid values from connect-ui.json, {} when it holds none, None when there is no readable file."""
        try:
            with self.legacy_path.open("rb") as source:
                data = source.read(16_385)
        except OSError:
            return None
        try:
            doc = json.loads(data)
        except ValueError:
            return {}
        if type(doc) is not dict or doc.get("version") != 1 or type(doc.get("values")) is not dict:
            return {}
        return {key: value for key, value in doc["values"].items()
                if key not in ("reduce_motion", "keep_in_tray") and valid_preference(key, value)}

    def _read_news(self):
        """News state from connect-news.json, {} when it holds none, None when there is no readable file."""
        try:
            with self.legacy_news_path.open("rb") as source:
                data = source.read(64 * 1024)
        except OSError:
            return None
        try:
            doc = json.loads(data)
        except ValueError:
            return {}
        if type(doc) is not dict or doc.get("version") != 1:
            return {}
        values = {}
        for key, name in (("news_seen", "seen"), ("news_known", "known")):
            items = doc.get(name, [])
            if type(items) is list:
                values[key] = news_ids(item for item in items if type(item) is str and NEWS_ID.fullmatch(item))
        return values

    def save(self, preferences: Preferences):
        temp_path = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as pending:
                temp_path = Path(pending.name)
                pending.write(json.dumps({"version": self.VERSION, "preferences": asdict(preferences)}).encode("utf-8"))
                pending.flush()
                os.fsync(pending.fileno())
            temp_path.replace(self.path)
        except OSError as error:
            raise StateError from error
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


class Event(Enum):
    STARTED = "app_started"
    ACTIVATED = "app_activated"
    TRAY = "window_hidden_to_tray"
    EXIT = "app_exit"
    STATE_READ_FAILED = "preferences_read_failed"
    STATE_WRITE_FAILED = "preferences_write_failed"
    WEB_OPEN_FAILED = "web_open_failed"
    HOST_STATUS_UNAVAILABLE = "host_status_unavailable"
    DEVICE_WAITING = "device_waiting"
    DEVICE_CONNECTED = "device_connected"
    DEVICE_LOST = "device_connection_lost"
    DEVICE_RECONNECT = "device_reconnect_required"
    ARK_JOIN = "ark_join"
    CREW_WORLDS_FAILED = "crew_worlds_failed"
    NETWORK_BACKEND = "network_backend"     # sharever.app's answer for a world on Sharever Network changed
    ARK_LAUNCH = "ark_launch"               # how Connect started ARK: known switches and window/power state
    RESET = "connect_reset"                 # Reset Connect state / Reset status, with its code (X00–X11)

# Codes sharever_network.BackendError uses, plus "bad_answer" for a reply Connect couldn't read.
NETWORK_CODES = ("ok", "unauthorized", "forbidden", "not_running", "world_not_running", "not_announced", "key_in_use",
                 "rate_limited",
                 "invalid_request", "server_error", "network", "backend")
RESET_CODES = ("X00", "X01", "X10", "X11")
CREW_ERROR_CODES = ("unauthorized", "forbidden", "rate_limited", "invalid_request", "server_error", "network",
                    "not_supported", "bad_answer", "unknown")


class Diagnostics:
    """Events have no free-text fields, identifiers, paths, or exception messages."""

    def __init__(self, file: Path):
        self.sink = RotatingFileHandler(file, maxBytes=256 * 1024, backupCount=2, encoding="utf-8")

    def record(self, event: Event, *, join_attempt=None, join_stage=None, code=None, status=None, role=None,
               launch=None):
        if not isinstance(event, Event):
            raise TypeError("Diagnostics require an allowlisted event")
        data = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "event": event.value,
        }
        if event is Event.ARK_JOIN:
            from uuid import UUID

            from .ark_join import JoinStage

            if not isinstance(join_attempt, UUID) or not isinstance(join_stage, JoinStage):
                raise TypeError("ARK join diagnostics require an attempt and an allowlisted stage")
            data.update(attempt=join_attempt.hex, stage=join_stage.value[0])
        if event is Event.NETWORK_BACKEND:
            # Only an allowlisted code ("ok" once it works again) and the role: no world ids, no names.
            data.update(code=code if code in NETWORK_CODES else "unknown",
                        role=role if role in ("host", "guest") else None)
        if event is Event.ARK_LAUNCH:
            # Built by ark_hosting.launch_report: allowlisted switches and booleans only.
            launch = launch if isinstance(launch, dict) else {}
            switches = launch.get("switches")
            data.update(switches=[s for s in switches if isinstance(s, str) and s.startswith("-") and len(s) <= 48][:32]
                        if isinstance(switches, list) else [],
                        **{key: launch.get(key) is True for key in ("battleye", "unthrottled", "priority_normal")},
                        window="shown" if launch.get("window") in ("shown", "minimized") else "hidden")
        if event is Event.RESET:
            data.update(code=code if code in RESET_CODES else "unknown")
        if event is Event.CREW_WORLDS_FAILED:
            # Only an allowlisted code and the HTTP status: never the reply's text.
            data.update(code=code if code in CREW_ERROR_CODES else "unknown",
                        status=status if type(status) is int and 100 <= status <= 599 else None)
        self.sink.handle(logging.LogRecord("sharever", logging.INFO, "", 0, json.dumps(data), (), None))

    def close(self):
        self.sink.close()
