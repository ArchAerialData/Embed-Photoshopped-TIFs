"""Regression for a Photoshop canvas change with stale, already embedded tags."""

import tempfile
import unittest
from pathlib import Path

import numpy as np

import inject_georeference as geo


class CanvasAlignmentTest(unittest.TestCase):
    def test_padding_and_crop_on_rotated_grid(self):
        gdal, osr = geo.load_gdal()
        crs = osr.SpatialReference()
        crs.ImportFromEPSG(32613)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            reference = root / "Site-Original" / "Site-original.tif"
            edited = root / "Photoshopped-Embeds" / "Site.tif"
            reference.parent.mkdir()
            edited.parent.mkdir()
            world = edited.with_suffix(".tfw")
            world.write_text("2\n0.25\n0.5\n-3\n500000\n4000000\n")
            edited.with_suffix(".prj").write_text(crs.ExportToWkt())
            original_transform = geo.parse_world_file(world)
            image = np.random.default_rng(42).integers(0, 256, (300, 320), dtype="uint8")
            # Crop four columns on the left and add eleven rows above the image.
            shifted = np.pad(image[:, 4:], ((11, 0), (0, 0)))
            for path, pixels in [(reference, image), (edited, shifted)]:
                height, width = pixels.shape
                dataset = gdal.GetDriverByName("GTiff").Create(str(path), width, height)
                dataset.GetRasterBand(1).WriteArray(pixels)
                dataset.SetGeoTransform(original_transform)
                dataset.SetSpatialRef(crs)
                dataset = None

            before = edited.read_bytes()
            source_bytes = reference.read_bytes()
            self.assertEqual(geo.main([str(root)]), 1)
            self.assertEqual(edited.read_bytes(), before)

            world.write_text("2\n0.25\n0.5\n-3\n500002.5\n4000034\n")
            self.assertEqual(geo.main([str(root)]), 0)
            self.assertTrue(geo.internal_georeference_matches(
                edited, geo.parse_world_file(world), crs, gdal, osr))
            corrected = edited.read_bytes()
            self.assertEqual(geo.main(["--reference", str(reference), str(edited)]), 0)
            self.assertEqual(edited.read_bytes(), corrected)
            self.assertEqual(reference.read_bytes(), source_bytes)


if __name__ == "__main__":
    unittest.main()
