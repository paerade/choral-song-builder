"""Creation dialog for a named, local choral score."""
from fractions import Fraction
from pathlib import Path
import re

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from .model import PPQ, Project


def suggested_file(name: str) -> str:
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name.strip()).strip(". ") or "Score"
    if stem.split(".")[0].upper() in {"AUX", "CON", "PRN", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        stem = "_" + stem
    return stem[:100] + ".choral.json"


def row(*widgets):
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget)
    return holder


class NewProject(QDialog):
    def __init__(self, directory: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("New score")
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        title = QLabel("New score")
        title.setObjectName("sectionTitle")
        layout.addWidget(title)
        form = QFormLayout()
        layout.addLayout(form)
        self.name = QLineEdit()
        self.name.setPlaceholderText("Hymn or tune name")
        form.addRow("Project name", self.name)
        self.folder = QLineEdit(str(directory))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        form.addRow("Save in folder", row(self.folder, browse))
        self.voicing = QComboBox()
        self.voicing.addItem("SATB · four voices")
        form.addRow("Voicing", self.voicing)
        self.tonic = QComboBox()
        self.mode = QComboBox()
        self.mode.addItems(["major", "minor"])
        self.mode.currentTextChanged.connect(self.refresh_keys)
        self.refresh_keys("major")
        form.addRow("Key", row(self.tonic, self.mode))
        self.numerator = QSpinBox()
        self.numerator.setRange(1, 16)
        self.numerator.setValue(4)
        self.denominator = QComboBox()
        for value in (2, 4, 8, 16):
            self.denominator.addItem(str(value), value)
        self.denominator.setCurrentIndex(1)
        form.addRow("Time signature", row(self.numerator, QLabel("/"), self.denominator))
        self.beat = QComboBox()
        for label, unit in (("Quarter note", PPQ), ("Dotted quarter", 144), ("Half note", 192),
                            ("Dotted half", 288), ("Eighth note", 48)):
            self.beat.addItem(label, unit)
        self.tempo = QSpinBox()
        self.tempo.setRange(20, 320)
        self.tempo.setValue(90)
        self.tempo.setSuffix(" BPM")
        form.addRow("Tempo", row(self.beat, self.tempo))
        self.pickup = QComboBox()
        form.addRow("First note starts on", self.pickup)
        self.numerator.valueChanged.connect(self.refresh_pickup)
        self.denominator.currentIndexChanged.connect(self.refresh_pickup)
        self.refresh_pickup()
        self.melody = QComboBox()
        for key, label in zip("SATB", ("Soprano", "Alto", "Tenor", "Bass")):
            self.melody.addItem(label, key)
        form.addRow("Melody voice", self.melody)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Create score")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.project = None
        self.path = None
        self.name.setFocus()

    def refresh_keys(self, mode):
        previous = self.tonic.currentText()
        keys = ("C G D A E B F# C# F Bb Eb Ab Db Gb Cb" if mode == "major" else
                "A E B F# C# G# D# A# D G C F Bb Eb Ab")
        self.tonic.clear()
        self.tonic.addItems(keys.split())
        self.tonic.setCurrentIndex(max(0, self.tonic.findText(previous)))

    def browse(self):
        directory = QFileDialog.getExistingDirectory(self, "Project folder", self.folder.text())
        if directory:
            self.folder.setText(directory)

    def refresh_pickup(self, *_):
        previous = self.pickup.currentData()
        self.pickup.clear()
        self.pickup.addItem("Beat 1 · full measure", 0)
        unit = 4 * PPQ // self.denominator.currentData()
        bar = self.numerator.value() * unit
        for offset in range(PPQ // 8, bar, PPQ // 8):
            beat, remainder = divmod(offset, unit)
            label = f"Beat {beat + 1}"
            if remainder:
                label += f" + {Fraction(remainder, unit)}"
            self.pickup.addItem(label, bar - offset)
        index = self.pickup.findData(previous)
        self.pickup.setCurrentIndex(max(0, index))

    def accept(self):
        name = self.name.text().strip()
        folder = Path(self.folder.text()).expanduser()
        if not name or not self.folder.text().strip() or not folder.is_dir():
            QMessageBox.information(self, "Project details", "Enter a name and choose an existing folder.")
            return
        self.path = folder / suggested_file(name)
        if self.path.exists():
            QMessageBox.information(self, "Choose another name", f"{self.path.name} already exists in this folder.")
            return
        self.project = Project(name=name, tonic=self.tonic.currentText(), mode=self.mode.currentText(),
                               numerator=self.numerator.value(), denominator=self.denominator.currentData(),
                               tempo=self.tempo.value(), beat_ticks=self.beat.currentData(),
                               pickup=self.pickup.currentData(), melody=self.melody.currentData())
        super().accept()
