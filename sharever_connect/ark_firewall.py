"""Windows Firewall rules that keep a hosted ARK world private to Sharever Network.

Friends reach a world only through Sharever Network: on the host, sharever-netd hands their
traffic to the server on 127.0.0.1. Nothing else needs to reach it, so per managed server
executable Connect owns exactly two inbound BLOCK rules, for all network profiles (home Wi-Fi is
often "Public"):

* "Sharever Connect ARK <id> game": BLOCK UDP from every non-loopback address to the game port,
  game port + 1 and the Steam query port of the current run. ARK still tells Steam's server list
  about itself (ARK SE has no switch for that), but nobody on the internet or the LAN can query or
  join it, so the plain entry doesn't show up and strangers can't get in. A block rule also wins
  over any "allow" rule Windows may have added for the server when it first ran.
* "Sharever Connect ARK <id> control": BLOCK TCP from every non-loopback address, so the RCON
  maintenance port only ever answers this PC.

0.3.8 and older allowed the game ports from anywhere; the same change replaces that rule.

Earlier versions kept the server local-only with a "Sharever Connect Local ARK
<id>" block-everything rule; it is removed in the same change. All changes are
applied with one Windows (UAC) prompt and then read back from the active store.
"""

import base64
import hashlib
import os
import subprocess
from threading import Event, Lock

from .preparation_io import PrepareError, PromptMissed, run_setup, SCRIPT_LIMIT, system_tool

PREFIX = "Sharever Connect ARK "
LEGACY_PREFIX = "Sharever Connect Local ARK "
NON_LOOPBACK = (
    "0.0.0.0-126.255.255.255",
    "128.0.0.0-255.255.255.255",
    "::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff",
)

_COMMON = """
$ErrorActionPreference = 'Stop'
function Only($name) { @(Get-NetFirewallRule -DisplayName $name -PolicyStore ActiveStore -ErrorAction SilentlyContinue) }
function Same($a, $b) { @(Compare-Object @($a | ForEach-Object { "$_" }) @($b | ForEach-Object { "$_" })).Count -eq 0 }
"""

_CHECK = _COMMON + """
if (@(Get-Service -Name MpsSvc,BFE | Where-Object Status -ne 'Running').Count) { exit 3 }
$profiles = @(Get-NetFirewallProfile -PolicyStore ActiveStore)
if ($profiles.Count -ne 3 -or @($profiles | Where-Object {
    $_.Enabled -ne 'True' -or $_.AllowLocalFirewallRules -eq 'False' -or $_.DefaultInboundAction -eq 'Allow'
}).Count) { exit 3 }
if (@(Get-NetFirewallRule -PolicyStore ActiveStore | Where-Object { $_.DisplayName -like ($env:SHAREVER_LEGACY + '*') }).Count) { exit 2 }
function Check($name, $action, $protocol, $ports, $remote) {
    # Wrapped again: a function's output is unrolled, and a lone CimInstance has no usable .Count.
    $rules = @(Only $name)
    if ($rules.Count -ne 1) { return $false }
    $rule = $rules[0]
    if ($rule.Direction -ne 'Inbound' -or $rule.Action -ne $action -or $rule.Enabled -ne 'True' -or $rule.Profile -ne 'Any') { return $false }
    $app = $rule | Get-NetFirewallApplicationFilter
    $address = $rule | Get-NetFirewallAddressFilter
    $port = $rule | Get-NetFirewallPortFilter
    $service = $rule | Get-NetFirewallServiceFilter
    $interface = $rule | Get-NetFirewallInterfaceFilter
    $type = $rule | Get-NetFirewallInterfaceTypeFilter
    return ($app.Program -eq $env:SHAREVER_EXE -and $address.LocalAddress -eq 'Any' -and $port.Protocol -eq $protocol -and
        (Same $port.LocalPort $ports) -and $port.RemotePort -eq 'Any' -and (Same $address.RemoteAddress $remote) -and
        $service.Service -eq 'Any' -and $interface.InterfaceAlias -eq 'Any' -and $type.InterfaceType -eq 'Any')
}
$game = Check $env:SHAREVER_GAME_RULE 'Block' 'UDP' @('Any') @($env:SHAREVER_REMOTE.Split(','))
$control = Check $env:SHAREVER_CONTROL_RULE 'Block' 'TCP' @('Any') @($env:SHAREVER_REMOTE.Split(','))
if ($game -and $control) { exit 0 }
exit 2
"""

_APPLY = _COMMON + """
Get-NetFirewallRule -PolicyStore PersistentStore -ErrorAction SilentlyContinue |
    Where-Object { $_.DisplayName -like ($LEGACY + '*') -or $_.DisplayName -eq $GAME -or $_.DisplayName -eq $CONTROL } |
    Remove-NetFirewallRule
New-NetFirewallRule -DisplayName $GAME -Direction Inbound -Action Block -Profile Any -Program $EXE `
    -Protocol UDP -RemoteAddress $REMOTE | Out-Null
New-NetFirewallRule -DisplayName $CONTROL -Direction Inbound -Action Block -Profile Any -Program $EXE `
    -Protocol TCP -RemoteAddress $REMOTE | Out-Null
exit 0
"""


def rule_names(executable):
    digest = hashlib.sha256(os.path.normcase(str(executable)).encode("utf-8")).hexdigest()[:24]
    return PREFIX + digest + " game", PREFIX + digest + " control"


def game_ports(ports):
    return (ports.game, ports.game + 1, ports.query)


def _quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _powershell():
    return system_tool("WindowsPowerShell/v1.0/powershell.exe")


def _status(executable, ports):
    powershell = _powershell()
    game, control = rule_names(executable)
    environment = os.environ | {
        "PSModulePath": str(powershell.parent / "Modules"),
        "SHAREVER_GAME_RULE": game, "SHAREVER_CONTROL_RULE": control, "SHAREVER_LEGACY": LEGACY_PREFIX,
        "SHAREVER_EXE": str(executable), "SHAREVER_PORTS": ",".join(map(str, game_ports(ports))),
        "SHAREVER_REMOTE": ",".join(NON_LOOPBACK),
    }
    result = subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", _CHECK],
                            env=environment, timeout=20, capture_output=True, check=False,
                            creationflags=subprocess.CREATE_NO_WINDOW)
    return result.returncode


def check(executable, ports):
    """True when exactly Connect's two rules for these ports are active and the firewall is on, False when Windows
    says they aren't, None when it didn't say (a busy PC: the check timed out, or PowerShell couldn't run)."""
    try:
        status = _status(executable, ports)
    except (OSError, subprocess.SubprocessError):
        return None
    return True if status == 0 else False if status in (2, 3) else None


def protected(executable, ports):
    """True only when the protection is proven (check)."""
    return check(executable, ports) is True


def apply_script(executable, ports):
    game, control = rule_names(executable)
    header = "\n".join((
        f"$LEGACY = {_quote(LEGACY_PREFIX)}", f"$GAME = {_quote(game)}", f"$CONTROL = {_quote(control)}",
        f"$EXE = {_quote(executable)}", "$PORTS = @(" + ",".join(_quote(p) for p in game_ports(ports)) + ")",
        "$REMOTE = @(" + ",".join(_quote(r) for r in NON_LOOPBACK) + ")",
    ))
    return header + "\n" + _APPLY


ASKING = "Windows asks for permission now. Press Yes in its window."
MISSED = ("Windows asked for permission and didn’t get a Yes. Press Try again, stay at this PC, and press Yes when "
          "Windows asks. (code F01)")
FIREWALL_OFF = ("Windows Firewall is off, or another program manages it. It keeps strangers out of your world. Turn "
                "it on for all networks, then try again. (code F02)")
UNREAD = "Windows didn’t say whether this PC protects the world. Try again in a moment. (code F03)"
NOT_APPLIED = ("Windows Firewall didn’t take the rules that keep this world private. Restart the PC, then try again. "
               "(code F04)")

_one_prompt = Lock()   # the question at the press of Start and the start itself never ask Windows side by side


def ensure_rules(executable, ports, asking=lambda: None):
    """Make the two rules match this run's ports, with at most one Windows prompt; ``asking()`` runs right before it.
    Raises PrepareError with what is in the way (PromptMissed: nobody pressed Yes): without the rules nothing starts."""
    with _one_prompt:
        try:
            status = _status(executable, ports)
            if status == 0:
                return
            if status == 2:
                asking()
                script = apply_script(executable, ports)
                encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
                outcome = run_setup(_powershell(), ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                                    "-EncodedCommand", encoded], Event(), show=0,
                                    limit=SCRIPT_LIMIT, stop_on_limit=True)
                if outcome == 0 and protected(executable, ports):
                    return
        except PromptMissed:
            raise PromptMissed(MISSED) from None
        except (OSError, subprocess.SubprocessError):
            raise PrepareError(UNREAD) from None
        except PrepareError:
            raise PrepareError(NOT_APPLIED) from None
    raise PrepareError(NOT_APPLIED if status == 2 else FIREWALL_OFF if status == 3 else UNREAD)
