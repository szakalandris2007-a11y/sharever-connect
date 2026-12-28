"""Run with python -m sharever_connect."""

import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import SITE_ORIGIN, app_identity
from .account_service import AccountService
from .assistant import AssistantClient
from .command_qt import CommandJobs
from . import closing, crash_guard
from .components import ASSETS, apply_theme, dialog, install_guard
from .device_qt import DeviceQt
from .device_session import DeviceSession
from .device_store import CredentialStore
from .install_id import load_or_create as load_install_id
from . import event_log
from .hosting_panel import HostingJobs
from .local import Diagnostics, Event, Paths, PreferencesStore
from .network_link import crew_source, default_factory as network_factory
STRICT_HOSTS_MINOR = 12   # contract 2.12: sharever.app names mayHost on every network peer
from .platform import InstanceNotResponding, InstanceUnavailable, SingleInstance
from .preparation_panel import PreparationJobs
from .social import SocialClient
from .social_qt import SocialModel
from .window import MainWindow

ALREADY_RUNNING = (
    "Sharever Connect is already running",
    "Another copy of Sharever Connect is open but not responding. End “Sharever Connect” in Task Manager, then open "
    "it again.",
)
CANNOT_OPEN = (
    "Couldn’t open Sharever Connect",
    "Check that Connect can write to your Windows user folder, then try again.",
)


def open_instance(paths):
    """Return the owned SingleInstance, or the exit code when this process must not continue.

    Exits silently (0) only when a running Connect answered and was asked to show its window.
    """
    try:
        paths.create()
        instance = SingleInstance(paths.runtime)
        if instance.start():
            return instance
        return 0
    except InstanceNotResponding:
        title, message = ALREADY_RUNNING
    except (OSError, InstanceUnavailable):
        title, message = CANNOT_OPEN
    dialog(None, title, message, warning=True)
    return 1


def set_windows_identity():
    """Connect's own taskbar entry, and "Sharever Connect" with its icon on notifications."""
    app_identity.set_process_identity()
    app_identity.register(ASSETS / "sharever.ico")


def network_firewall():
    """Sharever Network's inbound UDP rule for the installed engine. Connect only asks Windows for it
    when the UI calls HostingJobs.allow_network_firewall()."""
    from .network_firewall import FirewallRule

    def executable():
        from sharever_network import default_exe

        return default_exe()

    return FirewallRule(executable)


def handover_transport(hosting):
    """Sharever Network's file transfer for host handovers, once the installed package has it."""
    from .network_link import HandoverTransport

    if hosting.network is None:
        return None
    try:
        from sharever_network import NetworkSupervisor
    except ImportError:
        return None
    return HandoverTransport(hosting.network) if HandoverTransport.available(NetworkSupervisor) else None


def log_phases(marks):
    """One line: each phase of the start in ms, and the time since the process started at its end."""
    import logging
    parts, last = [], 0
    for name, at in marks:
        parts.append(f"{name} {at - last}")
        last = at
    logging.getLogger("sharever_connect.launch").info(
        "startup phases in ms: %s; window shown at %d ms (code U01)", ", ".join(parts), last)


def main():
    from .launch import process_age_ms
    # Where the start's time goes (code U01, beside U00's ui_usable): build11 took 550 ms longer than build9
    # before the window could show, and only the installed app with real data can say where.
    marks = [("imports", process_age_ms())]
    set_windows_identity()
    app = QApplication(sys.argv)
    app.setApplicationName("Sharever Connect")
    app.setWindowIcon(QIcon(str(ASSETS / "sharever.ico")))
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)
    install_guard(app)   # no part of a page flashes as a window of its own (0.4.8); no label widens a page
    marks.append(("qt", process_age_ms()))

    paths = Paths.for_user()
    instance = open_instance(paths)
    if not isinstance(instance, SingleInstance):
        return instance
    # A dark splash at once, while the pages are built (0.4.8): no white window, nothing jumping in view.
    from .launch import Reveal, Splash, set_breath

    splash = Splash()
    splash.show_centered()
    app.processEvents()
    set_breath(splash)   # building the pages takes a slow PC many seconds: the splash stays alive meanwhile

    try:
        diagnostics = Diagnostics(paths.logs / "connect.jsonl")
        event_log.install(paths.logs)   # the structured log support can read (events.jsonl)
        crash_guard.install(paths.logs)   # an error in one part is logged and shown calmly; Connect keeps running
    except OSError:
        instance.close()
        splash.close()
        dialog(None, "Couldn’t open Sharever Connect",
               "Check that Connect can write to your Windows user folder.", warning=True)
        return 1

    network = DeviceQt(app)
    network.warm_up()   # the handshake runs while the window is built; the first heartbeat reuses it
    device = DeviceSession(CredentialStore(paths.state / "device-v2.dpapi"), network, network.after,
                           install_id=load_install_id(paths.state))
    preparation = PreparationJobs(paths, app)
    preferences = PreferencesStore(paths.state / "preferences.json")
    hosting = HostingJobs(paths, preparation, app, diagnostics=diagnostics, preferences=preferences.load,
                          managed_authorized=lambda: device.has_current_authorization,
                          network=network_factory(device.network_token,
                                                  lambda: device.account_display_name or device.device_name,
                                                  lambda: (device.site_minor or 0) >= STRICT_HOSTS_MINOR,
                                                  transfer_root=paths.state / "handover"),
                          network_firewall=network_firewall(), crew=crew_source(device.network_token),
                          display_name=lambda: device.account_display_name or device.device_name,
                          assistant=AssistantClient(device.network_token), unauthorized=device.check_now)
    hosting.link_wait = True   # friends' worlds load once the device session confirms the link
    hosting.changed.connect(preparation.availability_changed.emit)
    from .http_reuse import KeepAlive
    social = SocialModel(SocialClient(SITE_ORIGIN, device.network_token, opener=KeepAlive()), device, app,
                         unauthorized=device.check_now, attempts=paths.state / "claims.json")
    commands = live = None
    marks.append(("services", process_age_ms()))
    try:
        window = MainWindow(preferences, diagnostics,
                            device_session=device, preparation=preparation, hosting=hosting, social=social,
                            signin_auth=AccountService(device.network_token))
        marks.append(("window", process_age_ms()))
        window.keep_opening_size_as_minimum()
        commands = CommandJobs(paths.state / "commands-v2.sqlite3", device, hosting, preparation, window,
                               transport=handover_transport(hosting))
        from .live import Live, attach
        live = attach(Live(SocialClient(SITE_ORIGIN, device.network_token, timeout=8), device, app), window)
        from .who_plays import follow
        follow(window)   # who plays and what runs, the same and as fresh on every page
        preparation.can_prepare = lambda: hosting.active() is False and not commands.reserving_host()
        hosting.start_stopper = commands.stop_start
        # Windows shutting down, restarting or signing out: Save and stop the running world first.
        from . import session_end
        session_saver = session_end.install(app, window, hosting)  # noqa: F841 - kept alive while Connect runs
        instance.activate.connect(window.restore_window)
        crash_guard.GUARD.notify = lambda title, body: window.toasts.show(
            title, body, "warning", ("Report a problem", window.report_problem))
        diagnostics.record(Event.STARTED)
        device.start()
        window.check_signin()   # no key for this PC: Sign in instead of Home, decided before the window shows
        # The window shows once it has laid out, painted and heard back about this PC's link (or after
        # 1.5 s), then fades in over the splash.
        reveal = Reveal(window, splash, settled=lambda: device.connection.state.name != "LOST"
                        and not device.parity_pending())
        set_breath(None)
        reveal.start()
        # From here on the log says what held the window if it ever stops answering.
        from .hang_watch import HangWatch
        hang_watch = HangWatch(app).start()
        app.aboutToQuit.connect(hang_watch.close)
        marks.append(("shown", process_age_ms()))
        log_phases(marks)
        # No sleep while a world starts or runs here (the screen may still turn off), and a calm note after
        # a resume instead of a start that waits on silently (0.4.8).
        from .keep_awake import KeepAwake, LidControl, LidWhileHosting, modern_standby, on_battery, wants_awake, watch

        awake = KeepAwake()
        standby = modern_standby()   # Modern Standby: the screen must stay on too, or Windows suspends the work
        ui = window.ui
        lid = LidWhileHosting(LidControl(), lambda: ui.lid_restore,
                              lambda values: ui.set(lid_restore=tuple(values) if values else None))
        lid.release()   # Connect closed while it held the lid action: the plan's own comes back
        hosted = {"now": False}

        def keep_lid():
            if ui.lid_while_hosting == "yes" and hosted["now"]:
                if not lid.hold():
                    window.toasts.show("Closing the lid may still stop your world", "Keep the lid open while you "
                                                                                    "host. Windows didn’t let "
                                                                                    "Connect change what it does.", "warning")

        def hosting_began():
            if on_battery() is True:
                window.toasts.show("Hosting on battery", "Plug in the charger so your world keeps running for "
                                   "your friends.", "info")
            if ui.lid_while_hosting == "ask" and lid.needs_tip():
                ui.set(lid_while_hosting="no")   # a one-time tip: Settings can change it later

                def agree():
                    ui.set(lid_while_hosting="yes")
                    keep_lid()

                window.toasts.show("Closing the lid stops your world",
                                   "Connect can keep it running while you host. Your own setting comes back "
                                   "afterwards.", "info",
                                   ("Keep running when the lid is closed", agree))
            keep_lid()

        def working():
            """The server or mod download, or a save on its way to or from the crew."""
            crew = getattr(commands, "crew", None)
            sender = getattr(commands, "replication", None)
            seeds = getattr(sender, "seeds", None) or {}
            return bool(getattr(preparation, "busy", False) or getattr(crew, "starting", None) is not None
                        or getattr(crew, "pulling", None) is not None or getattr(sender, "busy", False)
                        or any(getattr(seed, "state", "") == "sending" for seed in seeds.values()))

        def still_working():
            """Before a shutdown: a start, a download or a save under way (not one only offered to the crew)."""
            crew, mods = getattr(commands, "crew", None), getattr(window.ctx, "client_mods", None)
            return bool(commands.reserving_host() or getattr(preparation, "busy", False)
                        or getattr(crew, "starting", None) is not None or getattr(crew, "pulling", None) is not None
                        or getattr(mods, "job", None) is not None)

        hosting.still_working = still_working

        def keep_awake():
            on = wants_awake(hosting.evidence, commands.reserving_host(), working())
            awake.update(on, screen=standby)
            hosting.awake = (on, standby)   # for Diagnostics: "Keeping this PC awake: yes (…)"
            now = getattr(hosting.evidence, "process_running", None) is True
            if now != hosted["now"]:
                hosted["now"] = now
                if now:
                    hosting_began()
                else:
                    lid.release()

        def resumed(seconds):
            device.check_now()
            live.woke()
            if preparation.resume_after_wake():
                window.toasts.show("Continuing the server download", "It stopped while this PC was asleep. "
                                   "Steam continues where it left off.", "info")
            keep_awake()
            mods = getattr(window.ctx, "client_mods", None)
            if mods is not None:
                mods.catch_up(0)   # worlds may have changed while this PC slept: read their mods again
            minutes = max(1, round(seconds / 60))
            window.toasts.show("This PC was asleep", f"For about {minutes} min. Connect reconnected to "
                               "Sharever and is checking your world.", "info")

        hosting.changed.connect(keep_awake)
        preparation.availability_changed.connect(keep_awake)
        awake_timer = watch(app, resumed)
        awake_timer.timeout.connect(keep_awake)
        app.aboutToQuit.connect(awake.release)
        app.aboutToQuit.connect(lid.release)
        return app.exec()
    finally:
        # The same order however the quit came (tray, installer, Windows signing out). hosting waits for a save
        # that is under way; the lock goes near the end, so a new Connect never meets this one's save.
        set_breath(None)
        parts = [("social", social.close), ("the device session", device.close), ("hosting", hosting.close),
                 ("preparation", preparation.close), ("the instance lock", instance.close),
                 ("diagnostics", diagnostics.close)]
        if live is not None:
            hosts = getattr(hosting.evidence, "process_running", None) is not False
            parts.insert(0, ("the live line", lambda: live.close(leave=not hosts)))
        if commands is not None:
            parts.insert(0, ("commands", commands.close))
        closing.close_down(app, parts)


if __name__ == "__main__":
    raise SystemExit(main())
