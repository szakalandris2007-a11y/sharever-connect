# Third-party notices

Sharever Connect and Sharever Network are licensed under the GNU GPL version 3 (see `LICENSE`), except
Sharever's own artwork below.
They use the components below, each under its own license. Every license listed is compatible with
distributing the combined work under GPL-3.0. The full license texts are in
[`packaging/Third-party licenses/`](packaging/Third-party%20licenses/), and the installer copies that
folder next to the app (`%LOCALAPPDATA%\Sharever Connect\Third-party licenses`).

## Shipped in the Windows app (`Sharever Connect.exe`)

| Component | Version | License | Text |
| --- | --- | --- | --- |
| Python runtime | 3.12 | PSF License | `Python.txt` |
| Qt (Base, SVG, Image Formats) | 6.12.1 | LGPL-3.0, unmodified, as separate replaceable DLLs | `LGPL-3.0.txt`, `GPL-3.0.txt`, `Qt-notice.txt` |
| PySide6 Essentials, Shiboken6 | 6.12.1 | LGPL-3.0 | `pyside6_essentials-…`, `shiboken6-…`, `Qt-notice.txt` |
| cryptography (with OpenSSL inside, Apache-2.0) | 46.0.3 | Apache-2.0 or BSD-3-Clause | `cryptography-46.0.3-LICENSE.txt` |
| cffi (its runtime module, used by cryptography) | 2.1.1 | MIT-0 (asks for no notice) | — |
| jsonschema | 4.26.0 | MIT | `jsonschema-4.26.0-COPYING.txt` |
| jsonschema-specifications | 2025.9.1 | MIT | `jsonschema_specifications-…-COPYING.txt` |
| referencing | 0.37.0 | MIT | `referencing-0.37.0-COPYING.txt` |
| rpds-py | 2026.9.1 | MIT | `rpds_py-…-LICENSE.txt` |
| attrs | 26.1.0 | MIT | `attrs-26.1.0-LICENSE.txt` |
| typing_extensions | 4.16.0 | PSF License | `typing_extensions-4.16.0-LICENSE.txt` |
| psutil | 7.2.2 | BSD-3-Clause | `psutil-7.2.2-LICENSE.txt` |
| pefile | 2024.8.26 | MIT | `pefile-2024.8.26-LICENSE.txt` |
| PyInstaller bootloader | 6.22.3 | GPL-2.0-or-later with the bootloader exception | `PyInstaller.txt` |
| Geist, Geist Mono fonts | — | SIL Open Font License 1.1 | `Geist-OFL-1.1.txt` |
| Phosphor Icons (filled icons) | 2.1.1 | MIT | `Phosphor-Icons-2.1.1-MIT.txt` |

## Shipped in the network engine (`network\sharever-netd.exe`)

| Component | License | Text |
| --- | --- | --- |
| Go standard library and runtime | BSD-3-Clause | `Go-BSD-3-Clause.txt` |
| golang.org/x/crypto, net, sys, time | BSD-3-Clause | `Go-BSD-3-Clause.txt` |
| wireguard-go, golang.zx2c4.com/wireguard/windows, golang.zx2c4.com/wintun | MIT | `WireGuard-MIT.txt` |
| gVisor (gvisor.dev/gvisor) | Apache-2.0 | `gVisor-btree-Apache-2.0.txt` |
| github.com/google/btree | Apache-2.0 | `gVisor-btree-Apache-2.0.txt` |

Exact module versions are pinned in `sharever_network/netd/go.mod` and `go.sum`.

## Not shipped

- **Wintun driver** (`wintun.dll`): only `--mode lan` needs it. `sharever_network/windows/Setup-Wintun.ps1`
  downloads the official build from wintun.net and checks its WireGuard LLC signature; it is redistributable
  unmodified under the Wintun prebuilt-binaries license.
- **Build tools:** PyInstaller (GPL-2.0 with exception) and the WiX Toolset (MS-RL) build the
  installer; WiX itself is not distributed.
- **ARK: Survival Evolved and its dedicated server** are downloaded by the user through Steam / SteamCMD
  under Valve's and Studio Wildcard's own terms. This repository contains no game files or artwork.

## Sharever's own artwork

The map pictures (`sharever_connect/assets/maps/`), the hero pictures (`sharever_connect/assets/hero/`), the pages' own
pictures (`sharever_connect/assets/scenes/`), the creature drawings (`sharever_connect/assets/emblems/creature-*.svg`)
and the installer's pictures made from them (`packaging/installer-art/`) are Sharever's own artwork, made by its owner, also with the help of AI tools.
These pictures are not covered by the GPL. You may pass them on unchanged as part of Sharever Connect;
all other rights are reserved.

## License compatibility

MIT, BSD-3-Clause, PSF, OFL-1.1 (fonts, kept under their own license) and Apache-2.0 are all
compatible with GPL-3.0. Qt and PySide6 are used under LGPL-3.0 as unmodified, separately
replaceable libraries; their source is linked from `Qt-notice.txt`.
