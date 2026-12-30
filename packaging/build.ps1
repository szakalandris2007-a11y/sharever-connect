# Builds the Sharever Connect MSI from this checkout: the PyInstaller bundle, Sharever Network's engine, the
# license texts (make-msi.py adds them) and the WiX installer. Run it from PowerShell (not Git Bash: Git's own
# OpenSSL DLLs on its PATH would end up in the bundle, which the stray-DLL check below refuses).
#
#   .\packaging\build.ps1 -Netd <path to sharever-netd.exe> -Wix <folder with candle.exe and light.exe> [-Label build17]
#
# Python 3.12 with requirements.txt and pyinstaller==6.22.3 (BUILD.md). The version is AGENT_VERSION in
# sharever_connect/device_protocol.py; -Label only names the file.
param(
    [Parameter(Mandatory = $true)][string]$Netd,
    [Parameter(Mandatory = $true)][string]$Wix,
    [string]$Python = '.\.venv\Scripts\python.exe',
    [string]$Label = ''
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$version = (& $Python -I -c "import sys; sys.path.insert(0, '.'); from sharever_connect.device_protocol import AGENT_VERSION; print(AGENT_VERSION)").Trim()
if ($LASTEXITCODE) { throw "Couldn't read the version" }
# The engine of this source, not one left from an earlier release
$engine = [regex]::Match((Get-Content -Raw 'sharever_network/netd/main.go'), '(?m)^\s*version\s+= "([^"]+)"').Groups[1].Value
$given = "$(& $Netd version)".Trim()
if (-not $engine -or $given -ne "sharever-netd $engine") { throw "$Netd is '$given', this source needs 'sharever-netd $engine' (BUILD.md, step 1)" }
$name = "Sharever-Connect-Setup-x64-$version" + $(if ($Label) { "-$Label" } else { '' }) + '.msi'
& $Python -m PyInstaller --noconfirm --clean --onedir --windowed --noupx --name "Sharever Connect" `
    --icon "$root\sharever_connect\assets\sharever.ico" `
    --add-data "$root\sharever_connect\assets;sharever_connect/assets" `
    --add-data "$root\contracts\connect-wire.v2.json;contracts" `
    --distpath "$root\dist" --workpath "$root\build" --specpath "$root\build" `
    "$root\packaging\entry.py"
if ($LASTEXITCODE) { throw "PyInstaller failed" }
# Reproducible: no OpenSSL picked up from whatever happens to be on PATH (Git's mingw64 once was).
# Python's ssl/_hashlib use the bundled libssl-3.dll/libcrypto-3.dll; Qt uses Windows' Schannel.
$stray = Get-ChildItem 'dist/Sharever Connect/_internal' -Filter 'lib*-x64.dll'
if ($stray) { throw "Unexpected OpenSSL DLLs from the build PATH: $($stray.Name -join ', ')" }
New-Item -ItemType Directory -Force 'dist/Sharever Connect/network' | Out-Null
Copy-Item -Force $Netd 'dist/Sharever Connect/network/sharever-netd.exe'
& $Python packaging/make-msi.py 'dist/Sharever Connect' 'dist/Connect.wxs' 'sharever_connect/assets/sharever.ico'
if ($LASTEXITCODE) { throw "make-msi failed" }
& "$Wix\candle.exe" -nologo -arch x64 -ext WixUIExtension -ext WixUtilExtension -out dist/Connect.wixobj dist/Connect.wxs
if ($LASTEXITCODE) { throw "candle failed" }
& "$Wix\light.exe" -nologo -ext WixUIExtension -ext WixUtilExtension -cultures:en-us -sice:ICE91 `
    -out "dist/$name" dist/Connect.wixobj
if ($LASTEXITCODE) { throw "light failed" }
$msi = Get-Item "dist/$name"
"MSI " + $msi.FullName + " " + $msi.Length + " " + (Get-FileHash $msi).Hash
