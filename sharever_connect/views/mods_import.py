"""Import on the Mods page (build26): a ZIP, a folder, INI files, pasted settings (build27) or a Steam Collection,
shown before anything is saved.

the owner had a settings pack (GameUserSettings.ini, Game.ini and a ModID file in a ZIP) and found no place for it
on Mods. Import in the page's head takes it as it is: the ZIP, the folder it was unpacked to, or the INI files
themselves. Everything is read by ark_profiles (one engine for every source), off the UI thread. The preview
then shows what was found: the mods in load order, the mods' own settings, the resource rows and the general
settings. From there it becomes a mod list, a world profile, or a new world with all of it applied. Nothing is
saved before one of the three is pressed."""

from dataclasses import replace

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLineEdit, QPlainTextEdit, QScrollArea, QVBoxLayout,
                               QWidget)

from .. import ark_profiles as profiles
from ..background import read_later
from ..components import MEDIUM, Dialog, OneLine, button, label, set_shown
from .mods_parts import ChoiceRow, NoteLine, plural

TITLE = "Import"
DETAIL = "Settings and mods from another server. You see what was found before anything is saved."
SOURCES = (("zip", "A ZIP file", "A server’s settings packed into one file."),
           ("folder", "A folder", "Its GameUserSettings.ini, Game.ini and ModID file are found inside."),
           ("files", "INI files", "GameUserSettings.ini, Game.ini, or both."),
           ("paste", "Pasted settings", "INI lines, an ActiveMods line, or Workshop IDs and links."),
           ("collection", "A Steam Collection", "Paste the collection’s link or ID. It must be public."))
CHOOSE = {"zip": "Choose a ZIP", "folder": "Choose a folder", "files": "Choose files"}
COLLECTION_HINT = "https://steamcommunity.com/sharedfiles/filedetails/?id=…"
PREVIEW_TITLE = "What was found"
PREVIEW_LINE = "Nothing is saved until you choose what to make of it."
SAVE_SETTINGS = "Save as settings profile"
SAVE_LIST, SAVE_PROFILE, MAKE_WORLD = "Save as mod list", "Save as world profile", "Create a world with this"
NO_MODS = "No mods in this import."
MODS_HEIGHT = 216        # the mods' rows before they scroll
NAMES_AT_ONCE = 50       # mods/lookup takes 50 ids a call


def choose_zip(parent):
    path, _filter = QFileDialog.getOpenFileName(parent, CHOOSE["zip"], "", "ZIP files (*.zip);;All files (*)")
    return [path] if path else []


def choose_folder(parent):
    path = QFileDialog.getExistingDirectory(parent, CHOOSE["folder"], "")
    return [path] if path else []


def choose_files(parent):
    paths, _filter = QFileDialog.getOpenFileNames(parent, CHOOSE["files"], "",
                                                  "Settings (*.zip *.ini *.txt *.sharever.world);;All files (*)")
    return list(paths)


def read_source(choice, paths=(), text="", provider=None):
    """Blocking (a worker thread): the Profile of what Import was given, or raises ValueError with words for the
    player. A collection is read by the Mods page's own collection import (mods_dialogs.read_import)."""
    if choice == "collection":
        from .mods_dialogs import read_import
        _name, _kind, entries, _settings = read_import("collection", text, provider=provider)
        return profiles.Profile(kind="mods", source="Steam Collection",
                                mods=tuple((entry.id, entry.label, entry.enabled) for entry in entries))
    try:
        if choice == "paste":
            return replace(profiles.read("", text), source="")
        return profiles.read_paths(paths)
    except profiles.ImportProblem as error:
        raise ValueError(str(error)) from None


class ImportSource(Dialog):
    """Import: what to read. ``profile`` holds what was read once it closes with Read."""

    def __init__(self, parent, provider=None, pickers=None, start=None):
        """``start``: the source already chosen in the page's Import menu; only that one shows.
        ``pickers``: {"zip" | "folder" | "files": (parent) -> [paths]}; Windows' own pickers by default."""
        super().__init__(parent, TITLE, confirm="Read", header_icon="Download", why=DETAIL)
        self.provider = provider
        self.pickers = {"zip": choose_zip, "folder": choose_folder, "files": choose_files, **(pickers or {})}
        self.paths = {}          # choice -> [paths] picked for it
        self.profile = None
        self.busy = False
        self.choice = "zip"
        self.rows = {}
        for key, title, detail in SOURCES:
            row = ChoiceRow(title, detail)
            row.picked.connect(lambda key=key: self.pick(key))
            self.rows[key] = row
            self.body.addWidget(row)
        self.files = QWidget()
        files = QHBoxLayout(self.files)
        files.setContentsMargins(0, 0, 0, 0)
        files.setSpacing(10)
        self.choose = button(CHOOSE["zip"], self.choose_paths, "secondary", "Folder")
        self.choose.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        files.addWidget(self.choose)
        self.chosen = OneLine("", "small")
        files.addWidget(self.chosen, 1)
        self.body.addWidget(self.files)
        self.link = QLineEdit()
        self.link.setMaxLength(400)
        self.link.setPlaceholderText(COLLECTION_HINT)
        self.link.setAccessibleName("A Steam Collection’s link or ID")
        self.link.textChanged.connect(lambda _text: (self.status.set("Alert", ""), self.check()))
        self.link.returnPressed.connect(self.accept)
        self.body.addWidget(self.link)
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("ActiveMods=839162288,1681125667\nXPMultiplier=2.0")
        self.text.setFixedHeight(120)
        self.text.setAccessibleName("Settings to paste")
        self.text.textChanged.connect(lambda: (self.status.set("Alert", ""), self.check()))
        self.body.addWidget(self.text)
        self.status = NoteLine("Alert", "")
        self.body.addWidget(self.status)
        self.pick(start if start in self.rows else "zip")
        if start in self.rows:
            for row in self.rows.values():
                row.hide()

    def pick(self, key):
        self.choice = key
        for name, row in self.rows.items():
            row.setChecked(name == key)
        files = key in CHOOSE
        set_shown(self.files, files)
        set_shown(self.link, key == "collection")
        set_shown(self.text, key == "paste")
        if key == "paste" and not self.text.toPlainText():
            from .profiles_view import clipboard_settings
            self.text.setPlainText(clipboard_settings())
        if files:
            self.choose.setText(CHOOSE[key])
            self.show_chosen()
        self.status.set("Alert", "")
        self.check()
        if self.isVisible():
            self.fit()

    def show_chosen(self):
        from pathlib import PurePath
        names = [PurePath(path).name or str(path) for path in self.paths.get(self.choice, ())]
        self.chosen.setText(", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else ""))

    def choose_paths(self):
        picked = [str(path) for path in self.pickers[self.choice](self) or () if path]
        if picked:
            self.paths[self.choice] = picked
            self.show_chosen()
            self.status.set("Alert", "")
            self.check()

    def typed(self):
        return self.text.toPlainText() if self.choice == "paste" else self.link.text()

    def check(self):
        ready = bool(self.paths.get(self.choice) if self.choice in CHOOSE else self.typed().strip())
        self.confirm_button.setEnabled(ready and not self.busy)

    def accept(self):
        if self.busy or not self.confirm_button.isEnabled():
            return
        self.busy = True
        self.check()
        self.status.set("Info", "Reading…", "secondary")
        choice, paths, text, provider = self.choice, list(self.paths.get(self.choice, ())), self.typed(), \
            self.provider

        def work():
            try:
                return read_source(choice, paths, text, provider), None
            except ValueError as error:
                return None, str(error)

        read_later(self, "mods import source", work, self.read)

    def read(self, answer):
        found, problem = answer
        self.busy = False
        if problem:
            self.status.set("Alert", problem, "warning")
            self.check()
            if self.isVisible():
                self.fit()
            return
        self.profile = found
        Dialog.accept(self)


def count_lines(profile):
    """[(glyph, words)]: what an import holds besides its mods, one line each, only what is there."""
    lines, counts = [], {}
    for name, pairs in profile.sections:
        for key, _text in pairs:   # two mods can share a section: each line with its own mod
            infos = profiles.line_infos(profiles.GUS, name, key)
            whose = infos[0].name if infos else name
            counts[whose] = counts.get(whose, 0) + 1
    lines += [("Puzzle", f"{whose}: {plural(count, 'mod setting')}") for whose, count in counts.items()]
    if profile.resources:
        lines.append(("leaf", f"Resources: {plural(len(profile.resources), 'harvest row')}"))
    if profile.settings:
        lines.append(("Settings", f"General settings: {len(profile.settings)}"))
    if profile.other:
        lines.append(("file", f"Other INI lines: {len(profile.other)}"))
    if profile.map_id:
        from ..ark_worlds import MAPS
        lines.append(("Globe", f"Map: {MAPS.get(profile.map_id, (profile.map_id,))[0]}"))
    return lines


class ImportPreview(Dialog):
    """What an import holds, before it is saved: the mods in load order (by name once the lookup answers, by
    Workshop number until then), each mod's own settings, the resource rows and the general settings. Then one of
    three: a mod list, a world profile, or a new world with it all applied."""

    WIDTH = MEDIUM
    MAX_WIDTH = MEDIUM

    def __init__(self, parent, profile, model, toast, opened=None, new_world=None, lookup=None):
        """``opened(list)``: a saved list is shown; ``new_world(profile)``: New world opens with the import in;
        ``lookup(ids) -> {id: title}``: the Workshop search's by default (blocking, asked off the UI thread)."""
        super().__init__(parent, PREVIEW_TITLE, confirm=MAKE_WORLD, header_icon="Download", why=PREVIEW_LINE)
        self.profile, self.model, self.toast = profile, model, toast
        self.opened, self.new_world, self.lookup = opened, new_world, lookup
        self.busy = False
        self.made = None         # "mods", "world" (a list was saved) or "new world"
        self.body.addWidget(label("NAME", "eyebrow"))
        self.name = QLineEdit()
        self.name.setMaxLength(profiles.NAME_LIMIT)
        self.name.setAccessibleName("The import’s name")
        self.name.setPlaceholderText("For example Ragnarok weekend")
        self.name.setText(self.start_name())
        self.body.addWidget(self.name)
        self.mods_title = label(f"{plural(len(profile.mods), 'mod').upper()}, IN LOAD ORDER" if profile.mods
                                else "MODS", "eyebrow")
        self.body.addWidget(self.mods_title)
        self.titles = {}         # mod id -> its label
        if profile.mods:
            holder = QWidget()
            holder.setObjectName("clearScroll")
            holder.setStyleSheet("QWidget#clearScroll { background: transparent; }")
            rows = QVBoxLayout(holder)
            rows.setContentsMargins(0, 0, 8, 0)
            rows.setSpacing(2)
            from .mod_picker import title_for
            for index, (mod_id, title, on) in enumerate(profile.mods):
                line = QHBoxLayout()
                line.setSpacing(8)
                number = label(f"{index + 1}.", "small")
                number.setFixedWidth(28)
                line.addWidget(number)
                name = label(title_for(mod_id, title), "body", wrap=True)   # a Workshop name: plain text
                self.titles[mod_id] = name
                line.addWidget(name, 1)
                line.addWidget(label(mod_id if on else f"{mod_id} · off", "small"))
                rows.addLayout(line)
            rows.addStretch()
            self.scroll = QScrollArea()
            self.scroll.setWidgetResizable(True)
            self.scroll.setFrameShape(QFrame.Shape.NoFrame)
            self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.scroll.viewport().setStyleSheet("QWidget#qt_scrollarea_viewport { background: transparent; }")
            self.scroll.setWidget(holder)
            self.scroll.setFixedHeight(min(MODS_HEIGHT, holder.sizeHint().height()))
            self.body.addWidget(self.scroll)
        else:
            self.body.addWidget(label(NO_MODS, "small"))
        self.lines = count_lines(profile)
        if self.lines:
            self.body.addWidget(label("SETTINGS", "eyebrow"))
            for glyph, words in self.lines:
                self.body.addWidget(NoteLine(glyph, words))
        left = sorted({what for what, _why in profile.left_out})
        if left:
            more = len(left) - 6
            self.body.addWidget(label("Left out, the host PC keeps these: " + ", ".join(left[:6]) +
                                      (f" and {more} more" if more > 0 else "") + ".", "small", wrap=True))
        saves = QHBoxLayout()
        saves.setSpacing(8)
        self.save_list = button(SAVE_LIST, lambda: self.save("mods"), "secondary", "Puzzle")
        # a settings file stays one: as a world profile it would stand for a world without mods
        kind = "settings" if profile.kind == "settings" else "world"
        self.save_profile = button(SAVE_SETTINGS if kind == "settings" else SAVE_PROFILE, lambda: self.save(kind),
                                   "secondary", "Settings" if kind == "settings" else "Worlds")
        for control in (self.save_list, self.save_profile):
            control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            saves.addWidget(control)
        saves.addStretch()
        self.body.addLayout(saves)
        self.status = NoteLine("Alert", "")
        self.body.addWidget(self.status)
        self.confirm_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.show_state()
        self.ask_names()

    def start_name(self):
        from pathlib import PurePath
        source = self.profile.source or ""
        if self.profile.name:
            return self.profile.name
        if "+" in source or not source:
            return ""
        return PurePath(source).name.split(".")[0][:profiles.NAME_LIMIT]

    def live(self):
        return bool(getattr(self.model, "live", False)) and getattr(self.model, "api", None) is not None

    def show_state(self):
        live = self.live()
        self.save_list.setEnabled(live and bool(self.profile.mods) and not self.busy)
        self.save_profile.setEnabled(live and not self.busy)
        self.confirm_button.setEnabled(callable(self.new_world) and not self.busy)
        set_shown(self.confirm_button, callable(self.new_world))
        if not live and not self.status.text.text():
            from .mods_kinds import NOT_LIVE
            self.status.set("Info", NOT_LIVE, "secondary")

    # Names -------------------------------------------------------------------------------------------------
    def ask_names(self):
        ids = [mod_id for mod_id, title, _on in self.profile.mods if not title]
        if not ids:
            return
        lookup = self.lookup

        def work():
            from .. import workshop_search as ws
            ask = lookup or ws.provider().lookup
            found = {}
            for start in range(0, len(ids), NAMES_AT_ONCE):
                try:
                    found.update(ask(ids[start:start + NAMES_AT_ONCE]) or {})
                except Exception:   # noqa: BLE001 - no names: the rows keep the Workshop numbers
                    break
            return found

        read_later(self, "mods import names", work, self.named)

    def named(self, titles):
        titles = {str(key): str(value) for key, value in (titles or {}).items() if value}
        if not titles:
            return
        from ..workshop_search import remember_titles
        remember_titles(titles)
        self.profile = replace(self.profile, mods=tuple(
            (mod_id, title or titles.get(mod_id, ""), on) for mod_id, title, on in self.profile.mods))
        for mod_id, title in titles.items():
            row = self.titles.get(mod_id)
            if row is not None:
                row.setText(title)

    # The three actions -------------------------------------------------------------------------------------
    def named_profile(self, kind=None):
        name = " ".join(self.name.text().split())[:profiles.NAME_LIMIT]
        return replace(self.profile, name=name, kind=kind or self.profile.kind)

    def parts(self, kind):
        """(name, mods as ModEntry, Settings or None) of the list this import becomes as ``kind``."""
        from .mods_kinds import share_parts
        profile = self.named_profile(kind)
        _kind, entries, settings = share_parts(profile)
        return profile.name or ("Imported mods" if kind == "mods" else "Imported world"), entries, settings

    def save(self, kind):
        if self.busy or not self.live():
            return
        from .mods_kinds import share_problem
        problem = share_problem(self.named_profile(kind))
        if problem:
            return self.refused(problem)
        name, entries, settings = self.parts(kind)
        self.busy = True
        self.status.set("Info", "Saving…", "secondary")
        self.show_state()

        def made(full):
            self.busy = False
            self.made = kind
            what = {"mods": "Mod list saved", "settings": "Settings profile saved"}.get(kind, "World profile saved")
            self.toast(what, f"{full.name}: private until you share it.")
            Dialog.accept(self)
            if self.opened is not None:
                self.opened(full)

        def failed(error):
            from .mods_page import error_text
            from .mods_parts import refusal_words
            self.refused(refusal_words(error) or error_text(error))

        self.model.create_list(name, entries, made, failed, kind=kind, settings=settings)

    def refused(self, words):
        self.busy = False
        self.status.set("Alert", words, "warning")
        self.show_state()
        if self.isVisible():
            self.fit()

    def accept(self):
        """Create a world with this: New world opens with the whole import applied."""
        if self.busy or not callable(self.new_world):
            return
        self.made = "new world"
        Dialog.accept(self)
        self.new_world(self.named_profile())


def open_import(view, provider=None, pickers=None, start=None):
    """The Mods page's Import: what to read, then the preview. ``view`` is the ModsView. ``start``: a source chosen in
    the page's menu; a file or a folder is then picked at once and read, with no step between."""
    source = ImportSource(view.window(), provider=provider, pickers=pickers, start=start)
    if start in CHOOSE:
        source.choose_paths()
        if not source.paths.get(start):
            source.deleteLater()
            return None
        QTimer.singleShot(0, source, source.accept)
    if source.exec() != Dialog.DialogCode.Accepted or source.profile is None:
        return None
    preview = ImportPreview(view.window(), source.profile, view.model, view.toast,
                            opened=lambda full: (view.model.reload(("mine",)), view.open_list(full)),
                            new_world=view.new_world_from)
    preview.exec()
    return preview


__all__ = ["ImportPreview", "ImportSource", "count_lines", "open_import", "read_source"]
