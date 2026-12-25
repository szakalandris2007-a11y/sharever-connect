"""Qt-independent preparation, transactional INI apply, and launch gating."""

import logging
import hashlib
import io
import json
import os
import re
import struct
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from .ark_process import uses_executable
from .ark_studio_config import (
    FILES, MOD_ID, SAFE_INI_SIZE, Configuration, Preparation, Scope, Ini, _identity, _ids, _keys,
    decode_ini, launch, overlay,
)
from .ark_workshop import _metadata, _unreal_string
from .ark_worlds import World, check_install, prepared_build, read_record, save_stamp, write_record
from .device_protocol import validate
from .preparation_io import PrepareError, PrepareCancelled, check_cancel, replace_file
from .server_preparation import Progress, _check_path, _require_space, install_lock, verified_executable

# A prepare receipt this young carries over to a newer host epoch without asking Steam again (a takeover).
CARRY_OVER_SECONDS = 30 * 60



@dataclass(frozen=True)
class Start:
    preparation: Preparation
    flags: tuple[str, ...]

    @classmethod
    def parse(cls, scope, data):
        if not _keys(data, ("game", "mapId", "branch", "mods", "launch", "hostEpoch", "requires")):
            raise PrepareError("Invalid Studio start payload.")
        _identity(scope, data)
        requires = data["requires"]
        if (not _keys(requires, ("preparedRevision", "appliedRevision"))
                or any(type(value) is not int or value != scope.revision for value in requires.values())):
            raise PrepareError("This world’s settings aren’t ready yet. Start the world again.")
        prep = Preparation.parse(scope, {key: data[key] for key in ("game", "mapId", "branch", "mods", "hostEpoch")})
        branch, flags = launch(data["launch"])
        if branch != prep.branch:
            raise PrepareError("The launch and preparation branches disagree.")
        return cls(prep, flags)


def _raw(path, *, limit=SAFE_INI_SIZE):
    _check_path(path)
    try:
        with path.open("rb") as file:
            data = file.read(limit + 1)
    except FileNotFoundError:
        return None
    if len(data) > limit:
        raise PrepareError("A local Studio file exceeds the supported size.")
    return data


def _digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _desired_digest(configuration):
    return _digest(json.dumps([configuration.documents, configuration.flags, configuration.desired_ids],
                              ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _asked(plan):
    """What sharever.app asked for in a plan: everything but the server files it was made with here."""
    return {key: value for key, value in plan.items() if key not in ("build", "depot")}


def _atomic(path, data):
    _check_path(path)
    if data is None:
        path.unlink(missing_ok=True)
        return
    pending = None
    try:
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            pending = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        replace_file(pending, path)
    finally:
        if pending is not None:
            pending.unlink(missing_ok=True)


def _json(path):
    data = _raw(path, limit=8 * 1024**2)
    return json.loads(data) if data is not None else None


def numbered(report, index, total):
    """Progress for mod ``index`` of ``total``: "Mod 2 of 5: Downloading Workshop item"."""
    def forward(update):
        if isinstance(update, Progress):
            counted = update.total is None   # the mods so far count on the card's bar
            report(replace(update, stage=f"Mod {index} of {total}: {update.stage}",
                           done=index - 1 if counted else update.done, total=total if counted else update.total))
        else:
            report(Progress(f"Mod {index} of {total}: {update}", index - 1, total))
    return forward


def world_mods(install, world_id):
    """The Workshop item ids prepared for a Studio world on this install, in load order ([] if none)."""
    try:
        receipt = read_record(Path(install) / "studio" / f"prepared-{world_id}.json")
        order = receipt["plan"]["order"] if isinstance(receipt, dict) else []
        return [item for item in order if isinstance(item, str) and MOD_ID.fullmatch(item)][:64]
    except (OSError, ValueError, KeyError, TypeError, PrepareError):
        return []


def mod_name(install, number):
    """The mod's own name from its installed mod.info, or None."""
    try:
        if not isinstance(number, str) or not MOD_ID.fullmatch(number):
            return None
        name, _ = _unreal_string(io.BytesIO(_metadata(
            Path(install) / "server/ShooterGame/Content/Mods" / number / "mod.info")))
        return " ".join(name.split())[:60] or None
    except (OSError, ValueError, PrepareError, struct.error):
        return None


class StudioEngine:
    """The caller supplies the authorized world/revision. No remote action is inferred."""

    def __init__(self, install, newest=None):
        """``newest(ids)``: {id: the newest version on the Workshop}, quick and {} when Steam doesn't answer. With it
        a start never takes a mod version for current only because it was the last time."""
        self.install = Path(install)
        self.newest = newest
        self.server = self.install / "server"
        self.config = self.server / "ShooterGame/Saved/Config/WindowsServer"
        self.state = self.install / "studio"
        self.pending = self.state / "ini-pending.json"
        # Mods part E hook: the version an update replaces is kept for a roll back, and the change is noted
        from .host_updates import HostWorkshop
        self.workshop = HostWorkshop(self.install, self.state)
        self.failed = set()

    def _plan(self, preparation):
        build = prepared_build(self.install)
        return {"scope": preparation.scope.values, "map": preparation.map_id,
                "branch": preparation.branch, "build": build.build,
                "depot": build.depot_manifest, "order": list(preparation.active_mods)}

    def _prepared_path(self, preparation):
        return self.state / f"prepared-{preparation.scope.world_id}.json"

    def _configs(self):
        from .world_config import WorldConfigs
        return WorldConfigs(self.install)

    def _applied(self, preparation):
        """What sharever.app last applied to this world here (world_config.WorldConfigs.applied), or None."""
        from .world_config import web_owner
        return self._configs().applied(web_owner(preparation.scope.world_id))

    def _writable(self, preparation):
        executable = check_install(self.install, preparation.map_id)
        if uses_executable(executable):
            raise PrepareError("Save and stop the world before changing its mods or settings.")
        _check_path(self.state)
        self.state.mkdir(exist_ok=True)
        self.workshop.recover()
        self._recover_config()
        self._configs()._settle()   # before this start leaves a trace of the world here

    def prepare(self, preparation, cancel, report, *, reuse_verified=False):
        check_install(self.install, preparation.map_id)
        with install_lock(self.install):
            check_cancel(cancel)
            self._writable(preparation)
            receipt_path = self._prepared_path(preparation)
            current = read_record(receipt_path)
            self._check_revision(preparation, current)
            applied = self._applied(preparation)
            self._check_revision(preparation, applied)
            for record in (current, applied):
                # Newer server files alone (Check server files) are no other plan: the mods are checked and the
                # settings applied again on them below.
                if (record and record["plan"]["scope"] == preparation.scope.values
                        and _asked(record["plan"]) != _asked(self._plan(preparation))):
                    raise PrepareError("The same Studio settings were supplied with a different preparation plan.")
            # Mods part E hook: Ask first, and a roll back, keep a mod exactly as installed until Apply
            from .host_updates import kept_as_installed
            held = kept_as_installed(self.install, preparation.scope.world_id, preparation.active_mods)
            newest = self._newest(preparation, held) if reuse_verified else {}
            behind = self._behind(current, newest)
            if behind:
                # A restart is what players with the newer version wait for: it has to bring that version.
                logging.getLogger("sharever_connect.studio").info(
                    "Mods updated on Steam since this world was prepared: %d (code M70)", len(behind))
            if reuse_verified and current and not behind:
                try:
                    verified = self._require_prepared(preparation)
                except PrepareError:
                    pass
                else:
                    report(Progress("World and mods already checked"))
                    return verified
            if reuse_verified and current and not behind:
                carried = self._carry_over(preparation, current)
                if carried is not None:
                    report(Progress("World and mods already checked"))
                    return carried
            # An interrupted refresh may leave an older mod version installed.
            # It must never authorize this requested revision.
            receipt_path.unlink(missing_ok=True)
            mods = []
            total = len(preparation.active_mods)
            # Checked minutes ago by Get ready to host (ready.py): those mods don't go through Steam again.
            from . import ready
            checked = ready.fresh_mods(self.install, preparation.scope.world_id) if reuse_verified else {}
            for index, number in enumerate(preparation.active_mods, 1):
                check_cancel(cancel)
                self.failed.discard(number)
                if number in checked or number in held or number in newest:
                    receipt = self.workshop.installed(number, cancel)
                    version = receipt.get("version") if receipt is not None else None
                    if receipt is not None and (number in held or version == newest.get(number, checked.get(number))):
                        numbered(report, index, total)(Progress("Kept as installed" if number in held else
                                                                "Up to date", detail=number))
                        mods.append(receipt)
                        continue
                try:
                    mods.append(self.workshop.acquire(number, cancel, numbered(report, index, total)))
                except PrepareCancelled:
                    raise
                except (OSError, ValueError, PrepareError):
                    old = self.workshop.installed(number, cancel) if number in behind else None
                    if old is None:
                        self.failed.add(number)
                        raise
                    # The world ran with this version: it still starts when Steam can't deliver the newer one now.
                    logging.getLogger("sharever_connect.studio").warning(
                        "A newer mod version didn't arrive, the world starts with the old one (code M71)")
                    mods.append(old)
            check_cancel(cancel)
            receipt = {"version": 1, "plan": self._plan(preparation), "mods": mods, "checkedAt": int(time.time())}
            write_record(receipt_path, receipt)
            report(Progress("World and mods checked"))
            return receipt

    def _newest(self, preparation, held):
        """{mod id: newest version on the Workshop} for the mods a start may update, {} when nobody can say."""
        numbers = [number for number in preparation.active_mods if number not in held]
        if self.newest is None or not numbers:
            return {}
        try:
            return {number: version for number, version in dict(self.newest(numbers)).items() if version}
        except Exception:   # noqa: BLE001 - a start never fails on this question
            logging.getLogger("sharever_connect.studio").warning("Steam's mod versions weren't read", exc_info=True)
            return {}

    @staticmethod
    def _behind(current, newest):
        """The mods of the last preparation that have a newer version on the Workshop now."""
        try:
            return frozenset(item["id"] for item in current["mods"]
                             if newest.get(item["id"]) not in (None, item["version"]))
        except (KeyError, TypeError):
            return frozenset()

    def _carry_over(self, preparation, current):
        """The receipt for a newer host epoch when only the epoch changed (a takeover, 0.4.8).

        Same world, revision, map, branch, build and mods, checked with Steam less than
        ``CARRY_OVER_SECONDS`` ago, and every mod still exactly as installed: nothing for Steam to do.
        Otherwise None, and every mod is checked again."""
        plan = self._plan(preparation)
        try:
            identity, revision, epoch = current["plan"]["scope"]
            checked = current.get("checkedAt")
            same = {**current["plan"], "scope": plan["scope"]} == plan
            mods = [item["id"] for item in current["mods"]]
        except (KeyError, TypeError, ValueError):
            return None
        age = time.time() - checked if type(checked) is int else None
        if (not same or identity != preparation.scope.world_id or revision != preparation.scope.revision
                or epoch >= preparation.scope.epoch or mods != list(preparation.active_mods)
                or age is None or not 0 <= age < CARRY_OVER_SECONDS):
            return None
        for item in current["mods"]:
            if self.workshop.installed(item["id"]) != item:
                return None
        receipt = {"version": 1, "plan": plan, "mods": current["mods"], "checkedAt": checked}
        write_record(self._prepared_path(preparation), receipt)
        return receipt

    def _check_revision(self, preparation, old):
        if old is not None:
            identity, revision, epoch = old["plan"]["scope"]
            if identity == preparation.scope.world_id and (epoch, revision) > (preparation.scope.epoch, preparation.scope.revision):
                raise PrepareError("This PC already has a newer version of this world’s settings.")

    def _require_prepared(self, preparation):
        receipt = read_record(self._prepared_path(preparation))
        if (not receipt or receipt["plan"] != self._plan(preparation)
                or [item["id"] for item in receipt["mods"]] != list(preparation.active_mods)):
            raise PrepareError("This world’s mods aren’t ready yet. Start the world again to download them.")
        for item in receipt["mods"]:
            if self.workshop.installed(item["id"]) != item:
                raise PrepareError(f"Mod {item['id']} needs to be downloaded again. Start the world again.")
        return receipt

    def apply(self, configuration, cancel, report):
        prep = configuration.preparation
        check_install(self.install, prep.map_id)
        with install_lock(self.install):
            self._writable(prep)
            self._require_prepared(prep)
            old = self._applied(prep)
            self._check_revision(prep, old)
            if (old and old["plan"]["scope"] == prep.scope.values
                    and old.get("desiredFingerprint") != _desired_digest(configuration)):
                raise PrepareError("The same Studio settings were supplied with different configuration.")
            from .world_config import web_owner
            # Put the world's own INIs on disk first, so another world's settings never merge in.
            configs, owner = self._configs(), web_owner(prep.scope.world_id)
            configs.activate(owner, empty_ok=True)
            identity = configs.set_id()
            prior = configs.prior(owner, identity)
            _check_path(self.config)
            self.config.mkdir(parents=True, exist_ok=True)
            originals = [_raw(self.config / name) for name in FILES]
            changes, revised = [], []
            for i, original in enumerate(originals):
                check_cancel(cancel)
                report(Progress("Checking the world’s settings", detail=FILES[i]))
                updated, entries = overlay(original or b"", configuration.documents[i],
                                           prior[i], settings_file=i == 0)
                if len(updated) > SAFE_INI_SIZE:
                    raise PrepareError("The merged Studio INI exceeds the supported size.")
                revised.append(updated)
                changes.append(entries)
            _require_space(self.config, 16 * 1024**2 + sum(map(len, revised)))
            check_cancel(cancel)
            return self._commit(configuration, changes, originals, revised, old, cancel, report,
                                configs.applied_path(owner),
                                {"set": identity, "since": configs.lines_since(owner, identity, prep.scope.epoch)})

    def _commit(self, configuration, changes, originals, revised, previous, cancel, report, applied, lines):
        job = "ini-txn-" + uuid.uuid4().hex
        stage = self.state / job
        stage.mkdir()
        before, after = list(map(_digest, originals)), list(map(_digest, revised))
        for i in range(len(FILES)):
            _atomic(stage / f"before-{i}", originals[i])
            _atomic(stage / f"after-{i}", revised[i])
            if _digest(_raw(stage / f"after-{i}")) != after[i]:
                raise PrepareError("The staged Studio configuration did not pass readback.")
        self._checkpoint_removal(configuration.preparation, previous, stage, cancel, report)
        check_cancel(cancel)
        report(Progress("Applying the world’s settings"))
        write_record(self.pending, {"job": job, "before": before, "after": after,
                                    "world": configuration.preparation.scope.world_id})
        receipt = {"version": 1, "job": job, "plan": self._plan(configuration.preparation),
                   "flags": list(configuration.flags), "desired": list(configuration.desired_ids),
                   "desiredFingerprint": _desired_digest(configuration),
                   "fingerprints": after, "changes": changes, **lines}
        try:
            for i, name in enumerate(FILES):
                check_cancel(cancel)
                path = self.config / name
                if _digest(_raw(path)) != before[i]:
                    raise PrepareError(f"{name} changed while the settings were being prepared.")
                _atomic(path, revised[i])
            if list(map(_digest, (_raw(self.config / name) for name in FILES))) != after:
                raise PrepareError("The on-disk Studio configuration did not pass readback.")
            check_cancel(cancel)
            _atomic(applied, json.dumps(receipt, ensure_ascii=True).encode("utf-8"))
            self.pending.unlink()
        except BaseException:
            self._recover_config()
            raise
        report(Progress("World settings checked"))
        return receipt

    def _checkpoint_removal(self, prep, previous, stage, cancel, report):
        if not previous or previous["plan"]["scope"][0] != prep.scope.world_id:
            return
        plan = previous["plan"]
        if not set(plan["order"]).difference(prep.active_mods):
            return
        world = World(uuid.UUID(prep.scope.world_id).hex, plan["map"], "Studio world", str(self.install), studio=True)
        _check_path(world.directory)
        if not world.directory.exists():
            return
        before = save_stamp(world)
        if not before:
            return
        _require_space(stage, 16 * 1024**2 + sum(size for _, size, _, _ in before))
        report(Progress("Backing up the world before removing mods"))
        checkpoint = stage / "world-before-removal"
        checkpoint.mkdir()
        saved = {}
        for name, size, _, _ in before:
            original = world.directory / name
            target = checkpoint / name
            with original.open("rb") as source, target.open("xb") as output:
                while block := source.read(1024**2):
                    check_cancel(cancel)
                    output.write(block)
                output.flush()
                os.fsync(output.fileno())
            with original.open("rb") as source, target.open("rb") as copied:
                digest = hashlib.file_digest(source, "sha256").hexdigest()
                if target.stat().st_size != size or digest != hashlib.file_digest(copied, "sha256").hexdigest():
                    raise PrepareError("Connect couldn’t back up the world, so its mods stay as they are. Try "
                                       "again.")
            saved[name] = digest
        if save_stamp(world) != before:
            raise PrepareError("The world was saved again while Connect backed it up. Try again.")
        write_record(checkpoint / "manifest.json", {"version": 1, "plan": plan, "files": saved})

    def _recover_config(self):
        record = read_record(self.pending)
        if record is None:
            return
        job = record["job"]
        if not re.fullmatch(r"ini-txn-[a-f0-9]{32}", job):
            raise PrepareError("A note about this world’s settings is damaged. Start the world again.")
        stage = self.state / job
        from .world_config import web_owner
        # A record without "world" is 0.5.1's: it was applying to the set all web worlds shared.
        old = _json(self._configs().applied_path(web_owner(record["world"])) if "world" in record
                    else self.state / "applied.json")
        committed = old is not None and old.get("job") == job
        for i, name in enumerate(FILES):
            target = self.config / name
            before, after = record["before"][i], record["after"][i]
            live = _digest(_raw(target))
            if committed:
                if live != after:
                    raise PrepareError(f"{name} changed while Connect was setting up this world. Start the world again.")
            elif live == after and live != before:
                backup = _raw(stage / f"before-{i}")
                if _digest(backup) != before:
                    raise PrepareError(f"The backup of {name} is damaged, so Connect left it alone.")
                _atomic(target, backup)
            elif live != before:
                raise PrepareError((f"Another program changed {name} while Connect was setting up this world. Start "
                                    "the world again."))
        self.pending.unlink()

    def require_start(self, request):
        """Call inside the same installation lock as the process launch."""
        prep = request.preparation
        if os.path.lexists(self.pending) or os.path.lexists(self.workshop.intent):
            raise PrepareError("Connect was interrupted while setting up this world. Start it again.")
        prepared = self._require_prepared(prep)
        self.require_applied(request)
        return tuple((item["id"], item["version"]) for item in prepared["mods"])

    def restore_applied(self, request, server_running=lambda: False, locked=False):
        """Before a start: when ARK itself rewrote the world's INIs since Connect applied them (it does when it
        shuts down, 0.4.9 laptop), put Connect's applied files back once from their verified staged copy, so a
        start never fails on a false "changed outside Connect". Returns the names restored. Never while an ARK
        server of this install runs (it would write them again): that is said, with the process named.
        The world's own set goes on disk first: another world's files are never written over."""
        prep = request.preparation
        applied = self._applied(prep)
        if not applied or applied["plan"] != self._plan(prep) or applied["flags"] != list(request.flags):
            return ()
        from .world_config import web_owner
        configs, owner = self._configs(), web_owner(prep.scope.world_id)
        if configs.owner() != owner:
            if server_running():
                raise PrepareError("Another world’s ARK server is still running on this PC. Save and stop that "
                                   "world, then start this one again. (code S11)")
            if locked:
                configs.activate(owner)
            else:
                with install_lock(self.install):
                    configs.activate(owner)
        if configs.set_id() != applied.get("set"):
            return ()       # the settings here came with a save since: they are applied to first
        live = [_digest(_raw(self.config / name)) for name in FILES]
        if live == applied["fingerprints"]:
            return ()
        changed = [name for i, name in enumerate(FILES) if live[i] != applied["fingerprints"][i]]
        if server_running():
            raise PrepareError("Another world’s ARK server is still running on this PC and keeps changing " + ", ".join(changed) + ". Save and stop that world, then "
                                                                               "start this one again. (code S11)")
        job = applied.get("job", "")
        if not re.fullmatch(r"ini-txn-[a-f0-9]{32}", str(job)):
            return ()
        stage = self.state / job
        staged = [_raw(stage / f"after-{i}") for i in range(len(FILES))]
        if list(map(_digest, staged)) != applied["fingerprints"]:
            return ()
        def put_back():
            for i, name in enumerate(FILES):
                if live[i] != applied["fingerprints"][i]:
                    _atomic(self.config / name, staged[i])
        if locked:          # the caller holds this install's lock already (the launch)
            put_back()
        else:
            with install_lock(self.install):
                put_back()
        logging.getLogger("sharever_connect.studio").warning(
            "World settings put back before the start (code S10): %s changed since Connect applied them "
            "(ARK rewrites them when it closes)", ", ".join(changed))
        return tuple(changed)

    def require_applied(self, request):
        prep = request.preparation
        applied = self._applied(prep)
        if not applied or applied["plan"] != self._plan(prep) or applied["flags"] != list(request.flags):
            raise PrepareError("This world’s settings aren’t applied yet. Start the world again.")
        if list(map(_digest, (_raw(self.config / name) for name in FILES))) != applied["fingerprints"]:
            raise PrepareError("The world’s settings files were changed outside Connect. Start the world again to "
                               "put its settings back.")
        raw = _raw(self.config / FILES[0])
        active = Ini(decode_ini(raw)[0]).values(("serversettings", "activemods"))
        if active != ([",".join(prep.active_mods)] if prep.active_mods else []):
            raise PrepareError("The world’s mod order isn’t right. Start the world again to fix it.")
        return tuple(applied["desired"])

    def stored_configuration(self, preparation, flags):
        applied = self._applied(preparation)
        if applied and applied["plan"] == self._plan(preparation) and applied["flags"] == list(flags):
            return Configuration(preparation, _ids(applied["desired"]), flags, ("", ""))
        return None

    def world_report(self, configuration, runtime=None):
        now = time.monotonic()   # before the files are read: a slow drive never makes the runtime look old
        prep = configuration.preparation
        try:
            prepared = self._require_prepared(prep)
        except (OSError, ValueError, KeyError, PrepareError):
            prepared = None
        active = (runtime.mods if runtime and runtime.scope == prep.scope and runtime.ready and prepared
                  and 0 <= now - runtime.observed_at <= 10
                  and tuple(item["id"] for item in prepared["mods"]) == runtime.mods else ())
        states = []
        for number in configuration.desired_ids:
            try:
                installed = self.workshop.installed(number)
                downloaded = self.workshop.downloaded(number)
            except (OSError, PrepareError):
                installed, downloaded = None, None
            item = {"id": number, "state": "missing"}
            if number in self.failed and number not in active:
                item["state"] = "failed"
            elif installed:
                item.update(state="active" if number in active else "installed", version=installed["version"])
            elif downloaded:
                item.update(state="downloaded", version=downloaded[1])
            states.append(item)
        body = {
            "contract": 2, "worldId": prep.scope.world_id, "hostEpoch": prep.scope.epoch,
            "branch": prep.branch, "mods": states,
        }
        try:
            build = prepared_build(self.install)
            verified_executable(self.server, build)
        except (OSError, ValueError, PrepareError):
            pass
        else:
            body["buildId"] = build.build
        return validate("WorldReport", body)


@dataclass(frozen=True)
class RuntimeMods:
    scope: Scope
    ready: bool
    mods: tuple[str, ...]
    observed_at: float = field(default_factory=time.monotonic)
