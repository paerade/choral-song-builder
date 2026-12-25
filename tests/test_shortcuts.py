"""Qt shortcut recording, mode conflicts and per-user persistence."""

import os
from pathlib import Path
import sys
import tempfile
import unittest

if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, Qt, QTimer
from PySide6.QtGui import QKeyEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from choral_builder.shortcuts import ShortcutDialog, Shortcuts


def wheel(modifiers, delta=120, pixels=0, phase=Qt.ScrollPhase.ScrollUpdate):
    return QWheelEvent(QPointF(5, 5), QPointF(10, 10), QPoint(0, pixels), QPoint(0, delta),
                       Qt.MouseButton.NoButton, modifiers, phase, False)


class ShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = QSettings(str(Path(folder.name) / "test.ini"), QSettings.Format.IniFormat)
        self.original = Shortcuts()
        self.dialog = ShortcutDialog(self.original, store=self.store)
        self.addCleanup(self.dialog.close)
        self.dialog.show()
        self.app.processEvents()

    def test_record_keyboard_wheel_and_persist_only_on_apply(self):
        d = self.dialog
        mod = Qt.KeyboardModifier
        d.search.setText("Whole step up")
        QTimer.singleShot(0, lambda: QTest.keyClick(self.app.activeModalWidget(), Qt.Key.Key_F8))
        d.record.click()
        self.assertEqual(d.preferences.keys["whole_up"], "F8")
        d.search.setText("whole step · wheel")
        QTimer.singleShot(0, lambda: self.app.sendEvent(self.app.activeModalWidget(), wheel(mod.ShiftModifier)))
        d.record.click()
        d.reverse.setChecked(True)
        d.group.setChecked(False)
        d.feedback.setCurrentIndex(d.feedback.findData("chord"))
        d.sensitivity.setCurrentIndex(d.sensitivity.findData(240))
        self.assertEqual(d.preferences.wheels["whole"], "Shift+Wheel")
        self.assertEqual(self.original, Shortcuts.load(self.store))
        d.accept()
        restored = Shortcuts.load(self.store)
        self.assertEqual(restored, d.preferences)
        self.assertNotEqual(self.original, restored)
        self.assertEqual(restored.wheel_action(wheel(mod.ShiftModifier), "variant"), "whole")
        self.assertIsNone(restored.wheel_action(wheel(mod.ControlModifier), "variant"))
        self.assertEqual(restored.key_action(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F8, mod.NoModifier),
                                             "rhythm"), "whole_up")

    def test_scope_conflict_reassignment_and_cancel(self):
        p = self.dialog.preferences
        self.assertTrue(p.reserved("whole_up", "Ctrl+S"))
        self.assertTrue(p.reserved("whole_up", "C"))
        self.assertFalse(p.reserved("merge", "C"))
        self.assertTrue(p.reserved("merge", "R"))
        self.assertFalse(p.conflicts("voicing", "S"))
        self.assertEqual(p.conflicts("half", "Ctrl+Wheel"), ["whole"])
        self.dialog.search.setText("Half step up")
        self.dialog._assign("Ctrl+O")
        self.assertEqual(p.keys["half_up"], "Alt+Up")

        def reassign():
            box = self.app.activeModalWidget()
            next(b for b in box.buttons() if b.text() == "Reassign").click()

        QTimer.singleShot(0, reassign)
        self.dialog._assign("Ctrl+Up")
        self.assertEqual(p.keys["whole_up"], "")
        self.assertEqual(p.keys["half_up"], "Ctrl+Up")
        self.dialog.reject()
        self.assertEqual(Shortcuts.load(self.store), self.original)

    def test_wheel_strip_and_shortcut_normalization(self):
        mod = Qt.KeyboardModifier
        p = self.dialog.preferences
        self.dialog.tabs.setCurrentIndex(1)
        for expected in (64, 66):
            self.app.sendEvent(self.dialog.strip, wheel(mod.ControlModifier, 60))
            self.assertEqual(self.dialog.strip.pitch, expected)
        self.dialog.reverse.setChecked(True)
        self.app.sendEvent(self.dialog.strip, wheel(mod.AltModifier))
        self.assertEqual(self.dialog.strip.pitch, 65)
        self.app.sendEvent(self.dialog.strip, wheel(mod.AltModifier, delta=0, pixels=40))
        self.assertEqual(self.dialog.strip.pitch, 64)
        self.app.sendEvent(self.dialog.strip, wheel(mod.AltModifier, phase=Qt.ScrollPhase.ScrollMomentum))
        self.assertEqual(self.dialog.strip.pitch, 64)
        self.assertIsNone(p.wheel_action(wheel(mod.ControlModifier | mod.AltModifier), "pitch"))
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            event = QKeyEvent(QEvent.Type.KeyPress, key, mod.KeypadModifier)
            self.assertEqual(p.key_action(event, "variant"), "chord")
        dotted = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, mod.KeypadModifier | mod.ShiftModifier)
        self.assertIsNone(p.key_action(dotted, "rhythm"))


if __name__ == "__main__":
    unittest.main()
