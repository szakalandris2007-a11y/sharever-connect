# Phase 01 Windows review

The app uses the original Sharever emblem, Windows icon and Obsidian & Crimson tokens from the v0.21 candidate. The wide split Home, headline and graphite core draw from the current Sharever landing page and the v0.20 desktop references. The title bar and its controls come from Windows. The navigation condenses to an icon rail below 860 logical pixels and keeps text labels available as tooltips and accessibility names. [Sharever](https://sharever.app/)

## Screenshots

These are captures of the actual Qt Windows application with its native caption at 150% display scaling. The first five use a 960 × 640 logical client area. The last uses the 760 × 500 logical minimum.

- [Home](01-home.png)
- [Friends](02-friends.png)
- [Worlds](03-worlds.png)
- [Guide](04-guide.png)
- [Settings](05-settings.png)
- [Home at minimum size](06-home-minimum.png)

## Verification

Eleven automated checks passed with Python 3.12 and PySide6 Essentials 6.12.1 at the machine's 150% scale. All eleven also passed at an effective 200% Qt scale. The suite exercised all five views at 960 × 640, 760 × 500 and 1100 × 760 logical pixels, the native window style, Tab and Space, view shortcuts, Guide search, animation pause and reduced motion, tray registration and reopen, startup and second-instance activation, native close, preference recovery and event-only logs. The second launch and native close checks ran the production entry point with a disposable user directory.

Hosting-aware exit was tested with isolated active and unknown host-state fixtures. Live hosting, authentication, and game networking are later phases. The 200% check used a process-local scale override. Mixed-DPI monitor transitions and screen-reader operation remain unverified.

To recapture the screenshots on Windows from the repository root:

```powershell
.\.venv\Scripts\python.exe -m tests.windows_review docs/phase-01
```
