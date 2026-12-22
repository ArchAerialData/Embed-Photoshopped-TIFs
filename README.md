# GeoTIFF Injector

Restore map coordinates to an edited TIFF using the world and projection files from the original export. Preflight checks the files and can measure a Photoshop canvas shift against the original GeoTIFF.

## Start on Windows x64

1. Clone this repository or choose **Code → Download ZIP** on GitHub and extract the entire folder.
2. Double-click **Launch GeoTIFF.cmd**. You can also drop a TIFF onto it to populate the first field.
3. Leave the console open while setup checks the runtime. If needed, it downloads Python, GDAL, NumPy and PySide6 into your Windows user profile. First-time setup can take several minutes and needs access to GitHub and conda-forge.

The launcher works without a preinstalled Python or ArcGIS Pro. Keep the project folder together when moving it. Shortcuts and optional shell aliases should point to `Launch GeoTIFF.cmd` at the project root.

## Restore coordinates

1. Put the edited TIFF beside matching sidecars, for example `Site.tif`, `Site.tfw` and `Site.prj`. Close applications writing to the TIFF.
2. Drop the edited file into **Photoshopped TIFF**, browse or paste a path.
3. Optionally add the original GeoTIFF. A blank input checks for a paired original using the [naming rules](docs/cli.txt). If there is no match, the console warns that image alignment is unchecked.
4. Select **Preflight**. For automatic repair, add the unedited GeoTIFF and repeat Preflight. Press **F1** or **How to Use** for the short guide.
5. Select **Run** to update the edited TIFF in place. When the console shows **Repair ready**, Run also corrects the edited world file. Keep the original export and its sidecars in their own folder. Run rechecks the inputs, verifies embedded tags independently of the sidecars and rolls back the TIFF if verification or the world-file replacement fails.

**Approximate placement** gives you a starting point for manual alignment. If Preflight finds suspicious padding or uncertain alignment, select **Run → Continue anyway** to embed the current sidecar coordinates. This can overwrite existing TIFF coordinates. The sidecars stay intact. Check and adjust placement in ArcGIS before delivery. You can also add the original later and repeat Preflight for verified whole-pixel shift repair.

Sidecars alone cannot establish how far Photoshop moved the imagery. The GUI blocks invalid coordinates, incompatible coordinate systems and clear mismatches. For uncertain placements with a reference grid, a corresponding corner displaced by at least half the reference width or height also blocks the override. A verified repair can still correct a shift. Each new preflight requires its own confirmation for approximate placement.

**Batch mode** runs directly when files or folders are dropped on `Inject GeoReference.cmd`. Use the GUI for the full read-only preflight and separate Run action. [Batch usage and sidecar formats](docs/cli.txt)

## Runtime

The [launcher](scripts/launch.ps1) checks the project virtual environment, Python on PATH and ArcGIS Pro. Batch mode can use a working GDAL and NumPy installation without Qt. If the checks fail, the launcher uses a private environment under `%LOCALAPPDATA%\ArchAerial\GeoTIFF` and a checksum-verified [micromamba release](https://github.com/mamba-org/micromamba-releases/releases/tag/2.10.0-0) to install the [dependencies](scripts/environment.yml). A working runtime is reused on later launches.

To check or install dependencies without opening the GUI, run this in PowerShell from the project folder. The final line identifies the working Python executable.

```powershell
& '.\Launch GeoTIFF.cmd' -CheckOnly
```

If setup stops, check the console message, network access and free disk space, then rerun the command. Keep `scripts`, `gui` and `geotiff` together with the launchers when updating the app.

## Project layout

- `gui/` contains Qt inputs, preview, console, worker, theme and local artwork.
- `geotiff/` contains the read-only checks, alignment, TIFF metadata writer and rollback. The root Python entry point preserves previous command lines.
- `scripts/` contains startup and environment configuration.
- `tests/` covers alignment, write safeguards and the GUI. Run `python -B -m unittest discover` in a working environment.
- `docs/` contains [batch usage](docs/cli.txt) and [frontend sources](docs/frontend.md).
