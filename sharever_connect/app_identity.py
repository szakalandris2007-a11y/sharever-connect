"""Connect's Windows identity: the name and icon on its taskbar entry and its notifications.

Windows names a notification after the sending process's AppUserModelID. Connect sets
APP_USER_MODEL_ID for its process; ``register`` records a display name and icon for that ID under
HKCU\\Software\\Classes\\AppUserModelId, which is how an unpackaged app (installed or run from source)
gets "Sharever Connect" and its own icon instead of "Python". The installer's Start-menu shortcut
carries the same ID. ``unregister`` removes the key again (Remove Sharever Connect).
"""

import sys
from pathlib import Path

APP_USER_MODEL_ID = "Sharever.Connect"
DISPLAY_NAME = "Sharever Connect"
KEY = rf"Software\Classes\AppUserModelId\{APP_USER_MODEL_ID}"
# Windows keeps per-app notification settings (and a count) under this ID once Connect has notified.
NOTIFICATION_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings\{APP_USER_MODEL_ID}"


def set_process_identity(windll=None):
    """Group Connect under its own taskbar entry and icon instead of python.exe's."""
    if windll is None:
        if sys.platform != "win32":
            return False
        import ctypes

        windll = ctypes.windll
    try:
        return windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID) == 0
    except (AttributeError, OSError):
        return False


def _winreg():
    import winreg

    return winreg


def register(icon, registry=None):
    """Record DisplayName and IconUri for Connect's notifications. Returns True when written.
    ``icon`` is an absolute path to a .ico or .png file."""
    if registry is None:
        if sys.platform != "win32":
            return False
        registry = _winreg()
    icon = Path(icon)
    try:
        with registry.CreateKeyEx(registry.HKEY_CURRENT_USER, KEY, 0, registry.KEY_SET_VALUE) as key:
            registry.SetValueEx(key, "DisplayName", 0, registry.REG_SZ, DISPLAY_NAME)
            if icon.is_absolute() and icon.is_file():
                registry.SetValueEx(key, "IconUri", 0, registry.REG_SZ, str(icon))
        return True
    except OSError:
        return False


def unregister(registry=None):
    """Remove the key ``register`` wrote and the notification settings Windows kept for Connect.
    True when both are gone (or never existed)."""
    if registry is None:
        if sys.platform != "win32":
            return True
        registry = _winreg()
    gone = True
    for key in (KEY, NOTIFICATION_KEY):
        try:
            registry.DeleteKey(registry.HKEY_CURRENT_USER, key)
        except FileNotFoundError:
            pass
        except OSError:
            gone = False
    return gone
