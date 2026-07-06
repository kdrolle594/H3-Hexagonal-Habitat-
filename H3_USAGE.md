# H3 Usage in This Project

This project uses [h3-js](https://github.com/uber/h3-js) (v4.4.0), Uber's JavaScript port of the H3 geospatial indexing system. H3 divides the Earth's surface into a hierarchy of hexagonal cells, each identified by a unique 64-bit index. Cells can be aggregated upward through 16 resolution levels (0 = continent-scale, 15 = ~1m²).

The app visualizes ESA WorldCover land cover data over the Grand Bahama Island area, stored as H3 cells at resolution 10 (~130m diameter per cell).

---

## Data Pipeline (`preprocess.py`)

Raw data starts as ESA WorldCover GeoTIFF rasters. The Python pipeline:

1. Clips rasters to a bounding box (west=-79.15, south=26.35, east=-77.65, north=27.00)
2. Downsamples pixels to ~30m grid (3× native 10m resolution)
3. Assigns each pixel to its H3 cell at **resolution 10** using the H3 library
4. Aggregates per-cell statistics:
   - **Dominant land cover class** (majority vote across pixels in cell)
   - **Cropland percentage** (fraction of pixels classified as cropland, class 40)
5. Exports a GeoJSON FeatureCollection to `public/worldcover_h3.geojson` (~41 MB, ~120K polygons)

Each GeoJSON feature's geometry is the hexagon polygon boundary of its H3 cell, and its properties carry the `h3_id`, `dominant_class`, `dominant_class_name`, and `cropland_pct`.

---

## Frontend Usage (`src/components/MapView.vue`)

The frontend loads the GeoJSON once on mount and uses two h3-js functions to drive the interactive map.

### `h3.cellToParent(h3_id, targetRes)`

Used in `aggregateFeatures()` to roll up resolution-10 cells to a coarser resolution when the user is zoomed out. For each raw feature, the function finds its ancestor cell at `targetRes`, then merges statistics for all cells sharing the same parent:

- **Dominant class**: majority vote across child cells
- **Cropland percentage**: average across child cells

This means no re-fetching is needed on zoom — the full resolution-10 dataset stays in memory and is re-aggregated in place.

### `h3.cellToBoundary(cell)`

Used in `makeLayer()` to convert a parent cell's H3 index into lat/lon polygon coordinates, which are then passed to Leaflet as GeoJSON geometry. This is how aggregated cells get their hexagon shape on the map.

---

## Zoom-to-Resolution Mapping

The current Leaflet zoom level determines which H3 resolution is rendered:

| Zoom | H3 Resolution | Approx. cell diameter |
|------|---------------|----------------------|
| ≤ 9  | 5             | ~500 km²             |
| 10–11 | 6            | ~150 km²             |
| 12   | 7             | ~20 km²              |
| 13   | 8             | ~3 km²               |
| 14–15 | 9            | ~500 m               |
| ≥ 16  | 10           | ~130 m (data ceiling)|

When the zoom level changes, `rebuildLayers()` is called with the new target resolution. It runs `aggregateFeatures()` to produce the merged cell set, then hands those features to Leaflet.

---

## Rendering

The map uses two Leaflet GeoJSON layers stacked on top of each other:

- **Ghost layer** — rendered at `currentRes + 1` (one level finer), low opacity, non-interactive. Gives a sense of the underlying data density.
- **Primary layer** — rendered at `currentRes`, full opacity, interactive (hover tooltips).

Both layers use Leaflet's canvas renderer for performance given the large polygon count.

### Coloring modes

The app has two display modes toggled by the user:

- **All classes** — each hexagon is colored by its dominant ESA land cover class (11 classes, fixed color palette)
- **Cropland density** — each hexagon is colored on a grey→red gradient by `cropland_pct`

---

## Key Files

| File | Role |
|------|------|
| [preprocess.py](preprocess.py) | Python pipeline: GeoTIFF → H3 cells → GeoJSON |
| [public/worldcover_h3.geojson](public/worldcover_h3.geojson) | Generated output (41 MB, ~120K H3 res-10 cells) |
| [src/components/MapView.vue](src/components/MapView.vue) | All h3-js calls; aggregation logic; Leaflet integration |
| [src/components/MapLegend.vue](src/components/MapLegend.vue) | Legend display for both coloring modes |
| [package.json](package.json) | Declares `h3-js ^4.4.0` dependency |
