"""Build the integration's postcode table from ABS Postal Areas (by hand: Postal Areas change every 5 years).

Reads the ABS ASGS Postal Areas (POA) shapefile zip (GDA2020, degrees) and writes
custom_components/utility_tariff_assistant/data/postcodes.json: per 4-digit postcode a representative point
(guaranteed inside the area, unlike a centroid), the area's bounding box (3 decimals, ~100 m) and its outline,
simplified to ~200 m and delta-encoded in thousandths of a degree:

    {"format": "uta_postcode_points", "version": 2, "source": ..., "licence": ...,
     "postcodes": {"2580": [lat, lon, south, west, north, east, [[[lon0, lat0, dlon, dlat, ...], hole...], ...]]}}

Non-spatial codes (9494 No usual address, 9797 Migratory, ZZZZ) and empty geometries are skipped.

Data: Australian Bureau of Statistics, Australian Statistical Geography Standard (ASGS), Postal Areas, CC BY 4.0.
Needs `pyshp` and `shapely` (the workflow installs them; the integration itself needs neither).
"""

from __future__ import annotations

import argparse
import io
import json
from pathlib import Path
import sys
import urllib.request
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = REPO_ROOT / "custom_components" / "utility_tariff_assistant" / "data" / "postcodes.json"
DEFAULT_URL = (
    "https://www.abs.gov.au/statistics/standards/australian-statistical-geography-standard-asgs-edition-3/"
    "jul2021-jun2026/access-and-downloads/digital-boundary-files/POA_2021_AUST_GDA2020_SHP.zip"
)
NOT_PLACES = {"9494", "9797"}  # No usual address, Migratory - Offshore - Shipping
LICENCE = ("Based on Australian Bureau of Statistics data: ASGS Postal Areas, licensed under CC BY 4.0 "
           "(https://creativecommons.org/licenses/by/4.0/)")


SIMPLIFY_DEGREES = 0.002  # ~200 m: outlines good to a street or two, the file about 1 MB
GRID = 1000  # outline coordinates are whole thousandths of a degree (~100 m)


def _ring(coords) -> list[int]:
    """A ring as delta-encoded thousandths of a degree: [lon0, lat0, dlon1, dlat1, ...]; [] if it collapses."""
    points: list[tuple[int, int]] = []
    for lon, lat in coords:
        p = (round(lon * GRID), round(lat * GRID))
        if not points or p != points[-1]:
            points.append(p)
    if len(points) > 1 and points[0] == points[-1]:
        points.pop()
    if len(set(points)) < 3:
        return []
    out = [points[0][0], points[0][1]]
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        out += [x1 - x0, y1 - y0]
    return out


def _outline(geometry) -> list[list[list[int]]]:
    """Polygons, each a list of rings (outer first, then holes), simplified."""
    simple = geometry.simplify(SIMPLIFY_DEGREES, preserve_topology=True)
    polygons = []
    for polygon in getattr(simple, "geoms", [simple]):
        if polygon.geom_type != "Polygon" or polygon.is_empty:
            continue
        outer = _ring(polygon.exterior.coords)
        if not outer:
            continue
        polygons.append([outer] + [r for r in (_ring(i.coords) for i in polygon.interiors) if r])
    return polygons


def points(shapes_and_codes) -> dict[str, list]:
    """(geometry, code) pairs -> {code: [lat, lon, south, west, north, east, outline]} (pure apart from shapely).

    `outline` is the simplified area (see `_outline`); [] when it collapses (a tiny island), and then the box
    stands in for it.
    """
    out: dict[str, list] = {}
    for geometry, code in shapes_and_codes:
        code = str(code).strip()
        if len(code) != 4 or not code.isdigit() or code in NOT_PLACES or geometry is None or geometry.is_empty:
            continue
        point = geometry.representative_point()
        west, south, east, north = geometry.bounds
        out[code] = [round(point.y, 3), round(point.x, 3), round(south, 3), round(west, 3), round(north, 3),
                     round(east, 3), _outline(geometry)]
    return dict(sorted(out.items()))


def read_zip(data: bytes):
    """Yield (shapely geometry, POA code) from an ABS POA shapefile zip."""
    import shapefile  # pyshp
    from shapely.geometry import shape

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        stem = next(n[:-4] for n in archive.namelist() if n.lower().endswith(".shp"))
        reader = shapefile.Reader(shp=io.BytesIO(archive.read(f"{stem}.shp")),
                                  dbf=io.BytesIO(archive.read(f"{stem}.dbf")),
                                  shx=io.BytesIO(archive.read(f"{stem}.shx")))
        fields = [f[0] for f in reader.fields[1:]]
        key = next(f for f in fields if f.upper().startswith("POA_CODE"))
        for record in reader.iterShapeRecords():
            # Non-spatial rows (9494 No usual address, 9797 Migratory) have a NULL shape: no GeoJSON
            if record.shape.shapeType == shapefile.NULL or not record.shape.points:
                yield None, record.record[key]
                continue
            yield shape(record.shape.__geo_interface__), record.record[key]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--zip", type=Path, help="a downloaded POA shapefile zip")
    source.add_argument("--url", default=DEFAULT_URL, help="where to download it (https)")
    parser.add_argument("--edition", default="ASGS Edition 3 (2021)", help="for the source note")
    args = parser.parse_args()
    if args.zip:
        data = args.zip.read_bytes()
    else:
        if not args.url.startswith("https://"):
            raise SystemExit("refusing non-https URL")
        request = urllib.request.Request(args.url, headers={"User-Agent": "utility-tariff-assistant"})  # noqa: S310
        with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310 - https only
            data = response.read()
    table = points(read_zip(data))
    if len(table) < 2000 or sum(bool(row[6]) for row in table.values()) < 0.95 * len(table):
        print(f"Only {len(table)} postcodes read (or most outlines empty): not writing", file=sys.stderr)
        return 2
    body = {"format": "uta_postcode_points", "version": 2,
            "source": f"ABS Postal Areas, {args.edition}", "licence": LICENCE, "postcodes": table}
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(body, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(REPO_ROOT)}: {len(table)} postcodes, {OUTPUT.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
