"""Connect's few keyboard shortcuts in one place (build27, the owner: F11 "and a few like that").

Alt+Left and Alt+Right one page back and forward, F11 full screen and back, F5 the top bar's Refresh, Ctrl+K the one
search over everything. Ctrl+F is the same key by its other name (the owner, 25 Dec: a second search that only looked
through some pages told nobody which one they were in). F8 opens Report a problem with a picture (quick_report), also
from a dialog. They only look: none starts, stops, saves, sends or deletes anything. Qt gives the others to the main
window alone, so a dialog that is open keeps every other key.

Esc is one step back, on every page (the owner, 25 Dec). What is open closes itself first (a viewer, menu, dialog,
sheet, tour or guide). When nothing took it, it comes here and does the first of these that there is: empty a search,
leave a field with words in it (they stay), a step back inside the page, leave full screen, and else what the mouse's
back button does, so changes that aren't saved are asked about. Home is where it ends.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QAbstractSpinBox, QApplication, QLineEdit, QPlainTextEdit, QTextEdit

from .quick_report import QuickReport
from .views.common import HOME

# What the player reads (Help): the key, and what it does.
LIST = (("F11", "Full screen, and back"),
        ("F5", "Refresh"),
        ("Ctrl+K", "Search (Ctrl+F does the same)"),
        ("F8", "Report a problem, with a picture of Connect"),
        ("Alt+Left", "Back"),
        ("Alt+Right", "Forward"),
        ("Esc", "Close what’s open, leave full screen or go back"))

SEARCH_NAMES = ("Search ", "Find ")   # how every search field's accessible name starts


def is_search(widget):
    return isinstance(widget, QLineEdit) and not widget.isReadOnly() and \
        widget.accessibleName().startswith(SEARCH_NAMES)


def is_typed_in(widget):
    """A field somebody typed something into: Esc leaves it first, the words stay."""
    if isinstance(widget, QLineEdit):
        return not widget.isReadOnly() and bool(widget.text())
    if isinstance(widget, (QPlainTextEdit, QTextEdit)):
        return not widget.isReadOnly() and not widget.document().isEmpty()
    return isinstance(widget, QAbstractSpinBox) and not widget.isReadOnly()


class Shortcuts:
    def __init__(self, window):
        self.window = window
        for key, run in (("F11", window.full_screen.toggle), ("F5", self.refresh), ("Ctrl+F", self.search),
                         ("Alt+Left", self.back), ("Alt+Right", self.forward)):
            shortcut = QShortcut(QKeySequence(key), window)
            shortcut.setAutoRepeat(False)   # held down it is one press
            shortcut.activated.connect(run)
            window.shortcuts.append(shortcut)
        self.quick_report = QuickReport(window)

    # What is open over the pages ------------------------------------------------------------------------
    def layer(self):
        """The tour, the setup guide or the update card, while it lies over the window."""
        window = self.window
        for name in ("tour", "guide", "update_card"):
            layer = getattr(window, name, None)
            if layer is not None and layer.isVisible():
                return layer
        return None

    def busy(self):
        return self.layer() is not None or QApplication.activeModalWidget() is not None

    def back(self):
        if not self.busy():
            self.window.go_back_page()

    def forward(self):
        if not self.busy():
            self.window.go_forward_page()

    # F5 and the search ----------------------------------------------------------------------------------
    def refresh(self):
        """A press of the top bar's Refresh, with all its own limits; nothing where it can't be pressed."""
        control = self.window.refresh_button
        if control.isVisible() and control.isEnabled() and not self.busy():
            control.click()

    def search(self):
        """Ctrl+K and Ctrl+F: the same search, on every page. Not on the sign-in screens, which have none."""
        if self.busy() or not self.window.search_field.isVisible():
            return
        from .views.mod_sheet import ModSheet
        page = self.window.stack.currentWidget()
        for sheet in page.findChildren(ModSheet, options=Qt.FindChildOption.FindDirectChildrenOnly) if page else ():
            if sheet.isVisible() and not sheet.closing:
                sheet.close_sheet()   # a mod's details: it would take the search's Esc for itself
        self.window.open_search()

    # Esc ------------------------------------------------------------------------------------------------
    def escape(self, event):
        """Esc that nothing on the page took: one step. True when there was one."""
        if event.isAutoRepeat():
            return False   # held down it is one step
        layer = self.layer()
        if layer is not None:   # open, but the last click was beside it: it closes first
            event.accept()
            layer.keyPressEvent(event)
            return event.isAccepted()
        if QApplication.activeModalWidget() is not None:
            return False   # a dialog's own key
        panel = self.window.search_panel
        if panel.isVisible():   # the last click was beside its field
            panel.close_panel()
            return True
        field = QApplication.focusWidget()
        if is_search(field) and field.text():
            field.clear()
            field.clearFocus()
            return True
        if is_typed_in(field):
            field.clearFocus()
            return True
        if self.window.step_back_inside() or self.window.full_screen.leave():
            return True
        return self.window.stack.currentIndex() != HOME and self.window.go_back_page()   # Home is where it ends
