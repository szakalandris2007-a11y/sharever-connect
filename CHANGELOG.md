# Changelog

## 0.4.4

The host gets a world ready before its first Start, and every mod has its name.

### New
- Get ready now: on a world this PC hosts, Connect can download the server's mods before the first Start,
  so Start doesn't have to wait for them. If the server files aren't on this PC yet, it starts with those.
- The mods offer works for your own worlds too, so you can play on the world you host.

### Better
- Settings → ARK mods shows every mod's name, and Primitive+ as part of ARK.

## 0.4.3

Mods for your friends' worlds, ready before you join.

### New
- Mods for your friends' worlds. When a world uses mods you don't have, Connect offers to download them
  before you join, with the size and roughly how long it takes. Then ARK doesn't have to download them
  while you connect, which can take a long time or fail. A bar shows the progress, and the world says
  "Mods ready ✓" once everything is there. Join asks first if mods are still missing.
- Settings → ARK mods lists the mods on this PC, their size and which world uses them, with a button that
  opens ARK's Mods folder.

## 0.4.2

Sections that open and close cleanly, and clearer wording.

### Better
- Help tips (?), notices, confirmations and notifications read more clearly, in full sentences.
- Every switch says whether it's on or off by default and what it does when it's on.
- Error messages say what happened and what to do next, and waits say roughly how long they take.
- Fewer technical words: relay, ports, Workshop and similar terms are explained or replaced.

### Fixed
- Sections you open and close (Settings, This PC, Recently deleted, Technical details) no longer flicker,
  flash fully open, or leave ghost images behind. Each one moves on its own, its header stays put and its
  rows slide out of view instead of squeezing together.
- Thin black streaks no longer show in the gaps between cards on some PCs.
- A long storage folder path wraps instead of making the Settings page wider than the window.
- The "Then shut down this PC" row looks dimmed while it's unavailable without blurring its text.

## 0.4.1

Tighter Sharever Network and trustworthy update notes.

### Security
- A world you host lets in only the friends who are members of that world. Other people on Sharever
  Network can't reach it, and a friend removed from the world is cut off at once.
- Sharever Network's logs no longer name your friends or show their addresses.
- Only your own Connect can read Sharever Network's status (friends, worlds, transfers) on this PC.
- What's new in an update is signed with the update itself. Connect shows the notes only when the
  signature checks out.

### Fixed
- Right after Connect starts, a brief "couldn't load your worlds" no longer appears while the link to
  sharever.app renews.

### Under the hood
- Connect speaks sharever.app's contract 2.10.

## 0.4.0

Safer, clearer and calmer: the release we'd launch with.

### New
- A world running on a friend's PC has **Join** right in its row on Worlds. Owners and admins stop it from **More**.
- Every **?** opens a small card when you point at it or click it, with how long things take.
- **Offline** does what sharever.app does: your PCs don't host or take over worlds and you don't join friends'
  worlds. A world already running keeps running, and Connect tells you friends can't find it.

### Better
- Buttons never stay highlighted after a click, and the open page is marked by a subtle fill instead of a
  red border.
- Sections close cleanly, with no trails left behind.
- Worlds fits a small window, and a world says **Start** wherever you start it.
- "Your crew can join" appears only once sharever.app sees the world running.
- When sharever.app refuses something, Connect says why in words that fit: not allowed, removed from your
  account, a newer save elsewhere, another start on its way.
- An expired link to sharever.app renews by itself.
- The invite tells friends to press **Join** in Sharever Connect.

### Security
- Hosted worlds block every UDP port of the server from anywhere but this PC; only Sharever Network gets in.
- A server message can't carry console commands.
- World settings can't make the host call out to a web address and reveal where it is.
- Connect never follows a redirect with this PC's credential.
- A PC removed from your account drops every Sharever Network connection at once.
- If the world passwords file can't be read, every world asks for its password again before it starts.

### Fixed
- Start no longer gets stuck on "Starting…" when another start is already on its way.
- Friends' worlds no longer fail with "Link this PC" for a moment at startup.
- "Help & more" shows its ampersand, and your name and status no longer overlap.
- The Worlds page shows the background again.

## 0.3.9

Connect is now the place to play. Everything else you manage on sharever.app.

### New
- Three pages: **Home**, **Worlds** and **Settings**. Help, Diagnostics and Support are under **Help & more**.
- Click your name to go **Online** or **Offline**. Offline, friends don't see you and nobody joins your worlds.
- **Worlds** is one list: your worlds, friends' and crew worlds, also worlds made on sharever.app that never ran
  on a PC. **Start** one and this PC becomes the host.
- **Details** on each world opens right in the list, with links to its page on sharever.app.
- Small **?** marks explain how long things take, like the first ARK download or when friends can join.
- While a world starts, Worlds shows each step (files, mods, settings, server, joinable) right from the click.
- **Start here** on every stopped crew world. Without a copy, Connect gets the newest save from your crew first.
- Each crew world says where its latest save is, like “Your copy is from 11:02”.
- Diagnostics checks that your world is private: only friends through Sharever Network can reach it.

### Better
- Home shows what's running and a short way to sharever.app. Bring back **Getting started** any time.
- Settings is shorter, in groups you can open and close.
- When a friend joins and sharever.app is still catching up, Connect says it's waiting and keeps asking,
  every 5 seconds.
- Right after a world starts, Connect waits calmly for its save controls instead of showing a problem.
- **Steam Family Sharing** is on by default for every world. You can turn it off in Settings.
- When a world can't start, Connect says why.

### Fixed
- The player limit set on sharever.app now applies to the world (from its next start).
- Hosted worlds no longer show up in ARK’s public server list, and nobody outside Sharever can join them.
- Crew copies of a world and host handovers never finished. The host now shares its last save, also after a
  restart, so the crew can take over.
- Mods that haven’t changed are no longer checked and copied again at every start.

### Removed
- The Games, Friends and News pages. Friends, crews and news live on sharever.app.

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
