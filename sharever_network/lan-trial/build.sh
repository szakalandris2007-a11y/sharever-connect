#!/usr/bin/env bash
# Builds the shared-LAN trial package into ../dist/Sharever-LAN-proba (and a ZIP beside it where zip exists).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); out=$here/../dist/Sharever-LAN-proba
rm -rf "$out"; mkdir -p "$out"
(cd "$here/../netd" && GOOS=windows GOARCH=amd64 CGO_ENABLED=0 go build -trimpath -buildvcs=false -ldflags "-s -w" -o "$out/sharever-netd.exe" .)
crlf() { tr -d '\r' < "$1" | sed 's/$/\r/'; }
crlf "$here/Inditas.cmd" > "$out/Inditas.cmd"
crlf "$here/Setup-Wintun.ps1" > "$out/Setup-Wintun.ps1"
{ printf '\xEF\xBB\xBF'; crlf "$here/Olvass-el.txt"; } > "$out/Olvass-el.txt"
cp "$here/../../LICENSE" "$out/LICENSE.txt"
sha256sum "$out/sharever-netd.exe"
if command -v zip >/dev/null; then (cd "$out/.." && rm -f Sharever-LAN-proba.zip && zip -qr Sharever-LAN-proba.zip Sharever-LAN-proba); fi
