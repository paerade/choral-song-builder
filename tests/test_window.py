"""Check the main-window wiring that is absent from standalone editor tests."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if sys.platform.startswith("linux") and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox, QPushButton

from choral_builder import app as app_module
from choral_builder.app import MainWindow, NewHarmonization
from choral_builder.model import PPQ, file_version, load_project, project_to_data
from choral_builder.playback import ArrangementDialog

from helpers import V1_EXAMPLE, score

TUNE = [72, 72, 71, 72, 74, 76, 74, 72]


class WindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = MainWindow()
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.settle()
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def settle(self):
        """Let a search that runs in the background finish and report."""
        deadline = time.monotonic() + 30
        while self.window.job is not None and time.monotonic() < deadline:
            self.app.processEvents()
        self.app.processEvents()
        self.assertIsNone(self.window.job)

    def ask(self, kind):
        self.window.search(kind)
        self.settle()
        return self.window.session.proposal

    def editor_button(self, label):
        return next(b for b in self.window.editor.findChildren(QPushButton) if b.text() == label)

    def test_example_opens_on_its_first_harmonization_and_switches_between_them(self):
        window = self.window
        project = window.project
        self.assertEqual((project.active, [window.views.itemText(i) for i in range(window.views.count())]),
                         ("Classic", ["Classic", "Alternate"]))
        self.assertFalse(window.bar.isVisible())
        shown = dict(window.editor.staff.canvas.chords)
        window.views.setCurrentIndex(1)
        self.assertEqual(project.active, "Alternate")
        self.assertNotEqual(window.editor.staff.canvas.chords, shown)
        self.assertFalse(window.dirty)                 # Looking at another harmonization changes nothing.
        self.assertIs(project.tracks(project.settings["Classic"])["S"], project.tracks()["S"])

    def test_a_suggestion_waits_for_an_answer(self):
        window = self.window
        window.populate(score(TUNE), None)
        project = window.project
        self.ask("generate")
        window.accept_button.click()
        window.dirty = False
        stored = project_to_data(project)
        proposal = self.ask("voicing")
        self.assertEqual((proposal.title, project_to_data(project), window.dirty), ("Voicing 2", stored, False))
        self.assertTrue(window.bar.isVisible())
        self.assertIn("Voicing 2", window.bar_text.text())
        self.assertIn("shown in blue", window.bar_text.text())
        for button in (window.harmonize, window.alternate_voices, window.views, window.add_button):
            self.assertFalse(button.isEnabled())
        self.assertFalse(window.editor.tabs.isEnabled())
        window.next_button.click()
        self.settle()
        self.assertEqual(window.session.proposal.title, "Voicing 3")
        window.previous_button.click()
        self.settle()
        window.previous_button.click()
        self.settle()
        self.assertEqual(window.session.proposal.rank, 0)
        self.assertIn("matches the score", window.bar_text.text())
        with patch.object(QMessageBox, "information") as told:   # Export waits for the answer too.
            window.export()
        self.assertEqual(told.call_count, 1)
        window.reject_button.click()
        self.assertIsNone(window.session.proposal)
        self.assertFalse(window.bar.isVisible())
        self.assertTrue(window.harmonize.isEnabled() and window.editor.tabs.isEnabled())
        self.assertEqual((project_to_data(project), window.dirty), (stored, False))

        proposal = self.ask("progression")
        self.assertGreater(proposal.chords_changed, 0)
        window.accept_button.click()
        self.assertTrue(window.dirty)
        self.assertNotEqual(project_to_data(project), stored)
        self.assertEqual(project.setting.chords, proposal.chords)
        self.assertFalse(window.bar.isVisible())
        window.editor.undo_button.click()
        self.assertEqual(project_to_data(project), stored)

    def test_a_request_that_changes_nothing_says_so(self):
        window = self.window
        window.populate(score(TUNE), None)
        self.assertFalse(window.fill.isEnabled() and not window.session.has_gaps())
        self.ask("generate")
        window.accept_button.click()
        self.assertFalse(window.fill.isEnabled())      # Nothing left to fill.
        self.assertIsNone(self.ask("generate"))        # The same answer again is not offered.
        self.assertFalse(window.bar.isVisible())
        self.assertIn("already holds", window.statusBar().currentMessage())
        with patch.object(QMessageBox, "information") as told:
            window.search("gaps")
        self.assertIn("no gaps", told.call_args.args[2])

    def test_harmonizations_can_be_added_renamed_and_deleted(self):
        window = self.window
        project = window.project
        with patch.object(NewHarmonization, "exec", return_value=QDialog.DialogCode.Accepted):
            window.new_setting()
        self.assertEqual((list(project.settings), project.active), (["Classic", "Alternate", "Setting 3"], "Setting 3"))
        self.assertEqual(project.settings["Setting 3"].voices, project.settings["Classic"].voices)
        self.assertEqual(window.views.currentData(), "Setting 3")
        with patch.object(QInputDialog, "getText", return_value=("Festive", True)):
            window.rename_setting()
        self.assertEqual((project.active, window.views.currentText()), ("Festive", "Festive"))
        # A hand edit reaches the displayed harmonization only.
        window.editor.staff.selected.emit("A", 0)
        window.editor.tabs.setCurrentIndex(1)
        original = project.settings["Classic"].voices["A"][0].pitch
        QTest.keyClick(window.editor.staff, Qt.Key.Key_F if original % 12 != 5 else Qt.Key.Key_E)
        self.assertNotEqual(project.setting.voices["A"][0].pitch, original)
        self.assertTrue(project.setting.voices["A"][0].locked)
        self.assertEqual(project.settings["Classic"].voices["A"][0].pitch, original)
        with patch.object(QInputDialog, "getText", return_value=("Classic", True)), \
                patch.object(QMessageBox, "information") as told:
            window.rename_setting()                    # The name is taken.
        self.assertEqual((told.call_count, project.active), (1, "Festive"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "choir.choral.json"
            self.assertTrue(window.save_to(path))
            restored = load_project(path)
        self.assertEqual(project_to_data(restored), project_to_data(project))
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            window.delete_setting()
        self.assertEqual((list(project.settings), project.active), (["Classic", "Alternate"], "Alternate"))
        window.editor.undo_button.click()
        self.assertEqual(list(project.settings), ["Classic", "Alternate", "Festive"])
        self.assertEqual([window.views.itemText(i) for i in range(window.views.count())],
                         ["Classic", "Alternate", "Festive"])

    def test_a_score_from_the_earlier_version_is_upgraded_and_its_file_kept(self):
        window = self.window
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.choral.json"
            shutil.copyfile(V1_EXAMPLE, path)
            with patch.object(QMessageBox, "information") as told:
                self.assertTrue(window.open_at(path))
            self.assertEqual(told.call_count, 1)
            self.assertIn("earlier version", told.call_args.args[2])
            self.assertIn("old.choral.json.v1.bak", told.call_args.args[2])
            self.assertEqual((list(window.project.settings), window.dirty), (["Classic", "Alternate"], False))
            self.assertEqual(file_version(path), 1)    # Opening alone leaves the file as it was.
            self.assertTrue(window.save())
            backup = path.with_name("old.choral.json.v1.bak")
            self.assertEqual((file_version(path), file_version(backup)), (2, 1))
            self.assertEqual(backup.read_bytes(), V1_EXAMPLE.read_bytes())
            self.assertIn("kept as old.choral.json.v1.bak", window.statusBar().currentMessage())
            backup.write_text("mine")                  # A later save leaves the kept file alone.
            self.assertTrue(window.save())
            self.assertEqual(backup.read_text(), "mine")
            self.assertNotIn("kept as", window.statusBar().currentMessage())
            with patch.object(QMessageBox, "information") as told:
                self.assertTrue(window.open_at(path))
            self.assertEqual(told.call_count, 0)

    def test_an_existing_backup_is_preserved_on_legacy_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "second.choral.json"
            shutil.copyfile(V1_EXAMPLE, path)
            prior = Path(str(path) + ".v1.bak")
            prior.write_bytes(b"Earlier file")
            self.assertTrue(self.window.save_to(path))
            self.assertEqual(prior.read_bytes(), b"Earlier file")
            self.assertEqual(Path(str(path) + ".v1.2.bak").read_bytes(), V1_EXAMPLE.read_bytes())
            self.assertEqual(file_version(path), 2)

    def test_main_window_notifications_preserve_pitch_cursor_at_end_of_voice(self):
        project = score([None, None], name="Two notes")
        self.window.populate(project, None)
        editor = self.window.editor
        editor.tabs.setCurrentIndex(1)
        for key in (Qt.Key.Key_C, Qt.Key.Key_D, Qt.Key.Key_E):
            QTest.keyClick(editor.staff, key)
        self.assertEqual([e.pitch for e in project.tune], [60, 62])
        self.assertEqual(editor.index, 2)
        self.assertTrue(self.window.dirty)

    def test_checks_window_lists_findings_and_follows_what_is_shown(self):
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
        window.views.setCurrentIndex(1)                # The list follows the displayed harmonization,
        self.assertIn("Alternate:", dialog.summary.text())
        self.ask("voicing")                            # and a suggestion while one is pending.
        self.assertIn("Alternate with the suggestion", dialog.summary.text())
        window.reject_button.click()
        self.assertIn("Alternate:", dialog.summary.text())
        dialog.reject()

    def test_out_of_range_melody_asks_before_harmonizing(self):
        self.window.populate(score((60, 59, 60, 62), name="Low"), None)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as asked:
            self.window.search("generate")
        self.assertEqual(asked.call_count, 1)
        self.assertIn("Soprano B3 lies below", asked.call_args.args[2])
        self.assertIsNone(self.window.job)
        self.assertIsNone(self.window.session.proposal)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as asked:
            self.assertIsNotNone(self.ask("generate"))
            self.window.reject_button.click()
            self.assertIsNotNone(self.ask("generate"))  # Asked once; later requests go straight through.
        self.assertEqual(asked.call_count, 1)

    def test_a_chord_set_in_the_editor_becomes_a_suggestion_or_a_pin(self):
        window = self.window
        window.populate(score(TUNE), None)
        self.ask("generate")
        window.accept_button.click()
        project, editor = window.project, window.editor
        notes = project_to_data(project)["settings"][0]["voices"]
        editor.tabs.setCurrentIndex(2)
        editor.point.setCurrentIndex(editor.point.findData(PPQ))
        editor.chord.setCurrentIndex(editor.chord.findData("vi"))
        self.editor_button("Set chord point").click()
        self.settle()
        proposal = window.session.proposal
        self.assertEqual((proposal.kind, proposal.chords[PPQ], project.setting.chords[PPQ]), ("chord", "vi", "I"))
        self.assertIn("vi at m. 1", window.bar_text.text())
        window.accept_button.click()
        self.assertEqual((project.setting.chords[PPQ], project.setting.pinned), ("vi", [PPQ]))
        # If no notes can be found, the pin still stands, the notes stay, and the window says so.
        notes = project_to_data(project)["settings"][0]["voices"]
        editor.point.setCurrentIndex(editor.point.findData(2 * PPQ))
        editor.chord.setCurrentIndex(editor.chord.findData("iii"))
        with patch.object(QMessageBox, "information") as told, \
                patch.object(app_module, "solve", side_effect=ValueError("No notes fit here.")):
            self.editor_button("Set chord point").click()
            self.settle()
        self.assertEqual(told.call_count, 1)
        self.assertIn("No notes fit here.", told.call_args.args[2])
        self.assertIn("pinned as you chose", told.call_args.args[2])
        self.assertIsNone(window.session.proposal)
        self.assertEqual((project.setting.chords[2 * PPQ], project.setting.pinned), ("iii", [PPQ, 2 * PPQ]))
        self.assertEqual(project_to_data(project)["settings"][0]["voices"], notes)

    def test_export_dialog_reads_and_extends_the_saved_order(self):
        dialog = ArrangementDialog(self.window.project, None, self.window)
        self.assertEqual(dialog.intro.currentData(), "last_phrase")
        self.assertEqual(dialog.intro_setting.currentData(), "Classic")
        self.assertEqual(dialog._settings()["stanzas"], [
            {"setting": "Classic", "refrains": 1}, {"setting": "Alternate", "refrains": 1}])
        self.assertTrue(dialog.table.isColumnHidden(2))   # The example has no refrain.
        dialog.count.setValue(3)
        self.assertEqual(dialog._settings()["stanzas"][2], {"setting": "Classic", "refrains": 1})
        self.assertEqual(dialog._compile().duration, (8 + 3 * 16) * PPQ)
        box = dialog.table.cellWidget(2, 1)
        self.assertEqual([box.itemText(i) for i in range(box.count())], ["Melody only", "Classic", "Alternate"])
        box.setCurrentIndex(0)
        melody_only = dialog._compile()
        self.assertEqual(dialog._settings()["stanzas"][2]["setting"], None)
        self.assertLess(len(melody_only.notes), len(ArrangementDialog(self.window.project, None, self.window)
                                                    ._compile().notes) * 3 // 2)
        dialog.reject()


if __name__ == "__main__":
    unittest.main()
