"""Write assets/ark-creatures-v2.json: what ARK's own files say about its creatures and maps, for one ARK
build.

usage: python scripts/make_ark_creatures.py <the folder that holds server/ and verified-build.json>

Reads only the server's files, takes about a minute. It is a head start and nothing more: a PC with another build reads
its own files (sharever_connect/creature_files.py), so an old list is never wrong, only unused. Run it before a release
when ARK had an update.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sharever_connect import creature_files as files  # noqa: E402


def main(install):
    content = Path(install) / "server/ShooterGame/Content"
    build = files.versions(install, [])["0"]
    if not build:
        raise SystemExit("Connect has no receipt for this server, so its build isn't known.")
    classes, looked, skipped = [], 0, 0
    for folder in files.game_folders(content):
        found, some, bad = files.scan_folder(content, folder, "0")
        classes, looked, skipped = classes + found, looked + some, skipped + bad
    facts = {}
    creatures, broken = files.creatures(classes, facts, [])
    files.add_maps(content, classes, facts)
    maps = sum(key.startswith(files.A_MAP) and bool(says["used"]) for key, says in facts.items())
    if skipped or broken:
        raise SystemExit(f"{skipped + broken} files could not be read: check the server files first.")
    files.SHIPPED.write_text(files.as_text(content, "0", build, classes, facts, looked, 0) + "\n", encoding="utf-8",
                             newline="\n")
    print(f"ARK build {build}: {looked} files, {len(creatures)} creatures, {maps} maps, "
          f"{files.SHIPPED.stat().st_size >> 10} KB")


if __name__ == "__main__":
    main(sys.argv[1])
