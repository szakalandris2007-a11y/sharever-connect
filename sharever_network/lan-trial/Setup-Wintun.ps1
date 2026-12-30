# Downloads the official Wintun driver library next to sharever-netd.exe and checks its signature.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$target = Join-Path $here 'wintun.dll'
if (Test-Path $target) { Write-Host 'wintun.dll is already present.'; exit 0 }
$zip = Join-Path $env:TEMP 'wintun-0.14.1.zip'
$dir = Join-Path $env:TEMP 'wintun-0.14.1'
Write-Host 'Downloading Wintun 0.14.1 from wintun.net...'
Invoke-WebRequest -UseBasicParsing -Uri 'https://www.wintun.net/builds/wintun-0.14.1.zip' -OutFile $zip
Add-Type -AssemblyName System.IO.Compression.FileSystem
if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }
[IO.Compression.ZipFile]::ExtractToDirectory($zip, $dir)
$dll = Join-Path $dir 'wintun\bin\amd64\wintun.dll'
$sig = Get-AuthenticodeSignature $dll
if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'WireGuard LLC') {
    throw "wintun.dll signature check failed: $($sig.Status) $($sig.SignerCertificate.Subject)"
}
Copy-Item $dll $target
Write-Host "wintun.dll installed (signed by WireGuard LLC). SHA-256: $((Get-FileHash $target).Hash)"
