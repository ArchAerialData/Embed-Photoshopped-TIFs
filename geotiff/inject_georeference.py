#!/usr/bin/env python3
"""Embed matching world-file and projection georeferencing into TIFFs in place.

This script is intended to be launched by ``Inject GeoReference.cmd``.  It can
also be called directly from a Python environment that provides GDAL's
``osgeo`` package.
"""

from __future__ import annotations

import argparse
import math
import os
import struct
import sys
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Iterable, Sequence


TIFF_EXTENSIONS = {".tif", ".tiff"}
WORLD_EXTENSIONS = {".tfw", ".tifw", ".tfwx", ".wld"}
PRJ_EXTENSION = ".prj"
PAM_AUX_SUFFIX = ".aux.xml"
SUPPORTED_EXTENSIONS = TIFF_EXTENSIONS | WORLD_EXTENSIONS | {PRJ_EXTENSION}
GEOTIFF_TAGS = frozenset({33550, 33922, 34264, 34735, 34736, 34737})
TIFF_TYPE_SIZES = {
    1: 1,   # BYTE
    2: 1,   # ASCII
    3: 2,   # SHORT
    4: 4,   # LONG
    5: 8,   # RATIONAL
    6: 1,   # SBYTE
    7: 1,   # UNDEFINED
    8: 2,   # SSHORT
    9: 4,   # SLONG
    10: 8,  # SRATIONAL
    11: 4,  # FLOAT
    12: 8,  # DOUBLE
    13: 4,  # IFD
    16: 8,  # LONG8
    17: 8,  # SLONG8
    18: 8,  # IFD8
}


def load_gdal():
    try:
        from osgeo import gdal, osr
    except ImportError as exc:
        raise RuntimeError(
            "GDAL's Python bindings were not found. Run this through one of "
            "the supplied .cmd launchers on a computer with ArcGIS Pro, GDAL, "
            "OSGeo4W, or QGIS installed."
        ) from exc

    gdal.UseExceptions()
    osr.UseExceptions()
    # An update must be stored in the TIFF itself.  Disabling PAM prevents a
    # fallback .aux.xml file from making an unsuccessful update look valid.
    gdal.SetConfigOption("GDAL_PAM_ENABLED", "NO")
    return gdal, osr


def normalized_path(path: Path) -> str:
    """Return a case-insensitive path key suitable for Windows de-duplication."""
    return os.path.normcase(os.path.abspath(str(path)))


def unique_paths(paths: Iterable[Path]) -> list[Path]:
    found: dict[str, Path] = {}
    for path in paths:
        found.setdefault(normalized_path(path), path.resolve())
    return list(found.values())


def is_tiff_aux_xml(path: Path) -> bool:
    """Return whether *path* is a GDAL/ArcGIS auxiliary XML for a TIFF."""
    name = path.name.casefold()
    return any(name.endswith(extension + PAM_AUX_SUFFIX) for extension in TIFF_EXTENSIONS)


def is_supported_file(path: Path) -> bool:
    return path.suffix.casefold() in SUPPORTED_EXTENSIONS or is_tiff_aux_xml(path)


def sidecar_key(path: Path) -> str:
    """Return the TIFF stem matched by a conventional or PAM sidecar."""
    name = path.name.casefold()
    for extension in TIFF_EXTENSIONS:
        suffix = extension + PAM_AUX_SUFFIX
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return path.stem.casefold()


def is_projection_file(path: Path) -> bool:
    return path.suffix.casefold() == PRJ_EXTENSION or is_tiff_aux_xml(path)


def collect_inputs(arguments: Sequence[str]) -> tuple[list[Path], list[Path]]:
    """Collect supported files from dropped files and folders.

    Folder searches are recursive.  Explicitly supplied unsupported files are
    reported so a mistaken drag-and-drop is visible to the operator.
    """
    collected: list[Path] = []
    ignored: list[Path] = []

    for raw_argument in arguments:
        path = Path(raw_argument).expanduser()
        if not path.exists():
            ignored.append(path)
            continue

        if path.is_dir():
            try:
                for candidate in path.rglob("*"):
                    if candidate.is_file() and is_supported_file(candidate):
                        collected.append(candidate)
            except OSError:
                ignored.append(path)
        elif path.is_file() and is_supported_file(path):
            collected.append(path)
        else:
            ignored.append(path)

    return unique_paths(collected), ignored


def add_same_folder_sidecars(files: Sequence[Path]) -> list[Path]:
    """Find matching sidecars when only a TIFF was dropped."""
    expanded = list(files)
    tiffs = [path for path in files if path.suffix.casefold() in TIFF_EXTENSIONS]
    known = {normalized_path(path) for path in files}

    for tif in tiffs:
        try:
            siblings = list(tif.parent.iterdir())
        except OSError:
            continue
        for sibling in siblings:
            if (
                sibling.is_file()
                and sidecar_key(sibling) == tif.stem.casefold()
                and (
                    sibling.suffix.casefold() in WORLD_EXTENSIONS
                    or is_projection_file(sibling)
                )
                and normalized_path(sibling) not in known
            ):
                expanded.append(sibling.resolve())
                known.add(normalized_path(sibling))

    return expanded


def read_text(path: Path) -> str:
    """Read common PRJ/world-file encodings, including UTF-8 BOM files."""
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError(f"could not decode text in {path.name}")


def parse_world_file(path: Path) -> tuple[float, float, float, float, float, float]:
    """Convert a six-line world file to a GDAL/GeoTIFF geotransform.

    World files locate the center of the upper-left pixel.  GDAL's origin is
    the outer corner of that pixel, hence the half-pixel adjustment below.
    """
    lines = [line.strip() for line in read_text(path).splitlines() if line.strip()]
    if len(lines) != 6:
        raise ValueError(f"{path.name} must contain exactly six numeric values")

    try:
        values = [float(line) for line in lines]
    except ValueError as exc:
        raise ValueError(f"{path.name} contains a non-numeric value") from exc

    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{path.name} contains a non-finite value")

    # World-file line order is A, D, B, E, C, F.
    pixel_x, rotation_y, rotation_x, pixel_y, center_x, center_y = values
    determinant = pixel_x * pixel_y - rotation_x * rotation_y
    if determinant == 0.0:
        raise ValueError(f"{path.name} describes a zero-area pixel transform")

    origin_x = center_x - 0.5 * pixel_x - 0.5 * rotation_x
    origin_y = center_y - 0.5 * rotation_y - 0.5 * pixel_y
    return origin_x, pixel_x, rotation_x, origin_y, rotation_y, pixel_y


def read_projection_text(path: Path) -> str:
    """Read a CRS definition from a PRJ or TIFF PAM auxiliary XML file."""
    if path.suffix.casefold() == PRJ_EXTENSION:
        return read_text(path).strip()

    try:
        root = ET.fromstring(path.read_bytes())
    except ET.ParseError as exc:
        raise ValueError(f"{path.name} is not valid XML: {exc}") from exc

    # GDAL PAM commonly writes <SRS>; ArcGIS writes a nested <WKT> inside its
    # GeodataXform metadata. ElementTree expands namespace-qualified names,
    # so compare only each element's local name.
    for wanted_name in ("SRS", "WKT"):
        for element in root.iter():
            local_name = element.tag.rsplit("}", 1)[-1]
            if local_name.casefold() == wanted_name.casefold():
                value = (element.text or "").strip()
                if value:
                    return value

    raise ValueError(f"{path.name} does not contain an SRS or WKT definition")


def parse_projection(path: Path, osr):
    wkt = read_projection_text(path)
    if not wkt:
        raise ValueError(f"{path.name} is empty")

    spatial_ref = osr.SpatialReference()
    result = spatial_ref.SetFromUserInput(wkt)
    if result != 0:
        raise ValueError(f"{path.name} does not contain a valid coordinate system")
    spatial_ref.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return spatial_ref


def contents_match(paths: Sequence[Path]) -> bool:
    if len(paths) < 2:
        return True
    try:
        first = paths[0].read_bytes()
        return all(path.read_bytes() == first for path in paths[1:])
    except OSError:
        return False


def choose_sidecar(
    tif: Path,
    candidates: Sequence[Path],
    label: str,
) -> Path:
    """Prefer a same-folder sidecar, otherwise require one unambiguous match."""
    local = [path for path in candidates if normalized_path(path.parent) == normalized_path(tif.parent)]
    preferred = local or list(candidates)

    if not preferred:
        raise ValueError(f"no matching {label} was found")
    if len(preferred) == 1:
        return preferred[0]
    if contents_match(preferred):
        return preferred[0]

    locations = ", ".join(str(path) for path in preferred)
    raise ValueError(f"multiple conflicting {label} files were found: {locations}")


def transforms_close(left: Sequence[float], right: Sequence[float]) -> bool:
    return all(
        math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=1e-14)
        for a, b in zip(left, right)
    )


def spatial_refs_match(left, right, osr) -> bool:
    """Compare horizontal CRSs while ignoring storage-only axis mappings."""
    if left is None or right is None:
        return False

    left_copy = left.Clone()
    right_copy = right.Clone()
    # A Metashape GeoTIFF can contain an unnamed vertical component even when
    # its companion PRJ describes only the horizontal CRS. That is not a
    # reason to rewrite an otherwise correctly georeferenced source TIFF.
    left_copy.StripVertical()
    right_copy.StripVertical()
    left_copy.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    right_copy.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return bool(
        left_copy.IsSame(
            right_copy,
            ["IGNORE_DATA_AXIS_TO_SRS_AXIS_MAPPING=YES"],
        )
    )


def open_internal_tiff(tif: Path, gdal):
    dataset = gdal.OpenEx(
        str(tif),
        gdal.OF_RASTER,
        allowed_drivers=["GTiff"],
        open_options=["GEOREF_SOURCES=INTERNAL"],
    )
    if dataset is None:
        raise RuntimeError(f"GDAL could not open {tif}")
    return dataset


def read_internal_georeference(tif: Path, gdal):
    dataset = open_internal_tiff(tif, gdal)

    try:
        if dataset.RasterXSize < 1 or dataset.RasterYSize < 1:
            raise RuntimeError("TIFF has invalid raster dimensions")
        stored_ref = dataset.GetSpatialRef()
        return (
            dataset.GetGeoTransform(can_return_null=True),
            stored_ref.Clone() if stored_ref is not None else None,
        )
    finally:
        dataset = None


def internal_georeference_matches(
    tif: Path,
    geotransform: Sequence[float],
    spatial_ref,
    gdal,
    osr,
) -> bool:
    stored_transform, stored_ref = read_internal_georeference(tif, gdal)
    return (
        stored_transform is not None
        and transforms_close(stored_transform, geotransform)
        and spatial_refs_match(stored_ref, spatial_ref, osr)
    )


def find_originals(tif: Path) -> list[Path]:
    """Look for a paired original in the export layout, without a recursive search."""
    def original_folder(folder: Path) -> bool:
        return folder.name.casefold().endswith(("original", "originals"))

    if tif.stem.casefold().endswith("-original") or original_folder(tif.parent):
        return []
    folders = [tif.parent]
    folders.extend(folder for folder in tif.parent.parent.iterdir()
                   if original_folder(folder) and folder.is_dir())
    candidates = []
    for folder in folders:
        stems = [tif.stem + "-original"]
        if folder != tif.parent:
            stems.append(tif.stem)
        for stem in stems:
            for ext in TIFF_EXTENSIONS:
                candidate = folder / (stem + ext)
                if candidate.is_file():
                    candidates.append(candidate)
    return candidates


def alignment_band(dataset, gdal):
    # Prefer green for RGB(A) exports. Use band one for grayscale imagery.
    for i in range(2, dataset.RasterCount + 1):
        candidate = dataset.GetRasterBand(i)
        if candidate.GetColorInterpretation() == gdal.GCI_GreenBand:
            return candidate
    return dataset.GetRasterBand(1)


def patch_edge_correlation(original_band, edited_band, x, y, dx, dy, size):
    """Return None for blank or transparent patches with insufficient detail."""
    import numpy as np

    left = (x, y, size, size)
    right = (x + dx, y + dy, size, size)
    a = original_band.ReadAsArray(*left).astype("float64")
    b = edited_band.ReadAsArray(*right).astype("float64")
    valid = ((original_band.GetMaskBand().ReadAsArray(*left) != 0)
             & (edited_band.GetMaskBand().ReadAsArray(*right) != 0)
             & np.isfinite(a) & np.isfinite(b))
    if valid.mean() < 0.75:
        return None

    # Neighbor differences compare edges while tolerating brightness edits.
    horizontal = valid[:, 1:] & valid[:, :-1]
    vertical = valid[1:, :] & valid[:-1, :]

    def edges(patch):
        return np.concatenate((np.diff(patch, axis=1)[horizontal],
                               np.diff(patch, axis=0)[vertical]))

    ea, eb = edges(a), edges(b)
    if ea.std() == 0 or eb.std() == 0:
        return None
    return float(np.corrcoef(ea, eb)[0, 1])


class AlignmentMismatch(ValueError):
    """The grids are compatible but image details do not line up."""

    def __init__(self, message, matches, tested):
        super().__init__(message)
        self.matches = matches
        self.tested = tested


class GridMismatch(ValueError):
    """The grids differ in pixel size, angle or subpixel position."""


def verify_canvas_alignment(tif, original, transform, spatial_ref, gdal, osr):
    """Check a proposed translation against image detail across the overlap."""
    source = open_internal_tiff(original, gdal)
    edited = open_internal_tiff(tif, gdal)
    old = source.GetGeoTransform(can_return_null=True)
    if old is None or not spatial_refs_match(source.GetSpatialRef(), spatial_ref, osr):
        raise ValueError(f"original lacks a compatible internal georeference: {original}")
    if not transforms_close([old[i] for i in (1, 2, 4, 5)],
                            [transform[i] for i in (1, 2, 4, 5)]):
        raise GridMismatch("pixel scale or rotation differs from the original; check registration")
    inverse = gdal.InvGeoTransform(transform)
    if inverse is None:
        raise ValueError("cannot invert the proposed world-file transform")
    col, row = gdal.ApplyGeoTransform(inverse, old[0], old[3])
    dx, dy = round(col), round(row)
    if max(abs(col - dx), abs(row - dy)) > 0.05:
        raise GridMismatch("original and proposed pixel grids differ by a fractional pixel")

    left, top = max(0, -dx), max(0, -dy)
    right = min(source.RasterXSize, edited.RasterXSize - dx)
    bottom = min(source.RasterYSize, edited.RasterYSize - dy)
    size = min(96, (right - left) // 5, (bottom - top) // 5)
    if size < 8:
        raise ValueError("too little overlap with the original to verify canvas alignment")
    matches = []
    tested = 0
    original_band = alignment_band(source, gdal)
    edited_band = alignment_band(edited, gdal)
    for iy in range(5):
        for ix in range(5):
            x = left + (2 * ix + 1) * (right - left) // 10 - size // 2
            y = top + (2 * iy + 1) * (bottom - top) // 10 - size // 2
            score = patch_edge_correlation(original_band, edited_band, x, y, dx, dy, size)
            if score is None:
                continue
            tested += 1
            if score >= 0.75:
                matches.append((ix, iy))
    if (len(matches) < max(4, math.ceil(0.6 * tested))
            or len({x for x, _ in matches}) < 2 or len({y for _, y in matches}) < 2):
        raise AlignmentMismatch(
            f"world file did not establish image alignment with {original.name} "
            f"({len(matches)}/{tested} matching patches at offset {dx}, {dy}). "
            "Check for canvas padding or cropping and correct the world-file origin.",
            len(matches), tested,
        )
    return (f"{len(matches)}/{tested} patches match {original.name} "
            f"(offset {dx:+d} columns, {dy:+d} rows)")


def read_tiff_directory(stream):
    """Read the first TIFF/BigTIFF IFD without interpreting private tags."""
    stream.seek(0)
    header = stream.read(16)
    if len(header) < 8 or header[:2] not in {b"II", b"MM"}:
        raise RuntimeError("file does not have a valid TIFF header")

    endian = "<" if header[:2] == b"II" else ">"
    magic = struct.unpack(endian + "H", header[2:4])[0]
    if magic == 42:
        bigtiff = False
        pointer_size = 4
        pointer_format = "I"
        count_size = 2
        count_format = "H"
        entry_size = 12
        pointer_position = 4
        first_ifd = struct.unpack(endian + pointer_format, header[4:8])[0]
    elif magic == 43:
        if len(header) < 16:
            raise RuntimeError("BigTIFF header is incomplete")
        offset_size, reserved = struct.unpack(endian + "HH", header[4:8])
        if offset_size != 8 or reserved != 0:
            raise RuntimeError("unsupported BigTIFF header layout")
        bigtiff = True
        pointer_size = 8
        pointer_format = "Q"
        count_size = 8
        count_format = "Q"
        entry_size = 20
        pointer_position = 8
        first_ifd = struct.unpack(endian + pointer_format, header[8:16])[0]
    else:
        raise RuntimeError(f"unsupported TIFF version {magic}")

    stream.seek(0, os.SEEK_END)
    file_size = stream.tell()
    if first_ifd <= 0 or first_ifd + count_size > file_size:
        raise RuntimeError("first TIFF directory offset is invalid")

    stream.seek(first_ifd)
    raw_count = stream.read(count_size)
    if len(raw_count) != count_size:
        raise RuntimeError("first TIFF directory is incomplete")
    entry_count = struct.unpack(endian + count_format, raw_count)[0]
    if entry_count > 65535:
        raise RuntimeError("first TIFF directory contains an unreasonable number of tags")

    directory_size = count_size + entry_count * entry_size + pointer_size
    if first_ifd + directory_size > file_size:
        raise RuntimeError("first TIFF directory extends beyond the file")

    entries = []
    for _ in range(entry_count):
        raw = stream.read(entry_size)
        tag, type_id = struct.unpack(endian + "HH", raw[:4])
        if bigtiff:
            value_count = struct.unpack(endian + "Q", raw[4:12])[0]
            value_field = raw[12:20]
        else:
            value_count = struct.unpack(endian + "I", raw[4:8])[0]
            value_field = raw[8:12]
        entries.append(
            {
                "tag": tag,
                "type": type_id,
                "count": value_count,
                "value_field": value_field,
                "raw": raw,
            }
        )

    next_pointer_raw = stream.read(pointer_size)
    return {
        "endian": endian,
        "bigtiff": bigtiff,
        "pointer_size": pointer_size,
        "pointer_format": pointer_format,
        "count_size": count_size,
        "count_format": count_format,
        "entry_size": entry_size,
        "pointer_position": pointer_position,
        "first_ifd": first_ifd,
        "file_size": file_size,
        "entries": entries,
        "next_pointer_raw": next_pointer_raw,
    }


def read_entry_payload(stream, layout, entry) -> bytes:
    type_size = TIFF_TYPE_SIZES.get(entry["type"])
    if type_size is None:
        raise RuntimeError(f"unsupported TIFF field type {entry['type']}")
    byte_count = type_size * entry["count"]
    if byte_count <= layout["pointer_size"]:
        return entry["value_field"][:byte_count]

    offset = struct.unpack(
        layout["endian"] + layout["pointer_format"],
        entry["value_field"],
    )[0]
    if offset + byte_count > layout["file_size"]:
        raise RuntimeError(f"TIFF tag {entry['tag']} points outside the file")
    stream.seek(offset)
    payload = stream.read(byte_count)
    if len(payload) != byte_count:
        raise RuntimeError(f"TIFF tag {entry['tag']} is incomplete")
    return payload


def convert_payload_endian(
    payload: bytes,
    type_id: int,
    value_count: int,
    source_endian: str,
    destination_endian: str,
) -> bytes:
    if source_endian == destination_endian or type_id in {1, 2, 6, 7}:
        return payload

    formats = {
        3: "H",
        4: "I",
        5: "II",
        8: "h",
        9: "i",
        10: "ii",
        11: "f",
        12: "d",
        13: "I",
        16: "Q",
        17: "q",
        18: "Q",
    }
    item_format = formats.get(type_id)
    if item_format is None:
        raise RuntimeError(f"cannot byte-swap TIFF field type {type_id}")
    full_format = item_format * value_count
    values = struct.unpack(source_endian + full_format, payload)
    return struct.pack(destination_endian + full_format, *values)


def make_geotiff_tags(geotransform, spatial_ref, gdal) -> dict[int, tuple[int, int, bytes]]:
    """Let GDAL encode the CRS in a tiny in-memory donor, then extract tags."""
    virtual_path = f"/vsimem/georef-inject-{uuid.uuid4().hex}.tif"
    donor = gdal.GetDriverByName("GTiff").Create(virtual_path, 1, 1, 1, gdal.GDT_Byte)
    if donor is None:
        raise RuntimeError("could not create the in-memory GeoTIFF tag template")
    try:
        donor.SetGeoTransform(geotransform)
        donor.SetSpatialRef(spatial_ref)
        donor.GetRasterBand(1).Fill(0)
        donor.FlushCache()
    finally:
        donor = None

    try:
        raw_tiff = bytes(gdal.VSIGetMemFileBuffer_unsafe(virtual_path))
    finally:
        gdal.Unlink(virtual_path)

    import io

    stream = io.BytesIO(raw_tiff)
    layout = read_tiff_directory(stream)
    tags: dict[int, tuple[int, int, bytes]] = {}
    for entry in layout["entries"]:
        if entry["tag"] in GEOTIFF_TAGS:
            payload = read_entry_payload(stream, layout, entry)
            tags[entry["tag"]] = (entry["type"], entry["count"], payload)

    if 34735 not in tags:
        raise RuntimeError("GDAL did not produce a GeoKey directory from the PRJ")
    if not ({33550, 33922}.issubset(tags) or 34264 in tags):
        raise RuntimeError("GDAL did not produce an affine GeoTIFF transform")
    tags[-1] = (0, 0, layout["endian"].encode("ascii"))
    return tags


def align_up(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def append_geotiff_directory(
    tif: Path,
    donor_tags: dict[int, tuple[int, int, bytes]],
    expected_stat=None,
):
    """Append a replacement first IFD while leaving all image data untouched."""
    source_endian = donor_tags[-1][2].decode("ascii")
    replacement_tags = {tag: value for tag, value in donor_tags.items() if tag >= 0}

    with tif.open("r+b") as stream:
        if os.name == "nt":
            import msvcrt

            # Serialize writers across windows without locking raster data.
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        if expected_stat is not None:
            current = os.fstat(stream.fileno())
            if (not os.path.samestat(current, expected_stat)
                    or current.st_size != expected_stat.st_size
                    or current.st_mtime_ns != expected_stat.st_mtime_ns):
                raise RuntimeError("TIFF changed during validation. Run preflight again.")
        layout = read_tiff_directory(stream)
        endian = layout["endian"]
        pointer_size = layout["pointer_size"]
        pointer_format = layout["pointer_format"]
        entry_size = layout["entry_size"]
        original_size = layout["file_size"]
        original_ifd = layout["first_ifd"]

        existing = {
            entry["tag"]: entry
            for entry in layout["entries"]
            if entry["tag"] not in GEOTIFF_TAGS
        }
        all_tags = sorted(set(existing) | set(replacement_tags))
        if len(all_tags) > (0xFFFFFFFFFFFFFFFF if layout["bigtiff"] else 0xFFFF):
            raise RuntimeError("too many TIFF tags to write")

        ifd_offset = align_up(original_size, 8)
        ifd_length = layout["count_size"] + len(all_tags) * entry_size + pointer_size
        data_cursor = align_up(ifd_offset + ifd_length, 8)
        new_records: dict[int, bytes] = {}
        data_blocks: list[tuple[int, bytes]] = []

        for tag, (type_id, value_count, raw_payload) in replacement_tags.items():
            payload = convert_payload_endian(
                raw_payload,
                type_id,
                value_count,
                source_endian,
                endian,
            )
            expected_size = TIFF_TYPE_SIZES.get(type_id, 0) * value_count
            if expected_size != len(payload):
                raise RuntimeError(f"GeoTIFF tag {tag} has an invalid payload size")

            if len(payload) <= pointer_size:
                value_field = payload.ljust(pointer_size, b"\x00")
            else:
                data_cursor = align_up(data_cursor, min(TIFF_TYPE_SIZES[type_id], 8))
                value_field = struct.pack(endian + pointer_format, data_cursor)
                data_blocks.append((data_cursor, payload))
                data_cursor += len(payload)

            if layout["bigtiff"]:
                record = struct.pack(endian + "HHQ", tag, type_id, value_count) + value_field
            else:
                if value_count > 0xFFFFFFFF:
                    raise RuntimeError(f"GeoTIFF tag {tag} is too large for classic TIFF")
                record = struct.pack(endian + "HHI", tag, type_id, value_count) + value_field
            new_records[tag] = record

        if not layout["bigtiff"] and data_cursor > 0xFFFFFFFF:
            raise RuntimeError(
                "this classic TIFF is too close to the 4 GB limit to append GeoTIFF tags"
            )

        directory = bytearray()
        directory += struct.pack(endian + layout["count_format"], len(all_tags))
        for tag in all_tags:
            directory += existing[tag]["raw"] if tag in existing else new_records[tag]
        directory += layout["next_pointer_raw"]

        header_switched = False
        try:
            stream.seek(original_size)
            stream.write(b"\x00" * (ifd_offset - original_size))
            stream.write(directory)
            for offset, payload in data_blocks:
                current = stream.tell()
                if current > offset:
                    raise RuntimeError("internal TIFF tag layout overlap")
                stream.write(b"\x00" * (offset - current))
                stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())

            stream.seek(layout["pointer_position"])
            current_pointer = struct.unpack(
                endian + pointer_format,
                stream.read(pointer_size),
            )[0]
            if current_pointer != original_ifd:
                raise RuntimeError("TIFF changed while it was being updated")

            stream.seek(layout["pointer_position"])
            stream.write(struct.pack(endian + pointer_format, ifd_offset))
            header_switched = True
            stream.flush()
            os.fsync(stream.fileno())
        except Exception:
            if header_switched:
                stream.seek(layout["pointer_position"])
                stream.write(struct.pack(endian + pointer_format, original_ifd))
                stream.flush()
                os.fsync(stream.fileno())
            stream.truncate(original_size)
            stream.flush()
            os.fsync(stream.fileno())
            raise

    return {
        "original_size": original_size,
        "original_ifd": original_ifd,
        "new_ifd": ifd_offset,
        "pointer_position": layout["pointer_position"],
        "pointer_format": pointer_format,
        "endian": endian,
    }


def rollback_appended_directory(tif: Path, rollback) -> None:
    """Restore the original IFD pointer and remove only this script's append."""
    with tif.open("r+b") as stream:
        stream.seek(rollback["pointer_position"])
        current = struct.unpack(
            rollback["endian"] + rollback["pointer_format"],
            stream.read(struct.calcsize(rollback["pointer_format"])),
        )[0]
        if current != rollback["new_ifd"]:
            raise RuntimeError("cannot roll back because the TIFF changed after update")
        stream.seek(rollback["pointer_position"])
        stream.write(
            struct.pack(
                rollback["endian"] + rollback["pointer_format"],
                rollback["original_ifd"],
            )
        )
        stream.flush()
        os.fsync(stream.fileno())
        stream.truncate(rollback["original_size"])
        stream.flush()
        os.fsync(stream.fileno())


def inject_and_verify(
    tif: Path,
    world_file: Path,
    projection_file: Path,
    gdal,
    osr,
    reference: Path | None = None,
) -> str:
    """Write GeoTIFF tags safely in place, then verify internal tags only."""
    expected_stat = tif.stat()
    geotransform = parse_world_file(world_file)
    spatial_ref = parse_projection(projection_file, osr)
    if reference is not None:
        alignment = verify_canvas_alignment(tif, reference, geotransform, spatial_ref, gdal, osr)
        print(f"         Alignment: {alignment}")

    return embed_transform(tif, geotransform, spatial_ref, gdal, osr, expected_stat)


def embed_transform(tif, geotransform, spatial_ref, gdal, osr, expected_stat, *, commit_world=None):
    """Commit only the validated transform and check it independently of sidecars."""

    if internal_georeference_matches(tif, geotransform, spatial_ref, gdal, osr):
        if commit_world:
            commit_world()
            return "updated"
        return "already"

    donor_tags = make_geotiff_tags(geotransform, spatial_ref, gdal)
    rollback = append_geotiff_directory(tif, donor_tags, expected_stat)

    try:
        if not internal_georeference_matches(tif, geotransform, spatial_ref, gdal, osr):
            raise RuntimeError("the internal GeoTIFF tags did not verify after update")
        if commit_world:
            commit_world()
    except Exception as verification_error:
        try:
            rollback_appended_directory(tif, rollback)
        except Exception as rollback_error:
            raise RuntimeError(
                f"verification failed ({verification_error}); automatic rollback also "
                f"failed ({rollback_error})"
            ) from verification_error
        raise RuntimeError(
            f"verification failed and the TIFF was restored: {verification_error}"
        ) from verification_error
    return "updated"


def main(arguments: Sequence[str]) -> int:
    print("GeoTIFF Georeference Injector")
    print("Updates TIFF metadata in place; raster pixels are not rewritten.\n")

    if not arguments:
        print("ERROR: Drop TIFF files, folders, and/or matching sidecars onto")
        print("       'Inject GeoReference.cmd'.")
        return 2

    try:
        gdal, osr = load_gdal()
    except RuntimeError as exc:
        print(f"ERROR: {exc}")
        return 2

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, help="original GeoTIFF for one edited TIFF")
    parser.add_argument("inputs", nargs="+", help="TIFFs, sidecars, or folders")
    options = parser.parse_args(arguments)
    files, ignored = collect_inputs(options.inputs)
    files = add_same_folder_sidecars(files)

    for path in ignored:
        print(f"[IGNORED] Not found, inaccessible, or unsupported: {path}")

    tiffs = [path for path in files if path.suffix.casefold() in TIFF_EXTENSIONS]
    reference = options.reference
    if reference is not None:
        if not reference.is_file():
            print(f"ERROR: Original TIFF was not found: {reference}")
            return 2
        tiffs = [tif for tif in tiffs if not tif.samefile(reference)]
        if len(tiffs) != 1:
            print("ERROR: --reference requires exactly one edited TIFF.")
            return 2
    world_files: dict[str, list[Path]] = defaultdict(list)
    projections: dict[str, list[Path]] = defaultdict(list)

    for path in files:
        extension = path.suffix.casefold()
        key = sidecar_key(path)
        if extension in WORLD_EXTENSIONS:
            world_files[key].append(path)
        elif is_projection_file(path):
            projections[key].append(path)

    if not tiffs:
        print("ERROR: No .tif or .tiff files were found in the dropped items.")
        return 2

    successes = 0
    already_correct = 0
    failures = 0
    print(f"Found {len(tiffs)} TIFF file(s).\n")

    # A folder drop may contain both members of a pair. Preserve the original.
    references = {}
    reference_errors = {}
    for tif in tiffs:
        try:
            references[tif] = [reference] if reference else find_originals(tif)
        except OSError as exc:
            reference_errors[tif] = exc
    originals = {normalized_path(p) for candidates in references.values() for p in candidates}
    for tif in sorted(tiffs, key=lambda item: str(item).casefold()):
        if normalized_path(tif) in originals:
            print(f"[REFERENCE] {tif}")
            continue
        key = tif.stem.casefold()
        try:
            if tif in reference_errors:
                raise reference_errors[tif]
            candidates = references[tif]
            if len(candidates) > 1:
                raise ValueError("multiple original TIFFs found; select one with --reference")
            original = candidates[0] if candidates else None
            world_file = choose_sidecar(
                tif,
                world_files[key],
                "world file (.tfw/.tifw/.tfwx/.wld)",
            )
            projection_file = choose_sidecar(
                tif,
                projections[key],
                "projection source (.prj or .tif.aux.xml)",
            )
            result = inject_and_verify(
                tif,
                world_file,
                projection_file,
                gdal,
                osr,
                original,
            )
        except Exception as exc:
            failures += 1
            print(f"[FAILED] {tif}")
            print(f"         {exc}")
        else:
            if result == "already":
                already_correct += 1
                print(f"[ALREADY OK] {tif}")
            else:
                successes += 1
                print(f"[UPDATED]    {tif}")
            print(f"         World file: {world_file}")
            print(f"         Projection: {projection_file}")
            if original is None:
                print("         No original TIFF supplied or found; image alignment unchecked.")

    print("\nSummary")
    print(f"  Updated and verified: {successes}")
    print(f"  Already matched:      {already_correct}")
    print(f"  Failed or unmatched:  {failures}")
    if ignored:
        print(f"  Ignored inputs:        {len(ignored)}")

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
