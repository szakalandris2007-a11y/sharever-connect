"""The Windows dependency packages used by the ARK SE dedicated executable."""

import re
from pathlib import Path
from tempfile import TemporaryDirectory

import pefile

from .game_discovery import pe_machine
from .preparation_io import PrepareError, check_cancel, download, require_publisher, run_setup, run_tool, system_tool

_VC12 = frozenset(("msvcp120.dll", "msvcr120.dll"))
_VC14 = frozenset(("msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "vcruntime140.dll",
                   "vcruntime140_1.dll", "concrt140.dll", "vcomp140.dll"))
_DIRECTX = frozenset(("x3daudio1_7.dll", "xapofx1_5.dll", "xinput1_3.dll", "xaudio2_7.dll",
                     "d3dcompiler_43.dll", "d3dx9_43.dll", "d3dx11_43.dll"))
_HOSTS = {"aka.ms", "download.microsoft.com", "download.visualstudio.microsoft.com"}
_MICROSOFT = {"Microsoft Corporation", "Microsoft Windows"}


def direct_imports(executable):
    try:
        with pefile.PE(str(executable), fast_load=True) as image:
            image.parse_data_directories(directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]])
            names = tuple(sorted({entry.dll.decode("ascii").lower() for entry in image.DIRECTORY_ENTRY_IMPORT}))
            if not names or any(not re.fullmatch(r"[a-z0-9._-]+\.dll", name) for name in names):
                raise ValueError
            return names
    except (OSError, ValueError, AttributeError, pefile.PEFormatError) as error:
        raise PrepareError("Windows couldn’t check the extra files the ARK server needs. Restart your PC, then try "
                           "again.") from error


def missing_imports(executable, names):
    return {name for name in names if not name.startswith(("api-ms-win-", "ext-ms-win-"))
            and pe_machine(executable.parent / name) != 0x8664 and pe_machine(system_tool(name)) != 0x8664}


def _install_vc(url, name, directory, cancel, progress):
    package = directory / name
    download(url, package, hosts=_HOSTS, limit=64 * 1024**2, cancel=cancel, progress=progress)
    require_publisher(package, _MICROSOFT)
    code = run_setup(package, ["/install", "/quiet", "/norestart"], cancel)
    if code in (1641, 3010):
        raise PrepareError("A Microsoft component Connect installed needs a Windows restart. Restart your PC, then "
                           "press "
                           "Get this PC ready on Home again.")
    if code not in (0, 1638):
        raise PrepareError(f"A Microsoft component didn’t install (code {code}). Approve the Windows prompt if one "
                           "appears, then try again.")


def _install_directx(directory, cancel, progress):
    package = directory / "directx_Jun2010_redist.exe"
    url = ("https://download.microsoft.com/download/8/4/a/"
           "84a35bf1-dafe-4ae8-82af-ad2ae20b6b14/directx_Jun2010_redist.exe")
    download(url, package, hosts=_HOSTS, limit=128 * 1024**2, cancel=cancel, progress=progress)
    require_publisher(package, _MICROSOFT)
    payload = directory / "directx"
    payload.mkdir()
    code = run_tool(package, ["/Q", "/C", f"/T:{payload}"], cancel, lambda _: None, timeout=600)
    setup = payload / "DXSETUP.exe"
    if code or not setup.is_file():
        raise PrepareError("Connect couldn’t unpack Microsoft’s DirectX files. Check free space, then try again.")
    require_publisher(setup, _MICROSOFT)
    code = run_setup(setup, ["/silent"], cancel)
    if code:
        raise PrepareError(f"Microsoft DirectX setup didn’t finish (code {code}). Approve the Windows prompt if one "
                           "appears, then try again.")


def ensure_dependencies(executable, managed_tools, cancel, stage, progress):
    names = direct_imports(executable)
    missing = missing_imports(executable, names)
    if unknown := missing - _VC12 - _VC14 - _DIRECTX:
        raise PrepareError("The ARK server is missing a Windows file it needs: " + ", ".join(sorted(unknown)))
    if missing:
        with TemporaryDirectory(prefix="runtime-", dir=managed_tools) as folder:
            directory = Path(folder)
            if missing & _VC12:
                stage("Installing Microsoft Visual C++ 2013 x64")
                _install_vc("https://aka.ms/highdpimfc2013x64enu", "vc2013-x64.exe", directory, cancel, progress)
            if missing & _VC14:
                stage("Installing Microsoft Visual C++ v14 x64")
                _install_vc("https://aka.ms/vc14/vc_redist.x64.exe", "vc14-x64.exe", directory, cancel, progress)
            if missing & _DIRECTX:
                stage("Installing Microsoft DirectX side-by-side components")
                _install_directx(directory, cancel, progress)
    check_cancel(cancel)
    if missing := missing_imports(executable, names):
        raise PrepareError("A Windows file the ARK server needs is still missing after setup: "
                           "" + ", ".join(sorted(missing)))
    return names
