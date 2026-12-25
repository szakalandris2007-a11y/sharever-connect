"""Real Windows end-to-end check of the host handover package on one PC.

Uses Connect's own ArkHosting engine against a prepared managed install, with hosting records of
its own so a running Connect window and its worlds are not disturbed.

Usage: python scripts/e2e_handover.py WORK_FOLDER [ROOT] [--remove-world] [--allow-firewall-changes]

    WORK_FOLDER   a new, empty folder for this run's records and the package (never Connect's state)
    ROOT          the managed install (default %LOCALAPPDATA%\\Sharever\\Connect\\hosting)
    --remove-world
                  afterwards delete the two test worlds this run created (save folders, snapshots,
                  records), only once their servers have stopped cleanly
    --allow-firewall-changes
                  let a start add or change Connect's firewall rules; by default the run stops
                  before any change and only uses rules that already match. Connect keeps one ARK
                  game rule per install, for the ports of its latest run: B reuses A's ports (no
                  second prompt), and afterwards the rule is put back to the ports it had before
                  the run (one more prompt), so the PC's own worlds find it as they left it

Steps: "PC A" starts a new TheIsland world, then Save and stop. A exports its newest verified save
as one .sharever-world package (hash and size checked, every file verified). "PC B", a second
engine with its own record, imports the package as a new world in its own folder: the received
snapshot keeps A's seq, the map matches A's byte for byte, and importing the same package again is
refused (no fork). B starts the imported world, checks it is the same map, then Save and stop; its
new snapshot continues after A's seq. Servers are only ever stopped with Save and stop.

Prints timestamped steps and a final JSON summary. Never prints credentials. Exits 1 when a check fails.
"""

import hashlib
import json
import os
import shutil
import sys
import time
import uuid
from pathlib import Path

from sharever_connect import ark_firewall, ark_hosting, ark_process, world_handoff, world_saves
from sharever_connect.ark_hosting import ArkHosting, Phase
from sharever_connect.ark_worlds import read_record

started = time.monotonic()
summary = {"checks": {}}

args = [arg for arg in sys.argv[1:] if not arg.startswith("--")]
flags = {arg for arg in sys.argv[1:] if arg.startswith("--")}
if not args or flags - {"--remove-world", "--allow-firewall-changes"}:
    raise SystemExit(__doc__)
work = Path(args[0]).absolute()
root = Path(args[1]) if len(args) > 1 else Path(os.environ["LOCALAPPDATA"]) / "Sharever/Connect/hosting"
connect_state = (Path(os.environ["LOCALAPPDATA"]) / "Sharever/Connect/state").absolute()
if work == connect_state or connect_state in work.parents:
    raise SystemExit("Use a folder of its own, not Connect's state folder.")
if work.exists() and any(work.iterdir()):
    raise SystemExit("WORK_FOLDER must be new or empty.")
work.mkdir(parents=True, exist_ok=True)
connect_record = connect_state / "ark-local-worlds.json"


def log(text):
    print(f"[{time.monotonic() - started:8.1f}s] {text}", flush=True)


def check(name, passed):
    summary["checks"][name] = bool(passed)
    log(f"{'PASS' if passed else 'FAIL'} {name}")


def sha(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def rule_ports(executable):
    """The current ARK game rule's local ports for ``executable`` (read only), or None."""
    import subprocess

    game, _ = ark_firewall.rule_names(executable)
    script = ("$r = @(Get-NetFirewallRule -DisplayName $env:RULE -PolicyStore ActiveStore -ErrorAction SilentlyContinue);"
              "if ($r.Count -eq 1) { ($r[0] | Get-NetFirewallPortFilter).LocalPort -join ',' }")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            env=os.environ | {"RULE": game}, capture_output=True, text=True, timeout=60)
    text = result.stdout.strip()
    return tuple(int(port) for port in text.split(",")) if text and all(p.isdigit() for p in text.split(",")) else None


executable = root / "server/ShooterGame/Binaries/Win64/ShooterGameServer.exe"
original_rule = rule_ports(executable)
summary["firewall_rule_before"] = original_rule

if "--allow-firewall-changes" not in flags:
    def existing_rules_only(executable, ports, asking=None):
        if not ark_hosting.firewall.protected(executable, ports):
            raise SystemExit("Starting would add or change firewall rules. Rerun with --allow-firewall-changes "
                             "only if that is wanted.")
        summary["firewall_changed"] = False
    ark_hosting.firewall.ensure_rules = existing_rules_only


def wait_ready(host, limit=20 * 60):
    begin = time.monotonic()
    last = None
    while time.monotonic() - begin < limit:
        host.observe()
        evidence = host.evidence
        if (evidence.phase, evidence.message) != last:
            last = (evidence.phase, evidence.message)
            log(f"phase={evidence.phase.name} {evidence.message}")
        if evidence.phase in (Phase.READY, Phase.PLAYING):
            return time.monotonic() - begin
        if evidence.phase in (Phase.CRASHED, Phase.ATTENTION) and time.monotonic() - begin > 30:
            raise RuntimeError(f"Server did not become ready: {evidence.phase.name} {evidence.message}")
        time.sleep(2.5)
    raise RuntimeError("Timed out waiting for the world")


def timed(name, host, action):
    begin = time.monotonic()
    result = action()
    summary[name + "_seconds"] = round(time.monotonic() - begin, 1)
    log(f"{name}: {summary[name + '_seconds']}s -> phase={host.evidence.phase.name} {host.evidence.message!r}")
    return result


def remove_test_world(host, record, world):
    """Delete only this run's world: its marker-verified save folder, its snapshots and its record."""
    real = read_record(connect_record, {"worlds": []})
    if any(item.get("key") == world.key for item in real.get("worlds", [])):
        raise RuntimeError("Refusing to remove a world that Connect itself lists.")
    if read_record(world.directory / "sharever-world.json") != {"version": 1, "id": world.key, "map": world.map}:
        raise RuntimeError("The test world's folder could not be verified, so it was kept.")
    saves = Path(world.install) / "worlds" / world.key
    for folder, name in ((world.directory, world.slot), (saves, world.key)):
        if folder.is_symlink() or folder.name != name:
            raise RuntimeError("Unexpected test world folder, so it was kept.")
    shutil.rmtree(world.directory)
    if saves.exists():
        shutil.rmtree(saves)
    record.unlink(missing_ok=True)
    log(f"removed test world {world.key}")


record_a, record_b = work / "a" / "ark-local-worlds.json", work / "b" / "ark-local-worlds.json"
record_a.parent.mkdir()
record_b.parent.mkdir()
host_a = ArkHosting(record_a, lambda evidence: None)
host_b = ArkHosting(record_b, lambda evidence: None)
host_a.restore()
host_b.restore()
key_a = key_b = None
failure = None
try:
    log("PC A: start a new TheIsland world")
    timed("a_start_call", host_a, lambda: host_a.start(root, None, "TheIsland"))
    key_a = host_a.run.world
    summary["world_a"] = key_a
    summary["a_ports"] = {"game": host_a.run.ports.game, "query": host_a.run.ports.query}
    summary["a_ready_seconds"] = round(wait_ready(host_a), 1)
    timed("a_save_and_stop", host_a, lambda: host_a.save(stop=True))
    check("a_stop_saved", host_a.saved_stop and host_a.run is None and host_a.evidence.phase == Phase.STOPPED)
    world_a = host_a.worlds[key_a]
    newest_a = world_saves.snapshots(world_a)[-1]
    map_a = sha(world_a.directory / "TheIsland.ark")

    log("PC A: export the handover package")
    world_id = str(uuid.UUID(hex=key_a))
    package = timed("export", host_a, lambda: host_a.export_handover(key_a, work / "out", world_id=world_id,
                                                                       host_epoch=1))
    summary["package"] = {"bytes": package.size, "sha256": package.sha256, "seq": package.seq,
                          "files": len(package.files)}
    check("package_hash_is_the_archive", package.sha256 == sha(package.path) and
          package.size == package.path.stat().st_size)
    check("package_is_newest_snapshot", package.seq == newest_a.seq)
    check("package_map_matches_a", any(name == "TheIsland.ark" and digest == map_a
                                       for name, _, digest, _ in package.files))

    log("PC B: verify and import it as a new world")
    received = world_handoff.read_package(package.path, sha256=package.sha256, size=package.size)
    key_b = uuid.uuid4().hex
    summary["world_b"] = key_b
    world_b = timed("import", host_b, lambda: host_b.import_handover(root, received, key=key_b))
    check("import_new_folder", world_b.directory != world_a.directory and world_b.directory.is_dir())
    check("import_map_matches_a", sha(world_b.directory / "TheIsland.ark") == map_a)
    items_b = world_saves.snapshots(world_b)
    summary["b_snapshots_after_import"] = [(item.seq, item.reason) for item in items_b]
    check("import_keeps_seq", items_b[-1].seq == package.seq and items_b[-1].reason == "handoff")
    try:
        host_b.import_handover(root, received, key=key_b)
        refused = False
    except world_handoff.StaleHandoff:
        refused = True
    check("same_package_again_refused", refused)

    # Reuse A's ports, so B's start finds the firewall rule A's start made.
    ark_process.PREFERRED_GAME_PORT = summary["a_ports"]["game"]
    log("PC B: start the imported world")
    timed("b_start_call", host_b, lambda: host_b.start(root, key_b, "TheIsland"))
    summary["b_ready_seconds"] = round(wait_ready(host_b), 1)
    check("b_runs_imported_world", host_b.run.world == key_b)
    summary["b_ports"] = {"game": host_b.run.ports.game, "query": host_b.run.ports.query}
    timed("b_save_and_stop", host_b, lambda: host_b.save(stop=True))
    check("b_stop_saved", host_b.saved_stop and host_b.run is None and host_b.evidence.phase == Phase.STOPPED)
    items_b = world_saves.snapshots(host_b.worlds[key_b])
    summary["b_snapshots_final"] = [(item.seq, item.reason) for item in items_b]
    check("b_seq_continues_after_a", items_b[-1].seq > package.seq and items_b[-1].reason == "pre-stop")
except (Exception, SystemExit) as error:
    failure = f"{type(error).__name__}: {error}"
    log(f"stopped early: {failure}")
finally:
    for host in (host_a, host_b):
        if host.run is not None:
            log("a server is still running: Save and stop")
            try:
                host.save(stop=True)
            except Exception as error:
                summary["cleanup_stop_error"] = f"{type(error).__name__}: {error}"
                log("Save and stop failed; the server was left running and the world kept. Stop it from Connect.")
    if "--remove-world" in flags:
        removed = {}
        for host, record, key in ((host_b, record_b, key_b), (host_a, record_a, key_a)):
            if key is None or key not in host.worlds:
                continue
            if host.run is not None:
                removed[key] = "kept: its server is still running"
                continue
            try:
                remove_test_world(host, record, host.worlds[key])
                removed[key] = True
            except Exception as error:
                removed[key] = f"{type(error).__name__}: {error}"
        out = work / "out"
        if out.is_dir():
            for item in out.iterdir():
                if item.suffix == world_handoff.SUFFIX or item.name.endswith(world_handoff.SUFFIX + ".partial"):
                    item.unlink()
        summary["test_worlds_removed"] = removed

if "--allow-firewall-changes" in flags and original_rule and len(original_rule) == 3         and original_rule[1] == original_rule[0] + 1 and host_a.run is None and host_b.run is None:
    after = rule_ports(executable)
    summary["firewall_rule_after_run"] = after
    if after != original_rule:
        log("put the ARK firewall rule back to its ports before the run (one Windows prompt)")
        try:
            game, _, query = original_rule
            rcon = next(port for port in range(32330, 32400) if port not in original_rule)
            ark_firewall.ensure_rules(executable, ark_hosting.Ports(game, query, rcon))
        except Exception as error:
            summary["firewall_restore_error"] = f"{type(error).__name__}: {error}"
        summary["firewall_rule_restored"] = rule_ports(executable) == original_rule
        check("firewall_rule_restored", summary["firewall_rule_restored"])

summary["failure"] = failure
summary["passed"] = failure is None and all(summary["checks"].values())
summary["total_seconds"] = round(time.monotonic() - started, 1)
print("SUMMARY " + json.dumps(summary), flush=True)
sys.exit(0 if summary["passed"] else 1)
