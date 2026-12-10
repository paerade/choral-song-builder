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
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox

from choral_builder.app import MainWindow
from choral_builder.model import Event, PPQ, Project, load_project
from choral_builder.playback import ArrangementDialog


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

    def test_checks_window_lists_findings_and_selects_their_place(self):
        window = self.window
        window.run_checks()
        dialog = window.checks
        self.assertTrue(dialog.isVisible())
        self.assertIn("Classic", dialog.summary.text())
        self.assertGreater(dialog.list.count(), 0)
        last = dialog.list.count() - 1
        voice, tick = dialog._places[last]
        dialog.list.itemClicked.emit(dialog.list.item(last))
        self.assertEqual(window.editor.voice, voice)
        self.assertEqual(window.editor.selected_tick(), tick)
        window.views.setCurrentIndex(0)   # The list follows the displayed score.
        self.assertIn("Source score", dialog.summary.text())
        dialog.reject()

    def test_out_of_range_melody_asks_before_harmonizing(self):
        project = Project("Low")
        project.tracks["S"] = [Event(PPQ, pitch) for pitch in (60, 59, 60, 62)]
        self.window.populate(project, None)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
            self.window.search("generate")
        self.assertEqual(asked.call_count, 1)
        self.assertIn("Soprano B3 lies below", asked.call_args.args[2])
        self.assertIsNone(self.window.job)
        self.assertIsNone(self.window.candidate)

    def test_export_dialog_reads_and_extends_the_saved_order(self):
        dialog = ArrangementDialog(self.window.project, None, self.window)
        self.assertEqual(dialog.intro.currentData(), "last_phrase")
        self.assertEqual(dialog._settings()["stanzas"], [
            {"variant": "Classic", "refrains": 1}, {"variant": "Alternate", "refrains": 1}])
        self.assertTrue(dialog.table.isColumnHidden(2))   # The example has no refrain.
        dialog.count.setValue(3)
        self.assertEqual(len(dialog._settings()["stanzas"]), 3)
        self.assertEqual(dialog._compile().duration, (8 + 3 * 16) * PPQ)
        dialog.reject()


if __name__ == "__main__":
    unittest.main()
