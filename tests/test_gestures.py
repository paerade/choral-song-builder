"""Drive real keyboard, wheel and focus events through the whole window."""

import os
import sys
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from choral_builder.app import MainWindow
from choral_builder.model import Event, PPQ, Project
from choral_builder.shortcuts import ShortcutDialog, Shortcuts

K = Qt.Key
M = Qt.KeyboardModifier
CTRL, ALT, SHIFT = M.ControlModifier, M.AltModifier, M.ShiftModifier


class GestureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        with patch.object(Shortcuts, "load", return_value=Shortcuts(feedback="off")):
            self.window = MainWindow()
        self.editor = self.window.editor
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.candidate = None
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def key(self, key, modifiers=M.NoModifier):
        QTest.keyClick(self.editor.staff, key, modifiers)

    def wheel(self, modifiers, delta=120, phase=Qt.ScrollPhase.NoScrollPhase):
        event = QWheelEvent(QPointF(260, 200), QPointF(260, 200), QPoint(), QPoint(0, delta),
                            Qt.MouseButton.NoButton, modifiers, phase, False)
        self.app.sendEvent(self.editor.staff.canvas, event)

    def test_saved_setting_edit_and_grouped_undo(self):
        w, e = self.window, self.editor
        original = w.current
        e.staff.selected.emit("S", 0)
        self.wheel(CTRL)
        self.assertIn("Edit source", e.status.text())
        self.assertIsNone(w.candidate)
        canvas = e.staff.canvas
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, M.NoModifier,
                         QPoint(round(canvas.coords[PPQ]), canvas.first_top + canvas.row_gap + 24))
        self.assertEqual((e.voice, e.index), ("A", 1))
        self.wheel(CTRL, 40)
        self.assertIsNone(w.candidate)
        self.wheel(CTRL, 80)
        self.wheel(CTRL)
        self.wheel(CTRL, phase=Qt.ScrollPhase.ScrollMomentum)
        self.assertEqual(original.tracks["A"][1].pitch, 60)
        self.assertEqual(w.current.tracks["A"][1].pitch, 64)
        self.key(K.Key_Z, CTRL)
        self.assertIs(w.current, original)
        self.assertIsNone(w.candidate)
        self.key(K.Key_Y, CTRL)
        self.assertEqual(w.current.tracks["A"][1].pitch, 64)
        self.wheel(ALT, -120)
        self.assertEqual(w.current.tracks["A"][1].pitch, 63)
        self.key(K.Key_Z, CTRL)
        self.assertEqual(w.current.tracks["A"][1].pitch, 64)

    def test_sustained_slot_keeps_time_when_changing_parts_and_previewing(self):
        p = Project("Hold")
        p.tracks["S"] = [Event(PPQ, 67), Event(PPQ, 69)]
        p.tracks["A"] = [Event(2 * PPQ, 60)]
        self.window.populate(p, None)
        self.editor.staff.selected.emit("S", 1)
        self.key(K.Key_2, CTRL)
        self.assertEqual((self.editor.voice, self.editor.index, self.editor.selected_tick()), ("A", 0, PPQ))
        with patch.object(self.window.player, "audition") as hear:
            self.key(K.Key_Return)
            hear.assert_called_once_with(p, None, "A", PPQ, "chord")
            self.key(K.Key_Enter, SHIFT)
            hear.assert_called_with(p, None, "A", PPQ, "note")
        self.key(K.Key_1, CTRL)
        self.assertEqual((self.editor.voice, self.editor.index), ("S", 1))

    def test_alt_release_does_not_steal_focus_between_wheel_edits(self):
        e = self.editor
        e.staff.selected.emit("A", 1)
        for pitch in (61, 62):
            QTest.keyPress(e.staff, K.Key_Alt)
            self.wheel(ALT)
            QTest.keyRelease(e.staff, K.Key_Alt)
            self.app.processEvents()
            self.assertTrue(e.staff.hasFocus())
            self.assertEqual(self.window.current.tracks["A"][1].pitch, pitch)
        self.key(K.Key_Z, CTRL)
        self.assertEqual(self.window.current.tracks["A"][1].pitch, 61)

    def test_apply_settings_returns_wheel_focus_to_score(self):
        def apply_dialog():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, ShortcutDialog):
                dialog.reverse.setChecked(True)
                dialog.accept()
            elif dialog:
                dialog.reject()

        self.editor.staff.selected.emit("A", 1)
        with patch.object(Shortcuts, "save") as save:
            QTimer.singleShot(0, apply_dialog)
            self.key(K.Key_Comma, CTRL)
            self.app.processEvents()
            save.assert_called_once()
        self.assertTrue(self.editor.staff.hasFocus())
        self.wheel(CTRL)
        self.assertEqual(self.window.current.tracks["A"][1].pitch, 58)

    def test_ties_focus_and_unassigned_modifiers(self):
        e = self.editor
        p = Project("Tied notes")
        p.tracks["S"] = [Event(PPQ, 64), Event(PPQ, 64, tie=True), Event(PPQ, rest=True)]
        self.window.populate(p, None)
        self.key(K.Key_F3)
        e.staff.selected.emit("S", 1)
        e.pitch_text.setFocus()
        self.app.processEvents()
        self.wheel(CTRL)
        QTest.keyClicks(e.pitch_text, "A3")
        self.assertEqual(e.pitch_text.text(), "A3")
        e.staff.setFocus()
        self.wheel(M.NoModifier)
        self.wheel(CTRL | ALT)
        self.assertFalse(self.window.dirty)
        self.wheel(ALT)
        self.assertEqual([n.pitch for n in p.tracks["S"]], [65, 65, None])
        self.key(K.Key_Z, CTRL)
        self.assertEqual([n.pitch for n in p.tracks["S"]], [64, 64, None])
        self.key(K.Key_Right)
        self.wheel(CTRL)
        self.assertIsNone(p.tracks["S"][2].pitch)
        self.assertFalse(e.undo_button.isEnabled())

    def test_keyboard_entry_and_preferences(self):
        e = self.editor
        p = Project("Two slots")
        p.tracks["S"] = [Event(PPQ), Event(PPQ)]
        self.window.populate(p, None)
        self.key(K.Key_F3)
        self.key(K.Key_E)
        self.assertEqual(e.index, 1)
        self.key(K.Key_F6)
        self.assertEqual(e.index, 0)
        self.key(K.Key_Up, SHIFT)
        self.assertEqual(p.tracks["S"][0].pitch, 65)
        prefs = Shortcuts(reverse=True, group=False, feedback="off")
        prefs.keys["scale_up"] = "F8"
        prefs.wheels["whole"] = "Shift+Wheel"
        self.window._apply_preferences(prefs)
        self.key(K.Key_Up, SHIFT)
        self.assertEqual(e.octave.value(), 4)
        self.key(K.Key_F8)
        self.assertEqual(p.tracks["S"][0].pitch, 67)
        self.wheel(CTRL)
        self.wheel(SHIFT)
        self.wheel(SHIFT)
        self.assertEqual(p.tracks["S"][0].pitch, 63)
        self.key(K.Key_Z, CTRL)
        self.assertEqual(p.tracks["S"][0].pitch, 65)
        self.key(K.Key_Up, CTRL | SHIFT)
        self.assertEqual(p.tracks["S"][0].pitch, 77)
        self.key(K.Key_Right, SHIFT)
        self.assertEqual(e.index, 1)

    def test_manual_copy_survives_browsing_and_cancelled_replacement(self):
        w = self.window
        self.editor.staff.selected.emit("A", 1)
        self.key(K.Key_Up, CTRL)
        manual = w.candidate
        self.assertIsNotNone(manual)
        self.key(K.Key_F3)
        self.assertIsNone(w.current)
        self.editor.staff.selected.emit("S", 1)
        self.key(K.Key_Down, ALT)
        self.assertIs(w.candidate, manual)
        self.key(K.Key_Z, CTRL)
        w.views.setCurrentIndex(1)
        self.editor.staff.selected.emit("A", 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel) as ask:
            self.wheel(ALT)
            self.key(K.Key_H, CTRL)
            self.assertEqual(ask.call_count, 2)
        self.assertIs(w.candidate, manual)
        self.assertEqual(w.current.name, "Classic")
        self.assertIsNone(w.job)

    def test_automatic_feedback_uses_last_change_and_stops_on_view_change(self):
        w = self.window
        w.editor.preferences.feedback = "chord"
        w.editor.staff.selected.emit("A", 1)
        with patch.object(w.player, "audition") as hear:
            self.wheel(CTRL)
            self.wheel(ALT, -120)
            self.assertTrue(w.feedback_timer.isActive())
            QTest.qWait(180)
            hear.assert_called_once_with(w.project, w.current, "A", PPQ, "chord")
            self.wheel(CTRL)
            self.key(K.Key_F2)
            self.assertFalse(w.feedback_timer.isActive())


if __name__ == "__main__":
    unittest.main()
