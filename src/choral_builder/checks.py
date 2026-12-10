"""The window that lists what the part-writing checker found in the displayed score."""
from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QListWidget, QListWidgetItem, QVBoxLayout,
)

from .audit import ERROR, audit, describe


class ChecksDialog(QDialog):
    """Stays open beside the score. Choosing a line selects its place there."""
    located = Signal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Checks")
        self.resize(680, 440)
        self._places = []
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.list = QListWidget()
        self.list.setWordWrap(True)
        self.list.itemClicked.connect(self._choose)
        self.list.itemActivated.connect(self._choose)
        layout.addWidget(self.list, 1)
        key = QLabel("✕ breaks a rule nearly every textbook keeps.   ! is a guideline worth a look. "
                     "Select a line to go to its place in the score.")
        key.setObjectName("muted")
        key.setWordWrap(True)
        layout.addWidget(key)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def show_findings(self, project, tracks, chords, title):
        """Run the checker on four tracks and list the result."""
        findings = audit(project, tracks, chords)
        self._places = [(finding.voices[0] if finding.voices else "", finding.tick) for finding in findings]
        self.list.clear()
        for finding in findings:
            broken = finding.severity == ERROR
            item = QListWidgetItem(f"{'✕' if broken else '!'}  {describe(project, finding)}")
            item.setForeground(QColor("#a12f2f" if broken else "#7a5200"))
            self.list.addItem(item)
        errors = sum(finding.severity == ERROR for finding in findings)
        warnings = len(findings) - errors
        if findings:
            counts = [f"{count} {word}{'s' if count != 1 else ''}"
                      for count, word in ((errors, "rule break"), (warnings, "guideline")) if count]
            self.summary.setText(f"{title}: {' and '.join(counts)} to look at.")
        else:
            self.summary.setText(f"{title}: nothing to report.")

    def _choose(self, item):
        row = self.list.row(item)
        if 0 <= row < len(self._places):
            self.located.emit(*self._places[row])
