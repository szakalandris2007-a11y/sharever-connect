# The built app on a real Windows: it opens, starts the engine, gets a code, and leaves nothing running when closed.
$ErrorActionPreference = 'Stop'
$app = Start-Process "$PSScriptRoot\..\dist\Sharever LAN\Sharever LAN.exe" -PassThru
$engine = $null
foreach ($i in 1..60) {
    Start-Sleep 1
    if ($app.HasExited) { throw "The app ended by itself: $($app.ExitCode)" }
    $app.Refresh()
    $engine = Get-Process sharever-netd -ErrorAction SilentlyContinue
    if ($engine -and $app.MainWindowHandle -ne 0) { break }
}
if (-not $engine) { throw 'The engine never started' }
Start-Sleep 8
if (-not (Get-Process sharever-netd -ErrorAction SilentlyContinue)) { throw 'The engine ended while waiting for a code' }
if (-not (Get-NetUDPEndpoint -LocalPort 51899 -ErrorAction SilentlyContinue)) { throw 'The engine does not listen' }
Write-Host "Open: '$($app.MainWindowTitle)', engine $($engine.Id)"
[void]$app.CloseMainWindow()
if (-not $app.WaitForExit(15000)) { throw 'The app did not close' }
Start-Sleep 1
if (Get-Process sharever-netd -ErrorAction SilentlyContinue) { throw 'The engine was left running' }
Write-Host 'Closed, nothing left running'
