"""Compatibility entry point for legacy drag-and-drop and Python callers."""

from geotiff.inject_georeference import *  # noqa: F403


if __name__ == "__main__":
    import sys

    raise SystemExit(main(sys.argv[1:]))
