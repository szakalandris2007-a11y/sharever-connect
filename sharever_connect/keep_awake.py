"""Keep this PC from sleeping while a world starts or runs here, and notice when it slept anyway (0.4.8).

A laptop that went to sleep in the middle of a world start left the start waiting and the crew locked out.
``KeepAwake`` asks Windows to keep the system (not the display) awake while ``wanted()`` is true: the
screen may still turn off, the PC doesn't sleep. ``SleepWatch`` notices a resume (a jump of the wall clock
between two ticks) and calls ``resumed(seconds asleep)`` so Connect reconnects and says what happened.
"""

import sys
import time

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
TICK_MS = 5000
SLEPT_AFTER = 30      # a tick more than this many seconds late means the PC was asleep


def _set_state(flags):
    if sys.platform != "win32":
        return True
    import ctypes

    return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))


# Power requests (Windows 7+): held for as long as Connect works on something long. Unlike
# SetThreadExecutionState they also keep a Modern Standby (S0 low power idle, "AoAc") laptop out of
# standby once its screen goes dark, which otherwise suspends Connect, ARK and SteamCMD and drops the
# network (0.4.8: the laptop's start hung at 1-2% CPU and the server download lost Steam's connection).
POWER_REQUEST_DISPLAY = 0
POWER_REQUEST_SYSTEM = 1
POWER_REQUEST_EXECUTION = 3
POWER_REQUEST_CONTEXT_VERSION = 0
POWER_REQUEST_CONTEXT_SIMPLE_STRING = 0x1
SYSTEM_POWER_CAPABILITIES = 4
REASON = "Sharever Connect is hosting or downloading a world"


def modern_standby(read=None):
    """True when this PC uses Modern Standby (SYSTEM_POWER_CAPABILITIES.AoAc): its screen must stay on
    while it hosts or downloads, or Windows may suspend the work. False elsewhere or when unknown."""
    if read is not None:
        return bool(read())
    if sys.platform != "win32":
        return False
    import ctypes

    class Capabilities(ctypes.Structure):
        _fields_ = [("flags", ctypes.c_ubyte * 15), ("throttle", ctypes.c_ubyte * 2), ("more", ctypes.c_ubyte * 3),
                    ("AoAc", ctypes.c_ubyte), ("rest", ctypes.c_ubyte * 4), ("batteries", ctypes.c_ubyte * 2),
                    ("scale", ctypes.c_ulong * 6), ("states", ctypes.c_ulong * 5)]

    capabilities = Capabilities()
    try:
        status = ctypes.WinDLL("powrprof").CallNtPowerInformation(
            SYSTEM_POWER_CAPABILITIES, None, 0, ctypes.byref(capabilities), ctypes.sizeof(capabilities))
    except (OSError, AttributeError):
        return False
    return status == 0 and bool(capabilities.AoAc)


class _Requests:
    """Windows power requests through kernel32 (PowerCreateRequest / PowerSetRequest / PowerClearRequest)."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class Reason(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("Flags", wintypes.DWORD), ("Text", wintypes.LPWSTR)]

        self.ctypes, self.Reason = ctypes, Reason
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.create = kernel32.PowerCreateRequest
        self.create.argtypes, self.create.restype = [ctypes.POINTER(Reason)], wintypes.HANDLE
        self.set = kernel32.PowerSetRequest
        self.set.argtypes, self.set.restype = [wintypes.HANDLE, ctypes.c_int], wintypes.BOOL
        self.clear = kernel32.PowerClearRequest
        self.clear.argtypes, self.clear.restype = [wintypes.HANDLE, ctypes.c_int], wintypes.BOOL
        self.close = kernel32.CloseHandle
        self.close.argtypes, self.close.restype = [wintypes.HANDLE], wintypes.BOOL
        self._text = ctypes.create_unicode_buffer(REASON)

    def open(self):
        reason = self.Reason(POWER_REQUEST_CONTEXT_VERSION, POWER_REQUEST_CONTEXT_SIMPLE_STRING,
                             self.ctypes.cast(self._text, self.ctypes.c_wchar_p))
        handle = self.create(self.ctypes.byref(reason))
        return handle if handle not in (None, 0, -1) else None


class _NoRequests:
    def open(self):
        return object()

    def set(self, handle, kind):
        return True

    def clear(self, handle, kind):
        return True

    def close(self, handle):
        return True


class PowerRequest:
    """One Windows power request held while ``update(kinds)`` names kinds (POWER_REQUEST_*); an empty set
    clears it. ``api`` is _Requests on Windows; tests pass a fake. Falls back to nothing on failure (the
    caller's SetThreadExecutionState still keeps the PC from sleeping)."""

    def __init__(self, api=None):
        self.api = api
        self.handle = None
        self.held = frozenset()

    def update(self, kinds):
        kinds = frozenset(kinds)
        if kinds == self.held:
            return True
        api = self.api
        if api is None:
            if sys.platform != "win32":
                self.held = kinds
                return True
            try:
                api = self.api = _Requests()
            except (OSError, AttributeError):
                return False
        if self.handle is None and kinds:
            self.handle = api.open()
            if self.handle is None:
                return False
        if self.handle is None:
            self.held = kinds
            return True
        for kind in self.held - kinds:
            api.clear(self.handle, kind)
        for kind in kinds - self.held:
            api.set(self.handle, kind)
        self.held = kinds
        if not kinds:
            api.close(self.handle)
            self.handle = None
        return True


def wants_awake(evidence, command_busy=False, working=False):
    """A world process runs or starts here, a command (start, stop, save) is being carried out, or another
    long job runs (``working``: the server or mod download, a save going to or coming from the crew)."""
    if command_busy or working:
        return True
    if evidence is None:
        return False
    if getattr(evidence, "process_running", None) is True:
        return True
    phase = getattr(getattr(evidence, "phase", None), "name", "")
    return phase in ("STARTING", "RUNNING", "READY", "PLAYING", "SAVING", "STOPPING")


class KeepAwake:
    """Holds ES_SYSTEM_REQUIRED and a power request (system + execution required) while on; with
    ``screen`` also display required, which a Modern Standby laptop needs to keep working with its lid
    open. Call ``update`` from the GUI thread: Windows keeps the execution state per thread, and it ends
    when the thread that asked clears it (or exits)."""

    def __init__(self, set_state=_set_state, request=None):
        self.set_state = set_state
        # A test's fake execution state comes without the real power requests.
        self.request = request if request is not None else PowerRequest(None if set_state is _set_state
                                                                         else _NoRequests())
        self.on = False
        self.screen = False

    def update(self, on, screen=False):
        on = bool(on)
        screen = bool(screen) and on
        changed = False
        if on != self.on:
            flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED if on else ES_CONTINUOUS
            if self.set_state(flags):
                self.on = on
                changed = True
        kinds = ({POWER_REQUEST_SYSTEM, POWER_REQUEST_EXECUTION} | ({POWER_REQUEST_DISPLAY} if screen else set())
                 if on else set())
        try:
            if self.request.update(kinds) and screen != self.screen:
                self.screen = screen
                changed = True
        except Exception:   # noqa: BLE001  the execution state above still keeps the PC awake
            pass
        return changed

    def release(self):
        self.update(False)


class SleepClock:
    """Plain logic of SleepWatch: ``tick(now)`` returns the seconds the PC slept since the last tick
    (0 when it didn't)."""

    def __init__(self, now, gap=TICK_MS / 1000, slack=SLEPT_AFTER):
        self.last = now
        self.gap = gap
        self.slack = slack

    def tick(self, now):
        late = now - self.last - self.gap
        self.last = now
        return late if late > self.slack else 0


def watch(parent, resumed, clock=time.time):
    """A QTimer on ``parent`` that calls ``resumed(seconds)`` after the PC woke from sleep."""
    from PySide6.QtCore import QTimer

    state = SleepClock(clock())
    timer = QTimer(parent)
    timer.setInterval(TICK_MS)

    def tick():
        slept = state.tick(clock())
        if slept:
            resumed(slept)

    timer.timeout.connect(tick)
    timer.start()
    return timer


def on_battery(read=None):
    """True when this PC runs on battery now, False on mains, None when unknown (or no battery)."""
    if read is not None:
        return read()
    if sys.platform != "win32":
        return None
    import ctypes

    class Status(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]

    status = Status()
    try:
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return None
    except (OSError, AttributeError):
        return None
    if status.BatteryFlag == 128 or status.ACLineStatus == 255:   # no system battery, or unknown
        return None
    return status.ACLineStatus == 0


# The lid action of the active power plan ("When I close the lid"): 0 do nothing, 1 sleep, 2 hibernate,
# 3 shut down. Connect changes it only after the player said yes, only while it hosts, and puts the old
# value back afterwards (and at its next start if it closed meanwhile: Preferences.lid_restore).
SUB_BUTTONS = "4f971e89-eebd-4455-a8de-9e59040e7347"
LID_ACTION = "5ca83367-6e45-459f-a27b-476b1d01c936"
LID_DO_NOTHING = 0


class LidControl:
    """Read and set the lid action of the active power plan for mains (AC) and battery (DC), through
    powrprof (no admin rights needed for the plan the user uses). ``api`` is replaced in tests."""

    def __init__(self, api=None):
        self.api = api

    def _powrprof(self):
        import ctypes
        import uuid as _uuid

        class GUID(ctypes.Structure):
            _fields_ = [("data", ctypes.c_ubyte * 16)]

            @classmethod
            def of(cls, text):
                guid = cls()
                ctypes.memmove(guid.data, _uuid.UUID(text).bytes_le, 16)
                return guid

        powrprof = ctypes.WinDLL("powrprof")
        scheme = ctypes.POINTER(GUID)()
        if powrprof.PowerGetActiveScheme(None, ctypes.byref(scheme)) != 0:
            raise OSError("No active power plan")
        return ctypes, powrprof, scheme, GUID.of(SUB_BUTTONS), GUID.of(LID_ACTION)

    def present(self):
        """True when this PC has a lid (a laptop)."""
        if self.api is not None:
            return self.api.present()
        if sys.platform != "win32":
            return False
        import ctypes
        buffer = (ctypes.c_ubyte * 76)()
        try:
            status = ctypes.WinDLL("powrprof").CallNtPowerInformation(SYSTEM_POWER_CAPABILITIES, None, 0, buffer, 76)
        except (OSError, AttributeError):
            return False
        return status == 0 and bool(buffer[2])   # LidPresent

    def read(self):
        """(ac, dc) lid action values of the active plan, or None when unknown."""
        if self.api is not None:
            return self.api.read()
        if sys.platform != "win32":
            return None
        try:
            ctypes, powrprof, scheme, sub, setting = self._powrprof()
            values = []
            for read in (powrprof.PowerReadACValueIndex, powrprof.PowerReadDCValueIndex):
                value = ctypes.c_ulong()
                if read(None, scheme, ctypes.byref(sub), ctypes.byref(setting), ctypes.byref(value)) != 0:
                    return None
                values.append(value.value)
            ctypes.windll.kernel32.LocalFree(scheme)
            return tuple(values)
        except (OSError, AttributeError, ValueError):
            return None

    def write(self, ac, dc):
        """Set the active plan's lid action for mains and battery. True when Windows took both."""
        if self.api is not None:
            return self.api.write(ac, dc)
        if sys.platform != "win32":
            return False
        try:
            ctypes, powrprof, scheme, sub, setting = self._powrprof()
            ok = (powrprof.PowerWriteACValueIndex(None, scheme, ctypes.byref(sub), ctypes.byref(setting),
                                                  ctypes.c_ulong(ac)) == 0
                  and powrprof.PowerWriteDCValueIndex(None, scheme, ctypes.byref(sub), ctypes.byref(setting),
                                                      ctypes.c_ulong(dc)) == 0
                  and powrprof.PowerSetActiveScheme(None, scheme) == 0)
            ctypes.windll.kernel32.LocalFree(scheme)
            return ok
        except (OSError, AttributeError, ValueError):
            return False


class LidWhileHosting:
    """"Keep running when the lid is closed while hosting": with the player's yes, the lid does nothing
    while a world runs here, and the plan's own lid action comes back when it stops. ``store`` keeps the
    old values across a crash: ``get()`` returns them or None, ``put(values or None)`` saves."""

    def __init__(self, control, get, put):
        self.control, self.get, self.put = control, get, put

    def needs_tip(self):
        """A laptop whose lid sleeps (or hibernates, or shuts down) the PC: worth the one-time tip."""
        if not self.control.present():
            return False
        values = self.control.read()
        return values is not None and any(value != LID_DO_NOTHING for value in values)

    def hold(self):
        """Hosting started and the player agreed: the lid does nothing until ``release``."""
        if self.get() is not None:
            return True   # held already (the old values are saved)
        values = self.control.read()
        if values is None:
            return False
        if all(value == LID_DO_NOTHING for value in values):
            return True
        self.put(list(values))
        if self.control.write(LID_DO_NOTHING, LID_DO_NOTHING):
            return True
        self.put(None)
        return False

    def release(self):
        """Hosting ended (or Connect starts after it closed while holding): put the plan's lid action back."""
        saved = self.get()
        if saved is None:
            return True
        try:
            ac, dc = (int(value) for value in saved)
        except (TypeError, ValueError):
            self.put(None)
            return False
        if self.control.write(ac, dc):
            self.put(None)
            return True
        return False
