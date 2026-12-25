"""When a running world's wild creatures respawn by themselves (0.5.4): the decisions only.

No Qt, no threads, no clock and no files here: whoever hosts the world (wild_wipe_host.RespawnKeeper) passes the
time in, carries out the one action it gets back and says how it went. Tamed creatures are never touched by the
command, but a tame in progress is lost, so players hear about it first and every doubt means "not now".

The rules, each with a test:

- Only time the world runs counts (``left``, seconds). A gap between two ticks longer than SLEPT is a PC that slept:
  it counts for nothing, a countdown under way starts again from 15, and the first minutes after it are as after a
  start.
- Somebody online, or unknown: a countdown. The messages 15, 5 and 1 minutes are each confirmed before the next, one
  per tick, and the respawn comes at least 15 minutes after the first and as long after each as it said. Once begun
  a countdown runs its whole length, also when everyone leaves.
- Nobody online: no countdown. Somebody who joins before the respawn starts one from 15.
- A confirmed save right before it, with a copy. The one exception is a respawn right after the start with nobody
  in since: the save the world was loaded from is the restore point.
- A message that fails twice, a save, a copy or a command that fails: nothing respawns, all moves by 15 minutes.
- A command without an answer may have worked: it counts as done, so it never comes twice.
- Not in the first 10 minutes (the one after the start: 60 seconds), never while the host is busy.
"""

from dataclasses import dataclass

HOURS = (0, 6, 12, 24)
WARNINGS = (15, 5, 1)          # minutes before
COUNTDOWN = WARNINGS[0] * 60
SETTLE = 10 * 60               # nothing in the first minutes after the world is ready (or the PC woke up)
ONCE_READY = 60                # the one after the start waits this long (SETTLE when the start wasn't seen)
MOVE = 15 * 60
SLEPT = 5 * 60                 # a longer gap between two ticks: the PC slept
LATE = 60                      # a tick later than this moves a countdown by the rest
GO_LIMIT = 10 * 60             # a save that took longer than this (a sleep inside it) starts the countdown again
MAX_LEFT = 48 * 3600
TRIES = 2

OK, FAILED, UNKNOWN = "ok", "failed", "unknown"   # how an action went; UNKNOWN: sent, no answer

POSTPONED = "Respawn postponed."
SKIPPED = "Respawn skipped."


def warning(minutes):
    return (f"Wild creatures respawn in {minutes} minute{'' if minutes == 1 else 's'}. Tamed ones stay. "
            "Finish your taming.")


def clean_hours(value):
    return value if type(value) is int and value in HOURS else 0


def clean_left(value, hours):
    """Stored remaining running time, clamped; anything that isn't a sane number is the whole interval again."""
    if not hours:
        return None
    if type(value) not in (int, float) or not 0 <= value < float("inf"):
        return float(hours * 3600)
    return float(min(value, MAX_LEFT))


@dataclass(frozen=True, eq=False)
class Action:
    """What to do now: ``kind`` "say" (send ``text``) or "wipe" (``save``: a confirmed save and its copy first).
    ``minutes`` is the warning's, 0 for a "Respawn postponed." or "Respawn skipped."."""
    kind: str
    text: str = ""
    minutes: int = 0
    save: bool = True


@dataclass(frozen=True)
class View:
    """What Live shows. ``due_at`` is on the clock the ticks use (monotonic) and stays the same number while time
    just passes, so nothing on screen is told about every tick."""
    phase: str                   # "off", "counting", "countdown" (a warning was confirmed), "saving"
    due_at: int = 0
    reason: str = ""             # why it moved: message, save, copy, answer, disk, later, skipped, unsure
    hours: int = 0
    once: bool = False           # the one-time respawn is waiting in this run
    turn: int = 0                # which respawn this is about: a button pressed for an earlier one does nothing
    step: int = 0
    once_next: bool = False      # ... it waits for the next start (the keeper fills in this and the next two)
    wiped_at: float | None = None
    run: str = ""


class _Countdown:
    def __init__(self):
        self.left, self.said, self.tries = float(COUNTDOWN), 0, 0


class WildRespawn:
    """One run of one world. ``left``: the stored remaining running time. ``once``: the one-time respawn is due in
    this run. ``fresh``: this run was seen from its start, so nobody played it before the first tick."""

    def __init__(self, hours=0, left=None, once=False, fresh=False):
        self.hours = clean_hours(hours)
        self.left = clean_left(left, self.hours)
        self.once = once is True
        self.once_left = 0.0
        self.fresh = fresh is True
        self.once_ready = ONCE_READY if self.fresh else SETTLE   # found running: people may be in the middle of it
        self.count = None
        self.acting = None
        self.note = ""
        self.heard = False       # players may have seen a warning that no longer holds
        self.reason = ""
        self.turn = self.step = 0
        self.ready_since = None
        self.woke = None
        self.last = None
        self._shown = None

    # Time --------------------------------------------------------------------------------------------------
    def pass_time(self, now):
        gap = 0.0 if self.last is None else now - self.last
        self.last = now
        if gap <= 0:
            return
        if gap > SLEPT:
            self.count, self.woke, self.fresh, self.once_ready = None, now, False, SETTLE
            return
        if self.left is not None:
            self.left = max(0.0, self.left - gap)
        self.once_left = max(0.0, self.once_left - gap)
        if self.count is not None:
            self.count.left -= min(gap, LATE)

    def _up(self, now):
        """Seconds since the world became ready, or since the PC woke up."""
        since = [at for at in (self.ready_since, self.woke) if at is not None]
        return max(0.0, now - max(since)) if since else 0.0

    def due(self, now):
        """Seconds until the next respawn, None when none is planned."""
        if self.count is not None:
            return max(0.0, self.count.left)
        up, found = self._up(now), []
        if self.hours:
            found.append(max(self.left, SETTLE - up))
        if self.once:
            found.append(max(self.once_left, self.once_ready - up))
        return max(0.0, min(found)) if found else None

    # Ticks -------------------------------------------------------------------------------------------------
    def tick(self, now, ready_since, players, busy):
        """The one action for now, or None. ``players``: how many are online, None when unknown."""
        self.pass_time(now)
        self.ready_since = ready_since
        if players != 0:
            self.fresh = False
        if self.acting is not None:      # never answered for: the worst is assumed
            self.done(self.acting, UNKNOWN, now)
        if busy or ready_since is None:
            return None
        if self.note:
            return self._act(Action("say", self.note))
        due = self.due(now)
        if due is None:
            return None
        count = self.count
        if count is None and players != 0:
            if due > COUNTDOWN:
                return None
            count = self.count = _Countdown()
        if count is None:
            if due > 0:
                return None
            loaded = self.once and self.fresh and self._up(now) <= SETTLE
            return self._act(Action("wipe", save=not loaded))
        if count.said < len(WARNINGS):
            minutes = WARNINGS[count.said]
            return self._act(Action("say", warning(minutes), minutes)) if count.left <= minutes * 60 else None
        return self._act(Action("wipe")) if count.left <= 0 else None

    def _act(self, action):
        self.acting = action
        return action

    def go(self, now, players, busy=False):
        """The last question, right before the command goes out and after the save: does this respawn still stand?
        ``players`` is asked again for this. False: nothing is sent, and the next tick decides afresh."""
        action = self.acting
        if action is None or action.kind != "wipe":
            return False             # skipped, moved or switched off meanwhile
        took = 0.0 if self.last is None else now - self.last
        self.last = now              # the time of the save itself
        warned = self.count is not None and self.count.said == len(WARNINGS) and self.count.left <= 0
        if not busy and 0 <= took <= GO_LIMIT and (warned or players == 0 and self.count is None):
            return True
        self.acting = None
        if took > GO_LIMIT:
            self.count, self.woke = None, now
        if players != 0:
            self.fresh = False
        return False

    def hold(self):
        """The action isn't carried out after all, through no fault: the next tick decides afresh."""
        self.acting = None

    def done(self, action, result, now, why=""):
        """``action`` went ``result``. ``why`` for a respawn that didn't happen: save, copy, answer or disk."""
        if self.acting is not action or action is None:
            return                   # it was skipped or moved while it ran
        self.acting = None
        if action.kind == "wipe":
            self.last = now
            if result == FAILED:
                self._move(MOVE, why or "answer", now)
            else:
                self._over("unsure" if result == UNKNOWN else "")
                self.heard = False   # they saw it happen
            return
        self.pass_time(now)
        if not action.minutes:
            self.note = ""           # tried once: a missing "postponed" does no harm
            return
        if result != FAILED:
            self.heard = True        # without an answer they may still have read it
        count = self.count
        if count is None:
            return                   # the PC slept while it was on its way
        if result == OK:
            count.tries, self.reason = 0, ""
            count.said += 1
            count.left = max(count.left, action.minutes * 60.0)
            return
        count.tries += 1
        if count.tries >= TRIES:
            self._move(MOVE, "message", now)

    # Decisions of the player ---------------------------------------------------------------------------------
    def skip(self, now, turn=None):
        """This one doesn't happen; the full interval starts again. False when ``turn`` is already over."""
        self.pass_time(now)
        if turn is not None and turn != self.turn or not (self.hours or self.once):
            return False
        self._over("skipped")
        self._tell(SKIPPED)
        return True

    def later(self, now, minutes=60, step=None):
        """Moves it by ``minutes``. False when ``step`` says it was meant for one that is over or moved already."""
        self.pass_time(now)
        if step is not None and step != self.step or not (self.hours or self.once):
            return False
        self.step += 1
        self._move(minutes * 60, "later", now)
        return True

    def wiped_by_hand(self, now):
        """Somebody respawned them from Live: the count starts again, and the one-time respawn is done too."""
        self.pass_time(now)
        self._over("")
        self.heard, self.note = False, ""

    def set_hours(self, hours, now):
        self.pass_time(now)
        hours = clean_hours(hours)
        if hours == self.hours:
            return
        self.hours, self.left = hours, clean_left(None, hours)
        self._drop()

    def set_once(self, once, now):
        self.pass_time(now)
        if once is self.once:
            return
        self.once, self.once_left = once is True, 0.0
        if not self.once:
            self._drop()

    def _drop(self):
        """The settings changed: whatever was announced no longer holds."""
        self.turn, self.step, self.count, self.acting = self.turn + 1, self.step + 1, None, None
        self.reason = ""
        self._tell(SKIPPED)

    def _over(self, reason):
        self.turn, self.step, self.count, self.acting = self.turn + 1, self.step + 1, None, None
        self.once, self.once_left, self.left, self.reason = False, 0.0, clean_left(None, self.hours), reason

    def _move(self, seconds, reason, now):
        until = min(float(MAX_LEFT), (self.due(now) or 0.0) + seconds)
        self.count = self.acting = None
        if self.hours:
            self.left = max(self.left, until)
        if self.once:
            self.once_left = max(self.once_left, until)
        self.reason = reason
        self._tell(POSTPONED)

    def _tell(self, text):
        """The players who may have read a warning hear that it no longer holds; nobody else does."""
        if self.heard:
            self.note, self.heard = text, False

    # Shown -------------------------------------------------------------------------------------------------
    def _due_at(self, now):
        last = now if self.last is None else self.last
        if self.count is not None:
            return last + self.count.left
        up = max([at for at in (self.ready_since, self.woke) if at is not None], default=now)
        found = [max(last + left, up + wait) for on, left, wait in (
            (self.hours, self.left, SETTLE), (self.once, self.once_left, self.once_ready)) if on]
        return min(found) if found else None

    def view(self, now):
        at = self._due_at(now)
        if at is None:
            return View("off", reason=self.reason, turn=self.turn, step=self.step)
        if self._shown is None or abs(self._shown - at) > 1.5:
            self._shown = round(at)
        saving = self.acting is not None and self.acting.kind == "wipe"
        counting = self.count is not None and self.count.said
        return View("saving" if saving else "countdown" if counting else "counting", self._shown, self.reason,
                    self.hours, self.once, self.turn, self.step)
