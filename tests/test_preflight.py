"""Regression coverage for the write boundary, using disposable real TIFFs."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import Qt, QTimer, QEventLoop
from PySide6.QtWidgets import QApplication, QPushButton

from geotiff import inject_georeference as geo
from geotiff.preflight import preflight, run_checked
from geotiff.repair import NeedOriginal
from gui.window import MainWindow


class TestPreflight(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tif = Path(temp.name) / "Site A.tif"
        self.world = self.tif.with_suffix(".tfw")
        self.world.write_text("0.00001\n0\n0\n-0.00001\n-103\n32\n")
        self.gdal, self.osr = geo.load_gdal()
        crs = self.osr.SpatialReference()
        crs.ImportFromEPSG(4326)
        self.prj = self.tif.with_suffix(".prj")
        self.prj.write_text(crs.ExportToWkt())
        ds = self.gdal.GetDriverByName("GTiff").Create(str(self.tif), 160, 128, 4)
        for idx in range(1, 4):
            ds.GetRasterBand(idx).Fill(idx * 50)
        ds.GetRasterBand(4).Fill(255)
        ds = None

    def inspect(self, original=None):
        return preflight(self.tif, original, lambda *_: None, lambda _: None)

    def test_read_only_then_sidecar_only_commit(self):
        before = self.tif.read_bytes()
        report = self.inspect()
        self.assertEqual(before, self.tif.read_bytes())
        self.assertIsNone(report.inputs.original)
        self.assertIn("unchecked", report.warnings[0])
        self.assertFalse(report.matched)
        self.assertEqual(run_checked(report, None), "updated")
        updated = self.inspect()
        self.assertTrue(updated.matched)
        self.assertTrue(np.array_equal(report.preview, updated.preview))
        self.assertEqual(run_checked(updated, None), "already")

    def test_reject_changed_sidecar_before_writing(self):
        report = self.inspect()
        before = self.tif.read_bytes()
        self.world.write_text(self.world.read_text().replace("32", "31"))
        with self.assertRaisesRegex(RuntimeError, "changed"):
            run_checked(report, None)
        self.assertEqual(before, self.tif.read_bytes())

    def test_rollback_after_verification_failure(self):
        report = self.inspect()
        before = self.tif.read_bytes()
        with patch.object(geo, "internal_georeference_matches", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "restored"):
                run_checked(report, None)
        self.assertEqual(before, self.tif.read_bytes())

    def test_invalid_inputs(self):
        with self.assertRaisesRegex(ValueError, "different original"):
            self.inspect(self.tif)
        self.world.write_text("1\n0\n0\n-1\n400000\n4000000\n")
        with self.assertRaisesRegex(ValueError, "bounds"):
            self.inspect()
        self.world.unlink()
        with self.assertRaisesRegex(ValueError, "Site A.tfw"):
            self.inspect()

    def test_blank_alpha_rejected(self):
        ds = self.gdal.Open(str(self.tif), self.gdal.GA_Update)
        ds.GetRasterBand(4).Fill(0)
        ds = None
        with self.assertRaisesRegex(ValueError, "entire image"):
            self.inspect()

    def make_padded_edit(self):
        original = self.tif.with_name("Unedited.tif")
        source = np.random.default_rng(824).integers(0, 256, (128, 160), dtype=np.uint8)
        driver = self.gdal.GetDriverByName("GTiff")
        ds = driver.Create(str(original), 160, 128, 1)
        ds.GetRasterBand(1).WriteArray(source)
        ds.SetGeoTransform(geo.parse_world_file(self.world))
        ds.SetSpatialRef(geo.parse_projection(self.prj, self.osr))
        ds = None
        # GDAL drops an existing TIFF's associated world file when recreating it.
        self.tif.unlink()
        ds = driver.Create(str(self.tif), 167, 147, 4)
        for band in (1, 2, 3):
            ds.GetRasterBand(band).WriteArray(source, 7, 19)
        ds.GetRasterBand(4).WriteArray(np.full_like(source, 255), 7, 19)
        ds = None
        return original

    def test_prompt_and_verified_repair(self):
        original = self.make_padded_edit()
        files = [self.tif, self.world, self.prj, original]
        before = [p.read_bytes() for p in files]
        approximate = self.inspect()
        self.assertIn("19 px", approximate.approximate_reason)
        with self.assertRaisesRegex(ValueError, "Continue anyway"):
            run_checked(approximate, None)
        report = self.inspect(original)
        self.assertEqual(report.repair, (7, 19))
        self.assertEqual([p.read_bytes() for p in files], before)
        self.assertEqual(run_checked(report, original), "updated")
        old, _ = geo.read_internal_georeference(original, self.gdal)
        new, _ = geo.read_internal_georeference(self.tif, self.gdal)
        np.testing.assert_allclose(self.gdal.ApplyGeoTransform(new, 7, 19), (old[0], old[3]),
                                   atol=1e-12, rtol=0)
        self.assertTrue(geo.transforms_close(new, geo.parse_world_file(self.world)))
        self.assertTrue(self.inspect(original).matched)
        self.assertEqual([p.read_bytes() for p in files[2:]], before[2:])

    def test_unrelated_original_blocks_repair(self):
        original = self.make_padded_edit()
        ds = self.gdal.Open(str(original), self.gdal.GA_Update)
        ds.GetRasterBand(1).WriteArray(np.random.default_rng(888).integers(
            0, 256, (128, 160), dtype=np.uint8))
        ds = None
        with self.assertRaises(NeedOriginal):
            self.inspect(original)

    def test_small_grid_difference_can_be_accepted_but_distant_coordinates_cannot(self):
        original = self.make_padded_edit()
        self.world.write_text("0.00001\n0\n0\n-0.00001\n-103.000005\n32\n")
        report = self.inspect(original)
        self.assertTrue(report.approximate_reason)
        self.assertIsNone(report.repair)
        self.world.write_text("0.00001\n0\n0\n-0.00001\n-104.000005\n32\n")
        with self.assertRaises(NeedOriginal):
            self.inspect(original)
        with self.assertRaisesRegex(RuntimeError, "changed"):
            run_checked(report, original, allow_approximate=True)

    def test_continue_anyway_is_explicit_and_uses_existing_sidecars(self):
        self.make_padded_edit()
        before = self.tif.read_bytes(), self.world.read_bytes()
        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.show()
        self.addCleanup(window.close)
        window.edited.set_path(self.tif)
        window.finish(self.inspect())
        self.assertTrue(window.run_button.isEnabled())

        def respond(caption):
            dialog = app.activeModalWidget()
            for button in dialog.findChildren(QPushButton):
                if button.text() == caption:
                    button.click()
                    return
            dialog.reject()

        QTimer.singleShot(0, lambda: respond("Cancel"))
        window.run_button.click()
        self.assertIsNone(window.worker)
        self.assertEqual((self.tif.read_bytes(), self.world.read_bytes()), before)
        QTimer.singleShot(0, lambda: respond("Continue anyway"))
        window.run_button.click()
        loop = QEventLoop()
        window.worker.signals.finished.connect(loop.quit)
        window.worker.signals.error.connect(loop.quit)
        QTimer.singleShot(10000, loop, loop.quit)
        loop.exec()
        app.processEvents()
        self.assertIn("Approximate placement saved", window.status.text())
        self.assertIn("ArcGIS", window.console.toPlainText())
        self.assertFalse(window.run_button.isEnabled())
        self.assertTrue(self.inspect().matched)
        self.assertEqual(self.world.read_bytes(), before[1])

    def test_failed_sidecar_replace_rolls_back_tiff(self):
        original = self.make_padded_edit()
        report = self.inspect(original)
        before = self.tif.read_bytes(), self.world.read_bytes()
        with patch("geotiff.repair.os.replace", side_effect=PermissionError()):
            with self.assertRaisesRegex(RuntimeError, "restored"):
                run_checked(report, original)
        self.assertEqual((self.tif.read_bytes(), self.world.read_bytes()), before)

    def test_window_gates_run_and_invalidates_stale_results(self):
        app = QApplication.instance() or QApplication([])
        window = MainWindow()
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        window.show()
        self.addCleanup(window.close)

        def click(action):
            action.click()
            self.assertFalse(window.run_button.isEnabled())
            loop = QEventLoop()
            window.worker.signals.finished.connect(loop.quit)
            window.worker.signals.error.connect(loop.quit)
            QTimer.singleShot(10000, loop, loop.quit)
            loop.exec()
            app.processEvents()
            self.assertIsNone(window.worker, window.console.toPlainText())

        window.edited.set_path(self.tif)
        self.assertFalse(window.run_button.isEnabled())
        click(window.check_button)
        self.assertTrue(window.run_button.isEnabled(), window.console.toPlainText())
        window.original.set_path(self.tif)
        self.assertFalse(window.run_button.isEnabled())
        click(window.check_button)
        self.assertFalse(window.run_button.isEnabled())
        window.original.line_edit.clear()
        click(window.check_button)
        click(window.run_button)
        self.assertTrue(self.inspect().matched)
        self.assertFalse(window.run_button.isEnabled())
        window.reset_button.click()
        self.assertIsNone(window.edited.path())
