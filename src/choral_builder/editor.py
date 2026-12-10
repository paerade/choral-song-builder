"""Keyboard-first source-score editor. Previewing a variant never edits the source."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from fractions import Fraction

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .model import (
    FERMATA_DEFAULT, FERMATA_RANGE, PPQ, VOICES, Event, Project, Variant, chord_reach,
    default_chords, degree, delete_slot, event_starts, extend_chords, insert_slot, location,
    note_name, parse_pitch, trim_marks,
)
from .staff import StaffView
from .theory import triads


NAMES = {"S": "Soprano", "A": "Alto", "T": "Tenor", "B": "Bass"}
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
    intro_end: int
    fermatas: dict
    selection: _Selection

    @classmethod
    def capture(cls, project, voice, index):
        return cls(
            deepcopy(project.tracks), project.chords.copy(), project.phrases.copy(),
            project.refrain, project.melody, project.intro_end, project.fermatas.copy(),
            _Selection(voice, index),
        )

    def restore(self, project):
        project.tracks = deepcopy(self.tracks)
        project.chords = self.chords.copy()
        project.phrases = self.phrases.copy()
        project.refrain = self.refrain
        project.melody = self.melody
        project.intro_end = self.intro_end
        project.fermatas = self.fermatas.copy()


class Editor(QWidget):
    changed = Signal()
    source_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project = None
        self.variant = None
        self.voice = "S"
        self.index = 0
        self._past = []
        self._future = []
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
        self.insert = QCheckBox("Insert before selection")
        self.insert.setToolTip("Durations go in front of the selected slot instead of at the end. "
                               "Every voice makes the same room.")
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
        tip = QLabel("With the score focused, 1–6 append durations, Shift dots the entry, R toggles rests, Delete removes the selected slot and Backspace undoes. Click a slot to edit it.")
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
        form = QHBoxLayout()
        layout.addLayout(form)
        _button("Stanza start / clear", self._stanza_start, form).setToolTip(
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
        tip = QLabel("Auto lets the harmonizer choose among I, IV and V; any other triad can be pinned. Phrase starts shape the cadences and the phrase introductions. A stanza start marks what comes before it as a written introduction, and the refrain runs from its start to the end.")
        tip.setWordWrap(True)
        layout.addWidget(tip)
        self.tabs.addTab(page, "Harmony and form")

    def load_project(self, project: Project):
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

    def show_variant(self, variant_or_none: Variant | None):
        self.variant = variant_or_none
        preview = self.variant is not None
        self.tabs.setEnabled(not preview)
        self.tabs.setVisible(not preview)
        self.melody_button.setEnabled(not preview)
        self.source_button.setVisible(preview)
        self.banner.setVisible(preview)
        if preview:
            self.banner.setText(f"Previewing {self.variant.name} • read-only")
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
        return sum(e.duration for e in self._track()[:self.index])

    def _focus(self):
        self.staff.setFocus(Qt.FocusReason.OtherFocusReason)

    def _capture(self):
        return _EditState.capture(self.project, self.voice, self.index)

    def _commit(self, before):
        # Marks the edit left beyond the score or on a vanished note go, and a
        # pinned chord grid keeps pace with the rhythm entered after it.
        trim_marks(self.project)
        extend_chords(self.project, chord_reach(before.tracks, before.melody))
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
        self._refresh()
        self.changed.emit()
        self._focus()

    def undo(self):
        self._restore(self._past, self._future)

    def redo(self):
        self._restore(self._future, self._past)

    def _refresh(self):
        self.staff.set_score(self.project, self.variant)
        self.voice_box.blockSignals(True)
        self.voice_box.setCurrentIndex(VOICES.index(self.voice))
        self.voice_box.blockSignals(False)
        self.octave.setValue(self._octaves[self.voice])
        self.melody_label.setText(f"Melody: {NAMES[self.project.melody]}")
        self.melody_button.setEnabled(self.variant is None and self.project.melody != self.voice)
        self.undo_button.setEnabled(self.variant is None and bool(self._past))
        self.redo_button.setEnabled(self.variant is None and bool(self._future))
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

    def _set_voice(self, voice, index):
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
            tick = self.selected_tick()
            voice = self.voice_box.currentData()
            events = (self.variant or self.project).tracks[voice]
            start = 0
            index = max(0, len(events)-1)
            for i,event in enumerate(events):
                if tick < start + event.duration:
                    index = i
                    break
                start += event.duration
            self._set_voice(voice, index)
            self._focus()

    def _mode_changed(self, mode):
        if self.project is None:
            return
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
        if self.insert.isChecked() and self.index < len(events):
            insert_slot(self.project, self.voice, self.index, duration, self.rest.isChecked())
            self.index += 1  # Stay on the slot the new one went in front of.
        else:
            events.append(Event(duration, rest=self.rest.isChecked()))
            self.index = len(events)-1
        self._commit(before)

    def _delete(self):
        if self._current() is None:
            self._notice("Select the slot to delete.")
            return
        before = self._capture()
        delete_slot(self.project, self.voice, self.index)
        self.index = min(self.index, max(0, len(self._track())-1))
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
        # Copying over a longer target can shorten the project; _commit trims the marks.
        self._commit(before)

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
        event.pitch, event.spelling = pitch, spelling
        self._sync_ties(events)
        self.index = next((i for i in range(self.index+1,len(events)) if not events[i].rest and not events[i].tie), len(events))
        self._commit(before)
        return True

    def _configure_chords(self):
        self.chord.clear()
        self.chord.addItem("Auto chord", "")
        for name in triads(self.project):
            self.chord.addItem(name, name)

    def _refresh_points(self):
        marks = {0, *self.project.phrases, *self.project.chords, *default_chords(self.project),
                 *self.project.fermatas, self.project.intro_end}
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
            if tick and tick == self.project.intro_end:
                tags.append("stanza start")
            if tick in self.project.fermatas:
                tags.append(f"fermata ×{self.project.fermatas[tick]:g}")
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
        if self._position in self.project.fermatas:
            self.hold.setValue(self.project.fermatas[self._position])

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
        if not self._can_mark():
            return
        if self.project.refrain != self._position and self._position <= self.project.intro_end:
            self._notice("The refrain has to start after the stanza does.")
            return
        before = self._capture()
        self.project.refrain = None if self.project.refrain == self._position else self._position
        self._commit(before)

    def _stanza_start(self):
        if not self._can_mark():
            return
        tick = self._position
        if tick == 0:
            self._notice("Select the first note of the stanza. Everything before it becomes the introduction.")
            return
        if self.project.intro_end != tick and self.project.refrain is not None and self.project.refrain <= tick:
            self._notice("The stanza has to start before the refrain does.")
            return
        before = self._capture()
        self.project.intro_end = 0 if self.project.intro_end == tick else tick
        self._commit(before)

    def _fermata(self):
        if not self._can_mark():
            return
        tick = self._position
        if tick not in event_starts(self.project.tracks[self.project.melody]):
            self._notice("A fermata sits on a melody note or rest. Select the position where one starts.")
            return
        factor = round(self.hold.value(), 1)
        before = self._capture()
        if self.project.fermatas.get(tick) == factor:
            del self.project.fermatas[tick]
        else:
            self.project.fermatas[tick] = factor
        self._commit(before)

    def select_tick(self, voice, tick):
        """Select the slot sounding at a tick. An unknown voice keeps the active one."""
        if self.project is None:
            return
        voice = voice if voice in VOICES else self.voice
        events = (self.variant or self.project).tracks[voice]
        start, index = 0, max(0, len(events)-1)
        for i, event in enumerate(events):
            if tick < start + event.duration:
                index = i
                break
            start += event.duration
        self._set_voice(voice, index)
        self._focus()

    def eventFilter(self, obj, event):
        if event.type() != QEvent.Type.KeyPress or self.project is None or self.variant is not None:
            return super().eventFilter(obj,event)
        key = event.key()
        mods = event.modifiers()
        k = Qt.Key
        ctrl = mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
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
        if mode in (0,1) and key in (k.Key_Left,k.Key_Right):
            self._move(1 if key == k.Key_Right else -1)
            return True
        return super().eventFilter(obj,event)
