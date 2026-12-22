"""Adapted from ArchAerialData/PointCloud-DEM-Accuracy-Verification's AnalysisWorker."""

from PySide6.QtCore import QObject, QRunnable, Signal, Slot

from geotiff.preflight import preflight, run_checked
from geotiff.repair import NeedOriginal


class WorkerSignals(QObject):
    log = Signal(str, str)
    progress = Signal(int)
    error = Signal(str, bool)
    finished = Signal(object)


class AnalysisWorker(QRunnable):
    def __init__(self, tif, original, report=None, *, allow_approximate=False):
        super().__init__()
        self.tif = tif
        self.original = original
        self.report = report
        self.allow_approximate = allow_approximate
        self.signals = WorkerSignals()

    @Slot()
    def run(self):
        try:
            if self.report is None:
                result = preflight(self.tif, self.original, self.signals.log.emit,
                                   self.signals.progress.emit)
            else:
                result = run_checked(self.report, self.original, allow_approximate=self.allow_approximate)
        except NeedOriginal as exc:
            self.signals.error.emit(str(exc), True)
        except ValueError as exc:
            self.signals.error.emit(str(exc), False)
        except OSError:
            self.signals.error.emit(
                "Check that the files are available, close them in other apps and repeat Preflight. "
                "Use a writable folder for the edited TIFF and sidecars.", False)
        except Exception as exc:
            if "rollback also failed" in str(exc):
                message = "The update failed and could not be undone. Restore the edited TIFF from a backup before retrying."
            elif "changed" in str(exc):
                message = "The files changed. Check the selected files and repeat Preflight before running."
            elif self.report is not None:
                message = "The update could not be verified. Close the files, check write access and repeat Preflight."
            else:
                message = "Could not check this image. Open it in Photoshop to verify it loads, then save a fresh TIFF and retry."
            self.signals.error.emit(message, False)
        else:
            self.signals.finished.emit(result)
