"""Drag-and-drop file input widgets."""

from __future__ import annotations

from pathlib import Path
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QWidget, QFileDialog


class FileDropInput(QWidget):
    """Line edit + browse button with file drag/drop support."""

    def __init__(self, label: str) -> None:
        super().__init__()
        self.label = label
        self.setAcceptDrops(True)

        self.line_edit = QLineEdit()
        self.line_edit.setAcceptDrops(False)
        self.line_edit.setClearButtonEnabled(True)
        self.line_edit.setAccessibleName(label)
        self.line_edit.setPlaceholderText("Drop a TIFF here or paste its path")
        self.browse_button = QPushButton("Browse")
        self.browse_button.setAccessibleName("Browse for " + label)
        self.browse_button.clicked.connect(self._browse)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.line_edit, 1)
        layout.addWidget(self.browse_button)

    def path(self) -> Path | None:
        text = self.line_edit.text().strip().strip('"')
        return Path(text) if text else None

    def set_path(self, path: str | Path) -> None:
        path = Path(path)
        self.line_edit.setText(str(path))

    def dragEnterEvent(self, event):  # noqa: N802
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):  # noqa: N802
        urls = event.mimeData().urls()
        if not urls:
            return
        local = urls[0].toLocalFile()
        if local:
            self.set_path(local)
            event.acceptProposedAction()

    def _browse(self) -> None:
        settings = QSettings()
        key = "folder/" + self.label
        path, _ = QFileDialog.getOpenFileName(
            self, self.label, settings.value(key, ""), "TIFF images (*.tif *.tiff)")
        if path:
            settings.setValue(key, str(Path(path).parent))
            self.set_path(path)
