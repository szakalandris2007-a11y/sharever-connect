"""A world that uses a shared list (Mods 0.5.0, Follow): its Mods tab says when the list has a newer revision, with
What changed, and the host PC puts that revision in right before the world starts there (mods_follow).

* FollowCard, at the top of a web world's Mods tab: "New version" with the revision the world uses and the newer
  one, and See what changed (mods_list.WhatChanged). A pinned world says it keeps its revision. A list that isn't
  shared any more says so; the world keeps its own mods.
* before_start, called by Worlds' Start on the PC that hosts the world (the world's owner): a followed list's
  newer revision becomes the world's mods with worlds/update at the world's revision, then worlds/modlist moves the
  link. Never while the world runs; a pinned link never moves; any failure starts the world with the mods it has.
"""

import logging

import shiboken6
from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

from .. import list_pictures
from ..background import read_later
from ..components import Pill, SpillRow, button, hint, label, set_shown
from ..mods_api import ModsApi, ModsError
from ..mods_follow import look, world_mods
from ..pack_keeper import leaves_none
from .mods_art import RedTile
from .mods_parts import KIND_ICONS

log = logging.getLogger("sharever_connect.views.mods_follow")

RUNNING = ("running", "starting", "stopping")
STALE = "stale_revision"
# Start never waits on this step for longer (0.5.0): an answer that never comes, or a mistake while reading one,
# still lets the world start with the mods it has.
WATCHDOG_MS = 20_000
USE_NEW = "Use the new version"
SKIP_NEW = "Start without it"
SHOWN_NAMES = 8


def mods_api_for(ctx):
    """ModsApi when sharever.app answers the shared lists' routes (the modlists probe said yes), else None."""
    social = getattr(ctx, "social", None)
    post = getattr(getattr(social, "client", None), "mods_post", None)
    has = getattr(getattr(social, "features", None), "has", None)
    if not callable(post) or not (callable(has) and has("modlists") is True):
        return None
    return ModsApi(post)


def card_words(found):
    """(pill words, pill tone, title, line, show What changed) for a world's link, or None to show nothing."""
    newest = found.newest
    name = newest.name if newest is not None else ""
    if found.gone:
        return ("No longer shared", "neutral", "The list this world followed isn’t shared any more",
                "This world keeps its own mods.", False)
    if found.newer and found.link.sync == "follow":
        return ("New version", "accent", f"{name}: a newer version is available",
                "This world uses an older version of this list. The new one goes in at the world’s next "
                "start.", True)
    if found.newer:
        return ("Kept on this version", "neutral", f"{name}: a newer version is available",
                "This world keeps its older version of this list, whatever changes later.", True)
    if found.link.sync == "follow":
        return ("Up to date", "neutral", f"Follows {name}", "A new version goes into this world at its next start.", False)
    return ("Kept on this version", "neutral", f"Uses {name}", "This version stays, whatever changes later.", False)


class FollowCard(QFrame):
    """The world's shared list at the top of its Mods tab (shown only for a world linked to a list)."""

    def __init__(self, ctx, world_id, model=None):
        super().__init__()
        self.ctx, self.world_id = ctx, world_id
        self.model = model
        self.found = None
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 16, 10)
        row.setSpacing(12)
        self.tile = RedTile(KIND_ICONS["mods"], 40)
        row.addWidget(self.tile, 0, Qt.AlignmentFlag.AlignVCenter)
        # One row: its name, where it stands, and what that means behind the "?"
        named = SpillRow(spacing=10, tight=True, room=lambda: self.title.fontMetrics().horizontalAdvance(
            self.title.text()) + 2)
        self.title = label("", "row-title", wrap=True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)   # another player's words
        self.pill = Pill("", "neutral")
        self.line = hint("")
        for widget in (self.title, self.pill, self.line):
            named.addWidget(widget)
        middle = QVBoxLayout()   # in the middle of the row, on one line or two
        middle.addStretch(1)
        middle.addLayout(named)
        middle.addStretch(1)
        row.addLayout(middle, 1)
        self.look = button("See what changed", self.what_changed, "secondary", "swap")
        self.look.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        row.addWidget(self.look, 0, Qt.AlignmentFlag.AlignVCenter)
        self.hide()

    def read(self, api):
        def work():
            try:
                return look(api, self.world_id)
            except ModsError as error:
                log.info("A world's shared list couldn't be read: %s", error.code)
                return None
            except Exception as error:   # noqa: BLE001 - the card stays hidden, it never waits for ever
                log.info("A world's shared list couldn't be read: %s", type(error).__name__)
                return None

        read_later(self, f"follow {self.world_id}", work, self.show_found)

    def show_found(self, found):
        self.found = found
        words = card_words(found) if found is not None else None
        set_shown(self, words is not None)
        if words is None:
            return
        pill, tone, title, line, look_ = words
        self.pill.set(pill, tone)
        self.title.setText(title)
        self.line.tip_text = line
        self.line.setAccessibleDescription(line)
        set_shown(self.look, look_)
        kind = found.newest.kind if found.newest is not None else "mods"
        self.tile.set_glyph(KIND_ICONS.get(kind, "Puzzle"))
        if not list_pictures.shared().want(self.tile, list_pictures.api_of(self.ctx), found.newest):
            self.tile.set_picture(None)
        self.setAccessibleName(f"{title}. {line}")

    def what_changed(self):
        found = self.found
        if found is None or found.newest is None:
            return
        from .mods_list import WhatChanged
        model = self.model
        if model is None:
            from .mods_page import ModsModel
            model = self.model = ModsModel(self.ctx)
        WhatChanged(self.window(), model, found.newest, found.used, found.newest.revision,
                    world_id=self.world_id if found.moves or found.newer else None).exec()


def attach_follow(tab, ctx):
    """The world page's hook: the card at the top of a web world's Mods tab (views.world_mods.WorldModsTab)."""
    world_id = getattr(tab, "world_id", "")
    api = mods_api_for(ctx)
    if not world_id or api is None:
        return None
    card = FollowCard(ctx, world_id)
    tab.follow_card = card
    tab.layout().insertWidget(0, card)
    card.read(api)
    return card


# Right before a world starts on its host ------------------------------------------------------------------------
def applies(world, mode):
    """True when Start on this PC may put a followed list's newer revision into ``world`` first: this PC hosts it
    (``mode`` "here", or the world's host is this PC), the world doesn't run, and its owner presses Start."""
    return (world.get("role") == "owner" and world.get("status") not in RUNNING
            and (mode == "here" or world.get("hostIsThisDevice") is True))


class BeforeStart(QObject):
    """One world's step before its start on this host. ``run`` returns True when it took over: ``then()`` runs
    once it is over, whatever happened (the world always starts)."""

    def __init__(self, ctx, api, parent=None):
        super().__init__(parent)
        self.ctx, self.api = ctx, api

    def call(self):
        call = getattr(getattr(self.ctx, "social", None), "call", None)
        return call if callable(call) else None

    def toast(self, *words):
        show = getattr(self.ctx, "toast", None)
        if callable(show):
            show(*words)

    def removal_words(self, found, added, removed, lost):
        """(title, words, warning) for the confirm when a followed list's new revision takes mods out. ``added``
        and ``removed`` are (id, name); ``lost`` the removed ones whose items live in a save of their own."""
        def names(pairs):
            shown = ", ".join(name or mod_id for mod_id, name in pairs[:SHOWN_NAMES])
            return shown + (f" and {len(pairs) - SHOWN_NAMES} more" if len(pairs) > SHOWN_NAMES else "")

        newest = found.newest
        title = f"{newest.name}: the new version removes mods"
        lines = [f"Removed: {names(removed)}."]
        if added:
            details = getattr(getattr(self.ctx, "client_mods", None), "details", None) or {}
            sizes = [getattr(details.get(mod_id), "size", None) for mod_id, _ in added]
            from ..mods_ai import size_words
            size = (f" Download: {size_words(sum(sizes))}." if sizes and all(isinstance(s, int) for s in sizes)
                    else " Download size not known yet.")
            lines.append(f"Added: {names(added)}.{size}")
        lines.append("This world uses an older version of this list now. Structures and items from a removed mod "
                     "can disappear from the save.")
        warning = (f"{names(lost)} keeps items in its own save. They are lost when it is removed." if lost else "")
        return title, " ".join(lines), warning

    def confirm_removal(self, found, added, removed, lost):
        """True for Use the new version, False for Start without it."""
        from ..components import Dialog
        title, words, warning = self.removal_words(found, added, removed, lost)
        parent = getattr(self.ctx, "window", None)
        ask = Dialog(parent if hasattr(parent, "isWindow") else None, title, words,
                     confirm=USE_NEW, cancel=SKIP_NEW, destructive=True,
                     header_icon="Puzzle")
        if warning:
            ask.body.addWidget(label(warning, "small", wrap=True))
        self.asking = ask
        try:
            return ask.exec() == Dialog.DialogCode.Accepted
        finally:
            self.asking = None

    def run(self, world, then):
        world_id = str(world.get("worldId") or "").lower()
        call = self.call()
        if not world_id or call is None:
            return False
        api = self.api
        finished = []
        watch = QTimer(self)
        watch.setSingleShot(True)
        watch.setInterval(WATCHDOG_MS)

        def timed_out():
            log.info("A followed list's step before start took too long (code M74): the world starts")
            end()

        watch.timeout.connect(timed_out)

        def guarded(step):
            """``step`` on the UI thread: a mistake in it ends the step (the world starts), logged by its type."""
            def run_step(*args, **kwargs):
                try:
                    return step(*args, **kwargs)
                except Exception as error:   # noqa: BLE001
                    log.info("A followed list's step before start failed: %s", type(error).__name__)
                    end()
            return run_step

        def end(problem=None, found=None):
            if finished:
                return
            finished.append(1)
            watch.stop()
            if problem and found is not None:
                log.info("A followed list's new revision waits (code M71): %s", problem)
                self.toast(f"{found.newest.name} stays on its older version",
                           "Connect couldn’t put the new version in before this start. The world starts with the "
                           "mods it has.", "warning")
            then()

        def work():
            try:
                from ..mod_saves import owners
                owners()   # read here, off the UI thread: the confirm below needs it
            except Exception as error:   # noqa: BLE001
                log.info("The mod-save list couldn't be read: %s", type(error).__name__)
            try:
                return look(api, world_id), None
            except ModsError as error:
                return None, error.code
            except Exception as error:   # noqa: BLE001  (a bad answer must never hold the start: the type only)
                log.info("A followed list couldn't be looked at: %s", type(error).__name__)
                return None, type(error).__name__

        @guarded
        def looked(answer):
            if finished:
                return
            try:
                found, problem = answer
            except (TypeError, ValueError):
                end()
                return
            if found is None or not found.moves:
                end()   # not linked, pinned, gone (the world keeps its mods) or already the newest
                return
            if found.newest.kind not in ("mods", "world"):
                end()
                return
            read(found, retried=False)

        approved = set()   # the mods the owner said may go

        def changes(reply, new):
            """(added, removed) as (id, name) between the world's mods now and ``new``. One that is only turned off
            counts as removed: the world runs without it all the same."""
            now = [item for item in reply.get("mods") or ()
                   if isinstance(item, dict) and isinstance(item.get("id"), str)]
            now_ids = {item["id"] for item in now}
            new_ids = {item["id"] for item in new}
            off = {item["id"] for item in new if item.get("enabled") is False}
            added = [(item["id"], item.get("label") or "") for item in new if item["id"] not in now_ids]
            removed = [(item["id"], str(item.get("label") or "")[:80]) for item in now if item["id"] not in new_ids]
            removed += [(item["id"], f"{str(item.get('label') or '')[:80] or item['id']} (turned off)") for item in now
                        if item["id"] in off and item.get("enabled") is not False]
            return added, removed

        def read(found, retried):
            @guarded
            def got(reply, error, _code=None):
                if finished:
                    return
                revision = reply.get("revision") if isinstance(reply, dict) else None
                if error or not isinstance(revision, int) or isinstance(revision, bool):
                    end(error or "no number", found)
                    return
                if reply.get("canEdit") is False or reply.get("role") not in (None, "owner"):
                    end()   # only the owner changes a world's mods: the new version waits for them
                    return
                new = world_mods(found.newest)
                if leaves_none(reply.get("mods"), new) or not isinstance(reply.get("mods"), list):
                    log.info("A followed list's new revision has no mods: the world keeps its own (code M76)")
                    end()
                    return
                added, removed = changes(reply, new)
                if not approved.issuperset(mod_id for mod_id, _name in removed):   # asked again for one more, too
                    # Mods taken out can take structures and items from the save: the owner says yes first.
                    from ..mod_saves import owners
                    try:
                        keeps = owners()
                    except Exception:   # noqa: BLE001
                        keeps = frozenset()
                    lost = [pair for pair in removed if pair[0] in keeps]
                    watch.stop()   # the owner reads at their own pace
                    yes = self.confirm_removal(found, added, removed, lost)
                    if finished:
                        return
                    if not yes:
                        log.info("A followed list's new revision waits: the owner started without it (code M75)")
                        end()
                        return
                    approved.update(mod_id for mod_id, _name in removed)
                    watch.start()
                body = {"worldId": world_id, "expectedRevision": revision, "mods": new}
                if not call("worlds/update", body, lambda r, e, c=None: updated(found, retried, e, c),
                            "set this world’s mods"):
                    end("not connected", found)

            if not call("worlds/get", {"worldId": world_id}, got, "read this world"):
                end("not connected", found)

        @guarded
        def updated(found, retried, error, code):
            if finished:
                return
            if error:
                if code == STALE and not retried:
                    read(found, retried=True)
                else:
                    end(code or "update", found)
                return

            def link():
                try:
                    api.link_world(world_id, found.newest.id, revision=found.newest.revision, sync="follow")
                    return None
                except ModsError as failure:
                    return failure.code
                except Exception as failure:   # noqa: BLE001
                    return type(failure).__name__

            @guarded
            def linked(problem):
                if problem:
                    log.info("The world's mods moved, its list link didn't (code M72): %s", problem)
                log.info("A followed list's new revision went into a world before its start (code M73)")
                self.toast(f"{found.newest.name}: the new version is in",
                           "The world starts with the list’s new version. Friends download new mods when they join.",
                           "success")
                end()

            read_later(self, f"follow link {world_id}", link, linked)

        watch.start()
        read_later(self, f"follow look {world_id}", work, looked)
        return True


def before_start(owner, ctx, world, mode, then):
    """Worlds' Start hook: True when the step took over (``then()`` follows once it is over), False when there is
    nothing to do first (the caller starts at once)."""
    if not applies(world, mode):
        return False
    api = mods_api_for(ctx)
    if api is None:
        return False
    step = getattr(owner, "_before_start", None)
    if step is None or not shiboken6.isValid(step):
        step = BeforeStart(ctx, api, owner if isinstance(owner, QObject) else None)
        try:
            owner._before_start = step
        except AttributeError:
            pass
    return step.run(world, then)
