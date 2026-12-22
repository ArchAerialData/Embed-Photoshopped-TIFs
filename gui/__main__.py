import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from osgeo import gdal

from .window import MainWindow


def main():
    gdal.SetCacheMax(192 * 1024**2)
    app = QApplication(sys.argv)
    app.setOrganizationName("Arch Aerial")
    app.setApplicationName("GeoTIFF Injector")
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    window = MainWindow()
    if len(sys.argv) > 1:
        window.edited.set_path(sys.argv[1])
    if len(sys.argv) > 2:
        window.original.set_path(sys.argv[2])
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
