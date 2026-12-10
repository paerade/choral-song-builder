"""Exercise the real Qt editor with the keyboard rhythm from Thaxted."""
import os
import sys
import unittest

if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QPushButton

from choral_builder.editor import Editor
from choral_builder.model import PPQ, Project


class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.project = Project(name="Thaxted entry", numerator=3, denominator=4, pickup=PPQ)
        self.editor = Editor()
        self.editor.resize(1150, 700)
        self.editor.load_project(self.project)
        self.editor.show()
        self.app.processEvents()

    def tearDown(self):
        self.editor.close()
        self.editor.deleteLater()
        self.app.processEvents()

    def button(self, label):
        return next(b for b in self.editor.findChildren(QPushButton) if b.text() == label)

    def accept_next_dialog(self):
        def accept():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, QDialog):
                dialog.accept()
        QTimer.singleShot(0, accept)

    def test_keyboard_entry_pickup_copy_split_and_undo(self):
        keys = Qt.Key
        keypad = Qt.KeyboardModifier.KeypadModifier
        dotted = keypad | Qt.KeyboardModifier.ShiftModifier
        for key, modifier in [
            (keys.Key_4, keypad), (keys.Key_4, keypad),
            (keys.Key_3, dotted), (keys.Key_4, keypad),
            (keys.Key_4, dotted), (keys.Key_5, keypad),
        ]:
            QTest.keyClick(self.editor.staff, key, modifier)
        self.assertEqual([e.duration for e in self.project.tracks["S"]], [48, 48, 144, 48, 72, 24])
        self.assertEqual(self.project.length, self.project.pickup + self.project.bar_ticks)
        QTest.keyClick(self.editor.staff, keys.Key_Backspace)
        self.assertEqual(self.project.length, 360)
        self.editor.redo_button.click()
        self.assertEqual(self.project.length, 384)

        self.accept_next_dialog()
        self.button("Copy rhythm to…").click()
        self.assertEqual(self.project.tracks["S"], self.project.tracks["A"])
        self.assertIsNot(self.project.tracks["S"][0], self.project.tracks["A"][0])

        self.editor.voice_box.setCurrentIndex(self.editor.voice_box.findData("A"))
        self.editor.staff.selected.emit("A", 2)
        self.accept_next_dialog()
        self.button("Split…").click()
        self.assertEqual([e.duration for e in self.project.tracks["A"]], [48, 48, 72, 72, 48, 72, 24])
        self.assertEqual(self.project.tracks["S"][2].duration, 144)
        self.button("Merge with next").click()
        self.assertEqual(self.project.tracks["A"], self.project.tracks["S"])

        self.editor.voice_box.setCurrentIndex(self.editor.voice_box.findData("S"))
        self.editor.tabs.setCurrentIndex(1)
        for key in [keys.Key_C, keys.Key_D, keys.Key_E]:
            QTest.keyClick(self.editor.staff, key)
        self.assertEqual([e.pitch for e in self.project.tracks["S"][:3]], [60, 62, 64])
        self.assertIsNone(self.project.tracks["A"][0].pitch)
        self.assertFalse(self.editor.staff.grab().isNull())

    def test_insert_delete_and_form_marks(self):
        keys = Qt.Key
        staff = self.editor.staff
        for _ in range(4):
            QTest.keyClick(staff, keys.Key_3)
        staff.selected.emit("S", 1)
        self.editor.insert.click()
        QTest.keyClick(staff, keys.Key_4)   # An eighth goes in front of the second quarter.
        self.assertEqual([e.duration for e in self.project.tracks["S"]], [96, 48, 96, 96, 96])
        self.assertEqual(self.editor.index, 2)
        self.editor.insert.click()
        staff.selected.emit("S", 1)
        QTest.keyClick(staff, keys.Key_Delete)
        self.assertEqual([e.duration for e in self.project.tracks["S"]], [96, 96, 96, 96])
        QTest.keyClick(staff, keys.Key_Backspace)
        self.assertEqual(len(self.project.tracks["S"]), 5)
        self.button("Delete slot").click()
        self.assertEqual(len(self.project.tracks["S"]), 4)

        self.editor.tabs.setCurrentIndex(2)
        self.assertEqual([self.editor.chord.itemData(i) for i in range(1, self.editor.chord.count())],
                         ["I", "ii", "iii", "IV", "V", "vi", "vii°"])
        self.editor.point.setCurrentIndex(self.editor.point.findData(PPQ))
        self.button("Stanza start / clear").click()
        self.assertEqual(self.project.intro_end, PPQ)
        self.editor.hold.setValue(2.0)
        self.button("Fermata / clear").click()
        self.assertEqual(self.project.fermatas, {PPQ: 2.0})
        self.editor.undo_button.click()
        self.assertEqual(self.project.fermatas, {})
        self.editor.redo_button.click()
        self.assertEqual(self.project.fermatas, {PPQ: 2.0})
        self.assertFalse(staff.grab().isNull())


if __name__ == "__main__":
    unittest.main()
