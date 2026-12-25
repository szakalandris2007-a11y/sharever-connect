"""How a mod download is going: its phases, the time left, and the words for both. No Qt, no disk, no network.

A mod goes through Downloading, Checking files, Unpacking and Installing, then it is Ready. The phases only ever
go forward (client_mods_qt.Job keeps to that); a real retry says so and may start them again.
"""

from .workshop_search import shown_size

LOOK = "look"             # before the download: is the copy that is here still whole? (an update)
DOWNLOAD, CHECK, UNPACK, INSTALL, DONE = "download", "check", "unpack", "install", "ready"
RESTART = "retry"         # not a phase: Steam's tool or the install is being started again
ORDER = {LOOK: -1, DOWNLOAD: 0, CHECK: 1, UNPACK: 2, INSTALL: 3, DONE: 4}
WORDS = {LOOK: "Checking your copy", DOWNLOAD: "Downloading", CHECK: "Checking files",
         UNPACK: "Unpacking", INSTALL: "Installing", DONE: "Ready"}
ESTIMATING = "Estimating…"


def of_words(done, total):
    """ "2.1 of 6.8 GB", "850 MB of 6.8 GB", "0 of 6.8 GB"."""
    whole = shown_size(total)
    if not done:
        return f"0 of {whole}"
    part = shown_size(min(done, total))
    unit = whole.rsplit(" ", 1)[-1]
    if part.endswith(" " + unit):
        part = part[:-len(unit) - 1]
    return f"{part} of {whole}"


def size_words(download, disk=None):
    """ "2.9 GB download · 4.2 GB on disk"; only "2.9 GB" while the size on disk hasn't been measured. The files
    come from Steam packed, so the two differ; the one on disk is never guessed."""
    first = shown_size(download)
    second = shown_size(disk)
    return f"{first} download · {second} on disk" if first and second else first


def left_text(seconds):
    """"about 40 s left", "about 3 min left", "about 2 h left"; "" while unknown."""
    if seconds is None or seconds < 0:
        return ""
    if seconds < 60:
        return f"about {max(5, int(round(seconds / 5.0)) * 5)} s left"
    if seconds < 3600:
        return f"about {max(1, round(seconds / 60))} min left"
    return f"about {round(seconds / 3600)} h left"


class Pace:
    """The time a whole job still takes, from what this job itself measured.

    A mod costs time three ways, each at its own speed: its download, unpacking it, and checking the unpacked
    files as they are put in place. One speed for all of it made the time left jump at every change of phase, so
    each has its own, all counted in the same unit (bytes of the mod's download size), and the time left is the
    sum of what is still to do of each.

    Nothing is said before MEASURED seconds of real work, and never on a download speed that wasn't measured.
    Until this job has unpacked and installed for that long itself, TYPICAL stands in for those two (slow on
    purpose: a time that turns out shorter is better than one that grows)."""

    MEASURED = 10.0
    KEEP = 60.0            # seconds: older measurements fade, so the speed is about the last minute's
    SETTLE = 20.0          # seconds over which the shown time follows a new estimate
    TYPICAL = {UNPACK: 40 * 1024**2, INSTALL: 120 * 1024**2}   # download bytes a second

    def __init__(self):
        self.seconds = {DOWNLOAD: 0.0, UNPACK: 0.0, INSTALL: 0.0}
        self.bytes = dict.fromkeys(self.seconds, 0.0)
        self.spent = dict.fromkeys(self.seconds, 0.0)   # never fades: how long each was measured in all
        self.phase, self.at = None, None                # the phase being measured, and since when
        self.shown, self.shown_at = None, None

    def mark(self, phase, now):
        """``phase`` begins (or goes on after a pause that doesn't count): measure from here."""
        self.phase, self.at = phase, now

    def moved(self, phase, amount, now):
        """``amount`` more bytes of ``phase`` are done."""
        if phase not in self.seconds:
            return
        if self.phase != phase or self.at is None or now < self.at:
            self.mark(phase, now)
            return
        if amount <= 0:
            return
        passed = now - self.at
        self.at = now
        self.seconds[phase] += passed
        self.spent[phase] += passed
        self.bytes[phase] += amount
        if self.seconds[phase] > self.KEEP:
            fade = self.KEEP / self.seconds[phase]
            self.seconds[phase] *= fade
            self.bytes[phase] *= fade

    def rate(self, phase):
        if self.spent[phase] >= self.MEASURED and self.bytes[phase] > 0:
            return self.bytes[phase] / self.seconds[phase]
        return self.TYPICAL.get(phase)

    def update(self, left, now):
        """``left``: {phase: bytes still to do}. Works out the time left that is shown (``shown``, seconds)."""
        if self.shown is None:
            if sum(self.spent.values()) < self.MEASURED:
                return None
            if left.get(DOWNLOAD, 0) > 0 and self.spent[DOWNLOAD] < self.MEASURED:
                return None
        target = 0.0
        for phase, amount in left.items():
            if amount <= 0:
                continue
            rate = self.rate(phase)
            if not rate:
                return self.shown
            target += amount / rate
        if self.shown is None or now < self.shown_at:
            self.shown = target
        else:
            # Count down with the clock, and lean towards the new estimate a little at a time.
            passed = now - self.shown_at
            expected = max(0.0, self.shown - passed)
            self.shown = expected + (target - expected) * min(1.0, passed / self.SETTLE)
        self.shown_at = now
        return self.shown
