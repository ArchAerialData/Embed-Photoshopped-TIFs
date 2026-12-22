"""Probe the native libraries that the selected entry point actually uses."""

import sys
from pathlib import Path

if sys.version_info < (3, 10):
    raise RuntimeError("Python 3.10 or later is required")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import numpy as np
from geotiff import inject_georeference as geo

gdal, osr = geo.load_gdal()
crs = osr.SpatialReference()
crs.ImportFromEPSG(4326)
geo.make_geotiff_tags((0, 1, 0, 0, 0, -1), crs, gdal)
test = gdal.GetDriverByName("MEM").Create("", 2, 2, 1)
pixels = test.GetRasterBand(1).ReadAsArray()
np.fft.rfft2(pixels)

if "--batch" not in sys.argv:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from gui.window import MainWindow

    app = QApplication([])
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    window = MainWindow()
    window.close()
