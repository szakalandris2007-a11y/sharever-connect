"""The Windows Firewall rule that lets friends reach Sharever Network's engine directly.

One inbound rule, "Sharever Network": allow UDP on any local port for the installed
INSTALLFOLDER\\network\\sharever-netd.exe, all network profiles (home Wi-Fi is often
"Public"). No TCP and no outbound rule. Connect's MSI installs per user without
administrator rights, so the rule is added the first time Sharever Network is used,
with one Windows (UAC) prompt, like the ARK rules (ark_firewall). An existing, matching
rule is left alone, so no prompt appears again. Uninstall removes it with the ARK rules.

Connect never asks on its own: ``FirewallRule.state()`` checks without a prompt, and the UI calls
``FirewallRule.allow()`` (through HostingJobs.allow_network_firewall) after it has explained why.

Without the rule friends still connect: netd's hole punching and Sharever Relay only
need outbound traffic. The rule allows direct links where a router or the Windows
Firewall would otherwise drop them.
"""

import base64
import os
import subprocess
from threading import Event

from .preparation_io import PrepareError, run_setup, SCRIPT_LIMIT, system_tool

RULE = "Sharever Network"

_CHECK = """
$ErrorActionPreference = 'Stop'
if (@(Get-Service -Name MpsSvc,BFE | Where-Object Status -ne 'Running').Count) { exit 3 }
$rules = @(Get-NetFirewallRule -DisplayName $env:SHAREVER_RULE -PolicyStore ActiveStore -ErrorAction SilentlyContinue)
if ($rules.Count -ne 1) { exit 2 }
$rule = $rules[0]
if ($rule.Direction -ne 'Inbound' -or $rule.Action -ne 'Allow' -or $rule.Enabled -ne 'True' -or $rule.Profile -ne 'Any') { exit 2 }
$app = $rule | Get-NetFirewallApplicationFilter
$port = $rule | Get-NetFirewallPortFilter
if ($app.Program -ne $env:SHAREVER_EXE -or $port.Protocol -ne 'UDP' -or $port.LocalPort -ne 'Any') { exit 2 }
exit 0
"""

_APPLY = """
$ErrorActionPreference = 'Stop'
Get-NetFirewallRule -DisplayName $RULE -PolicyStore PersistentStore -ErrorAction SilentlyContinue | Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $RULE -Direction Inbound -Action Allow -Profile Any -Program $EXE `
    -Protocol UDP | Out-Null
exit 0
"""


def _quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _powershell():
    return system_tool("WindowsPowerShell/v1.0/powershell.exe")


def status(executable):
    """0: the rule is in place; 2: it is missing or different; 3: Windows Firewall isn't running."""
    powershell = _powershell()
    environment = os.environ | {"PSModulePath": str(powershell.parent / "Modules"),
                                "SHAREVER_RULE": RULE, "SHAREVER_EXE": str(executable)}
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", _CHECK],
                            env=environment, timeout=20, capture_output=True, check=False,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return result.returncode


def apply_script(executable):
    return f"$RULE = {_quote(RULE)}\n$EXE = {_quote(executable)}\n" + _APPLY


def ensure_rule(executable, *, check=status, elevate=None):
    """Make sure the rule exists for ``executable``. Returns True when it is in place.

    Asks Windows (one UAC prompt) only when the rule is missing or different. Never raises:
    a declined prompt or a firewall that is off just means no rule (see the module note).
    """
    if os.name != "nt" or not os.path.isfile(executable):
        return False  # development checkout or no engine installed: nothing to allow
    try:
        current = check(executable)
        if current == 0:
            return True
        if current != 2:
            return False
        script = apply_script(executable)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        arguments = ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", encoded]
        outcome = (elevate or (lambda program, args: run_setup(program, args, Event(), show=0,
                                                                  limit=SCRIPT_LIMIT, stop_on_limit=True)))(
            _powershell(), arguments)
        return outcome == 0 and check(executable) == 0
    except (OSError, subprocess.SubprocessError, PrepareError):
        return False


class FirewallRule:
    """The "Sharever Network" rule for one engine. ``executable`` is a path or a callable returning one."""

    def __init__(self, executable, *, check=status, elevate=None):
        self.executable = executable
        self.check = check
        self.elevate = elevate

    def path(self):
        return str(self.executable() if callable(self.executable) else self.executable)

    def state(self):
        """"ok", "needs_permission" or "unknown". Never shows a Windows prompt."""
        try:
            executable = self.path()
            if os.name != "nt" or not os.path.isfile(executable):
                return "unknown"  # development checkout or no engine installed
            current = self.check(executable)
        except (OSError, subprocess.SubprocessError, PrepareError, ImportError):
            return "unknown"
        if current == 0:
            return "ok"
        if current == 2:
            return "needs_permission"
        if current == 3:
            return "ok"  # Windows Firewall is off, so it blocks nothing
        return "unknown"

    def allow(self):
        """Add the rule: one Windows (UAC) prompt. True when it is in place afterwards."""
        try:
            executable = self.path()
        except (OSError, ImportError):
            return False
        return ensure_rule(executable, check=self.check, elevate=self.elevate)
