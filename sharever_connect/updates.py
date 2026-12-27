"""In-app updates: a signed manifest from sharever.app, a verified MSI download, and the install.

The manifest (UPDATE_URL) is a small JSON document:
    {"version": "0.3.7", "url": "https://sharever.app/...msi", "size": 46160786,
     "sha256": "<64 hex>", "notes": "plain text", "sections": {...}, "signature": "<128 hex>",
     "notesSignature": "<128 hex>"}
``signature`` is Ed25519 over "version|size|sha256|url" (UTF-8) by the release key whose public half
is pinned below (packaging/sign-update.py makes it). ``notesSignature`` (same key) covers the
version, ``notes`` and ``sections`` (see notes_text), so nobody can change what Connect says is new.
Connect shows notes only when that signature verifies; a manifest without it (older signing tools)
still updates, just without the notes. Connect uses an update only when the signature
verifies, the link is an https sharever.app link, and the downloaded file has exactly that size and
SHA-256. It never installs without the user's click.

Installing: Connect starts a small script that waits until this Connect has exited, then runs
Windows Installer for the per-user MSI (no administrator prompt) with SC_RELAUNCH=1, so the new
Connect opens again when it's done. Meanwhile the script shows a small window of its own (UPDATE_WINDOW). A file Connect downloads itself carries no "downloaded from the
internet" mark, so Windows SmartScreen doesn't stop the install.
"""

import base64
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .device_protocol import AGENT_VERSION

log = logging.getLogger("sharever_connect.updates")

UPDATE_URL = "https://sharever.app/connect-update.json"
PUBLIC_KEY = bytes.fromhex("62c3c7767b3d93296c9b666cc667ff2b85e1b3f67211d0ba52327aa202c9f89e")
MANIFEST_LIMIT = 16 * 1024
SIZE_LIMIT = 512 * 1024**2
HOSTS = ("sharever.app", "www.sharever.app")
VERSION = re.compile(r"(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})\.(0|[1-9]\d{0,3})")
HEX64 = re.compile(r"[0-9a-f]{64}")
HEX128 = re.compile(r"[0-9a-f]{128}")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_CMD_UNSAFE = set('"%&^|<>!\r\n')
RESULT = "last-install.txt"   # how Windows Installer ended, beside the downloaded file


class UpdateError(ValueError):
    pass


def verify(public, message, signature):
    """Ed25519 by the maintained ``cryptography`` library (security program v2.0, P0-6): True when it holds."""
    try:
        Ed25519PublicKey.from_public_bytes(bytes(public)).verify(bytes(signature), bytes(message))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


@dataclass(frozen=True)
class Update:
    version: str
    url: str
    size: int
    sha256: str
    notes: str = ""
    sections: tuple = ()          # ((heading, (point, ...)), ...): New / Better / Fixed

    @property
    def file_name(self):
        return f"Sharever-Connect-Setup-x64-{self.version}.msi"


def version_key(text):
    match = VERSION.fullmatch(text) if isinstance(text, str) else None
    return tuple(int(part) for part in match.groups()) if match else None


def newer(version, current=AGENT_VERSION):
    mine, theirs = version_key(current), version_key(version)
    return mine is not None and theirs is not None and theirs > mine


def signed_text(version, size, sha256, url):
    return f"{version}|{size}|{sha256}|{url}".encode("utf-8")


def notes_text(version, notes, sections):
    """What notesSignature covers: the version and the notes exactly as the manifest carries them."""
    body = json.dumps({"notes": notes, "sections": sections}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False)
    return f"sharever-update-notes-v1|{version}|{body}".encode("utf-8")


def allowed_url(url):
    if not isinstance(url, str) or len(url) > 300 or CONTROL.search(url) or " " in url:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (parts.scheme == "https" and not parts.username and not parts.password and port is None
            and (parts.hostname or "").lower() in HOSTS and parts.path.lower().endswith(".msi")
            and not parts.query and not parts.fragment)


def parse_manifest(data, public=PUBLIC_KEY):
    """An Update from the manifest bytes. Raises UpdateError unless every check passes."""
    if not isinstance(data, (bytes, bytearray)) or len(data) > MANIFEST_LIMIT:
        raise UpdateError("The update information is too large.")
    try:
        doc = json.loads(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as error:
        raise UpdateError("The update information isn't valid.") from error
    if not isinstance(doc, dict):
        raise UpdateError("The update information isn't valid.")
    version, url, size = doc.get("version"), doc.get("url"), doc.get("size")
    sha256, signature, notes = doc.get("sha256"), doc.get("signature"), doc.get("notes", "")
    if (version_key(version) is None or not allowed_url(url) or type(size) is not int
            or not 0 < size <= SIZE_LIMIT or not isinstance(sha256, str) or not HEX64.fullmatch(sha256)
            or not isinstance(signature, str) or not HEX128.fullmatch(signature)
            or not isinstance(notes, str) or len(notes) > 2000 or CONTROL.search(notes)):
        raise UpdateError("The update information isn't valid.")
    if not verify(public, signed_text(version, size, sha256, url), bytes.fromhex(signature)):
        raise UpdateError("The update isn't signed by Sharever.")
    notes_signature = doc.get("notesSignature")
    if not (isinstance(notes_signature, str) and HEX128.fullmatch(notes_signature)
            and verify(public, notes_text(version, notes, doc.get("sections")), bytes.fromhex(notes_signature))):
        return Update(version, url, size, sha256)   # unsigned or changed notes are never shown
    from .views.feed import FeedError, parse_sections
    try:
        sections = parse_sections(doc.get("sections"))
    except FeedError:
        sections = ()   # what's new is a nicety: an odd list never blocks the update
    return Update(version, url, size, sha256, notes.strip(), sections)


def file_matches(path, update):
    """True when ``path`` is exactly the file the manifest describes."""
    try:
        path = Path(path)
        if path.stat().st_size != update.size:
            return False
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest() == update.sha256
    except OSError:
        return False


def install_after_exit(msi, sha256, pid=None):
    """Start the install of ``msi`` once this Connect (``pid``) has exited. Returns False if it can't.

    The file is checked again at the moment it is installed, not only after the download (security program
    v2.0, P0-6): PowerShell opens it so nobody may change or delete it, hashes that open file, and runs
    Windows Installer while still holding it. A file swapped after the download never installs."""
    msi = Path(msi)
    sha256 = str(sha256 or "").lower()
    if _CMD_UNSAFE & set(str(msi)) or "'" in str(msi) or not HEX64.fullmatch(sha256) or not msi.is_file():
        return False
    pid = os.getpid() if pid is None else pid
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    powershell = system / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    connect = Path(sys.executable) if getattr(sys, "frozen", False) else None
    if connect is not None and "'" in str(connect):
        connect = None   # a user folder with an apostrophe: only the reopening after a failed update is left out
    script = install_script(msi, sha256, pid, system / "msiexec.exe", connect)
    encoded = base64.b64encode(script.encode("utf-16-le"))
    subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                      "-EncodedCommand", encoded.decode("ascii")],
                     cwd=str(system), close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
    return True


# What the player sees while Connect is closed and updated: a small window in Connect's own look instead of Windows
# Installer's. It is drawn by the PowerShell that installs, on a thread of its own ($state is how the two talk), so
# nothing of it is in the folder that is being replaced. When it can't open, Windows Installer shows its bar.
UPDATE_WINDOW = r'''
try {
  Add-Type -AssemblyName PresentationFramework, PresentationCore, WindowsBase
  [xml]$look = @"
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
  Title="Sharever Connect" WindowStyle="None" AllowsTransparency="True" Background="Transparent" ResizeMode="NoResize"
  ShowInTaskbar="False" Topmost="True" ShowActivated="False" WindowStartupLocation="CenterScreen" SizeToContent="Height"
  Width="428" FontFamily="Segoe UI Variable Text, Segoe UI" UseLayoutRounding="True" TextOptions.TextFormattingMode="Ideal">
  <Border Margin="24" CornerRadius="18" Background="#101012" BorderBrush="#29292E" BorderThickness="1" Padding="22,20,22,22">
    <Border.Effect><DropShadowEffect BlurRadius="24" ShadowDepth="6" Direction="270" Opacity="0.5"/></Border.Effect>
    <StackPanel>
      <DockPanel>
        <Viewbox Width="44" Height="44" Margin="0,0,16,0" DockPanel.Dock="Left">
          <Canvas Width="256" Height="256">
            <Rectangle Canvas.Left="8" Canvas.Top="8" Width="240" Height="240" RadiusX="58" RadiusY="58" Fill="#18181B" Stroke="#2C2C30" StrokeThickness="2"/>
            <Path Data="M128,56 L198,96 128,136 58,96 Z" Fill="#2EE5202E" Stroke="#F5333C" StrokeThickness="16" StrokeLineJoin="Round"/>
            <Path Data="M58,132 L128,172 198,132" Stroke="#E5202E" StrokeThickness="16" StrokeLineJoin="Round" StrokeStartLineCap="Round" StrokeEndLineCap="Round"/>
            <Path Data="M58,166 L128,206 198,166" Stroke="#C81723" Opacity="0.55" StrokeThickness="16" StrokeLineJoin="Round" StrokeStartLineCap="Round" StrokeEndLineCap="Round"/>
          </Canvas>
        </Viewbox>
        <StackPanel VerticalAlignment="Center">
          <TextBlock x:Name="Words" FontSize="16" FontWeight="SemiBold" Foreground="#F5F5F7" TextWrapping="Wrap"/>
          <TextBlock x:Name="More" FontSize="13" Foreground="#BDB2B5" Margin="0,3,0,0" TextWrapping="Wrap"/>
        </StackPanel>
      </DockPanel>
      <Border x:Name="Track" Height="4" CornerRadius="2" Background="#29292E" Margin="0,18,0,0">
        <Border.Clip><RectangleGeometry Rect="0,0,334,4" RadiusX="2" RadiusY="2"/></Border.Clip>
        <Border x:Name="Bar" Width="110" HorizontalAlignment="Left" CornerRadius="2" Background="#E5202E">
          <Border.RenderTransform><TranslateTransform x:Name="Way" X="0"/></Border.RenderTransform>
        </Border>
      </Border>
    </StackPanel>
  </Border>
</Window>
"@
  $window = [Windows.Markup.XamlReader]::Load((New-Object System.Xml.XmlNodeReader $look))
  $words, $more, $track, $way = 'Words', 'More', 'Track', 'Way' | ForEach-Object { $window.FindName($_) }
  $words.Text, $more.Text = $state.Words, $state.More
  $window.Add_MouseLeftButtonDown({ $window.DragMove() })
  $window.Add_Closing({ if (-not $state.Close) { $_.Cancel = $true } })
  $window.Add_ContentRendered({ $state.Shown = $true })
  if ([Windows.SystemParameters]::ClientAreaAnimation) {
    $move = New-Object Windows.Media.Animation.DoubleAnimation -110, 336, ([Windows.Duration][TimeSpan]::FromMilliseconds(1500))
    $move.EasingFunction = New-Object Windows.Media.Animation.SineEase -Property @{ EasingMode = 'EaseInOut' }
    $move.RepeatBehavior = [Windows.Media.Animation.RepeatBehavior]::Forever
    $way.BeginAnimation([Windows.Media.TranslateTransform]::XProperty, $move)
  }
  $timer = New-Object Windows.Threading.DispatcherTimer -Property @{ Interval = [TimeSpan]::FromMilliseconds(100) }
  $timer.Add_Tick({
    if ($words.Text -ne $state.Words) {
      $words.Text, $more.Text = $state.Words, $state.More
      $track.Visibility = 'Collapsed'
    }
    if ($state.Close) { $timer.Stop(); $window.Close() }
  })
  $timer.Start()
  [void]$window.ShowDialog()
} catch { $state.Failed = $true }
$state.Closed = $true
'''


def install_script(msi, sha256, pid, msiexec, connect=None):
    """The PowerShell that waits for Connect, then checks and installs ``msi`` in one go (install_after_exit).
    ``connect``: Connect's own exe, opened again when the update didn't install. The exit code is Windows Installer's,
    or 3 for a file that isn't the published one; ``last-install.txt`` beside the file keeps it for Connect's log."""
    result = str(Path(msi).with_name(RESULT))
    return "\n".join([
        "$state = [hashtable]::Synchronized(@{ Words = 'Updating Connect\u2026'; More = 'It opens again by itself.' })",
        "try {",
        "  $space = [runspacefactory]::CreateRunspace()",
        "  $space.ApartmentState = 'STA'",
        "  $space.ThreadOptions = 'ReuseThread'",
        "  $space.Open()",
        "  $space.SessionStateProxy.SetVariable('state', $state)",
        "  $screen = [powershell]::Create()",
        "  $screen.Runspace = $space",
        "  [void]$screen.AddScript(@'" + UPDATE_WINDOW + "'@)",
        "  [void]$screen.BeginInvoke()",
        "} catch { $state.Failed = $true }",
        f"Wait-Process -Id {int(pid)} -Timeout 300 -ErrorAction SilentlyContinue",
        "Start-Sleep -Seconds 2",   # a moment more for Sharever Network to close
        "foreach ($wait in 1..20) { if ($state.Shown -or $state.Failed) { break }; Start-Sleep -Milliseconds 250 }",
        "$look = if ($state.Shown) { '/qn' } else { '/passive' }",
        "$code, $file = 3, $null",
        "try {",
        f"  $file = [System.IO.File]::Open('{msi}', 'Open', 'Read', 'Read')",
        "  $hash = -join ([System.Security.Cryptography.SHA256]::Create().ComputeHash($file) | "
        "ForEach-Object { $_.ToString('x2') })",
        f"  if ($hash -eq '{sha256}') {{",
        f"    $run = Start-Process -FilePath '{msiexec}' -ArgumentList '/i', '\"{msi}\"', $look, '/norestart', "
        "'SC_RELAUNCH=1' -Wait -PassThru",
        "    $code = $run.ExitCode",
        "  }",
        "} catch { } finally { if ($file) { $file.Dispose() } }",
        f"Set-Content -LiteralPath '{result}' -Value $code -ErrorAction SilentlyContinue",
        "if ($code -in 0, 1641, 3010) {",   # done: the window stays until Connect's own is there
        "  if ($state.Shown) { foreach ($wait in 1..40) {",
        "    if (Get-Process -Name 'Sharever Connect' -ErrorAction SilentlyContinue | "
        "Where-Object { $_.MainWindowHandle -ne 0 }) { break }",
        "    Start-Sleep -Milliseconds 250",
        "  } }",
        "} else {",
        "  $state.More = 'Connect opens again. Nothing was lost.'",
        "  $state.Words = \"The update didn\u2019t install\"",   # PowerShell takes \u2019 for a plain quote
        "  if ($state.Shown) { Start-Sleep -Seconds 4 }",
        *([f"  if (Test-Path -LiteralPath '{connect}') {{ Start-Process -FilePath '{connect}' }}"] if connect else []),
        "}",
        "$state.Close = $true",
        "foreach ($wait in 1..20) { if ($state.Closed -or -not $state.Shown) { break }; Start-Sleep -Milliseconds 100 }",
        "exit $code",
    ])


def last_install(folder):
    """Log how the last update from Connect ended, once: nothing on the screen tells it when Windows refused it."""
    path = Path(folder) / RESULT
    try:
        code = path.read_text(encoding="utf-8-sig", errors="replace").strip()[:12]
        path.unlink()
    except OSError:
        return None
    done = code in ("0", "1641", "3010")
    log.log(logging.INFO if done else logging.WARNING, "The last update %s (Windows Installer %s, code U21)",
            "went in" if done else "didn't install", code)
    return code
