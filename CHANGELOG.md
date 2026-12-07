# Changelog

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
