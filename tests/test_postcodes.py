"""Postcode lookup (engine/postcodes.py) and the ABS table builder."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

from engine import postcodes

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "custom_components" / "utility_tariff_assistant" / "data" / "postcodes.json"
sys.path.insert(0, str(ROOT / "scripts"))

# Two neighbouring boxes and one far away: [lat, lon, south, west, north, east]
TABLE_SAMPLE = {"format": "uta_postcode_points", "version": 1, "postcodes": {
    "2580": [-34.75, 149.72, -35.2, 149.3, -34.4, 150.1],  # Goulburn: a big box
    "2581": [-34.70, 149.40, -34.9, 149.2, -34.5, 149.6],  # overlaps 2580's box
    "4000": [-27.47, 153.02, -27.5, 152.99, -27.44, 153.05],
}}


def test_point_in_boxes_takes_the_nearest():
    assert postcodes.find(TABLE_SAMPLE, -34.75, 149.71) == postcodes.Match("2580", True, 0.9)
    match = postcodes.find(TABLE_SAMPLE, -34.71, 149.42)  # inside both boxes, nearer 2581's point
    assert match.postcode == "2581" and match.inside


def test_outside_every_box_is_a_guess():
    match = postcodes.find(TABLE_SAMPLE, -27.0, 153.5)  # off the coast
    assert match.postcode == "4000" and not match.inside


def test_not_a_table():
    with pytest.raises(ValueError):
        postcodes.find({"postcodes": {}}, 0, 0)


@pytest.mark.parametrize(("code", "state"), [
    ("2580", "NSW"), ("2601", "ACT"), ("2913", "ACT"), ("0200", "ACT"), ("2620", "NSW"), ("0800", "NT"),
    ("3000", "VIC"), ("4000", "QLD"), ("5000", "SA"), ("6000", "WA"), ("7000", "TAS"), ("12", None), ("ABCD", None),
])
def test_state_of(code, state):
    assert postcodes.state_of(code) == state


def test_builder_takes_a_point_inside_the_area():
    geometry = pytest.importorskip("shapely.geometry")
    import build_postcode_points as build

    # A C-shaped area: its centroid falls outside it, the representative point doesn't
    c_shape = geometry.Polygon([(149, -35), (150, -35), (150, -34.9), (149.1, -34.9), (149.1, -34.1), (150, -34.1),
                                (150, -34), (149, -34)])
    table = build.points([(c_shape, "2580"), (c_shape, "9494"), (None, "2581"), (c_shape, "ZZZZ")])
    assert list(table) == ["2580"]
    lat, lon, south, west, north, east, outline = table["2580"]
    assert outline and postcodes.contains(table["2580"], lat, lon)
    assert c_shape.contains(geometry.Point(lon, lat)) and not c_shape.contains(c_shape.centroid)
    assert (south, west, north, east) == (-35.0, 149.0, -34.0, 150.0)


def _box(west, south, east, north):
    """A rectangle outline in the table's encoding (thousandths of a degree, delta-encoded)."""
    w, s_, e, n = (round(v * 1000) for v in (west, south, east, north))
    return [[[w, s_, e - w, 0, 0, n - s_, w - e, 0]]]


def test_outline_beats_a_nearer_point():
    # Queanbeyan's case: the point is in both boxes and nearer 2609's point, but only inside 2620's outline
    table = {"format": "uta_postcode_points", "version": 2, "postcodes": {
        "2609": [-35.33, 149.20, -35.40, 149.10, -35.30, 149.30, _box(149.10, -35.33, 149.30, -35.30)],
        "2620": [-35.38, 149.29, -35.40, 149.10, -35.30, 149.30, _box(149.10, -35.40, 149.30, -35.33)],
    }}
    assert postcodes.find(table, -35.34, 149.21) == postcodes.Match("2620", True, 8.5)


def test_holes_and_collapsed_outlines():
    ring = _box(149.0, -35.0, 150.0, -34.0)[0][0]
    hole = _box(149.4, -34.6, 149.6, -34.4)[0][0]
    table = {"format": "uta_postcode_points", "version": 2, "postcodes": {
        "2580": [-34.9, 149.1, -35.0, 149.0, -34.0, 150.0, [[ring, hole]]],
        "2581": [-34.5, 149.5, -34.6, 149.4, -34.4, 149.6, []],  # collapsed: its box stands in
    }}
    assert postcodes.find(table, -34.5, 149.5).postcode == "2581"
    assert postcodes.find(table, -34.2, 149.9).postcode == "2580"


@pytest.mark.skipif(not TABLE.exists(), reason="the postcode table hasn't been built yet")
def test_shipped_table():
    table = json.loads(TABLE.read_text(encoding="utf-8"))
    assert table["format"] == postcodes.FORMAT and "CC BY 4.0" in table["licence"]
    assert len(table["postcodes"]) > 2000
    assert postcodes.find(table, -34.754, 149.718).postcode == "2580"  # Goulburn post office
    assert postcodes.find(table, -33.8688, 151.2093).postcode == "2000"  # Sydney
    assert postcodes.find(table, -35.2809, 149.1300).postcode in {"2600", "2601"}  # Canberra
    if table["version"] >= 2:
        assert postcodes.find(table, -35.353, 149.232).postcode == "2620"  # Queanbeyan, not Fyshwick ACT


# pyshp writing to memory leaves the .dbf header's file size short (its reader then warns); files written to disk
# leave a .dbf open instead. Real ABS files are fine: only this hand-made one warns.
@pytest.mark.filterwarnings("ignore:Declared file size in .dbf header")
def test_builder_reads_an_abs_style_zip_with_null_shapes():
    shapefile = pytest.importorskip("shapefile")
    pytest.importorskip("shapely")
    import io
    import zipfile

    import build_postcode_points as build

    shp, shx, dbf = io.BytesIO(), io.BytesIO(), io.BytesIO()
    with shapefile.Writer(shp=shp, shx=shx, dbf=dbf, shapeType=shapefile.POLYGON) as writer:
        writer.field("POA_CODE21", "C", size=4)
        writer.poly([[(149.0, -35.0), (149.0, -34.0), (150.0, -34.0), (150.0, -35.0), (149.0, -35.0)]])
        writer.record("2580")
        writer.null()  # 9494 No usual address: no geometry
        writer.record("9494")
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w") as z:
        for ext, buf in (("shp", shp), ("shx", shx), ("dbf", dbf)):
            z.writestr(f"POA_2021_AUST_GDA2020.{ext}", buf.getvalue())
    table = build.points(build.read_zip(archive.getvalue()))
    assert list(table) == ["2580"] and table["2580"][2:6] == [-35.0, 149.0, -34.0, 150.0]
    assert postcodes.contains(table["2580"], -34.5, 149.5) and not postcodes.contains(table["2580"], -33.9, 149.5)


def test_tables_from_before_the_rename_still_load():
    """Tables written before the rename to Utility Tariff Assistant say eta_postcode_points: still read."""
    table = dict(TABLE_SAMPLE, format="eta_postcode_points")
    assert postcodes.find(table, -35.0, 149.0) == postcodes.find(TABLE_SAMPLE, -35.0, 149.0)
