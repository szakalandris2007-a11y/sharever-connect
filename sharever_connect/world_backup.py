"""Coherent, verified local backup of an owned ARK world."""

import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZIP_STORED, ZipFile

from .ark_worlds import current_map_file, save_stamp
from .preparation_io import PrepareError, check_cancel
from .server_preparation import _check_path


def _chunks(source, cancel):
    while block := source.read(1024 * 1024):
        check_cancel(cancel)
        yield block


def backup_world(root, world, scope, command_id, cancel, progress):
    stamp = save_stamp(world)
    if current_map_file(world, stamp) is None:
        raise PrepareError("Save the world before making a backup.")
    folder = root / "studio" / "backups" / uuid.UUID(scope.world_id).hex
    _check_path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / (str(uuid.UUID(command_id)) + ".zip")
    _check_path(destination)
    if destination.exists():
        raise PrepareError("A local backup already exists for this command.")
    if shutil.disk_usage(folder).free < sum(entry[1] for entry in stamp) + 32 * 1024**2:
        raise PrepareError("There isn’t enough free space for a backup. Free some space and try again.")
    staged = None
    entries = []
    try:
        with NamedTemporaryFile(dir=folder, suffix=".partial", delete=False) as file:
            staged = Path(file.name)
            with ZipFile(file, "w", compression=ZIP_STORED) as archive:
                for name, length, _, _ in stamp:
                    check_cancel(cancel)
                    if "/" in name or "\\" in name:
                        raise PrepareError("The world contains an invalid save name.")
                    digest = hashlib.sha256()
                    path = world.directory / name
                    _check_path(path)
                    with path.open("rb") as source, archive.open("saves/" + name, "w", force_zip64=True) as target:
                        copied = 0
                        for block in _chunks(source, cancel):
                            copied += len(block)
                            if copied > length:
                                raise PrepareError("The world changed during the backup. Try again.")
                            digest.update(block)
                            target.write(block)
                    if copied != length:
                        raise PrepareError("The world changed during the backup. Try again.")
                    entries.append({"name": name, "size": length, "sha256": digest.hexdigest()})
                metadata = json.dumps({"version": 1, "worldId": scope.world_id, "revision": scope.revision,
                                       "hostEpoch": scope.epoch, "map": world.map, "files": entries},
                                      separators=(",", ":"), ensure_ascii=True).encode("ascii")
                archive.writestr("backup.json", metadata)
            file.flush()
            os.fsync(file.fileno())
        progress("Checking the backup")
        with ZipFile(staged) as archive:
            if archive.read("backup.json") != metadata:
                raise PrepareError("The backup didn’t pass Connect’s check. Try again.")
            for entry in entries:
                check_cancel(cancel)
                digest = hashlib.sha256()
                with archive.open("saves/" + entry["name"]) as source:
                    for block in _chunks(source, cancel):
                        digest.update(block)
                if digest.hexdigest() != entry["sha256"]:
                    raise PrepareError("The backup didn’t pass Connect’s check. Try again.")
        if stamp != save_stamp(world):
            raise PrepareError("The world changed during the backup. Try again.")
        check_cancel(cancel)
        # Windows rename is exclusive when the destination already exists.
        if os.name == "nt":
            staged.rename(destination)
        else:
            os.link(staged, destination)
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)
    # 22 Dec: the mods the host ran the world with, beside the zip (never fails the backup).
    from .world_saves import installed_mods
    from . import save_mods
    save_mods.keep(save_mods.for_backup(destination), installed_mods(world))
    # 0.4.9: each website Backup left a zip for good; keep the newest few per world.
    from .save_storage import prune_backup_zips
    prune_backup_zips(folder)
