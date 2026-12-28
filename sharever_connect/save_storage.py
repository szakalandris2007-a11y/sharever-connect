"""How much room Connect's save copies take, and leftovers cleaned at start (0.4.9).

Where Connect keeps save copies, and how many:
- each world's snapshots (<install>/worlds/<key>/snapshots): world_saves.keep — the newest, the newest of each
  kind, 6 automatic + one an hour for 24 h + one a day for 7 days, 3 others + those of the last 24 h, damaged
  ones for 2 days; at most 8 copies of the
  newest save or 2 GB (whichever is more, never above 20 GB) per world; every Save now copy up to 20 GB;
- website backups (<server>/studio/backups/<world>): all of them up to BACKUP_BYTES per world, and the newest
  BACKUP_ZIPS whatever their size (somebody pressed Backup for each: none goes without need);
- crew copies received (handover/replicas): the newest 3 per world (replication.KEEP);
- the save offered to the crew (handover/replicas-out): the newest one per world;
- copies being fetched (handover/crew/pull, Sharever Network's .part files): one per world at a time.
Half-written files (.part, .partial, .tmp) older than ORPHAN_AGE are removed when Connect starts.
"""

import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)

BACKUP_ZIPS = 5
BACKUP_BYTES = 20 * 1024**3
ORPHAN_AGE = 24 * 3600
ORPHAN_SUFFIXES = (".part", ".partial", ".tmp")


def folder_bytes(path):
    total = 0
    try:
        for folder, _, names in os.walk(path, followlinks=False):
            for name in names:
                try:
                    total += (Path(folder) / name).stat().st_size
                except OSError:
                    continue
    except OSError:
        pass
    return total


def prune_backup_zips(folder, keep=BACKUP_ZIPS, cap=BACKUP_BYTES):
    """Keep one world's website backups (.zip) up to ``cap`` bytes together, and always the newest ``keep``.
    Returns the bytes freed."""
    try:
        zips = sorted((item for item in Path(folder).iterdir() if item.is_file() and item.suffix == ".zip"),
                      key=lambda item: item.stat().st_mtime, reverse=True)
    except OSError:
        return 0
    freed = total = 0
    for index, item in enumerate(zips):
        try:
            size = item.stat().st_size
            total += size
            if index < keep or total <= cap:
                continue
            item.unlink()
            log.info("Website backup removed: over the size limit, %d newer ones stay", index)
            freed += size
            item.with_name(item.stem + ".mods.json").unlink(missing_ok=True)   # its mods note (save_mods) goes too
        except OSError:
            continue
    return freed


def sweep_orphans(roots, now=None, age=ORPHAN_AGE):
    """Remove half-written files (ORPHAN_SUFFIXES) older than ``age`` under ``roots``. Returns (count, bytes)."""
    now = time.time() if now is None else now
    count = freed = 0
    for root in roots:
        if root is None or not Path(root).is_dir():
            continue
        for folder, _, names in os.walk(root, followlinks=False):
            for name in names:
                if not name.endswith(ORPHAN_SUFFIXES):
                    continue
                path = Path(folder) / name
                try:
                    stat = path.lstat()
                    if now - stat.st_mtime < age or path.is_symlink():
                        continue
                    path.unlink()
                    count += 1
                    freed += stat.st_size
                except OSError:
                    continue
    if count:
        log.info("Removed %d half-written save copies left over (%d MB) (code B11)", count, freed // 1024**2)
    return count, freed


def usage(world_installs=(), handover=None, server_root=None):
    """Bytes Connect's save copies take: {"snapshots", "backups", "crew", "total"}. ``world_installs`` are
    (install, key) pairs."""
    snapshots = sum(folder_bytes(Path(install) / "worlds" / key / "snapshots") for install, key in world_installs)
    backups = folder_bytes(Path(server_root) / "studio" / "backups") if server_root else 0
    crew = folder_bytes(handover) if handover else 0
    return {"snapshots": snapshots, "backups": backups, "crew": crew, "total": snapshots + backups + crew}
