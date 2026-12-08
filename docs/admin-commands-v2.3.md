# Admin commands for contract v2.3

Status: implemented in Connect on branch `admin-v23`, not released. The website side is not built yet.

Goal: world admins manage players from sharever.app: player list, kick, ban/unban, a broadcast
message, and who is an in-game admin. Connect carries each one out on the host PC.

## Rules on the PC

- Connect uses RCON only on 127.0.0.1. The RCON port is never part of the shared game ports or of
  Sharever Network's mirror. The ServerAdminPassword is generated on the PC and never leaves it.
- Every value is validated before it reaches RCON: Steam IDs match `^7656119\d{10}$`; a message is
  1–200 printable characters with no control characters or newlines. RCON commands are built from
  fixed templates, never from website text.
- The same scope checks as today apply: device, worldId, worldRevision and hostEpoch, claim lease
  and journal. A command for a world that is not running fails with "not_running".
- The journal records the command kind and outcome only, never Steam IDs or message text.

## Command types

| Type | Payload (besides game, mapId, hostEpoch) | On the PC | Result |
|---|---|---|---|
| `world.players` | – | RCON `ListPlayers` | `succeeded`; the list goes to `worlds/players` (below) |
| `world.kick` | `steamId` | RCON `KickPlayer <id>` | `succeeded` / `failed` (`not_online`) |
| `world.ban` | `steamId` | RCON `BanPlayer <id>` | idempotent |
| `world.unban` | `steamId` | RCON `UnbanPlayer <id>` | idempotent |
| `world.broadcast` | `message` | RCON `ServerChat <message>` | `succeeded` |
| `world.admins` | `steamIds` (0–50, the complete list) | Atomically writes `ShooterGame/Saved/AllowedCheaterSteamIDs.txt` | `succeeded`, detail "Takes effect at the next start" while running |

## New report

`POST worlds/players` `{contract, worldId, hostEpoch, observedAt, players: [{steamId, name}]}`,
at most 70 entries, names cut to 40 characters. The site shows it only to the world's owner and
admins and keeps only the latest list (no history). The public player counters stay out of the API.

## Website side

- Roles per world: owner, admin, member. Only the owner sets admins; admins may kick, ban,
  broadcast and list players.
- In-game admin rights (`world.admins`) need each admin's Steam ID: a linked Steam account on
  sharever.app, or one the owner enters by hand.
- Capabilities: Connect advertises the new types in `capabilities.games.ark_se.commands`. The site
  sends them only to a host that lists them.

## Decisions

1. Bans apply to one world, not to the whole crew.
2. Bans and in-game admins move with the world. A handover package's `handoff.json` carries
   `"access": {"bans": [...], "admins": [...]}`: Steam IDs only, at most 1000 each. Connect versions
   before v2.3 ignore the key. On import, Connect writes both lists as that world's own files.

## How Connect implements it

- `ark_local_protocol.AdminCommand` builds the RCON text from a fixed template and one checked
  argument. Its `repr` shows the action only. `execute_admin` connects only to 127.0.0.1.
- `world.kick` reads the player list first and fails with "That player isn't online." when the
  player isn't on the server. `world.ban` and `world.unban` are passed to ARK as they are, so
  repeating one does no harm.
- Bans and admins belong to one world, like its INIs (`world_config.py`). ARK keeps them in
  `ShooterGame/Binaries/Win64/BanList.txt` and `ShooterGame/Saved/AllowedCheaterSteamIDs.txt`.
  Connect swaps both files with the world's settings. `world.admins` writes the list to disk when
  the Studio world's settings are on disk, and otherwise to its saved copy.
  To check: confirm both file locations on a real ARK SE server before the release.
- All Studio worlds on one install share a single Studio settings slot, as `StudioEngine` already
  does, so they also share one ban list.
- Contract: the checked-in v2.2 export is unchanged. `device_protocol` adds the v2.3 parts: the
  `PlayersReport` schema, the `worlds/players` endpoint, `MINOR = 3`, and the admin command types,
  which Connect advertises only to a server that answers with `contractMinor >= 3`. Replace them with
  the website's own v2.3 export once it exists.
- `worldName` feature: any command's payload may carry an optional `worldName`, the world's name on
  the website. `Claim.parse` removes it before the payload's exact-key checks, drops control and
  direction characters, trims it and cuts it to 64 characters. `world.start` uses it as the Studio
  world's title in Connect (and renames a saved world), falling back to "Sharever world". Connect
  advertises the feature only together with the admin commands, so it falls back with them.
- Results and the command journal hold only the kind and a fixed sentence. They never hold a Steam
  ID or a message.
