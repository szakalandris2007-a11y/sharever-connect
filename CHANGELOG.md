# Changelog

## 0.5.2

- **Join works while ARK is already open.** Before, Join was off until you closed ARK, and looking for the world in ARK
  found nothing. Now Join connects your PC, then shows how to find the world in ARK. ARK stays open, and Connect waits
  as long as you need.

## 0.5.1

Small fixes for 0.5.0.

- **Small screens.** On a laptop the window opened as tall as the screen, with its title bar above the top edge. It
  now leaves room around itself and always fits, on every screen and scaling.
- **Search in settings.** A new search shows only its own results, best match first, in any word order. ARK's own
  names work too, with or without spaces: "dino count" finds the number of wild creatures.
- **Your new display name shows right away** everywhere in Connect.
- **Create account** tells you when an e-mail already has an account, instead of waiting for an e-mail that never
  comes.
- **Friends.** The search box shows once you have friends. If nobody matches, Add friend takes the name along.

## 0.5.0

Connect grows into a full app: sign in, make worlds, change their settings, manage friends and find mods
without opening the website. And your saves are far harder to lose. This is the first public version since 0.4.6, so it
brings everything from 0.4.7 to 0.4.9 with it.

### Safer saves
- **Crash protection.** While people play, the world is saved every 5 minutes, or every 10 when saving takes your PC
  long. If the PC or the game crashes, at most the last few minutes are gone. It is on by default; the owner can
  change it under Server password and players.
- **Shutting down Windows saves first.** If you shut down, restart or sign out while a world runs, Connect asks
  Windows to wait up to a minute while it saves and stops the world.
- **Go back to this save.** Connect keeps the newest saves, one per hour for a day and one per day for a week, within
  a size limit. Each shows its time, why it was kept and who was playing. The current save is kept first, so you can
  change your mind.
- **A damaged save is noticed.** Connect checks the save before Start and offers the last good one. A copy that looks
  damaged is held back from your crew.
- **Handing a world over waits for the last save.** If the last host's final save hasn't arrived, Connect says so
  and keeps asking. If that PC stays away, you can start from the save you have.
- **Leaving checks for the newest save.** Connect doesn't let you leave a shared world or a crew while this PC has, or may have,
  the newest save. It asks you to send it first.
- **One PC hosts a world at a time**, also when the connection drops, and an older save never replaces a newer one.

### New
- **Sign in from Connect**, with e-mail, or with Google in your browser. Create an account, reset a password, pick a username, and manage
  your PCs under Settings.
- **New world.** Make a world in three steps: name and map, how it plays, who plays. Start from the game's defaults,
  1000x PvP or your own settings.
- **A page for every world**, with Overview, Saves, Settings, Mods and People. The owner can search and
  change the settings, change the mods and choose who can play. Owners and admins can invite and remove
  people.
- **Bring settings from another server.** Drop a ZIP or its INI files, look at what was found, then use it. Save a
  setup as a profile and use it again.
- **Mods page.** Browse and search the Steam Workshop with pictures, filters and details, and add a mod straight to a
  world.
- **Mods in Steam before you join.** ARK only takes mods your own Steam has. Connect shows which ones you still need
  and opens them in Steam one after another, where you press Subscribe.
- **Mod updates between sessions.** A world's mods update on the host PC while it's stopped. If it doesn't start
  afterwards, roll back to the files that worked.
- **Friends page.** Friends, requests, crews and blocked people in one place, with Join on a friend's card.
- **Get ready to host.** Prepare a crew world ahead of time: the save, server files, mods and password are checked
  step by step.
- **A tour, guides and better Help.** Help finds answers while you type and lights up the button you need.
- **Search and notifications on every page.** Press Ctrl+K to search; the bell keeps your latest notifications.

### Mod lists and more, through sharever.app
- **Mod lists.** Save your favourite mods as a list, share it with a code or with everyone in Community, and follow
  other players' lists. A world can take a list's new version at its next start.
- **Mod Doctor and the Modpack Builder (Beta).** Check a list for mods that clash, or describe a world and get a draft list
  to change. AI answers can be wrong, so sources are shown when there are any.
- **Vote for the next game** under What's coming on Home.
- **Send a problem report from Connect**, with pictures, and read the replies under My reports.

### Better
- A new look with map pictures, smoother scrolling and pages that fit small and very large screens. The sidebar folds
  down to icons.
- Your PC stays awake while it hosts, downloads or sends a save. On a laptop you can also keep it running with the
  lid closed.
- **Send save to…**, **Get newest save** and **Check save** let you move and check a world's save by hand.
- Start says what it is doing, can always be stopped, and gives a plain reason with a code when something fails.
- Connect no longer downloads mods for your own game, because ARK downloaded them again when you joined.
- Settings are sorted into cards. Diagnostics starts with one line that says if all is well.
- Connect puts a shortcut on the desktop, and the open-source licences are in Settings.

### Fixed
- A display error in one part of the app no longer closes Connect.
- Several causes of stuck starts and save copies. A check every 30 seconds also clears buttons that stay stuck.
- Many stopped worlds no longer keep Sharever Network from hosting or receiving a save.
- Clean up old backups works again after it has freed space.
- A world with many mods no longer stays on "Needs attention" after it has loaded. Cancel start can be pressed the
  whole time, and it saves a world that has just finished loading.
- Big worlds that need longer to save can be saved and stopped.
- A world without a password no longer asks for the password of another world on the same PC.
- A world says Starting from the moment you press Start, on its card and on its page.
- A world whose save is still on this PC can be continued after Connect was removed and installed again.

### Different from 0.4.6
- A new PC is linked by signing in. Only Google sign-in still shows a code to approve in the browser. A PC that is
  linked already stays linked.
- Help & more is gone: Help has its own page, and Diagnostics, updates and Report a problem are in the ☰ menu.
- The Ctrl+1 to Ctrl+5 page shortcuts are gone.

## 0.4.9

Save copies that never get stuck, and a screen that tells the truth.

### Fixed
- **Many stopped worlds no longer block Sharever Network.** A PC holding the last save of several stopped worlds
  could not host a fifth world or receive a copy. Held saves now share what is free and never take a place from
  hosting, a visit or a copy.
- **Send save to… arrives by itself.** The receiving PC now looks for a save sent to it every round, however old the
  save is.
- **No "Visiting a friend's world" card without a visit.** A save copy in the background is no longer shown as a
  visit, and Leave always works.
- **A PC that seems offline is still tried.** Start asks the PC with the newest save before saying it isn't online.
- **An older or hung Sharever Network is replaced** when Connect starts it.

### Clearer
- After Save and stop, a save no crew PC took yet says "Saved on this PC. Other PCs get it when they press Start."
  instead of an error.
- Start stays on while Connect waits for the newest save.
- Refresh and Run checks again show that they are working and when they finished.
- Diagnostics starts with one line ("All checks look good.") and names each world.
- Reset says exactly what it did, and a copy that is only stopping is not called ended.
- Every error message carries a code.

### Safer
- A self-check every 30 seconds clears anything stuck: a stalled copy, a busy flag left on, a Start button left on
  "Starting…".

## 0.4.8

Taking over a crew world without surprises, and every screen tidied at every window size.

### New
- **Get ready to host** (More on a crew world): Connect gets the latest save, checks it, puts it in place and checks
  the server files, the mods, the server password and this PC, step by step on a card. The row then says
  "Ready to host ✓ · save from 22:14", and Start only has to start the server.
- **Faster takeovers.** Mods checked in the last 30 minutes are not asked from Steam again, and a fresh check carries
  over when sharever.app moves the world to this PC.
- **The crew's copy is fresher.** A running world is saved every 10 minutes (was 15) and each save goes to the crew
  soon after.

### Safer
- **One host per world, even offline.** A start that loses touch with sharever.app for more than 3 minutes stops
  safely (the last save isn't touched) instead of running on. Saving, stopping and downloads still finish offline.
- **Updates are checked when they install.** The downloaded installer is locked and checked again right before
  Windows Installer runs it, and update signatures use the maintained `cryptography` library.
- Sharever Network only offers and saves files inside Connect's own save-copy folder, and never through a link.
- Sharever Relay refuses to start without its sharever.app key.
- **Save diagnostics** (Help & more → Diagnostics): a zip of Connect's and Sharever Network's logs for support,
  with personal data, passwords and keys removed. Connect's own log lines are now kept, one structured line each.

### Fixed
- A start no longer uses an older save than the crew's newest: the save in place is proven right before the first
  start, a former host's last save is kept as a fork before another PC's save replaces it, and Start pressed during
  a background save fetch waits for it.
- One PC starts a world at a time: the host is claimed only after a heartbeat, with the save held, and Connect waits
  for the last host's final save. A start that did not finish says where it stopped.
- Quitting while the crew lacks this PC's last save asks first. Save copies are kept in a folder only this Windows
  user can open. Unknown error words from sharever.app are shown as they are and logged.
- The device credential is no longer replaced just because Connect was updated.
- **A world never says "stopped" with an older save.** Connect waits until the save the world stopped with is
  packed, however long that takes, and remembers it across a restart, an update or a crash. With crew copies
  off, that save is still packed and reported, so the crew can't silently continue from an older one.
  sharever.app 2.12 hears which save is the final one.
- Quitting asks to stay open only when a crew PC could take the last save; when none is online it says so.
  An update waits for a last save that is still being packed or on its way to an online crew.

### Sharever Network (netd 0.4.8)
- **A save copy goes only to PCs that may host the world.** A friend who only plays on it can no longer download
  the save. With sharever.app 2.12, a PC it says nothing about gets no save either.
- **No posing as a crew PC.** When two PCs end up with the same network address, the one that may not host
  is left out, and a save goes only to an address where every PC may host.
- **Up to 64 GB per file,** the same limit Connect uses for a save package (was 8 GB).
- **The network key and the local API token are encrypted** for your Windows user (DPAPI). Files from an older
  version are protected on the first start, with the same key, so your network address doesn't change.

### Better
- **Every screen fits** at 820, 1080, 1280, 1920 and 2560 px wide and at 125 % and 150 % scaling: a long status
  moves under the world's name in a narrow window, titles wrap instead of being cut, dialogs are sized to what
  they show, and every "?" stays right after its words.
- **Names instead of numbers.** The start card names mods ("Mod 2 of 5 · Structures Plus (S+)") and counts them on
  its bar; a bar that cannot count is hidden instead of spinning.
- **Failed starts are clearer.** The card names the mod that failed, says the save is safe, and drops the usual
  time. Try again is always the main button, Close never is. "Now" reads "In progress".
- **Save copies speak plainly:** "Checked: identical to the original", "Today 02:01".
- **Server password** says what it is: an extra lock on a world only invited people can reach, with the player
  limit shown.
- **Settings rows** are as tall as their words, every card lines up, and the last group is "Help and about". In a
  very wide window the pages stay a readable width.
- **Plainer words.** "Starting on Christopher’s PC" in the status, with the step on its own line; "Last start didn’t
  finish on Laptop (preparing files and mods)"; "Waiting for Gaming PC to finish saving…"; Home says how long a
  world usually takes to start and that the first start takes longer while mods download.
- About this world keeps short facts on one line.

## 0.4.7

Save copies, easier to find and easier to read.

### Better
- **The save line opens Save copies.** A crew world's line, such as "Saved on Test1’s PC · no copy for your crew
  yet ›", now opens the panel itself: a chevron after the words, underlined with a pointing hand on hover. The
  separate Handover button is gone, and **More → Save copies…** opens it as well.
- **Clearer names.** The panel is called **Save copies**. On the host it says "Sending the save to your crew", with
  **Send copy now**; on a crew PC it says "Getting the latest save from Test1’s PC", with **Get latest save**.
  Diagnostics, notifications and the "?" use the same words. When the crew has no copy yet, the panel explains why.
- **Roomier world rows.** The words get the room there is, the status, Details, More and Start always sit 24 px
  away from them, centred on the row, and Start is the same width on every row so the rows line up. Checked at
  820, 1080, 1280, 1920 and 2560 px.

## 0.4.6

The save handover you can see and trust, and one PC starting a world at a time.

### Fixed
- **The crew's copy never arrived:** the host made and offered the copy, but never told sharever.app about it,
  so crew PCs didn't know a newer save existed. The host now reports every save it packs for the crew, and a
  crew PC reports the copy it received and verified, so the host sees "copy sent to your crew ✓". Reports wait
  on disk and go out again after a lost connection or a restart.

### New
- **Save handover panel** (Handover, next to a crew world's save line): every step with its time, on the host
  and on the crew PC: Saved on the host PC → Packaged (size) → sharever.app knows the newest save → Offered to
  your crew → Getting it (45%, speed, time left) → Received → Verified ✓ → Ready to host. With **Send copy now**
  on the host, **Get latest save** on a crew PC, **Try again** after a failure, and a "?" on how handover works.
- While a copy arrives the save line says "Getting the latest save from Anna’s PC… 45% · 2.1 MB/s · about 1 min
  left", and "Connection to Anna’s PC lost, retrying…" while the link is down.
- Notifications when a handover finishes or stops, on both PCs (a failure that repeats the same way stays quiet).
- Diagnostics has a **Save handover** check.
- **Server password:** only a crew world's owner can change it; everyone else sees "Set by the owner". It goes to
  the crew's PCs inside the save package, over Sharever Network's encrypted link, and is kept in the encrypted
  password file on arrival. It is never sent to sharever.app. The newest password always wins.

### Better
- While a world starts on another PC, every other PC shows "Starting on Anna’s PC · Preparing files and mods"
  (Getting ready, Preparing files and mods, Applying settings, Starting the server) and keeps Start off. A
  second Start says "Anna is starting it right now" instead of a general error.
- Worlds refreshes every 10 seconds while it's on screen, also when another app is in front.
- A small holiday message from Sharever at the top of Home, on the same days as on sharever.app, with "See
  what’s coming" straight to the Holiday Drop. Close it for the season, or turn it off in Settings → General
  ("Show holiday messages"). No snow or animation: Connect keeps its resources for hosting.

## 0.4.5

Fixes from the first two-PC test: one host at a time, a start you can follow, fewer false alarms.

### New
- **Get latest save** next to Start on a crew world: copies the newest save from a crew PC before you host,
  with the progress on the button. If the world has never been saved, Connect says so.
- **Host handover, one click:** Start here on a stopped crew world first gets the newest save from the crew PC that has it ("Getting the latest save from Laptop’s PC… 45%"), checks it, brings it in, and only then makes this PC the host. Missing server files, a host PC that's offline with the newest save, and a copy that stopped halfway each say what happened and offer the next step (Get this PC ready, Continue from my copy, Try again).
- Every crew world shows where its newest save is: "Latest save on this PC ✓ · 3 min ago", "Newer save on Laptop’s PC: getting it…", or "Not saved yet anywhere". The host shows "Saved · sending the copy to your crew…" and then "Saved · copy sent to your crew ✓".
- Fixed: the last save after **Save and stop** never reached the crew, because the world's network session ended with the run. The host now offers that save from a guest session of the world until sharever.app lists a crew copy of it, also after Connect restarts. Crew PCs check for newer saves every 2 minutes and right after a crew world stops elsewhere.
- Joining a friend's world that is still starting waits quietly instead of warning, and Connect announces this PC to sharever.app again at once when sharever.app has missed it.
- Crew PCs get the newest save of their crew's worlds by themselves, every 10 minutes and soon after Connect
  starts, so Start here is ready when the host goes offline. A copy can also come in while you play there.
- **Delete forever** in Recently deleted removes a world's backups from this PC, after a clear warning.
- Server password and player limit can be set before a world's first start too.

### Better
- While a world starts, runs or stops on another PC, Start is off on every other PC and says where it runs.
- The start steps appear the moment you press Start, with plain names (Getting ready, Downloading mods,
  Applying world settings, Loading the world, Opening to friends, Ready to join).
- Time estimates are realistic and learn from this PC's own starts, with a total for the whole start.
- Mod downloads never jump backwards, show overall progress and the download speed from Steam.
- Worlds stays up to date while it's open, when you come back to Connect and right after a Start or Stop.
- **Mods…** opens the world's mod list.
- Removing Connect also removes this PC from your Sharever account, so a new install doesn't list it twice.
- Nothing tells you to start worlds on the website anymore: worlds start in Connect.

### Fixed
- Start here on a crew PC always said "Get this PC ready to host first", even with the server files ready.
- "<name> left your crew" showed when a friend left the game or the server stopped. Connect now says when
  someone connects to or leaves your world, and only when it really happened.
- A small white box flashed when Connect loaded worlds from sharever.app.
- "Your world is ready" no longer repeats long after the world started.
- No more "Sharever Network needs attention" or "Connection lost" warnings while a world is still starting.
- Joining a friend's world while its host is still starting it no longer warns that sharever.app doesn't let
  this PC in. Sharever Network's log now notes which call sharever.app refused, without names or addresses.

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

Safer, clearer and calmer: the release I'd launch with.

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
