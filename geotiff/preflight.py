"""Read-only checks and a guarded commit for the single-TIFF desktop workflow."""

from __future__ import annotations

from dataclasses import dataclass
import math
import os
from pathlib import Path

import numpy as np

from . import inject_georeference as geo
from .repair import ApproximatePlacement, NeedOriginal, check_alignment, replace_world, require_nearby_grid


@dataclass(frozen=True)
class Inputs:
    tif: Path
    world: Path
    projection: Path
    original: Path | None
    world_count: int

    def snapshot(self):
        # Include sidecar contents. Their timestamps can be coarse on network drives.
        files = [self.tif, self.world, self.projection]
        if self.original:
            files.append(self.original)
        states = []
        for path in files:
            stat = path.stat()
            states.append((stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns))
        return tuple(states), self.world.read_bytes(), self.projection.read_bytes()


@dataclass(frozen=True)
class Report:
    inputs: Inputs
    snapshot: tuple
    transform: tuple
    crs_wkt: str
    matched: bool
    replacing: bool
    dimensions: str
    crs_name: str
    mask: str
    preview: np.ndarray
    warnings: tuple[str, ...]
    repair: tuple[int, int] | None
    approximate_reason: str | None


def resolve_inputs(tif: Path, original: Path | None) -> Inputs:
    if tif.suffix.lower() not in geo.TIFF_EXTENSIONS or not tif.is_file():
        raise ValueError(f"Choose an existing .tif or .tiff file. Check {tif}")
    if original is None:
        found = geo.find_originals(tif)
        if len(found) > 1:
            raise NeedOriginal("Several originals found. Choose the matching export in Original TIFF.")
        original = found[0] if found else None
    if original:
        if original.suffix.lower() not in geo.TIFF_EXTENSIONS or not original.is_file():
            raise NeedOriginal("Choose an existing .tif or .tiff in Original TIFF, then repeat Preflight.")
        if original.samefile(tif):
            raise NeedOriginal("Choose a different original TIFF. Select the unedited export for this site.")
    sidecars = geo.add_same_folder_sidecars([tif])[1:]
    worlds = [p for p in sidecars if p.suffix.lower() in geo.WORLD_EXTENSIONS]
    projections = [p for p in sidecars if geo.is_projection_file(p)]
    missing = []
    if not worlds:
        missing.append(tif.with_suffix(".tfw").name)
    if not projections:
        missing.append(tif.with_suffix(".prj").name + " or a TIFF .aux.xml with a CRS")
    if missing:
        raise ValueError("Export the original TIFF with its world file and projection in Metashape. "
                         "Place " + " and ".join(missing) + " beside the edited TIFF, then repeat Preflight.")
    try:
        return Inputs(tif, geo.choose_sidecar(tif, worlds, "world file"),
                      geo.choose_sidecar(tif, projections, "projection"), original, len(worlds))
    except ValueError as exc:
        raise ValueError("Conflicting sidecars found. Keep one matching world file and "
                         "one projection file beside the edited TIFF, then repeat Preflight.") from exc


def scan_raster(ds, gdal, progress, warn):
    """Decode every band in bounded windows and sample a small RGBA preview."""
    width, height = ds.RasterXSize, ds.RasterYSize
    if min(width, height, ds.RasterCount) < 1:
        raise ValueError("The TIFF has no readable raster.")
    bands = [ds.GetRasterBand(i + 1) for i in range(ds.RasterCount)]
    colors = [b.GetColorInterpretation() for b in bands]
    alpha = next((i for i, color in enumerate(colors) if color == gdal.GCI_AlphaBand), None)
    rgb = [gdal.GCI_RedBand, gdal.GCI_GreenBand, gdal.GCI_BlueBand]
    channels = [colors.index(color) for color in rgb] if all(c in colors for c in rgb) else [0] * 3
    nodata = [f"band {i}: {b.GetNoDataValue()}" for i, b in enumerate(bands, 1)
              if b.GetNoDataValue() is not None]
    if ds.GetMetadataItem("NODATA_VALUES"):
        nodata.append(ds.GetMetadataItem("NODATA_VALUES"))
    if nodata:
        warn("Check the image in your map viewer for missing colors. Some pixel values are "
             "marked as NoData (" + ", ".join(nodata) + ").")
    if alpha is None:
        warn("This TIFF has no alpha channel. If you need transparency, export again with Save alpha channel enabled.")

    scale = min(1, 720 / width, 420 / height)
    xs = np.linspace(0, width - 1, max(1, round(width * scale)), dtype=int)
    ys = np.linspace(0, height - 1, max(1, round(height * scale)), dtype=int)
    preview = np.full((len(ys), len(xs), 4), 255, np.uint8)
    visible = 0
    first_visible = height
    last_visible = 0
    columns = np.zeros(width, dtype=bool)
    bytes_per_pixel = sum(max(1, gdal.GetDataTypeSize(b.DataType) // 8) for b in bands)
    rows = max(1, min(512, 24 * 1024**2 // (bytes_per_pixel * width)))
    last_percent = -1
    for y in range(0, height, rows):
        count = min(rows, height - y)
        pixels = ds.ReadAsArray(0, y, width, count)
        if pixels.ndim == 2:
            pixels = pixels[None, ...]
        if alpha is not None:
            a = pixels[alpha]
            nonzero = np.count_nonzero(a)
            if nonzero:
                populated = np.flatnonzero(np.any(a, axis=1))
                first_visible = min(first_visible, y + int(populated[0]))
                last_visible = y + int(populated[-1])
                columns |= np.any(a, axis=0)
            visible += nonzero
        selected = (ys >= y) & (ys < y + count)
        if selected.any():
            for dst, src in enumerate(channels + ([alpha] if alpha is not None else [])):
                sample = pixels[src][np.ix_(ys[selected] - y, xs)]
                if sample.dtype != np.uint8:
                    maximum = np.iinfo(sample.dtype).max if sample.dtype.kind in "ui" else 1
                    sample = np.clip(np.real(sample) * (255.0 / maximum), 0, 255)
                preview[selected, :, dst] = sample
        percent = (y + count) * 100 // height
        if percent != last_percent:
            progress(percent)
            last_percent = percent
    margins = []
    if alpha is None:
        mask = "Numeric NoData" if nodata else "No alpha channel"
    else:
        if not visible:
            raise ValueError("The entire image is transparent. Check the Photoshop export.")
        occupied = np.flatnonzero(columns)
        borders = {"top": first_visible, "bottom": height - last_visible - 1,
                   "left": occupied[0], "right": width - occupied[-1] - 1}
        # A lone trailing row/column is common from export rounding at the far edge.
        margins = [f"{n:,} px at the {edge}" for edge, n in borders.items()
                   if n > 1 or (n == 1 and edge in ("top", "left"))]
        mask = f"Alpha · {width * height - visible:,} transparent pixels"
    return preview, mask, bool(nodata), margins


def preflight(tif: Path, original: Path | None, log, progress) -> Report:
    warnings = []

    def warn(message):
        warnings.append(message)
        log("warn", message)

    gdal, osr = geo.load_gdal()
    inputs = resolve_inputs(tif, original)
    start = inputs.snapshot()
    try:
        transform = geo.parse_world_file(inputs.world)
        crs = geo.parse_projection(inputs.projection, osr)
        if crs.Validate() != 0:
            raise ValueError("Invalid projection")
    except (ValueError, RuntimeError) as exc:
        raise ValueError("The coordinates could not be read. Export the original TIFF with its "
                         "world and projection files again. Copy the matching pair beside the edit.") from exc
    log("ok", f"Sidecars found · {inputs.world.name} and {inputs.projection.name}")
    ds = geo.open_internal_tiff(tif, gdal)
    width, height = ds.RasterXSize, ds.RasterYSize
    dimensions = f"{width:,} × {height:,} px"
    crs_name = crs.GetName() or "Custom CRS"
    code = crs.GetAuthorityCode(None)
    if code:
        crs_name += f" · {crs.GetAuthorityName(None)}:{code}"
    log("ok", f"{dimensions} · {ds.RasterCount} bands · {crs_name}")
    corners = [gdal.ApplyGeoTransform(transform, x, y)
               for x in (0, width) for y in (0, height)]
    if not all(math.isfinite(v) for corner in corners for v in corner) or not gdal.InvGeoTransform(transform):
        raise ValueError("Invalid coordinates. Replace the .tfw with the world file from the original export.")
    if crs.IsGeographic() and crs.GetAngularUnitsName().lower().startswith("degree"):
        if any(abs(lon) > 180 or abs(lat) > 90 for lon, lat in corners):
            raise ValueError("Coordinates fall outside longitude/latitude bounds. Use .tfw and .prj files from the same export.")
    repair = None
    approximate_reason = None
    if inputs.original:
        log("info", f"Checking placement against {inputs.original.name}…")
        try:
            transform, repair = check_alignment(tif, inputs.original, transform, crs, gdal, osr, log)
        except ApproximatePlacement as exc:
            approximate_reason = str(exc)
        if repair is not None:
            if (inputs.world.parent != tif.resolve().parent or
                    inputs.world.stem.casefold() != tif.stem.casefold() or
                    (inputs.world.parent == inputs.original.resolve().parent and
                     inputs.original.stem.casefold() == tif.stem.casefold())):
                raise ValueError("Give the edit its own folder and copies of the sidecars before repairing.")
            if inputs.world_count > 1:
                raise ValueError("Keep only one matching world file beside the edit before repairing it.")
    matched = geo.internal_georeference_matches(tif, transform, crs, gdal, osr)
    replacing = not matched and (ds.GetSpatialRef() is not None or
                                 ds.GetGeoTransform(can_return_null=True) is not None)
    if replacing:
        if not inputs.original:
            require_nearby_grid(ds, ds, transform, crs, gdal, osr)
            approximate_reason = "The TIFF and its sidecars contain different coordinates."
        warn("Run will replace the existing coordinates. Confirm you selected the edited TIFF.")
    with tif.open("rb") as stream:
        layout = geo.read_tiff_directory(stream)
    if not matched:
        if not os.access(tif, os.W_OK):
            raise PermissionError("The edited TIFF is read-only. Move a copy and its sidecars to a writable folder.")
        tags = geo.make_geotiff_tags(transform, crs, gdal)
        if not layout["bigtiff"]:
            # Bound the appended directory and payload, including alignment.
            count = len(layout["entries"]) + len(tags)
            extra = 16 + 12 * count + sum(len(payload) + 8 for _, _, payload in tags.values())
            if layout["file_size"] + extra > 0xFFFFFFFF:
                raise ValueError("The classic TIFF is too close to 4 GB. Export as BigTIFF.")
    log("info", "Reading the full image and checking transparency…")
    preview, mask, has_nodata, margins = scan_raster(ds, gdal, progress, warn)
    if margins and not inputs.original:
        approximate_reason = "A transparent border (" + ", ".join(margins) + ") may have shifted the image."
    if not inputs.original and not approximate_reason:
        warn("Alignment unchecked. If you cropped, moved or resized the image, add the Original TIFF and repeat Preflight.")
    log("ok", mask + ("" if has_nodata else " · No numeric NoData"))
    if start != inputs.snapshot():
        raise RuntimeError("Inputs changed during preflight. Check again.")
    if repair is not None:
        dx, dy = repair
        movements = []
        if dx:
            movements.append(f"{abs(dx):,} px {'right' if dx > 0 else 'left'}")
        if dy:
            movements.append(f"{abs(dy):,} px {'down' if dy > 0 else 'up'}")
        shift = "Image shifted " + " and ".join(movements) if movements else "World file is offset"
        log("repair", f"{shift}. Select Run to correct the edited TIFF and {inputs.world.name}.")
    elif approximate_reason:
        warn(approximate_reason)
        if not inputs.original:
            log("info", "For automatic repair, add the original GeoTIFF and repeat Preflight.")
        if matched:
            warn("These coordinates are already embedded. Check placement in ArcGIS before using the TIFF.")
        else:
            warn("For a starting point in ArcGIS, select Run, then Continue anyway. Check placement manually.")
    elif matched:
        log("ok", "Embedded coordinates already match the sidecars.")
    return Report(inputs, start, transform, crs.ExportToWkt(), matched, replacing,
                  dimensions, crs_name, mask, preview, tuple(warnings), repair, approximate_reason)


def run_checked(report: Report, original: Path | None, *, allow_approximate=False):
    """Re-resolve references and guard the exact inputs that passed preflight."""
    if report.approximate_reason and not report.matched and not allow_approximate:
        raise ValueError("Confirm approximate placement with Continue anyway before writing.")
    tif = report.inputs.tif
    expected = tif.stat()
    current = resolve_inputs(tif, original)
    if current != report.inputs or current.snapshot() != report.snapshot:
        raise RuntimeError("Inputs changed since preflight. Check the files and run preflight again.")
    gdal, osr = geo.load_gdal()
    crs = osr.SpatialReference()
    crs.ImportFromWkt(report.crs_wkt)
    crs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    def commit_world():
        replace_world(current.world, report.snapshot[1], report.transform)

    return geo.embed_transform(tif, report.transform, crs, gdal, osr, expected,
                               commit_world=commit_world if report.repair is not None else None)
