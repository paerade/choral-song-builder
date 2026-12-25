"""Desktop application and coordination of editing, harmony and performance."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys

from PySide6.QtCore import Qt, QSignalBlocker, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
    QLabel, QMainWindow, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from .editor import MANUAL_NAME, Editor
from .harmony import generate
from .model import Project, load_project, location, note_name, parse_pitch, save_project
from .playback import ArrangementDialog, Auditioner
from .setup_dialog import NewProject, suggested_file
from .shortcuts import ShortcutDialog, Shortcuts


PROJECT_FILTER = "Choral score (*.choral.json);;JSON files (*.json)"
DEMO_FILE = Path(__file__).with_name("data") / "morning_response.choral.json"

STYLE = """
QMainWindow, QDialog, QWidget#workspace { background: #f5f5f1; }
QWidget { color: #202d33; font-size: 13px; }
QMenuBar, QMenu, QStatusBar { background: #f5f5f1; }
QMenuBar::item:selected, QMenu::item:selected { background: #d6e8e5; color: #152d2a; }
QLabel#projectTitle { font-size: 25px; font-weight: 700; }
QLabel#sectionTitle { font-size: 17px; font-weight: 700; }
QLabel#muted { color: #4c5e63; }
QFrame#side { background: #ffffff; border: 1px solid #d0d8d5; border-radius: 7px; }
QPushButton { background: #ffffff; border: 1px solid #aebeb9; border-radius: 5px;
              padding: 5px 9px; min-height: 16px; }
QPushButton:hover { background: #e7f1ed; border-color: #637f77; }
QPushButton:pressed, QPushButton:checked { background: #cce3d9; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border: 2px solid #397868; }
QPushButton#primary { color: #ffffff; background: #216456; border: 1px solid #175246; font-weight: 600; }
QPushButton#primary:hover { background: #307c69; }
QPushButton:disabled, QPushButton#primary:disabled { background: #efefeb; color: #74827c; border-color: #ced6d0; }
QComboBox, QLineEdit, QSpinBox, QDoubleSpinBox { background: #ffffff; color: #202d33;
    selection-background-color: #266453; selection-color: #ffffff; padding: 3px 4px; min-height: 19px; }
QComboBox QAbstractItemView, QListWidget, QTableWidget, QTextEdit, QPlainTextEdit { background: #fff; color: #202d33;
    selection-background-color: #266453; selection-color: #fff; }
QToolTip { background: #1e3630; color: #fff; padding: 5px; }
QGroupBox { font-weight: 600; border: 1px solid #cbd5ce; border-radius: 5px; margin-top: 8px; padding-top: 6px; }
QGroupBox::title { subcontrol-origin: margin; left: 7px; }
QStatusBar { color: #405750; }
"""


class HarmonyJob(QThread):
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, project, operation, current, parent):
        super().__init__(parent)
        self.project = deepcopy(project)
        self.project.variants.clear()
        self.operation = operation
        self.current = current

    def run(self):
        try:
            if self.operation == "generate":
                result = generate(self.project)
            else:
                voicing = self.operation == "voicing"
                chords = self.current.chords if voicing else None
                # Alternate between the preferred solution and a different one, even
                # when the user starts from an already-saved alternative.
                def matches(candidate):
                    return (candidate.tracks == self.current.tracks if voicing
                            else candidate.chords == self.current.chords)
                preferred = generate(self.project, fixed_chords=chords)
                result = (generate(self.project, fixed_chords=chords, alternative=1)
                          if matches(preferred) else preferred)
            self.ready.emit(result)
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)


class MainWindow(QMainWindow):
    def __init__(self, project_path=None):
        super().__init__()
        self.resize(1370, 880)
        self.path = None
        self.dirty = False
        self.candidate = None
        self.job = None
        self.current = None
        self.project = Project("Untitled")
        self.last_dir = Path.home() / "Documents"
        if not self.last_dir.is_dir():
            self.last_dir = Path.home()
        self._make_window()
        self._apply_preferences(Shortcuts.load())
        self.player = Auditioner(self)
        self.player.error.connect(self.audio_error)
        self.player.preview_error.connect(lambda message: self.statusBar().showMessage(message, 5000))
        self.feedback_timer = QTimer(self)
        self.feedback_timer.setSingleShot(True)
        self.feedback_timer.setInterval(115)
        self.feedback_timer.timeout.connect(self.play_feedback)
        self.editor.changed.connect(self.source_edited)
        self.editor.source_requested.connect(self.show_source)
        self.editor.command_requested.connect(self.score_command)
        self.editor.variant_edited.connect(self.variant_edited)
        self.editor.pitch_changed.connect(self.queue_feedback)
        self.populate(self.project, None)
        if project_path:
            if not self.open_at(Path(project_path)):
                self.open_demo()
        else:
            self.open_demo()

    def action(self, menu, label, command, shortcut=None):
        action = QAction(label, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(command)
        menu.addAction(action)
        return action

    def btn(self, label, fn, tip=None, primary=False):
        button = QPushButton(label)
        button.clicked.connect(fn)
        if tip:
            button.setToolTip(tip)
        if primary:
            button.setObjectName("primary")
        return button

    def _make_window(self):
        file_menu = self.menuBar().addMenu("&File")
        self.action(file_menu, "&New score…", self.new_score, "Ctrl+N")
        self.action(file_menu, "&Open…", self.open_dialog, "Ctrl+O")
        self.action(file_menu, "Open example score", self.open_demo)
        file_menu.addSeparator()
        self.action(file_menu, "&Save", self.save, "Ctrl+S")
        self.action(file_menu, "Save &as…", self.save_as, "Ctrl+Shift+S")
        file_menu.addSeparator()
        self.action(file_menu, "Arrange and export MIDI…", self.export)
        self.action(file_menu, "Quit", self.close)
        edit_menu = self.menuBar().addMenu("&Edit")
        # Editor owns keyboard undo/redo, so these menu actions simply forward.
        self.action(edit_menu, "Undo score edit", lambda: self.editor.undo())
        self.action(edit_menu, "Redo score edit", lambda: self.editor.redo())
        self.action(edit_menu, "Tempo…", self.set_tempo)
        settings = self.menuBar().addMenu("&Settings")
        self.action(settings, "Keyboard && Mouse…", self.edit_preferences, "Ctrl+,")
        help_menu = self.menuBar().addMenu("&Help")
        self.action(help_menu, "Quick start", self.help)

        area = QWidget()
        area.setObjectName("workspace")
        self.setCentralWidget(area)
        outer = QVBoxLayout(area)
        outer.setContentsMargins(12, 8, 12, 6)
        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("projectTitle")
        self.meta = QLabel()
        self.meta.setObjectName("muted")
        head.addWidget(self.title)
        head.addSpacing(5)
        head.addWidget(self.meta)
        head.addStretch()
        head.addWidget(self.btn("New…", self.new_score))
        head.addWidget(self.btn("Open…", self.open_dialog))
        head.addWidget(self.btn("Save", self.save))
        outer.addLayout(head)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.editor = Editor(allow_variant_edit=self.allow_variant_edit)
        splitter.addWidget(self.editor)
        self.side = QFrame()
        self.side.setObjectName("side")
        self.side.setMinimumWidth(205)
        self.side.setMaximumWidth(300)
        side = QVBoxLayout(self.side)
        side.setContentsMargins(12, 15, 12, 13)
        side.setSpacing(7)
        heading = QLabel("Harmonization")
        heading.setObjectName("sectionTitle")
        side.addWidget(heading)
        side.addWidget(QLabel("Displayed score"))
        self.views = QComboBox()
        self.views.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.views.setMinimumContentsLength(12)
        self.views.currentIndexChanged.connect(self.change_view)
        side.addWidget(self.views)
        self.harmonize = self.btn("Generate SATB", lambda: self.search("generate"),
                                  "Suggest chords and voice all four parts", True)
        self.alternate_voices = self.btn("Alternate voicing", lambda: self.search("voicing"),
                                         "Hear another distribution over the displayed chords")
        self.alternate_chords = self.btn("Alternate progression", lambda: self.search("progression"),
                                         "Try a different sequence of chords")
        self.revise = self.btn("Edit selected pitch…", self.edit_voicing_pitch,
                               "Change a generated pitch in a new editable suggestion")
        self.keep = self.btn("Save named version…", self.keep_candidate)
        for button in (self.harmonize, self.alternate_voices, self.alternate_chords, self.revise, self.keep):
            side.addWidget(button)
        self.detail = QLabel()
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        side.addWidget(self.detail)
        side.addSpacing(15)
        listen = QLabel("Playback")
        listen.setObjectName("sectionTitle")
        side.addWidget(listen)
        side.addWidget(self.btn("Play score", self.play_all))
        self.phrase = self.btn("Play selected phrase", self.play_phrase)
        side.addWidget(self.phrase)
        previews = QHBoxLayout()
        self.note = self.btn("Hear note", lambda: self.score_command("note"))
        self.chord = self.btn("Hear chord", lambda: self.score_command("chord"))
        previews.addWidget(self.note)
        previews.addWidget(self.chord)
        side.addLayout(previews)
        side.addWidget(self.btn("Stop", self.stop_playback))
        side.addStretch(1)
        self.export_button = self.btn("Arrange / export MIDI…", self.export, primary=True)
        side.addWidget(self.export_button)
        splitter.addWidget(self.side)
        splitter.setCollapsible(0, False)
        splitter.setCollapsible(1, False)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([1060, 230])
        outer.addWidget(splitter)
        self.statusBar().setSizeGripEnabled(False)

    def _apply_preferences(self, preferences):
        self.editor.end_wheel()
        self.editor.preferences = preferences
        for button, action in ((self.phrase, "phrase"), (self.note, "note"), (self.chord, "chord"),
                               (self.harmonize, "generate"), (self.alternate_voices, "voicing"),
                               (self.alternate_chords, "progression"), (self.export_button, "export")):
            shortcut = preferences.label(action)
            button.setToolTip(f"{button.text()}  ·  {shortcut}" if shortcut else button.text())
        whole = preferences.label("whole_up")
        half = preferences.label("half_up")
        self.editor.staff.setToolTip(
            f"Raise a whole step: {whole or 'unassigned'}\n"
            f"Raise a half step: {half or 'unassigned'}\n"
            "Customize in Settings → Keyboard & Mouse."
        )

    def edit_preferences(self):
        self.stop_playback()
        dialog = ShortcutDialog(self.editor.preferences, self)
        if dialog.exec():
            self._apply_preferences(dialog.preferences)
            self.statusBar().showMessage("Keyboard and mouse settings saved for all projects.", 5000)
        dialog.deleteLater()
        self.activateWindow()
        self.editor.staff.setFocus()

    def score_command(self, action):
        if self.job:
            return
        self.feedback_timer.stop()
        if action == "play":
            if self.player.playing and not self.player.previewing:
                self.stop_playback()
                return
            tick = self.editor.selected_tick()
            if self.editor.index >= len((self.current or self.project).tracks[self.editor.voice]):
                tick = 0
            self.player.play(self.project, self.current, tick)
        elif action == "phrase":
            self.play_phrase()
        elif action in ("note", "chord"):
            self.player.audition(self.project, self.current, self.editor.voice,
                                 self.editor.selected_tick(), action)
            self.editor.staff.setFocus()
        elif action in ("generate", "voicing", "progression"):
            if action == "generate" or self.alternate_voices.isEnabled():
                self.search(action)
        elif action == "export":
            self.export()

    def queue_feedback(self, voice, tick):
        if self.editor.preferences.feedback != "off":
            self.feedback_target = voice, tick
            self.feedback_timer.start()

    def play_feedback(self):
        voice, tick = self.feedback_target
        self.player.audition(self.project, self.current, voice, tick,
                             self.editor.preferences.feedback)

    def stop_playback(self):
        self.feedback_timer.stop()
        self.player.stop()

    def populate(self, project, path):
        self.stop_playback()
        self.project, self.path = project, path
        self.current = self.candidate = None
        self.dirty = False
        if path:
            self.last_dir = path.parent
        self.editor.load_project(project)
        self.refresh_views()
        self.refresh_title()

    def refresh_title(self):
        p = self.project
        self.setWindowTitle(f"{'*' if self.dirty else ''}{p.name} — Choral Song Builder")
        self.title.setText(p.name)
        beats = {48:"eighth", 96:"quarter", 144:"dotted quarter", 192:"half", 288:"dotted half"}
        self.meta.setText(f"{p.tonic} {p.mode}  ·  {p.numerator}/{p.denominator}  ·  {p.tempo:g} BPM ({beats.get(p.beat_ticks, 'beat')})")

    def refresh_views(self, target=("source", "")):
        blocker = QSignalBlocker(self.views)
        self.views.clear()
        self.views.addItem("Source score", ("source", ""))
        for name in self.project.variants:
            self.views.addItem(name, ("saved", name))
        if self.candidate:
            self.views.addItem("Unsaved suggestion", ("candidate", ""))
        index = next((i for i in range(self.views.count()) if self.views.itemData(i) == target), 0)
        self.views.setCurrentIndex(index)
        del blocker
        self.change_view()

    def show_source(self):
        self.views.setCurrentIndex(0)

    def change_view(self, *_):
        if not self.views.count():
            return
        kind, name = self.views.currentData()
        previous = self.current
        if kind == "source":
            self.current = None
        elif kind == "saved":
            self.current = self.project.variants[name]
        else:
            self.current = self.candidate
        if self.current is not previous:
            self.stop_playback()
        if self.editor.variant is not self.current:
            self.editor.show_variant(self.current)
            self.editor.staff.setFocus()
        self.update_controls()

    def update_controls(self):
        busy = self.job is not None
        current = self.current
        stale = current is not None and current.source != self.project.fingerprint()
        self.harmonize.setEnabled(not busy)
        self.alternate_chords.setEnabled(bool(current) and not stale and not busy)
        self.alternate_voices.setEnabled(bool(current) and not stale and not busy)
        self.revise.setEnabled(bool(current) and not stale and not busy)
        self.keep.setEnabled(self.candidate is not None and current is self.candidate and not busy)
        if busy:
            text = "Finding a four-part setting…"
        elif stale:
            text = "Saved from an earlier score revision. Generate a fresh setting for export."
        elif current is self.candidate and current is not None:
            text = "Audition this suggestion, then save it by name to use it in a stanza."
        elif current:
            text = "Adjust a generated note to create a working copy. Use Edit source for the melody."
        else:
            text = "Entered pitches stay fixed during generation."
        self.detail.setText(text)

    def source_edited(self):
        self.stop_playback()
        self.dirty = True
        # Let the user return to a hand-edited working copy, even after
        # revising the source. The usual source-revision checks still apply.
        if self.candidate is not None and self.candidate.name != MANUAL_NAME:
            self.candidate = None
        self.refresh_views()
        self.refresh_title()

    def allow_variant_edit(self):
        return self.current is self.candidate or self.confirm_replace_manual()

    def confirm_replace_manual(self):
        if self.candidate is None or self.candidate.name != MANUAL_NAME:
            return True
        return QMessageBox.question(
            self, "Keep your working copy?",
            "This will replace your unsaved pitch edits. Choose Cancel to return to "
            "Unsaved suggestion and save a named version first.",
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        ) == QMessageBox.StandardButton.Discard

    def variant_edited(self, variant):
        self.stop_playback()
        if self.project.variants.get(variant.name) is variant:
            self.candidate = None
            self.refresh_views(("saved", variant.name))
            self.statusBar().showMessage("Restored the saved version.", 4000)
        else:
            self.candidate = variant
            self.refresh_views(("candidate", ""))
            self.statusBar().showMessage("Working copy. Save a named version to keep your changes.")

    def search(self, operation):
        if self.job or (operation != "generate" and self.current is None):
            return
        if not self.confirm_replace_manual():
            return
        self.stop_playback()
        job = HarmonyJob(self.project, operation, self.current, self)
        self.job = job
        self.centralWidget().setEnabled(False)
        self.menuBar().setEnabled(False)
        self.statusBar().showMessage("Finding a four-part setting…")
        job.ready.connect(self.suggestion_ready)
        job.failed.connect(self.suggestion_failed)
        job.finished.connect(self.job_finished)
        self.update_controls()
        job.start()

    def suggestion_ready(self, variant):
        self.candidate = variant
        self.refresh_views(("candidate", ""))
        self.statusBar().showMessage("Suggestion ready. Play it or save a named version.")

    def suggestion_failed(self, message):
        self.statusBar().showMessage("The selected constraints need review.")
        QMessageBox.information(self, "Harmonization", message)

    def job_finished(self):
        self.job.deleteLater()
        self.job = None
        self.centralWidget().setEnabled(True)
        self.menuBar().setEnabled(True)
        self.update_controls()
        self.editor.staff.setFocus()

    def edit_voicing_pitch(self):
        if self.current is None:
            return
        voice = self.editor.voice
        line = self.current.tracks[voice]
        try:
            index, stop = self.editor.editable_chain()
        except ValueError as exc:
            QMessageBox.information(self, "Edit selected pitch", str(exc))
            return
        tick = sum(event.duration for event in line[:index])
        spelling = line[index].spelling or note_name(line[index].pitch, self.project.tonic, self.project.mode)
        value, ok = QInputDialog.getText(self, "Edit generated pitch",
            f"{voice}  ·  {location(self.project, tick)}\nConcert pitch, including octave", text=spelling)
        if not ok or value.strip() == spelling:
            return
        try:
            pitch = parse_pitch(value)
        except ValueError as exc:
            QMessageBox.information(self, "Pitch spelling", str(exc))
            return
        if not self.allow_variant_edit():
            return
        variant = deepcopy(self.current)
        for event in variant.tracks[voice][index:stop]:
            event.pitch = pitch
            event.spelling = value.strip()[0].upper() + value.strip()[1:]
        self.editor.commit_variant(variant)

    def keep_candidate(self):
        if self.candidate is None:
            return
        proposed = f"Setting {len(self.project.variants) + 1}"
        name, ok = QInputDialog.getText(self, "Save harmonization", "Version name", text=proposed)
        if not ok or not name.strip():
            return
        name = name.strip()
        if name in self.project.variants:
            if QMessageBox.question(self, "Replace version?", f"Replace the saved version “{name}”?") != QMessageBox.StandardButton.Yes:
                return
        self.project.variants[name] = replace(self.candidate, name=name)
        self.candidate = None
        self.dirty = True
        self.refresh_views(("saved", name))
        self.refresh_title()
        self.statusBar().showMessage("Named version stored in the score. Save the project to keep this change.")

    def audio_error(self, message):
        self.statusBar().showMessage(message)
        QMessageBox.information(self, "Audio preview", message)

    def play_all(self):
        self.feedback_timer.stop()
        self.player.play(self.project, self.current)

    def play_phrase(self):
        self.feedback_timer.stop()
        if self.current and self.current.source != self.project.fingerprint():
            self.statusBar().showMessage("Playing the saved version in full. The current score has different phrase markers.")
            return self.play_all()
        start = self.editor.selected_tick()
        length = (max(sum(e.duration for e in line) for line in self.current.tracks.values())
                  if self.current else self.project.length)
        if not length:
            return self.play_all()
        start = min(max(0, start), length - 1)
        markers = [t for t in self.project.phrases if t < length]
        first = max((t for t in markers if t <= start), default=0)
        end = min((t for t in markers if t > start), default=length)
        self.player.play(self.project, self.current, first, end)

    def export(self):
        self.stop_playback()
        before = deepcopy(self.project.arrangement)
        dialog = ArrangementDialog(self.project, self.last_dir, self)
        if dialog.exec():
            if self.project.arrangement != before:
                self.dirty = True
                self.refresh_title()
            if dialog.exported_path:
                self.statusBar().showMessage(f"MIDI exported to {dialog.exported_path}")

    def set_tempo(self):
        # Tempo edits do not invalidate the note/chord content of a saved version.
        tempo, ok = QInputDialog.getDouble(self, "Tempo", "Beats per minute", self.project.tempo, 20, 320, 1)
        if ok and tempo != self.project.tempo:
            self.stop_playback()
            self.project.tempo = tempo
            self.dirty = True
            self.refresh_title()

    def save_to(self, path):
        try:
            save_project(self.project, path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not save score", str(exc))
            return False
        self.path = Path(path)
        self.last_dir = self.path.parent
        self.dirty = False
        self.refresh_title()
        message = f"Saved {self.path.name}."
        if self.candidate is not None:
            message += " Choose Save named version to keep the unnamed suggestion in the project."
        self.statusBar().showMessage(message)
        return True

    def save(self):
        return self.save_to(self.path) if self.path else self.save_as()

    def save_as(self):
        start = self.path or self.last_dir / suggested_file(self.project.name)
        name, _ = QFileDialog.getSaveFileName(self, "Save score as", str(start), PROJECT_FILTER)
        if not name:
            return False
        path = Path(name)
        if not path.suffix:
            path = path.with_name(path.name + ".choral.json")
            if path.exists() and QMessageBox.question(self, "Replace file?", f"Replace {path.name}?") != QMessageBox.StandardButton.Yes:
                return False
        return self.save_to(path)

    def leave_project(self):
        if self.candidate is not None:
            answer = QMessageBox.question(self, "Unsaved suggestion",
                "Discard the unnamed suggestion and continue? Choose No to give it a name first.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return False
        if not self.dirty:
            return True
        answer = QMessageBox.question(self, "Save score?", f"Save changes to {self.project.name}?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save)
        return answer == QMessageBox.StandardButton.Discard or (answer == QMessageBox.StandardButton.Save and self.save())

    def new_score(self):
        if not self.leave_project():
            return
        dialog = NewProject(self.last_dir, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            save_project(dialog.project, dialog.path)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "Could not create score", str(exc))
            return
        self.populate(dialog.project, dialog.path)
        self.statusBar().showMessage("Choose a duration or use the numeric keypad to begin your rhythm.")

    def open_at(self, path):
        try:
            project = load_project(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not open score", str(exc))
            return False
        self.populate(project, path)
        return True

    def open_dialog(self):
        name, _ = QFileDialog.getOpenFileName(self, "Open score", str(self.last_dir), PROJECT_FILTER)
        if name and self.leave_project():
            self.open_at(Path(name))

    def open_demo(self):
        if not self.leave_project():
            return
        self.populate(load_project(DEMO_FILE), None)
        if self.project.variants:
            self.refresh_views(("saved", next(iter(self.project.variants))))
        self.statusBar().showMessage("Example score. Play a phrase, try another voicing, or choose New for a blank score.")

    def help(self):
        QMessageBox.information(self, "Quick start",
            "Choose File → New for a blank SATB project. Enter a rhythm on the melody staff, copy it "
            "to the desired parts, then fill the melody pitches. Select a slot to edit it or mark a phrase.\n\n"
            "Generate SATB suggests chords and fills open voice slots. Audition alternatives and save "
            "your favorites by name. Arrange / export MIDI assigns versions to the intro and stanzas.\n\n"
            "Select a note, then use the pitch shortcuts shown under Settings → Keyboard & Mouse (Ctrl+,). "
            "Each sweep can be undone with Ctrl+Z.\n\n"
            "The included readme.md covers Windows setup, editor shortcuts and both Allen R-230 routing presets.")

    def closeEvent(self, event):
        if self.job:
            self.statusBar().showMessage("Finishing the current search before closing.")
            event.ignore()
        elif self.leave_project():
            self.stop_playback()
            event.accept()
        else:
            event.ignore()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Choral Song Builder")
    app.setStyle("Fusion")
    # Use a light native palette for controls, menus and dialogs under dark desktop themes.
    palette = app.style().standardPalette()
    app.setPalette(palette)
    app.setStyleSheet(STYLE)
    window = MainWindow(sys.argv[1] if len(sys.argv) > 1 else None)
    screen = window.screen().availableGeometry()
    window.resize(min(window.width(), screen.width() - 30), min(window.height(), screen.height() - 50))
    window.show()
    return app.exec()
