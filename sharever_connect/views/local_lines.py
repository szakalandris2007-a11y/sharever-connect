"""Diagnostics' local-lines actions (22 Dec): what to do about INI lines that live only on this PC.

The World settings row says how many settings of which mod or kind they are and who goes without them
(travel.local_lines_words). It is a tip, not a fault. Under it:

- Keep with the world (the world's owner, once sharever.app can store INI lines): a preview of the lines, the
  file and the size; on confirm one worlds/update at the world's revision whose iniOverrides / gameIniOverrides
  are the server's current text plus these lines (travel.keep_plan checks sharever.app's rules first). A stale
  revision reads the world again and says so. After it the lines are the server's: the tip goes.
- Leave them as they are: no more words about exactly these lines (a fingerprint per world in Connect's state); a
  change brings them up again.
- Show settings: the raw lines, monospace, scrollable, capped.

The write to sharever.app happens only on the button's click. File reads and writes run off the UI thread.
"""

import threading

import shiboken6
from PySide6.QtCore import QObject, QSize, Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QHBoxLayout, QPlainTextEdit, QSizePolicy, QVBoxLayout, QWidget

from .. import travel
from ..components import MONO_FAMILY, Dialog, Reveal, button, label

SHOWN_LINES = 200            # Show settings shows at most this many lines …
SHOWN_CHARS = 60_000         # … and this many characters
PREVIEW_LINES = 40

CHECKING = "Checking whether this world can keep them…"
SIGN_IN = "Sign in to Sharever to keep them with the world."
NOT_YET = "Sharever can’t store these settings yet. They still move with the world’s save."
NOT_OWNER = "Only the world’s owner can keep them with the world."
NOT_THERE = "This world isn’t on Sharever, so they can only stay on this PC."
STALE = ("This world changed a moment ago. Press Keep with the world to try again.")


def overrides_storable(social):
    """True when sharever.app takes INI override fields in worlds/update: its release says so (server_features)
    and Connect's own request check lets them through (parity's worlds/update schema)."""
    features = getattr(social, "features", None)
    if not getattr(features, "overrides", False):
        return False
    from ..parity import V28
    properties = V28["worlds/update"][0].get("properties", {})
    return all(field in properties for field in travel.OVERRIDE_FIELDS)


def field_limit():
    """Characters an override field may hold: sharever.app's limit, and never more than Connect itself reads
    back from worlds/get."""
    from ..parity import EDITABLE_WORLD, V28
    limits = [travel.MAX_FIELD]
    for schema in (EDITABLE_WORLD, V28["worlds/update"][0]):
        for field in travel.OVERRIDE_FIELDS:
            most = ((schema.get("properties") or {}).get(field) or {}).get("maxLength")
            if isinstance(most, int):
                limits.append(most)
    return min(limits)


def capped(lines, count=SHOWN_LINES, chars=SHOWN_CHARS):
    """The lines as one text, at most ``count`` lines and ``chars`` characters, with a last line naming the rest."""
    out, used = [], 0
    for line in lines[:count]:
        if used + len(line) > chars:
            break
        out.append(line)
        used += len(line) + 1
    if len(out) < len(lines):
        out.append(f"… and {len(lines) - len(out)} more")
    return "\n".join(out)


def update_body(world_id, revision, fields):
    """The worlds/update body Keep with the world sends."""
    return {"worldId": world_id, "expectedRevision": revision, **fields}


def keep_words(_report, plan, world):
    """The preview's line: what every host of this world does from now on."""
    count, there = len(plan["kept"]), plan["already"]
    text = f"Every PC that hosts {world} then uses {'this setting' if count == 1 else f'these {count} settings'}."
    return text + (f" {there} {'is' if there == 1 else 'are'} already there." if there else "")


def left_out_words(plan):
    """"2 settings stay on this PC: BanListURL (settings that hold …)" or ""."""
    left = plan["left_out"]
    if not left:
        return ""
    named = "; ".join(f"{key} ({why})" for (_, _section, key, _value), why in left[:4])
    more = f"; and {len(left) - 4} more" if len(left) > 4 else ""
    return f"{len(left)} setting{' stays' if len(left) == 1 else 's stay'} on this PC: {named}{more}."


def secret_words(report):
    """"Never sent: ApiKey, MysqlPass. Passwords, keys and web addresses stay on this PC." or "" (names only)."""
    names = list(getattr(report, "secrets", ()) or ())
    if not names:
        return ""
    shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
    return f"Never sent: {shown}. Passwords, keys and web addresses stay on this PC."


class _Hand(QObject):
    done = Signal(object, object)   # (result, error) from a thread, handed to the UI thread


def off_thread(owner, work, then):
    """``work()`` on a thread of its own; ``then(result, error)`` on the UI thread while ``owner`` lives."""
    hand = _Hand(owner)

    def finished(result, error):
        hand.deleteLater()
        if shiboken6.isValid(owner):
            then(result, error)

    hand.done.connect(finished)

    def run():
        try:
            result, error = work(), None
        except Exception as problem:   # noqa: BLE001 - handed back, never lost on the thread
            result, error = None, problem
        try:
            hand.done.emit(result, error)
        except RuntimeError:   # the page was closed meanwhile
            pass

    threading.Thread(target=run, name="local-lines", daemon=True).start()


class FittedBox(QPlainTextEdit):
    """A lines box as tall as its lines, up to ``most`` px; more lines scroll (22 Dec, shot 22: one line in a box
    160 px tall)."""

    def __init__(self, most):
        super().__init__()
        self.most = most
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def wanted(self):
        """Every line whole, as QPlainTextEdit counts it before it offers to scroll: the lines' own heights (the
        first and last with the document's margin), the margin once more and a pixel."""
        self.ensurePolished()
        document = self.document()
        layout, block, lines = document.documentLayout(), document.firstBlock(), 0
        while block.isValid():
            lines += int(layout.blockBoundingRect(block).height())
            block = block.next()
        margin = document.documentMargin()
        across = document.size().width() + 2 * margin > self.viewport().width()
        bar = self.horizontalScrollBar().sizeHint().height() if across else 0
        margins = self.contentsMargins()
        return min(self.most, lines + round(margin) + 1 + margins.top() + margins.bottom() + bar)

    def sizeHint(self):   # noqa: N802
        return QSize(super().sizeHint().width(), self.wanted())

    def minimumSizeHint(self):   # noqa: N802
        return QSize(super().minimumSizeHint().width(), self.wanted())

    def resizeEvent(self, event):   # noqa: N802
        super().resizeEvent(event)
        if self.height() != self.wanted():
            self.updateGeometry()   # a width that adds or drops the bar across


def lines_box(text, height, fit=False):
    """A read-only box of INI lines, ``height`` px tall, or (``fit``) as tall as its lines up to ``height``."""
    box = FittedBox(height) if fit else QPlainTextEdit()
    box.setReadOnly(True)
    box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    font = QFont(MONO_FAMILY)
    font.setPixelSize(12)
    box.setFont(font)
    if not fit:
        box.setFixedHeight(height)
    box.setPlainText(text)
    return box


class LocalLinesPanel(QWidget):
    """Keep with the world · Leave them as they are · Show settings, for one world's local-only lines."""

    changed = Signal()   # a choice was made: Diagnostics reads the lines again

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.report = self.root = None
        self.world = "This world"
        self.access = None      # (world id, fingerprint) the access check was made for
        self.busy = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.keep = button("Keep with the world", self.keep_clicked, "secondary", "Upload")
        self.leave = button("Leave them as they are", self.leave_clicked, "secondary", "Check")
        self.toggle = button("Show settings", self.toggle_lines, "link", "Code")
        for control in (self.keep, self.leave, self.toggle):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            actions.addWidget(control)
        actions.addStretch()
        layout.addLayout(actions)
        self.why = label("", "small", wrap=True)   # why Keep isn't offered, or what just happened
        self.why.hide()
        layout.addWidget(self.why)
        self.lines = lines_box("", 180)
        self.lines.hide()
        layout.addWidget(self.lines)
        self.keep.hide()

    # What is shown -----------------------------------------------------------------------------------
    def show_report(self, report, root, world):
        """Show the actions for ``report`` (travel.LocalLines) of the install at ``root``."""
        same = self.report is not None and (self.report.world_id, self.report.fingerprint) == (
            report.world_id, report.fingerprint)
        self.report, self.root, self.world = report, root, world or "This world"
        if not same:
            self.lines.setPlainText(capped(report.lines()))
        if self.lines.isVisible():
            self.toggle.setText("Hide settings")
        if not same or self.access is None:
            self.check_access()

    def say(self, text):
        self.why.setText(text)
        self.why.setVisible(bool(text))

    def toggle_lines(self):
        motion = Reveal.of(self.lines)   # the shared fold: what is below glides, both ways
        shown = self.lines.isHidden() or not motion.target
        motion.set_open(shown)
        self.toggle.setText("Hide settings" if shown else "Show settings")

    def social(self):
        social = getattr(self.ctx, "social", None)
        if social is None or not hasattr(social, "call") or not getattr(social, "available", True):
            return None
        return social

    def check_access(self):
        """Offer Keep with the world only to the world's owner, and only when sharever.app can store the lines;
        otherwise say why."""
        report = self.report
        self.keep.hide()
        self.access = (report.world_id, report.fingerprint)
        social = self.social()
        if social is None:
            self.say(SIGN_IN)
            return
        if not overrides_storable(social):
            self.access = None   # asked again next time: the release may be confirmed by then
            self.say(NOT_YET)
            return
        self.say(CHECKING)

        def got(reply, error, code=None):
            if not shiboken6.isValid(self) or self.report is not report:
                return
            if error:   # asked again on Run checks again, never on every refresh
                self.say(NOT_THERE if code == "not_found" else f"Connect couldn’t check this world: {error}")
                return
            if not isinstance(reply, dict) or reply.get("role") != "owner" or reply.get("canEdit") is False:
                self.say(NOT_OWNER)
                return
            self.say("")
            self.keep.show()

        if not social.call("worlds/get", {"worldId": report.world_id}, got, "read this world"):
            self.access = None
            self.say(SIGN_IN)

    def set_busy(self, busy):
        self.busy = busy
        for control in (self.keep, self.leave):
            control.setEnabled(not busy)

    # Leave them as they are -------------------------------------------------------------------------------
    def leave_clicked(self):
        report, root = self.report, self.root
        if self.busy or report is None or root is None:
            return
        self.set_busy(True)

        def done(_result, error):
            self.set_busy(False)
            if error is not None:
                self.ctx.toast("That wasn’t saved", "Connect couldn’t write its state file. Try again.", "error")
                return
            self.ctx.toast("Left as they are", "Diagnostics won’t bring them up again unless they change.", "info")
            self.changed.emit()

        off_thread(self, lambda: travel.settle_local(root, report.world_id, report.fingerprint, "left"), done)

    # Keep with the world ----------------------------------------------------------------------------
    def keep_clicked(self):
        report = self.report
        social = self.social()
        if self.busy or report is None:
            return
        if social is None or not overrides_storable(social):
            self.check_access()
            return
        self.set_busy(True)

        def got(reply, error, code=None):
            if not shiboken6.isValid(self):
                return
            revision = reply.get("revision") if isinstance(reply, dict) else None
            if error or not isinstance(revision, int) or isinstance(revision, bool):
                self.set_busy(False)
                self.ctx.toast("The settings weren’t kept", error or "Connect couldn’t read the world. Try again.",
                               "error")
                return
            if reply.get("role") != "owner" or reply.get("canEdit") is False:
                self.set_busy(False)
                self.keep.hide()
                self.say(NOT_OWNER)
                return
            current = tuple(reply.get(field) or "" for field in travel.OVERRIDE_FIELDS)
            limit = field_limit()
            off_thread(self, lambda: travel.keep_plan(report.entries, current, limit),
                       lambda plan, problem: self.planned(report, revision, plan, problem))

        if not social.call("worlds/get", {"worldId": report.world_id}, got, "read this world"):
            self.set_busy(False)
            self.say(SIGN_IN)

    def planned(self, report, revision, plan, problem):
        if problem is not None or plan is None:
            self.set_busy(False)
            self.ctx.toast("The settings weren’t kept", "Connect couldn’t prepare them. Try again.", "error")
            return
        if not plan["fields"]:
            self.set_busy(False)
            if plan["already"] and not plan["left_out"]:
                self.saved(report, plan)   # every line is on sharever.app already
                return
            self.say(left_out_words(plan) or "None of these settings can go to Sharever.")
            return
        if not self.preview(report, plan):
            self.set_busy(False)
            return
        body = update_body(report.world_id, revision, plan["fields"])

        def updated(_reply, error, code=None):
            if not shiboken6.isValid(self):
                return
            self.set_busy(False)
            if error:
                if code in ("stale_revision", "conflict"):
                    self.reread()
                    return
                self.ctx.toast("The settings weren’t kept", error, "error")
                return
            self.saved(report, plan)

        social = self.social()
        if social is None or not social.call("worlds/update", body, updated, "keep these settings with the world"):
            self.set_busy(False)
            self.say(SIGN_IN)

    def preview(self, report, plan):
        """True when the owner confirms what goes to sharever.app."""
        sheet = Dialog(self.window(), "Keep these settings with the world?", keep_words(report, plan, self.world),
                       confirm="Keep with the world", header_icon="Upload")
        lines = [f"[{section}] {key}={value}" for _, section, key, value in plan["kept"]]
        sheet.body.addWidget(lines_box(capped(lines, PREVIEW_LINES), 160, fit=True))
        left = left_out_words(plan)
        if left:
            sheet.body.addWidget(label(left, "small", wrap=True))
        secrets = secret_words(report)
        if secrets:
            sheet.body.addWidget(label(secrets, "small", wrap=True))
        self.secret_line = secrets
        return sheet.exec() == Dialog.DialogCode.Accepted

    def reread(self):
        """A stale revision: read the world again, and say so. The next press uses the new revision."""
        self.say(STALE)
        social, report = self.social(), self.report

        def got(_reply, error, _code=None):
            if shiboken6.isValid(self) and self.report is report and error:
                self.say(f"This world changed on Sharever a moment ago, and Connect couldn’t read it again: "
                         f"{error}")

        if social is not None:
            social.call("worlds/get", {"worldId": report.world_id}, got, "read this world")

    def saved(self, report, plan):
        """The lines are the world's now: nothing more to say (the next apply owns them)."""
        root = self.root
        count = len(plan["kept"]) + plan["already"]
        left = left_out_words(plan)

        def done(_result, error):
            if error is not None:
                self.ctx.toast("Kept with the world", "Diagnostics may still name them until the world starts "
                                                      "again.", "success")
            else:
                self.ctx.toast("Kept with the world", f"{count} setting{' is' if count == 1 else 's are'} now part "
                                                      f"of {self.world}." +
                               (f" {left}" if left else ""), "success")
            self.keep.hide()
            self.changed.emit()

        if root is None:
            done(None, None)
            return
        off_thread(self, lambda: travel.settle_local(root, report.world_id, report.fingerprint, "kept"), done)
