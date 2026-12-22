# Frontend sources

The desktop app uses PySide6. All reused code and branding live in this project. Running the app requires no other checkout.

- [PointCloud DEM Accuracy Verification](https://github.com/ArchAerialData/PointCloud-DEM-Accuracy-Verification/tree/b465df341e050a0f0daed3546a76acc43e196084/src/deliverable_accuracy_qa/gui) supplied the FileDropInput widget, QRunnable worker and signal pattern, and Qt stylesheet base. The local version adds separate browse histories, path invalidation, a read-only preview and commit gating.
- [AALLC GUI Template](https://github.com/ArchAerialData/AALLC-GUI-Template/tree/308774e8c3869db234b79e294cf967461fa5af34/gui/static) supplied the circle logo and dark theme colors. The controls use Windows system icon glyphs.

New raster checks belong in [preflight.py](../geotiff/preflight.py). Emit findings through the worker's log and progress callbacks. Keep widgets on the main thread and writes behind the checked report.
