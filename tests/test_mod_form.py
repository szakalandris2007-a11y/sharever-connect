"""One mod's settings form (views/mod_form): with a made-up file every type, what is written and what stays, others'
worlds, a kept start, a stale world, two mods on one line; with the files Connect ships every setting of every mod
through the real form and back, and the 21 mods of one world at several window sizes. Nothing reaches the network."""
import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from sharever_connect import mod_descriptor
from sharever_connect.components import Dialog
from sharever_connect.mod_lines import ModLines, edited_texts
from sharever_connect.plain_buttons import QPushButton
from sharever_connect.views import mod_form, mods_list_settings
from sharever_connect.views.mod_form import ModFieldsDialog, Stops
from sharever_connect.views.world_mods import WorldModsTab
from tests import test_build26_mods as b26, test_quick26 as q26   # by module: an imported test class runs again here
from tests.layout_fit import every_problem
from tests.test_mod_descriptor import IN_GAME, NOTHING, ONE, TWO, UNKNOWN, MadeUpFile
from tests.test_world_settings_tab import WORLD, FakeSocial

THE_21 = ("839162288", "899987403", "2845758764", "1681125667", "2228125546", "1315573129", "2200048898", "3530809979",
          "893735676", "1163444471", "1787687640", "1404697612", "889745138", "1999447172", "1609138312", "1428596566",
          "1814953878", "761535755", "821530042", "2859421037", "1591643730")
ETERNAL, STORAGE = "893735676", "1609138312"
TEXT = ("; mine\n[ServerSettings]\nXPMultiplier=2.0\n\n[MadeUp]\nDisableFlying=false\nSlots=20.0\n"
        "Mystery=Something nobody knows\n")


def app():
    return QApplication.instance() or QApplication([])


def words(widget):
    return "\n".join(found.text() for found in widget.findChildren(QLabel) if not found.isHidden())


class Site(FakeSocial):
    """A fake sharever.app that keeps the world's two texts and its revision."""

    def __init__(self, world):
        super().__init__({})
        self.world, self.error, self.held = world, None, None

    def call(self, path, body, then, action):
        self.calls.append((path, dict(body)))
        if path == "worlds/get":
            then(dict(self.world), None, None)
        elif self.error is not None:
            then(None, *self.error)
        elif body["expectedRevision"] != self.world["revision"]:
            then(None, "Changed meanwhile.", "stale_revision")
        else:
            self.world.update({name: value for name, value in body.items() if name.endswith("Overrides")},
                              revision=self.world["revision"] + 1)
            answer = {"revision": self.world["revision"]}, None, None
            if self.held is None:
                then(*answer)
            else:
                self.held.append(lambda: then(*answer))
        return True

    def saves(self):
        return [body for path, body in self.calls if path == "worlds/update"]


class WorldTab:
    """A world's Mods tab over ``Site``; each dialog it opens is really shown, then ``use(dialog)`` runs in it."""

    shows = True   # False: the forms work without being drawn (hundreds of them)

    def tab(self, mods, ini="", game="", **world):
        self.site = Site({"worldId": WORLD, "revision": 5, "role": "owner", "canEdit": True, "iniOverrides": ini,
                          "gameIniOverrides": game,
                          "mods": [{"id": mod_id, "label": f"Mod {mod_id}", "enabled": True} for mod_id in mods], **world})
        self.web = {"worldId": WORLD, "status": "offline"}
        ctx = SimpleNamespace(social=SimpleNamespace(features=SimpleNamespace(overrides=True)), reports=None,
                              client_mods=None, host_updates=None,
                              view=SimpleNamespace(web=SimpleNamespace(by_id=lambda: {WORLD.lower(): self.web})))

        class Menu:
            def call(inner, *args):
                return self.site.call(*args)
        menu = Menu()
        menu.ctx = ctx
        self.toasts, self.opened = [], []
        tab = WorldModsTab(("web", self.web), menu.call, lambda *a: self.toasts.append(a), lookup=lambda ids: {})
        self.addCleanup(tab.close)
        self.use = lambda _dialog: None

        def run(dialog):
            self.opened.append(dialog)
            if self.shows:
                dialog.show()
            try:
                self.use(dialog)
            except Exception as error:   # noqa: BLE001 - Qt swallows what a pressed button raises: press() says it
                self.wrong.append(error)
            if dialog.isVisible():
                dialog.reject()
            result = dialog.result()
            if not self.shows:
                dialog.deleteLater()
            return result
        patcher = mock.patch.object(Dialog, "exec", run)
        patcher.start()
        self.addCleanup(patcher.stop)
        return tab

    def press(self, tab, mod_id, use):
        self.use, self.wrong, before = use, [], len(self.opened)
        while tab.picker.maker.left:   # a long list's cards come between two frames
            tab.picker.maker.next()
        tab.picker.row_of[mod_id].mod_settings.click()
        if self.wrong:
            raise self.wrong[0]
        self.assertGreater(len(self.opened), before, "nothing opened")
        return self.opened[-1]

    def texts(self):
        return self.site.world["iniOverrides"], self.site.world["gameIniOverrides"]


class Form(MadeUpFile):
    def setUp(self):
        app()
        super().setUp()

    def form(self, gus=TEXT, game="", mod_id=ONE, **more):
        form = ModFieldsDialog(None, self.info(mod_id), ModLines.of_texts(gus, game), True, **more)
        self.addCleanup(form.deleteLater)
        self.rows = {row.field.key: row for row in form.rows}
        return form

    def test_easy_first_the_others_under_more_settings(self):
        form = self.form()
        self.assertEqual([row.field.key for row in form.more.rows], ["Digits", "Title", "Names", "Shared"])
        self.assertFalse(form.more.expanded)
        self.assertEqual(form.more.title.text(), "More settings")
        self.assertIn("Pick the colors in its menu.", words(form))

    def test_nothing_changed_writes_nothing(self):
        for text in ("", TEXT):
            form = self.form(text)
            form.accept()
            self.assertEqual(form.changes(), {})
            self.assertEqual(edited_texts((text, "x"), form.changes()), (text, "x"))

    def test_what_isnt_set_says_so_with_the_default_a_source_states(self):
        self.form("")
        said = {key: row.note.text() for key, row in self.rows.items()}
        self.assertEqual(said["DisableFlying"], "Not set · Default: On")
        self.assertEqual(said["Speed"], "Not set · Default: 5")
        self.assertEqual(said["Slots"], "Not set (the mod’s own default)")
        self.assertTrue(self.rows["DisableFlying"].control.isChecked(), "the switch shows the opposite of the key")
        self.assertTrue(all(row.back.isHidden() for row in self.rows.values()))

    def test_every_type_is_set_and_set_back(self):
        form = self.form("")
        rows = self.rows
        rows["DisableFlying"].control.click()
        self.assertEqual(form.changes(), {(mod_descriptor.GUS, "MadeUp", "DisableFlying"): "True"})
        rows["DisableFlying"].back.click()
        self.assertEqual(form.changes(), {})
        rows["Speed"].control.setValue(2.5)
        rows["Slots"].slider.setValue(rows["Slots"].stops.position(40))
        rows["Mode"].control.setCurrentIndex(2)
        rows["Digits"].control.click()
        for key, typed in (("Title", "Our saddle"), ("Names", "Rex, Dodo")):
            rows[key].control.setText(typed)
            rows[key].control.textEdited.emit(typed)
        gus, game = edited_texts(("", ""), form.changes())
        self.assertEqual(gus, '[MadeUp]\nSpeed=2.5\nSlots=40\nMode=All\nDigits=1\nTitle="Our saddle"\n\n'
                              '[MadeUpOld]\nSpeed=2.5\n')
        self.assertEqual(game, "[MadeUpGame]\nNames=Rex,Dodo\n")
        self.assertEqual(rows["Slots"].control.value(), 40, "the box follows the slider")
        form = self.form(gus, game)
        self.assertEqual([self.rows[key].now() for key in ("Speed", "Slots", "Mode", "Digits", "Title", "Names")],
                         [2.5, 40, "All", True, "Our saddle", ("Rex", "Dodo")])
        for row in form.rows:
            if row.is_set():
                self.assertFalse(row.back.isHidden())
                row.back.click()
                self.assertFalse(row.is_set())
        self.assertEqual(edited_texts((gus, game), form.changes()), ("", ""))

    def test_a_number_outside_the_limits_keeps_the_form_open_with_the_reason(self):
        form = self.form("")
        form.show()
        self.rows["Speed"].control.setText("0")
        form.accept()
        self.assertTrue(form.isVisible())
        self.assertEqual(self.rows["Speed"].problem.text(), "Keep it between 0.1 and 20.")
        self.assertEqual(form.said.text(), mod_form.CHECK)
        self.rows["Speed"].control.setText("15")
        form.accept()
        self.assertFalse(form.isVisible())
        self.assertEqual(set(form.changes().values()), {"15.0"})

    def test_words_that_dont_belong_in_a_line_are_refused(self):
        form = self.form("")
        form.show()
        for key in ("Title", "Names"):
            for typed in ("a ; b", "a # b", "[A] // b", "x\\", "https://a.b", "-NoBattlEye", "Hi ?ServerPassword=x",
                          "AdminPassword=x", "10.0.0.7:27015"):
                with self.subTest(key=key, typed=typed):
                    self.rows[key].control.setText(typed)
                    self.rows[key].control.textEdited.emit(typed)
                    form.accept()
                    self.assertTrue(form.isVisible())
                    self.assertTrue(self.rows[key].problem.text())
                    self.assertTrue(form.more.expanded, "the fold opens at what is wrong")
            self.rows[key].back.click()
        self.rows["Title"].control.insert("a\nEvil=1")   # two lines pasted: the field keeps the line break
        self.rows["Title"].control.textEdited.emit(self.rows["Title"].control.text())
        form.accept()
        self.assertTrue(form.isVisible())
        self.assertEqual(self.rows["Title"].problem.text(), "Keep it on one line.")
        form.reject()

    def test_lines_nobody_knows_are_listed_and_a_password_is_not_shown(self):
        form = self.form(TEXT + "AdminPassword=hunter2\n")
        said = words(form.others)
        self.assertIn("Mystery=Something nobody knows", said)
        self.assertIn("AdminPassword=…", said)
        self.assertNotIn("hunter2", words(form))
        self.assertNotIn("Slots", said)

    def test_a_value_the_control_cant_show_stays_until_it_is_changed(self):
        text = "[MadeUp]\nSlots=many\nMode=Aliens\n"
        form = self.form(text)
        self.assertEqual(self.rows["Slots"].note.text(), "Set to “many”")
        self.assertEqual(self.rows["Mode"].note.text(), "Set to “Aliens”")
        self.assertEqual(form.changes(), {})
        self.rows["Slots"].control.setValue(5)
        self.assertEqual(edited_texts((text, ""), form.changes())[0], "[MadeUp]\nSlots=5\nMode=Aliens\n")

    def test_a_setting_that_doesnt_count_is_grey_and_its_line_stays(self):
        form = self.form("[MadeUp]\nDisableFlying=True\nSpeed=2.0\n")
        speed = self.rows["Speed"]
        self.assertEqual(speed.note.text(), "Only counts while “Flying” is on.")
        self.assertFalse(speed.control.isEnabled() or speed.slider.isEnabled())
        self.rows["DisableFlying"].control.click()
        self.assertTrue(speed.control.isEnabled())
        speed.control.setValue(4)
        self.rows["DisableFlying"].control.click()
        self.assertEqual(speed.control.value(), 2.0, "grey: what the line has")
        self.assertEqual(form.changes(), {})
        self.rows["DisableFlying"].control.click()
        self.assertEqual(speed.control.value(), 4, "what was typed is back")

    def test_a_line_two_mods_use_names_the_other_and_is_one(self):
        form = self.form("[Common]\nShared=3\n", mods=(ONE, TWO))
        self.assertIn("Also used by Second Mod: one value for all of them.", words(self.rows["Shared"]))
        self.rows["Shared"].control.setValue(9)
        after = edited_texts(("[Common]\nShared=3\n", ""), form.changes())
        self.assertEqual(after[0], "[Common]\nShared=9\n")
        other = self.form(after[0], mod_id=TWO, mods=(ONE, TWO))
        self.assertEqual(other.controls["Shared"].value(), 9)
        self.assertNotIn("Also used by", words(self.form("", mods=(ONE,))))

    def test_the_wheel_changes_nothing_and_nothing_takes_the_keyboard(self):
        form = self.form("")
        for row in form.rows:
            for control in (row.control, row.slider):
                if control is None:
                    continue
                self.assertIn(control.focusPolicy(), (Qt.FocusPolicy.NoFocus, Qt.FocusPolicy.ClickFocus))
                event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(0, -120), QPoint(0, -120),
                                    Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                    Qt.ScrollPhase.NoScrollPhase, False)
                QApplication.sendEvent(control, event)
        self.assertEqual(form.changes(), {})

    def test_every_handle_is_where_its_value_belongs_on_every_way_there(self):
        """The rule of tests/test_b27_slider_routes, for the one slider made outside the settings editor. Speed runs
        from 0.1 to 10 here and its author uses 5; Slots has no stated default."""
        form = self.form("")
        speed = self.rows["Speed"]

        def at(value, position):
            self.assertEqual(speed.now(), value)
            self.assertEqual((speed.slider.value(), speed.slider.sliderPosition()), (position, position))
            self.assertEqual(speed.slider.mark, 49)
            self.assertEqual(speed.slider.quiet, value is None, "paler while it only shows the default")
        self.assertEqual((speed.slider.minimum(), speed.slider.maximum()), (0, 99))
        at(None, 49)
        speed.control.setValue(2.5)
        at(2.5, 24)
        speed.slider.setValue(99)
        at(10, 99)
        self.assertEqual(speed.control.value(), 10)
        speed.back.click()
        at(None, 49)
        self.assertTrue(speed.control.is_empty())
        self.assertEqual(form.changes(), {}, "placing the handle is no edit")
        there = ModLines.of_texts("[MadeUp]\nSpeed=7.5\n", "")
        speed.rebase(there)
        at(None, 49)   # he chose the default: that stays when the lines are read again
        self.form("")
        speed = self.rows["Speed"]
        speed.rebase(there)
        at(7.5, 74)
        slots = self.rows["Slots"]
        self.assertEqual((slots.slider.value(), slots.slider.mark), (0, None))
        self.form("[MadeUp]\nSpeed=0.1\nSlots=20.0\n")
        self.assertEqual(self.rows["Speed"].slider.value(), 0)
        slots = self.rows["Slots"]
        self.assertEqual(slots.slider.value(), slots.stops.position(20))
        self.assertGreater(slots.slider.value(), 0)

    def test_the_sliders_stops_reach_both_ends(self):
        for low, high, whole in ((0.1, 10, False), (0, 300, True), (100, 1000000, True), (2000, 10000, True),
                                 (0.1, 100, False), (1, 5, True)):
            stops = Stops(low, high, None, whole)
            self.assertEqual((stops.value(0), stops.value(stops.count)), (low, high))
            self.assertLessEqual(stops.count, mod_form.SLIDER_STEPS + 1)
            for position in range(stops.count + 1):
                self.assertEqual(stops.position(stops.value(position)), position, (low, high))


class InAWorld(WorldTab, MadeUpFile):
    def setUp(self):
        app()
        super().setUp()

    def test_both_files_are_saved_and_only_what_changed(self):
        tab = self.tab((ONE,), TEXT)

        def use(form):
            self.assertIn("counts from the next start", form.detail.text())
            form.controls["Names"].textEdited.emit("Rex")
            form.accept()
            self.assertFalse(form.isVisible())
        self.press(tab, ONE, use)
        (body,) = self.site.saves()
        self.assertEqual(set(body), {"worldId", "expectedRevision", "gameIniOverrides"})
        self.assertEqual(self.texts(), (TEXT, "[MadeUpGame]\nNames=Rex\n"))
        self.assertEqual(self.toasts[-1][0], "Mod settings saved")
        self.press(tab, ONE, lambda form: self.assertEqual(form.rows[6].now(), ("Rex",)))

    def test_a_running_world_says_when_it_counts(self):
        tab = self.tab((ONE,), TEXT)
        self.web["status"] = "running"
        form = self.press(tab, ONE, lambda _form: None)
        self.assertTrue(form.detail.text().startswith(
            "This world is running. What you change here counts from the next start."))

    def test_a_kept_start_keeps_everything_in_the_form(self):
        from sharever_connect.views.start_guard import KEPT
        tab = self.tab((ONE,), TEXT)
        self.site.error = (KEPT, "kept_start")

        def use(form):
            form.controls["Slots"].setValue(55)
            form.accept()
            self.assertTrue(form.isVisible())
            self.assertEqual(form.said.text(), KEPT)
            self.assertEqual(form.controls["Slots"].value(), 55)
            self.assertTrue(form.confirm_button.isEnabled())
            self.assertEqual(self.texts()[0], TEXT)
            self.site.error = None
            form.accept()   # the world is ready now
            self.assertFalse(form.isVisible())
        self.press(tab, ONE, use)
        self.assertEqual(self.texts()[0], TEXT.replace("Slots=20.0", "Slots=55.0"))
        self.assertEqual([toast[0] for toast in self.toasts], ["Mod settings saved"])

    def test_a_world_changed_meanwhile_is_read_again_under_the_edits(self):
        tab = self.tab((ONE,), TEXT)
        theirs = TEXT.replace("DisableFlying=false", "DisableFlying=true").replace("Mystery", "Riddle")

        def use(form):
            form.controls["Slots"].setValue(55)
            self.site.world.update(revision=9, iniOverrides=theirs)
            form.accept()
            self.assertTrue(form.isVisible())
            self.assertIn("press Save again", form.said.text())
            self.assertFalse(form.controls["DisableFlying"].isChecked(), "what the world has now")
            self.assertEqual(form.controls["Slots"].value(), 55, "what the player typed")
            self.assertIn("Riddle=", words(form.others))
            form.accept()
        self.press(tab, ONE, use)
        self.assertEqual(self.texts()[0], theirs.replace("Slots=20.0", "Slots=55.0"))

    def test_closed_while_it_saves_the_page_says_how_it_went(self):
        tab = self.tab((ONE,), TEXT)
        self.site.held = []

        def use(form):
            form.controls["Slots"].setValue(55)
            form.accept()
            self.assertEqual(form.said.text(), "Saving…")
            self.assertFalse(form.confirm_button.isEnabled())
            form.accept()   # no second save
            form.reject()
        self.press(tab, ONE, use)
        self.assertEqual(len(self.site.held), 1)
        self.site.held[0]()
        self.assertEqual(self.toasts[-1][0], "Mod settings saved")

    def test_somebody_elses_world_is_only_to_look_at(self):
        tab = self.tab((ONE,), TEXT, role="player", canEdit=False)

        def use(form):
            self.assertTrue(form.read_only)
            self.assertFalse(any(row.control.isEnabled() for row in form.rows))
            self.assertEqual(form.confirm_button.text(), "Close")
            form.accept()
        form = self.press(tab, ONE, use)
        self.assertEqual(form.controls["Slots"].value(), 20)
        self.assertEqual(self.site.saves(), [])

    def test_a_mod_without_settings_says_why_and_leads_to_the_one_that_has_them(self):
        tab = self.tab((NOTHING, IN_GAME, ONE), TEXT)
        note = self.press(tab, IN_GAME, lambda _note: None)
        self.assertNotIsInstance(note, ModFieldsDialog)
        self.assertIn("1. Open its menu.\n2. Pick a color.", words(note))
        self.press(tab, NOTHING, lambda note: note.link.click() if hasattr(note, "link") else None)
        note, form = self.opened[-2:]
        self.assertEqual(note.detail.text(), "It has no settings of its own. It follows Made-up Mod.")
        self.assertEqual(note.link.text(), "Open the settings of Made-up Mod")
        self.assertEqual(form.info.workshop_id, ONE)
        for dialog in self.opened:
            self.assertNotIn("Request", " ".join(button.text() for button in dialog.findChildren(QPushButton)))

    def test_no_link_to_a_mod_that_isnt_there(self):
        tab = self.tab((NOTHING,), TEXT)
        self.assertIsNone(self.press(tab, NOTHING, lambda _note: None).link)

    def test_a_mod_nobody_described_keeps_the_request_sheet(self):
        tab = self.tab((UNKNOWN,), TEXT)
        sheet = self.press(tab, UNKNOWN, lambda _sheet: None)
        self.assertEqual(sheet.heading.text(), mods_list_settings.NOT_READY)
        self.assertEqual(sheet.confirm_button.text(), mods_list_settings.REQUEST_EASY)


def another(field, now):
    """A value the setting doesn't have now."""
    if field.type == "bool":
        return not now
    end = field.high if field.soft_high is None else field.soft_high
    return next(value for value in (field.low, end, (field.low or 0) + 1, 7) if value is not None and value != now)


class ShippedMods(WorldTab, unittest.TestCase):
    """The reviewed settings themselves."""

    BEFORE = ("[ServerSettings]\nXPMultiplier=2.0\n; a line of mine\n",
              "[/script/shootergame.shootergamemode]\nBabyMatureSpeedMultiplier=3\n")

    def setUp(self):
        app()
        mod_descriptor.forget()

    def test_every_setting_through_the_form_and_back(self):
        done, self.shows = 0, False
        for mod_id, info in mod_descriptor.described().items():
            if not info.fields:
                continue
            for field in info.fields:
                before, needs = self.BEFORE, []
                for key, value in field.depends_on:   # what it needs to count is there already
                    needs.append(next(other for other in info.fields if other.key == key))
                    before = edited_texts(before, {needs[-1].lines[0]: str(value)})
                tab = self.tab((mod_id,), *before)
                with self.subTest(mod=mod_id, key=field.key):
                    wanted = another(field, mod_form.default_value(field))

                    def put(form):
                        row = next(row for row in form.rows if row.field == field)
                        self.assertFalse(row.is_set())
                        if field.type == "bool":
                            row.control.click()
                        else:
                            row.control.setText(str(wanted))
                        form.accept()
                        self.assertEqual(form.result(), Dialog.DialogCode.Accepted, row.problem.text() + form.said.text())

                    def reset(form):
                        row = next(row for row in form.rows if row.field == field)
                        self.assertEqual({one.field.key for one in form.rows if one.is_set()},
                                         {field.key, *(need.key for need in needs)})
                        self.assertEqual(row.now(), wanted)
                        self.assertTrue(form.others.isHidden())
                        row.back.click()
                        form.accept()
                        self.assertEqual(form.result(), Dialog.DialogCode.Accepted)
                    self.press(tab, mod_id, put)
                    lines = ModLines.of_texts(*self.texts())
                    self.assertEqual({lines.last[mod_descriptor.identity(*line)] for line in field.lines},
                                     {lines.get(field)}, "every line of it")
                    if field.type == "bool":
                        self.assertEqual(lines.get(field), field.write["true" if wanted != field.invert else "false"])
                    self.press(tab, mod_id, reset)
                    self.assertEqual(self.texts(), before)
                    self.assertEqual(len(self.site.saves()), 2)
                    done += 1
                QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(done, 159)

    def test_zero_is_refused_where_primal_fear_falls_back_to_its_default(self):
        for mod_id in ("839162288", "899987403", "1315573129"):
            for field in mod_descriptor.described()[mod_id].fields:
                if field.type != "bool":
                    with self.subTest(field.key), self.assertRaises(ValueError):
                        ModLines().changes(field, 0)

    def test_the_tier_limits_are_grey_while_creature_limits_is_off(self):
        text = "[Eternal]\nDisableDinoLimits=True\n\n[EternalTierLimits]\nAlphaTier=30\n\n[TierLimits]\nAlphaTier=70\n"
        form = ModFieldsDialog(None, mod_descriptor.described()[ETERNAL], ModLines.of_texts(text), True)
        self.addCleanup(form.deleteLater)
        limit = next(row for row in form.rows if row.field.key == "AlphaTier")
        self.assertEqual(limit.note.text(), "Only counts while “Creature limits” is on.")
        self.assertEqual((limit.control.value(), limit.control.isEnabled()), (30, False))
        self.assertEqual(form.changes(), {})
        form.controls["DisableDinoLimits"].click()
        self.assertTrue(limit.control.isEnabled())
        self.assertEqual(list(form.changes()), [(mod_descriptor.GUS, "Eternal", "DisableDinoLimits")],
                         "the two that differ stay")
        limit.control.setValue(40)
        after = edited_texts((text, ""), form.changes())[0]
        self.assertEqual(after.count("AlphaTier=40"), 2)

    def test_the_21_mods_of_one_world_each_open(self):
        tab = self.tab((*THE_21, UNKNOWN), *self.BEFORE)
        shown = {mod_id: self.press(tab, mod_id, lambda _dialog: None) for mod_id in (*THE_21, UNKNOWN)}
        for mod_id in THE_21:
            info = mod_descriptor.described()[mod_id]
            self.assertEqual(isinstance(shown[mod_id], ModFieldsDialog), bool(info.fields), mod_id)
            if not info.fields:
                self.assertEqual(shown[mod_id].detail.text(), info.no_settings)
        self.assertEqual({mod_id for mod_id in THE_21 if getattr(shown[mod_id], "link", None) is not None},
                         {"1163444471", "2859421037", "3530809979"})
        self.assertEqual(shown[UNKNOWN].heading.text(), mods_list_settings.NOT_READY)
        self.assertEqual(self.site.saves(), [])


def entry(mod_id):
    from sharever_connect.mods_api import ModEntry
    return ModEntry(mod_id, f"Mod {mod_id}")


class OnAListsPage(b26.Base):
    """The made-up mods on a world profile's page: its two texts, and Save changes."""

    use_file = MadeUpFile.use

    def setUp(self):
        super().setUp()
        self.use_file()

    def test_both_texts_take_only_what_changed(self):
        from sharever_connect.mods_api import Settings
        made = self.api.save(name="Whole world", kind="world", mods=[entry(ONE), entry(TWO), entry(NOTHING)],
                             settings=Settings(TEXT, "[Loose]\na=1\n", None))
        self.view.model.load("mine")
        self.view.open_list(made)
        screen = self.view.screen

        def run(dialog):
            self.dialogs.append(dialog)
            if isinstance(dialog, ModFieldsDialog):
                dialog.controls["Slots"].setValue(7)
                dialog.controls["Names"].textEdited.emit("Rex")
            return Dialog.DialogCode.Accepted
        self.fake_exec = run
        screen.rows[ONE].mod_settings.click()
        self.assertEqual([screen.settings_card.texts[name].toPlainText() for name in ("ini", "gameIni")],
                         [TEXT.replace("Slots=20.0", "Slots=7.0"), "[Loose]\na=1\n\n[MadeUpGame]\nNames=Rex\n"])
        self.assertTrue(screen.dirty(), "Save changes shows")
        screen.rows[NOTHING].mod_settings.click()
        note = self.dialogs[-1]
        self.assertEqual(note.link.text(), "Open the settings of Made-up Mod")
        self.assertEqual(self.view.screen, screen, "no copy is made for a mod with nothing to set")

    def test_the_mods_to_choose_are_the_ones_with_a_form(self):
        self.assertEqual([info.workshop_id for info in mods_list_settings.forms()], [ONE, TWO])


class InNewWorld(q26.WorldCase):
    use_file = MadeUpFile.use

    def setUp(self):
        super().setUp()
        self.use_file()
        self.view.show_part("play")
        self.picker.set_mods(((ONE, "", True), (TWO, "", True), (NOTHING, "", True)))

    def form(self, mod_id, change):
        opened = []

        def run(dialog):
            opened.append(dialog)
            if isinstance(dialog, ModFieldsDialog):
                change(dialog)
            return Dialog.DialogCode.Accepted
        with mock.patch.object(Dialog, "exec", run):
            self.picker.row_of[mod_id].mod_settings.click()
        return opened

    def test_set_shared_counted_and_taken_out_with_the_mod(self):
        from sharever_connect.views.create_world import request_body

        def change(form):
            form.controls["Speed"].setValue(2)
            form.controls["Names"].textEdited.emit("Rex")
            form.controls["Shared"].setValue(3)
        self.form(ONE, change)
        self.assertEqual(self.view.mod_settings_card.summary.text(), "3 values in 2 mods",
                         "Speed is written into two lines and is one setting; the shared one counts once")
        self.form(TWO, lambda form: (self.assertEqual(form.controls["Shared"].value(), 3),
                                     form.controls["Shared"].setValue(8)))
        body = request_body(self.view.draft)
        self.assertEqual(body["iniOverrides"].count("Shared="), 1)
        self.assertIn("[MadeUpOld]\nSpeed=2.0", body["iniOverrides"])
        self.assertIn("[MadeUpGame]\nNames=Rex", body["gameIniOverrides"])
        self.form(ONE, lambda form: self.assertEqual(form.controls["Shared"].value(), 8))
        self.picker.remove(ONE)
        body = request_body(self.view.draft)
        self.assertIn("Shared=8", body["iniOverrides"], "the other mod uses it too")
        self.assertNotIn("Speed", body["iniOverrides"])
        self.assertNotIn("gameIniOverrides", body)

    def test_nothing_to_set_says_so_and_asks_for_nothing(self):
        (note,) = self.form(NOTHING, lambda _form: None)[:1]
        self.assertEqual(note.detail.text(), "It has no settings of its own. It follows Made-up Mod.")

    def test_reset_takes_every_line_of_one_mod_out(self):
        self.form(ONE, lambda form: (form.controls["Speed"].setValue(2), form.controls["Names"].textEdited.emit("R")))
        self.form(TWO, lambda form: form.controls["Own"].click())
        self.view.reset_mod_settings(mod_descriptor.described()[ONE])
        self.assertEqual((dict(self.view.draft.sections), self.view.draft.other), ({"SecondMod": (("Own", "True"),)}, ()))


class Sizes(unittest.TestCase):
    """The form and the note on the work areas people have."""

    SCREENS = ((1360, 900), (1093, 574), (960, 520), (780, 390))   # 1093 x 574: 1366 x 768 at 125 %

    def look(self, dialog, screen):
        for opened in (False, True) if getattr(dialog, "more", None) is not None else (False,):
            if opened:
                dialog.more.set_expanded(True)
            dialog.show()
            dialog.arrival.finish()
            for _ in range(3):
                QApplication.processEvents()
            self.assertEqual([str(problem) for problem in every_problem(dialog)], [], opened)
            self.assertLessEqual(dialog.height(), screen[1])
            self.assertLessEqual(dialog.width(), screen[0])
            for control in (dialog.confirm_button, dialog.cancel_button):
                if control is not None and not control.isHidden():
                    self.assertTrue(dialog.rect().contains(QRect(control.mapTo(dialog, QPoint(0, 0)), control.size())))
            if dialog.scroller is not None:
                self.assertEqual(dialog.scroller.horizontalScrollBar().maximum(), 0)
        dialog.close()
        dialog.deleteLater()

    def test_every_form_and_note_fits(self):
        app()
        mod_descriptor.forget()
        text = "[Eternal]\nDisableDinoLimits=True\nAVeryLongKeyNobodyKnows" + "x" * 120 + "=" + "y" * 200 + "\n"
        for screen in self.SCREENS:
            place = SimpleNamespace(availableGeometry=lambda size=screen: QRect(0, 0, *size))
            with mock.patch.object(Dialog, "screen", lambda _dialog, at=place: at, create=True), \
                    mock.patch.object(Dialog, "exec", lambda dialog, size=screen: self.look(dialog, size)):
                for mod_id in THE_21:
                    info = mod_descriptor.described()[mod_id]
                    with self.subTest(mod=info.name, screen=screen):
                        if info.fields:
                            ModFieldsDialog(None, info, ModLines.of_texts(text), False).exec()
                        else:
                            mod_form.mod_note(None, info, mod_descriptor.described()[ETERNAL], lambda: None)

    def test_it_stays_inside_connects_window(self):
        app()
        mod_descriptor.forget()
        host = QWidget()
        self.addCleanup(host.deleteLater)
        host.setGeometry(40, 40, 960, 520)
        host.show()
        form = ModFieldsDialog(host, mod_descriptor.described()[STORAGE], ModLines(), True)
        form.show()
        form.arrival.finish()
        form.more.set_expanded(True)
        QApplication.processEvents()
        self.assertLessEqual(form.height(), 520)
        self.assertTrue(host.geometry().contains(form.geometry()), (host.geometry(), form.geometry()))
        form.close()


if __name__ == "__main__":
    unittest.main()
