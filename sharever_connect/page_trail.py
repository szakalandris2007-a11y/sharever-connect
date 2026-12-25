"""Back and forward through Connect, like a browser (0.5.6, the owner: back with the mouse, "but forward too").

The mouse's side buttons, Alt+Left and Alt+Right walk it; a page's own "‹" counts as a step back, so forward undoes
it. A page may have steps of its own: its ``back_one()`` takes one and answers True, or better a function that takes
it again (which answers False once the page shows something else). A view with ``place()`` and ``go_to(place)`` is
found again as it was: the same world on the same tab.
"""

from contextlib import contextmanager

KEPT = 30   # steps remembered each way


class PageTrail:
    def __init__(self, window):
        self.window = window
        self.behind, self.ahead = [], []   # (page, its place, the function that takes an inner step again or None)
        self.walking = None                # "back" or "forward" while the trail itself moves the window

    def view(self, page):
        views = getattr(self.window, "views", None)
        return views[page] if views is not None and 0 <= page < len(views) else None

    def here(self, again=None):
        page = self.window.stack.currentIndex()
        place = getattr(self.view(page), "place", None)
        return page, place() if callable(place) else None, again

    def leaving(self):
        """The window is about to show something else: what is on screen now becomes the last step behind."""
        if self.walking == "back" or self.window.stack.currentIndex() < 0:
            return
        self.behind.append(self.here())
        del self.behind[:-KEPT]
        if self.walking is None:
            self.ahead.clear()

    @contextmanager
    def walk(self, way):
        self.walking, before = way, self.walking
        try:
            yield
        finally:
            self.walking = before

    def show(self, page, place):
        """Open ``page`` as it was. False when that is on screen already, or what it showed is gone."""
        now = self.here()
        if (page, place) == now[:2]:
            return False
        go_to = getattr(self.view(page), "go_to", None)
        if place is not None and callable(go_to):
            return bool(go_to(place))
        if page == now[0]:
            return False
        self.window.open_view(page)
        return True

    def step_ahead(self, came_from):
        self.ahead.append(came_from)
        del self.ahead[:-KEPT]

    def back(self):
        """One step back: inside the page first, else to where the player came from. True when it went somewhere."""
        if self.back_inside():
            return True
        came_from = self.here()
        if self.behind and not self.window.may_leave_world(self.behind[-1][0], self.back):
            return True   # asked, and the page stays: the trail too
        with self.walk("back"):
            while self.behind:
                page, place, _again = self.behind.pop()
                if self.show(page, place):
                    self.step_ahead(came_from)
                    return True
        return False

    def back_inside(self):
        """A step the page itself has to take back. True when there was one."""
        came_from = self.here()
        back_one = getattr(self.view(came_from[0]), "back_one", None)
        if not callable(back_one):
            return False
        with self.walk("back"):
            step = back_one()
        if not step:
            return False
        if self.window.stack.currentIndex() != came_from[0]:
            self.step_ahead(came_from)
        elif callable(step):
            self.step_ahead((*came_from[:2], step))
        else:
            self.ahead.clear()   # nothing takes this step again, so nothing after it can follow
        return True

    def forward(self):
        """The step last taken back, again."""
        while self.ahead:
            step = page, place, again = self.ahead.pop()
            if again is not None:
                if page == self.window.stack.currentIndex() and again():
                    return True
                self.ahead.clear()
                return False
            if not self.window.may_leave_world(page, self.forward):
                self.ahead.append(step)
                return True
            with self.walk("forward"):
                if self.show(page, place):
                    return True
        return False

    def up(self, page):
        """A page's own "‹" to the page it belongs to."""
        came_from = self.here()
        if self.walking is not None or came_from[0] == page:
            self.window.open_view(page)
            return
        with self.walk("back"):
            self.window.open_view(page)
        if self.window.stack.currentIndex() == page:   # not kept back by unsaved changes
            self.step_ahead(came_from)
            if self.behind and self.behind[-1][0] == page:
                self.behind.pop()


def go_up(ctx, page):
    trail = getattr(getattr(ctx, "window", None), "trail", None)
    if trail is not None:
        trail.up(page)
    else:
        ctx.open_view(page)
