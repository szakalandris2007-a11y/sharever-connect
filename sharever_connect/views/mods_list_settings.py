"""A mod's own settings from a list's page (build26).

The mods that mod_descriptor describes have a settings form in Connect, or a line that says why there is nothing
to set. On a list's page each of them gets "Mod settings" under its name:

* A world or settings profile keeps INI text, so the form (mod_form.ModFieldsDialog, the one New world and a
  world's Mods tab use) reads the mod's lines from the profile's two texts and writes them back there. The page
  then has unsaved changes, saved with Save changes like any other edit.
* A mod list holds only mods (sharever.app refuses settings on one), so the button makes a world profile with
  the same mods in the same order, "<list name> · with settings", and opens that at the mod's form. The mod list
  itself is never saved or changed by it.
* A list or profile someone else owns (opened from Following or Community) is never changed: the button makes
  your own copy, "<name> · with settings", with the same mods in the same order and the settings it has now (a
  world profile; a settings profile stays a settings profile), and opens that at the mod's form.
* A mod Connect has no form for yet opens a short sheet instead, with "Request easy settings". The request goes
  out as an ordinary report (reports/create has no category, so its text starts with REQUEST_MARK). Supported
  mods have "Request more settings" in their form."""

from types import SimpleNamespace

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ..ark_profiles import mod_infos
from ..components import Dialog, button, set_shown
from ..mod_lines import ModLines, edited_texts

MOD_SETTINGS = "Mod settings"
WITH_SETTINGS = "{name} · with settings"
SAVED_AS_PROFILE = "Saved as a world profile; your mod list stays as it is"
SAVED_OWN_COPY = "Saved as your own copy; the original stays as it is"
NOT_READY = "Easy settings for this mod aren’t ready yet"
NOT_READY_LINE = "Ask for them and they can be added. Until then its lines can be typed under View as INI."
REQUEST_EASY = "Request easy settings"
REQUEST_MORE = "Request more settings"
MORE_LINE = "Missing a setting of this mod? Ask for it."
REQUEST_MARK = "[Mod settings request]"
REQUEST_SENT = "Request sent"
REQUEST_KEPT = "Request saved on this PC"
NO_REPORTS = "Requests can’t be sent from this PC yet."
NOTE_MAX = 200
TILE, TILE_AT = 24, 10   # a choice's picture and how far in it stands
NOT_YOURS = "This profile is someone else’s. Save a copy to change its mod settings."
ADD_MOD_SETTINGS = "Add a mod’s settings"
NONE_SET = "No mod has settings in this profile yet."
WORLD_CANT_STORE = ("Sharever’s server can’t keep a world’s mod settings yet. Ask for it here and it can be "
                    "added; until then they are set in the game or in a profile.")
WORLD_NOT_OWNER = "Only the world’s owner can change its mod settings."


class Asker:
    """What the request sheet and a request need of a list's screen, for a place that isn't one: New world's mod
    rows and a world's Mods tab. ``kind`` says where it was asked from ("world")."""

    def __init__(self, widget, ctx, kind="world", toast=None):
        self.widget, self.kind = widget, kind
        say = toast or getattr(ctx, "toast", None) or (lambda *_words: None)
        self.view = SimpleNamespace(ctx=ctx, toast=lambda title, body="": say(title, body))

    def window(self):
        return self.widget.window()


def add_request_more(dialog, screen, info):
    """ "Request more settings" in a supported mod's form: one click, the mod and the place already filled in,
    and the form stays open. Only where requests can be sent."""
    if getattr(getattr(screen.view, "ctx", None), "reports", None) is None:
        return None
    dialog.request_more = button(REQUEST_MORE, None, "link", "Plus")
    dialog.request_more.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    dialog.request_more.setToolTip(MORE_LINE)

    def ask(_checked=False):
        if send_request(screen, info.name, info.workshop_id, True):
            dialog.request_more.setEnabled(False)
            dialog.request_more.setText("Requested")

    dialog.request_more.clicked.connect(ask)
    dialog.body.addWidget(dialog.request_more, 0, Qt.AlignmentFlag.AlignLeft)
    return dialog.request_more


def info_for(mod_id):
    """What Connect knows of a Workshop mod's settings (mod_descriptor.ModInfo), or None. One without ``fields``
    has no form: nothing to set, or only in the game (show_note)."""
    return next((info for info in mod_infos().values() if info.workshop_id == str(mod_id)), None)


def forms():
    """The mods with a settings form."""
    return [info for info in mod_infos().values() if info.fields]


def show_note(widget, info, mods, go):
    """A mod without a form: why, or the steps in the game. ``mods``: the Workshop numbers beside it; when the mod
    whose page holds its settings is one of them, one link opens that (``go(its ModInfo)``)."""
    from .mod_form import mod_note
    there = info_for(info.settings_in) if info.settings_in in {str(mod) for mod in mods} else None
    there = there if there is not None and there.fields else None
    return mod_note(widget.window(), info, there, None if there is None else lambda: go(there))


def lines_of(card):
    """The mod settings in a Settings card's two texts (ModLines)."""
    return ModLines.of_texts(*(card.texts[name].toPlainText() for name in ("ini", "gameIni"))) if card is not None \
        else ModLines()


def features_available(screen):
    features = getattr(getattr(getattr(screen.view, "ctx", None), "social", None), "features", None)
    return bool(getattr(features, "overrides", getattr(features, "available", False)))


def open_mod_settings(screen, entry):
    """A row's Mod settings. A mod without a form: the request sheet. A profile of yours: the form. A mod list:
    its world profile copy is made (or found) and opened at the form; the mod list isn't touched."""
    info = info_for(entry.id)
    if info is None:
        return request_settings(screen, entry)
    if not info.fields:
        from ..mods_api import ModEntry
        return show_note(screen, info, [mod.id for mod in screen.draft],
                         lambda there: open_mod_settings(screen, ModEntry(there.workshop_id, there.name)))
    if screen.kind == "mods" or not screen.mine:
        return make_world_profile(screen, info)   # a mod list, or someone else's: the edit lands in your copy
    return edit_section(screen, info)


def copy_name(name):
    return WITH_SETTINGS.format(name=str(name)[:80 - len(WITH_SETTINGS.format(name=""))])


def make_world_profile(screen, info=None):
    """The list's world profile, "<list name> · with settings": the same mods in the same order. One made earlier
    with the same mods is opened again; else it is made new (modlists/save without an id: never the mod list's).
    It opens at ``info``'s form with a line saying what happened."""
    from ..mods_api import Settings
    from .mods_parts import refusal_words
    view, model = screen.view, screen.model
    name = copy_name(screen.name)
    mods = tuple(screen.draft)
    # Someone else's profile: the copy starts from the settings it has now. Their settings profile stays a
    # settings profile (it has no mods to carry); everything else becomes a world profile.
    theirs = not screen.mine
    kind = "settings" if screen.kind == "settings" else "world"
    settings = None
    if screen.kind != "mods":
        settings = getattr(screen.full, "settings", None) if theirs else screen.settings_now()
    if settings is None:
        settings = Settings("", "", None)
    said = SAVED_OWN_COPY if theirs else SAVED_AS_PROFILE

    def opened(full):
        view.lists_changed(("mine",))
        view.open_list(full)
        new = getattr(view, "screen", None)
        if new is None or new is screen:
            return
        view.toast(said, full.name)
        when_loaded(new, lambda: (new.note.set("Info", said),
                                  info is not None and edit_section(new, info)))

    def failed(error):
        screen.note.set("Alert", refusal_words(error) or model.words(error), "warning")

    def make():
        return model.create_list(name, mods, opened, failed, kind=kind, settings=settings)

    page = model.lists.get("mine") if isinstance(getattr(model, "lists", None), dict) else None
    earlier = next((item for item in (getattr(page, "lists", None) or ())
                    if item.kind == kind and item.name == name and item.mine), None)
    if earlier is None:
        return make()

    def got(full):
        if tuple(entry.id for entry in full.mods) == tuple(entry.id for entry in mods):
            opened(full)
        else:
            make()   # the mod list moved on since: a new copy, the earlier one stays as it is

    return model.get(earlier.id, got, lambda _error: make())


def when_loaded(screen, then, tries=600):
    """``then()`` once ``screen`` (a ListScreen) has read its list; given up after a while or when it closed."""
    import shiboken6
    from PySide6.QtCore import QTimer
    if not shiboken6.isValid(screen):
        return
    if screen.full is not None:
        then()
    elif tries > 0:
        QTimer.singleShot(50, screen, lambda: when_loaded(screen, then, tries - 1))


# Asking for a mod's settings form ---------------------------------------------------------------------------
def request_text(name, mod_id, kind, more, note=""):
    """What a request says: the mod, its Workshop ID, the kind of list it was asked from and an optional note.
    Nothing about who asks: sharever.app knows the account a report comes from, Connect never reads it."""
    from .mods_parts import kind_words
    lines = [REQUEST_MARK, f"Wanted: {'more settings' if more else 'easy settings'} for a mod",
             f"Mod: {str(name)[:120]}", f"Workshop ID: {mod_id}", f"Asked from: {kind_words(kind)}"]
    note = " ".join(str(note or "").split())[:NOTE_MAX]
    if note:
        lines.append(f"Note: {note}")
    return "\n".join(lines)


def send_request(screen, name, mod_id, more, note=""):
    """Send the request as a report, off the UI thread; a toast says how it went. False when it can't start."""
    from ..background import read_later
    from ..reports import Draft
    view = screen.view
    reports = getattr(getattr(view, "ctx", None), "reports", None)
    if reports is None:
        view.toast("The request wasn’t sent", NO_REPORTS)
        return False
    draft = Draft(text=request_text(name, mod_id, screen.kind, more, note),
                  expected="A settings form for this mod in Connect.")

    def done(answer):
        entry, error = answer
        if entry is None:
            view.toast("The request wasn’t sent", error or "Try again later.")
        elif error or getattr(entry, "status", "") != "sent":
            view.toast(REQUEST_KEPT, error or "It is in My reports.")
        else:
            view.toast(REQUEST_SENT, f"{name}: thanks. It is in My reports.")

    read_later(getattr(screen, "widget", screen), f"mod settings request {mod_id}", lambda: reports.send(draft),
               done)
    return True


def note_field():
    from PySide6.QtWidgets import QLineEdit
    field = QLineEdit()
    field.setMaxLength(NOTE_MAX)
    field.setPlaceholderText("Add a note (optional)")
    field.setAccessibleName("A note for the request (optional)")
    return field


def request_settings(screen, entry, line=NOT_READY_LINE):
    """A mod without a form: say so, and one button asks for one (the mod and the list's kind already filled in).
    ``line``: other words under the title (a world whose mod settings can't be kept yet)."""
    from ..components import label
    from .mods_parts import mod_name
    name = mod_name(entry)
    can = getattr(getattr(screen.view, "ctx", None), "reports", None) is not None
    dialog = Dialog(screen.window(), NOT_READY, line, confirm=REQUEST_EASY, cancel="Close",
                    header_icon="Settings")
    what = label(f"{name} · Workshop ID {entry.id}", "small", wrap=True)
    what.setTextFormat(Qt.TextFormat.PlainText)
    dialog.body.addWidget(what)
    dialog.note = note_field()
    dialog.body.addWidget(dialog.note)
    if not can:
        dialog.body.addWidget(label(NO_REPORTS, "warning-small", wrap=True))
        dialog.note.hide()
        dialog.confirm_button.setEnabled(False)
    dialog.confirm_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if dialog.exec() != Dialog.DialogCode.Accepted or not can:
        return False
    return send_request(screen, name, entry.id, False, dialog.note.text())


def edit_section(screen, info):
    """The mod's form over the profile's two INI texts: read from its lines, written back to them. Nothing is
    sent: the page shows Save changes."""
    card = screen.settings_card
    if card is None:
        return False
    if not screen.mine:
        return make_world_profile(screen, info)   # never theirs: your own "<name> · with settings"
    from .mod_form import ModFieldsDialog
    dialog = ModFieldsDialog(screen.window(), info, lines_of(card), features_available(screen),
                             mods=[mod.id for mod in getattr(screen, "draft", None) or ()])
    add_request_more(dialog, screen, info)   # one click: the mod and the list's kind filled in, the form stays
    if dialog.exec() != Dialog.DialogCode.Accepted:
        return False
    changes = dialog.changes()
    if not changes:
        return False
    # Only what the form changed: every other line (a repeated key, one the form doesn't know) stays as it is.
    fields = [card.texts[name] for name in ("ini", "gameIni")]
    for field, text in zip(fields, edited_texts([field.toPlainText() for field in fields], changes)):
        if text != field.toPlainText():
            field.setPlainText(text)   # Save changes shows
    return True


def mod_button(info, words, pick):
    """A mod to choose: its Workshop picture (the lists' tile, there from the start as the puzzle) and its name."""
    from .mods_parts import ModTile
    control = button(words, lambda checked=False: pick(info), "secondary")
    control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    control.setStyleSheet(f"QPushButton {{ text-align: left; padding-left: {TILE_AT + TILE + 10}px; }}")
    control.tile = ModTile(info.workshop_id, TILE)
    control.tile.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)   # a click on it is the button's
    line = QHBoxLayout(control)
    line.setContentsMargins(TILE_AT, 0, 0, 0)
    line.addWidget(control.tile, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return control


def fill_choices(dialog, screen, controls):
    """The choices' pictures, from the lists' own cache and in one lookup at most."""
    from .. import mod_pictures
    from .mods_parts import fill_pictures, learn_pictures
    view = getattr(screen, "view", None)
    pictures = getattr(view, "pictures", None) or mod_pictures.shared()
    learn_pictures(pictures, getattr(getattr(getattr(view, "model", None), "ctx", None), "client_mods", None),
                   [control.tile.mod_id for control in controls])
    fill_pictures(dialog, pictures, [control.tile for control in controls])


class ModSettingsSection(QFrame):
    """A settings profile has no mod rows, so its mod settings get a card of their own: every mod that has values
    in the profile, each with how many and Edit, and "Add a mod's settings" for the others Connect has a form
    for. Edit and Add open the same form as a mod row's Mod settings (someone else's profile: your own copy)."""

    def __init__(self, screen):
        super().__init__()
        from ..components import label
        self.screen = screen
        self.setObjectName("card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 14, 20, 14)
        column.setSpacing(8)
        column.addWidget(label(MOD_SETTINGS, "row-title"))
        self.empty = label(NONE_SET, "small", wrap=True)
        column.addWidget(self.empty)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(4)
        column.addLayout(self.rows)
        self.add = button(ADD_MOD_SETTINGS, self.add_mod, "secondary", "Plus")
        self.add.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        column.addWidget(self.add, 0, Qt.AlignmentFlag.AlignLeft)
        self.edit_buttons = {}        # workshop id -> its Edit
        self.shown = None
        self.hide()


    def refresh(self):
        screen = self.screen
        usable = screen.kind == "settings" and screen.settings_card is not None
        set_shown(self, usable)
        if not usable:
            return
        lines = lines_of(screen.settings_card)
        found = tuple((info, count) for info, count in ((info, lines.count(info)) for info in forms()) if count)
        now = tuple((info.workshop_id, count) for info, count in found)
        if now == self.shown:
            return
        self.shown = now
        from ..components import label
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        self.edit_buttons = {}
        for info, count in found:
            holder = QWidget()
            row = QHBoxLayout(holder)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            row.addWidget(label(info.name, "body", wrap=True), 1, Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(label(f"{count} set", "small"), 0, Qt.AlignmentFlag.AlignVCenter)
            control = button("Edit", lambda checked=False, i=info: self.edit(i), "secondary", "edit")
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            control.setAccessibleName(f"Edit the settings of {info.name}")
            row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
            self.edit_buttons[info.workshop_id] = control
            self.rows.addWidget(holder)
        set_shown(self.empty, not found)
        set_shown(self.add, len(found) < len(forms()))

    def edit(self, info):
        changed = edit_section(self.screen, info)
        import shiboken6
        if shiboken6.isValid(self):
            self.refresh()
        return changed

    def add_mod(self):
        """Pick one of the mods Connect has a form for that has no values here yet, then its form."""
        lines = lines_of(self.screen.settings_card)
        dialog = Dialog(self.screen.window(), ADD_MOD_SETTINGS, confirm="Close", cancel=None, header_icon="Puzzle",
                        close_x=True)
        picked, controls = [], []
        for info in forms():
            if lines.count(info):
                continue
            controls.append(mod_button(info, info.name, lambda i: (picked.append(i), dialog.accept())))
            dialog.body.addWidget(controls[-1])
        dialog.choices = picked
        fill_choices(dialog, self.screen, controls)
        dialog.exec()
        return self.edit(picked[0]) if picked else False


__all__ = ["Asker", "ModSettingsSection", "add_request_more", "edit_section", "info_for", "make_world_profile", "open_mod_settings", "request_settings", "show_note",
           "request_text", "send_request"]
