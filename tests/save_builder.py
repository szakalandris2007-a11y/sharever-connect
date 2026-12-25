"""Builds small ARK saves (format 9) for tests: only what creature_count reads, in the real order."""

import struct


def _text(value, wide=False):
    if wide:
        return struct.pack("<i", -(len(value) + 1)) + (value + "\0").encode("utf-16-le")
    return struct.pack("<i", len(value) + 1) + value.encode("latin-1") + b"\0"


class Save:
    def __init__(self, version=9):
        self.version, self.names, self.objects, self.properties = version, [], [], b""

    def name(self, text):
        base, _, number = text.rpartition("#")       # "Dodo#3" is the name Dodo with number 3
        base, number = (base, int(number) + 1) if base else (text, 0)
        if base not in self.names:
            self.names.append(base)
        return struct.pack("<ii", self.names.index(base) + 1, number)

    def add(self, kind, own, *owners, place=True, props=(), item=False):
        start = len(self.properties)
        for name, value in props:
            head = ("BoolProperty" if isinstance(value, bool) else "ObjectProperty" if isinstance(value, tuple)
                    else "IntProperty")                       # (3,) names the save's object number 3
            self.properties += self.name(name) + self.name(head)
            self.properties += (struct.pack("<iiB", 0, 0, value) if isinstance(value, bool)
                                else struct.pack("<iiii", 8, 0, 0, *value) if isinstance(value, tuple)
                                else struct.pack("<iii", 4, 0, value))
        self.properties += self.name("None") + b"\0" * 4
        chain = [self.name(item) for item in (own, *owners)]
        self.objects.append(bytes(16) + self.name(kind) + struct.pack("<ii", item, len(chain)) + b"".join(chain)
                            + struct.pack("<ii", 0, 0)
                            + (struct.pack("<i6f", 1, 1, 2, 3, 0, 0, 0) if place else struct.pack("<i", 0))
                            + struct.pack("<ii", start, 0))

    def creature(self, kind, own, *, team=None, baby=None, props=()):
        given = list(props)
        if team is not None:
            given.append(("TargetingTeam", team))
        if baby is not None:
            given.append(("bIsBaby", baby))
        self.add(kind, own, props=given)
        self.add("DinoCharacterStatusComponent_BP_C", "Status", own, place=False)

    def holds(self, own, *items):
        """``own``'s inventory with these items in it."""
        self.add("PrimalInventoryComponent", "Inventory", own, place=False)
        inside = len(self.objects) - 1
        for number, kind in enumerate(items):
            self.add(kind, f"{kind}#{inside * 1000 + number}", place=False, item=True,
                     props=[("OwnerInventory", (inside,))])

    def bytes(self, game_time=1234.5):
        body = struct.pack("<i", 1) + _text("Ragnarok")
        body += struct.pack("<i", 1) + _text("Some/Blob") + struct.pack("<iii", 1, 1, 2) + bytes(8)
        body += struct.pack("<i", 1) + struct.pack("<ii", 5, 1) + _text("Rock")
        body += struct.pack("<i", len(self.objects)) + b"".join(self.objects)
        objects_end = 26 + len(body)
        body += bytes(48)                                     # the sleeping parts of the map: none
        names_at = 26 + len(body)
        table = struct.pack("<i", len(self.names)) + b"".join(
            _text(name, wide=not name.isascii()) for name in self.names)
        head = struct.pack("<hiiiifi", self.version, objects_end, 0, names_at, names_at + len(table), game_time, 7)
        return head + body + table + self.properties
