"""Local audio audition and MIDI arrangement dialog."""

from __future__ import annotations

import math
import os
import re
import sys
from array import array
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .model import VOICES, sections
from .performance import (
    GREAT_PEDAL, INTRODUCTIONS, MAX_REFRAINS, PRESETS, REFRAIN_INTRODUCTIONS, VOICE_NAMES, compass_misses,
    compile_arrangement, compile_audition, compile_excerpt, write_midi,
)


class _Synth:
    """Render bounded blocks, keeping RAM usage independent of stanza duration."""
    _size = 2048
    _table = tuple(int(3400 * (math.sin(2 * math.pi * i / 2048)
                          + .23 * math.sin(4 * math.pi * i / 2048)
                          + .08 * math.sin(6 * math.pi * i / 2048))) for i in range(2048))

    def __init__(self, performance, rate, channels, encoding):
        to_frame = lambda tick: round(performance.seconds_at(tick) * rate)
        self.events = []
        for note in performance.notes:
            first, last = to_frame(note.start), to_frame(note.end)
            step = round(440 * 2 ** ((note.pitch - 69) / 12) * self._size * 65536 / rate)
            self.events.append((first, last, step))
        self.length = to_frame(performance.duration)
        self.frame = 0
        self.cursor = 0
        self.active = []
        self.channels = channels
        self.encoding = encoding
        self.attack = max(1, rate // 140)
        self.release = max(1, rate // 48)

    def render(self, count):
        first = self.frame
        end = min(first + count, self.length)
        if end <= first:
            return b""
        self.frame = end
        self.active = [event for event in self.active if event[1] > first]
        while self.cursor < len(self.events) and self.events[self.cursor][0] < end:
            self.active.append(self.events[self.cursor])
            self.cursor += 1
        samples = [0] * (end - first)
        for onset, release, step in self.active:
            begin = max(onset, first)
            last = min(release, end)
            phase = (begin - onset) * step
            for frame in range(begin, last):
                value = self._table[(phase >> 16) & (self._size - 1)]
                phase += step
                age = frame - onset
                remaining = release - frame
                if age < self.attack:
                    value = value * age // self.attack
                if remaining < self.release:
                    value = value * remaining // self.release
                samples[frame - first] += value
        if self.encoding == "float":
            pcm = array("f", (sample / 32768 for sample in samples))
        elif self.encoding == "int32":
            pcm = array("i", (sample << 16 for sample in samples))
        elif self.encoding == "uint8":
            pcm = array("B", (128 + (sample >> 8) for sample in samples))
        else:
            pcm = array("h", samples)
        if self.channels > 1:
            pcm = array(pcm.typecode, (sample for sample in pcm for _ in range(self.channels)))
        return pcm.tobytes()


class Auditioner(QObject):
    """Standalone audition, using the computer's current default audio output."""
    error = Signal(str)
    preview_error = Signal(str)
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.timer = QTimer(self)
        self.timer.setInterval(18)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._pump)
        self.sink = None
        self.stream = None
        self.synth = None
        self.pending = b""
        self._bytes_per_frame = 0
        self._quiet = False
        self._preview = False

    @property
    def playing(self):
        return self.sink is not None

    @property
    def previewing(self):
        return self.playing and self._preview

    def audition(self, project, choice, voice, tick, mode):
        """Preview a note or chord without moving the cursor or interrupting edits."""
        try:
            performance = compile_audition(project, choice, voice, tick, mode)
        except ValueError as exc:
            self.preview_error.emit(str(exc))
            return False
        if performance is None:
            if self.previewing:
                self.stop()
            return False
        self.play_performance(performance, preview=True)
        return self.previewing

    def play(self, project, choice=None, start=0, end=None):
        """Play a harmonization, its name or four ready-made tracks; None plays the melody alone."""
        try:
            performance = compile_excerpt(project, choice, start, end)
        except ValueError as exc:
            self.stop()
            self.error.emit(str(exc))
            return
        self.play_performance(performance)

    def play_performance(self, performance, quiet=False, *, preview=False):
        """Send preview failures to the status line and suppress quiet failures."""
        self.stop()
        self._quiet = quiet
        self._preview = preview or quiet
        try:
            # Headless Linux sessions can lack PipeWire's required configuration.
            if sys.platform == "linux" and os.environ.get("QT_QPA_PLATFORM") in ("offscreen", "minimal"):
                os.environ.setdefault("QT_AUDIO_BACKEND", "pulseaudio")
            from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

            device = QMediaDevices.defaultAudioOutput()
            if device.isNull():
                raise ValueError("No audio output is available. Choose a speaker or headphones in your system settings.")
            fmt = QAudioFormat()
            fmt.setSampleRate(44100)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            if not device.isFormatSupported(fmt):
                fmt = device.preferredFormat()
            encodings = {
                QAudioFormat.SampleFormat.Int16: "int16", QAudioFormat.SampleFormat.Int32: "int32",
                QAudioFormat.SampleFormat.Float: "float", QAudioFormat.SampleFormat.UInt8: "uint8",
            }
            if fmt.sampleFormat() not in encodings or not fmt.bytesPerFrame():
                raise ValueError("The selected audio device does not support a playable PCM format.")
            self.synth = _Synth(performance, fmt.sampleRate(), fmt.channelCount(), encodings[fmt.sampleFormat()])
            self._bytes_per_frame = fmt.bytesPerFrame()
            self.sink = QAudioSink(device, fmt, self)
            self.sink.setBufferSize(max(2048, fmt.bytesForDuration(160_000)))
            self.stream = self.sink.start()
            if self.stream is None:
                raise ValueError("The audio output could not be opened.")
            self.timer.start()
            self._pump()
        except Exception as exc:
            self._fail(str(exc))

    def _pump(self):
        if self.sink is None:
            return
        try:
            from PySide6.QtMultimedia import QAudio
            if self.sink.state() == QAudio.State.StoppedState:
                raise ValueError("The audio output stopped. Check the selected device and try again.")
            capacity = self.sink.bytesFree()
            if self.pending:
                written = self.stream.write(self.pending[:capacity]) if capacity else 0
                if written < 0:
                    raise ValueError("The audio device could not receive samples.")
                self.pending = self.pending[written:]
                capacity -= written
            if self.pending:
                return
            if self.synth.frame == self.synth.length:
                if self.sink.state() == QAudio.State.IdleState:
                    self.stop()
                return
            frames = min(4096, capacity // self._bytes_per_frame)
            if frames > 0:
                data = self.synth.render(frames)
                written = self.stream.write(data)
                if written < 0:
                    raise ValueError("The audio device could not receive samples.")
                self.pending = data[written:]
        except Exception as exc:
            self._fail(str(exc))

    def _fail(self, message):
        quiet = self._quiet
        signal = self.preview_error if self._preview else self.error
        self.stop()
        if not quiet:
            signal.emit(message or "Unable to start audio playback.")

    def stop(self):
        self.timer.stop()
        was_active = self.sink is not None
        if self.sink is not None:
            self.sink.reset()
            self.sink.deleteLater()
        self.sink = self.stream = self.synth = None
        self.pending = b""
        self._quiet = self._preview = False
        if was_active:
            self.finished.emit()


class ArrangementDialog(QDialog):
    """One introduction, the stanzas in order with their refrains, and routing per voice."""

    def __init__(self, project, initial_folder, parent=None):
        super().__init__(parent)
        self.project = project
        self.folder = Path(initial_folder) if initial_folder else Path.home()
        self.exported_path = None
        self.setWindowTitle("Arrange & export MIDI")
        self.resize(740, 620)
        self.player = Auditioner(self)
        settings = project.arrangement
        parts = sections(project)
        self.has_refrain = parts["refrain"] is not None
        # Until the user chooses otherwise, everything plays the harmonization on screen.
        self.default_setting = project.active
        self._rows = self._saved_rows(settings.get("stanzas"))
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        form = QGroupBox("Performance order")
        form_layout = QFormLayout(form)
        self.intro = QComboBox()
        for key, label in INTRODUCTIONS.items():
            if key != "written" or parts["introduction"] is not None:
                self.intro.addItem(label, key)
        if self.has_refrain:
            for key, label in REFRAIN_INTRODUCTIONS.items():
                self.intro.addItem(label, key)
        # A written introduction is the natural choice until the user picks another.
        fallback = "written" if parts["introduction"] is not None else "none"
        selected = settings.get("intro", fallback)
        if not self.has_refrain:
            # Removing the refrain marker should not remove the introduction.
            if selected == "stanza_refrain":
                selected = "stanza"
            elif selected == "last_score_phrase":
                selected = "last_phrase"
        self.intro.setCurrentIndex(max(0, self.intro.findData(selected)))
        self.intro_setting = self._setting_box(settings.get("intro_setting", self.default_setting))
        self.count = QSpinBox()
        self.count.setRange(1, 99)
        self.count.setValue(len(self._rows))
        form_layout.addRow("Introduction", self.intro)
        form_layout.addRow("Introduction harmonization", self.intro_setting)
        form_layout.addRow("Number of stanzas", self.count)
        layout.addWidget(form)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(
            ["Stanza", "Harmonization", "Refrain after it", "Refrain harmonization"])
        self.table.verticalHeader().hide()
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        # The refrain columns only mean something when the score marks a refrain.
        self.table.setColumnHidden(2, not self.has_refrain)
        self.table.setColumnHidden(3, not self.has_refrain)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.setMinimumHeight(93)
        layout.addWidget(self.table, 1)
        self._update_stanzas()
        self.count.valueChanged.connect(self._update_stanzas)
        self.intro.currentIndexChanged.connect(self._update_intro)
        self._update_intro()

        routing = QGroupBox("MIDI routing")
        grid = QFormLayout(routing)
        self.preset = QComboBox()
        self.preset.addItems([*PRESETS, "Custom channels"])
        grid.addRow("Organ preset", self.preset)
        row = QHBoxLayout()
        self.channel_boxes = {}
        channels = settings.get("channels", PRESETS[GREAT_PEDAL])
        for voice in VOICES:
            box = QSpinBox()
            box.setRange(1, 16)
            box.setAccessibleName(f"{VOICE_NAMES[voice]} MIDI channel")
            box.setValue(channels.get(voice, PRESETS[GREAT_PEDAL][voice]))
            self.channel_boxes[voice] = box
            row.addWidget(QLabel(voice))
            row.addWidget(box)
            box.valueChanged.connect(self._channel_change)
        grid.addRow("Voice channels", row)
        self.preset.currentTextChanged.connect(self._apply_preset)
        self._channel_change()
        layout.addWidget(routing)

        if self.has_refrain:
            hint = ("Each row plays the stanza and then the refrain as many times as it says. "
                    "Set a row to 0 to go straight on to the next stanza.")
        else:
            hint = "Each stanza plays the written stanza once."
        self.status = QLabel(hint)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox()
        self.preview_button = buttons.addButton("Play arrangement", QDialogButtonBox.ButtonRole.ActionRole)
        self.stop_button = buttons.addButton("Stop", QDialogButtonBox.ButtonRole.ActionRole)
        self.stop_button.setEnabled(False)
        self.preview_button.clicked.connect(self._preview)
        self.stop_button.clicked.connect(self.player.stop)
        self.player.error.connect(self._audio_error)
        self.player.finished.connect(self._stopped)
        buttons.addButton("Use settings", QDialogButtonBox.ButtonRole.AcceptRole).clicked.connect(self._apply)
        buttons.addButton("Export MIDI…", QDialogButtonBox.ButtonRole.ActionRole).clicked.connect(self._export)
        buttons.addButton(QDialogButtonBox.StandardButton.Cancel).clicked.connect(self.reject)
        layout.addWidget(buttons)
        self.finished.connect(lambda _: self.player.stop())

    def _saved_rows(self, saved):
        """Stanza rows from the project. A bare harmonization name stands for a whole row."""
        rows = []
        for item in (saved if isinstance(saved, list) and saved else [self.default_setting]):
            if isinstance(item, dict):
                row = {"setting": item.get("setting"), "refrains": item.get("refrains", 1)}
                if type(row["refrains"]) is not int:
                    row["refrains"] = 1
                if "refrain_setting" in item:
                    row["refrain_setting"] = item["refrain_setting"]
            else:
                row = {"setting": item, "refrains": 1}
            rows.append(row)
        return rows

    def _setting_box(self, selected, follows_stanza=None):
        """Harmonization choices. For a refrain, the first entry follows the stanza's choice."""
        combo = QComboBox()
        if follows_stanza is not None:
            combo.addItem("Same as the stanza", None)
        first = combo.count()
        combo.addItem("Melody only", None)
        for name in self.project.settings:
            combo.addItem(name, name)
        if follows_stanza:
            index = 0
        elif selected is None:
            index = first
        else:
            index = combo.findData(selected)
            if index < 0:
                combo.addItem(f"{selected} (unavailable)", selected)
                index = combo.count() - 1
                combo.model().item(index).setEnabled(False)
        combo.setCurrentIndex(index)
        return combo

    def _update_intro(self):
        self.intro_setting.setEnabled(self.intro.currentData() != "none")

    def _row(self, index):
        row = {"setting": self.table.cellWidget(index, 1).currentData(),
               "refrains": self.table.cellWidget(index, 2).value()}
        refrain = self.table.cellWidget(index, 3)
        if refrain.currentIndex() > 0:  # Entry 0 is "Same as the stanza".
            row["refrain_setting"] = refrain.currentData()
        return row

    def _update_stanzas(self):
        old_count = self.table.rowCount()
        for index in range(old_count):
            self._rows[index] = self._row(index)
        count = self.count.value()
        while len(self._rows) < count:
            self._rows.append({"setting": self.default_setting, "refrains": 1})
        self.table.setRowCount(count)
        for index in range(old_count, count):
            row = self._rows[index]
            self.table.setItem(index, 0, QTableWidgetItem(f"Stanza {index + 1}"))
            self.table.setCellWidget(index, 1, self._setting_box(row["setting"]))
            times = QSpinBox()
            times.setRange(0, MAX_REFRAINS)
            times.setValue(row["refrains"])
            times.setSuffix(" ×")
            times.setAccessibleName(f"Refrains after stanza {index + 1}")
            self.table.setCellWidget(index, 2, times)
            self.table.setCellWidget(index, 3, self._setting_box(
                row.get("refrain_setting"), follows_stanza="refrain_setting" not in row))

    def _apply_preset(self, name):
        if name in PRESETS:
            for voice, channel in PRESETS[name].items():
                box = self.channel_boxes[voice]
                old = box.blockSignals(True)
                box.setValue(channel)
                box.blockSignals(old)

    def _channel_change(self):
        data = {voice: box.value() for voice, box in self.channel_boxes.items()}
        name = next((key for key, routing in PRESETS.items() if routing == data), "Custom channels")
        self.preset.blockSignals(True)
        self.preset.setCurrentText(name)
        self.preset.blockSignals(False)

    def _settings(self):
        return dict(intro=self.intro.currentData(), intro_setting=self.intro_setting.currentData(),
                    stanzas=[self._row(index) for index in range(self.table.rowCount())],
                    channels={voice: box.value() for voice, box in self.channel_boxes.items()})

    def _compile(self):
        try:
            return compile_arrangement(self.project, **self._settings())
        except ValueError as exc:
            QMessageBox.warning(self, "Check the arrangement", str(exc))
            return None

    @staticmethod
    def _compass_note(performance):
        misses = compass_misses(performance)
        if not misses:
            return ""
        return (f"{misses} note{'s lie' if misses != 1 else ' lies'} outside the organ's keys "
                "(C2–C7 on the manuals, C2–G4 on the pedals) and will not sound.")

    def _preview(self):
        performance = self._compile()
        if performance is None:
            return
        self.player.stop()
        self.status.setText(f"Playing arrangement · {performance.seconds:.1f} seconds. "
                            + self._compass_note(performance))
        self.preview_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.player.play_performance(performance)

    def _audio_error(self, message):
        self._stopped()
        self.status.setText(message)

    def _stopped(self):
        self.preview_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.status.setText("Playback stopped.")

    def _apply(self):
        if self._compile() is not None:
            self.project.arrangement = self._settings()
            self.accept()

    def _export(self):
        performance = self._compile()
        if performance is None:
            return
        warning = self._compass_note(performance)
        if warning and QMessageBox.question(
                self, "Notes outside the organ's keys", warning + "\n\nExport anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", self.project.name).strip(". ") or "Hymn"
        path, _ = QFileDialog.getSaveFileName(self, "Export Standard MIDI File",
                                                str(self.folder / (filename + ".mid")), "MIDI files (*.mid)")
        if not path:
            return
        destination = Path(path)
        if destination.suffix.lower() not in (".mid", ".midi"):
            destination = Path(str(destination) + ".mid")
            if destination.exists():
                answer = QMessageBox.question(self, "Replace MIDI file?", f"Replace {destination.name}?",
                                              QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                              QMessageBox.StandardButton.No)
                if answer != QMessageBox.StandardButton.Yes:
                    return
        try:
            write_midi(performance, destination)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Could not write MIDI", str(exc))
            return
        self.exported_path = destination
        self.project.arrangement = self._settings()
        self.accept()
