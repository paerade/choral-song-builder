"""Desktop application and coordination of editing, harmony and performance."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import shutil
import sys

from PySide6.QtCore import Qt, QSignalBlocker, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QSplitter, QStackedWidget,
    QVBoxLayout, QWidget,
)

from .audit import describe, range_findings
from .checks import ChecksDialog
from .editor import Editor
from .model import SCHEMA_VERSION, Project, file_version, load_project, read_project, save_project, unused_name
from .performance import compile_note
from .playback import ArrangementDialog, Auditioner
from .session import Refused, Session, solve
from .setup_dialog import NewProject, suggested_file
from .shortcuts import ShortcutDialog, Shortcuts
from . import __version__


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
QFrame#suggestion { background: #eaf1fd; border: 1px solid #7da2e6; border-radius: 7px; }
QFrame#suggestion QLabel { color: #173f8f; font-weight: 600; }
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
    """One search, worked out away from the window so it stays responsive."""
    ready = Signal(object)
    failed = Signal(str)

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task

    def run(self):
        try:
            self.ready.emit(solve(self.task))
        except Exception as exc:
            self.failed.emit(str(exc) or type(exc).__name__)


class NewHarmonization(QDialog):
    """Name a new harmonization and say whether it starts from the displayed one."""

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New harmonization")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Name"))
        self.name = QLineEdit(unused_name(project, f"Setting {len(project.settings) + 1}"))
        layout.addWidget(self.name)
        self.copy = QCheckBox(f"Start from a copy of “{project.active}”")
        self.copy.setChecked(any(project.setting.voices.values()) or bool(project.setting.chords))
        layout.addWidget(self.copy)
        hint = QLabel("Unticked, the new harmonization has the melody alone. Every harmonization shares the "
                      "one melody, with its phrases, sections and fermatas.")
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


class MainWindow(QMainWindow):
    def __init__(self, project_path=None):
        super().__init__()
        self.resize(1370, 880)
        self.path = None
        self.dirty = False
        self.job = None
        self.checks = None
        self.range_accepted = set()
        self.session = Session(Project("Untitled"))
        self.last_dir = Path.home() / "Documents"
        if not self.last_dir.is_dir():
            self.last_dir = Path.home()
        self._make_window()
        self._apply_preferences(Shortcuts.load())
        self.player = Auditioner(self)
        self.player.error.connect(self.audio_error)
        self.player.preview_error.connect(lambda message: self.statusBar().showMessage(message, 5000))
        self.feedback_timer = QTimer(self)
        self.feedback_timer.setInterval(115)
        self.feedback_timer.setSingleShot(True)
        self.feedback_timer.timeout.connect(self.play_feedback)
        self.editor.changed.connect(self.edited)
        self.editor.task_requested.connect(self.run)
        self.editor.command_requested.connect(self.score_command)
        self.editor.pitch_changed.connect(self.queue_feedback)
        # During a drag the tentative pitch is not yet in the session.
        self.editor.staff.drag_heard.connect(self.hear)
        self.populate(self.session.project, None)
        if project_path:
            if not self.open_at(Path(project_path)):
                self.open_demo()
        else:
            self.open_demo()

    @property
    def project(self):
        return self.session.project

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
        self.action(edit_menu, "Undo", lambda: self.editor.undo())
        self.action(edit_menu, "Redo", lambda: self.editor.redo())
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
        # The top row shows the score's title, or the suggestion bar in its place while a
        # suggestion waits. Sharing one row keeps the score below from moving when it appears.
        self.head = QStackedWidget()
        self.top = QWidget()
        head = QHBoxLayout(self.top)
        head.setContentsMargins(0, 0, 0, 0)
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
        self.head.addWidget(self.top)

        self.bar = QFrame()
        self.bar.setObjectName("suggestion")
        strip = QHBoxLayout(self.bar)
        strip.setContentsMargins(12, 6, 10, 6)
        self.bar_text = QLabel()
        self.bar_text.setWordWrap(True)
        strip.addWidget(self.bar_text, 1)
        self.previous_button = self.btn("Previous", lambda: self.step(-1), "The alternative ranked before this one")
        self.next_button = self.btn("Next", lambda: self.step(1), "The alternative ranked after this one")
        self.play_suggestion = self.btn("Play suggestion", self.play_all)
        self.play_score = self.btn("Play current", self.play_current, "Hear the score as it stands, for comparison")
        self.reject_button = self.btn("Reject", self.reject, "Leave the score as it is")
        self.accept_button = self.btn("Accept", self.accept, "Make the suggestion part of the score", True)
        for button in (self.previous_button, self.next_button, self.play_suggestion, self.play_score,
                       self.reject_button, self.accept_button):
            strip.addWidget(button)
        self.head.addWidget(self.bar)
        outer.addWidget(self.head)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.editor = Editor()
        splitter.addWidget(self.editor)
        self.side = QFrame()
        self.side.setObjectName("side")
        self.side.setMinimumWidth(215)
        self.side.setMaximumWidth(300)
        side = QVBoxLayout(self.side)
        side.setContentsMargins(12, 15, 12, 13)
        side.setSpacing(5)
        heading = QLabel("Harmonization")
        heading.setObjectName("sectionTitle")
        side.addWidget(heading)
        self.views = QComboBox()
        self.views.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.views.setMinimumContentsLength(12)
        self.views.setToolTip("The harmonization shown and edited. Each one is a layer over the same melody.")
        self.views.currentIndexChanged.connect(self.change_view)
        side.addWidget(self.views)
        manage = QHBoxLayout()
        manage.setSpacing(4)
        self.add_button = self.btn("New…", self.new_setting, "Start another harmonization of the same melody")
        self.rename_button = self.btn("Rename…", self.rename_setting)
        self.delete_button = self.btn("Delete", self.delete_setting)
        for button in (self.add_button, self.rename_button, self.delete_button):
            manage.addWidget(button)
        side.addLayout(manage)
        self.harmonize = self.btn("Generate SATB", lambda: self.search("generate"),
                                  "Suggest chords and the three voices around the melody. "
                                  "Locked notes and pinned chords are kept.", True)
        self.alternate_voices = self.btn("Alternate voicing", lambda: self.search("voicing"),
                                         "Suggest other notes over the chords the score has now")
        self.alternate_chords = self.btn("Alternate progression", lambda: self.search("progression"),
                                         "Suggest a different sequence of chords")
        self.fill = self.btn("Harmonize gaps", lambda: self.search("gaps"),
                             "Fill the notes that have no pitch yet and leave every other note alone")
        self.check = self.btn("Check displayed score", self.run_checks,
                              "List range, voice-leading and chord issues in the score on screen")
        for button in (self.harmonize, self.alternate_voices, self.alternate_chords, self.fill, self.check):
            side.addWidget(button)
        self.detail = QLabel()
        self.detail.setObjectName("muted")
        self.detail.setWordWrap(True)
        side.addWidget(self.detail)
        side.addSpacing(6)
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
        outer.addWidget(splitter, 1)
        self.statusBar().setSizeGripEnabled(False)

    def _apply_preferences(self, preferences):
        self.editor.apply_preferences(preferences)
        for button, action in (
            (self.phrase, "phrase"), (self.note, "note"), (self.chord, "chord"),
            (self.harmonize, "generate"), (self.alternate_voices, "voicing"),
            (self.alternate_chords, "progression"), (self.export_button, "export"),
            (self.fill, "gaps"), (self.check, "check"), (self.previous_button, "previous"),
            (self.next_button, "next"), (self.accept_button, "accept"), (self.reject_button, "reject"),
        ):
            if not button.property("description"):
                button.setProperty("description", button.toolTip() or button.text())
            shortcut = preferences.label(action)
            button.setToolTip(button.property("description") + (f"  ·  {shortcut}" if shortcut else ""))

    def edit_preferences(self):
        self.stop_playback()
        dialog = ShortcutDialog(self.editor.preferences, self)
        if dialog.exec():
            self._apply_preferences(dialog.preferences)
            self.statusBar().showMessage("Keyboard and mouse settings saved for all projects.", 5000)
        dialog.deleteLater()
        self.activateWindow()
        self.editor.staff.setFocus()

    def score_command(self, command):
        """Resolve the same actions as the visible buttons against the displayed score."""
        if self.job:
            return
        self.feedback_timer.stop()
        if command == "play":
            if self.player.playing and not self.player.previewing:
                self.stop_playback()
                return
            tick = self.editor.selected_tick()
            if tick >= self.project.length:
                tick = 0
            self.player.play(self.project, self.session.proposed_tracks(), tick)
        elif command in ("note", "chord"):
            self.player.audition(self.project, self.session.proposed_tracks(), self.editor.voice,
                                 self.editor.selected_tick(), command)
            self.editor.staff.setFocus()
        else:
            buttons = {
                "generate": self.harmonize, "voicing": self.alternate_voices,
                "progression": self.alternate_chords, "gaps": self.fill,
                "check": self.check, "previous": self.previous_button, "next": self.next_button,
                "accept": self.accept_button, "reject": self.reject_button,
                "export": self.export_button, "phrase": self.phrase,
            }
            if command in buttons:
                buttons[command].click()

    def populate(self, project, path):
        self.stop_playback()
        self.session = Session(project)
        self.path = path
        self.dirty = False
        self.range_accepted = set()
        if path:
            self.last_dir = path.parent
        self.editor.load(self.session)
        self.refresh_views()
        self.refresh_title()
        self.refresh_open_checks()

    def refresh_title(self):
        p = self.project
        self.setWindowTitle(f"{'*' if self.dirty else ''}{p.name} — Choral Song Builder {__version__}")
        self.title.setText(p.name)
        beats = {48:"eighth", 96:"quarter", 144:"dotted quarter", 192:"half", 288:"dotted half"}
        self.meta.setText(f"{p.tonic} {p.mode}  ·  {p.numerator}/{p.denominator}  ·  {p.tempo:g} BPM ({beats.get(p.beat_ticks, 'beat')})")

    def refresh_views(self):
        """List the harmonizations and select the displayed one."""
        blocker = QSignalBlocker(self.views)
        self.views.clear()
        for name in self.project.settings:
            self.views.addItem(name, name)
        self.views.setCurrentIndex(max(0, self.views.findData(self.project.active)))
        del blocker
        self.update_controls()

    def change_view(self, *_):
        name = self.views.currentData()
        if name is None or name == self.project.active:
            return
        try:
            self.session.select(name)
        except Refused as refusal:
            self.statusBar().showMessage(str(refusal))
        self.stop_playback()
        self.refresh_views()
        self.editor.refresh()
        self.editor.staff.setFocus()
        self.refresh_open_checks()

    def update_controls(self):
        busy = self.job is not None
        proposal = self.session.proposal
        idle = not busy and proposal is None
        for button in (self.harmonize, self.alternate_voices, self.alternate_chords, self.views,
                       self.add_button, self.rename_button):
            button.setEnabled(idle)
        self.fill.setEnabled(idle and self.session.has_gaps())
        self.delete_button.setEnabled(idle and len(self.project.settings) > 1)
        self.head.setCurrentWidget(self.bar if proposal is not None else self.top)
        if proposal is not None:
            parts = []
            if proposal.notes_changed:
                parts.append(f"{proposal.notes_changed} note{'s' if proposal.notes_changed != 1 else ''}")
            if proposal.chords_changed:
                parts.append(f"{proposal.chords_changed} chord{'s' if proposal.chords_changed != 1 else ''}")
            change = (" and ".join(parts) + " would change, shown in blue.") if parts else \
                "this one matches the score as it stands."
            self.bar_text.setText(f"{proposal.title} for “{self.project.active}”: {change}")
        if busy:
            text = "Finding a four-part setting…"
        elif proposal is not None:
            text = "Accept the suggestion to make it part of the score, or reject it. Nothing has changed yet."
        elif not self.session.harmonized() or not any(self.project.setting.voices.values()):
            text = ("Generate SATB writes the other three voices around the melody. "
                    "Notes you enter by hand and chords you pin are kept.")
        elif self.session.has_gaps():
            text = "Some notes have no pitch yet. Harmonize gaps fills them and leaves the rest alone."
        else:
            text = "Every request keeps locked notes and pinned chords, and shows its result before changing anything."
        self.detail.setText(text)

    def edited(self):
        """The score changed in the editor."""
        self.stop_playback()
        self.dirty = True
        self.refresh_views()
        self.refresh_title()
        self.refresh_open_checks()

    # ------------------------------------------------------------- harmonizations

    def _change(self, edit):
        """A change the window makes itself. Returns whether it was made."""
        try:
            edit()
        except Refused as refusal:
            QMessageBox.information(self, "Harmonization", str(refusal))
            return False
        self.editor.refresh()
        self.edited()
        return True

    def new_setting(self):
        dialog = NewHarmonization(self.project, self)
        if dialog.exec():
            self._change(lambda: self.session.add_setting(dialog.name.text(), dialog.copy.isChecked()))

    def rename_setting(self):
        name, ok = QInputDialog.getText(self, "Rename harmonization", "Name", text=self.project.active)
        if ok:
            self._change(lambda: self.session.rename_setting(name))

    def delete_setting(self):
        name = self.project.active
        answer = QMessageBox.question(
            self, "Delete harmonization",
            f"Delete “{name}”? The melody and the other harmonizations stay. Undo brings it back.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._change(lambda: self.session.delete_setting())

    # ------------------------------------------------------------- checks

    def run_checks(self):
        if self.checks is None:
            self.checks = ChecksDialog(self)
            self.checks.located.connect(self.editor.select_tick)
        self.refresh_checks()
        self.checks.show()
        self.checks.raise_()
        self.checks.activateWindow()

    def refresh_checks(self):
        proposal = self.session.proposal
        name = self.project.active
        self.checks.show_findings(
            self.project, self.session.proposed_tracks(),
            proposal.chords if proposal is not None else self.project.setting.chords,
            f"{name} with the suggestion" if proposal is not None else name)

    def refresh_open_checks(self):
        if self.checks is not None and self.checks.isVisible():
            self.refresh_checks()

    def confirm_ranges(self):
        """Ask once about entered notes outside a voice's range, then let later searches through."""
        found = range_findings(self.project, self.project.tracks())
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

    # ------------------------------------------------------------- suggestions

    def search(self, kind):
        if self.job or not self.confirm_ranges():
            return
        try:
            task = self.session.task(kind)
        except Refused as refusal:
            QMessageBox.information(self, "Harmonization", str(refusal))
            return
        self.run(task)

    def run(self, task):
        """Work a task out in the background. The answer arrives in suggestion_ready."""
        if self.job:
            return
        self.stop_playback()
        job = HarmonyJob(task, self)
        self.job = job
        self.centralWidget().setEnabled(False)
        self.menuBar().setEnabled(False)
        self.statusBar().showMessage("Finding a four-part setting…")
        job.ready.connect(self.suggestion_ready)
        job.failed.connect(self.suggestion_failed)
        job.finished.connect(self.job_finished)
        self.update_controls()
        job.start()

    def suggestion_ready(self, result):
        task = self.job.task
        try:
            proposal = self.session.offer(task, result)
        except Refused as refusal:
            self.statusBar().showMessage(str(refusal))
            return
        if not proposal.changes and not task.stepped:
            self.session.reject()
            self.statusBar().showMessage(
                "The score already holds what this request suggests. Try an alternate for something different."
                if task.kind != "chord" else "The notes already fit this chord.")
        else:
            self.statusBar().showMessage(f"{proposal.title} is shown in blue. Play it, then accept or reject it.")
        self.editor.refresh()
        self.refresh_open_checks()

    def suggestion_failed(self, message):
        task = self.job.task
        if task.stepped:
            self.statusBar().showMessage(message)
        elif task.kind == "chord" and task.wanted is not None:
            # The chord was the user's choice, so it stands even though no notes could be found for it.
            if self._change(lambda: self.session.store_chords(task.wanted, task.pinned)):
                self.statusBar().showMessage("The chord is pinned. The notes under it are unchanged.")
            QMessageBox.information(
                self, "Chord", f"{message}\n\nThe chord is pinned as you chose and the notes are unchanged. "
                "Check displayed score lists the notes that disagree with it.")
        elif task.kind == "chord":
            self.statusBar().showMessage("The chord change stays.")
            QMessageBox.information(
                self, "Chord", f"{message}\n\nThe notes here do not fit the chord before them, "
                "so the chord change stays.")
        else:
            self.statusBar().showMessage("The selected constraints need review.")
            QMessageBox.information(self, "Harmonization", message)

    def job_finished(self):
        self.job.deleteLater()
        self.job = None
        self.centralWidget().setEnabled(True)
        self.menuBar().setEnabled(True)
        self.update_controls()
        self.editor.staff.setFocus()

    def step(self, direction):
        try:
            self.run(self.session.step(direction))
        except Refused as refusal:
            self.statusBar().showMessage(str(refusal))

    def accept(self):
        try:
            proposal = self.session.accept()
        except Refused as refusal:
            self.statusBar().showMessage(str(refusal))
            return
        self.editor.refresh()
        self.edited()
        self.editor.setFocus()
        self.statusBar().showMessage(f"{proposal.title} accepted. Undo takes the whole suggestion back.")

    def reject(self):
        self.stop_playback()
        self.session.reject()
        self.editor.refresh()
        self.update_controls()
        self.refresh_open_checks()
        self.editor.setFocus()
        self.statusBar().showMessage("Suggestion rejected. The score is unchanged.")

    # ------------------------------------------------------------- playback and export

    def audio_error(self, message):
        self.statusBar().showMessage(message)
        QMessageBox.information(self, "Audio preview", message)

    def hear(self, voice, pitch):
        """Audition a drag in progress. On release, queue the committed note or chord."""
        if self.editor.preferences.feedback == "off" or self.session.proposal is not None:
            return
        self.feedback_timer.stop()
        try:
            self.player.play_performance(compile_note(self.project, voice, pitch), quiet=True)
        except ValueError:
            pass  # A note that cannot be played is no reason to interrupt the edit.

    def queue_feedback(self, voice, tick):
        if self.editor.preferences.feedback != "off":
            self.feedback_target = voice, tick
            self.feedback_timer.start()

    def play_feedback(self):
        voice, tick = self.feedback_target
        self.player.audition(self.project, self.session.proposed_tracks(), voice, tick,
                             self.editor.preferences.feedback)

    def stop_playback(self):
        self.feedback_timer.stop()
        self.player.stop()

    def play_all(self):
        """Play what is on screen: the displayed harmonization, with a pending suggestion applied."""
        self.feedback_timer.stop()
        self.player.play(self.project, self.session.proposed_tracks())

    def play_current(self):
        self.feedback_timer.stop()
        self.player.play(self.project, self.project.tracks())

    def play_phrase(self):
        self.feedback_timer.stop()
        start = self.editor.selected_tick()
        length = self.project.length
        if not length:
            return self.play_all()
        start = min(max(0, start), length - 1)
        markers = [t for t in self.project.phrases if t < length]
        first = max((t for t in markers if t <= start), default=0)
        end = min((t for t in markers if t > start), default=length)
        self.player.play(self.project, self.session.proposed_tracks(), first, end)

    def export(self):
        if self.session.proposal is not None:
            QMessageBox.information(self, "Arrange and export",
                                    "Accept or reject the suggestion first. Export uses the score as it stands.")
            return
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
        tempo, ok = QInputDialog.getDouble(self, "Tempo", "Beats per minute", self.project.tempo, 20, 320, 1)
        if ok and tempo != self.project.tempo:
            self.stop_playback()
            self.project.tempo = tempo
            self.dirty = True
            self.refresh_title()

    # ------------------------------------------------------------- files

    def save_to(self, path):
        path = Path(path)
        kept = None
        try:
            # A file from an earlier version is kept beside the new one the first time it is replaced.
            version = file_version(path) if path.exists() else None
            if version is not None and version < SCHEMA_VERSION:
                backup = path.with_name(f"{path.name}.v{version}.bak")
                copy_number = 1
                while backup.exists():
                    copy_number += 1
                    backup = path.with_name(f"{path.name}.v{version}.{copy_number}.bak")
                shutil.copy2(path, backup)
                kept = backup
            save_project(self.project, path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not save score", str(exc))
            return False
        self.path = path
        self.last_dir = self.path.parent
        self.dirty = False
        self.refresh_title()
        message = f"Saved {self.path.name}."
        if kept is not None:
            message += f" The earlier-format file is kept as {kept.name}."
        if self.session.proposal is not None:
            message += " The suggestion on screen is not part of the score until you accept it."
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
            project, notes = read_project(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not open score", str(exc))
            return False
        self.populate(project, path)
        if notes:
            self.statusBar().showMessage(notes[0])
            QMessageBox.information(
                self, "Score from an earlier version",
                "\n\n".join(notes) + f"\n\nNothing on disk has changed. When you save, the file is written in "
                f"the new format and the original is kept beside it as {Path(path).name}.v1.bak "
                "(numbered if that name is already in use).")
        return True

    def open_dialog(self):
        name, _ = QFileDialog.getOpenFileName(self, "Open score", str(self.last_dir), PROJECT_FILTER)
        if name and self.leave_project():
            self.open_at(Path(name))

    def open_demo(self):
        if not self.leave_project():
            return
        self.populate(load_project(DEMO_FILE), None)
        self.statusBar().showMessage("Example score. Play a phrase, try another voicing, or choose New for a blank score.")

    def help(self):
        QMessageBox.information(self, "Quick start",
            "Choose File → New for a blank SATB project. Enter the melody's rhythm, then its pitches. "
            "Select a slot to edit it or to mark a phrase, the stanza start, the refrain or a fermata.\n\n"
            "Generate SATB suggests chords and the other three voices. Every suggestion is shown in blue "
            "first. Play it, step to the next or previous alternative, then accept or reject it. "
            "Later suggestions keep the harmony notes you lock and the chords you pin.\n\n"
            "Click a note and adjust its pitch with the shortcuts in Settings → Keyboard & Mouse (Ctrl+,). "
            "Edits affect the active harmonization. Use New under Harmonization to make a copy first. "
            "Melody edits apply to all harmonizations.\n\n"
            "A score can hold several harmonizations of the one melody. Arrange / export MIDI chooses "
            "one for the introduction and for each stanza.\n\n"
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
