# ARK Studio execution on Windows

## Authoritative inputs

The execution catalog is generated from Sharever Community Edition source `270e40d4af6849ef45aa1007be0b9e564af299e0`. It includes all 363 documented settings, 17 parameterless launch switches, and 12 map IDs. The projection preserves file, section, key, type, repeatability, documented ranges and defaults. Generate it from the pinned web checkout with `scripts/import_ark_studio.py`. The current generated Connect v2.2 schema matches the existing repository snapshot. [Sharever Web project](https://lovable.dev/projects/2bd44cf8-6bc6-4f35-b7eb-70c617654d58)

`Preparation.parse`, `Configuration.parse` and `Start.parse` consume the existing command payloads with the caller's world ID, revision and host epoch. The engine is independent of Qt. An upstream controller supplies a current authorized scope before calling the Studio start entry point. The normal desktop Start action continues to run local worlds. A Studio install with an applied configuration is fenced from that local action. The prepared server remains Steam app `376030` on public, build `21241282`.

## Applying and starting

Studio renders only explicit form values and raw advanced INI. Catalog defaults are documentation. A targeted scalar is replaced in place, repeated known scalars are reported as conflicts, and raw structured entries retain their order. The disk overlay preserves other local keys, comments and repeated entries. It independently handles `GameUserSettings.ini` and `Game.ini`, mixed line endings, UTF-8 with or without a BOM, BOM-marked UTF-16, and the Windows ANSI code page. A new revision restores previously owned entries where the live values still match the prior apply, then overlays the new desired values. A conflicting local edit to a removed managed entry needs review. The verified build's host-owned user-settings version prevents first-start regeneration from discarding a freshly applied configuration.

The apply operation stages both files, retains local preimages, atomically replaces each file and reads it back before publishing the receipt. Interrupted transactions recover to both old files or confirm both committed files. Conflicting external changes leave the backup available for review. When a new revision removes a mod from the same world, Connect also checkpoints and verifies the stopped map, player and tribe files before applying the removal. Passwords, RCON settings, ports and mod loader overrides are host-owned. Keep the installation and its `studio` backups in a Windows folder with appropriate ACLs.

Start requires a matching world, host epoch, revision, map, public branch, verified game build, exact ordered Workshop receipts, launch flags, and hashes of both applied INIs. Steam or ARK can rewrite the INIs during a normal run. Reapply the same revision before restarting when the file fingerprints change. A saved world stays tied to its original map and save directory.

## Workshop and reports

SteamCMD anonymously validates items from the official ARK SE Workshop (app `346110`). Connect requires the Steam content manifest, validates the Windows cook and ARK metadata, bounds Unreal chunk decompression, and fingerprints the installed directory and descriptor. Updates stage the new files, then replace the owned pair with a recovery journal. Interrupted transfers retain Steam's download cache. Disabling or removing a mod changes the ordered `ActiveMods` configuration and keeps the shared cache. An empty list clears `ActiveMods`. Map mods, total conversions, unavailable Steam versions, and incompatible cooks require separate verification. The existing web shape supplies item IDs, so Connect prepares the available Steam manifest version. [Valve SteamCMD](https://developer.valvesoftware.com/wiki/SteamCMD) · [ARK server configuration](https://ark.wiki.gg/wiki/Server_configuration)

The engine builds the existing `worlds/report` payload. It reports downloaded, installed, missing or failed based on the observed files and acquisition result. It reports active only with fresh evidence from the owned ARK process and an exact match to the ordered IDs returned by Steam A2S rules. The authenticated transport observes the v2.2 contract and rate limits. The disposable acceptance trial uses local scope and does not create or modify a production world.

## Verification

The pinned catalog projection was reproduced from the authoritative files. A safe unauthenticated production `worlds/report` check returned HTTP 401, the contract-2 header, and the documented error body.

Valve validated the isolated Windows public server and supplied Workshop items Awesome SpyGlass! (`1404697612`, manifest `5185782480851125555`) and Super Structures (`1999447172`, manifest `6720595175686583079`). Connect installed both Windows cooks and reported **installed** before launch. The owned The Island process then returned both distinct IDs, in order, through its actual Steam rules query. Connect built the matching **active** report locally. Both INI readbacks matched their staged fingerprints and retained the seeded local comments. The fixture used explicit 8× harvest, 12× XP, separate `Game.ini` gameplay settings, and two repeated nested `ConfigOverrideItemMaxQuantity` entries. The settings beyond physically observed gameplay are covered by typed, merge, or readback tests.

The retail Steam client entered the isolated world and the server reported one player. The founder's screenshot showed Super Structures engrams, and the founder confirmed a higher harvest yield while gathering. The 8× multiplier is the applied value. This trial established the in-game effect without measuring the exact ratio. The applied managed keys in both INIs continued to match after startup. XP and the nested quantity settings have readback evidence.

A concurrent Windows reader briefly locked the first run's hosting journal after the save. The saved map and player profile verified and the game process had exited. The final implementation retries transient Windows sharing failures on atomic replacements.

A separate scratch library interrupted a real SteamCMD operation before publication. No mod target or installed receipt appeared. Retrying through the installer acquired and validated manifest `5185782480851125555`.

The same saved world then restarted with Super Structures first and Awesome SpyGlass! second. ARK independently returned the reversed order, and the canonical map fingerprint matched the previous saved file. Connect rejected a stale revision and passed a subsequent save and clean exit.

The next revision disabled both items. ARK returned an empty mod list, `ActiveMods` was absent from the staged configuration, and the installed Workshop files remained available. The pre-removal checkpoint validated both the map and player profile. The mod-free run saved and exited cleanly.

All 71 Windows regression tests passed at 150% and 200% effective display scaling. Physical gameplay coverage was The Island on one Windows PC.
