"""Buttons, boxes and choices that show their words exactly as written.

Qt reads "&" in a control's words as "the next letter is its shortcut": it leaves the "&" out, so "Looks & sound" was
"Looks _sound", and Alt and that letter pressed the button. Connect has no such shortcuts, and people put "&" in the
names of worlds, lists, PCs and mods. These classes stand in for Qt's own everywhere in the app (test_plain_buttons
keeps it so): what goes in through the constructor or setText is shown and given back by text() unchanged.

They keep Qt's class names, because the style sheet and pop.py go by them.
"""

from PySide6 import QtWidgets


def plain(words):
    """``words`` for the few places that still take Qt's way of writing (a QMenu's action)."""
    return words.replace("&", "&&")


def _plain(base):
    def __init__(self, *args, **kwargs):   # noqa: N807
        base.__init__(self, *(plain(item) if isinstance(item, str) else item for item in args), **kwargs)

    def setText(self, words):   # noqa: N802
        base.setText(self, plain(words))

    def text(self):
        return base.text(self).replace("&&", "&")

    # Made in one go: Qt takes the class's name the moment it is made.
    return type(base.__name__, (base,), {"__init__": __init__, "setText": setText, "text": text,
                                         "__qualname__": base.__name__, "__module__": __name__})


QPushButton = _plain(QtWidgets.QPushButton)
QToolButton = _plain(QtWidgets.QToolButton)
QRadioButton = _plain(QtWidgets.QRadioButton)
QCheckBox = _plain(QtWidgets.QCheckBox)
