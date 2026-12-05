# Windows build and installer

Windows 11 x64, Python 3.12, PyInstaller 6.22.3, WiX Toolset 3.14.1 (`candle.exe`, `light.exe`
and the `WixUIExtension` / `WixUtilExtension` DLLs on the PATH or referenced by full path).
Run everything from the repository root.

## 1. Application bundle

```powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
& $python -m pip install "pyinstaller==6.22.3"
$root = (Get-Location).Path
& $python -m PyInstaller --noconfirm --onedir --windowed --noupx --name "Sharever Connect" `
    --icon "$root\sharever_connect\assets\sharever.ico" `
    --add-data "$root\sharever_connect\assets;sharever_connect/assets" `
    --add-data "$root\contracts\connect-contract.v2.json;contracts" `
    --distpath "$root\dist" --workpath "$root\build" --specpath "$root\build" `
    "$root\packaging\entry.py"
```

## 2. MSI

The version comes from `AGENT_VERSION` in `sharever_connect/device_protocol.py`.
Icon and installer art are generated files; regenerate them after changing the brand mark:
`scripts/make_icon.py`, `scripts/make_installer_art.py`.

Sharever Network's engine, `sharever-netd.exe` in serve mode (0.4.0-prototype or later: Connect passes `--reserve-ports`;
built from `sharever_network/netd`, see its
README), goes into the bundle's `network` folder; Connect starts it from `INSTALLFOLDER\network`.
`make-msi.py` refuses to run without it. Release 0.3.0 bundles 0.4.0-prototype from
`Sharever-Network-Prototype-0.4-win64.zip` (zip SHA-256 `dfe765c507734919fc2d4b7aabbce3387c0d6ff471abe1953cce4b26e3afe9ba`,
`sharever-netd.exe` SHA-256 `d40a217ae43aede3a935cd06f0ae22df829668528f7e5752a545f84d17f0e338`).

```powershell
Copy-Item -Recurse -Force 'packaging/Third-party licenses' 'dist/Sharever Connect'
New-Item -ItemType Directory -Force 'dist/Sharever Connect/network' | Out-Null
Copy-Item -Force <path to sharever-netd.exe> 'dist/Sharever Connect/network/sharever-netd.exe'
& $python packaging/make-msi.py 'dist/Sharever Connect' 'dist/Connect.wxs' 'sharever_connect/assets/sharever.ico'
candle.exe -nologo -arch x64 -ext WixUIExtension -ext WixUtilExtension -out dist/Connect.wixobj dist/Connect.wxs
light.exe -nologo -ext WixUIExtension -ext WixUtilExtension -cultures:en-us -sice:ICE91 `
    -out dist/Sharever-Connect-Setup-x64-0.3.0.msi dist/Connect.wixobj
Get-FileHash dist/Sharever-Connect-Setup-x64-0.3.0.msi
```

The MSI installs per user into `%LOCALAPPDATA%\Sharever Connect` (no administrator prompt),
adds a Start menu shortcut, shows Sharever-branded Welcome / Ready / Progress / Finish pages
without a license page, and launches Connect from the Finish page ("Launch Sharever Connect",
checked by default). ICE91 is suppressed because per-user install folders are intentional.
A rebuild gets new MSI package/product codes, so its hash differs from earlier builds.
