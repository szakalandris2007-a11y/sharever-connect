"""The all-PC matrix (20 Dec, the owner: "optimised for every PC, not only mine"): Connect's window on the screens,
refresh rates and weak PCs people have, measured offscreen with the fake engine the UI tests use.

    python scripts/pc_matrix.py [--out matrix.json] [--only NAME,...]

Each row runs in its own process (the scale factor is fixed at start). A row reports:
  fit     texts cut or widgets past their parent, on every page (tests/layout_fit.py)
  paint   the slowest full repaint of a page, ms (median of 3 grabs: the cost of one big frame)
  slide   the longest gap between animation steps of a page change, ms, and how many were over two refreshes
  sidebar the same for the sidebar folding shut and open
  rss     the process's memory after every page was shown, MB
Nothing here touches the network, ARK or the user's files: the window has fake hosting, a temp folder and no
sharever.app. Weak-PC rows pin the process to two cores while two busy processes load them, or make Qt draw with
its software OpenGL.
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# name: (physical width, height, scale, refresh Hz, extra)
ROWS = {
    "1080p 100%": (1920, 1080, 1.0, 60, ""),
    "1080p 125%": (1920, 1080, 1.25, 60, ""),
    "1366x768": (1366, 768, 1.0, 60, ""),
    "1440p 100%": (2560, 1440, 1.0, 144, ""),
    "4K 150%": (3840, 2160, 1.5, 60, ""),
    "4K 200%": (3840, 2160, 2.0, 60, ""),
    "1080p 75 Hz": (1920, 1080, 1.0, 75, ""),
    "1080p 144 Hz": (1920, 1080, 1.0, 144, ""),
    "1440p 165 Hz": (2560, 1440, 1.0, 165, ""),
    "1080p 240 Hz": (1920, 1080, 1.0, 240, ""),
    "2 cores, loaded": (1920, 1080, 1.0, 60, "two-cores"),
    "Software drawing": (1920, 1080, 1.0, 60, "software"),
}
TASKBAR = 48   # logical px Windows keeps for the taskbar under a maximized window


def child(name):
    width, height, scale, hz, extra = ROWS[name]
    import psutil
    loads = []
    if extra == "two-cores":
        cores = list(range(min(2, os.cpu_count() or 1)))
        psutil.Process().cpu_affinity(cores)
        for _ in cores:   # two busy processes on the same two cores
            busy = subprocess.Popen([sys.executable, "-I", "-c", "while True: pass"])
            psutil.Process(busy.pid).cpu_affinity(cores)
            loads.append(busy)
    try:
        return measure(name, width, height, scale, hz)
    finally:
        for busy in loads:
            busy.kill()


MEASURING = [False]


def motion(app, clock, start, gaps, longest=3.0):
    """Start a motion and run a real event loop until the clock stops; ``gaps`` gets the ms between its steps
    (only those of this motion: an animation that starts later, after a pause, is not a late step)."""
    from PySide6.QtCore import QEventLoop, QTimer
    del gaps[:]
    MEASURING[0] = True
    start()
    loop, began = QEventLoop(), time.perf_counter()

    def check():
        if (not clock.running and time.perf_counter() - began > 0.05) or time.perf_counter() - began > longest:
            loop.quit()

    poll = QTimer()
    poll.setInterval(5)
    poll.timeout.connect(check)
    poll.start()
    loop.exec()
    poll.stop()
    MEASURING[0] = False
    settle(app, 0.15)
    return list(gaps[1:])   # the first step includes the click's own work (the pictures)


def settle(app, seconds):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.002)


def measure(name, width, height, scale, hz):
    from unittest.mock import patch

    from PySide6.QtWidgets import QApplication

    sys.path.insert(0, str(ROOT))
    from sharever_connect import frame_clock
    app = QApplication.instance() or QApplication([])
    gaps, last = [], [None]
    original = frame_clock.FrameClock._tick

    def tick(self, frame_time, real):
        now = time.perf_counter() * 1000
        if not MEASURING[0]:
            last[0] = None
            return original(self, frame_time, real)
        if last[0] is not None and self.running:
            gaps.append(now - last[0])
        last[0] = now
        result = original(self, frame_time, real)
        if not self.running:
            last[0] = None   # that was the motion's last step: the next motion's first is not late
        return result

    with patch.object(frame_clock, "refresh_hz", return_value=float(hz)), \
            patch.object(frame_clock.FrameClock, "_tick", tick):
        from sharever_connect.views.common import (DIAGNOSTICS, FRIENDS, GAMES, HELP, HOME, SETTINGS, SUPPORT,
                                                   WORLDS)
        from sharever_connect.components import apply_theme
        from tests import test_ui
        from tests.layout_fit import problems
        apply_theme(app)   # the app's theme and fonts, as __main__ sets them
        screens = test_ui.ScreenTests("run")
        screens.app = app
        window = screens.make(test_ui.IDLE)
        window.guide.close_guide()
        window.tour.hide()
        logical = (round(width / scale), round(height / scale) - TASKBAR)
        window.resize(*logical)
        settle(app, 0.4)
        clock = frame_clock.clock()
        clock.vsync.usable = False   # offscreen: no compositor, the plain timer at the screen's rate
        pages = (("Worlds", WORLDS), ("Friends", FRIENDS), ("Games", GAMES), ("Help", HELP), ("Support", SUPPORT),
                 ("Settings", SETTINGS), ("Diagnostics", DIAGNOSTICS), ("Home", HOME))
        fit, paint, slide = [], {}, []
        worst_page = ("", 0.0)
        for page, key in pages:
            last[0] = None
            steps = motion(app, clock, lambda k=key: window.open_view(k), gaps)
            if steps and max(steps) > worst_page[1]:
                worst_page = (page, max(steps))
            slide += steps
            found = problems(window.views[key])
            if found:
                fit.append(f"{page}: {found[:3]}")
            times = []
            for _ in range(3):
                begin = time.perf_counter()
                window.grab()
                times.append((time.perf_counter() - begin) * 1000)
            paint[page] = sorted(times)[1]
        last[0] = None
        side = motion(app, clock, window.toggle_sidebar, gaps)
        last[0] = None
        side += motion(app, clock, window.toggle_sidebar, gaps)
        import psutil
        rss = psutil.Process().memory_info().rss / 2 ** 20
        limit = 2 * 1000.0 / hz
        result = {
            "row": name, "window": f"{logical[0]}x{logical[1]} @{scale:g}", "hz": hz,
            "fit": fit,
            "paint_ms": round(max(paint.values()), 1), "paint_page": max(paint, key=paint.get),
            "slide_ms": round(max(slide), 1) if slide else None, "slide_late": sum(1 for g in slide if g > limit),
            "slide_frames": len(slide), "slide_page": worst_page[0],
            "fold_ms": round(max(side), 1) if side else None,
            "fold_late": sum(1 for g in side if g > limit), "fold_frames": len(side),
            "rss_mb": round(rss),
        }
        screens.doCleanups()
        return result


def table(rows):
    lines = ["| Row | Window | Hz | Fit | Slowest repaint | Page change worst / late | Sidebar worst / late | RSS |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        if "error" in r:
            lines.append(f"| {r['row']} | error: {r['error'][:60]} | | | | | | |")
            continue
        lines.append(f"| {r['row']} | {r['window']} | {r['hz']} | {'ok' if not r['fit'] else len(r['fit'])} | "
                     f"{r['paint_ms']} ms ({r['paint_page']}) | {r['slide_ms']} ms ({r.get('slide_page', '')}) / {r['slide_late']} of "
                     f"{r['slide_frames']} | {r['fold_ms']} ms / {r['fold_late']} of {r['fold_frames']} | "
                     f"{r['rss_mb']} MB |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out")
    parser.add_argument("--only")
    parser.add_argument("--child")
    args = parser.parse_args()
    if args.child:
        print("RESULT " + json.dumps(child(args.child)))
        return
    names = [n for n in ROWS if not args.only or n in args.only.split(",")]
    results = []
    for name in names:
        width, height, scale, hz, extra = ROWS[name]
        # A screen of that size: Qt's offscreen screen is 800x800 otherwise, and a window bigger than its screen
        # gets no page-change pictures. The option list is split at ":", so the file is named relative to ROOT.
        screen = ROOT.parent / "pc-matrix-screen.json"
        screen.write_text(json.dumps({"screens": [{"name": "Matrix", "x": 0, "y": 0, "width": width, "height": height,
                                                   "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}]}),
                          encoding="utf-8")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen:configfile=../pc-matrix-screen.json",
                   QT_SCALE_FACTOR=f"{scale:g}", PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
        if extra == "software":
            env["QT_OPENGL"] = "software"
        try:
            run = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child", name], env=env, cwd=ROOT,
                                 capture_output=True, text=True, timeout=600, stdin=subprocess.DEVNULL)
        finally:
            screen.unlink(missing_ok=True)
        line = next((l for l in run.stdout.splitlines() if l.startswith("RESULT ")), None)
        results.append(json.loads(line[7:]) if line else {"row": name, "error": (run.stderr or "no result")[-300:]})
        print(name, "done", flush=True)
    print(table(results))
    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
