"""Qt shortcut recording, mode conflicts and per-user persistence."""

import json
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

from choral_builder.shortcuts import STORAGE_KEY, ShortcutDialog, Shortcuts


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
        self.assertEqual(restored.wheel_action(wheel(mod.ShiftModifier), "form"), "whole")
        self.assertIsNone(restored.wheel_action(wheel(mod.ControlModifier), "pitch"))
        self.assertIsNone(restored.wheel_action(wheel(mod.ShiftModifier), "preview"))
        self.assertIn("Shift+Wheel down", restored.label("whole_up"))
        self.assertEqual(restored.key_action(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F8, mod.NoModifier),
                                             "rhythm"), "whole_up")

    def test_scope_conflict_reassignment_and_cancel(self):
        p = self.dialog.preferences
        self.assertTrue(p.reserved("whole_up", "Ctrl+S"))
        self.assertTrue(p.reserved("whole_up", "C"))
        self.assertFalse(p.reserved("merge", "C"))
        self.assertTrue(p.reserved("merge", "R"))
        self.assertEqual(p.conflicts("voicing", "S"), ["split"])
        self.assertFalse(p.conflicts("next", "S"))
        for fixed in ("Del", "Shift+Del", "L", "Shift+L"):
            self.assertTrue(p.reserved("progression", fixed))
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
            self.assertEqual(p.key_action(event, "preview"), "chord")
        dotted = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, mod.KeypadModifier | mod.ShiftModifier)
        self.assertIsNone(p.key_action(dotted, "rhythm"))

    def test_suggestion_shortcuts_and_protection(self):
        mods, key = Qt.KeyboardModifier, Qt.Key

        def command(mode, k, modifiers=mods.NoModifier):
            return self.original.key_action(QKeyEvent(QEvent.Type.KeyPress, k, modifiers), mode)

        for k, modifier, action in (
            (key.Key_PageUp, mods.NoModifier, "previous"), (key.Key_PageDown, mods.NoModifier, "next"),
            (key.Key_Return, mods.ControlModifier, "accept"), (key.Key_Backspace, mods.ControlModifier, "reject"),
        ):
            self.assertEqual(command("preview", k, modifier), action)
            self.assertIsNone(command("pitch", k, modifier))
        self.assertEqual(command("preview", key.Key_F7), "check")
        self.assertEqual(command("preview", key.Key_3, mods.ControlModifier), "voice_T")
        for k, modifier in ((key.Key_Up, mods.ControlModifier), (key.Key_T, mods.NoModifier),
                            (key.Key_P, mods.NoModifier), (key.Key_H, mods.ControlModifier)):
            self.assertIsNone(command("preview", k, modifier))
        for mode in ("pitch", "form", "rhythm"):
            self.assertEqual(command(mode, key.Key_P), "progression")
            self.assertEqual(command(mode, key.Key_Up, mods.ControlModifier), "whole_up")
            self.assertEqual(command(mode, key.Key_Up, mods.AltModifier), "half_up")
            self.assertEqual(command(mode, key.Key_H, mods.ControlModifier | mods.ShiftModifier), "gaps")

    def test_upgrade_prefers_saved_bindings_to_new_defaults(self):
        # A v0.2 profile might already use F7. It must not activate two commands.
        self.store.setValue(STORAGE_KEY, json.dumps({
            "keys": {"half_up": "F7", "half_down": "L", "voicing": "S", "chord": ""},
            "feedback": "chord", "wheels": {"scale": "Shift+Wheel"},
        }))
        restored = Shortcuts.load(self.store)
        self.assertEqual(restored.keys["half_up"], "F7")
        self.assertEqual(restored.keys["check"], "")
        self.assertEqual(restored.keys["half_down"], "Alt+Down")
        self.assertEqual(restored.keys["chord"], "")
        self.assertEqual(restored.keys["voicing"], "S")
        self.assertEqual(restored.keys["split"], "")
        self.assertEqual(restored.wheels["scale"], "Shift+Wheel")
        self.assertEqual(restored.feedback, "chord")
        self.assertEqual(restored.keys["accept"], "Ctrl+Enter")
        restored.save(self.store)
        self.assertEqual(Shortcuts.load(self.store), restored)


if __name__ == "__main__":
    unittest.main()
