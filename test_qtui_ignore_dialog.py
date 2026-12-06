"""Tests for the "Don't sync" confirm window (Explorer's right-click menu), the window's polling for
it, and `DriveSync.exe --ignore`. Offscreen Qt, temporary folders only.
Run:  python -m unittest test_qtui_ignore_dialog -v
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ignore_picker as ip

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QLabel, QPushButton
except ImportError:  # pragma: no cover
    QApplication = None

if QApplication is not None:
    from qtui.ignore_dialog import IgnoreDialog
    from test_qtui import dispose, fake_app

ITEMS = [ip.Item("D:\\EBC\\proj\\build", Path("D:\\EBC\\proj\\.driveignore"), "/build/"),
         ip.Item("D:\\EBC\\proj\\<img src=x>.txt", Path("D:\\EBC\\proj\\.driveignore"), "/<img src=x>.txt"),
         ip.Item("C:\\Other\\x.txt", reason=ip.NOT_SYNCED)]


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qapp = QApplication.instance() or QApplication([])

    def texts(self, d):
        return [w.text() for w in d.findChildren(QLabel)]

    def test_lists_lines_and_reasons(self):
        d = IgnoreDialog(ITEMS)
        t = self.texts(d)
        self.assertIn("Stop syncing 2 items? Each gets a line in the .driveignore file next to it.", t)
        self.assertIn("adds  /build/", t)
        self.assertIn(ip.NOT_SYNCED, t)
        self.assertIn(ip.DRIVE_NOTE, t)
        self.assertEqual(sorted(b.text() for b in d.findChildren(QPushButton)), ["Add", "Cancel"])
        dispose(d)

    def test_names_are_plain_text(self):
        d = IgnoreDialog(ITEMS)
        for w in d.findChildren(QLabel):
            self.assertEqual(w.textFormat(), Qt.TextFormat.PlainText, w.text())
        dispose(d)

    def test_nothing_to_add_has_only_ok(self):
        d = IgnoreDialog(ITEMS[2:])
        self.assertIn("Nothing to add.", self.texts(d))
        self.assertEqual([b.text() for b in d.findChildren(QPushButton)], ["OK"])
        self.assertNotIn(ip.DRIVE_NOTE, self.texts(d))
        dispose(d)


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class PollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qapp = QApplication.instance() or QApplication([])

    def window(self, items, answer):
        from qtui.main_window import MainWindow
        app = fake_app()
        app.take_ignore_requests.side_effect = [items, None]
        w = MainWindow(app)
        with mock.patch("qtui.main_window.IgnoreDialog.ask", return_value=answer) as ask:
            w.poll()
            w.poll()
        dispose(w)
        return app, ask

    def test_add_writes_the_rules(self):
        app, ask = self.window(ITEMS, True)
        self.assertEqual(ask.call_count, 1)
        app.add_ignore_rules.assert_called_once_with(ITEMS)

    def test_cancel_writes_nothing(self):
        app, ask = self.window(ITEMS, False)
        app.add_ignore_rules.assert_not_called()


class StartTests(unittest.TestCase):
    """DriveSync.exe --ignore <path>: leaves the path for the running copy and exits."""

    def test_second_copy_leaves_request_and_exits(self):
        import tray_app
        with tempfile.TemporaryDirectory() as d:
            box = Path(d) / "req"
            with mock.patch.object(tray_app, "IGNORE_REQUESTS", box), \
                    mock.patch.object(tray_app, "SHOW_FLAG", Path(d) / ".show"), \
                    mock.patch.object(tray_app, "single_instance", return_value=False), \
                    mock.patch.object(tray_app, "App") as app_cls, \
                    mock.patch("sys.argv", ["DriveSync.exe", "--ignore", "D:\\EBC\\a b.txt"]):
                self.assertEqual(tray_app.main(), 0)
            app_cls.assert_not_called()
            self.assertFalse((Path(d) / ".show").exists())          # doesn't pop the main window up
            self.assertEqual(ip.take_requests(box, quiet=0, now=lambda: 1e12), ["D:\\EBC\\a b.txt"])

    def test_first_copy_starts_in_the_tray(self):
        import tray_app
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(tray_app, "IGNORE_REQUESTS", Path(d) / "req"), \
                    mock.patch.object(tray_app, "single_instance", return_value=True), \
                    mock.patch.object(tray_app, "App") as app_cls, \
                    mock.patch.object(tray_app.logs, "setup"), \
                    mock.patch.object(tray_app.logs, "install_crash_hooks"), \
                    mock.patch.object(tray_app, "RUN_MARKER"), \
                    mock.patch.object(tray_app, "SHOW_FLAG", Path(d) / ".show"), \
                    mock.patch("sys.argv", ["DriveSync.exe", "--ignore", "D:\\EBC\\x"]):
                tray_app.main()
            app_cls.assert_called_once_with(start_hidden=True)


class TextTests(unittest.TestCase):
    def test_tk_text(self):
        t = ip.as_text(ITEMS)
        self.assertTrue(t.startswith("Stop syncing 2 items?"))
        self.assertIn("build:  adds /build/", t)
        self.assertIn("x.txt:  " + ip.NOT_SYNCED, t)
        self.assertTrue(t.endswith(ip.DRIVE_NOTE))


if __name__ == "__main__":
    unittest.main()
