"""Exercise the real Qt editor with the keyboard rhythm from Thaxted."""
import os
import sys
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton

from choral_builder.editor import Editor
from choral_builder.model import PPQ, Project
from choral_builder.session import Session, solve

from helpers import score, suggest


class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.open(Project(name="Thaxted entry", numerator=3, denominator=4, pickup=PPQ))

    def open(self, project):
        if hasattr(self, "editor"):
            self.editor.close()
            self.editor.deleteLater()
        self.project = project
        self.session = Session(project)
        self.editor = Editor()
        self.editor.resize(1150, 700)
        self.editor.load(self.session)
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

    def track(self, voice):
        return self.project.tracks()[voice]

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
        self.assertEqual([e.duration for e in self.project.tune], [48, 48, 144, 48, 72, 24])
        self.assertEqual(self.project.length, self.project.pickup + self.project.bar_ticks)
        QTest.keyClick(self.editor.staff, keys.Key_Backspace)
        self.assertEqual(self.project.length, 360)
        self.editor.redo_button.click()
        self.assertEqual(self.project.length, 384)

        self.accept_next_dialog()
        self.button("Copy rhythm to…").click()
        self.assertEqual(self.track("S"), self.track("A"))
        self.assertIsNot(self.track("S")[0], self.track("A")[0])

        self.editor.voice_box.setCurrentIndex(self.editor.voice_box.findData("A"))
        self.editor.staff.selected.emit("A", 2)
        self.accept_next_dialog()
        self.button("Split…").click()
        self.assertEqual([e.duration for e in self.track("A")], [48, 48, 72, 72, 48, 72, 24])
        self.assertEqual(self.track("S")[2].duration, 144)
        self.button("Merge with next").click()
        self.assertEqual(self.track("A"), self.track("S"))

        self.editor.voice_box.setCurrentIndex(self.editor.voice_box.findData("S"))
        self.editor.tabs.setCurrentIndex(1)
        for key in [keys.Key_C, keys.Key_D, keys.Key_E]:
            QTest.keyClick(self.editor.staff, key)
        self.assertEqual([e.pitch for e in self.track("S")[:3]], [60, 62, 64])
        self.assertIsNone(self.track("A")[0].pitch)
        self.assertFalse(self.editor.staff.grab().isNull())

    def test_insert_delete_and_form_marks(self):
        keys = Qt.Key
        staff = self.editor.staff
        for _ in range(4):
            QTest.keyClick(staff, keys.Key_3)
        staff.selected.emit("S", 1)
        self.editor.insert.click()
        QTest.keyClick(staff, keys.Key_4)   # An eighth goes in front of the second quarter.
        self.assertEqual([e.duration for e in self.project.tune], [96, 48, 96, 96, 96])
        self.assertEqual(self.editor.index, 2)
        self.editor.insert.click()
        staff.selected.emit("S", 1)
        QTest.keyClick(staff, keys.Key_Delete)
        self.assertEqual([e.duration for e in self.project.tune], [96, 96, 96, 96])
        QTest.keyClick(staff, keys.Key_Backspace)
        self.assertEqual(len(self.project.tune), 5)
        self.button("Delete slot").click()
        self.assertEqual(len(self.project.tune), 4)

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

    def test_durations_belong_to_the_melody_and_harmony_notes_lock(self):
        keys = Qt.Key
        staff = self.editor.staff
        for _ in range(3):
            QTest.keyClick(staff, keys.Key_3)
        staff.selected.emit("A", 0)                    # The alto has nothing yet.
        self.assertIn("no notes in this harmonization", self.editor.status.text())
        QTest.keyClick(staff, keys.Key_3)
        self.assertEqual((len(self.project.tune), self.track("A")), (3, []))
        self.assertIn("added to the melody", self.editor.status.text())
        self.editor.tabs.setCurrentIndex(1)
        QTest.keyClick(staff, keys.Key_E)
        self.assertIn("no notes", self.editor.status.text())
        self.editor.tabs.setCurrentIndex(0)
        staff.selected.emit("S", 0)
        self.accept_next_dialog()
        self.button("Copy rhythm to…").click()

        staff.selected.emit("A", 0)
        self.editor.tabs.setCurrentIndex(1)
        QTest.keyClick(staff, keys.Key_E)
        alto = self.track("A")
        self.assertEqual((alto[0].pitch, alto[0].locked, self.editor.index), (64, True, 1))
        staff.selected.emit("A", 0)
        self.assertIn("locked", self.editor.status.text())
        QTest.keyClick(staff, keys.Key_L)
        self.assertFalse(self.track("A")[0].locked)
        self.button("Lock / unlock").click()
        self.assertTrue(self.track("A")[0].locked)
        QTest.keyClick(staff, keys.Key_Delete)         # On the Pitch tab Delete clears the pitch only.
        self.assertEqual((self.track("A")[0].pitch, len(self.track("A"))), (None, 3))
        self.editor.undo_button.click()
        self.assertEqual(self.track("A")[0].pitch, 64)
        self.button("Clear pitch").click()
        self.assertIsNone(self.track("A")[0].pitch)
        staff.selected.emit("S", 0)                    # The melody takes no lock.
        self.button("Lock / unlock").click()
        self.assertIn("melody is always kept", self.editor.status.text())

        self.editor.tabs.setCurrentIndex(0)            # In insert mode a harmony slot may make room.
        staff.selected.emit("A", 1)
        self.editor.insert.click()
        QTest.keyClick(staff, keys.Key_4)
        self.assertEqual([e.duration for e in self.track("A")], [96, 48, 96, 96])
        self.assertEqual([e.duration for e in self.project.tune], [96, 48, 96, 96])
        self.assertFalse(staff.grab().isNull())

    def test_a_pending_suggestion_is_drawn_and_blocks_editing(self):
        self.open(score([72, 72, 71, 72, 74, 76, 74, 72]))
        editor, session = self.editor, self.session
        suggest(session, "generate")
        editor.refresh()
        self.assertFalse(editor.tabs.isEnabled())
        self.assertFalse(editor.undo_button.isEnabled())
        canvas = editor.staff.canvas
        self.assertEqual({voice: len(canvas.ghosts[voice]) for voice in "SATB"}, {"S": 0, "A": 8, "T": 8, "B": 8})
        self.assertEqual(len(canvas.proposed), 8)
        self.assertEqual(canvas.chords, {})            # The score itself is still the melody alone.
        self.assertFalse(editor.staff.grab().isNull())
        QTest.keyClick(editor.staff, Qt.Key.Key_3)
        self.assertEqual(len(self.project.tune), 8)
        self.assertIn("Accept or reject", editor.status.text())
        session.accept()
        editor.refresh()
        self.assertTrue(editor.tabs.isEnabled())
        self.assertEqual((sum(map(len, canvas.ghosts.values())), canvas.proposed, len(canvas.chords)), (0, {}, 8))
        # A second suggestion shows only what differs, and a pin is drawn with its label.
        session.set_pitch("A", 0, self.track("A")[0].pitch)   # Lock one note as it stands.
        session.store_chords(self.project.setting.chords, [0])
        proposal = suggest(session, "voicing")
        editor.refresh()
        ghosts = sum(len(canvas.ghosts[voice]) for voice in "ATB")
        self.assertEqual(ghosts, proposal.notes_changed)
        self.assertLess(ghosts, 24)
        self.assertEqual((canvas.proposed, canvas.pinned), ({}, {0}))
        self.assertTrue(any(g.locked for g in canvas.glyphs["A"]))
        self.assertFalse(editor.staff.grab().isNull())

    def test_setting_a_chord_asks_the_window_for_notes_when_they_have_to_change(self):
        self.open(score([72, 72, 71, 72, 74, 76, 74, 72]))
        editor, session = self.editor, self.session
        asked = []
        editor.task_requested.connect(asked.append)
        editor.tabs.setCurrentIndex(2)
        editor.point.setCurrentIndex(editor.point.findData(PPQ))
        editor.chord.setCurrentIndex(editor.chord.findData("vi"))
        self.button("Set chord point").click()        # Melody only: the chord is simply pinned.
        self.assertEqual((asked, self.project.setting.chords[PPQ], self.project.setting.pinned), ([], "vi", [PPQ]))
        self.assertIn("vi pinned", editor.point.itemText(editor.point.findData(PPQ)))
        suggest(session, "generate")
        session.accept()
        editor.refresh()
        editor.point.setCurrentIndex(editor.point.findData(4 * PPQ))
        self.assertEqual(editor.chord.currentData(), "")      # Chosen by the harmonizer: not a pin.
        before = self.project.setting.chords[4 * PPQ]
        editor.chord.setCurrentIndex(editor.chord.findData("ii"))
        self.button("Set chord point").click()        # D in the melody fits ii, the other voices do not yet.
        self.assertEqual((len(asked), asked[0].kind, self.project.setting.chords[4 * PPQ]), (1, "chord", before))
        session.offer(asked[0], solve(asked[0]))
        editor.refresh()
        self.assertEqual(editor.staff.canvas.proposed[4 * PPQ][1], True)
        session.accept()
        editor.refresh()
        self.assertEqual((self.project.setting.chords[4 * PPQ], self.project.setting.pinned), ("ii", [PPQ, 4 * PPQ]))
        self.button("Remove point").click()
        self.assertEqual(len(asked), 2)
        self.button("Suggest chord grid").click()
        self.assertEqual(self.project.setting.pinned, [PPQ, 4 * PPQ])

    def right_click(self, kind, voice, value, pick):
        """Open one of the right-click menus and choose the entry `pick` selects from its entries."""
        seen = []

        def popup(menu, where):
            entries = [a for a in menu.actions() if not a.isSeparator()]
            seen.extend(entries)
            return pick(entries) if pick else None
        self.editor._popup = popup
        self.editor._menu(kind, voice, value, QPoint(10, 10))
        return seen

    def test_right_click_menus_for_clef_chord_and_note(self):
        self.open(score([72, 72, 71, 72, 74, 76, 74, 72]))
        editor, session, project = self.editor, self.session, self.project
        canvas = editor.staff.canvas
        heard, asked = [], []
        editor.heard.connect(lambda voice, pitch: heard.append((voice, pitch)))
        editor.task_requested.connect(asked.append)

        entries = self.right_click("clef", "T", 0, lambda actions: next(a for a in actions if a.data() == "treble8"))
        self.assertEqual([(a.data(), a.isChecked()) for a in entries],
                         [("treble", False), ("treble8", False), ("bass", True)])
        self.assertEqual(project.clefs, {"T": "treble8"})
        self.assertFalse(editor.staff.grab().isNull())

        entries = self.right_click("chord", "", PPQ, lambda actions: next(a for a in actions if a.data() == "vi"))
        rated = [a for a in entries if a.data() in ("I", "ii", "iii", "IV", "V", "vi", "vii°")]
        self.assertEqual(len(rated), 7)
        self.assertTrue(all(a.isEnabled() for a in rated))            # Every chord can be chosen.
        self.assertEqual([a.text()[0] for a in rated], ["✓", "✕", "✕", "✓", "✕", "✓", "✕"])
        self.assertIn("Recommended.", rated[0].toolTip())
        self.assertIn("Not recommended. Soprano C5 is not in V", rated[4].toolTip())
        self.assertEqual((project.setting.chords[PPQ], project.setting.pinned, asked), ("vi", [PPQ], []))
        entries = self.right_click("chord", "", 0, None)
        self.assertFalse(next(a for a in entries if a.text() == "Remove this chord change").isEnabled())
        self.assertEqual(self.right_click("note", "A", 0, None), [])  # The alto has no notes yet.

        suggest(session, "generate")
        session.accept()
        editor.refresh()
        self.assertEqual(self.right_click("note", "S", 1, None), [])  # The melody has no such menu.
        entries = self.right_click("note", "A", 2, lambda actions: actions[0])
        self.assertEqual([a.text() for a in entries], ["Preview notes in chord", "Lock", "Clear pitch"])
        voice, index, tick, offered = canvas.choices
        self.assertEqual((voice, index, tick), ("A", 2, 2 * PPQ))
        self.assertEqual({pitch % 12 for pitch, _, _ in offered}, {7, 11, 2})     # The notes of V in the alto's range.
        self.assertIn("green is recommended", editor.status.text())
        self.assertFalse(editor.staff.grab().isNull())
        QTest.keyClick(editor.staff, Qt.Key.Key_Escape)
        self.assertIsNone(canvas.choices)
        before = project.setting.voices["A"][2].pitch
        self.right_click("note", "A", 2, lambda actions: actions[0])
        target = next(pitch for pitch, _, _ in canvas.choices[3] if pitch != before)
        editor.staff.picked.emit("A", 2, target)
        note = project.setting.voices["A"][2]
        self.assertEqual((note.pitch, note.locked, canvas.choices, heard), (target, True, None, [("A", target)]))
        self.right_click("note", "A", 2, lambda actions: next(a for a in actions if a.text() == "Unlock"))
        self.assertFalse(project.setting.voices["A"][2].locked)
        self.right_click("chord", "", 4 * PPQ, lambda actions: next(a for a in actions if a.data() == "ii"))
        self.assertEqual((len(asked), asked[0].kind), (1, "chord"))  # Notes have to follow: the window is asked.
        suggest(session, "voicing")
        editor.refresh()
        self.assertEqual(self.right_click("clef", "S", 0, None), [])  # No menus while a suggestion waits.
        self.assertIn("Accept or reject", editor.status.text())

    def test_dragging_and_stepping_a_note(self):
        self.open(score([72, 72, 71, 72]))
        editor, session, project = self.editor, self.session, self.project
        suggest(session, "generate")
        session.accept()
        editor.refresh()
        heard = []
        editor.heard.connect(lambda voice, pitch: heard.append((voice, pitch)))
        self.assertFalse(editor.staff.canvas.drag_enabled)
        editor.drag_box.click()
        self.assertTrue(editor.staff.canvas.drag_enabled)
        editor.staff.drag_heard.emit("A", 65)
        editor.staff.dragged.emit("A", 1, 65)
        note = project.setting.voices["A"][1]
        self.assertEqual((note.pitch, note.locked, heard, (editor.voice, editor.index)), (65, True, [("A", 65)], ("A", 1)))
        editor.tabs.setCurrentIndex(1)
        QTest.keyClick(editor.staff, Qt.Key.Key_Up, Qt.KeyboardModifier.ShiftModifier)     # A step of the key.
        self.assertEqual(project.setting.voices["A"][1].pitch, 67)
        QTest.keyClick(editor.staff, Qt.Key.Key_Down, Qt.KeyboardModifier.ControlModifier)  # A semitone.
        self.assertEqual((project.setting.voices["A"][1].pitch, heard[-1]), (66, ("A", 66)))
        QTest.keyClick(editor.staff, Qt.Key.Key_Up)                                         # Plain arrows: the entry octave.
        self.assertEqual((project.setting.voices["A"][1].pitch, editor.octave.value()), (66, 5))
        editor.undo_button.click()
        self.assertEqual(project.setting.voices["A"][1].pitch, 67)
        suggest(session, "voicing")
        editor.refresh()
        editor.staff.dragged.emit("A", 1, 60)
        self.assertEqual(project.setting.voices["A"][1].pitch, 67)
        self.assertIn("Accept or reject", editor.status.text())

    def test_moving_the_melody_asks_before_clearing_a_harmonization(self):
        self.open(score([72, 72, 71, 72]))
        suggest(self.session, "generate")
        self.session.accept()
        self.editor.refresh()
        self.editor.staff.selected.emit("T", 0)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
            self.button("Move melody here").click()
        self.assertEqual((asked.call_count, self.project.melody), (1, "S"))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.button("Move melody here").click()
        self.assertEqual((self.project.melody, self.track("S"), self.editor.melody_label.text()),
                         ("T", [], "Melody: Tenor"))
        self.editor.undo_button.click()
        self.assertEqual((self.project.melody, self.session.harmonized()), ("S", 1))


if __name__ == "__main__":
    unittest.main()
