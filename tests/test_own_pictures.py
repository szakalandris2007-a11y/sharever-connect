"""Any picture the player has works, on a mod list and in a report (26 Dec, the owner: a picture from Paint couldn't be
put on a list, and a phone's photo froze the report's window for seconds and lay on its side)."""

import base64
import os
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import (QColor, QColorSpace, QDragEnterEvent, QGuiApplication, QImage, QImageReader, QPixmap)
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from sharever_connect import list_pictures, own_pictures, reports
from sharever_connect.background import read_later
from sharever_connect.views import reports_view

RED, BLUE = QColor("#E02020"), QColor("#2030E0")
GIF = base64.b64decode("R0lGODlhAgACAIABAOAgIP///yH5BAEAAAEALAAAAAACAAIAAAIChFEAOw==")
SECRET = "taken at home"


def two_halves(width, height, form=QImage.Format.Format_RGB32):
    """Red on the left, blue on the right."""
    image = QImage(width, height, form)
    image.fill(RED)
    for x in range(width // 2, width):
        for y in range(height):
            image.setPixelColor(x, y, BLUE)
    return image


def noisy(width, height):
    return QImage(os.urandom(width * height * 4), width, height, QImage.Format.Format_RGB32).copy()


def near(one, other, by=40):
    return all(abs(a - b) <= by for a, b in zip(one.getRgb()[:3], other.getRgb()[:3]))


def turned(jpeg, orientation):
    """``jpeg`` with a phone's notes: how it was held, and words about the place."""
    words = SECRET.encode() + b"\0"
    tiff = struct.pack("<2sHI", b"II", 42, 8) + struct.pack("<H", 2)
    tiff += struct.pack("<HHII", 0x010E, 2, len(words), 8 + 2 + 24 + 4) + struct.pack("<HHIHH", 0x0112, 3, 1, orientation, 0)
    tiff += struct.pack("<I", 0) + words
    body = b"Exif\0\0" + tiff
    return jpeg[:2] + b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body + jpeg[2:]


class Files(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def saved(self, image, name, kind=None, **texts):
        for key, words in texts.items():
            image.setText(key, words)
        path = self.folder / name
        self.assertTrue(image.save(str(path), kind), name)
        return str(path)

    def raw(self, data, name):
        path = self.folder / name
        path.write_bytes(data)
        return str(path)

    def phone_photo(self, width=1200, height=900):
        """Held upright: the file lies on its side, and its left edge is the picture's top."""
        path = self.saved(two_halves(width, height), "photo.jpg")
        return self.raw(turned(Path(path).read_bytes(), 6), "phone.jpg")

    def every_kind(self):
        """{what: (file, the size it shows at or None)}; red first, then blue, in every one but the GIF."""
        formats, spaces = QImage.Format, QColorSpace.NamedColorSpace
        found = {}
        for what, form in (("grey", formats.Format_Grayscale8), ("see-through", formats.Format_ARGB32),
                           ("palette", formats.Format_Indexed8), ("deep", formats.Format_RGBA64),
                           ("one bit", formats.Format_Mono)):
            found[what] = self.saved(two_halves(300, 200).convertToFormat(form), what + ".png")
        for space in (spaces.SRgb, spaces.DisplayP3, spaces.AdobeRgb):
            for name in ("png", "jpg"):
                image = two_halves(300, 200)
                image.setColorSpace(QColorSpace(space))
                found[f"{space.name} {name}"] = self.saved(image, f"{space.name}.{name}")
        found["cmyk"] = self.saved(two_halves(300, 200).convertToFormat(formats.Format_CMYK8888), "cmyk.jpg")
        for name in ("bmp", "webp", "jfif"):
            found[name] = self.saved(two_halves(300, 200), "a." + name)
        found["a PNG named .jpg"] = self.saved(two_halves(300, 200), "wrong.jpg", "PNG")
        found["accents and spaces"] = self.saved(two_halves(300, 200), "árvíztűrő tükörfúrógép (1).JPG")
        found["one line"] = self.saved(two_halves(300, 1), "line.png")
        return found


class Kinds(Files):
    def report(self, path):
        shown, data = own_pictures.for_report(own_pictures.read(path, own_pictures.REPORT_SIDE), reports.MAX_IMAGE_BYTES)
        self.assertTrue(reports.image_ok(data))
        return shown, QImage.fromData(data), data

    def test_every_kind_of_file_goes_into_a_report_and_onto_a_list(self):
        for what, path in self.every_kind().items():
            with self.subTest(what):
                shown, made, _data = self.report(path)
                self.assertEqual(made.size(), QImageReader(path).size())
                self.assertEqual(shown.size(), made.size())
                left, right = made.pixelColor(2, 0), made.pixelColor(made.width() - 3, 0)
                if what in ("grey", "one bit"):
                    self.assertLess(left.hslSaturation(), 10)
                else:
                    self.assertTrue(near(left, RED), left.name())
                    self.assertTrue(near(right, BLUE), right.name())
                on_list = QImage.fromData(list_pictures.prepare(path))
                self.assertEqual((on_list.width(), on_list.height()), (512, 512))
        gif = self.raw(GIF, "a.gif")
        self.assertEqual(self.report(gif)[1].width(), 2)

    def test_a_phones_photo_stands_upright_and_leaves_its_notes_behind(self):
        path = self.phone_photo()
        self.assertIn(SECRET.encode(), Path(path).read_bytes())
        _shown, made, data = self.report(path)
        self.assertEqual((made.width(), made.height()), (900, 1200))
        self.assertTrue(near(made.pixelColor(450, 20), RED))
        self.assertTrue(near(made.pixelColor(450, 1180), BLUE))
        self.assertNotIn(SECRET.encode(), data)
        self.assertNotIn(b"Exif", data)
        noted = self.saved(two_halves(40, 30), "noted.png", Comment=SECRET, Description=SECRET)
        data = self.report(noted)[2]
        self.assertNotIn(SECRET.encode(), data)
        self.assertEqual(QImage.fromData(data).textKeys(), [])

    def test_a_colour_profile_is_worked_into_the_colours(self):
        image = QImage(64, 64, QImage.Format.Format_RGB32)
        image.fill(QColor(200, 60, 40))
        image.setColorSpace(QColorSpace(QColorSpace.NamedColorSpace.DisplayP3))
        path = self.saved(image, "p3.png")
        true = image.convertedToColorSpace(QColorSpace(QColorSpace.NamedColorSpace.SRgb)).pixelColor(3, 3)
        self.assertGreater(true.red(), 205, "the profile matters")
        self.assertTrue(near(self.report(path)[1].pixelColor(3, 3), true, 2))

    def test_strips_leave_no_seams(self):
        """Drawn and made smaller a few rows at a time: the same picture as in one go."""
        height = own_pictures.STRIP * 2 + 50
        image = QImage(400, height, QImage.Format.Format_RGB32)
        for y in range(height):
            for x in range(400):
                image.setPixelColor(x, y, QColor(x * 255 // 399, y * 255 // (height - 1), 90))
        self.assertEqual(own_pictures.plain(image), image)
        small = own_pictures.within(image, height * 3 // 4)
        for y in range(1, small.height() - 1):
            wanted = y * 255 / (small.height() - 1)
            self.assertLessEqual(abs(small.pixelColor(60, y).green() - wanted), 2, y)

    def test_a_large_picture_fits_and_stays_readable(self):
        data = own_pictures.for_report(noisy(3840, 2160), reports.MAX_IMAGE_BYTES)[1]
        self.assertTrue(reports.image_ok(data))
        self.assertGreater(QImage.fromData(data).width(), 1500)
        wide = own_pictures.for_report(two_halves(6000, 40), reports.MAX_IMAGE_BYTES)
        self.assertEqual((QImage.fromData(wide[1]).width(), wide[0].width()), (3840, 1920), "two screens side by side")

    def test_the_words_say_what_is_wrong(self):
        broken = Path(self.saved(noisy(60, 60), "whole.png")).read_bytes()[:40]
        for name, data in (("empty.png", b""), ("text.png", b"hello"), ("cut.png", broken),
                           ("photo.heic", b"\0\0\0\x18ftypheic" + bytes(40))):
            with self.subTest(name), self.assertRaises(ValueError) as said:
                own_pictures.read(self.raw(data, name), 512)
            self.assertEqual(str(said.exception), own_pictures.CANNOT_READ)
        with self.assertRaises(ValueError) as said:
            own_pictures.read(str(self.folder / "gone.png"), 512)
        self.assertEqual(str(said.exception), own_pictures.CANNOT_READ)
        with mock.patch.object(own_pictures, "FILE_BYTES", 10), self.assertRaises(ValueError) as said:
            own_pictures.read(self.raw(b"x" * 11, "film.png"), 512)
        self.assertEqual(str(said.exception), own_pictures.TOO_LARGE)

    def test_nothing_is_left_in_the_temp_folder(self):
        path = self.phone_photo(300, 200)
        temp = self.folder / "temp"
        temp.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(temp)):
            self.report(path)
            list_pictures.prepare(path)
        self.assertEqual(list(temp.iterdir()), [])


class Form(Files):
    """The report's form, with its pictures made ready off the UI thread as in the app."""

    def setUp(self):
        super().setUp()
        self.sent = []

        class Server:
            def send(_self, body):   # noqa: N805
                self.sent.append([base64.b64decode(data) for data in body["images"]])
                return "11111111-1111-4111-8111-111111111111"
        host = QWidget()
        host.resize(900, 800)
        self.addCleanup(host.deleteLater)
        self.model = reports.Reports(reports.ReportStore(self.folder / "r.json"), Server(), names=set())
        self.form = reports_view.ReportComposer(host, self.model, None, host, later=read_later)
        self.addCleanup(self.form.deleteLater)
        host.show()
        self.form.show()

    def wait(self, done, seconds=20):
        """Until ``done``; the longest time the window was held meanwhile."""
        end, last, held = time.monotonic() + seconds, time.perf_counter(), 0
        while not done():
            self.assertLess(time.monotonic(), end, "in time")
            self.app.processEvents()
            now = time.perf_counter()
            held, last = max(held, now - last), now
            time.sleep(0.0005)
        return held

    def ready(self):
        return not self.form.busy() and self.form.job is None

    def mime(self, *paths, image=None, text=None):
        mime = QMimeData()
        if paths:
            mime.setUrls([QUrl.fromLocalFile(path) for path in paths])
        if image is not None:
            mime.setImageData(image)
        if text is not None:
            mime.setText(text)
        return mime

    def test_files_come_in_their_order_and_go_with_send(self):
        paths = [self.saved(two_halves(20 + n, 10), f"{n}.png") for n in range(3)]
        self.form.add_files(paths)
        self.assertEqual(self.form.pictures, [], "opened off the UI thread")
        self.wait(self.ready)
        self.form.what.setPlainText("S05")
        self.form.send()
        self.assertEqual([QImage.fromData(data).width() for data in self.sent[0]], [20, 21, 22])

    def test_send_waits_for_the_pictures(self):
        self.form.what.setPlainText("S05")
        self.form.add_files([self.phone_photo()])
        self.form.send()
        self.assertEqual((self.sent, self.form.confirm_button.text(), self.form.confirm_button.isEnabled()),
                         ([], "Sending…", False))
        self.form.what.setPlainText("S05, and more")
        self.assertFalse(self.form.confirm_button.isEnabled(), "typing on doesn't open it for a second report")
        self.wait(lambda: self.sent)
        self.assertEqual(len(self.sent[0]), 1)
        self.assertEqual(self.form.result[0].status, "sent")

    def test_closed_while_it_waits_nothing_goes(self):
        self.form.what.setPlainText("S05")
        self.form.add_files([self.phone_photo(300, 200), self.phone_photo(300, 200)])
        self.form.send()
        self.form.reject()
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            self.app.processEvents()
        self.assertEqual(self.sent, [])

    def test_a_file_that_is_no_picture_says_so_and_the_others_come_in(self):
        self.form.what.setPlainText("S05")
        self.form.add_files([self.raw(b"no", "a.heic"), self.saved(two_halves(30, 20), "b.png")])
        self.form.send()
        self.wait(self.ready)
        self.assertEqual((len(self.form.pictures), self.form.error.text()), (1, own_pictures.CANNOT_READ))
        self.assertTrue(self.form.error.isVisible(), "not wiped by the one that came after it")
        self.assertEqual(self.sent, [], "the player decides whether it goes without that one")
        self.assertEqual((self.form.confirm_button.text(), self.form.confirm_button.isEnabled()), ("Send", True))

    def test_a_sixth_is_not_passed_over_in_silence(self):
        self.form.add_files([self.saved(two_halves(20, 10), f"{n}.png") for n in range(6)])
        self.assertEqual(self.form.error.text(), reports_view.TOO_MANY)
        self.wait(self.ready)
        self.assertEqual(len(self.form.draft.images), 5)
        self.assertTrue(self.form.error.isVisible())

    def test_pasted_and_dropped_on_the_words_too(self):
        """The text field has the focus when the form opens: it swallowed a pasted picture, and a dropped file became
        its path, the player's name in it."""
        clipboard = QGuiApplication.clipboard()
        self.addCleanup(clipboard.clear)
        clipboard.setMimeData(self.mime(image=two_halves(50, 40)))
        QTest.keyClick(self.form.what, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(len(self.form.pictures), 1, "there at once")
        clipboard.setMimeData(self.mime(self.saved(two_halves(20, 10), "a.png")))    # Ctrl+C on a file
        QTest.keyClick(self.form.what, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.form.what.insertFromMimeData(self.mime(self.saved(two_halves(21, 10), "b.png")))    # a drop ends here
        self.wait(self.ready)
        self.assertEqual([QImage.fromData(d).width() for d in self.form.draft.images], [50, 20, 21])
        zip_file = self.mime(self.raw(b"PK", "a.zip"))
        self.assertFalse(self.form.what.canInsertFromMimeData(zip_file))
        self.form.what.insertFromMimeData(zip_file)
        self.assertEqual(self.form.what.toPlainText(), "", "never a path")
        clipboard.setMimeData(self.mime(image=two_halves(50, 40), text="cells"))
        QTest.keyClick(self.form.what, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual((self.form.what.toPlainText(), len(self.form.pictures)), ("cells", 3), "words stay words")

    def test_a_drop_anywhere_on_the_form(self):
        for name, taken in (("a.JPG", True), ("a.webp", True), ("a.txt", False)):
            path = self.saved(two_halves(20, 10), name, "PNG")
            mime = self.mime(path)
            event = QDragEnterEvent(QPointF(5, 5).toPoint(), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                                    Qt.KeyboardModifier.NoModifier)
            event.ignore()
            self.form.dragEnterEvent(event)
            self.assertEqual(event.isAccepted(), taken, name)

    def test_taken_out_while_it_is_made_ready(self):
        self.form.add_shot(two_halves(400, 300))
        self.form.add_shot(two_halves(40, 30))
        self.form.pictures[0].remove.click()
        self.wait(self.ready)
        self.assertEqual([QImage.fromData(d).width() for d in self.form.draft.images], [40])

    def test_a_fault_of_connects_own_is_logged_and_said(self):
        with mock.patch.object(own_pictures, "plain", side_effect=AttributeError("width")), \
                self.assertLogs("sharever.own_pictures", "WARNING"):
            self.form.add_shot(two_halves(40, 30))
            self.wait(self.ready)
        self.assertEqual((self.form.pictures, self.form.error.text()), ([], own_pictures.CANNOT_READ))

    def test_larger_it_is_whole(self):
        """27 Dec, the owner's screenshot in it: both its sides were cut off, the dialog was narrower than the picture."""
        from sharever_connect.views.admin_reports import PictureView
        for width, height in ((1920, 1080), (1500, 1100), (900, 1900), (1920, 300), (377, 367), (60, 40)):
            with self.subTest(size=(width, height)):
                view = PictureView(self.form, QImage(width, height, QImage.Format.Format_RGB32))
                self.addCleanup(view.deleteLater)
                view.show()
                self.app.processEvents()
                self.assertIsNone(view.scroller, "no scroll bar beside it")
                shown = view.body.itemAt(view.body.count() - 1).widget()
                picture = shown.pixmap().deviceIndependentSize().toSize()
                self.assertAlmostEqual(picture.width() / picture.height(), width / height, delta=0.03 * width / height)
                self.assertGreaterEqual(shown.width(), picture.width())
                self.assertGreaterEqual(shown.height(), picture.height())
                self.assertEqual(shown.visibleRegion().boundingRect(), shown.rect(), "nothing of it is cut")
                screen = view.screen().availableGeometry()
                self.assertTrue(view.width() <= screen.width() and view.height() <= screen.height())
                view.hide()

    def test_the_window_goes_on_while_large_pictures_are_made_ready(self):
        """A 12-megapixel photo held it for 6.8 seconds, a 4K screenshot for two."""
        photo = self.raw(turned(Path(self.saved(noisy(4000, 3000), "n.jpg")).read_bytes(), 6), "large.jpg")
        self.form.add_files([photo])
        self.form.add_shot(QPixmap.fromImage(noisy(3840, 2160)))
        alone = threading.active_count()
        held = self.wait(self.ready, 60)
        self.assertGreater(alone, 1)
        self.assertLess(held, 0.25, "never for long")
        sizes = [QImage.fromData(data).size().toTuple() for data in self.form.draft.images]
        self.assertGreater(sizes[1][1], sizes[1][0], "upright")
        self.assertLessEqual(max(thumb.image.width() for thumb in self.form.pictures), own_pictures.SHOWN_SIDE)


if __name__ == "__main__":
    unittest.main()
