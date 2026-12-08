# Changelog

## 0.3.8

Each version: **New**, **Better**, **Fixed**. Short points, one thing each.

### New
- **Start here**: continue your crew's world on your PC, right where it stopped.
- Every crew PC keeps a copy of the latest save, sent after each save.
- If your copy is old, Connect gets the newest save from your crew first.
- **Start** and **Save and stop** web worlds right in Worlds.
- **Appear offline** switch next to your name.
- **Ctrl+K** searches Connect and the help pages.
- Worlds shows every world on sharever.app with the website's status, like “Running on Anna's PC”.
- Edit a web world's settings and mods, who can join, members and backups, or delete it, in Connect.
- Make a web world from Connect.
- Friends: find players by handle, remove or block a friend, unblock.
- Crews: make one, share its invite code, remove members, leave or delete it.
- Settings: change your name and handle, and see or remove your linked PCs.
- **Players** on Hosting: see who plays, kick, ban or message everyone.

### Better
- **Don't host on my PCs** in Settings, same as on sharever.app.
- A world's Details show when your crew copy was made.
- Friends page explains Friends vs Crew in one small table.
- News and the update window show changes as New / Better / Fixed.

### Fixed
- Worlds you stopped no longer show as running on sharever.app after a restart.
- A handover that stopped halfway now finishes, settings included.

## 0.3.7

### Updates
- Updating Connect keeps this PC linked. Until now the installer removed the old version first, and
  with it Connect's sign-in, settings and Sharever Network's key, so every update meant linking the
  PC again. From 0.3.7 the new version is installed first and nothing of yours is removed.
- After an update Connect confirms its renewed connection right away, instead of showing a yellow
  "Checking the renewed connection" for a minute.
- Connect checks sharever.app for a newer version and offers it in Settings, with a notice when one
  comes out. **Update now** downloads it, checks that it is exactly what Sharever signed, closes
  Connect, installs it and opens Connect again. No administrator prompt. Nothing installs without
  your click, and it waits until your world is saved and stopped.
- When a new version is ready, Connect asks once when you open it: **Update now** or **Later**.
  Your worlds, saves, settings and link stay exactly as they are.
- **Check for updates** in Settings → About, always there: it says whether you’re up to date, that no
  update is published yet, or why it couldn’t check.

### Worlds
- Stopping a world from sharever.app when no server for it runs on this PC now succeeds right away
  ("Already stopped") instead of failing.
- Max players for a world you host from Connect can be set from 1 to 70 in **World settings…**;
  for worlds set up on sharever.app it comes from Game Studio.
- **World settings…** in a world's More menu: give the world a server password, so people who
  find it in ARK's server list can't join without it. ARK asks your friends for it when they join.
  The password stays on the PC that hosts the world (encrypted for your Windows account) and is never
  sent to sharever.app; the website only learns that the world has one.
- Set the most players at once. Worlds made on this PC still default to 4; web worlds use the number
  from Game Studio unless you set one here.
- New worlds made on this PC are PvE, allow gamma and show damage numbers: Sharever worlds are for
  playing together. Change any of it in **World settings…**; the world list shows "PvE · Gamma on".
  Worlds you already have keep their settings.
- **Details…** in a world's More menu: when it was created and last saved, its size, backups, player
  limit, password, PvE/PvP, gamma, damage numbers, and its mods with links to their Workshop pages.

### Web worlds
- sharever.app learns within seconds when a web world starts, stops or crashes on this PC. A world
  stopped in Connect (or whose server window was closed) kept showing as running on the website
  until much later.

### Friends
- The friends list loads again when sharever.app leaves some details of a friend's world unknown.
  It said "Sharever sent an answer Connect couldn't read". One unreadable entry no longer hides the
  whole list.

### Sharever Network
- "The connection is unstable" no longer shows for a steady link. A single slow ping (for example
  while a world loads) made the warning stay up for a minute even at under 20 ms. Connect now shows
  it only when the link keeps varying for more than a minute, and says by how much.

## 0.3.6

### Web worlds
- A new world created on sharever.app starts the first time again. Since 0.3.4 its first start
  stopped with "The world folder could not be verified", because Connect listed the world before
  its folder existed. A folder with files Connect doesn't recognize still stops the start, and
  nothing in it is changed.

## 0.3.5

### Friends
- With sharever.app contract 2.5, friends show whether they're online and what they're doing
  (hosting, starting a world, playing), online friends first, with Join when you can join their world.
- A world with a password says so; ARK asks for the password when you join.
- Without presence, each friend has "How to join", and "Worlds you can join" explains that the host
  invites you or shares the world with your crew.

### Web worlds
- A world started from the website waits up to 45 minutes for a first start with mods (it gave up
  after 5 and ended as "needs review"). If the world comes up anyway, Connect tells sharever.app the
  start succeeded and clears the notice.
- If ARK closes before the world is ready, the start is reported as failed instead of uncertain.
- The heartbeat reports the web world running on this PC.
- A start for a world that's already running here takes over the running world instead of failing or
  launching ARK a second time.
- When sharever.app has already moved on from a command (it answers "conflict", "not found" or
  "expired"), Connect stops resending that late result.
- A world deleted on sharever.app stays in Worlds as a local copy marked "Deleted on sharever.app",
  with its saves and backups. The website can't run commands for it anymore, and it isn't set up
  again on this PC.

### Sharever Network
- A heartbeat that arrives a little late on a busy PC no longer pauses web commands or shows
  "Link this PC to Sharever again". Only a PC sharever.app really refused is asked to link again.

## 0.3.4

Includes the fixes from 0.3.3, which was not released on its own.

### Friends and crews
- New **Friends** page: your friends, incoming and outgoing friend requests (accept or decline), and
  adding a friend by their Sharever handle.
- Crews with their members and worlds, and joining a crew with its invite code.
- **Worlds you can join** lists worlds your friends and crews share with you, with Join.
- **Invite friends…** in a website world's More menu shows who can join and lets you invite friends
  as players.
- The page needs sharever.app with Connect contract 2.4 and says so when the website is older.

### Worlds
- Delete a world from its More menu. A backup of its saves is kept, and **Recently deleted** brings
  it back.
- Worlds created on sharever.app show on this PC before their first start, with their mods.
- Mod downloads show "Mod 2 of 3" progress and a clear message when Steam can't download one;
  start-time estimates count mods.

### Hosting
- Hosting names the server process in Task Manager (ShooterGameServer.exe) and can show or hide
  the server console.
- Website commands keep working through a slow or dropped link instead of ending as "needs review",
  and their results are sent again after a dropped connection.
- If this PC is unlinked while a world runs, the world keeps running and Connect says so.

### Fixes
- The sidebar no longer cuts off "Needs attention", and buttons no longer stay highlighted after
  the pointer leaves.
- Friends' worlds say what went wrong and load again as soon as the PC is linked again.
- Remove: the checkbox is easier to see, and Remove and uninstall now delete the install folder,
  Connect's data, Sharever Network's folder and the notification settings.
