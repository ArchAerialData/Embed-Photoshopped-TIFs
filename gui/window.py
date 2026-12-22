"""Single-image GeoTIFF workspace. File reads and commits run on a Qt worker."""

from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QThreadPool, QTimer, QSize
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from geotiff.preflight import Report
from .drop_zone import FileDropInput
from .theme import COLORS, DARK_THEME
from .worker import AnalysisWorker

LOGO = str(Path(__file__).parent / "assets" / "aallc-circle.png")


def label(text, style="hint"):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(style)
    return widget


def symbol(code):
    """Use the Windows system icon font at high DPI."""
    pixmap = QPixmap(48, 48)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    font = QFont("Segoe MDL2 Assets")
    font.setPixelSize(40)
    painter.setFont(font)
    painter.setPen(QColor("#e1eaff"))
    painter.drawText(pixmap.rect(), Qt.AlignmentFlag.AlignCenter, chr(code))
    painter.end()
    return QIcon(pixmap)


def button(text, callback, icon, style="quiet"):
    widget = QPushButton(text)
    widget.setIcon(symbol(icon))
    widget.setIconSize(QSize(18, 18))
    widget.setObjectName(style)
    widget.clicked.connect(callback)
    return widget


def panel():
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(20, 16, 20, 18)
    layout.setSpacing(10)
    return frame, layout


class Detail(QLabel):
    def display(self, text):
        self.setToolTip(text)
        self.setText(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, self.width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.display(self.toolTip() or "—")


class Preview(QLabel):
    def __init__(self):
        super().__init__("Preview appears after preflight")
        self.setObjectName("preview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(100)
        self.image = None

    def display(self, pixels=None):
        self.image = None
        if pixels is not None:
            h, w, _ = pixels.shape
            self.image = QImage(pixels.data, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
        self.update()

    def paintEvent(self, event):
        if self.image is None:
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#111418"))
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        box = self.rect()
        box.setSize(size)
        box.moveCenter(self.rect().center())
        painter.setClipRect(box)
        painter.fillRect(box, QColor("#364151"))
        for row in range(0, box.height(), 10):
            for col in range((row // 10 % 2) * 10, box.width(), 20):
                painter.fillRect(box.x() + col, box.y() + row, 10, 10, QColor("#27303c"))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(box, self.image)
        painter.end()


class UsageDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("How to Use")
        self.setFixedWidth(530)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 22)
        layout.setSpacing(18)
        layout.addWidget(label("Restore map coordinates after Photoshop", "brand"))
        steps = [
            ("Export the original GeoTIFF",
             "In Metashape, enable Write World file. Keep the original TIFF, its world file (.tfw) and projection (.prj)."),
            ("Add the edited TIFF",
             "Copy the .tfw and .prj beside the edit. Match the names, for example Site.tif, Site.tfw and Site.prj. Drop Site.tif into Photoshopped TIFF."),
            ("Select Preflight",
             "Review the preview and highlighted instructions. If prompted, add the unedited TIFF and repeat Preflight to check for a shift."),
            ("Select Run",
             "A verified repair updates the TIFF and world file. For approximate placement, choose Continue anyway and finish aligning the TIFF in ArcGIS."),
        ]
        for index, (title, body) in enumerate(steps, 1):
            row = QHBoxLayout()
            row.setSpacing(13)
            number = label(str(index), "step")
            number.setFixedSize(32, 32)
            number.setAlignment(Qt.AlignmentFlag.AlignCenter)
            row.addWidget(number, 0, Qt.AlignmentFlag.AlignTop)
            text = QVBoxLayout()
            text.setSpacing(3)
            text.addWidget(label(title, "field"))
            description = label(body, "guideText")
            description.setWordWrap(True)
            text.addWidget(description)
            row.addLayout(text, 1)
            layout.addLayout(row)
        footer = QHBoxLayout()
        footer.addWidget(label("Preflight is read-only. Run saves changes."))
        footer.addStretch()
        done = QPushButton("Got it")
        done.setObjectName("primary")
        done.setDefault(True)
        done.clicked.connect(self.accept)
        footer.addWidget(done)
        layout.addLayout(footer)


class ApproximateDialog(QDialog):
    def __init__(self, parent, report):
        super().__init__(parent)
        self.setWindowTitle("Approximate placement")
        self.setFixedWidth(490)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        title = label("Use approximate coordinates?", "brand")
        title.setStyleSheet("color: #ffbf62")
        layout.addWidget(title)
        reason = label(report.approximate_reason, "field")
        reason.setWordWrap(True)
        layout.addWidget(reason)
        action = "replace the existing coordinates in" if report.replacing else "add coordinates to"
        body = label(
            f"Continue anyway will {action} {report.inputs.tif.name} using the current sidecars. "
            "The image may be offset. Check and adjust it in ArcGIS before delivery.", "guideText")
        body.setWordWrap(True)
        layout.addWidget(body)
        if report.inputs.original is None:
            tip = label("To check for a repair first, cancel, add the original TIFF and repeat Preflight.",
                        "repairTip")
            tip.setWordWrap(True)
            layout.addWidget(tip)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = QPushButton("Cancel")
        cancel.setDefault(True)
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        proceed = QPushButton("Continue anyway")
        proceed.setAutoDefault(False)
        proceed.setObjectName("caution")
        proceed.clicked.connect(self.accept)
        actions.addWidget(proceed)
        layout.addLayout(actions)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.report = None
        self.worker = None
        self.setWindowTitle("GeoTIFF Injector  ·  Arch Aerial")
        self.setWindowIcon(QIcon(LOGO))
        self.setStyleSheet(DARK_THEME)
        self.setMinimumSize(780, 580)
        self.resize(QSize(1030, 760).boundedTo(self.screen().availableSize() - QSize(30, 60)))
        content = QWidget()
        self.setCentralWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        bar = QHBoxLayout(header)
        bar.setContentsMargins(26, 14, 26, 14)
        bar.setSpacing(13)
        logo = QLabel()
        logo.setPixmap(QPixmap(LOGO).scaledToWidth(40, Qt.TransformationMode.SmoothTransformation))
        bar.addWidget(logo)
        bar.addWidget(label("GeoTIFF Injector", "brand"))
        bar.addStretch()
        self.help_button = button("How to Use", self.show_help, 0xE897, "guide")
        self.help_button.setShortcut("F1")
        bar.addWidget(self.help_button)
        self.reset_button = button("Reset inputs", self.reset, 0xE777)
        bar.addWidget(self.reset_button)
        layout.addWidget(header)

        workspace = QVBoxLayout()
        workspace.setContentsMargins(26, 22, 26, 22)
        workspace.setSpacing(16)
        layout.addLayout(workspace, 1)
        top = QHBoxLayout()
        top.setSpacing(16)
        workspace.addLayout(top, 4)
        inputs, form = panel()
        top.addWidget(inputs, 3)
        form.addWidget(label("Source files", "heading"))
        form.addSpacing(3)
        self.edited = FileDropInput("Photoshopped TIFF")
        self.original = FileDropInput("Original TIFF")
        for field, title, hint in [
            (self.edited, "Photoshopped TIFF", "Keep the matching .tfw and .prj beside this file."),
            (self.original, "Original TIFF   ·   Optional", "Use the unedited export to check placement and repair shifts."),
        ]:
            caption = label(title, "field")
            if field is self.original:
                self.original_caption = caption
            caption.setBuddy(field.line_edit)
            form.addWidget(caption)
            field.browse_button.setIcon(symbol(0xE8E5))
            field.line_edit.textChanged.connect(field.line_edit.setToolTip)
            form.addWidget(field)
            help_text = label(hint)
            help_text.setWordWrap(True)
            form.addWidget(help_text)
            field.line_edit.textChanged.connect(self.invalidate)
            form.addStretch(1)
        self.edited.line_edit.setFocus()

        raster, view = panel()
        top.addWidget(raster, 2)
        view.addWidget(label("Raster preview", "heading"))
        self.preview = Preview()
        view.addWidget(self.preview, 1)
        self.details = []
        for title in ("Size", "CRS", "Mask"):
            row = QHBoxLayout()
            row.addWidget(label(title))
            value = Detail("—")
            value.setObjectName("field")
            value.setTextFormat(Qt.TextFormat.PlainText)
            value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(value, 1)
            view.addLayout(row)
            self.details.append(value)

        logs, output = panel()
        workspace.addWidget(logs, 3)
        toolbar = QHBoxLayout()
        toolbar.addWidget(label("Console", "heading"))
        toolbar.addStretch()
        self.copy_button = button("Copy log", self.copy_log, 0xE8C8)
        toolbar.addWidget(self.copy_button)
        output.addLayout(toolbar)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setAccessibleName("Preflight and run log")
        self.console.setMaximumBlockCount(1000)
        self.console.setMinimumHeight(72)
        output.addWidget(self.console, 1)

        actions = QHBoxLayout()
        actions.setSpacing(12)
        workspace.addLayout(actions)
        feedback = QVBoxLayout()
        self.status = label("", "status")
        self.status.setWordWrap(True)
        feedback.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(4)
        self.progress.setTextVisible(False)
        self.progress.hide()
        feedback.addWidget(self.progress)
        actions.addLayout(feedback, 1)
        self.check_button = button("Preflight", self.check, 0xE9D5, "primary")
        self.check_button.setToolTip("Read all bands and validate placement without writing (Ctrl+Enter)")
        self.check_button.setShortcut("Ctrl+Return")
        self.run_button = button("Run", self.commit, 0xE768, "processButton")
        self.run_button.setToolTip("Embed and verify the checked metadata in the edited TIFF")
        for action in (self.check_button, self.run_button):
            action.setMinimumSize(126, 44)
            actions.addWidget(action)
        self.reset()

    def show_help(self):
        UsageDialog(self).exec()

    def copy_log(self):
        QApplication.clipboard().setText(self.console.toPlainText())
        self.copy_button.setText("Copied")
        QTimer.singleShot(1400, self, lambda: self.copy_button.setText("Copy log"))

    def log(self, level, message):
        timestamp = datetime.now().strftime("%H:%M:%S")
        cursor = self.console.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.console.document().isEmpty():
            cursor.insertBlock()
        prompts = {"error": ("Action needed", "#44272e"), "warn": ("Review", "#3c3020"),
                   "repair": ("Repair ready", "#163932")}
        title, background = prompts.get(level, ("Checked" if level == "ok" else "Info", "transparent"))
        color = COLORS[level]
        body = escape(message)
        if level in prompts:
            body = f'<b style="color:{color};background-color:{background}">{body}</b>'
        cursor.insertHtml(
            f'<span style="color:#8896a9">{timestamp}</span> &nbsp;'
            f'<b style="color:{color}">{title}</b> &nbsp;'
            f'<span style="color:#dce3ed">{body}</span>')
        self.console.setTextCursor(cursor)
        self.console.ensureCursorVisible()

    def set_status(self, text, level="info"):
        self.status.setText(text)
        self.status.setToolTip("")
        self.status.setStyleSheet(f"color: {COLORS[level]}")

    def reset(self):
        self.edited.line_edit.clear()
        self.original.line_edit.clear()
        self.invalidate()
        self.console.clear()
        self.log("info", "Preflight checks the TIFF and its sidecars without writing files.")
        self.log("info", "Run embeds the checked coordinates in the Photoshopped TIFF.")
        self.edited.line_edit.setFocus()

    def invalidate(self):
        self.report = None
        self.original_caption.setText("Original TIFF" if self.original.path() else "Original TIFF   ·   Optional")
        self.original_caption.setStyleSheet("")
        self.original.line_edit.setStyleSheet("")
        self.original.browse_button.setStyleSheet("")
        self.run_button.setEnabled(False)
        self.preview.display()
        for value in self.details:
            value.display("—")
        ready = bool(self.edited.path())
        self.check_button.setEnabled(ready)
        self.set_status("Ready for preflight" if ready else "Select a Photoshopped TIFF to begin")

    def set_busy(self, busy):
        for widget in (self.edited, self.original, self.reset_button, self.check_button):
            widget.setEnabled(not busy)
        self.run_button.setEnabled(False)
        self.progress.setVisible(busy)
        if not busy:
            self.worker = None

    def start(self, report=None, *, allow_approximate=False):
        self.set_busy(True)
        self.progress.setRange(0, 0)
        self.worker = AnalysisWorker(self.edited.path(), self.original.path(), report,
                                     allow_approximate=allow_approximate)
        signals = self.worker.signals
        signals.log.connect(self.log)
        signals.progress.connect(self.advance)
        signals.finished.connect(self.finish)
        signals.error.connect(self.failed)
        QThreadPool.globalInstance().start(self.worker)

    def advance(self, percent):
        self.progress.setRange(0, 100)
        self.progress.setValue(percent)
        self.set_status(f"Reading raster · {percent}%")

    def check(self):
        self.invalidate()
        self.console.clear()
        self.log("info", f"Checking {self.edited.path().name}…")
        self.set_status("Checking files and coordinates…")
        self.start()

    def commit(self):
        if self.report is None:
            return
        approximate = bool(self.report.approximate_reason)
        if approximate:
            if ApproximateDialog(self, self.report).exec() != QDialog.DialogCode.Accepted:
                return
        elif self.report.replacing:
            answer = QMessageBox.question(
                self, "Replace embedded coordinates?",
                f"Replace the current georeference in {self.edited.path().name} "
                "with the verified coordinates?" +
                (" The edited world file will also be corrected." if self.report.repair is not None else ""),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.set_status("Embedding and verifying coordinates…")
        self.log("info", "Run · Rechecking inputs before writing.")
        self.start(self.report, allow_approximate=approximate)

    def failed(self, message, needs_original=False):
        self.set_busy(False)
        self.invalidate()
        self.log("error", message)
        if needs_original:
            self.original_caption.setText("Original TIFF   ·   Required to check placement")
            self.original_caption.setStyleSheet("color: #ffbf62")
            self.original.line_edit.setStyleSheet("border: 1px solid #ffbf62")
            self.original.browse_button.setStyleSheet("background: #49351e; border-color: #ca953e; color: #ffd99a")
            self.original.line_edit.setFocus()
            self.set_status("Choose the original TIFF, then repeat Preflight", "warn")
        else:
            self.set_status("Follow the highlighted instructions and repeat Preflight", "error")

    def finish(self, result):
        self.set_busy(False)
        if isinstance(result, Report):
            self.report = result
            self.preview.display(result.preview)
            for widget, text in zip(self.details, (result.dimensions, result.crs_name, result.mask)):
                widget.display(text)
            if result.repair is not None:
                self.run_button.setEnabled(True)
                self.set_status("Repair verified · Run will update the TIFF and world file", "ok")
                return
            self.run_button.setEnabled(not result.matched)
            if result.approximate_reason:
                if not result.inputs.original:
                    self.original_caption.setText("Original TIFF   ·   Recommended for repair")
                    self.original_caption.setStyleSheet("color: #ffbf62")
                    self.original.line_edit.setStyleSheet("border: 1px solid #ffbf62")
                if result.matched:
                    self.set_status("Already embedded · Check placement in ArcGIS", "warn")
                else:
                    self.set_status("Approximate placement · Select Run to review", "warn")
                return
            status = "Already embedded" if result.matched else "Ready to run"
            if result.warnings:
                count = len(result.warnings)
                self.set_status(f"{status} · Review {count} warning" + ("s" if count > 1 else ""), "warn")
            else:
                self.set_status(status, "ok")
            self.log("ok", "Preflight complete · Read only")
            if result.warnings:
                self.status.setToolTip("\n".join(result.warnings))
        else:
            approximate = self.report.approximate_reason
            self.report = None
            if approximate:
                self.log("warn", "Approximate coordinates saved. Check and adjust the TIFF in ArcGIS before delivery.")
                self.set_status("Approximate placement saved · Check in ArcGIS", "warn")
                return
            text = "Already embedded" if result == "already" else "Embedded and verified"
            self.log("ok", f"{text} · {self.edited.path()}")
            self.set_status(text, "ok")

    def closeEvent(self, event):
        if self.worker is not None:
            self.set_status("Wait for the current operation to finish before closing.", "warn")
            event.ignore()
        else:
            event.accept()
