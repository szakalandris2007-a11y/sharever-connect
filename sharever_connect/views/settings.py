"""Settings: what this PC does. Your profile, PCs, worlds and crews live on sharever.app."""

import shutil
import sys
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..theme import Select, SmoothScroll
from ..background import read_later
from ..crash_guard import guarded
from ..components import (Avatar, BrokenPart, COLORS, FoldCard, SettingRow, Toggle, button, dialog,
                          plain_tip, set_shown)
from .. import map_art
from ..ark_worlds import CHECK_TITLE
from ..device_protocol import AGENT_VERSION
from ..pages import header, page
from .common import HOST_TITLE, LinkCard
from . import shutdown
from .support import SOURCE_URL, SUPPORT_LINKS
from .mods import ModsSection
from .my_game import MyGame
from .parts import GAP, Dial, say, tile
from ..layouts import layout_at
from .setting_rows import OpenCard, PageCard, Row
from .settings_tiles import ActionTile, Beside, PictureCard, PictureRow, RowTile, SwitchBox, TileCard, WarmCard
from .state import size_text
from .removal import RemovalJob, RemoveDialog, remove_connect
from .ui_state import AUTO_STOP_CHOICES

__all__ = ["RemovalJob", "RemoveDialog", "SettingsView", "remove_connect"]

# One page (0.5.6): what people change stands on it in four open cards; everything else is one press away under More
# settings, in folding groups.
ACCOUNT = "Account and PCs"
BACK_TEXT = "Settings"
# Where other pages ask to go, by the words they use: (Settings' page or None for the first one, the group to open).
PLACES = {"general": (None, None), "network": (None, None), "notifications": (None, None), "appearance": (None, None),
          "worlds": ("more", "ARK and server files"), "mods": ("more", "Mods on this PC"),
          "privacy": ("more", "About Connect"), "remove": (None, "Remove Connect")}


class OnePage(QWidget):
    """Settings' first page or one of its others, the rest hidden: unlike a stacked widget, only the page shown
    decides the height."""

    def __init__(self):
        super().__init__()
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(0)
        self.current = None

    def addWidget(self, widget):
        self.column.addWidget(widget)
        if self.current is None:
            self.current = widget
        else:
            widget.hide()

    def setCurrentWidget(self, widget):
        if widget is self.current:
            return
        if self.current is not None:
            self.current.hide()
        self.current = widget
        widget.show()

    def currentWidget(self):
        return self.current


# Where the bundled third-party license texts may sit. The MSI installs packaging/Third-party licenses
# as INSTALLDIR\Third-party licenses; the other names are accepted too. A folder wins over a single file.
LICENSE_FOLDERS = ("Third-party licenses", "licenses")
LICENSE_FILES = ("THIRD_PARTY_NOTICES.txt", "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_NOTICES")
LICENSES_MISSING = ("The license texts are missing. Reinstall Connect to get them back, or read them on GitHub.")


def license_roots():
    """Folders to look in: next to the installed app, or the repository and its packaging folder in development."""
    if getattr(sys, "frozen", False):
        return [Path(sys.executable).resolve().parent]
    repo = Path(__file__).resolve().parents[2]
    return [repo, repo / "packaging"]


def find_licenses(roots=None):
    """The license folder or notices file to open, or None. Never raises."""
    try:
        roots = license_roots() if roots is None else roots
    except Exception:
        return None
    for names, check in ((LICENSE_FOLDERS, Path.is_dir), (LICENSE_FILES, Path.is_file)):
        for root in roots:
            for name in names:
                try:
                    candidate = Path(root) / name
                    if check(candidate):
                        return candidate
                except (OSError, ValueError):
                    continue
    return None


def open_licenses(path):
    """A folder opens in Explorer, a file in its default app. Returns False when Windows wouldn't."""
    try:
        return bool(path) and QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
    except Exception:
        return False


class LinkRow(SettingRow):
    """A setting row with its picture and one quiet button on the right."""

    GLYPH = 32

    def __init__(self, glyph, title, detail, action_text, action, action_icon="External"):
        super().__init__(title, detail)
        self.layout().setAlignment(layout_at(self.layout(), 0), Qt.AlignmentFlag.AlignVCenter)
        self.glyph = self.lead(glyph)
        self.button = self.add(button(action_text, action, "ghost", action_icon))

    def fit_words(self):
        # Like SettingRow's, less the icon's room on the left.
        layout = self.layout()
        margins = layout.contentsMargins()
        controls = self.controls.sizeHint().width()
        width = (self.width() - margins.left() - margins.right() - self.GLYPH - layout.spacing()
                 - (controls + layout.spacing() if controls else 0))
        changed = False
        for text in (self.title, self.detail):
            if not (width > 0 and text.text()):
                continue
            kept = text.minimumHeight()
            text.setMinimumHeight(0)   # heightForWidth never answers less than the minimum: a row only grew
            needed = text.heightForWidth(width)
            text.setMinimumHeight(needed if needed > 0 else kept)
            changed |= text.minimumHeight() != kept
        if changed:
            self.updateGeometry()


COPYRIGHT = "© 2026 Sharever"
SOURCE_LINE = f"GPL-3.0 · Version {AGENT_VERSION} · {COPYRIGHT}"


def article_dialog(parent, slug):
    """One of Help's articles in a popup: its short answer, then its longer words. None when it isn't there."""
    from ..components import Dialog
    from ..help_articles import library
    article = library().article(slug)
    if article is None:
        return None
    words = "\n\n".join(part for part in (article.short, article.more, article.why) if part)
    return Dialog(parent, article.title, words, confirm="Close", cancel=None, header_icon="Shield")


def privacy_row(parent_of):
    """About: what Connect sends to sharever.app, and what stays on this PC (the Help article)."""
    row = LinkRow("Shield", "What Connect sends", "", "Read",
                  lambda: _show(article_dialog(parent_of(), "what-does-connect-send")), "Document")
    row.button.setAccessibleName("Read what Connect sends to Sharever")
    return row


def _show(dialog):
    if dialog is not None:
        dialog.exec()


def open_source_rows(open_url, licenses=None):
    """Source code, GitHub Sponsors and the license texts, for About.

    The addresses are the Support page's own (one source of truth). ``licenses`` is where the license
    texts are; by default they are looked for now."""
    sponsors_url = SUPPORT_LINKS["github"]
    source = LinkRow("Code", "Source code", SOURCE_LINE, "View on GitHub",
                     lambda: open_url(SOURCE_URL))
    source.button.setToolTip(SOURCE_URL)
    source.button.setAccessibleName("View the source code on GitHub in your browser")
    sponsor = LinkRow("Heart", "Support Sharever", "",
                      "GitHub Sponsors", lambda: open_url(sponsors_url))
    sponsor.button.setToolTip(sponsors_url)
    sponsor.button.setAccessibleName("Open GitHub Sponsors in your browser")
    found = find_licenses() if licenses is None else licenses
    single_file = found is not None and found.name in LICENSE_FILES
    notices = LinkRow("Document", "Open-source licenses", "",
                      "Open", lambda: open_licenses(found), "External" if single_file else "Folder")
    notices.button.setAccessibleName("Open the open-source license texts")
    notices.licenses = found
    if found is None:
        notices.setEnabled(False)
        notices.setToolTip(LICENSES_MISSING)
        notices.button.setToolTip(LICENSES_MISSING)
    return [source, sponsor, notices]


CHECK_LINE = "Checks and updates the ARK server files. Worlds and saves stay."
# What each "?" says: at most two sentences, and what it is when nobody touched it.
TRAY_WHY = "On by default. Connect stays by the clock, so your worlds keep running."
LID_WHY = ("Your own lid setting comes back when hosting ends.")
AUTO_STOP_WHY = ("Off by default. You get a 2-minute warning. It waits while ARK is open here or a friend is "
                 "joining.")
SHUTDOWN_WHY = ("Off by default. You get a 60-second warning you can cancel. Never while ARK is open or a program "
                "is full screen.")
FAMILY_WHY = ("On by default. Friends who borrow ARK through Steam Family Sharing can join.")
CREW_WHY = ("On by default, for all your PCs. Off: crew worlds run only on other members’ PCs, and you can still "
            "play.")
STORAGE_TITLE = "Server storage"
STORAGE_WHY = ("Move takes everything to another drive. Delete removes only what Steam can download again: worlds "
               "and saves stay.")
WINDOW_WHY = ("For a world that gets stuck loading. Always use Save and stop: closing that window ends the world "
              "without saving.")
REMOVE_WHY = ("It asks before removing world saves or the ARK server files. Your worlds on Sharever stay.")


def update_summary(updates):
    """The version row's line: "Up to date", or what is happening to an update."""
    if updates.update is not None:
        state = updates.state
        if state == "downloading":
            return f"Downloading {updates.update.version}… {int(updates.progress * 100)}%"
        if state == "ready":
            return f"{updates.update.version} is ready to install"
        if state == "failed":
            return f"{updates.update.version} didn’t download"
        return f"Update available ({updates.update.version})"
    return {"checking": "Checking for updates…", "current": "Up to date", "unpublished": "Up to date",
            "failed": "Couldn’t check for updates"}.get(updates.checked, "")


class SettingsView(QWidget):
    def __init__(self, ctx, preferences, change_preference, state_error):
        super().__init__()
        self.ctx = ctx
        widget, layout = page()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(widget)
        self.controls = {}
        self.change_preference = change_preference
        self.section = None      # the page that is open, None on the first one
        self.section_pages = {}  # key -> its page
        self.groups = {}         # title -> its card
        self.places = {}         # title -> the page it is on (None: the first one)
        self.finds = []   # (words, line, page, widget) of the pages that aren't made of setting rows (add_page)
        self.pages = OnePage()
        self.home = QWidget()
        self.home.settings_page = True   # hidden while another page is open, still searched
        self.column = QVBoxLayout(self.home)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(GAP)
        self.heading, _, _ = header(self.column, "Settings")
        self.pages.addWidget(self.home)

        self.you = WarmCard("user", "Account", picture=self._face())
        self.you.clicked.connect(lambda: self.open_section("account"))
        self.column.addWidget(self.you)
        self.links = QVBoxLayout()   # pages other parts of Connect add (add_page)
        self.links.setSpacing(GAP)
        links = QWidget()
        links.setLayout(self.links)
        self.links.setContentsMargins(0, 0, 0, 0)
        self.column.addWidget(Beside(links, self._facts()))
        self.game_page = guarded("My game", lambda: MyGame(self.ctx), lambda: BrokenPart("My game"))
        self.add_page("game", "controller", "My game", "", self.game_page,
                      [(tile.row.label, tile.row.why, tile) for tile in getattr(self.game_page, "tiles", ())],
                      art=map_art.scene("settings-my-game", "ark"))
        for glyph, title, rows in (("globe", "Hosting", self._hosting_rows()),
                                   ("bell", "Notifications", self._notification_rows()),
                                   ("gear", "App", self._app_rows(preferences))):
            if rows:
                self.column.addWidget(self._tiles(glyph, title, rows, None))
        self.more = PageCard("wrench", "More settings", "")
        self.more.clicked.connect(lambda: self.open_section("more"))
        self.column.addWidget(self.more)
        remove = self._remove_rows()   # last on the first page, in sight (the owner, 20 and 25 Dec)
        self.column.addWidget(self._tiles("logout", "Remove Connect", remove, None, named=False))

        account = self._account_rows()
        self.you.setVisible(bool(account))
        if account:
            self._page("account", "Account", [self._group(ACCOUNT, "account", lambda: OpenCard("user", ACCOUNT, account),
                                                         lambda: OpenCard("user", ACCOUNT, [BrokenPart(ACCOUNT)]))])
        more = [self._tiles(glyph, title, rows, "more", named)
                for glyph, title, rows, named in (("drive", "ARK and server files", self._storage_rows(), True),
                                                  ("gear", "Other switches", self._other_rows(), True),
                                                  ("activity", "Setup and checks", self._setup_rows(), True)) if rows]
        for glyph, title, rows in (("puzzle", "Mods on this PC", self._mod_rows()),
                                   ("info", "About Connect", self._about_rows())):
            if rows:
                more.append(self._group(title, "more", lambda: FoldCard(glyph, title, rows=rows),
                                        lambda: FoldCard(glyph, title, rows=[BrokenPart(title)])))
        self._page("more", "More settings", more)
        self.cards = tuple(self.groups.values())
        layout.addWidget(self.pages)

        for toggle in [getattr(self, name, None) for name in ("server_window", "holiday", "title_bar")]:
            if toggle is not None:
                toggle.toggled.connect(lambda *_: self.refresh_summaries())
        if self.mods is not None and self.mods.model() is not None:
            self.mods.model().changed.connect(self.refresh_summaries)
        if ctx.device is not None and hasattr(ctx.device, "changed"):
            ctx.device.changed.connect(lambda *_: self.refresh_summaries())
        if ctx.updates is not None:
            ctx.updates.changed.connect(self.refresh_update)
        if ctx.preparation is not None:
            ctx.preparation.changed.connect(self.refresh)
            if ctx.hosting is not None:
                ctx.hosting.changed.connect(self.refresh_check)
        layout.addWidget(state_error)
        layout.addStretch()
        self.refresh()
        self.refresh_update()

    # The first page's rows ---------------------------------------------------------------------
    def _facts(self):
        """Beside My game: the drive with the server files, and how this PC is. Each opens its place."""
        made = []
        self.drive_tile = self.checks_tile = None
        if self.ctx.preparation is not None:
            self.drive_tile = tile("Server files", "drive", "Server files", "",
                                   lambda _tile: self.open_section("worlds"), mark=Dial("drive", warns=True))
            made.append(self.drive_tile)
        if getattr(self.ctx, "window", None) is not None:
            from .common import DIAGNOSTICS
            self.checks_tile = tile("This PC", "pc", "This PC", "",
                                    lambda _tile: self.ctx.window.open_view(DIAGNOSTICS), mark=Dial("pc"))
            made.append(self.checks_tile)
        return made

    def _tray_row(self, preferences):
        tray = Toggle("Keep running when the window is closed")
        tray.setChecked(preferences.keep_in_tray)
        tray.toggled.connect(lambda value: self.change_preference("keep_in_tray", value))
        self.controls["keep_in_tray"] = tray
        return SwitchBox("window", "Keep running when the window is closed", tray, TRAY_WHY)

    def _hosting_rows(self):
        ctx, prep, rows = self.ctx, self.ctx.preparation, []
        if prep is None:
            return rows
        if ctx.ui is not None and ctx.hosting is not None:
            rows += [self._auto_stop_row(ctx.ui), self._shutdown_row(ctx.ui)]   # the second belongs to the first
        self.sharing = Toggle("Steam Family Sharing")
        self.sharing.setChecked(prep.jobs.allow_steam_family_sharing)
        self.sharing.toggled.connect(lambda value: prep.set_sharing(value, self.window()))
        self.sharing_row = SwitchBox("users", "Steam Family Sharing", self.sharing, FAMILY_WHY)
        rows.append(self.sharing_row)
        if ctx.social is not None:   # only a PC that can host
            rows.append(self._crew_host_row())
        if ctx.ui is not None and ctx.hosting is not None and self._has_lid():
            rows.append(self._lid_row(ctx.ui))
        return rows

    def _notification_rows(self):
        ui = self.ctx.ui
        if ui is None:
            return []
        self.notifications = Toggle("Notifications")
        self.notifications.setChecked(ui.notifications)
        self.players = Toggle("Notify when players join or leave")
        self.players.setChecked(ui.notify_players)
        self.players.setEnabled(ui.notifications)
        self.notifications.toggled.connect(self.set_notifications)
        self.players.toggled.connect(lambda value: ui.set(notify_players=value))
        return [SwitchBox("bell", "Notifications", self.notifications,
                          "On by default. When a world is ready, saved or has a problem. Never over a game."),
                SwitchBox("door", "When players join or leave", self.players)]

    def _app_rows(self, preferences):
        rows = []
        self.update_button = button("Update now", self.start_update, "primary")
        self.update_button.setAccessibleName("Update Sharever Connect")
        self.check_button = button("Check for updates", self.check_updates, "secondary", "Refresh")
        self.version = RowTile("update", f"Sharever Connect {AGENT_VERSION}", self.check_button)
        self.version.setProperty("whole", True)
        self.version.add(self.update_button)
        rows += [self.version, self._tray_row(preferences)]
        if self.ctx.ui is not None:
            motion = Toggle("Reduce motion")
            motion.setChecked(bool(getattr(preferences, "reduce_motion", False)))
            motion.toggled.connect(lambda value: self.change_preference("reduce_motion", value))
            self.controls["reduce_motion"] = self.reduce_motion = motion
            rows.append(SwitchBox("fade", "Reduce motion", motion, "Off by default. Folds, slides and fades happen at once."))
        return rows

    # Account -----------------------------------------------------------------------------------
    def _face(self):
        self.face = Avatar(52)
        return self.face

    def _account_rows(self):
        """This PC's link, and with the sign-in the account itself: name, username, e-mail, password, PCs, sign out,
        delete."""
        ctx, self.account_rows = self.ctx, None
        if getattr(ctx, "account", None) is not None:
            from .account import AccountRows
            self.account_rows = AccountRows(ctx, ctx.account)
            previous = ctx.account.on_change
            ctx.account.on_change = lambda: (previous(), self.refresh_summaries())
            return list(self.account_rows.rows)
        if ctx.device is not None and getattr(ctx.window, "signin_auth", None) is None:
            link = LinkCard(ctx, compact=True)   # without the sign-in screens (tests, tools): the old link card
            link.setObjectName("plain")
            self.account_row = link
            return [link]
        return []

    def account_words(self):
        """(name, line) of the card at the top: who is signed in here, and on which PCs."""
        if self.account_rows is not None:
            account = self.ctx.account
            line = " · ".join(part for part in (account.handle() and f"@{account.handle().lstrip('@')}",
                                                account.pcs_line() if account.pcs is not None else "") if part)
            return account.display_name() or "Your account", line
        try:
            headline, detail, _tone = self.ctx.device.summary()
            return getattr(self.ctx.device, "account_name", None) or "Your account", f"{headline} · {detail}"
        except Exception:   # noqa: BLE001 - a line is never worth an error
            return "Your account", ""

    # More settings -----------------------------------------------------------------------------
    def _storage_rows(self):
        prep = self.ctx.preparation
        if prep is None:
            return []
        self.storage_ring = Dial("drive", warns=True)
        self.storage = ActionTile("drive", STORAGE_TITLE, STORAGE_WHY, head=self.storage_ring)
        self.storage.setProperty("whole", True)
        self.storage.add(button("Open folder", lambda: prep.open_storage(self.window()), "secondary", "Folder"))
        self.move_files = self.storage.add(button("Change…", self.move_storage))
        self.delete_files = self.storage.add(button(
            "Delete…", lambda: prep.ask_delete(self.window(), self.ctx.hosting), "ghost"))
        self.delete_files.setAccessibleName("Delete the ARK server files")
        self.game = ActionTile("controller", "ARK: Survival Evolved")
        self.game.add(button("Locate…", lambda: prep.choose_installation(self.window())))
        self.game.add(button("Scan again", prep.scan, "ghost"))
        return [self.storage, self.game, self._check_row()]

    def _mod_rows(self):
        self.mods = ModsSection(self.ctx) if self.ctx.client_mods is not None else None
        if self.mods is None:
            return []
        self.mods.summary.title.setText("ARK’s Mods folder")   # the group says "Mods on this PC"
        return list(self.mods.rows)

    def _other_rows(self):
        ui, rows = self.ctx.ui, []
        if ui is None:
            return rows
        if self.ctx.preparation is not None and self.ctx.hosting is not None:
            rows.append(self._server_window_row(ui))
        self.holiday = Toggle("Show holiday messages")
        self.holiday.setChecked(ui.holiday_messages)
        self.holiday.toggled.connect(self.set_holiday)
        rows.append(SwitchBox("gift", "Show holiday messages", self.holiday))
        if sys.platform == "win32":
            self.title_bar = Toggle("Try the new title bar")
            self.title_bar.setChecked(bool(getattr(ui, "custom_title_bar", False)))
            self.title_bar.toggled.connect(lambda value: ui.set(custom_title_bar=value))
            rows.append(SwitchBox("window", "Try the new title bar", self.title_bar,
                                  "Off by default. Connect’s top bar becomes the window’s title bar from the next start."))
        return rows

    def _setup_rows(self):
        """Pictures that open the setup guide, Diagnostics and What's new. Each is a row too, for the search."""
        ctx, rows = self.ctx, []
        if ctx.ui is not None:
            rows.append(PictureRow(map_art.scene("settings-setup", "island"), "Setup guide", lambda: ctx.window.open_guide(0)))
        if getattr(ctx, "window", None) is not None:
            from .common import DIAGNOSTICS
            rows.append(PictureRow(map_art.scene("settings-diagnostics", "genesis-2"), "Diagnostics", lambda: ctx.window.open_view(DIAGNOSTICS)))
        rows.append(PictureRow(map_art.scene("settings-new", "center"), "What's new", lambda: ctx.open_web("/releases")))
        return rows

    def _about_rows(self):
        self.open_source = open_source_rows(self.open_url)
        self.privacy = privacy_row(self.window)
        self.about_row = self.open_source[0]
        return [self.privacy, *self.open_source]

    def _remove_rows(self):
        self.remove = button("Remove…", self.remove_everything, "quiet-danger")
        self.remove.setAccessibleName("Remove Sharever Connect from this PC")
        return [RowTile("logout", "Remove Connect from this PC", self.remove, REMOVE_WHY)]

    # The pages ---------------------------------------------------------------------------------
    def _group(self, title, place, build, broken):
        """One card, on the page ``place``. One that can't be built says so, and the others still work."""
        card = guarded(f"The {title} group", build, broken)
        self.groups[title], self.places[title] = card, place
        if isinstance(card, OpenCard):
            card.on_screen = lambda: self.section == place
        # Opened from anywhere (the search, Help's Take me there), a card brings its page with it.
        card.toggled.connect(lambda opened: opened and self._show_page(place))
        return card

    def _tiles(self, glyph, title, rows, place, named=True):
        """An open card of tiles on the page ``place``."""
        most = 3 if title == "Setup and checks" else 2
        return self._group(title, place, lambda: TileCard(glyph, title, rows, most, named),
                           lambda: TileCard(glyph, title, [BrokenPart(title)]))

    def _page(self, key, title, parts):
        """A page of its own: Back, its name as the title (as a world's page and New world have it) and ``parts``."""
        sub = QWidget()
        column = QVBoxLayout(sub)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(GAP)
        back = button(BACK_TEXT, self.close_section, "link", "Back")
        back.setAccessibleName("Back to Settings")
        column.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        sub.heading = header(column, title)[0]
        for part in parts:
            column.addWidget(part)
        column.addStretch(1)
        sub.back = back
        sub.settings_page = True   # hidden while closed, still searched (overlays.shown_in_page)
        self.pages.addWidget(sub)
        self.section_pages[key] = sub
        return sub

    def add_page(self, key, glyph, title, line, content, finds=(), art=None):
        """A page another part of Connect owns, like the player's own ARK: a card under the account that opens it.
        ``content``: its SettingRows in a list (the search finds them), or one widget that is the whole page, with
        ``finds``: [(words, line, widget)] of what the search finds on it. ``art``: its card is that picture. Returns
        the card."""
        if isinstance(content, QWidget):
            self._page(key, title, [content])
        else:
            self._page(key, title, [self._group(title, key, lambda: OpenCard(glyph, title, list(content)),
                                                lambda: OpenCard(glyph, title, [BrokenPart(title)]))])
            self.cards = tuple(self.groups.values())
        self.finds.extend((words, more, key, widget) for words, more, widget in finds)
        link = PageCard(glyph, title, line) if art is None else PictureCard(art, title, line)
        link.clicked.connect(lambda: self.open_section(key))
        self.links.addWidget(link)
        return link

    def _show_page(self, key):
        """Settings' page ``key`` (None: the first one), at its top; a closed page's groups fold again."""
        if self.section == key or (key is not None and key not in self.section_pages):
            return False
        left, self.section = self.section, key
        for title, card in self.groups.items():
            if self.places[title] == left and not isinstance(card, OpenCard) and card.expanded:
                blocked = card.blockSignals(True)
                card.set_expanded(False, animate=False)
                card.blockSignals(blocked)
        self.pages.setCurrentWidget(self.home if key is None else self.section_pages[key])
        scroll = self.parentWidget()
        while scroll is not None and not hasattr(scroll, "verticalScrollBar"):
            scroll = scroll.parentWidget()
        if scroll is not None:
            SmoothScroll.to_top(scroll)
        from ..components import slide_in
        slide_in(self.pages, -1 if key is None else 1)   # in from the right, mirrored on the way back
        return True

    def open_section(self, key, open_groups=True):
        """Open a page by its key, or the place another page asks for (``PLACES``) with its group open."""
        place, title = PLACES.get(key, (key, None))
        self._show_page(place)
        group = self.groups.get(title)
        if open_groups and group is not None and not group.expanded:
            group.set_expanded(True, animate=False)

    standing = False
    AHEAD = ("game", "more")   # the pages big enough to be drawn once before the first press (window.warm_pages)

    @contextmanager
    def standing_on(self, key):
        """Page ``key`` in the first page's place for a moment, while Settings isn't on screen. False: it can't."""
        there = self.section is None and key in self.section_pages and not self.isVisible()
        try:
            if there:
                self.standing = True
                self.pages.setCurrentWidget(self.section_pages[key])
            yield there
        finally:
            if there:
                self.pages.setCurrentWidget(self.home)
                self.standing = False

    def close_section(self):
        return self.section is not None and self._show_page(None)

    def back_one(self):
        """The mouse's back button: from a page back to Settings' first one."""
        return self.close_section()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and self.close_section():
            return
        super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        if self.standing:   # nobody sees it: nothing to read
            return
        if self.section != "game" and hasattr(self.game_page, "look"):
            self.game_page.look(ahead=True)
        self.refresh_storage()
        self.refresh_check()
        if self.mods is not None:
            self.mods.load()
        if self.account_rows is not None:
            self.ctx.account.load()

    def open_url(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            dialog(self.window(), "Couldn’t open your browser", f"Open {url} in your browser.", warning=True)

    def move_storage(self):
        """Move… and Change… pick another drive; while a move runs, the same button cancels it."""
        prep = self.ctx.preparation
        if prep.busy and prep.work:
            prep.cancel()
        else:
            prep.choose_storage(self.window(), self.ctx.hosting)

    def refresh_storage(self):
        """The row's words and buttons: where the files are, or how far their move is. Its buttons need a look at the
        folder: only while Settings is open (showEvent asks again)."""
        prep = self.ctx.preparation
        if prep is None or not hasattr(self, "storage"):
            return
        working = prep.busy and bool(prep.work)
        if working:
            from .hosting import prep_line
            stage = (prep.progress.stage if prep.progress else prep.doing()).rstrip(".…")
            line = prep_line(prep.progress, prep.left_text())
            words = f"{stage} · {line}" if line else f"{stage}…"
        else:
            words = prep.storage_text()
        # A folder path has no spaces to wrap at: let it break after each "\" so a long one can't push the
        # whole page wider than the window.
        self.storage.set_detail(words.replace("\\", "\\\u200b"))
        if not self.isVisible():
            return
        self.move_files.setText("Cancel" if working else "Move…" if prep.to_move(self.ctx.hosting) else "Change…")
        self.move_files.setAccessibleName("Cancel the move" if working else "Another drive for the server files")
        self.move_files.setEnabled(prep.can_cancel if working else True)
        set_shown(self.delete_files, not working and self.ctx.hosting is not None and prep.installed)

    def _check_row(self):
        """Check server files: the one place that repairs and updates server files that are here already."""
        self.check_files = button("Check files", self.run_check, "secondary")
        self.check_row = ActionTile("shield", CHECK_TITLE, CHECK_LINE)
        self.check_row.add(self.check_files)
        return self.check_row

    def run_check(self):
        prep = self.ctx.preparation
        if prep.busy:
            prep.cancel()
        elif prep.ready or prep.installed:
            prep.check_files(self.ctx.hosting)
        else:
            prep.prepare(self.window())
        self.refresh_check()

    def refresh_check(self, *_):
        """The row's words and its one button: check, cancel, or why not now. Quiet while Settings is closed
        (hosting changes often); showEvent asks again."""
        prep = self.ctx.preparation
        if prep is None or not hasattr(self, "check_row") or not self.isVisible():
            return
        ready = prep.ready
        here = ready or prep.installed
        blocked = "" if prep.busy else prep.check_blocked(self.ctx.hosting)
        moving = prep.busy and bool(prep.work)   # said at Server storage, right above
        if moving:
            words = ""
        elif prep.busy:
            from .hosting import prep_line
            stage = (prep.progress.stage if prep.progress else "Checking the server files").rstrip(".…")
            line = prep_line(prep.progress, prep.left_text())
            words = f"{stage} · {line}" if line else f"{stage}…"
        elif blocked and here:
            words = blocked   # what it does is behind the "?"
        elif prep.checking and prep.result and not prep.work:
            words = prep.result
        elif not here:
            words = f"The ARK server files aren’t on this PC yet. {blocked}".rstrip()
        elif not ready:
            words = f"The last check didn’t finish, so worlds can’t start on this PC. {CHECK_LINE}"
        else:
            words = ""
        if words != (self.check_row.detail.text() if self.check_row.detail.isVisibleTo(self.check_row) else ""):
            self.check_row.set_detail(words)
        self.check_files.setText("Cancel" if prep.busy and not moving else "Check files" if here or moving else "Download…")
        self.check_files.setAccessibleName("Cancel the check of the server files" if prep.busy and not moving else
                                           CHECK_TITLE if here else "Download the ARK server files")
        self.check_files.setEnabled(not moving and (not prep.jobs.cancel.is_set() if prep.busy else not blocked))
        self.check_files.setToolTip(plain_tip(blocked))

    def _auto_stop_row(self, ui):
        self.auto_stop = Toggle("Stop when nobody’s playing")
        self.auto_stop.setChecked(ui.auto_stop)
        self.auto_stop_time = Select()
        self.auto_stop_time.setAccessibleName("Time with nobody playing before the server stops")
        for minutes in AUTO_STOP_CHOICES:
            self.auto_stop_time.addItem(f"after {minutes} min", minutes)
        self.auto_stop_time.setCurrentIndex(AUTO_STOP_CHOICES.index(ui.auto_stop_minutes))
        self.auto_stop_time.setEnabled(ui.auto_stop)
        self.auto_stop.toggled.connect(self.set_auto_stop)
        self.auto_stop_time.currentIndexChanged.connect(
            lambda index: ui.set(auto_stop_minutes=self.auto_stop_time.itemData(index)))
        row_widget = SwitchBox("clock", "Stop when nobody’s playing", self.auto_stop, AUTO_STOP_WHY)
        row_widget.controls.insertWidget(0, self.auto_stop_time)
        row_widget.setProperty("whole", True)
        row_widget.title.setBuddy(self.auto_stop)
        return row_widget

    def _server_window_row(self, ui):
        self.server_window = Toggle("Show the game server window")
        self.server_window.setChecked(bool(getattr(ui, "server_window", False)))
        self.server_window.toggled.connect(lambda value: ui.set(server_window=value))
        row_widget = SwitchBox("code", "Show the game server window", self.server_window, WINDOW_WHY)
        return row_widget

    @staticmethod
    def _has_lid():
        try:
            from ..keep_awake import LidControl
            return LidControl().present()
        except Exception:   # noqa: BLE001
            return False

    def _lid_row(self, ui):
        self.lid = Toggle("Keep running when the lid is closed while hosting")
        self.lid.setChecked(getattr(ui, "lid_while_hosting", "ask") == "yes")
        self.lid.toggled.connect(lambda value: ui.set(lid_while_hosting="yes" if value else "no"))
        row_widget = SwitchBox("laptop", "Keep running when the lid is closed while hosting", self.lid, LID_WHY)
        return row_widget

    def _crew_host_row(self):
        """Account-wide (contract 2.7): keep your crew's worlds from starting on your PCs."""
        self.crew_host = Toggle(HOST_TITLE)
        self.crew_host.toggled.connect(lambda on: self.set_crew_host_opt_out(not on))
        self.crew_host_row = SwitchBox("pc", HOST_TITLE, self.crew_host, CREW_WHY)
        self.crew_host_busy = False
        if self.ctx.device is not None and hasattr(self.ctx.device, "changed"):
            self.ctx.device.changed.connect(lambda *_: self.refresh_crew_host())
        self.refresh_crew_host()
        return self.crew_host_row

    def refresh_crew_host(self):
        social = self.ctx.social
        usable = bool(social is not None and social.available and getattr(social, "crew", False))
        self.crew_host_row.setVisible(usable)
        if usable and not self.crew_host_busy:
            self.crew_host.blockSignals(True)
            self.crew_host.setChecked(getattr(social.session, "host_opt_out", None) is not True)
            self.crew_host.blockSignals(False)
            self.crew_host_row.show_on()

    def set_crew_host_opt_out(self, value):
        social = self.ctx.social
        if social is None or self.crew_host_busy:
            return

        def done(result, error):
            self.crew_host_busy = False
            self.crew_host.setEnabled(True)
            if error:
                self.ctx.toast("Couldn’t change hosting", error, "error")
            elif type(result) is bool:
                social.session.host_opt_out = result
            self.refresh_crew_host()

        self.crew_host_busy = True
        self.crew_host.setEnabled(False)
        if not social.set_host_opt_out(value, done):
            self.crew_host_busy = False
            self.crew_host.setEnabled(True)
            self.refresh_crew_host()

    def _shutdown_row(self, ui):
        """Beside auto-stop: only meaningful once the idle stop is on."""
        self.shutdown_pc = Toggle("Then shut down this PC")
        self.shutdown_pc.setChecked(shutdown.enabled(ui))
        self.shutdown_pc.toggled.connect(lambda value: shutdown.set_enabled(ui, value))
        self.shutdown_row = SwitchBox("power", "Then shut down this PC", self.shutdown_pc, SHUTDOWN_WHY)
        self.sync_shutdown(ui.auto_stop)
        return self.shutdown_row

    def sync_shutdown(self, auto_stop):
        self.shutdown_row.setEnabled(auto_stop)
        # Dimmed by colour, not an opacity effect: an effect inside a section that opens and closes left
        # stale frames behind on the see-through page.
        self.shutdown_row.setProperty("dimmed", not auto_stop)
        muted = "" if auto_stop else f"color: {COLORS['muted']};"
        self.shutdown_row.title.setStyleSheet(muted)
        tip = "" if auto_stop else "Turn on “Stop when nobody’s playing” first."
        self.shutdown_row.setToolTip(tip)
        self.shutdown_pc.setToolTip(tip)

    def set_auto_stop(self, value):
        self.ctx.ui.set(auto_stop=value)
        self.auto_stop_time.setEnabled(value)
        if hasattr(self, "shutdown_row"):
            self.sync_shutdown(value)

    def set_holiday(self, value):
        self.ctx.ui.set(holiday_messages=value)   # Home shows it again (or not) the next time it opens

    def set_notifications(self, value):
        self.ctx.ui.set(notifications=value)
        self.players.setEnabled(value)

    def start_update(self):
        window = getattr(self.ctx, "window", None)
        if window is not None and hasattr(window, "start_update"):
            window.start_update()

    def check_updates(self):
        """The header's "Check for updates": the same centred card as ☰ → Check for updates."""
        window = getattr(self.ctx, "window", None)
        if window is not None and hasattr(window, "check_updates"):
            window.check_updates()
            return
        updates = self.ctx.updates
        if updates is not None and not updates.check() and updates.checked != "checking":
            self.version.set_detail("Update checks are off in this copy")

    def refresh_update(self):
        updates = self.ctx.updates
        state = updates.state if updates is not None else "none"
        words = update_summary(updates) if updates is not None else ""
        if words != self.version.detail.text():
            self.version.set_detail(words)
        self.update_button.setVisible(state in ("available", "downloading", "ready", "failed"))
        self.check_button.setVisible(updates is not None)
        self.check_button.setEnabled(updates is not None and updates.checked != "checking")
        self.update_button.setEnabled(state != "downloading")
        self.update_button.setText({"ready": "Install update", "downloading": "Downloading…",
                                    "failed": "Try again"}.get(state, "Update now"))
        self.update_button.setToolTip("Save and stop your world first. Updating takes about a minute.")
        self.refresh_summaries()

    def refresh_summaries(self):
        """Each group's one line, from what its rows say now. Each line is worked out on its own: one that fails
        (odd data from the system or the site) stays empty and is logged, and the others still show."""
        groups = getattr(self, "groups", None)
        if not groups:
            return
        for title, line in self.summary_lines():
            if title not in groups:
                continue
            text = guarded(f"The {title} summary", line, lambda: "")
            groups[title].set_summary(text if isinstance(text, str) else "")
        guarded("The facts", self.refresh_facts, lambda: None)
        name, line = guarded("The account card", self.account_words, lambda: ("Your account", ""))
        self.you.set_words(name, line)
        known = getattr(self.ctx.device, "account_name", None) if self.account_rows is None else self.ctx.account.display_name()
        self.face.set_person(known if isinstance(known, str) and known else "S", "success")

    def refresh_facts(self):
        """The two tiles beside My game and the ring at Server storage."""
        prep = self.ctx.preparation
        if prep is not None and self.drive_tile is not None:
            free = prep.free_bytes_shown() if hasattr(prep, "free_bytes_shown") else None
            here = prep.ready or prep.installed
            line = "" if here else "No server files yet"
            say(self.drive_tile, f"{size_text(free)} free" if free is not None else "Server files", line)
            self.show_drive(free)
        if self.checks_tile is not None:
            from .common import DIAGNOSTICS
            views = getattr(self.ctx.window, "views", ())
            checks = views[DIAGNOSTICS] if len(views) > DIAGNOSTICS else None
            if hasattr(checks, "glance"):
                words, share, fine = checks.glance()
                say(self.checks_tile, words, "")
                self.checks_tile.glyph.set_share(share)
                self.checks_tile.glyph.set_icon("pc" if fine else "Alert")

    def show_drive(self, free):
        """How full the drive is, once its size is known; that is read off the UI thread, once per folder."""
        root = self.ctx.preparation.jobs.root
        if getattr(self, "_drive", (None, None))[0] != root:
            self._drive = (root, None)

            def size():
                place = Path(root)
                while not place.exists() and place != place.parent:
                    place = place.parent
                return root, shutil.disk_usage(place).total

            def known(answer):
                self._drive = answer
                self.show_drive(self.ctx.preparation.free_bytes_shown())
            read_later(self, "drive-size", size, known, lambda _error: None)
        total = self._drive[1]
        share = 1 - free / total if free is not None and total else None
        self.drive_tile.glyph.set_share(share)
        self.storage_ring.set_share(share)

    def summary_lines(self):
        def storage():
            prep = self.ctx.preparation
            free = prep.free_bytes_shown() if hasattr(prep, "free_bytes_shown") else None
            place = f"{size_text(free)} free" if free is not None else "server files on this PC"
            return f"{(self.game.detail.text().strip() or 'ARK').rstrip('.')} · {place}"

        def others():
            names = ((getattr(self, "server_window", None), "game server window"),
                     (getattr(self, "holiday", None), "holiday messages"),
                     (getattr(self, "title_bar", None), "new title bar"))
            on = [words for toggle, words in names if toggle is not None and toggle.isChecked()]
            return f"On: {', '.join(on)}" if on else "All off"

        return (("ARK and server files", storage),
                ("Mods on this PC", lambda: self.mods.summary.detail.text()),
                ("Other switches", others))

    def remove_everything(self):
        hosting = self.ctx.hosting
        window = self.ctx.window
        remove_connect(self.window(), hosting.active if hosting is not None else (lambda: False),
                       window.finish_exit, ctx=self.ctx)

    def refresh(self):
        prep = self.ctx.preparation
        if prep is None:
            return
        self.refresh_storage()
        self.refresh_check()
        self.game.set_detail("" if prep.client_found() is True else prep.inventory_text())   # its place, only when it is missing
        blocked = self.sharing.blockSignals(True)
        self.sharing.setChecked(prep.jobs.allow_steam_family_sharing)
        self.sharing.blockSignals(blocked)
        self.sharing_row.show_on()
        self.refresh_summaries()
