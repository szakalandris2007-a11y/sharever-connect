"""End-to-end check: prepare a managed ARK SE server through Connect's own code path.

Usage: python scripts/e2e_prepare.py [ROOT]   (default: %LOCALAPPDATA%\\Sharever\\Connect\\hosting)
Prints one timestamped line per progress change. Never prints credentials.
"""

import os
import sys
import threading
import time
from pathlib import Path

from sharever_connect.game_discovery import discover
from sharever_connect.server_preparation import prepare_server


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(os.environ["LOCALAPPDATA"]) / "Sharever/Connect/hosting"
    started = time.monotonic()
    inventory = discover(managed=root)
    owned = {root / "server", root / "steamcmd"}
    protected = (*inventory.steam_roots, *inventory.libraries,
                 *(item.root for item in inventory.installations
                   if item.root not in owned or item.kind not in ("Sharever-managed server", "tool")))
    last = [None]

    def report(progress):
        line = (progress.stage, getattr(progress, "detail", ""))
        if line != last[0]:
            last[0] = line
            print(f"[{time.monotonic() - started:8.1f}s] {progress.stage} {line[1]}", flush=True)

    prepared = prepare_server(root, protected=protected, cancel=threading.Event(), report=report)
    print(f"DONE in {time.monotonic() - started:.1f}s build={prepared.build.build} "
          f"manifest={prepared.build.depot_manifest} exe_sha256={prepared.executable_sha256}", flush=True)


if __name__ == "__main__":
    main()
