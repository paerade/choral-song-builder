"""Score shortcuts and per-user keyboard, wheel and audition preferences."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json

from PySide6.QtCore import QEvent, QKeyCombination, QSettings, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget,
    QVBoxLayout, QWidget,
)

from .model import Project, note_name
from .pitch import shifted_pitch


EDITABLE = frozenset(("rhythm", "pitch", "form"))
PREVIEW = frozenset(("preview",))
SCORE = EDITABLE | PREVIEW
RHYTHM = frozenset(("rhythm",))
PITCH = frozenset(("pitch",))
MOD = Qt.KeyboardModifier
KEY = Qt.Key
PORTABLE = QKeySequence.SequenceFormat.PortableText
MODIFIERS = MOD.ControlModifier | MOD.ShiftModifier | MOD.AltModifier | MOD.MetaModifier
MODIFIER_KEYS = {KEY.Key_Control, KEY.Key_Alt, KEY.Key_Shift, KEY.Key_Meta, KEY.Key_AltGr}
NUMPAD_NAVIGATION = (
    KEY.Key_End, KEY.Key_Down, KEY.Key_PageDown, KEY.Key_Left, KEY.Key_Clear, KEY.Key_Right,
)
STORAGE_KEY = "editor/shortcuts-v1"
THRESHOLDS = {240: "Fine · two notches per step", 120: "Standard · one step per notch",
              60: "Fast · two steps per notch"}
FEEDBACK = {"off": "Off", "note": "Selected note", "chord": "Sounding chord"}


@dataclass(frozen=True)
class Command:
    name: str
    label: str
    default: str
    category: str
    modes: frozenset = SCORE
    wheel: bool = False


PITCH_UNITS = (
    ("whole", "Whole step", "Ctrl", "Ctrl+Wheel"),
    ("half", "Half step", "Alt", "Alt+Wheel"),
    ("octave", "Octave", "Ctrl+Shift", ""),
    ("scale", "Scale degree", "Shift", ""),
)
COMMANDS = []
for unit, label, modifier, wheel_default in PITCH_UNITS:
    for direction in ("Up", "Down"):
        COMMANDS.append(Command(f"{unit}_{direction.lower()}", f"{label} {direction.lower()}",
                                f"{modifier}+{direction}", "Pitch editing", EDITABLE))
    COMMANDS.append(Command(unit, f"{label} · wheel", wheel_default, "Pitch editing", EDITABLE, wheel=True))

COMMANDS.extend([
    Command("voice_S", "Select soprano", "Ctrl+1", "Navigation"),
    Command("voice_A", "Select alto", "Ctrl+2", "Navigation"),
    Command("voice_T", "Select tenor", "Ctrl+3", "Navigation"),
    Command("voice_B", "Select bass", "Ctrl+4", "Navigation"),
    Command("previous_blank", "Previous unpitched note", "Shift+Left", "Navigation", EDITABLE),
    Command("next_blank", "Next unpitched note", "Shift+Right", "Navigation", EDITABLE),
    Command("last_pitch", "Select last entered pitch", "F6", "Navigation", EDITABLE),
    Command("rhythm", "Open Rhythm", "F2", "Navigation", EDITABLE),
    Command("pitch", "Open Pitch", "F3", "Navigation", EDITABLE),
    Command("form", "Open Harmony and form", "F4", "Navigation", EDITABLE),
    Command("tie", "Tie or untie", "T", "Rhythm entry", RHYTHM),
    Command("split", "Split selected slot", "S", "Rhythm entry", RHYTHM),
    Command("merge", "Merge with next slot", "M", "Rhythm entry", RHYTHM),
    Command("generate", "Generate SATB", "Ctrl+H", "Harmony", EDITABLE),
    Command("voicing", "Alternate voicing", "V", "Harmony", EDITABLE),
    Command("progression", "Alternate progression", "P", "Harmony", EDITABLE),
    Command("gaps", "Harmonize gaps", "Ctrl+Shift+H", "Harmony", EDITABLE),
    Command("check", "Check displayed score", "F7", "Harmony"),
    Command("previous", "Previous suggestion", "PgUp", "Suggestions", PREVIEW),
    Command("next", "Next suggestion", "PgDown", "Suggestions", PREVIEW),
    Command("accept", "Accept suggestion", "Ctrl+Enter", "Suggestions", PREVIEW),
    Command("reject", "Reject suggestion", "Ctrl+Backspace", "Suggestions", PREVIEW),
    Command("play", "Play from selection or stop", "Space", "Playback"),
    Command("phrase", "Play selected phrase", "Shift+Space", "Playback"),
    Command("chord", "Hear sounding chord", "Enter", "Playback"),
    Command("note", "Hear selected note", "Shift+Enter", "Playback"),
    Command("export", "Arrange and export MIDI", "Ctrl+Shift+E", "Project", EDITABLE),
])
BY_NAME = {command.name: command for command in COMMANDS}

# A shortcut is reserved only in the contexts where the editor consumes it.
# Shift plus a number may arrive as punctuation, depending on the keyboard.
FIXED = [
    ("New score", "Ctrl+N", SCORE), ("Open score", "Ctrl+O", SCORE),
    ("Save", "Ctrl+S", SCORE), ("Save as", "Ctrl+Shift+S", SCORE),
    ("Keyboard & Mouse", "Ctrl+,", SCORE), ("Undo", "Ctrl+Z", EDITABLE),
    ("Undo", "Backspace", EDITABLE), ("Redo", "Ctrl+Y", EDITABLE),
    ("Redo", "Ctrl+Shift+Z", EDITABLE), ("Previous slot", "Left", SCORE),
    ("Next slot", "Right", SCORE), ("Toggle rest entry", "R", RHYTHM),
    ("Delete slot", "Del", RHYTHM),
    ("Lock or unlock harmony note", "L", PITCH), ("Clear pitch", "Del", PITCH),
    ("Raise entry octave", "Up", PITCH), ("Lower entry octave", "Down", PITCH),
    ("Cancel chord-note choices", "Esc", EDITABLE),
]
RESERVED = {(key, modes): label for label, key, modes in FIXED}
for digit, symbol in zip("123456", "!@#$%^"):
    for binding in (digit, "Shift+" + digit, "Shift+" + symbol, symbol):
        RESERVED[binding, RHYTHM] = "Duration entry"
for letter in "ABCDEFG":
    RESERVED[letter, PITCH] = RESERVED["Shift+" + letter, PITCH] = "Pitch entry"
RESERVED["Shift+R", RHYTHM] = "Rest entry"
RESERVED["Shift+L", PITCH] = "Lock or unlock harmony note"
for key in ("Shift+Del", "Delete", "Shift+Delete"):
    RESERVED[key, RHYTHM] = "Delete slot"
    RESERVED[key, PITCH] = "Clear pitch"
for shortcut in ("Tab", "Shift+Tab", "Backtab", "Shift+Backtab", "Esc", "Alt+F4",
                 "Alt+F", "Alt+E", "Alt+H", "Alt+S"):
    RESERVED[shortcut, SCORE] = "Menu or window navigation"


def _key_name(key, modifiers):
    if key in MODIFIER_KEYS or key in (0, KEY.Key_unknown):
        return ""
    if key == KEY.Key_Return:
        key = KEY.Key_Enter
    try:
        combo = QKeyCombination(modifiers & MODIFIERS, KEY(key))
    except (TypeError, ValueError, OverflowError):
        return ""
    return QKeySequence(combo).toString(PORTABLE)


def _wheel_name(event):
    mods = event.modifiers() & MODIFIERS
    if mods == MOD.NoModifier:
        return ""
    return _key_name(KEY.Key_Up, mods).removesuffix("Up") + "Wheel"


def _canonical(binding, wheel):
    if not isinstance(binding, str) or not binding:
        return ""
    if wheel:
        if not binding.endswith("+Wheel"):
            return ""
        binding = binding.removesuffix("Wheel") + "Up"
    sequence = QKeySequence.fromString(binding, PORTABLE)
    if sequence.count() != 1:
        return ""
    key = sequence[0]
    result = _key_name(key.key(), key.keyboardModifiers())
    if wheel and result.endswith("+Up"):
        return result.removesuffix("Up") + "Wheel"
    return "" if wheel else result


def _default_map(wheel):
    return {entry.name: entry.default for entry in COMMANDS if entry.wheel == wheel}


@dataclass
class Shortcuts:
    keys: dict[str, str] = field(default_factory=lambda: _default_map(False))
    wheels: dict[str, str] = field(default_factory=lambda: _default_map(True))
    feedback: str = "note"
    reverse: bool = False
    group: bool = True
    threshold: int = 120

    @classmethod
    def load(cls, store=None):
        store = store if store is not None else QSettings("Choral Song Builder", "Choral Song Builder")
        prefs = cls()
        try:
            values = json.loads(store.value(STORAGE_KEY, "{}"))
        except (TypeError, ValueError):
            return prefs
        if not isinstance(values, dict):
            return prefs
        for name in ("reverse", "group"):
            if type(values.get(name)) is bool:
                setattr(prefs, name, values[name])
        if isinstance(values.get("feedback"), str) and values["feedback"] in FEEDBACK:
            prefs.feedback = values["feedback"]
        if type(values.get("threshold")) is int and values["threshold"] in THRESHOLDS:
            prefs.threshold = values["threshold"]
        for name in ("keys", "wheels"):
            saved = values.get(name)
            if not isinstance(saved, dict):
                continue
            bindings = getattr(prefs, name)
            custom = set()
            for action in bindings:
                if action not in saved:
                    continue
                binding = saved[action]
                canonical = _canonical(binding, name == "wheels")
                if binding == "" or (canonical and not prefs.reserved(action, canonical)):
                    bindings[action] = canonical
                    if canonical != BY_NAME[action].default:
                        custom.add(action)
            # Existing personal shortcuts take precedence over newly added defaults.
            # A former view-specific shortcut may now overlap an editing shortcut.
            taken = {}
            for action in sorted(bindings, key=lambda command: command not in custom):
                binding = bindings[action]
                if not binding:
                    continue
                modes = taken.setdefault(binding, set())
                if modes & BY_NAME[action].modes:
                    bindings[action] = ""
                else:
                    modes.update(BY_NAME[action].modes)
        return prefs

    def save(self, store=None):
        store = store if store is not None else QSettings("Choral Song Builder", "Choral Song Builder")
        store.setValue(STORAGE_KEY, json.dumps(vars(self), sort_keys=True))
        store.sync()
        if store.status() != QSettings.Status.NoError:
            raise OSError("Unable to save your keyboard and mouse preferences.")

    def key_action(self, event, mode):
        mods = event.modifiers()
        if (mode == "rhythm" and mods & MOD.KeypadModifier and
                mods & MODIFIERS == MOD.ShiftModifier and event.key() in NUMPAD_NAVIGATION):
            return None
        name = _key_name(event.key(), mods)
        if not name:
            return None
        return next((action for action, key in self.keys.items()
                     if key == name and mode in BY_NAME[action].modes), None)

    def wheel_action(self, event, mode):
        if mode not in EDITABLE:
            return None
        name = _wheel_name(event)
        if not name:
            return None
        return next((action for action, wheel in self.wheels.items() if wheel == name), None)

    def binding(self, action):
        return (self.wheels if BY_NAME[action].wheel else self.keys)[action]

    def label(self, action):
        """Return the active shortcut(s) for an action tooltip."""
        if action in self.wheels:
            return self.wheels[action]
        key = self.keys[action]
        unit, _, direction = action.rpartition("_")
        if unit in self.wheels and self.wheels[unit]:
            if self.reverse:
                direction = "down" if direction == "up" else "up"
            return " or ".join(filter(None, (key, self.wheels[unit] + " " + direction)))
        return key

    def reserved(self, action, binding):
        if not binding or BY_NAME[action].wheel:
            return None
        modes = BY_NAME[action].modes
        return next((label for (key, active), label in RESERVED.items()
                     if key == binding and modes & active), None)

    def conflicts(self, action, binding):
        if not binding:
            return []
        command = BY_NAME[action]
        bindings = self.wheels if command.wheel else self.keys
        return [name for name, value in bindings.items() if name != action and
                value == binding and command.modes & BY_NAME[name].modes]


class _Recorder(QDialog):
    """Capture one key combination or a modified vertical wheel gesture."""

    def __init__(self, command, parent):
        super().__init__(parent)
        self.command = command
        self.binding = ""
        self.setWindowTitle("Record shortcut")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        heading = QLabel(command.label)
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)
        self.prompt = QLabel("Hold a modifier and roll the wheel here."
                             if command.wheel else "Press a key or key combination.")
        layout.addWidget(self.prompt)
        hint = QLabel("Press Esc to cancel.")
        hint.setObjectName("muted")
        layout.addWidget(hint)
        self.setMinimumWidth(390)

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == KEY.Key_Escape:
                self.reject()
            elif not self.command.wheel and not event.isAutoRepeat():
                self.binding = _key_name(event.key(), event.modifiers())
                if self.binding:
                    self.accept()
            return True
        return super().event(event)

    def wheelEvent(self, event):
        event.accept()
        if self.command.wheel and (event.angleDelta().y() or event.pixelDelta().y()):
            self.binding = _wheel_name(event)
            if self.binding:
                self.accept()
            else:
                self.prompt.setText("Plain scrolling is reserved. Hold Ctrl, Alt or Shift.")


class _TestStrip(QLabel):
    """Try a wheel binding on a private C-major pitch, including fractional deltas."""

    def __init__(self, preferences):
        super().__init__()
        self.preferences = preferences
        self.project = Project("Wheel test")
        self.setStyleSheet("background: #e4f2eb; color: #195342; padding: 12px; border-radius: 5px;")
        self.setWordWrap(True)
        self.setMinimumHeight(65)
        self.idle = QTimer(self)
        self.idle.setSingleShot(True)
        self.idle.timeout.connect(self.clear_delta)
        self.reset()

    def reset(self):
        self.pitch = 64
        self.setText("E4    ·    Try a modified wheel gesture here.")
        self.clear_delta()

    def clear_delta(self):
        self.delta = 0
        self.unit = None

    def wheelEvent(self, event):
        event.accept()
        unit = self.preferences.wheel_action(event, "pitch")
        if event.phase() in (Qt.ScrollPhase.ScrollEnd, Qt.ScrollPhase.ScrollMomentum):
            self.clear_delta()
            return
        if unit != self.unit or event.phase() == Qt.ScrollPhase.ScrollBegin:
            self.clear_delta()
        if not unit:
            self.setText(f"{note_name(self.pitch)}    ·    No pitch command assigned to this gesture.")
            return
        self.unit = unit
        self.delta += event.angleDelta().y() or 3 * event.pixelDelta().y()
        self.idle.start(350)
        steps = int(self.delta / self.preferences.threshold)
        if not steps:
            return
        self.delta -= steps * self.preferences.threshold
        if self.preferences.reverse:
            steps *= -1
        before = note_name(self.pitch)
        try:
            self.pitch, after = shifted_pitch(self.project, self.pitch, unit, steps)
        except ValueError as error:
            self.setText(str(error))
        else:
            self.setText(f"{before}  →  {after}    ·    {self.preferences.wheels[unit]}")


class ShortcutDialog(QDialog):
    """Stage changes in a private copy until the user applies the entire profile."""

    def __init__(self, preferences, parent=None, *, store=None):
        super().__init__(parent)
        self.preferences = deepcopy(preferences)
        self.store = store
        self.setWindowTitle("Keyboard & Mouse")
        self.resize(740, 580)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self._shortcut_tab()
        self._wheel_tab()
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        reset = actions.addButton("Restore defaults", QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(self.restore_defaults)
        apply = actions.addButton("Apply", QDialogButtonBox.ButtonRole.AcceptRole)
        apply.setObjectName("primary")
        actions.accepted.connect(self.accept)
        actions.rejected.connect(self.reject)
        layout.addWidget(actions)
        self._reload()
        self.search.setFocus()

    def _shortcut_tab(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        self.tabs.addTab(page, "Shortcuts")
        filters = QHBoxLayout()
        self.category = QComboBox()
        self.category.addItems(["All commands", *dict.fromkeys(c.category for c in COMMANDS), "Fixed shortcuts"])
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Search commands or shortcuts")
        filters.addWidget(self.category)
        filters.addWidget(self.search, 1)
        layout.addLayout(filters)

        table = self.table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Action", "Shortcut", "Active in"])
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(27)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col in (1, 2):
            table.horizontalHeader().setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(table, 1)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.record = QPushButton("Record…")
        self.clear = QPushButton("Clear")
        self.reset = QPushButton("Reset selected")
        for button in (self.record, self.clear, self.reset):
            controls.addWidget(button)
            button.setAutoDefault(False)
        controls.addStretch()
        self.record.clicked.connect(self._record)
        self.clear.clicked.connect(lambda: self._assign(""))
        self.reset.clicked.connect(lambda: self._assign(self._command().default))
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setObjectName("muted")
        layout.addWidget(self.info)
        self.category.currentIndexChanged.connect(self._fill)
        self.search.textChanged.connect(self._fill)
        table.currentCellChanged.connect(self._selection)
        table.cellDoubleClicked.connect(self._record)

    def _wheel_tab(self):
        page = QWidget()
        self.tabs.addTab(page, "Wheel && sound")
        layout = QVBoxLayout(page)
        form = QFormLayout()
        layout.addLayout(form)
        self.feedback = QComboBox()
        for value, label in FEEDBACK.items():
            self.feedback.addItem(label, value)
        form.addRow("After a pitch change", self.feedback)
        self.sensitivity = QComboBox()
        for value, text in THRESHOLDS.items():
            self.sensitivity.addItem(text, value)
        form.addRow("Wheel sensitivity", self.sensitivity)
        self.reverse = QCheckBox("Reverse wheel direction")
        self.group = QCheckBox("Undo each continuous wheel movement as one edit")
        form.addRow("", self.reverse)
        form.addRow("", self.group)
        layout.addSpacing(14)
        title = QLabel("Try your wheel bindings")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        hint = QLabel("This visual check uses C major. Your score stays untouched.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.strip = _TestStrip(self.preferences)
        layout.addWidget(self.strip)
        self.wheel_help = QLabel()
        self.wheel_help.setWordWrap(True)
        layout.addWidget(self.wheel_help)
        reset = QPushButton("Reset to E4")
        reset.setAutoDefault(False)
        reset.clicked.connect(self.strip.reset)
        layout.addWidget(reset, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        self.feedback.currentIndexChanged.connect(self._wheel_options)
        self.sensitivity.currentIndexChanged.connect(self._wheel_options)
        self.reverse.toggled.connect(self._wheel_options)
        self.group.toggled.connect(self._wheel_options)

    def _wheel_options(self):
        p = self.preferences
        p.feedback = self.feedback.currentData()
        p.threshold = self.sensitivity.currentData()
        p.reverse = self.reverse.isChecked()
        p.group = self.group.isChecked()
        self.strip.clear_delta()

    def _reload(self):
        p = self.preferences
        for widget, value in [(self.sensitivity, p.threshold), (self.feedback, p.feedback),
                              (self.reverse, p.reverse), (self.group, p.group)]:
            widget.blockSignals(True)
            if isinstance(widget, QComboBox):
                widget.setCurrentIndex(widget.findData(value))
            else:
                widget.setChecked(value)
            widget.blockSignals(False)
        self.strip.preferences = p
        self.strip.reset()
        self._fill()

    def _command(self):
        item = self.table.item(self.table.currentRow(), 0)
        return BY_NAME.get(item.data(Qt.ItemDataRole.UserRole)) if item else None

    def _fill(self, *_):
        selected = self._command()
        selected_row = 0
        mode_names = {SCORE: "Score or suggestion", RHYTHM: "Rhythm", PITCH: "Pitch",
                      EDITABLE: "Editing score", PREVIEW: "Suggestion"}
        rows = [(command.label, self.preferences.binding(command.name), mode_names[command.modes],
                 command.category, command.name) for command in COMMANDS]
        rows.extend((label, key, mode_names[modes], "Fixed shortcuts", "") for label, key, modes in FIXED)
        rows.extend([
            ("Whole through thirty-second notes", "1 through 6", "Rhythm", "Fixed shortcuts", ""),
            ("Dotted duration", "Shift + 1 through 6", "Rhythm", "Fixed shortcuts", ""),
            ("Enter pitch", "A through G", "Pitch", "Fixed shortcuts", ""),
        ])
        table = self.table
        table.blockSignals(True)
        table.setRowCount(0)
        query = self.search.text().strip().casefold()
        for label, binding, mode, category, action in rows:
            if self.category.currentIndex() and self.category.currentText() != category:
                continue
            if query not in " ".join((label, binding, mode, category)).casefold():
                continue
            index = table.rowCount()
            if selected and selected.name == action:
                selected_row = index
            table.insertRow(index)
            for column, value in enumerate((label, binding or "Unassigned", mode)):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, action)
                table.setItem(index, column, item)
        if table.rowCount():
            table.setCurrentCell(selected_row, 0)
        table.blockSignals(False)
        self._selection()
        examples = [f"{label}   {self.preferences.wheels[unit]}" for unit, label, _, _ in PITCH_UNITS
                    if self.preferences.wheels[unit]]
        self.wheel_help.setText("     ·     ".join(examples) or "Assign a wheel gesture in Shortcuts to try it here.")

    def _selection(self, *_):
        command = self._command()
        self.record.setEnabled(bool(command))
        self.clear.setEnabled(bool(command and self.preferences.binding(command.name)))
        self.reset.setEnabled(bool(command and self.preferences.binding(command.name) != command.default))
        if not self.table.rowCount():
            self.info.setText("No matching commands. Try another category or search.")
        elif not command:
            self.info.setText("This shortcut is fixed. It is listed here for reference.")
        elif command.wheel:
            self.info.setText("Record a modified wheel gesture. Try it on the Wheel & sound tab.")
        else:
            self.info.setText("Double-click a row to record its shortcut. Changes apply to all your scores.")

    def _record(self, *_):
        command = self._command()
        if command:
            prompt = _Recorder(command, self)
            recorded = prompt.exec()
            prompt.deleteLater()
            self.activateWindow()
            if recorded:
                self._assign(prompt.binding)

    def _assign(self, binding):
        command = self._command()
        if not command:
            return
        prefs = self.preferences
        reserved = prefs.reserved(command.name, binding)
        if reserved:
            self.info.setText(f"{binding} is reserved for {reserved}. Choose another shortcut.")
            return
        conflicts = prefs.conflicts(command.name, binding)
        if conflicts:
            labels = ", ".join(BY_NAME[name].label for name in conflicts)
            box = QMessageBox(self)
            box.setWindowTitle("Shortcut already assigned")
            box.setText(f"{binding} is assigned to {labels}. Move it to {command.label}?")
            move = box.addButton("Reassign", QMessageBox.ButtonRole.AcceptRole)
            cancel = box.addButton(QMessageBox.StandardButton.Cancel)
            box.setDefaultButton(cancel)
            box.exec()
            if box.clickedButton() != move:
                return
        bindings = prefs.wheels if command.wheel else prefs.keys
        for name in conflicts:
            bindings[name] = ""
        bindings[command.name] = binding
        self.strip.clear_delta()
        self._fill()

    def restore_defaults(self):
        self.preferences = Shortcuts()
        self._reload()

    def accept(self):
        try:
            self.preferences.save(self.store)
        except OSError as error:
            QMessageBox.warning(self, "Keyboard & Mouse", str(error))
            return
        super().accept()
