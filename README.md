# Sharever Connect

Sharever Connect is the Windows app behind [Sharever](https://sharever.app): friends host persistent
game worlds on their own PCs instead of renting a server. ARK: Survival Evolved is the first
supported game.

You sign in, make worlds, change their settings and mods, and manage friends and crews in Connect. It
prepares the game's dedicated server on your PC, starts, saves and stops worlds, and hands a world over
to another friend's PC when needed.
Sharever Network (`sharever_network/`) gives the crew a private encrypted LAN, so the world shows up
in the game's LAN list without any router setup.

This repository contains the Windows app and the network engine. The Sharever website, its database
and its APIs are a separate service and are not part of this repository. Connect talks to it only
through the device contract in [`contracts/connect-contract.v2.json`](contracts/connect-contract.v2.json).

## What's here

| Path | What it is |
| --- | --- |
| `sharever_connect/` | The Windows app (Python 3.12, PySide6 / Qt 6) |
| `sharever_network/` | Sharever Network: the Go engine `sharever-netd` (WireGuard + Wintun) and its Python supervisor |
| `contracts/` | The pinned device contract and the ARK settings catalog |
| `packaging/` | The installer build (`build.ps1`), PyInstaller entry point, MSI generator and third-party license texts |
| `scripts/` | The release gate and the generators for icons, catalogs and error texts |
| `tests/` | The Connect test suite |
| `docs/` | Design notes: device authorization, server preparation, hosting, ARK Studio, admin commands |

## Run from source

Windows 10 or 11 x64 and Python 3.12:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m sharever_connect
```

Pick a name in the app, or sign in with Google; that links this PC to your account. Your linked PCs are
under **Settings > Account**.
Preferences and redacted diagnostics live under `%LOCALAPPDATA%\Sharever\Connect`.

## Tests

```powershell
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe -m unittest discover -s tests -t .
```

The frame-timing tests are budgeted for a 240 Hz PC and can fail on a slower one. `scripts/release_gate.py` runs
everything a release needs: the version, the contract, this suite and the engine's tests. It runs the suite in parts
side by side (`--parts 3`), then the modules that measure time on their own; `scripts/suite_parts.py` says which is where.

The network engine has its own Go tests (Go 1.26 or later):

```powershell
cd sharever_network\netd
go test ./...
```

## Build the installer

See [`packaging/BUILD.md`](packaging/BUILD.md): the engine `sharever-netd.exe`, the PyInstaller bundle and the
per-user MSI.

## License

Sharever Connect and Sharever Network are free software: you can redistribute them and/or modify
them under the terms of the GNU General Public License, version 3 (GPL-3.0), as published by the Free
Software Foundation. See [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).
Sharever's own artwork (map, hero and page pictures, creature drawings) is the exception: it is not covered by the GPL
(see `NOTICE`).

Third-party components keep their own licenses; the texts are in
[`packaging/Third-party licenses`](packaging/Third-party%20licenses/).

"Sharever" and the Sharever mark identify the official project. ARK: Survival Evolved is a trademark
of its respective owner. This project is not affiliated with or endorsed by Studio Wildcard, and it
contains no game files or game artwork.

## Security

Please report vulnerabilities privately: open the repository's **Security** tab on GitHub and choose
**Report a vulnerability**.
