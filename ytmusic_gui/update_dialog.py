"""ytmusic_gui/update_dialog.py: the progress dialog for the Update button.

Overview: Beginner Guide, chapter "ytmusic_gui/update_dialog.py".

One QDialog, one read-only QPlainTextEdit, one Close button. Owns no
update logic: the window hands it log lines as they arrive from
services.apply_update() (which runs on a JobRunner, off the UI thread).
Every line is drawn as plain text, never interpreted as HTML.
"""

from typing import Optional

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QPlainTextEdit, QVBoxLayout, QWidget,
)

from .common import plain_label


class UpdateDialog(QDialog):
    """A read-only log window for an update in progress."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        """An empty log, a Close button (disabled until finished)."""
        super().__init__(parent)
        self.setWindowTitle("Update")
        self.resize(720, 420)
        self.setModal(False)
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setPlainText("Checking for updates ...")
        self._buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self._buttons.rejected.connect(self.close)
        self._buttons.button(QDialogButtonBox.StandardButton.Close).setEnabled(False)
        layout = QVBoxLayout(self)
        layout.addWidget(plain_label("The update runs in the background. Every line is kept here."))
        layout.addWidget(self._log, 1)
        layout.addWidget(self._buttons)

    def append(self, line: str) -> None:
        """Add one line to the log (called from the UI thread)."""
        self._log.appendPlainText(line.rstrip("\n"))
        bar = self._log.verticalScrollBar()
        bar.setValue(bar.maximum())

    def finished(self, ok: bool, message: str) -> None:
        """Mark the run done; the Close button becomes usable, and the status is shown."""
        self._log.appendPlainText("")
        self._log.appendPlainText(("Updated. " if ok else "Did not finish. ") + message)
        self._buttons.button(QDialogButtonBox.StandardButton.Close).setEnabled(True)
        self._buttons.button(QDialogButtonBox.StandardButton.Close).setDefault(True)
