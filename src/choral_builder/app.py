"""Desktop application and coordination of editing, harmony and performance."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys

from PySide6.QtCore import Qt, QSignalBlocker, QThread, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
    QLabel, QMainWindow, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from .audit import describe, range_findings
from .checks import ChecksDialog
from .editor import Editor
from .harmony import generate, next_alternative
from .model import Project, load_project, location, note_name, parse_pitch, save_project
from .playback import ArrangementDialog, Auditioner
from .setup_dialog import NewProject, suggested_file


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


def light_palette():
    """One light palette for every widget, whichever colour scheme Windows is using."""
    palette = QPalette(QColor("#ffffff"), QColor("#f5f5f1"))
    roles = QPalette.ColorRole
    for role, colour in (
        (roles.WindowText, "#202d33"), (roles.Text, "#202d33"), (roles.ButtonText, "#202d33"),
        (roles.Base, "#ffffff"), (roles.AlternateBase, "#f0f4f1"), (roles.PlaceholderText, "#74827c"),
        (roles.ToolTipBase, "#1e3630"), (roles.ToolTipText, "#ffffff"),
        (roles.Highlight, "#266453"), (roles.HighlightedText, "#ffffff"), (roles.Link, "#176856"),
    ):
        palette.setColor(role, QColor(colour))
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#74827c"))
    return palette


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
                # Each request moves one rank on from the displayed setting and
                # returns to the preferred one after the last.
                result = next_alternative(self.project, self.current,
                                          voicing=self.operation == "voicing")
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
        self.checks = None
        self.range_accepted = set()
        self.project = Project("Untitled")
        self.last_dir = Path.home() / "Documents"
        if not self.last_dir.is_dir():
            self.last_dir = Path.home()
        self._make_window()
        self.player = Auditioner(self)
        self.player.error.connect(self.audio_error)
        self.editor.changed.connect(self.source_edited)
        self.editor.source_requested.connect(self.show_source)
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
        self.editor = Editor()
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
        self.check = self.btn("Check displayed score", self.run_checks,
                              "List range, voice-leading and chord issues in the score on screen")
        for button in (self.harmonize, self.alternate_voices, self.alternate_chords, self.revise, self.keep,
                       self.check):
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
        side.addWidget(self.btn("Play selected phrase", self.play_phrase))
        side.addWidget(self.btn("Stop", lambda: self.player.stop()))
        side.addStretch(1)
        side.addWidget(self.btn("Arrange / export MIDI…", self.export, primary=True))
        splitter.addWidget(self.side)
        splitter.setCollapsible(0, False)
        splitter.setCollapsible(1, False)
        splitter.setStretchFactor(0, 1)
        splitter.setSizes([1060, 230])
        outer.addWidget(splitter)
        self.statusBar().setSizeGripEnabled(False)

    def populate(self, project, path):
        self.player.stop()
        self.project, self.path = project, path
        self.current = self.candidate = None
        self.dirty = False
        self.range_accepted = set()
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
        if kind == "source":
            self.current = None
        elif kind == "saved":
            self.current = self.project.variants[name]
        else:
            self.current = self.candidate
        if self.editor.variant is not self.current:
            self.editor.show_variant(self.current)
        self.update_controls()
        if self.checks is not None and self.checks.isVisible():
            self.refresh_checks()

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
            text = "Saved version. Choose Source score to edit the tune."
        else:
            text = "Entered pitches stay fixed during generation."
        self.detail.setText(text)

    def source_edited(self):
        self.player.stop()
        self.dirty = True
        self.candidate = None
        self.refresh_views()
        self.refresh_title()

    def run_checks(self):
        if self.checks is None:
            self.checks = ChecksDialog(self)
            self.checks.located.connect(self.editor.select_tick)
        self.refresh_checks()
        self.checks.show()
        self.checks.raise_()
        self.checks.activateWindow()

    def refresh_checks(self):
        shown = self.current
        self.checks.show_findings(
            self.project, (shown or self.project).tracks,
            shown.chords if shown else self.project.chords,
            "Unsaved suggestion" if shown is not None and shown is self.candidate
            else (shown.name if shown else "Source score"))

    def confirm_ranges(self):
        """Ask once about entered notes outside a voice's range, then let later searches through."""
        found = range_findings(self.project, self.project.tracks)
        fresh = [f for f in found if (f.voices, f.tick, f.message) not in self.range_accepted]
        if not fresh:
            return True
        lines = "\n".join(describe(self.project, f) for f in fresh[:8])
        if len(fresh) > 8:
            lines += f"\n… and {len(fresh) - 8} more."
        answer = QMessageBox.question(
            self, "Notes outside the recommended range",
            f"{lines}\n\nHarmonize anyway? The other voices have less room near these notes.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
        if answer != QMessageBox.StandardButton.Yes:
            return False
        self.range_accepted.update((f.voices, f.tick, f.message) for f in found)
        return True

    def search(self, operation):
        if self.job or (operation != "generate" and self.current is None):
            return
        if not self.confirm_ranges():
            return
        self.player.stop()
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
        self.statusBar().showMessage(f"{variant.name} ready. Play it or save a named version.")

    def suggestion_failed(self, message):
        self.statusBar().showMessage("The selected constraints need review.")
        QMessageBox.information(self, "Harmonization", message)

    def job_finished(self):
        self.job.deleteLater()
        self.job = None
        self.centralWidget().setEnabled(True)
        self.menuBar().setEnabled(True)
        self.update_controls()

    def edit_voicing_pitch(self):
        if self.current is None:
            return
        voice, index = self.editor.voice, self.editor.index
        line = self.current.tracks[voice]
        if index >= len(line) or line[index].rest:
            QMessageBox.information(self, "Edit selected pitch", "Select a sounding note on one of the generated staves.")
            return
        while index > 0 and line[index].tie:
            index -= 1
        stop = index + 1
        while stop < len(line) and line[stop].tie:
            stop += 1
        entered = self.project.tracks[voice]
        if voice == self.project.melody or any(e.pitch is not None for e in entered[index:stop]):
            QMessageBox.information(self, "Entered pitch", "This pitch comes from your input. Choose Edit source to change it.")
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
        variant = deepcopy(self.current)
        for event in variant.tracks[voice][index:stop]:
            event.pitch = pitch
            event.spelling = value.strip()[0].upper() + value.strip()[1:]
        variant.name = "Manual setting"
        self.candidate = variant
        self.refresh_views(("candidate", ""))
        self.statusBar().showMessage("Pitch changed. The chord labels are retained. Save a named version to keep this edit.")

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
        self.player.play(self.project, self.current)

    def play_phrase(self):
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
        self.player.stop()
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
            self.player.stop()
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
            "The included readme.md covers Windows setup, editor shortcuts and both Allen R-230 routing presets.")

    def closeEvent(self, event):
        if self.job:
            self.statusBar().showMessage("Finishing the current search before closing.")
            event.ignore()
        elif self.leave_project():
            self.player.stop()
            event.accept()
        else:
            event.ignore()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Choral Song Builder")
    app.setStyle("Fusion")
    # The score and the stylesheet are drawn for a light background. Ask Qt for
    # its light scheme where it can be asked (6.8 and later), and set a light
    # palette either way so nothing inherits dark-mode colours.
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):
        hints.setColorScheme(Qt.ColorScheme.Light)
    app.setPalette(light_palette())
    app.setStyleSheet(STYLE)
    window = MainWindow(sys.argv[1] if len(sys.argv) > 1 else None)
    screen = window.screen().availableGeometry()
    window.resize(min(window.width(), screen.width() - 30), min(window.height(), screen.height() - 50))
    window.show()
    return app.exec()
