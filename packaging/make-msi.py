"""Generate the WiX 3 source for the per-user Sharever Connect MSI.

Usage: python packaging/make-msi.py <PyInstaller dist folder> <output .wxs> <icon .ico>

Sharever Network's engine must already be in the dist folder as network/sharever-netd.exe
(installed to INSTALLFOLDER/network/sharever-netd.exe, where Connect looks for it).

The installer shows Sharever-branded Welcome / Ready / Progress / Finish pages
(no license page) and launches Connect from the Finish page by default.
Link with: light -ext WixUIExtension -ext WixUtilExtension -cultures:en-us
"""

from pathlib import Path
import shutil
import sys
import uuid
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from sharever_connect.device_protocol import AGENT_VERSION  # noqa: E402  single version source

payload = Path(sys.argv[1]).resolve()
source = Path(sys.argv[2])
icon = Path(sys.argv[3]).resolve()
art = Path(__file__).resolve().parent / "installer-art"
namespace = "http://schemas.microsoft.com/wix/2006/wi"
ET.register_namespace("", namespace)
identity = uuid.UUID("88f3f559-91a6-4710-a11e-9437b55b9d1c")


def node(parent, tag, text=None, **attrs):
    element = ET.SubElement(parent, f"{{{namespace}}}{tag}", attrs)
    if text is not None:
        element.text = text
    return element


def stable_id(prefix, key):
    return prefix + uuid.uuid5(identity, key).hex


def bundle_licenses(folder):
    """Every installer carries Connect's own LICENSE and NOTICE and the third-party license texts (21 Dec: it
    was a manual copy before, easy to skip). Settings > About > Open-source licenses opens the folder."""
    shutil.copytree(ROOT / "packaging" / "Third-party licenses", folder / "Third-party licenses", dirs_exist_ok=True)
    for name in ("LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, folder / "Third-party licenses" / f"Sharever-Connect-{name}.txt")
    if any(folder.rglob("wintun.dll")):   # the Wintun driver isn't part of Connect; if it ever ships, so does its license
        assert any((folder / "Third-party licenses").glob("Wintun*")), "add Wintun's license to Third-party licenses"


# Files older installers put into Connect's folder that Connect no longer has. An update leaves them there: Windows
# Installer counts a folder's files as one component, which the new version still has. So each is removed by name,
# from its own folder below INSTALLFOLDER, and nothing else ever is. The two OpenSSL libraries came along by
# accident once (0.4.8, from Git's folder on the build PC's PATH), and Qt went on using them wherever they lay.
GONE = (
    "_internal/libcrypto-3-x64.dll",
    "_internal/libssl-3-x64.dll",
    "_internal/PySide6/plugins/tls/qopensslbackend.dll",
    "_internal/sharever_connect/assets/ark-creatures-v1.json",
    "_internal/sharever_connect/assets/sharever-mark.svg",
    "_internal/sharever_connect/assets/hero/signin-scene-1920.jpg",
    "_internal/sharever_connect/assets/hero/signin-scene-2880.jpg",
    "_internal/sharever_connect/assets/hero/signin-scene-3840.jpg",
    *(f"_internal/sharever_connect/assets/hero/art-{page}-dusk@{size}x.png" for page in ("home", "support")
      for size in ("1", "1.5", "2", "3")),   # up to 0.5.2
    *(f"_internal/sharever_connect/assets/scenes/vote-{game}.jpg" for game in ("minecraft", "palworld", "terraria",
                                                                               "valheim")),   # 0.5.6's first builds
    "Third-party licenses/pyside6_essentials-6.12.1-LicenseRef-Qt-Commercial.txt.txt",
    "Third-party licenses/shiboken6-6.12.1-LicenseRef-Qt-Commercial.txt.txt",
)


def without_qt_openssl(folder):
    """Qt talks to sharever.app through Windows' own TLS (Schannel). Its OpenSSL plugin only looks for an OpenSSL that
    happens to lie around on the PC, of any age, so it isn't shipped."""
    tls = folder / "_internal" / "PySide6" / "plugins" / "tls"
    assert (tls / "qschannelbackend.dll").is_file(), "Qt's Schannel plugin is missing: no connection would work"
    (tls / "qopensslbackend.dll").unlink(missing_ok=True)


root = ET.Element(f"{{{namespace}}}Wix")
product = node(root, "Product", Id="*", Name="Sharever Connect", Language="1033",
               Version=AGENT_VERSION, Manufacturer="Sharever", UpgradeCode=str(identity))
node(product, "Package", InstallerVersion="500", Compressed="yes", Platform="x64",
     InstallScope="perUser", InstallPrivileges="limited",
     Description="Sharever Connect for Windows", Manufacturer="Sharever")
# The new version is installed before the old one is removed (afterInstallExecute). The old version's
# removal then leaves alone every component the new one shares with it, the "cleanup" component
# included, so an update keeps Connect's sign-in, settings and Sharever Network's key. (With the default
# schedule the old version was removed first, and its cleanup deleted them: every update meant linking
# this PC again.)
# AllowSameVersionUpgrades: a rebuilt installer of the same version replaces the installed one (one entry in
# Installed apps) instead of being installed next to it.
node(product, "MajorUpgrade", Schedule="afterInstallExecute", AllowSameVersionUpgrades="yes",
     DowngradeErrorMessage="A newer version of Sharever Connect is already installed.")
node(product, "MediaTemplate", EmbedCab="yes")
# Sharever Network's engine runs apart from Connect's window. An update started from Connect stops it with
# Connect; a manual install while Connect runs stops it here, before its file is replaced (no "files in
# use", no old engine left running). Connect starts the new one, and replaces an older one it still finds.
util = "http://schemas.microsoft.com/wix/UtilExtension"
ET.register_namespace("util", util)
ET.SubElement(product, f"{{{util}}}CloseApplication", Id="StopShareverNetwork", Target="sharever-netd.exe",
              CloseMessage="no", RebootPrompt="no", TerminateProcess="0", Description="Sharever Network")
node(product, "Icon", Id="ConnectIcon", SourceFile=str(icon))
node(product, "Property", Id="ARPPRODUCTICON", Value="ConnectIcon")
node(product, "Property", Id="ARPURLINFOABOUT", Value="https://sharever.app")
node(product, "Property", Id="ARPNOMODIFY", Value="1")

# Branded pages and "Launch Sharever Connect" on the Finish page (checked by default).
node(product, "WixVariable", Id="WixUIBannerBmp", Value=str(art / "banner.bmp"))
node(product, "WixVariable", Id="WixUIDialogBmp", Value=str(art / "dialog.bmp"))
node(product, "Property", Id="WIXUI_EXITDIALOGOPTIONALCHECKBOXTEXT", Value="Launch Sharever Connect")
node(product, "Property", Id="WIXUI_EXITDIALOGOPTIONALCHECKBOX", Value="1")
node(product, "Property", Id="WixShellExecTarget", Value="[#ConnectExe]")
node(product, "CustomAction", Id="LaunchConnect", BinaryKey="WixCA", DllEntry="WixShellExec", Impersonate="yes")
# An update started from Connect (msiexec /passive ... SC_RELAUNCH=1) opens Connect again when it's done.
sequence = node(product, "InstallExecuteSequence")
node(sequence, "Custom", 'SC_RELAUNCH = "1" AND NOT REMOVE', Action="LaunchConnect", After="InstallFinalize")
ui = node(product, "UI", Id="ShareverUI")
for style, size, bold in (("WixUI_Font_Normal", "8", None), ("WixUI_Font_Bigger", "12", None),
                          ("WixUI_Font_Title", "9", "yes")):
    attrs = {"Id": style, "FaceName": "Segoe UI", "Size": size}
    if bold:
        attrs["Bold"] = bold
    node(ui, "TextStyle", **attrs)
node(ui, "Property", Id="DefaultUIFont", Value="WixUI_Font_Normal")
node(ui, "Property", Id="WixUI_Mode", Value="Minimal")
for dialog in ("ErrorDlg", "FatalError", "FilesInUse", "MsiRMFilesInUse", "PrepareDlg", "ProgressDlg",
               "ResumeDlg", "UserExit", "WelcomeDlg", "VerifyReadyDlg", "MaintenanceWelcomeDlg",
               "MaintenanceTypeDlg"):
    node(ui, "DialogRef", Id=dialog)
for dialog, control, event, value, order, condition in (
        ("ExitDialog", "Finish", "EndDialog", "Return", "999", "1"),
        ("ExitDialog", "Finish", "DoAction", "LaunchConnect", "1",
         "WIXUI_EXITDIALOGOPTIONALCHECKBOX = 1 and NOT Installed"),
        ("WelcomeDlg", "Next", "NewDialog", "VerifyReadyDlg", "1", "1"),
        ("VerifyReadyDlg", "Back", "NewDialog", "WelcomeDlg", "1", "NOT Installed"),
        ("VerifyReadyDlg", "Back", "NewDialog", "MaintenanceTypeDlg", "2", "Installed"),
        ("MaintenanceWelcomeDlg", "Next", "NewDialog", "MaintenanceTypeDlg", "1", "1"),
        ("MaintenanceTypeDlg", "RepairButton", "NewDialog", "VerifyReadyDlg", "1", "1"),
        ("MaintenanceTypeDlg", "RemoveButton", "NewDialog", "VerifyReadyDlg", "1", "1"),
        ("MaintenanceTypeDlg", "Back", "NewDialog", "MaintenanceWelcomeDlg", "1", "1")):
    node(ui, "Publish", condition, Dialog=dialog, Control=control, Event=event, Value=value, Order=order)
node(product, "UIRef", Id="WixUI_Common")

target = node(product, "Directory", Id="TARGETDIR", Name="SourceDir")
local = node(target, "Directory", Id="LocalAppDataFolder")
install = node(local, "Directory", Id="INSTALLFOLDER", Name="Sharever Connect")
program_menu = node(target, "Directory", Id="ProgramMenuFolder")
desktop = node(target, "Directory", Id="DesktopFolder", Name="Desktop")
feature = node(product, "Feature", Id="Connect", Title="Sharever Connect", Level="1")


def component(directory, key):
    component_id = stable_id("C_", key)
    element = node(directory, "Component", Id=component_id,
                   Guid=str(uuid.uuid5(identity, key)), Win64="yes")
    node(element, "RegistryValue", Root="HKCU", Key=r"Software\Sharever\ConnectInstaller",
         Name=component_id, Type="integer", Value="1", KeyPath="yes")
    node(feature, "ComponentRef", Id=component_id)
    return element


def add_payload(path, directory):
    key = path.relative_to(payload).as_posix()
    element = component(directory, "files/" + key)
    node(element, "RemoveFolder", Id=stable_id("R_", key), On="uninstall")
    for gone in GONE:
        folder, _, name = gone.rpartition("/")
        if folder == key:
            assert not (path / name).exists(), f"{gone} is shipped again: take it off GONE"
            node(element, "RemoveFile", Id=stable_id("G_", gone), Name=name, On="install")
            removed.add(gone)
    for item in sorted(path.iterdir()):
        relative = item.relative_to(payload).as_posix()
        if item.is_dir():
            child = node(directory, "Directory", Id=stable_id("D_", relative), Name=item.name)
            add_payload(item, child)
        else:
            file_id = "ConnectExe" if relative == "Sharever Connect.exe" else stable_id("F_", relative)
            node(element, "File", Id=file_id, Source=str(item))


assert (payload / "Sharever Connect.exe").is_file()
assert (payload / "network" / "sharever-netd.exe").is_file(), "copy sharever-netd.exe (serve mode) to network\\"
assert (art / "banner.bmp").is_file() and (art / "dialog.bmp").is_file(), "run scripts/make_installer_art.py"
bundle_licenses(payload)
without_qt_openssl(payload)
removed = set()
add_payload(payload, install)
assert removed == set(GONE), f"no folder to remove {set(GONE) - removed} from"
shortcut = component(program_menu, "shortcut")
link = node(shortcut, "Shortcut", Id="ConnectShortcut", Name="Sharever Connect",
            Target="[INSTALLFOLDER]Sharever Connect.exe", WorkingDirectory="INSTALLFOLDER", Icon="ConnectIcon")
# The same AppUserModelID Connect sets for itself (app_identity.py): notifications show its name and icon.
node(link, "ShortcutProperty", Key="System.AppUserModel.ID", Value="Sharever.Connect")
# build13 (the owner: an icon on the desktop, like other apps). Its own component with a GUID made from a fixed
# key: an upgrade (MajorUpgrade) replaces it instead of adding a second one, and uninstalling removes it.
on_desktop = component(desktop, "desktop-shortcut")
desk_link = node(on_desktop, "Shortcut", Id="ConnectDesktopShortcut", Name="Sharever Connect",
                 Target="[INSTALLFOLDER]Sharever Connect.exe", WorkingDirectory="INSTALLFOLDER", Icon="ConnectIcon")
node(desk_link, "ShortcutProperty", Key="System.AppUserModel.ID", Value="Sharever.Connect")

# Uninstalling from Windows Settings also works when Connect itself can't start: Windows Installer
# removes Connect's sign-in, settings, logs and Sharever Network's key, and the registry entries
# Connect and Windows made for it. World saves and server files (Connect\hosting and any server
# folder the user chose) are kept: only Remove Sharever Connect in the app deletes those, on request.
# RemoveFolderEx reads each folder from a property; the paths are recorded at install time and read
# back with a RegistrySearch, because directory properties aren't resolved yet when it runs.
UTIL = "http://schemas.microsoft.com/wix/UtilExtension"
ET.register_namespace("util", UTIL)
CLEANUP = (("SC_STATE", "StateFolder", r"[LocalAppDataFolder]Sharever\Connect\state"),
           ("SC_LOGS", "LogsFolder", r"[LocalAppDataFolder]Sharever\Connect\logs"),
           ("SC_RUNTIME", "RuntimeFolder", r"[LocalAppDataFolder]Sharever\Connect\runtime"),
           ("SC_CREATURES", "CreaturesFolder", r"[LocalAppDataFolder]Sharever\Connect\creatures"),
           ("SC_NETWORK", "NetworkFolder", r"[AppDataFolder]Sharever\Network"))
STATE_REMOVED = ("own-steam.dpapi", "commands-v2.sqlite3*", "claims.json", "start-steps.json",
                 "startup-times.json", "world-memory.json", "preferences.json", "*.tmp")
INSTALLER_KEY = r"Software\Sharever\ConnectInstaller"
cleanup = component(install, "cleanup")
for prop, name, value in CLEANUP:
    node(cleanup, "RegistryValue", Root="HKCU", Key=INSTALLER_KEY, Name=name, Type="string", Value=value)
    found = node(product, "Property", Id=prop, Secure="yes")
    node(found, "RegistrySearch", Id=stable_id("S_", name), Root="HKCU", Key=INSTALLER_KEY, Name=name, Type="raw")
    if prop == "SC_STATE":
        # Not the whole state folder: what Connect knows about the worlds on this PC (which folder is
        # which world, the saves it packed as host, the crew copies) stays with the kept saves, so a
        # Connect installed again finds them (0.4.8: a reinstall lost TEST2's only save record). The
        # command journal and per-run state go. uninstall.SAVE_KNOWLEDGE lists what stays. So does this PC's key
        # (0.5.6): it may be the only thing that opens the account, Windows Settings can't warn about that, and only
        # this Windows user can read it. Settings > Remove in Connect takes it too, after saying what that means.
        for pattern in STATE_REMOVED:
            node(cleanup, "RemoveFile", Id=stable_id("F_", pattern), Property=prop, Name=pattern, On="uninstall")
        continue
    ET.SubElement(cleanup, f"{{{UTIL}}}RemoveFolderEx", {"Id": stable_id("X_", name), "On": "uninstall",
                                                        "Property": prop})
for key in (r"Software\Classes\AppUserModelId\Sharever.Connect",
            r"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings\Sharever.Connect"):
    node(cleanup, "RemoveRegistryKey", Id=stable_id("K_", key), Root="HKCU", Key=key, Action="removeOnUninstall")
ET.indent(root)
ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)
