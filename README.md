# Sharever Connect

Sharever Connect is the Windows app behind [Sharever](https://sharever.app): friends host persistent
game worlds on their own PCs instead of renting a server. ARK: Survival Evolved is the first
supported game.

Connect prepares the game's dedicated server on your PC, starts, saves and stops worlds, applies the
settings you chose on the website, and hands a world over to another friend's PC when needed.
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
| `packaging/` | PyInstaller entry point, MSI generator and third-party license texts |
| `tests/` | The Connect test suite |
| `docs/` | Design notes: device authorization, server preparation, hosting, ARK Studio, admin commands |

## Run from source

Windows 10 or 11 x64 and Python 3.12:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m sharever_connect
```

Open **Settings → Link this PC** and approve the code at [sharever.app/app/devices](https://sharever.app/app/devices).
Preferences and redacted diagnostics live under `%LOCALAPPDATA%\Sharever\Connect`.

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest
$env:QT_QPA_PLATFORM = "offscreen"; .\.venv\Scripts\python.exe -m unittest
```

The network engine has its own Go tests (Go 1.26):

```powershell
cd sharever_network\netd
go test ./...
```

## Build the installer

See [`packaging/BUILD.md`](packaging/BUILD.md) for the PyInstaller bundle and the per-user MSI, and
[`sharever_network/README.md`](sharever_network/README.md) for building `sharever-netd.exe`.

## License

Sharever Connect and Sharever Network are free software: you can redistribute them and/or modify
them under the terms of the GNU General Public License, version 3, as published by the Free Software
Foundation. See [`LICENSE`](LICENSE).

Third-party components keep their own licenses; see [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

"Sharever" and the Sharever mark identify the official project. ARK: Survival Evolved is a trademark
of its respective owner. This project is not affiliated with or endorsed by Studio Wildcard, and it
contains no game files or game artwork.

## Security

Please report vulnerabilities privately; see [`SECURITY.md`](SECURITY.md).
