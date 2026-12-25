"""The application's one event filter (build11 startup: 3000 ms to a usable window, build9 1781 ms).

Three guards watch the whole application: StrayWindowGuard (no part of a page flashes as a window of its own,
no label widens a page), HoverGuard (no button stays hovered) and pop.PopGuard (hover grows a control). Each
was installed as its own filter, so every event in the app, about 24 000 while the window is built, called
into Python three times. Now one filter looks at the event's type once and hands only the kinds a guard
handles to that guard.
"""

from PySide6.QtCore import QEvent, QObject

T = QEvent.Type
KINDS = {
    "stray": (T.Show, T.ParentChange, T.Polish),
    "hover": (T.Polish, T.Show, T.Hide, T.Move, T.Resize, T.WindowActivate),
    "pop": (T.Enter, T.Leave, T.MouseButtonPress, T.MouseButtonRelease, T.Hide, T.EnabledChange),
    "back": (T.MouseButtonPress,),
}
ORDER = ("stray", "hover", "pop", "back")   # the order the separate filters ran in


class AppGuard(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.parts = {}
        self.route = {}

    def add(self, name, guard):
        """Hand ``guard`` (an object with eventFilter) the kinds of event ``name`` handles; again replaces it."""
        self.parts[name] = guard
        route = {}
        for part in ORDER:
            if part in self.parts:
                for kind in KINDS[part]:
                    route.setdefault(kind, []).append(self.parts[part].eventFilter)
        self.route = {kind: tuple(calls) for kind, calls in route.items()}

    def part(self, name):
        return self.parts.get(name)

    def eventFilter(self, watched, event):   # noqa: N802 - Qt's name
        calls = self.route.get(event.type())
        if calls is not None:
            for call in calls:
                call(watched, event)
        return False


def app_guard(app):
    """The application's one AppGuard, installed the first time it is asked for."""
    guard = getattr(app, "_sharever_app_guard", None)
    if guard is None:
        guard = AppGuard(app)
        app.installEventFilter(guard)
        app._sharever_app_guard = guard
    return guard


class BackGuard:
    """The mouse's side buttons anywhere in a Connect window go one page back or forward (build13 feedback, 0.5.6).
    A press is delivered again to each parent that ignores it: it counts once."""

    def __init__(self):
        self.last = None

    def eventFilter(self, watched, event):   # noqa: N802
        from PySide6.QtCore import Qt
        go = {Qt.MouseButton.BackButton: "go_back_page",
              Qt.MouseButton.ForwardButton: "go_forward_page"}.get(event.button())
        if go is None or not hasattr(watched, "window"):
            return False
        stamp = (event.timestamp(), event.globalPosition().toPoint().x(), event.globalPosition().toPoint().y())
        if stamp == self.last:
            return False
        self.last = stamp
        run = getattr(watched.window(), go, None)
        if callable(run):
            run()
        return False
