# Custom title bar: manual checklist (Mossort step 5)

The custom title bar is off by default. Until every line below passes on a real PC, Connect keeps
Windows' own dark caption (the step 2 state). To try it, install a build that has this change, then start
Connect from PowerShell with:

```powershell
$env:SHAREVER_TITLE_BAR = "custom"; & "$env:LOCALAPPDATA\Sharever Connect\Sharever Connect.exe"
```

(Quit any running Connect first: a second start only brings the first window forward.)

The automated part is in `tests/test_title_bar.py`: hit testing (edges, corners, bar, controls, maximise
button), the maximised client area (work area, auto-hidden taskbar), the Snap Layouts hover and click path,
the button sizes and styles, and the default fallback.

Tick each line on Windows 11 and, where marked, Windows 10.

## Moving and sizing
- [ ] Dragging the empty part of the top bar moves the window. Dragging the logo, wordmark or "Connect" moves it too.
- [ ] Search, the bell, ☰ and the three window buttons still click normally; none of them starts a drag.
- [ ] Double-clicking the empty bar maximises; double-clicking again restores.
- [ ] All four edges and all four corners resize, with the right cursor, also on the left and top edges.
- [ ] The window can't be made smaller than the minimum size.
- [ ] Alt+Space opens the system menu (Restore, Move, Size, Minimize, Maximize, Close), and each item works.
- [ ] Right-clicking the empty bar opens the same system menu.

## Snap
- [ ] Hovering over maximise shows the Snap Layouts flyout (Windows 11), and picking a layout snaps the window.
- [ ] Hovering over maximise also shows its white 13% hover; it goes away when the mouse leaves.
- [ ] Clicking maximise maximises, and clicking restore restores (the icon changes too).
- [ ] Dragging the window to the left/right edge half-snaps it; dragging to the top maximises (Aero Snap).
- [ ] Win+Arrow keys snap, maximise, restore and minimise.
- [ ] Dragging a maximised window down by the bar restores it under the mouse.

## Looks
- [ ] Windows 11: rounded corners and the native shadow are there; no white or coloured line along any edge.
- [ ] Windows 10 (if available): a shadow is there and no 1 px white line along the top.
- [ ] Minimise, maximise and restore play Windows' own animations.
- [ ] Close turns red (#C42B1C) on hover; the other two turn white 13%.
- [ ] Nothing in the top bar overlaps the window buttons at the minimum window size.

## Maximised, monitors and DPI
- [ ] Maximised at 100%, 125% and 150%: the top bar starts at the very top of the screen, nothing is cut off
      on any side, and the taskbar stays visible.
- [ ] With an auto-hidden taskbar, the taskbar can still slide out over a maximised window.
- [ ] Two monitors with different scales (for example 100% + 150%): maximise on each; then move the window
      between them. The bar keeps its size and the edges keep resizing.
- [ ] Clicking the very top-right pixel of a maximised window still hits Close.

## Everyday
- [ ] Closing with × hides to the notification area exactly as before (when "Keep running" is on).
- [ ] The window opens at the default size, centred, as before.
- [ ] Screen readers read the three window buttons as "Minimize", "Maximize"/"Restore" and "Close".

If any line fails and can't be fixed, keep the default (native caption) and note the line here.
