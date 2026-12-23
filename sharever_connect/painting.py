"""A painter always ends, also when drawing raises (the two aborts of 23 December, build26).

Qt aborts the whole process when a picture is destroyed while a QPainter on it is still open. Python does just
that after an error in the middle of drawing: the traceback keeps the picture and its painter alive, and when it
goes (at the next error, or when Connect closes) the picture can go first. So one harmless error in a drawing
ended Connect later, somewhere else: at the second error, or during an otherwise clean quit.

``ends_painters`` goes on every function that opens a QPainter. ``end_painters`` is what it does, and what
crash_guard does for any error that got away: end the open painters while their pictures are still there.
"""

import functools

from PySide6.QtGui import QPainter


def end_painters(error):
    """End every painter still open in the functions ``error`` came through (and the errors behind it).
    Returns how many there were. Never raises."""
    ended, seen, errors = 0, set(), [error]
    while errors:
        error = errors.pop()
        if error is None or id(error) in seen:
            continue
        seen.add(id(error))
        errors += [error.__cause__, error.__context__]
        trace = error.__traceback__
        while trace is not None:
            for value in list(trace.tb_frame.f_locals.values()):
                try:
                    if isinstance(value, QPainter) and value.isActive():
                        value.end()
                        ended += 1
                except Exception:   # noqa: BLE001 - a painter Qt already took back
                    pass
            trace = trace.tb_next
    return ended


def ends_painters(draw):
    """Decorates a function that opens a QPainter: if it raises, its painters end before the error goes on."""
    @functools.wraps(draw)
    def drawn(*args, **kwargs):
        try:
            return draw(*args, **kwargs)
        except BaseException as error:
            end_painters(error)
            raise
    return drawn
