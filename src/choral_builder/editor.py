"""Score editing, keyboard navigation and reversible pitch gestures."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .model import (
    PPQ, VOICES, Event, Project, Variant, default_chords, degree, location,
    note_name, parse_pitch,
)
from .harmony import RANGES
from .pitch import adjust_pitch, held_position, tie_bounds
from .shortcuts import Shortcuts
from .staff import StaffView


NAMES = {"S": "Soprano", "A": "Alto", "T": "Tenor", "B": "Bass"}
MANUAL_NAME = "Manual setting"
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


def _button(label, action, layout):
    button = QPushButton(label)
    button.clicked.connect(action)
    layout.addWidget(button)
    return button


@dataclass
class _Selection:
    voice: str
    index: int


@dataclass
class _EditState:
    tracks: dict
    chords: dict
    phrases: list
    refrain: int | None
    melody: str
    selection: _Selection

    @classmethod
    def capture(cls, project, voice, index):
        return cls(
            deepcopy(project.tracks), project.chords.copy(), project.phrases.copy(),
            project.refrain, project.melody, _Selection(voice, index),
        )

    def restore(self, project):
        project.tracks = deepcopy(self.tracks)
        project.chords = self.chords.copy()
        project.phrases = self.phrases.copy()
        project.refrain = self.refrain
        project.melody = self.melody


class Editor(QWidget):
    changed = Signal()
    source_requested = Signal()
    variant_edited = Signal(object)
    command_requested = Signal(str)
    pitch_changed = Signal(str, int)

    def __init__(self, parent=None, *, allow_variant_edit=None):
        super().__init__(parent)
        self.allow_variant_edit = allow_variant_edit
        self.project = None
        self.variant = None
        self.voice = "S"
        self.index = 0
        self._past = []
        self._future = []
        self._variant_past = []
        self._variant_future = []
        self._last_input = None
        self._anchor = None
        self.preferences = Shortcuts()
        self._wheel_timer = QTimer(self)
        self._wheel_timer.setSingleShot(True)
        self._wheel_timer.setInterval(350)
        self._wheel_timer.timeout.connect(self.end_wheel)
        self.end_wheel()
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
        self.melody_button = _button("Use as melody", self._use_as_melody, top)
        self.melody_label = QLabel()
        top.addWidget(self.melody_label)
        top.addStretch()
        self.undo_button = _button("Undo", self.undo, top)
        self.redo_button = _button("Redo", self.redo, top)

        self.banner = QLabel()
        self.banner.setWordWrap(True)
        self.source_button = QPushButton("Edit source")
        self.source_button.clicked.connect(self._request_source)
        banner_row = QHBoxLayout()
        banner_row.addWidget(self.banner, 1)
        banner_row.addWidget(self.source_button)
        root.addLayout(banner_row)
        self.banner.hide()
        self.source_button.hide()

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
        self.voice_box.currentIndexChanged.connect(self._from_combo)
        self.tabs.currentChanged.connect(self._mode_changed)
        for widget in [self.staff, *self.staff.findChildren(QWidget)]:
            widget.installEventFilter(self)
        self.setFocusProxy(self.staff)
        self.setEnabled(False)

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
        self.dot.clicked.connect(self._focus)
        self.rest.clicked.connect(self._focus)
        row.addWidget(self.dot)
        row.addWidget(self.rest)
        row.addStretch()

        edits = QHBoxLayout()
        layout.addLayout(edits)
        _button("Copy rhythm to…", self._copy_dialog, edits)
        _button("Split…", self._split_dialog, edits)
        _button("Merge with next", self._merge, edits)
        _button("Tie / untie", self._tie, edits)
        _button("Note / rest", self._convert_rest, edits)
        edits.addStretch()
        tip = QLabel("With the score focused, 1–6 append durations, Shift dots the entry, R toggles rests and Backspace undoes. Click a slot to edit it.")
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
        entry.addStretch()
        tip = QLabel("Click a sounding slot, then press A–G to enter its pitch and advance. Use ↑ / ↓ to change octave or ← / → to move. Middle C is C4.")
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
        _button("Suggest chord grid", self._suggest_grid, row)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.chord = QComboBox()
        actions.addWidget(self.chord)
        _button("Set chord point", self._set_chord, actions)
        _button("Remove point", self._remove_chord, actions)
        _button("Phrase start / clear", self._phrase, actions)
        _button("Refrain start / clear", self._refrain, actions)
        actions.addStretch()
        tip = QLabel("Auto lets the harmonizer choose the chord. Phrase starts define the last-phrase introduction. The refrain begins at the selected score position.")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.tabs.addTab(page, "Harmony and form")

    def load_project(self, project: Project):
        self._last_input = None
        self._anchor = None
        self.project = project
        self.variant = None
        self.voice = project.melody
        self.index = 0
        self._position = 0
        self._past.clear()
        self._future.clear()
        self.setEnabled(True)
        self.tabs.blockSignals(True)
        self.tabs.setCurrentIndex(0)
        self.tabs.blockSignals(False)
        self._configure_chords()
        self.show_variant(None)
        self._focus()

    def show_variant(self, variant_or_none: Variant | None, *, editing=False):
        if not editing:
            self.end_wheel()
            self._variant_past.clear()
            self._variant_future.clear()
            self._anchor = None
        self.variant = variant_or_none
        preview = self.variant is not None
        self.tabs.setEnabled(not preview)
        self.tabs.setVisible(not preview)
        self.melody_button.setEnabled(not preview)
        self.source_button.setVisible(preview)
        self.banner.setVisible(preview)
        if preview:
            self.banner.setText(f"{self.variant.name}  ·  Adjust generated notes here or edit the source melody.")
        if self.project is not None:
            self.index = min(self.index, max(0, len(self._track())-1))
            self._refresh()

    def _request_source(self):
        self.show_variant(None)
        self.source_requested.emit()
        self._focus()

    def _track(self):
        return (self.variant or self.project).tracks[self.voice]

    def selected_tick(self) -> int:
        if self.project is None:
            return 0
        if self._anchor is not None:
            return self._anchor
        return sum(e.duration for e in self._track()[:self.index])

    def _focus(self):
        self.staff.setFocus(Qt.FocusReason.OtherFocusReason)

    def _capture(self):
        return _EditState.capture(self.project, self.voice, self.index)

    def _commit(self, before, *, tuning=False):
        if not tuning:
            self.end_wheel()
            self._anchor = None
        if before is not None:
            self._past.append(before)
            if len(self._past) > 120:
                self._past.pop(0)
        self._future.clear()
        self._refresh()
        self.changed.emit()
        self._focus()

    def _restore(self, stack, opposite):
        if self.project is None or self.variant is not None or not stack:
            return
        opposite.append(self._capture())
        state = stack.pop()
        state.restore(self.project)
        self.voice = state.selection.voice
        self.index = state.selection.index
        self._anchor = None
        self._refresh()
        self.changed.emit()
        self._focus()

    def undo(self):
        self.end_wheel()
        if self.variant is None:
            self._restore(self._past, self._future)
        else:
            self._restore_variant(self._variant_past, self._variant_future)

    def redo(self):
        self.end_wheel()
        if self.variant is None:
            self._restore(self._future, self._past)
        else:
            self._restore_variant(self._variant_future, self._variant_past)

    def _restore_variant(self, stack, opposite):
        if not stack:
            return
        opposite.append((self.variant, self.voice, self.index, self._anchor))
        variant, self.voice, self.index, self._anchor = stack.pop()
        self._display_edit(variant)

    def _display_edit(self, variant):
        self.show_variant(variant, editing=True)
        self.variant_edited.emit(variant)
        self._focus()

    def commit_variant(self, variant, *, grouped=False):
        # Every manual edit works on a fresh copy. History can retain the
        # previous object, including the original saved version, without copying.
        if not grouped:
            self._variant_past.append((self.variant, self.voice, self.index, self._anchor))
            del self._variant_past[:-120]
        self._variant_future.clear()
        variant.name = MANUAL_NAME
        self._display_edit(variant)
        self.pitch_changed.emit(self.voice, self.selected_tick())

    def _refresh(self):
        self.staff.set_score(self.project, self.variant)
        self.voice_box.blockSignals(True)
        self.voice_box.setCurrentIndex(VOICES.index(self.voice))
        self.voice_box.blockSignals(False)
        self.octave.setValue(self._octaves[self.voice])
        self.melody_label.setText(f"Melody: {NAMES[self.project.melody]}")
        self.melody_button.setEnabled(self.variant is None and self.project.melody != self.voice)
        self.undo_button.setEnabled(bool(self._past if self.variant is None else self._variant_past))
        self.redo_button.setEnabled(bool(self._future if self.variant is None else self._variant_future))
        self._refresh_points()
        self._selection()

    def _selection(self):
        events = self._track()
        self.staff.set_selection(self.voice, min(self.index, len(events)-1))
        if not events:
            self.status.setText(f"{NAMES[self.voice]} is empty. Use the Rhythm tab to add durations or copy a rhythm from another voice.")
            return
        tick = self.selected_tick()
        if self.index >= len(events):
            self.status.setText(f"{NAMES[self.voice]} • End of voice. Click a note or press Left to revise it.")
            return
        event = events[self.index]
        name = "rest" if event.rest else ("unpitched" if event.pitch is None else event.spelling or note_name(event.pitch,self.project.tonic,self.project.mode))
        if event.tie:
            name += " (tied from previous)"
        self.status.setText(f"{NAMES[self.voice]} • {location(self.project,tick)} • slot {self.index+1}/{len(events)} • {_duration_name(event.duration)} • {name}")

    def _set_voice(self, voice, index, anchor=None):
        self.end_wheel()
        self._anchor = anchor
        self.voice = voice
        self.index = index
        self.voice_box.blockSignals(True)
        self.voice_box.setCurrentIndex(VOICES.index(voice))
        self.voice_box.blockSignals(False)
        self.octave.setValue(self._octaves[voice])
        self.melody_button.setEnabled(self.variant is None and self.project.melody != voice)
        self._selection()
        self._at_selected()

    def _from_staff(self, voice, index):
        if self.project and voice in VOICES and index >= 0:
            self._set_voice(voice, min(index, len((self.variant or self.project).tracks[voice])))
            self._focus()

    def _from_combo(self):
        if self.project:
            self._switch_voice(self.voice_box.currentData())

    def _switch_voice(self, voice):
        # Keep the exact score time across successive switches, including
        # when the target voice began sustaining its note earlier.
        tick = self.selected_tick()
        tracks = (self.variant or self.project).tracks
        index = held_position(tracks, voice, tick)
        if index is None:
            index = max(0, len(tracks[voice]) - 1)
            tick = None
        self._set_voice(voice, index, tick)
        self._focus()

    def _mode_changed(self, mode):
        if self.project is None:
            return
        self.end_wheel()
        self._anchor = None
        events = self._track()
        if mode == 1 and events:
            self.index = next((i for i,e in enumerate(events) if not e.rest and not e.tie and e.pitch is None), min(self.index, len(events)-1))
        self._selection()
        self._at_selected()
        self._focus()

    def _use_as_melody(self):
        if self.variant is None and self.voice != self.project.melody:
            before = self._capture()
            self.project.melody = self.voice
            self._commit(before)

    def _append(self, duration, shifted=False):
        if self.project is None or self.variant is not None:
            return
        before = self._capture()
        if shifted or self.dot.isChecked():
            duration = duration * 3 // 2
        events = self._track()
        events.append(Event(duration, rest=self.rest.isChecked()))
        self.index = len(events)-1
        self._commit(before)

    def _current(self):
        if self.project is not None and self.variant is None:
            events = self._track()
            if 0 <= self.index < len(events):
                return events[self.index]
        return None

    def _notice(self, message):
        self.status.setText(message)
        self._focus()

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
        event = self._current()
        if event is None or not 0 < first < event.duration:
            return
        before = self._capture()
        second = deepcopy(event)
        second.duration -= first
        second.tie = False
        event.duration = first
        self._track().insert(self.index+1, second)
        self._commit(before)

    def _merge(self):
        event = self._current()
        if event is None or self.index+1 >= len(self._track()):
            self._notice("Select the first of two adjacent slots to merge.")
            return
        events = self._track()
        following = events[self.index+1]
        keep = event
        if event.rest != following.rest or (event.pitch is not None and following.pitch is not None and event.pitch != following.pitch):
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Merge slots")
            dialog.setText("The slots contain different material. Which should the merged slot retain?")
            first = dialog.addButton("First slot", QMessageBox.ButtonRole.AcceptRole)
            second = dialog.addButton("Second slot", QMessageBox.ButtonRole.AcceptRole)
            dialog.addButton(QMessageBox.StandardButton.Cancel)
            dialog.exec()
            if dialog.clickedButton() == second:
                keep = following
            elif dialog.clickedButton() != first:
                return
        elif event.pitch is None and following.pitch is not None:
            keep = following
        before = self._capture()
        merged = deepcopy(keep)
        merged.duration = event.duration + following.duration
        merged.tie = event.tie and not merged.rest and (event.pitch is None or merged.pitch == event.pitch)
        events[self.index:self.index+2] = [merged]
        self._sync_ties(events)
        self._commit(before)

    @staticmethod
    def _sync_ties(events):
        for i,e in enumerate(events):
            if e.tie:
                if i == 0 or events[i-1].rest or e.rest:
                    e.tie = False
                else:
                    e.pitch, e.spelling = events[i-1].pitch, events[i-1].spelling

    def _tie(self):
        event = self._current()
        if event is None or self.index == 0 or event.rest or self._track()[self.index-1].rest:
            self._notice("To tie, select the later of two adjacent sounding slots.")
            return
        prev = self._track()[self.index-1]
        if not event.tie and event.pitch is not None and event.pitch != prev.pitch:
            if QMessageBox.question(self, "Tie pitches", "Replace this pitch with the preceding pitch and tie the two slots?") != QMessageBox.StandardButton.Yes:
                return
        before = self._capture()
        event.tie = not event.tie
        self._sync_ties(self._track())
        self._commit(before)

    def _convert_rest(self):
        event = self._current()
        if event is None:
            return
        before = self._capture()
        event.rest = not event.rest
        event.tie = False
        event.pitch = None
        event.spelling = ""
        self._sync_ties(self._track())
        self._commit(before)

    def _copy_dialog(self):
        if not self._track() or self.variant is not None:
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
                boxes[voice].setChecked(not self.project.tracks[voice])
                layout.addWidget(boxes[voice])
        hint = QLabel("Replaces the selected rhythms. Existing pitches at matching attacks are retained.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec():
            self._copy_to([v for v,box in boxes.items() if box.isChecked()])

    def _copy_to(self, voices):
        if not voices or self.variant is not None:
            return
        before = self._capture()
        for v in voices:
            if v == self.voice:
                continue
            old = self.project.tracks[v]
            old_attacks = {}
            t = 0
            for event in old:
                if not event.rest and not event.tie:
                    old_attacks[t] = (event.pitch,event.spelling)
                t += event.duration
            new = []
            t = 0
            for event in self._track():
                pitch, spelling = old_attacks.get(t, (None,"")) if not event.rest and not event.tie else (None,"")
                new.append(Event(event.duration, pitch, event.rest, event.tie, spelling))
                t += event.duration
            self._sync_ties(new)
            self.project.tracks[v] = new
        # Copying over a longer target can shorten the project.
        length = max(1,self.project.length)
        self.project.chords = {t:c for t,c in self.project.chords.items() if t < length}
        self.project.phrases = [t for t in self.project.phrases if t < length]
        if self.project.refrain is not None and self.project.refrain >= length:
            self.project.refrain = None
        self._commit(before)

    def _move(self, direction):
        events = self._track()
        if not events:
            return
        self._set_voice(self.voice, max(0, min(len(events)-1, self.index+direction)))
        self._focus()

    def _find_blank(self):
        for i,e in enumerate(self._track()):
            if not e.rest and not e.tie and e.pitch is None:
                self._set_voice(self.voice, i)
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
        if self.variant is not None or self.project is None:
            return False
        events = self._track()
        if not events or self.index >= len(events):
            self._notice("Choose a sounding rhythm slot before entering another pitch.")
            return False
        try:
            pitch = parse_pitch(name)
        except ValueError as error:
            self._notice(str(error))
            return False
        event = events[self.index]
        if event.rest or event.tie:
            self._notice("Select a new attack. Rests remain silent and ties take the preceding pitch.")
            return False
        spelling = name[0].upper() + name[1:].replace("♯","#").replace("♭","b").replace("♮","")
        before = self._capture()
        tick = sum(e.duration for e in events[:self.index])
        self._last_input = (self.voice, tick)
        event.pitch, event.spelling = pitch, spelling
        self._sync_ties(events)
        self.index = next((i for i in range(self.index+1,len(events)) if not events[i].rest and not events[i].tie), len(events))
        self._commit(before)
        self.pitch_changed.emit(self.voice, tick)
        return True

    def _configure_chords(self):
        self.chord.clear()
        self.chord.addItem("Auto chord", "")
        choices = ("I","IV","V") if self.project.mode == "major" else ("i","iv","V")
        for name in choices:
            self.chord.addItem(name, name)

    def _refresh_points(self):
        marks = {0, *self.project.phrases, *self.project.chords, *default_chords(self.project)}
        if self.project.refrain is not None:
            marks.add(self.project.refrain)
        for events in self.project.tracks.values():
            t = 0
            for event in events:
                marks.add(t)
                t += event.duration
        # Also offer notated beats through a long sustain, independent of the
        # automatic grid (which accounts for bass attacks).
        unit = 4 * PPQ // self.project.denominator
        first = self.project.pickup % unit
        marks.update(range(first, self.project.length, unit))
        self.point.blockSignals(True)
        self.point.clear()
        for tick in sorted(marks):
            if tick >= max(1,self.project.length):
                continue
            tags = []
            if tick in self.project.chords:
                tags.append(self.project.chords[tick] or "auto")
            if tick in self.project.phrases:
                tags.append("phrase")
            if tick == self.project.refrain:
                tags.append("refrain")
            label = location(self.project,tick)
            self.point.addItem(label + ("  ·  "+", ".join(tags) if tags else ""),tick)
        self.point.setCurrentIndex(max(0,self.point.findData(self._position)))
        self.point.blockSignals(False)
        self._point_changed()

    def _point_changed(self):
        if self.project is None or self.point.currentIndex() < 0:
            return
        self._position = self.point.currentData()
        label = self.project.chords.get(self._position,"")
        self.chord.setCurrentIndex(max(0,self.chord.findData(label)))

    def _at_selected(self):
        index = self.point.findData(self.selected_tick())
        if index >= 0:
            self.point.setCurrentIndex(index)

    def _can_mark(self):
        if self.variant is None and self.project.length and 0 <= self._position < self.project.length:
            return True
        self._notice("Enter a rhythm before adding markers.")
        return False

    def _suggest_grid(self):
        if not self._can_mark():
            return
        before = self._capture()
        # Preserve the user's pins at custom/off-beat positions.
        new = default_chords(self.project)
        new.update({t:ch for t,ch in self.project.chords.items() if ch})
        if new != self.project.chords:
            self.project.chords = new
            self._commit(before)

    def _set_chord(self):
        if not self._can_mark():
            return
        label = self.chord.currentData()
        if self.project.chords.get(self._position) == label:
            return
        before = self._capture()
        if not self.project.chords:
            self.project.chords.update(default_chords(self.project))
        self.project.chords[self._position] = label
        self._commit(before)

    def _remove_chord(self):
        if not self._can_mark():
            return
        if self._position == 0:
            self._notice("The first chord starts at the beginning. Choose Auto chord to release its pin.")
            return
        before = self._capture()
        grid = self.project.chords.copy() if self.project.chords else default_chords(self.project)
        if self._position not in grid:
            self._notice("There is no chord change at this position.")
            return
        del grid[self._position]
        self.project.chords = grid
        self._commit(before)

    def _phrase(self):
        if not self._can_mark():
            return
        t = self._position
        if t == 0:
            self._notice("The first phrase always begins at the start of the score.")
            return
        before = self._capture()
        points = set(self.project.phrases)
        if t in points:
            points.remove(t)
        else:
            points.add(t)
        self.project.phrases = sorted(points)
        self._commit(before)

    def _refrain(self):
        if self._can_mark():
            before = self._capture()
            self.project.refrain = None if self.project.refrain == self._position else self._position
            self._commit(before)

    def end_wheel(self):
        self._wheel_timer.stop()
        self._wheel_unit = None
        self._wheel_delta = 0
        self._wheel_edited = False

    def _wheel(self, event, mode):
        unit = self.preferences.wheel_action(event, mode)
        if not unit or not self.staff.hasFocus():
            self.end_wheel()
            return False
        if event.phase() == Qt.ScrollPhase.ScrollBegin or self._wheel_unit != unit:
            self.end_wheel()
        if event.phase() == Qt.ScrollPhase.ScrollEnd:
            self.end_wheel()
            event.accept()
            return True
        raw = event.angleDelta().y()
        if not raw:
            # Pixel-only trackpads use about 40 pixels per standard notch.
            raw = event.pixelDelta().y() * 3
        if not raw:
            return False
        # Consume momentum without applying more edits after the fingers lift.
        if event.phase() != Qt.ScrollPhase.ScrollMomentum:
            self._wheel_unit = unit
            self._wheel_timer.start()
            self._wheel_delta += -raw if self.preferences.reverse else raw
            steps = int(self._wheel_delta / self.preferences.threshold)
            self._wheel_delta -= steps * self.preferences.threshold
            if steps:
                grouped = self.preferences.group and self._wheel_edited
                if self._transpose(unit, steps, grouped):
                    self._wheel_edited = True
        event.accept()
        return True

    def editable_chain(self):
        first, stop = tie_bounds(self._track(), self.index)
        if self._track()[first].rest or self._track()[first].pitch is None:
            raise ValueError("Select a pitched note. Rests and empty slots stay silent.")
        if self.variant is not None:
            if self.variant.source != self.project.fingerprint():
                raise ValueError("This version is from an earlier score. Generate a current setting to edit it.")
            entered = self.project.tracks[self.voice]
            if self.voice == self.project.melody or any(e.pitch is not None for e in entered[first:stop]):
                raise ValueError("This is an entered pitch. Choose Edit source to change it.")
        return first, stop

    def _transpose(self, unit, steps, grouped=False):
        try:
            self.editable_chain()
            if self.variant is None:
                before = None if grouped else self._capture()
                adjust_pitch(self.project, self.project.tracks, self.voice, self.index, unit, steps)
                self._commit(before, tuning=True)
                self.pitch_changed.emit(self.voice, self.selected_tick())
            else:
                variant = deepcopy(self.variant)
                adjust_pitch(self.project, variant.tracks, self.voice, self.index, unit, steps)
                if self.allow_variant_edit and not self.allow_variant_edit():
                    return False
                self.commit_variant(variant, grouped=grouped)
        except ValueError as exc:
            self._notice(str(exc))
            return False
        low, high = RANGES[VOICES.index(self.voice)]
        if not low <= self._track()[self.index].pitch <= high:
            self.status.setText(self.status.text() + f"  ·  Outside the usual {NAMES[self.voice].lower()} range")
        return True

    def _jump_blank(self, direction):
        line = self._track()
        end = len(line) if direction > 0 else -1
        for index in range(self.index + direction, end, direction):
            event = line[index]
            if event.pitch is None and not event.rest and not event.tie:
                self._set_voice(self.voice, index)
                return
        self._notice("No unpitched attack in that direction.")

    def _jump_last_input(self):
        if self._last_input:
            voice, tick = self._last_input
            line = self.project.tracks[voice]
            index = held_position(self.project.tracks, voice, tick)
            if index is not None and line[index].pitch is not None:
                self._set_voice(voice, index)
                return
        self._notice("Enter a pitch first.")

    def _shortcut(self, command):
        unit, _, direction = command.rpartition("_")
        if unit in self.preferences.wheels:
            self._transpose(unit, 1 if direction == "up" else -1)
        elif command.startswith("voice_"):
            self._switch_voice(direction)
        elif command in ("rhythm", "pitch", "form"):
            if self.variant is not None:
                self._request_source()
            self.tabs.setCurrentIndex(("rhythm", "pitch", "form").index(command))
            self._focus()
        elif command in ("previous_blank", "next_blank"):
            self._jump_blank(1 if command == "next_blank" else -1)
        elif command == "last_pitch":
            self._jump_last_input()
        elif command == "tie":
            self._tie()
        elif command == "merge":
            self._merge()
        elif command == "split":
            self._split_dialog()
        else:
            self.command_requested.emit(command)

    def eventFilter(self, obj, event):
        if self.project is None:
            return False
        kind = event.type()
        # QMenuBar interprets Alt + a wheel turn as a lone Alt press. Keep
        # focus here for repeated half steps. Menu mnemonics still work.
        if (kind == QEvent.Type.ShortcutOverride and event.key() == Qt.Key.Key_Alt
                and self.staff.hasFocus() and "Alt+Wheel" in self.preferences.wheels.values()):
            event.accept()
            return True
        if kind in (QEvent.Type.FocusOut, QEvent.Type.MouseButtonPress):
            self.end_wheel()
        if kind == QEvent.Type.KeyRelease and event.key() in (
                Qt.Key.Key_Control, Qt.Key.Key_Alt, Qt.Key.Key_Shift, Qt.Key.Key_Meta):
            self.end_wheel()
        if kind not in (QEvent.Type.Wheel, QEvent.Type.KeyPress):
            return False
        mode_name = "variant" if self.variant else ("rhythm", "pitch", "form")[self.tabs.currentIndex()]
        if kind == QEvent.Type.Wheel:
            if obj in (self.staff, self.staff.viewport(), self.staff.canvas):
                return self._wheel(event, mode_name)
            return False
        self.end_wheel()
        command = self.preferences.key_action(event, mode_name)
        if command:
            if not event.isAutoRepeat() or command.endswith(("_up", "_down", "_blank")):
                self._shortcut(command)
            return True
        key = event.key()
        mods = event.modifiers()
        k = Qt.Key
        if mods & Qt.KeyboardModifier.AltModifier:
            return False
        ctrl = mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        if ctrl:
            if key == k.Key_Z:
                self.redo() if shift else self.undo()
                return True
            if key == k.Key_Y and not shift:
                self.redo()
                return True
            return False
        if not shift and key == k.Key_Backspace:
            self.undo()
            return True
        mode = self.tabs.currentIndex() if self.variant is None else -1
        if mode == 0:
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
            if not shift and key in (k.Key_Up,k.Key_Down):
                self.octave.setValue(self.octave.value() + (1 if key == k.Key_Up else -1))
                return True
        if not shift and key in (k.Key_Left, k.Key_Right):
            self._move(1 if key == k.Key_Right else -1)
            return True
        return super().eventFilter(obj,event)
