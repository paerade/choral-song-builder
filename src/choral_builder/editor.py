"""Keyboard-first editor for the displayed harmonization.

The editor shows the melody with one harmonization around it and passes every
change to the session, which owns the score and its undo history. While a
suggestion is pending the score cannot be edited; it is shown in a second
colour until the window accepts or rejects it.
"""

from __future__ import annotations

from fractions import Fraction

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QHBoxLayout, QLabel,
    QLineEdit, QMenu, QMessageBox, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .model import (
    FERMATA_DEFAULT, FERMATA_RANGE, PPQ, VOICES, default_chords, degree, location, note_name,
    parse_pitch,
)
from .ratings import FAIR, GOOD, POOR, SYMBOLS, chord_at, rate_chords, rate_notes
from .session import PENDING, Refused, Session
from .staff import StaffView
from .theory import display, triads


NAMES = {"S": "Soprano", "A": "Alto", "T": "Tenor", "B": "Bass"}
CLEF_NAMES = {"treble": "Treble clef", "treble8": "Treble clef, sounding an octave lower", "bass": "Bass clef"}
RATING_COLOURS = {GOOD: "#23804a", FAIR: "#e0a800", POOR: "#c0392b"}
RATING_WORDS = {GOOD: "recommended", FAIR: "acceptable, less standard", POOR: "not recommended"}
DURATIONS = (
    ("Whole", 4 * PPQ), ("Half", 2 * PPQ), ("Quarter", PPQ),
    ("Eighth", PPQ // 2), ("16th", PPQ // 4), ("32nd", PPQ // 8),
)


def _duration_name(ticks: int) -> str:
    for name, value in DURATIONS:
        if ticks == value:
            return name
        if ticks == value * 3 // 2:
            return f"Dotted {name.lower()}"
    return f"{Fraction(ticks, PPQ)} quarter notes"


def _button(label, action, layout, tip=None):
    button = QPushButton(label)
    button.clicked.connect(action)
    if tip:
        button.setToolTip(tip)
    layout.addWidget(button)
    return button


def _swatch(rating):
    """A small square in a rating's colour, for a menu line."""
    square = QPixmap(12, 12)
    square.fill(QColor(RATING_COLOURS[rating]))
    return QIcon(square)


class Editor(QWidget):
    changed = Signal()            # The score was edited.
    heard = Signal(str, int)      # A pitch should sound: voice and pitch. The window plays it.
    task_requested = Signal(object)  # A chord edit needs notes found for it; the window runs the search.

    def __init__(self, parent=None):
        super().__init__(parent)
        self.session = None
        self.voice = "S"
        self.index = 0
        self._position = 0
        self._octaves = {"S": 4, "A": 4, "T": 3, "B": 3}

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 3, 6, 4)
        top = QHBoxLayout()
        root.addLayout(top)
        top.addWidget(QLabel("Active voice"))
        self.voice_box = QComboBox()
        for voice in VOICES:
            self.voice_box.addItem(NAMES[voice], voice)
        top.addWidget(self.voice_box)
        self.melody_button = _button("Move melody here", self._move_melody, top,
                                     "Have the active voice carry the melody")
        self.melody_label = QLabel()
        top.addWidget(self.melody_label)
        top.addStretch()
        self.drag_box = QCheckBox("Drag to edit pitch")
        self.drag_box.setToolTip("Drag a note up or down to change its pitch. It follows the key; "
                                 "hold Shift for semitones.")
        self.drag_box.toggled.connect(self._drag_toggled)
        top.addWidget(self.drag_box)
        self.undo_button = _button("Undo", self.undo, top)
        self.redo_button = _button("Redo", self.redo, top)

        self.staff = StaffView()
        self.staff.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        root.addWidget(self.staff, 1)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)
        self._build_rhythm()
        self._build_pitch()
        self._build_markers()
        self.status = QLabel()
        self.status.setWordWrap(True)
        root.addWidget(self.status)

        self.staff.selected.connect(self._from_staff)
        self.staff.menu_requested.connect(self._menu)
        self.staff.dragged.connect(self._dragged)
        self.staff.drag_heard.connect(self.heard)
        self.staff.picked.connect(self._picked)
        self.staff.dismissed.connect(lambda: self._notice("The note is unchanged."))
        self.voice_box.currentIndexChanged.connect(self._from_combo)
        self.tabs.currentChanged.connect(self._mode_changed)
        for widget in [self.staff, *self.staff.findChildren(QWidget)]:
            widget.installEventFilter(self)
        self.setFocusProxy(self.staff)
        self.setEnabled(False)

    @property
    def project(self):
        return self.session.project if self.session is not None else None

    def _build_rhythm(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(QLabel("Append"))
        for i, (name, ticks) in enumerate(DURATIONS, 1):
            _button(f"{i}  {name}", lambda checked=False, n=ticks: self._append(n), row)
        self.dot = QCheckBox("Dotted")
        self.rest = QCheckBox("Rest")
        self.insert = QCheckBox("Insert before selection")
        self.insert.setToolTip("Durations go in front of the selected slot instead of at the end of the melody. "
                               "Every voice of every harmonization makes the same room.")
        for box in (self.dot, self.rest, self.insert):
            box.clicked.connect(self._focus)
            row.addWidget(box)
        row.addStretch()

        edits = QHBoxLayout()
        layout.addLayout(edits)
        _button("Copy rhythm to…", self._copy_dialog, edits)
        _button("Split…", self._split_dialog, edits)
        _button("Merge with next", self._merge, edits)
        _button("Tie / untie", self._tie, edits)
        _button("Note / rest", self._convert_rest, edits)
        _button("Delete slot", self._delete, edits)
        edits.addStretch()
        tip = QLabel("With the score focused, 1–6 add durations to the melody, Shift dots the entry, R toggles rests, "
                     "Delete removes the selected slot and Backspace undoes. The other voices are as long as the "
                     "melody; give one its own rhythm with Split and Merge.")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.tabs.addTab(page, "Rhythm")

    def _build_pitch(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        controls.addWidget(QLabel("Octave"))
        self.octave = QSpinBox()
        self.octave.setRange(-1, 9)
        self.octave.setValue(4)
        self.octave.valueChanged.connect(lambda n: self._octaves.update({self.voice: n}))
        controls.addWidget(self.octave)
        self.accidental = QComboBox()
        for label, alteration in (("Key signature", None), ("Natural", ""), ("Sharp", "#"), ("Flat", "b")):
            self.accidental.addItem(label, alteration)
        controls.addWidget(self.accidental)
        for letter in "CDEFGAB":
            _button(letter, lambda checked=False, l=letter: self._enter_letter(l), controls)
        controls.addStretch()

        entry = QHBoxLayout()
        layout.addLayout(entry)
        entry.addWidget(QLabel("Exact pitch"))
        self.pitch_text = QLineEdit()
        self.pitch_text.setPlaceholderText("e.g. F#4")
        self.pitch_text.setMaximumWidth(100)
        self.pitch_text.returnPressed.connect(self._enter_exact)
        entry.addWidget(self.pitch_text)
        _button("Enter", self._enter_exact, entry)
        _button("Previous", lambda: self._move(-1), entry)
        _button("Next", lambda: self._move(1), entry)
        _button("Find blank", self._find_blank, entry)
        _button("Clear pitch", self._clear_pitch, entry,
                "Take the pitch off the selected note and leave a gap for Harmonize gaps")
        _button("Lock / unlock", self._toggle_lock, entry,
                "A locked note is kept by Generate SATB and the alternates")
        entry.addStretch()
        tip = QLabel("Click a sounding slot, then press A–G to enter its pitch and advance. Use ↑ / ↓ to change octave "
                     "or ← / → to move, Shift+↑ / ↓ to move the selected note a step of the key and Ctrl+↑ / ↓ a semitone. Middle C is C4. A harmony note you enter is locked, shown by a small padlock: "
                     "the harmonizer works around it. L locks or unlocks, Delete clears the pitch.")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.tabs.addTab(page, "Pitch")

    def _build_markers(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(QLabel("Position"))
        self.point = QComboBox()
        self.point.setMinimumContentsLength(19)
        self.point.currentIndexChanged.connect(self._point_changed)
        row.addWidget(self.point, 1)
        _button("At selected slot", self._at_selected, row)
        _button("Suggest chord grid", self._suggest_grid, row,
                "Return to the suggested change points and keep every pinned chord")
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.chord = QComboBox()
        actions.addWidget(self.chord)
        _button("Set chord point", self._set_chord, actions)
        _button("Remove point", self._remove_chord, actions)
        _button("Phrase start / clear", self._phrase, actions)
        _button("Refrain start / clear", self._refrain, actions)
        actions.addStretch()
        form = QHBoxLayout()
        layout.addLayout(form)
        _button("Stanza start / clear", self._stanza_start, form,
                "Everything before this position becomes a written introduction.")
        form.addSpacing(14)
        form.addWidget(QLabel("Fermata holds"))
        self.hold = QDoubleSpinBox()
        self.hold.setDecimals(1)
        self.hold.setSingleStep(0.1)
        self.hold.setRange(*FERMATA_RANGE)
        self.hold.setValue(FERMATA_DEFAULT)
        self.hold.setPrefix("× ")
        self.hold.setToolTip("How long the note is held, as a multiple of its written value.")
        form.addWidget(self.hold)
        _button("Fermata / clear", self._fermata, form)
        form.addStretch()
        tip = QLabel("A chord you set is pinned: it is underlined in the score and the harmonizer keeps it. Any triad "
                     "of the key can be pinned; Auto chord releases the pin, and the harmonizer then chooses among "
                     "I, IV and V. Chords belong to the displayed harmonization. Phrases, the stanza start, the "
                     "refrain and fermatas belong to the melody and apply to every harmonization.")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.tabs.addTab(page, "Harmony and form")

    # ------------------------------------------------------------- state

    def load(self, session: Session):
        self.session = session
        self.voice = session.project.melody
        self.index = 0
        self._position = 0
        self.setEnabled(True)
        self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(0)
        self.tabs.blockSignals(False)
        self._configure_chords()
        self.refresh()
        self._focus()

    def _track(self):
        return self.session.track(self.voice)

    def selected_tick(self) -> int:
        if self.session is None:
            return 0
        return sum(e.duration for e in self._track()[:self.index])

    def _focus(self):
        self.staff.setFocus(Qt.FocusReason.OtherFocusReason)

    def _run(self, edit) -> bool:
        """Make one change through the session. A refusal is shown and changes nothing."""
        if self.session is None:
            return False
        self.session.selection = (self.voice, self.index)
        try:
            edit()
        except Refused as refusal:
            self._notice(str(refusal))
            return False
        return True

    def _done(self):
        self.refresh()
        self.changed.emit()
        self._focus()

    def _history(self, step):
        if self.session is None:
            return
        self.session.selection = (self.voice, self.index)
        try:
            moved = step()
        except Refused as refusal:
            self._notice(str(refusal))
            return
        if moved:
            voice, index = self.session.selection
            self.voice, self.index = (voice if voice in VOICES else self.project.melody), index
            self._done()

    def undo(self):
        self._history(lambda: self.session.undo())

    def redo(self):
        self._history(lambda: self.session.redo())

    def refresh(self):
        """Show what the session holds now: the score, a pending suggestion, and the controls that follow."""
        if self.session is None:
            return
        project, pending = self.project, self.session.proposal is not None
        self.index = max(0, min(self.index, len(self._track())))
        self.staff.set_score(project, self.session.proposal)
        self.voice_box.blockSignals(True)
        self.voice_box.setCurrentIndex(VOICES.index(self.voice))
        self.voice_box.blockSignals(False)
        self.octave.setValue(self._octaves[self.voice])
        self.melody_label.setText(f"Melody: {NAMES[project.melody]}")
        self.melody_button.setEnabled(not pending and project.melody != self.voice)
        self.undo_button.setEnabled(self.session.can_undo)
        self.redo_button.setEnabled(self.session.can_redo)
        # The row layout stays as it is under a suggestion, so the score does not move.
        self.tabs.setEnabled(not pending)
        self._refresh_points()
        self._selection()

    def _selection(self):
        events = self._track()
        self.staff.set_selection(self.voice, min(self.index, len(events)-1))
        if not events:
            if self.voice == self.project.melody:
                self.status.setText(f"{NAMES[self.voice]} carries the melody and is empty. "
                                    "Use the Rhythm tab to add durations.")
            else:
                self.status.setText(f"{NAMES[self.voice]} has no notes in this harmonization. Generate SATB writes "
                                    "them, or copy the melody's rhythm to this voice on the Rhythm tab.")
            return
        tick = self.selected_tick()
        if self.index >= len(events):
            self.status.setText(f"{NAMES[self.voice]} • End of voice. Click a note or press Left to revise it.")
            return
        event = events[self.index]
        name = "rest" if event.rest else ("unpitched" if event.pitch is None else event.spelling or note_name(event.pitch,self.project.tonic,self.project.mode))
        if event.tie:
            name += " (tied from previous)"
        if event.locked:
            name += " • locked"
        self.status.setText(f"{NAMES[self.voice]} • {location(self.project,tick)} • slot {self.index+1}/{len(events)} • {_duration_name(event.duration)} • {name}")

    def _set_voice(self, voice, index):
        self.voice = voice
        self.index = index
        self.voice_box.blockSignals(True)
        self.voice_box.setCurrentIndex(VOICES.index(voice))
        self.voice_box.blockSignals(False)
        self.octave.setValue(self._octaves[voice])
        self.melody_button.setEnabled(self.session.proposal is None and self.project.melody != voice)
        self._selection()
        self._at_selected()

    def _from_staff(self, voice, index):
        if self.session and voice in VOICES and index >= 0:
            self._set_voice(voice, min(index, len(self.session.track(voice))))
            self._focus()

    def _index_at(self, voice, tick):
        """The slot of a voice that sounds at a tick, or its last slot."""
        events = self.session.track(voice)
        start = 0
        for i, event in enumerate(events):
            if tick < start + event.duration:
                return i
            start += event.duration
        return max(0, len(events)-1)

    def _from_combo(self):
        if self.session:
            voice = self.voice_box.currentData()
            self._set_voice(voice, self._index_at(voice, self.selected_tick()))
            self._focus()

    def _mode_changed(self, mode):
        if self.session is None:
            return
        events = self._track()
        if mode == 1 and events:
            self.index = next((i for i,e in enumerate(events) if not e.rest and not e.tie and e.pitch is None), min(self.index, len(events)-1))
        self._selection()
        self._at_selected()
        self._focus()

    def _current(self):
        if self.session is not None:
            events = self._track()
            if 0 <= self.index < len(events):
                return events[self.index]
        return None

    def _notice(self, message):
        self.status.setText(message)
        self._focus()

    # ------------------------------------------------------------- rhythm

    def _move_melody(self):
        if self.session is None or self.voice == self.project.melody:
            return
        written = self.session.harmonized()
        if written:
            count = "this harmonization" if len(self.project.settings) == 1 else f"{written} of the harmonizations"
            answer = QMessageBox.question(
                self, "Move the melody",
                f"The notes written around the melody in {count} were made for the "
                f"{NAMES[self.project.melody].lower()} and will be removed. Pinned chords stay.\n\n"
                f"Move the melody to the {NAMES[self.voice].lower()}?")
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self._run(lambda: self.session.move_melody(self.voice)):
            self.index = min(self.index, max(0, len(self._track())-1))
            self._done()

    def _append(self, duration, shifted=False):
        if self.session is None:
            return
        if self.session.proposal is not None:
            self._notice(PENDING)
            return
        if shifted or self.dot.isChecked():
            duration = duration * 3 // 2
        rest = self.rest.isChecked()
        melody = self.project.melody
        if self.insert.isChecked() and self.index < len(self._track()):
            if self._run(lambda: self.session.insert(self.voice, self.index, duration, rest)):
                self.index += 1  # Stay on the slot the new one went in front of.
                self._done()
        elif self.voice != melody:
            self._notice(f"Durations are added to the melody ({NAMES[melody]}). Select that voice, or tick "
                         "Insert before selection to make room in every voice at the selected slot.")
        elif self._run(lambda: self.session.append(duration, rest)):
            self.index = len(self._track())-1
            self._done()

    def _delete(self):
        if self._current() is None:
            self._notice("Select the slot to delete.")
            return
        if self._run(lambda: self.session.delete(self.voice, self.index)):
            self.index = min(self.index, max(0, len(self._track())-1))
            self._done()

    def _split_dialog(self):
        event = self._current()
        if event is None or event.duration < 2:
            self._notice("Select a slot long enough to split.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Split rhythm")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(f"Divide {_duration_name(event.duration).lower()} into"))
        choices = QComboBox()
        durations = {size for _,base in DURATIONS for size in (base,base*3//2)}
        durations |= {event.duration-size for size in tuple(durations)}
        durations.add(event.duration//2)
        for first in sorted(d for d in durations if 0 < d < event.duration):
            choices.addItem(f"{_duration_name(first)}  +  {_duration_name(event.duration-first)}", first)
        choices.setCurrentIndex(choices.findData(event.duration//2))
        layout.addWidget(choices)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            self._split_at(choices.currentData())

    def _split_at(self, first):
        if self._current() is not None and self._run(lambda: self.session.split(self.voice, self.index, first)):
            self._done()

    def _merge(self):
        if self._current() is None or self.index+1 >= len(self._track()):
            self._notice("Select the first of two adjacent slots to merge.")
            return
        keep = None
        if self.session.merge_conflict(self.voice, self.index):
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Merge slots")
            dialog.setText("The slots contain different material. Which should the merged slot retain?")
            first = dialog.addButton("First slot", QMessageBox.ButtonRole.AcceptRole)
            second = dialog.addButton("Second slot", QMessageBox.ButtonRole.AcceptRole)
            dialog.addButton(QMessageBox.StandardButton.Cancel)
            dialog.exec()
            if dialog.clickedButton() == second:
                keep = "second"
            elif dialog.clickedButton() == first:
                keep = "first"
            else:
                return
        if self._run(lambda: self.session.merge(self.voice, self.index, keep)):
            self._done()

    def _tie(self):
        event = self._current()
        if event is None or self.index == 0 or event.rest or self._track()[self.index-1].rest:
            self._notice("To tie, select the later of two adjacent sounding slots.")
            return
        prev = self._track()[self.index-1]
        if not event.tie and event.pitch is not None and event.pitch != prev.pitch:
            if QMessageBox.question(self, "Tie pitches", "Replace this pitch with the preceding pitch and tie the two slots?") != QMessageBox.StandardButton.Yes:
                return
        if self._run(lambda: self.session.tie(self.voice, self.index)):
            self._done()

    def _convert_rest(self):
        if self._current() is not None and self._run(lambda: self.session.toggle_rest(self.voice, self.index)):
            self._done()

    def _copy_dialog(self):
        if self.session is None or not self._track():
            self._notice("Add a rhythm to the active voice before copying it.")
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Copy rhythm")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(f"Copy {NAMES[self.voice].lower()} rhythm to"))
        boxes = {}
        for voice in VOICES:
            if voice != self.voice:
                boxes[voice] = QCheckBox(NAMES[voice])
                boxes[voice].setChecked(not self.session.track(voice))
                layout.addWidget(boxes[voice])
        hint = QLabel("Replaces the selected rhythms in the displayed harmonization. "
                      "Existing pitches at matching attacks are retained.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            self._copy_to([v for v,box in boxes.items() if box.isChecked()])

    def _copy_to(self, voices):
        if voices and self._run(lambda: self.session.copy_rhythm(self.voice, voices)):
            self._done()

    # ------------------------------------------------------------- pitch

    def _move(self, direction):
        events = self._track()
        if not events:
            return
        self.index = max(0,min(len(events)-1,self.index+direction))
        self._selection()
        self._at_selected()
        self._focus()

    def _find_blank(self):
        for i,e in enumerate(self._track()):
            if not e.rest and not e.tie and e.pitch is None:
                self.index = i
                self._selection()
                self._at_selected()
                self._focus()
                return
        self._notice("This voice has no unpitched attacks.")

    def _enter_exact(self):
        name = self.pitch_text.text().strip()
        if self._write_pitch(name):
            self.pitch_text.selectAll()
            self.pitch_text.setFocus()

    def _enter_letter(self, letter):
        accidental = self.accidental.currentData()
        if accidental is None:
            for sign in ("", "b", "#", "bb", "##"):
                # Find the diatonic spelling in the current key at a safe octave.
                trial = f"{letter}{sign}4"
                if degree(parse_pitch(trial), self.project.tonic, self.project.mode, trial).isdigit():
                    accidental = sign
                    break
        self._write_pitch(f"{letter}{accidental or ''}{self.octave.value()}")

    def _write_pitch(self, name):
        if self.session is None:
            return False
        events = self._track()
        if events and self.index >= len(events):
            self._notice("Choose a sounding rhythm slot before entering another pitch.")
            return False
        try:
            pitch = parse_pitch(name)
        except ValueError as error:
            self._notice(str(error))
            return False
        spelling = name[0].upper() + name[1:].replace("♯","#").replace("♭","b").replace("♮","")
        if not self._run(lambda: self.session.set_pitch(self.voice, self.index, pitch, spelling)):
            return False
        events = self._track()
        self.index = next((i for i in range(self.index+1,len(events)) if not events[i].rest and not events[i].tie), len(events))
        self._done()
        return True

    def _clear_pitch(self):
        if self._current() is None:
            self._notice("Select the note whose pitch should be cleared.")
        elif self._run(lambda: self.session.clear_pitch(self.voice, self.index)):
            self._done()

    def _toggle_lock(self):
        if self._current() is None:
            self._notice("Select the harmony note to lock or unlock.")
        elif self._run(lambda: self.session.toggle_lock(self.voice, self.index)):
            self._done()

    def _nudge(self, direction, chromatic):
        if self._current() is None:
            self._notice("Select the note to move.")
            return
        moved = []
        if self._run(lambda: moved.append(self.session.nudge(self.voice, self.index, direction, chromatic))):
            self._done()
            self.heard.emit(self.voice, moved[0])

    def _set_at(self, voice, index, pitch):
        """Give a note a pitch chosen with the mouse, and keep the cursor on it."""
        self.voice, self.index = voice, self.session.head_index(voice, index)
        if self._run(lambda: self.session.set_pitch(self.voice, self.index, pitch)):
            self._done()
            return True
        return False

    def _drag_toggled(self, on):
        self.staff.set_drag(on)
        self._focus()

    def _dragged(self, voice, index, pitch):
        if self.session is not None:
            self._set_at(voice, index, pitch)

    def _picked(self, voice, index, pitch):
        if self.session is not None and self._set_at(voice, index, pitch):
            self.heard.emit(voice, pitch)

    # ------------------------------------------------------------- right-click menus

    def _menu(self, kind, voice, value, where):
        if self.session is None:
            return
        self.staff.offer(voice or self.voice, 0, None)
        if self.session.proposal is not None:
            self._notice(PENDING)
            return
        if kind == "clef":
            self._clef_menu(voice, where)
        elif kind == "chord":
            self._chord_menu(value, where)
        elif voice != self.project.melody:
            self._note_menu(voice, value, where)

    def _popup(self, menu, where):
        """Show a menu at a screen point and return the entry chosen, or None."""
        return menu.exec(where)

    def _clef_menu(self, voice, where):
        menu = QMenu(self)
        for clef, name in CLEF_NAMES.items():
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(self.project.clef(voice) == clef)
            action.setData(clef)
        chosen = self._popup(menu, where)
        if chosen is not None and self._run(lambda: self.session.set_clef(voice, chosen.data())):
            self._done()

    def _chord_menu(self, tick, where):
        project, setting = self.project, self.project.setting
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addAction(f"Chord at {location(project, tick)}").setEnabled(False)
        standing = setting.chords.get(tick, "")
        for label, rating, reason in rate_chords(project, tick):
            action = menu.addAction(_swatch(rating), f"{SYMBOLS[rating]}  {display(project, label)}")
            action.setToolTip(f"{RATING_WORDS[rating].capitalize()}. {reason}")
            action.setCheckable(True)
            action.setChecked(label == standing and tick in setting.pinned)
            action.setData(label)
        menu.addSeparator()
        menu.addAction("Auto chord (release the pin)").setData("")
        remove = menu.addAction("Remove this chord change")
        remove.setData(None)
        remove.setEnabled(tick != 0 and tick in setting.chords)
        chosen = self._popup(menu, where)
        if chosen is None:
            return
        self._position = tick
        label = chosen.data()
        if label is None:
            self._chord_edit(lambda: self.session.remove_chord(tick))
        else:
            self._chord_edit(lambda: self.session.set_chord(tick, label))

    def _note_menu(self, voice, index, where):
        project = self.project
        track = self.session.track(voice)
        if not 0 <= index < len(track):
            return
        tick = sum(event.duration for event in track[:index])
        offered = rate_notes(project, voice, index)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        preview = menu.addAction("Preview notes in chord")
        preview.setData("preview")
        preview.setEnabled(bool(offered))
        preview.setToolTip("Show the notes of the chord that lie in this voice's range, rated, and pick one."
                           if offered else "No chord is assigned here, or the slot is a rest.")
        menu.addSeparator()
        lock = menu.addAction("Unlock" if track[index].locked else "Lock")
        lock.setData("lock")
        lock.setEnabled(track[index].pitch is not None)
        clear = menu.addAction("Clear pitch")
        clear.setData("clear")
        clear.setEnabled(track[index].pitch is not None)
        chosen = self._popup(menu, where)
        chosen = chosen.data() if chosen is not None else None
        if chosen == "preview":
            self.staff.offer(voice, self.session.head_index(voice, index), offered)
            self._notice(f"Notes of {display(project, chord_at(project, tick))} for the {NAMES[voice].lower()}: "
                         f"{SYMBOLS[GOOD]} green is recommended, {SYMBOLS[FAIR]} yellow is acceptable but less "
                         f"standard, {SYMBOLS[POOR]} red is not recommended. Click one to use it; click elsewhere "
                         "or press Esc to cancel. Rest the pointer on a note for the reason.")
        elif chosen == "lock":
            self._toggle_lock()
        elif chosen == "clear":
            self._clear_pitch()

    # ------------------------------------------------------------- chords and form

    def _configure_chords(self):
        self.chord.clear()
        self.chord.addItem("Auto chord", "")
        for name in triads(self.project):
            self.chord.addItem(name, name)

    def _refresh_points(self):
        project, setting = self.project, self.project.setting
        tracks = project.tracks()
        marks = {0, *project.phrases, *setting.chords, *default_chords(project, tracks),
                 *project.fermatas, project.intro_end}
        if project.refrain is not None:
            marks.add(project.refrain)
        for events in tracks.values():
            t = 0
            for event in events:
                marks.add(t)
                t += event.duration
        # Also offer notated beats through a long sustain, independent of the
        # automatic grid (which accounts for bass attacks).
        unit = 4 * PPQ // project.denominator
        first = project.pickup % unit
        marks.update(range(first, project.length, unit))
        self.point.blockSignals(True)
        self.point.clear()
        for tick in sorted(marks):
            if tick >= max(1,project.length):
                continue
            tags = []
            if tick in setting.chords:
                tags.append((setting.chords[tick] or "auto") + (" pinned" if tick in setting.pinned else ""))
            if tick in project.phrases:
                tags.append("phrase")
            if tick == project.refrain:
                tags.append("refrain")
            if tick and tick == project.intro_end:
                tags.append("stanza start")
            if tick in project.fermatas:
                tags.append(f"fermata ×{project.fermatas[tick]:g}")
            label = location(project,tick)
            self.point.addItem(label + ("  ·  "+", ".join(tags) if tags else ""),tick)
        self.point.setCurrentIndex(max(0,self.point.findData(self._position)))
        self.point.blockSignals(False)
        self._point_changed()

    def _point_changed(self):
        if self.session is None or self.point.currentIndex() < 0:
            return
        self._position = self.point.currentData()
        setting = self.project.setting
        label = setting.chords.get(self._position,"") if self._position in setting.pinned else ""
        self.chord.setCurrentIndex(max(0,self.chord.findData(label)))
        if self._position in self.project.fermatas:
            self.hold.setValue(self.project.fermatas[self._position])

    def _at_selected(self):
        index = self.point.findData(self.selected_tick())
        if index >= 0:
            self.point.setCurrentIndex(index)

    def _suggest_grid(self):
        if self._run(lambda: self.session.suggest_grid()):
            self._done()

    def _chord_edit(self, edit):
        """Set or remove a chord point. If notes have to follow, hand the search to the window."""
        found = []
        if self._run(lambda: found.append(edit())):
            if found[0] is None:
                self._done()
            else:
                self.task_requested.emit(found[0])

    def _set_chord(self):
        label = self.chord.currentData()
        self._chord_edit(lambda: self.session.set_chord(self._position, label))

    def _remove_chord(self):
        self._chord_edit(lambda: self.session.remove_chord(self._position))

    def _phrase(self):
        if self._run(lambda: self.session.toggle_phrase(self._position)):
            self._done()

    def _refrain(self):
        if self._run(lambda: self.session.toggle_refrain(self._position)):
            self._done()

    def _stanza_start(self):
        if self._run(lambda: self.session.toggle_stanza_start(self._position)):
            self._done()

    def _fermata(self):
        if self._run(lambda: self.session.toggle_fermata(self._position, self.hold.value())):
            self._done()

    def select_tick(self, voice, tick):
        """Select the slot sounding at a tick. An unknown voice keeps the active one."""
        if self.session is None:
            return
        voice = voice if voice in VOICES else self.voice
        self._set_voice(voice, self._index_at(voice, tick))
        self._focus()

    # ------------------------------------------------------------- keys

    def eventFilter(self, obj, event):
        if event.type() != QEvent.Type.KeyPress or self.session is None:
            return super().eventFilter(obj,event)
        key = event.key()
        mods = event.modifiers()
        k = Qt.Key
        ctrl = mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if key == k.Key_Escape and self.staff.canvas.choices is not None:
            self.staff.offer(self.voice, 0, None)
            self._notice("The note is unchanged.")
            return True
        if self.tabs.currentIndex() == 1 and key in (k.Key_Up, k.Key_Down) and (ctrl or shift):
            # Shift moves the selected note a step of the key, Ctrl a semitone.
            self._nudge(1 if key == k.Key_Up else -1, bool(ctrl))
            return True
        if ctrl:
            if key == k.Key_Z:
                self.redo() if shift else self.undo()
                return True
            if key == k.Key_Y:
                self.redo()
                return True
            return False
        if mods & Qt.KeyboardModifier.AltModifier:
            return False
        if key == k.Key_Backspace:
            self.undo()
            return True
        mode = self.tabs.currentIndex()
        if mode == 0:
            if key == k.Key_Delete:
                self._delete()
                return True
            digit = 0
            if k.Key_1 <= key <= k.Key_6:
                digit = int(key)-int(k.Key_0)
            shifted_keys = (k.Key_Exclam,k.Key_At,k.Key_NumberSign,k.Key_Dollar,k.Key_Percent,k.Key_AsciiCircum)
            if key in shifted_keys:
                digit = shifted_keys.index(key)+1
                shift = True
            if shift and mods & Qt.KeyboardModifier.KeypadModifier:
                navigation = (k.Key_End,k.Key_Down,k.Key_PageDown,k.Key_Left,k.Key_Clear,k.Key_Right)
                if key in navigation:
                    digit = navigation.index(key)+1
            if digit:
                self._append(DURATIONS[digit-1][1], shifted=shift)
                return True
            if key == k.Key_R:
                self.rest.toggle()
                return True
        if mode == 1:
            if k.Key_A <= key <= k.Key_G:
                self._enter_letter(chr(key))
                return True
            if key in (k.Key_Up,k.Key_Down):
                self.octave.setValue(self.octave.value() + (1 if key == k.Key_Up else -1))
                return True
            if key == k.Key_L:
                self._toggle_lock()
                return True
            if key == k.Key_Delete:
                self._clear_pitch()
                return True
        if mode in (0,1) and key in (k.Key_Left,k.Key_Right):
            self._move(1 if key == k.Key_Right else -1)
            return True
        return super().eventFilter(obj,event)
