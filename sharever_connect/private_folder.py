"""A folder only this Windows user (and SYSTEM and Administrators) can open.

Save copies (.sharever-world packages) carry the world's server password in handoff.json: a crew PC
needs it to host. DPAPI can't protect it inside the package, because the package's exact bytes are the
save's identity (its SHA-256) and a DPAPI key belongs to one user on one PC. So the folders that keep
packages drop every inherited permission and grant access to this user, SYSTEM and Administrators only.

It runs once per folder (a marker file inside it says it's done) and never raises: a failure is
logged and tried again at the next start of Connect.
"""

import ctypes
import logging
import os
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

# "-2": up to 0.5.0's test builds icacls ran with /T, which left files already in the folder with no permissions
# at all (the grants only suit folders). The new name lets those PCs run it once more, which repairs them.
MARKER = ".private-2"
SYSTEM = "S-1-5-18"
ADMINISTRATORS = "S-1-5-32-544"


def current_sid():
    """This process's user SID as text (S-1-5-21-...), or None."""
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        advapi, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32")
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                               ctypes.POINTER(wintypes.DWORD)]
        advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
        token = wintypes.HANDLE()
        if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
            return None
        try:
            size = wintypes.DWORD()
            advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))   # TokenUser
            buffer = ctypes.create_string_buffer(size.value)
            if not advapi.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
                return None
            sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]
            text = wintypes.LPWSTR()
            if not advapi.ConvertSidToStringSidW(ctypes.c_void_p(sid), ctypes.byref(text)):
                return None
            try:
                return text.value
            finally:
                kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        finally:
            kernel.CloseHandle(token)
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return None


def _icacls():
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "icacls.exe")


def _run(args):
    return subprocess.run(args, capture_output=True, timeout=60,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode


def make_private(folder, *, sid=None, run=None):
    """Create ``folder`` if needed and make it private to this user. True when it is (now or before)."""
    folder = Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if (folder / MARKER).is_file():
            return True
    except OSError as error:
        log.warning("Couldn’t create the folder for save copies (%s)", type(error).__name__)
        return False
    sid = sid if sid is not None or run is not None else current_sid()
    if not sid or not sid.startswith("S-1-"):
        return False
    grants = []
    for account in (sid, SYSTEM, ADMINISTRATORS):
        grants += ["/grant:r", f"*{account}:(OI)(CI)F"]
    try:
        code = (run or _run)([_icacls(), str(folder), "/inheritance:r", *grants, "/C", "/Q"])
        if code == 0 and any(folder.iterdir()):   # what is in it already takes over the folder's permissions
            code = (run or _run)([_icacls(), str(folder / "*"), "/reset", "/T", "/C", "/Q"])
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("Couldn’t make the save copies folder private (%s)", type(error).__name__)
        return False
    if code != 0:
        log.warning("Couldn’t make the save copies folder private (icacls exit %s)", code)
        return False
    try:
        (folder / MARKER).write_bytes(b"")
    except OSError:
        pass
    return True
