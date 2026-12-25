"""The card "Your mod download was interrupted", on Home and on the Mods page: Connect was closed while mods were
downloading, or the download is paused. One button goes on with what is still missing, or it is dismissed; nothing
starts by itself. The Mods page's card also shows a server's mod download that runs, with Pause. The facts come from
client_mods_qt.ClientModsModel (interrupted), which reads them off the UI thread."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ..client_mods import ARK_OPEN
from ..client_mods_qt import SERVER
from ..components import Meter, button, icon_pixmap, label, set_shown
from .mods import WORLD_RUNS, left_text

TITLE = "Your mod download was interrupted"
GOING = "Your mods are downloading"
STOPPED = "Your mod download stopped"
SERVERS = "The server’s mod download was interrupted"   # the server's own copy: ARK may stay open
PAUSED = "The server’s mod download is paused"
RUNS = "The server’s mods are downloading"
LOOKING = "Looking at what is still missing…"


class InterruptedCard(QFrame):
    WIDE = 720      # px: the buttons fit beside the words

    def __init__(self, ctx, parent, running=False):
        """``running``: a server's mod download that runs shows here too, with Pause (the Mods page)."""
        super().__init__(parent)   # from the start: a page opened later shows an offer that is already known
        self.ctx, self.running = ctx, running
        self.setObjectName("card")
        self.wide = None
        self.following = None   # (key, kind) of the run Continue started: the card shows how it goes
        grid = self.grid = QGridLayout(self)
        grid.setContentsMargins(20, 16, 20, 16)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        tile = QLabel()
        tile.setObjectName("toastTile")
        tile.setFixedSize(40, 40)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setPixmap(icon_pixmap("Download", "accentHighlight", 18))
        grid.addWidget(tile, 0, 0, Qt.AlignmentFlag.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(3)
        self.title = label(TITLE, "row-title", wrap=True)
        self.text = label("", "muted", wrap=True)
        self.blocked = label("", "warning-small", wrap=True)
        for line in (self.title, self.text, self.blocked):
            words.addWidget(line)
        words.addStretch(1)
        grid.addLayout(words, 0, 1)
        self.actions = QWidget()
        row = QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.dismiss_button = button("Dismiss", self.dismiss, "ghost")
        self.dismiss_button.setAccessibleName("Dismiss: don’t continue this mod download")
        self.continue_button = button("Continue", self.go_on, "primary", "Download")
        self.continue_button.setAccessibleName("Continue the mod download")
        self.pause_button = button("Pause", self.pause, "secondary")
        self.pause_button.setAccessibleName("Pause the server’s mod download")
        for control in (self.dismiss_button, self.continue_button, self.pause_button):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            row.addWidget(control)
        self.meter = Meter(warn_above=None, tone="accent")
        grid.addWidget(self.meter, 2, 0, 1, 3)
        grid.setColumnStretch(1, 1)
        self.place()
        for source in (self.model(), getattr(ctx, "hosting", None)):   # the offer or the run moved; ARK opened
            changed = getattr(source, "changed", None)
            if changed is not None and hasattr(changed, "connect"):
                changed.connect(self.refresh)
        self.hide()
        self.refresh()

    def model(self):
        return getattr(self.ctx, "client_mods", None)

    def ark_open(self):
        offers = getattr(self.model(), "interrupted", ())
        if offers and offers[0][0].kind == SERVER:
            return False   # the server's Mods folder isn't the game's
        return bool(getattr(getattr(self.ctx, "hosting", None), "ark_client_open", False))

    def world_runs(self):
        """Whether the offered download is a server's and a world runs or starts here: the server folder is in use."""
        offers = getattr(self.model(), "interrupted", ())
        active = getattr(getattr(self.ctx, "hosting", None), "active", None)
        return bool(offers) and offers[0][0].kind == SERVER and callable(active) and active() is True

    def server_job(self):
        """The server download that runs, for the Mods page."""
        job = getattr(self.model(), "job", None) if self.running else None
        return job if job is not None and job.kind == SERVER and not job.stopped else None

    def place(self):
        """The buttons beside the words when they fit, else below them."""
        wide = self.width() >= self.WIDE
        if wide == self.wide:
            return
        self.wide = wide
        self.grid.removeWidget(self.actions)
        if wide:
            self.grid.addWidget(self.actions, 0, 2, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight)
        else:
            self.grid.addWidget(self.actions, 1, 1, Qt.AlignmentFlag.AlignLeft)

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        self.place()

    def facts(self):
        """(title, words, whether Continue and Dismiss are offered, fraction) or None for no card."""
        model = self.model()
        offers = getattr(model, "interrupted", ())
        if self.following is not None and not model.continuing:   # there is no job yet while Continue looks
            key, kind = self.following
            job = model.job
            if job is not None and (job.world_id, job.kind) == self.following:
                return GOING, " · ".join(part for part in (model.names.get(key), job.line()) if part), False, False, \
                    job.fraction
            if model.queued(key, kind):
                return GOING, "Waiting for the other download to finish.", False, False, None
            error = model.errors.get((kind, key), "")
            if error:
                return STOPPED, error, False, True, None
            self.following = None   # done, or stopped by the player
        job = self.server_job()
        if job is not None:
            return RUNS, " · ".join(part for part in (model.names.get(job.world_id), job.line()) if part), False, \
                False, job.fraction
        if not offers:
            return None
        run, rest = offers[0]
        head = PAUSED if run.paused else SERVERS if run.kind == SERVER else TITLE
        if model.continuing:
            return head, LOOKING, True, True, None
        if model.interrupted_note:
            return head, model.interrupted_note, bool(rest), True, None
        return head, " · ".join(part for part in (run.name, left_text(run, rest)) if part), True, True, None

    def refresh(self):
        try:
            facts = self.facts() if self.model() is not None else None
            set_shown(self, facts is not None)
        except RuntimeError:   # the page was closed meanwhile
            return
        if facts is None:
            return
        title, words, can_continue, can_dismiss, fraction = facts
        self.title.setText(title)
        self.text.setText(words)
        blocked = ARK_OPEN if can_continue and self.ark_open() else WORLD_RUNS if can_continue and self.world_runs() \
            else ""
        self.blocked.setText(blocked)
        set_shown(self.blocked, bool(blocked))
        busy = self.model().continuing
        set_shown(self.continue_button, can_continue)
        self.continue_button.setEnabled(not blocked and not busy)
        set_shown(self.dismiss_button, can_dismiss)
        self.dismiss_button.setEnabled(not busy)
        can_pause = title == RUNS
        set_shown(self.pause_button, can_pause)
        set_shown(self.actions, can_continue or can_dismiss or can_pause)
        set_shown(self.meter, fraction is not None)
        if fraction is not None:
            self.meter.set_value(fraction)
        self.setAccessibleName(f"{title}. {words}")

    def go_on(self, _checked=False):
        model = self.model()
        if self.ark_open() or self.world_runs() or not model.interrupted:
            self.refresh()
            return
        run = model.interrupted[0][0]
        if model.continue_interrupted():
            self.following = (run.key, run.kind)

    def pause(self, _checked=False):
        job = self.server_job()
        if job is not None:
            self.following = None
            self.model().pause(job.world_id, SERVER)
        self.refresh()

    def dismiss(self, _checked=False):
        if self.following is not None:
            self.following = None
            self.refresh()
            return
        self.model().dismiss_interrupted()
        self.refresh()
