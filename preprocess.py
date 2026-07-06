"""
Preprocess ESA WorldCover GeoTIFF tiles into H3 hexagons, clipped to Grand
Bahama Island.

Strategy: rather than downsampling the entire 3 deg x 3 deg source tiles (most
of which is Cuba/Florida/open ocean we don't care about), window-read just the
Grand Bahama bounding box at near-native resolution. Restricting the area lets
us afford much finer sampling and a finer H3 resolution without the runtime
exploding.

Outputs public/worldcover_h3.geojson.
"""

import gzip
import json
import sys
from collections import defaultdict, Counter
from pathlib import Path

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.windows import Window, from_bounds, bounds as window_bounds
from rasterio.transform import from_bounds as transform_from_bounds
import h3

TILE_PATHS = [
    r"terrascope_download_20260629_222635\WORLDCOVER\ESA_WORLDCOVER_10M_2021_V200\MAP\ESA_WorldCover_10m_2021_v200_N24W081_Map\ESA_WorldCover_10m_2021_v200_N24W081_Map.tif",
    r"terrascope_download_20260629_222635\WORLDCOVER\ESA_WORLDCOVER_10M_2021_V200\MAP\ESA_WorldCover_10m_2021_v200_N24W078_Map\ESA_WorldCover_10m_2021_v200_N24W078_Map.tif",
]

# Grand Bahama Island + surrounding cays, with margin (WGS84 degrees)
BBOX = dict(west=-79.15, south=26.35, east=-77.65, north=27.00)

H3_RESOLUTION = 11
# Downsample factor within the windowed (clipped) region.
# ESA native is 10m; SCALE=2 -> 20m grid, giving ~4 samples per H3 res-11
# cell (~25m edge), which is enough to determine dominant class reliably.
SCALE = 2
NODATA_VALUES = {0, 255}
WATER_CLASS = 80
OUTPUT_PATH = Path("public/worldcover_h3.geojson.gz")

ESA_CLASS_NAMES = {
    10:  "Tree cover",
    20:  "Shrubland",
    30:  "Grassland",
    40:  "Cropland",
    50:  "Built-up",
    60:  "Bare/sparse vegetation",
    70:  "Snow/ice",
    80:  "Permanent water",
    90:  "Herbaceous wetland",
    95:  "Mangroves",
    100: "Moss/lichen",
}


def process_tile(path: str, cell_counts: dict) -> None:
    """Window-read the bbox from a WorldCover tile and accumulate H3 cell stats."""
    with rasterio.open(path) as src:
        full_window = Window(0, 0, src.width, src.height)
        bbox_window = from_bounds(
            BBOX["west"], BBOX["south"], BBOX["east"], BBOX["north"], src.transform
        )
        window = bbox_window.intersection(full_window)
        window = window.round_offsets().round_lengths()

        if window.width <= 0 or window.height <= 0:
            print("  Bbox does not overlap this tile, skipping.", flush=True)
            return

        ds_h = max(1, int(window.height) // SCALE)
        ds_w = max(1, int(window.width) // SCALE)

        print(
            f"  Window: {int(window.width)}x{int(window.height)} px  "
            f"->  downsampled: {ds_w}x{ds_h}",
            flush=True,
        )

        data = src.read(
            1,
            window=window,
            out_shape=(ds_h, ds_w),
            resampling=Resampling.nearest,
        )

        win_bounds = window_bounds(window, src.transform)
        transform = transform_from_bounds(*win_bounds, ds_w, ds_h)

    print(f"  Computing coordinates for {ds_w * ds_h:,} pixels...", flush=True)

    rows, cols = np.where(~np.isin(data, list(NODATA_VALUES)))
    if rows.size == 0:
        print("  No valid pixels found.", flush=True)
        return

    classes = data[rows, cols]

    xs, ys = rasterio.transform.xy(transform, rows, cols)
    lats = np.asarray(ys, dtype=np.float64)
    lons = np.asarray(xs, dtype=np.float64)

    n = lats.size
    print(f"  Assigning {n:,} pixels to H3 cells (resolution {H3_RESOLUTION})...", flush=True)

    REPORT_INTERVAL = max(1, n // 10)
    for i, (lat, lon, cls) in enumerate(zip(lats.tolist(), lons.tolist(), classes.tolist())):
        h3_id = h3.latlng_to_cell(lat, lon, H3_RESOLUTION)
        cell_counts[h3_id][cls] += 1
        if (i + 1) % REPORT_INTERVAL == 0:
            print(f"  {(i + 1) / n * 100:.0f}%...", flush=True)

    print(f"  Running total: {len(cell_counts)} H3 cells", flush=True)


def build_geojson(cell_counts: dict) -> dict:
    features = []
    for h3_id, class_counter in cell_counts.items():
        total = sum(class_counter.values())
        dominant_class = max(class_counter, key=class_counter.get)

        # Skip cells where water is the only class present
        non_water = total - class_counter.get(WATER_CLASS, 0)
        if dominant_class == WATER_CLASS and non_water == 0:
            continue

        cropland_count = class_counter.get(40, 0)
        cropland_pct = round(cropland_count / total * 100, 1)

        # Round to 5 decimal places (~1m precision) to keep file size manageable
        boundary = h3.cell_to_boundary(h3_id)
        coords = [[round(lon, 5), round(lat, 5)] for lat, lon in boundary]
        coords.append(coords[0])

        features.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [coords]},
            "properties": {
                "h3_id": h3_id,
                "dominant_class": dominant_class,
                "dominant_class_name": ESA_CLASS_NAMES.get(dominant_class, str(dominant_class)),
                "cropland_pct": cropland_pct,
            },
        })

    return {"type": "FeatureCollection", "features": features}


def main():
    cell_counts = defaultdict(Counter)

    for path in TILE_PATHS:
        p = Path(path)
        if not p.exists():
            print(f"WARNING: tile not found, skipping: {path}", file=sys.stderr)
            continue
        print(f"\nProcessing: {p.name}", flush=True)
        process_tile(path, cell_counts)

    print(f"\nBuilding GeoJSON from {len(cell_counts)} cells...", flush=True)
    geojson = build_geojson(cell_counts)

    land_cells = len(geojson["features"])
    cropland_cells = sum(1 for f in geojson["features"] if f["properties"]["cropland_pct"] > 0)
    print(f"Land cells: {land_cells:,}  |  Cells with cropland: {cropland_cells:,}", flush=True)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(geojson, separators=(",", ":")).encode()
    with gzip.open(OUTPUT_PATH, "wb", compresslevel=6) as f:
        f.write(raw)

    size_kb = OUTPUT_PATH.stat().st_size / 1024
    print(f"Written to {OUTPUT_PATH}  ({size_kb:.1f} KB)", flush=True)


if __name__ == "__main__":
    main()
