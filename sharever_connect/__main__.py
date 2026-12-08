"""Run with python -m sharever_connect."""

import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import SITE_ORIGIN, app_identity
from .assistant import AssistantClient
from .command_qt import CommandJobs
from .components import ASSETS, apply_theme, dialog
from .device_qt import DeviceQt
from .device_session import DeviceSession
from .device_store import CredentialStore
from .hosting_panel import HostingJobs
from .local import Diagnostics, Event, Paths, PreferencesStore
from .network_link import crew_source, default_factory as network_factory
from .platform import InstanceNotResponding, InstanceUnavailable, SingleInstance
from .preparation_panel import PreparationJobs
from .social import SocialClient
from .social_qt import SocialModel
from .window import MainWindow

ALREADY_RUNNING = (
    "Sharever Connect is already running",
    "Another copy of Sharever Connect is open but isn’t responding. "
    "Close it from the system tray (or end “Sharever Connect” in Task Manager), then open Connect again.",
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


def main():
    set_windows_identity()
    app = QApplication(sys.argv)
    app.setApplicationName("Sharever Connect")
    app.setWindowIcon(QIcon(str(ASSETS / "sharever.ico")))
    app.setQuitOnLastWindowClosed(False)
    apply_theme(app)

    paths = Paths.for_user()
    instance = open_instance(paths)
    if not isinstance(instance, SingleInstance):
        return instance

    try:
        diagnostics = Diagnostics(paths.logs / "connect.jsonl")
    except OSError:
        instance.close()
        dialog(None, "Couldn’t open Sharever Connect",
               "Check that Connect can write to your Windows user folder.", warning=True)
        return 1

    network = DeviceQt(app)
    device = DeviceSession(CredentialStore(paths.state / "device-v2.dpapi"), network, network.after)
    preparation = PreparationJobs(paths, app)
    preferences = PreferencesStore(paths.state / "preferences.json")
    hosting = HostingJobs(paths, preparation, app, diagnostics=diagnostics, preferences=preferences.load,
                          managed_authorized=lambda: device.has_current_authorization,
                          network=network_factory(device.network_token,
                                                  lambda: device.account_display_name or device.device_name),
                          network_firewall=network_firewall(), crew=crew_source(device.network_token),
                          display_name=lambda: device.account_display_name or device.device_name,
                          assistant=AssistantClient(device.network_token), unauthorized=device.check_now)
    hosting.link_wait = True   # friends' worlds load once the device session confirms the link
    hosting.changed.connect(preparation.availability_changed.emit)
    social = SocialModel(SocialClient(SITE_ORIGIN, device.network_token), device, app,
                         unauthorized=device.check_now)
    commands = None
    try:
        window = MainWindow(preferences, diagnostics,
                            device_session=device, preparation=preparation, hosting=hosting, social=social)
        commands = CommandJobs(paths.state / "commands-v2.sqlite3", device, hosting, preparation, window,
                               transport=handover_transport(hosting))
        preparation.can_prepare = lambda: hosting.active() is False and not commands.reserving_host()
        instance.activate.connect(window.restore_window)
        diagnostics.record(Event.STARTED)
        window.show()
        device.start()
        return app.exec()
    finally:
        if commands is not None:
            commands.close()
        social.close()
        device.close()
        hosting.close()
        preparation.close()
        instance.close()
        diagnostics.close()


if __name__ == "__main__":
    raise SystemExit(main())
