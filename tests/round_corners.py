"""Corners Qt draws square: it leaves a rounding out altogether when the radius is more than half the widget's height or
width (25 Dec, the pencil on a world's picture and every status tag on Windows)."""
import re

from PySide6.QtWidgets import QWidget

RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
PART = re.compile(r"^(?P<type>[A-Za-z*]+)?(?:#(?P<name>\w+))?(?P<props>(?:\[[^\]]+\])*)(?P<state>(?::[\w!-]+)*)$")
PROP = re.compile(r'\[(\w+)="([^"]*)"\]')


def rules(sheet):
    """(type, object name, properties, radius) of each rule for a widget's own resting look, in order."""
    found = []
    for selectors, body in RULE.findall(re.sub(r"/\*.*?\*/", "", sheet, flags=re.S)):
        radius = re.search(r"border-radius:\s*(\d+)px", body)
        for selector in selectors.split(","):
            last = selector.split()[-1] if selector.split() else ""
            part = PART.match(last)
            if part and not part["state"] and radius:
                found.append((part["type"], part["name"], PROP.findall(part["props"] or ""), int(radius[1])))
    return found


def matches(widget, rule):
    kind, name, props, _radius = rule
    if name and widget.objectName() != name:
        return False
    if kind and kind != "*" and not any(base.__name__ == kind for base in type(widget).__mro__):
        return False
    return all(str(widget.property(key)).lower() == value.lower() for key, value in props)


def square(root, sheet):
    """What in ``root`` is meant to be round and is drawn square."""
    known, found = rules(sheet), []
    for widget in root.findChildren(QWidget):
        if not widget.isVisibleTo(root) or min(widget.width(), widget.height()) < 4:
            continue
        mine = [rule for rule in known if matches(widget, rule)]
        if not mine:
            continue
        radius = max(mine, key=lambda rule: (bool(rule[1]) * 100 + len(rule[2]) * 10 + bool(rule[0]), known.index(rule)))[3]
        if radius * 2 > min(widget.width(), widget.height()):
            words = getattr(widget, "text", None)
            found.append(f"{type(widget).__name__}#{widget.objectName()} {words() if callable(words) else ''!r} "
                         f"{widget.width()} x {widget.height()}, radius {radius}")
    return list(dict.fromkeys(found))
