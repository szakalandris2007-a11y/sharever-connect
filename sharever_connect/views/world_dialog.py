"""A pop-up window about one world shows that world's map in place of an icon (0.5.6), so which world it is about is
seen before it is read."""

from .state import map_name

SIZE = (96, 58)   # px


def world_picture(name):
    """The map's small picture, or None for no map (the window keeps its icon then). ``name``: as ARK or people say it."""
    if not name:
        return None
    from .home_continue import MapThumb
    thumb = MapThumb(*SIZE)
    thumb.set_map(map_name(str(name)))
    return thumb


def map_by_id(ctx, world_id):
    """The map of the world with this id on sharever.app's list, or ""."""
    from .common import WORLDS
    views = getattr(getattr(ctx, "window", None), "views", None)
    try:
        listed = views[WORLDS].web.worlds
    except (AttributeError, KeyError, IndexError, TypeError):
        return ""
    return next((str(entry.get("mapId") or "") for entry in listed or ()
                 if str(entry.get("worldId")).lower() == str(world_id or "").lower()), "")


def about_world(dialog, name="", ctx=None, world_id=None):
    """``dialog`` with the world's map at its top, by the map's name or the world's id."""
    return dialog.show_picture(world_picture(name or (map_by_id(ctx, world_id) if world_id else "")))
