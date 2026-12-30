"""A world's Overview (0.5.6): how it stands in three tiles, as on Live (who plays, the last save, the mods), under them
what one can choose (creatures, settings). Every tile is one fact and opens its place, which has the rest; a second line
stands there only for something wrong. What the header above says (running, ready, waiting) isn't said again here."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QVBoxLayout, QWidget

from ..components import show_if
from ..layouts import widget_at
from .. import who_plays
from ..words import pc_words
from . import card_words
from .parts import GAP, Dial, Tiles, say, tile

NO_PASSWORD_HERE = "Its password is missing on this PC"


def count_words(count, one, none):
    return none if not count else f"1 {one}" if count == 1 else f"{count} {one}s"


def mods_words(count, ready=None):
    """The Mods tile; ``count`` None: not known right now. ``ready``: how many of them this PC has, None: not known."""
    if not count:
        return "Mods" if count is None else "No mods"
    if ready is None:
        return count_words(count, "mod", "")
    return f"{count_words(count, 'mod', '')} ready" if ready >= count else f"{ready} of {count} mods ready"


def looked_at(panel):
    """The world's mods as this PC's last look found them; none while there was no look yet."""
    mods = panel.mods()
    return tuple(mods.states) if mods is not None else ()


class ModsTile:
    """The Mods tile says how many are ready; the list with its Check now shows only while some aren't. A mod added or
    taken off is in the world's own count first: until this PC has looked at the new list, the tile says only how many
    mods there are, not how many of the old list are ready (0.5.8)."""

    def __init__(self, view, layout, world_id, name, shown, count):
        self.shown, self.count, self.older = shown, None, None
        self.fold = view.mods_fold(world_id, name)
        layout.addWidget(self.fold)
        self.fold.panel.summary_changed.connect(self.look)
        self.tell(count)

    def tell(self, count):
        """How many mods the world has now."""
        if count != self.count:
            found = tuple(item.id for item in looked_at(self.fold.panel))
            self.count, self.older = count, found if len(found) != count else None
        self.look()

    def look(self, _summary=""):
        states = looked_at(self.fold.panel)
        ready, count = sum(1 for item in states if item.state == "ready"), len(states)
        self.fold.setVisible(ready < count)
        if self.older is not None and tuple(item.id for item in states) != self.older:
            self.older = None
        if not count or self.older is not None:
            say(self.shown, mods_words(self.count))
            self.shown.glyph.set_share(None)
        else:
            say(self.shown, mods_words(count, ready))
            self.shown.glyph.set_share(ready / count)


def put_away(line):
    """Hidden on purpose; a line that isn't on screen yet is "hidden" too."""
    return line.isHidden() and line.testAttribute(Qt.WidgetAttribute.WA_WState_ExplicitShowHide)


class ModsNeeds(QFrame):
    """What a world's mods still need on this PC, with the button that does it: to play, and for a world this PC hosts
    the server's too. Only while they need something; the world's card says it in a few words (card_facts.py)."""

    def __init__(self, ctx, world_id, name, world, hosted):
        super().__init__()
        from .mods import ModsLine, ServerLine
        self.ctx, self.world_id = ctx, world_id
        self.setObjectName("card")
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 12, 24, 16)
        column.setSpacing(8)
        if getattr(ctx.client_mods, "sync", None) is not None:
            from .mods_ready import ReadyLine   # against what the world's host runs (Smart Mod Sync)
            self.play = ReadyLine(ctx, world_id, name, world)
        else:
            self.play = ModsLine(ctx, world_id, name)
        self.server = ServerLine(ctx, world_id, name) if hosted else None
        for line in (self.play, self.server):
            if line is not None:
                column.addWidget(line)
        changed = getattr(ctx.client_mods, "changed", None)
        if hasattr(changed, "connect"):
            changed.connect(self.refresh)
        self.look()

    def refresh(self):
        self.play.refresh()
        if self.server is not None:
            self.server.refresh()
        self.look()

    def look(self):
        play = self.play_needs()
        if not play:
            self.play.hide()
        show_if(self, play or self.server is not None and not put_away(self.server))

    def play_needs(self):
        """Whether joining needs something first; a calm "Mods ready" is on the card's picture already."""
        from .mods_ready import CALM
        ready = getattr(self.play, "readiness", None)
        if ready is None:
            return not put_away(self.play)   # ModsLine hides itself once every mod is here
        found = ready()
        return found is not None and (found.kind not in CALM or found.gone)


class Overview(QWidget):
    """The tiles, each one fact that opens its place. The page fills itself again whenever something about
    the world changed; ``renew`` then only puts the new words on what is there (0.5.6)."""

    def __init__(self, view, kind, world, page):
        super().__init__()
        self.view, self.kind, self.world = view, kind, world
        said = self.words(world)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(GAP)
        from .worlds import tab_tile
        self.page, self.mods = page, None
        self.name, self.mods_of, self.limit = said["name"], said["mods"], said["limit"]
        mods_of = self.mods_of
        self.creatures = self.has_creatures()
        shown = {"Saves": card_words.saved(said["Saves"]), "Mods": said["Mods"]}
        self.tiles = {name: tile(name, None, shown.get(name, ""), "", *tab_tile(page, tab, hint), mark=Dial(glyph))
                      for name, glyph, tab, hint in (
                          ("People", "Users", "people", "See who can play"),
                          ("Saves", "Save", "saves", "See this world’s saves"),
                          ("Mods", "puzzle", "mods", "See this world’s mods"))}
        if self.creatures:
            self.tiles["Creatures"] = tile("Creatures", "Paw", "Creatures", "", lambda _tile: page.open_creatures(),
                                           "Choose which creatures appear in this world")
        self.tiles["Settings"] = tile("Settings", "gear", "Settings", said["Settings"],
                                      *tab_tile(page, "settings", "See this world’s settings"))
        choose = len(self.tiles) - 3
        column.addWidget(Tiles(self.tiles.values(), (3, choose), (2, 1, choose)))
        self.renew_people()
        self.hosted = self.hosts(world)
        if mods_of:
            column.addWidget(ModsNeeds(view.ctx, mods_of, said["name"], lambda: view.web.by_id().get(mods_of),
                                       self.hosted))
            self.mods = ModsTile(view, column, mods_of, said["name"], self.tiles["Mods"], said["count"])

    def has_creatures(self):
        asks = getattr(self.page, "has_creatures", None)
        return bool(callable(asks) and asks())

    def hosts(self, world):
        """Whether this PC is the one that runs it, so the server's own mods count too."""
        return self.kind == "local" or bool(world.get("hostIsThisDevice"))

    def words(self, world):
        return web_words(self.view, world) if self.kind == "web" else local_words(self.view, world)

    def renew(self, kind, world):
        """The same world, newer facts: True when they fit on what is here."""
        if kind != self.kind:
            return False
        said = self.words(world)
        if said["mods"] != self.mods_of or self.hosts(world) != self.hosted or self.has_creatures() != self.creatures \
                or said["name"] != self.name and self.mods_of:   # the mods' lines say the name
            return False
        self.world, self.limit = world, said["limit"]
        self.renew_people()
        say(self.tiles["Saves"], card_words.saved(said["Saves"]))
        if self.mods is None:
            say(self.tiles["Mods"], said["Mods"])
        else:
            self.mods.tell(said["count"])
        say(self.tiles["Settings"], line=said["Settings"])
        return True

    def renew_people(self):
        """Who plays, at once when it changes (who_plays.Follow): the rest of the page has its own moments. The ring
        says how full the world is."""
        key = self.world.get("worldId") if self.kind == "web" else self.world.key
        web = self.view.web.by_id().get(who_plays.world_uuid(key)) or (self.world if self.kind == "web" else None)
        playing, words = people(self.view.ctx, self.kind, self.world, web, self.limit)
        say(self.tiles["People"], words, playing.who())   # while somebody plays: who
        self.tiles["People"].glyph.set_share(playing.count / self.limit if playing.count and self.limit else None)


def put_overview(view, kind, world, layout):
    """The Overview of ``world`` in ``layout``: the one there renewed, or a new one in its place."""
    from .worlds import world_page_of
    for index in range(layout.count()):
        there = widget_at(layout, index)
        if isinstance(there, Overview):
            if not there.renew(kind, world):
                fresh = Overview(view, kind, world, world_page_of(layout))
                layout.replaceWidget(there, fresh)
                there.hide()
                there.deleteLater()
            return
    layout.addWidget(Overview(view, kind, world, world_page_of(layout)))


def web_overview(view, world, layout):
    """A world that lives on sharever.app and was never on this PC."""
    put_overview(view, "web", world, layout)


def local_overview(view, world, layout):
    """A world kept on this PC (also one of sharever.app that ran here)."""
    put_overview(view, "local", world, layout)


def people(ctx, kind, world, web, limit=None):
    """(who_plays.Playing, what the People tile says of it). ``web``: the world's row on sharever.app, if it has one."""
    world_id, only_here = (world.get("worldId"), False) if kind == "web" else (world.key, not world.studio)
    playing = who_plays.playing(ctx, world_id, web, only_here)
    return playing, f"{playing.count} of {limit} playing" if playing.count and limit else playing.words("People")


def missing_password(hosting, world):
    """What the Settings tile says when the world can't start for want of its password here, else "". ``world``: this
    PC's record, None when it can't host it."""
    try:
        access = hosting.world_access(world) if world is not None and hasattr(hosting, "world_access") else None
    except ValueError:
        return ""
    return NO_PASSWORD_HERE if getattr(access, "needs_password", False) is True and not access.password else ""


def web_words(view, world):
    """What Overview says of a sharever.app world: {tile: its words} (People is ``people``'s), "limit" (how many can
    play at once), "count" (its mods), "name", and "mods" (the world whose mods it follows)."""
    from .worlds import crew_words, web_save_words
    truth = view.truth(None, world)
    world_id = str(world.get("worldId") or "").lower()
    count = truth.mods
    there = world.get("hostName") or "" if world.get("status") == "running" and not world.get("hostIsThisDevice") else None
    save = (crew_words(view.ctx, world_id, there) if world.get("crewName") else "") or web_save_words(world)
    follows = world_id if world_id and count and getattr(view.ctx, "client_mods", None) is not None else ""
    return {
        "limit": truth.players, "count": count,
        "Mods": mods_words(count), "Saves": save or f"Newest save on {pc_words(world.get('hostName'))}",
        "Settings": missing_password(view.ctx.hosting, view.web_world(world)),
        "name": world.get("name") or "this world", "mods": follows}


def local_words(view, world):
    """The same for a world kept on this PC."""
    from .worlds import back_at, deleted_on_web, no_save_words, web_world_id, when_text
    hosting = view.ctx.hosting
    facts = hosting.world_facts(world) if hosting is not None and hasattr(hosting, "world_facts") else {}
    web = view.web.by_id().get(web_world_id(world) or "")
    truth = view.truth(world, web, facts)
    saved = facts.get("saved")
    save = back_at(facts["back"]) if facts.get("back") else f"Saved {when_text(saved)}" if saved else ""
    follows = web_world_id(world) if truth.mods and world.studio \
        and getattr(view.ctx, "client_mods", None) is not None else ""
    return {
        "limit": truth.players, "count": truth.mods,
        "Mods": mods_words(truth.mods),
        "Saves": save or no_save_words(world, web),
        "Settings": "" if deleted_on_web(view.ctx, world) else missing_password(hosting, world),
        "name": world.title, "mods": follows or ""}
