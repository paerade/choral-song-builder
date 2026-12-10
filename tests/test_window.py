"""Check the main-window wiring that is absent from standalone editor tests."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog

from choral_builder.app import MainWindow
from choral_builder.model import Event, PPQ, Project, load_project


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.candidate = None
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_name_and_reopen_a_hand_edited_variant_without_overwriting_original(self):
        window = self.window
        self.assertEqual(window.current.name, "Classic")
        window.editor._from_staff("A", 0)
        original = window.current.tracks["A"][0].pitch
        value = "F4" if original != 65 else "E4"
        with patch.object(QInputDialog, "getText", return_value=(value, True)):
            window.edit_voicing_pitch()
        self.assertNotEqual(window.candidate.tracks["A"][0].pitch, original)
        self.assertEqual(window.project.variants["Classic"].tracks["A"][0].pitch, original)
        with patch.object(QInputDialog, "getText", return_value=("Choir copy", True)):
            window.keep_candidate()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "choir.choral.json"
            self.assertTrue(window.save_to(path))
            restored = load_project(path)
            self.assertEqual(restored.variants["Choir copy"].tracks["A"], window.current.tracks["A"])

    def test_main_window_notifications_preserve_pitch_cursor_at_end_of_voice(self):
        project = Project("Two notes")
        project.tracks["S"] = [Event(PPQ), Event(PPQ)]
        self.window.populate(project, None)
        editor = self.window.editor
        editor.tabs.setCurrentIndex(1)
        for key in (Qt.Key.Key_C, Qt.Key.Key_D, Qt.Key.Key_E):
            QTest.keyClick(editor.staff, key)
        self.assertEqual([e.pitch for e in project.tracks["S"]], [60, 62])
        self.assertEqual(editor.index, 2)


if __name__ == "__main__":
    unittest.main()
