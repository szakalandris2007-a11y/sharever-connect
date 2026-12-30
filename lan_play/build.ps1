# Builds the trial app into dist\Sharever LAN: PyInstaller's folder, the engine and Wintun (signed by WireGuard LLC).
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:CGO_ENABLED = '0'
Push-Location sharever_network/netd
go build -trimpath -buildvcs=false -ldflags '-s -w' -o "$root\build\lan\sharever-netd.exe" .
if ($LASTEXITCODE) { throw 'go build failed' }
Pop-Location
python -m PyInstaller --noconfirm --clean --onedir --windowed --noupx --uac-admin --name 'Sharever LAN' `
    --icon "$root\sharever_connect\assets\sharever.ico" `
    --add-data "$root\sharever_connect\assets;sharever_connect/assets" `
    --add-data "$root\lan_play\scenes;lan_play/scenes" `
    --add-data "$root\contracts\connect-wire.v2.json;contracts" `
    --paths $root --distpath "$root\dist" --workpath "$root\build" --specpath "$root\build" "$root\lan_play\entry.py"
if ($LASTEXITCODE) { throw 'PyInstaller failed' }
$out = "$root\dist\Sharever LAN"
Copy-Item "$root\build\lan\sharever-netd.exe" $out
Copy-Item "$root\sharever_network\lan-trial\Setup-Wintun.ps1" "$root\build\lan"
& "$root\build\lan\Setup-Wintun.ps1"
Copy-Item "$root\build\lan\wintun.dll" $out
$licenses = New-Item -ItemType Directory -Force "$out\Licenses"
Copy-Item "$env:TEMP\wintun-0.14.1\wintun\LICENSE.txt" "$licenses\Wintun.txt"
Copy-Item "$root\packaging\Third-party licenses\*" $licenses -Recurse
Copy-Item "$root\LICENSE" "$licenses\Sharever.txt"
[IO.File]::WriteAllText("$out\Olvass-el.txt", (([IO.File]::ReadAllText("$root\lan_play\Olvass-el.txt")) -replace "`r?`n", "`r`n"), (New-Object Text.UTF8Encoding $true))
