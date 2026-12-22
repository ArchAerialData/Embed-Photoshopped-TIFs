"""Estimate a single canvas translation, then verify it on separate image patches."""

from collections import Counter
from pathlib import Path
import os
import tempfile

import numpy as np

from . import inject_georeference as geo


class NeedOriginal(ValueError):
    """Preflight needs an original GeoTIFF before the user can continue."""


class ApproximatePlacement(ValueError):
    """The existing sidecars can provide a starting point for manual registration."""


def require_nearby_grid(reference, edited, transform, crs, gdal, osr):
    """Limit unverified placement using the reference's own pixel coordinates."""
    old = reference.GetGeoTransform(can_return_null=True)
    reference_crs = reference.GetSpatialRef()
    if reference_crs and not geo.spatial_refs_match(reference_crs, crs, osr):
        raise NeedOriginal("Coordinate systems disagree. Choose the correct original and its matching sidecars.")
    if old is None:
        return
    inverse = gdal.InvGeoTransform(old)
    if inverse is None:
        raise NeedOriginal("The reference grid is invalid. Choose a fresh original export.")
    width, height = reference.RasterXSize, reference.RasterYSize
    # A half-frame error is too large to offer as an approximation.
    for u, v in ((0, 0), (0, 1), (1, 0), (1, 1)):
        point = gdal.ApplyGeoTransform(transform, u * edited.RasterXSize, v * edited.RasterYSize)
        x, y = gdal.ApplyGeoTransform(inverse, *point)
        if max(abs(x / width - u), abs(y / height - v)) >= 0.5:
            raise NeedOriginal("The proposed placement differs by at least half the image. "
                               "Check the site, original TIFF and sidecars before retrying.")


def phase_offset(a, b):
    """Measure a whole-pixel translation from the peak of the phase correlation."""
    if not np.isfinite(a).all() or not np.isfinite(b).all() or not a.std() or not b.std():
        return None
    window = np.outer(np.hanning(a.shape[0]), np.hanning(a.shape[1]))
    left = np.fft.rfft2((a - a.mean()) * window)
    right = np.fft.rfft2((b - b.mean()) * window)
    cross = right * left.conj()
    magnitude = np.abs(cross)
    cross /= np.maximum(magnitude, max(1e-12, magnitude.max() * 1e-10))
    scores = np.fft.irfft2(cross, s=a.shape, axes=(0, 1))
    row, col = np.unravel_index(scores.argmax(), scores.shape)
    peak = scores[row, col]
    scores[row, col] = 0
    if peak < 0.06 or peak < 1.5 * scores.max():
        return None
    height, width = a.shape
    return (int(col if col <= width // 2 else col - width),
            int(row if row <= height // 2 else row - height))


def estimate_shift(source, edited, gdal):
    """Vote across the image. Center the search to accommodate large padding."""
    left = geo.alignment_band(source, gdal)
    right = geo.alignment_band(edited, gdal)
    common_width = min(left.XSize, right.XSize)
    common_height = min(left.YSize, right.YSize)
    width = min(common_width, 1024)
    height = min(common_height, 1024)
    base_x = (right.XSize - left.XSize) // 2
    base_y = (right.YSize - left.YSize) // 2
    # A small image can fit in one window. Count each distinct sample only once.
    xs = {round(f * (common_width - width)) - min(0, base_x) for f in (0.15, 0.5, 0.85)}
    ys = {round(f * (common_height - height)) - min(0, base_y) for f in (0.15, 0.5, 0.85)}
    votes = Counter()
    for y in sorted(ys):
        for x in sorted(xs):
            a = left.ReadAsArray(x, y, width, height)
            b = right.ReadAsArray(x + base_x, y + base_y, width, height)
            delta = phase_offset(a, b)
            if delta is not None:
                votes[base_x + delta[0], base_y + delta[1]] += 1
    if not votes:
        return None
    shift, count = votes.most_common(1)[0]
    return shift if count > len(xs) * len(ys) / 2 else None


def check_alignment(tif, original, transform, crs, gdal, osr, log):
    try:
        result = geo.verify_canvas_alignment(tif, original, transform, crs, gdal, osr)
    except geo.AlignmentMismatch as exc:
        partial = exc.matches > 0 or exc.tested < 4
    except geo.GridMismatch as exc:
        source = geo.open_internal_tiff(original, gdal)
        edited = geo.open_internal_tiff(tif, gdal)
        require_nearby_grid(source, edited, transform, crs, gdal, osr)
        raise ApproximatePlacement("The pixel grids differ. The image may need a small shift or rescaling.") from exc
    except (ValueError, RuntimeError) as exc:
        raise NeedOriginal(
            "Check that Original TIFF is the georeferenced export from this site. "
            "Use its matching .tfw and .prj and keep the original pixel size."
        ) from exc
    else:
        log("ok", result)
        return transform, None

    log("info", "The images do not line up. Measuring the shift against the original…")
    source = geo.open_internal_tiff(original, gdal)
    edited = geo.open_internal_tiff(tif, gdal)
    shift = estimate_shift(source, edited, gdal)
    if shift is None:
        if not partial:
            raise NeedOriginal("No image areas matched. Check that the original and edit show the same site.")
        require_nearby_grid(source, edited, transform, crs, gdal, osr)
        raise ApproximatePlacement("Too few areas matched to verify exact placement.")
    dx, dy = shift
    # Retain the original pixel vectors, including both rotation terms.
    old = source.GetGeoTransform()
    x, y = gdal.ApplyGeoTransform(old, -dx, -dy)
    corrected = (x, old[1], old[2], y, old[4], old[5])
    try:
        result = geo.verify_canvas_alignment(tif, original, corrected, crs, gdal, osr)
    except geo.AlignmentMismatch as exc:
        if not partial and exc.matches == 0 and exc.tested >= 4:
            raise NeedOriginal("No image areas matched. Choose the original from the same site.") from exc
        require_nearby_grid(source, edited, transform, crs, gdal, osr)
        raise ApproximatePlacement("Image details disagree about how far the image shifted.") from exc
    except ValueError as exc:
        raise NeedOriginal("The images have too little overlap. Choose the correct original.") from exc
    log("ok", result)
    return corrected, shift


def world_bytes(transform):
    x, a, b, y, d, e = transform
    values = (a, d, b, e, x + (a + b) / 2, y + (d + e) / 2)
    return "".join(f"{value:.17g}\n" for value in values).encode("ascii")


def replace_world(path: Path, expected: bytes, transform):
    """Only publish the new sidecar once the TIFF has verified successfully."""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        staged = Path(stream.name)
    try:
        staged.write_bytes(world_bytes(transform))
        if not geo.transforms_close(geo.parse_world_file(staged), transform):
            raise ValueError("The corrected world file did not verify. Check the source export.")
        if path.read_bytes() != expected:
            raise RuntimeError("World file changed. Repeat Preflight.")
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)
