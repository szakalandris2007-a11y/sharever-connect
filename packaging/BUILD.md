# Windows build and installer

Windows 11 x64, Python 3.12, Go 1.26 or later, PyInstaller 6.22.3, WiX Toolset 3.14.1 (`candle.exe`, `light.exe`
and the `WixUIExtension` / `WixUtilExtension` DLLs on the PATH or referenced by full path).
Run everything from the repository root.

Build the engine first (step 1). Then `packaging/build.ps1 -Netd <sharever-netd.exe> -Wix <WiX bin folder>
[-Label build17]` runs steps 2 and 3 in one go, with the packages of step 2 installed in `.venv` (from PowerShell,
not Git Bash: Git's OpenSSL DLLs would end up in the bundle, and the script stops when it finds them). `make-msi.py`
copies `LICENSE`, `NOTICE` and `packaging/Third-party licenses` into the bundle itself, so no installer ships
without them.

## 1. Sharever Network's engine

`sharever-netd.exe` is built from `sharever_network/netd` of the same commit as Connect. `go.mod` and `go.sum` pin
its modules; Go downloads them on the first build.

```powershell
$env:GOOS = 'windows'; $env:GOARCH = 'amd64'; $env:CGO_ENABLED = '0'
Push-Location sharever_network/netd
go build -trimpath -ldflags "-s -w" -o ../bin/sharever-netd.exe .
Pop-Location
.\sharever_network\bin\sharever-netd.exe version
```

The version it prints is `version` in `sharever_network/netd/main.go`. Nothing in it changed between 0.5.0 and 0.5.10,
so those Connects carry 0.5.0. A change of the engine raises it: `build.ps1` stops when the file it is given prints
another version than the source has.

## 2. Application bundle

```powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements.txt
& $python -m pip install "pyinstaller==6.22.3"
$root = (Get-Location).Path
& $python -m PyInstaller --noconfirm --clean --onedir --windowed --noupx --name "Sharever Connect" `
    --icon "$root\sharever_connect\assets\sharever.ico" `
    --add-data "$root\sharever_connect\assets;sharever_connect/assets" `
    --add-data "$root\contracts\connect-wire.v2.json;contracts" `
    --distpath "$root\dist" --workpath "$root\build" --specpath "$root\build" `
    "$root\packaging\entry.py"
```

## 3. MSI

The version comes from `AGENT_VERSION` in `sharever_connect/device_protocol.py`.
Icon and installer art are generated files; regenerate them after changing the brand mark:
`scripts/make_icon.py`, `scripts/make_installer_art.py`.

The engine goes into the bundle's `network` folder; Connect starts it from `INSTALLFOLDER\network` in serve mode.
`make-msi.py` refuses to run without it.

```powershell
New-Item -ItemType Directory -Force 'dist/Sharever Connect/network' | Out-Null
Copy-Item -Force sharever_network/bin/sharever-netd.exe 'dist/Sharever Connect/network/sharever-netd.exe'
& $python packaging/make-msi.py 'dist/Sharever Connect' 'dist/Connect.wxs' 'sharever_connect/assets/sharever.ico'
candle.exe -nologo -arch x64 -ext WixUIExtension -ext WixUtilExtension -out dist/Connect.wixobj dist/Connect.wxs
light.exe -nologo -ext WixUIExtension -ext WixUtilExtension -cultures:en-us -sice:ICE91 `
    -out dist/Sharever-Connect-Setup-x64-<version>.msi dist/Connect.wixobj
Get-FileHash dist/Sharever-Connect-Setup-x64-<version>.msi
```

The MSI installs per user into `%LOCALAPPDATA%\Sharever Connect` (no administrator prompt),
and adds Start menu and desktop shortcuts. Its windows are in `packaging/installer_ui.py`: Install, the progress, and
"Connect is ready" with Open Connect. Their pictures come from `scripts/make_installer_art.py`, one for each display scale.
ICE91 is suppressed because per-user install folders are intentional.
A rebuild gets new MSI package/product codes, so its hash differs from earlier builds.

The update manifest Connect checks is written and signed by `packaging/sign-update.py`. The signing key is never in
the repository; a build of your own works without it and simply isn't offered as an update.

## Release checklist

- The gate (`scripts/release_gate.py`, with Go on the PATH) is green on the exact commit the MSI is built from.
- The MSI's version (`AGENT_VERSION`) matches the release name.
- GPL-3.0: the source of that exact commit is published (the public sharever-connect repository) the same day as
  the MSI, under the same version, with `packaging/build.ps1`, `LICENSE`, `NOTICE` and the license texts. No
  signing key, relay key, token or user data goes with it. Push only when the owner says so.
- Settings > About shows the version, the GPL-3.0 line and opens the license texts in the installed copy.
