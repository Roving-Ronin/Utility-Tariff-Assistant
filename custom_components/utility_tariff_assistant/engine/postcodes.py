"""Which postcode a point is in, from a small offline table (a suggestion the user confirms).

The table (`data/postcodes.json`, from ABS Postal Areas by scripts/build_postcode_points.py) gives each postcode a
representative point inside its area, its bounding box and (version 2) its outline, simplified to ~200 m. A point
inside an outline takes that postcode (inside two, after simplifying, the nearer representative point). Inside no
outline (on a simplified edge, offshore, a Home zone that was never set), it takes the nearest representative point,
with `inside` False so the caller can treat it as a guess. A postcode whose outline collapsed (a tiny island), or a
version 1 table, uses its box instead.

Postal Areas are the ABS's approximation of postcodes, so near an edge the answer can be the neighbour: setup
always shows it for the user to confirm or change. Pure: no Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any

FORMAT = "uta_postcode_points"
OLD_FORMATS = ("eta_postcode_points",)  # before the rename to Utility Tariff Assistant (2026-12-15)

# The first digit's state (with the ACT's ranges inside NSW's), for a sanity check against Home Assistant's
# time zone. Cross-border postcodes (4380 QLD/NSW...) and Jervis Bay (2540) can disagree: the user confirms anyway.
_ACT = ((200, 299), (2600, 2618), (2900, 2920))


@dataclass(frozen=True)
class Match:
    postcode: str
    inside: bool  # inside the postcode's bounding box (else the nearest anywhere: a guess)
    km: float  # from the postcode's representative point


def state_of(postcode: str) -> str | None:
    """'NSW' for 2580, 'ACT' for 2601; None when the postcode isn't 4 digits or is unknown."""
    if len(postcode) != 4 or not postcode.isdigit():
        return None
    number = int(postcode)
    if any(lo <= number <= hi for lo, hi in _ACT):
        return "ACT"
    first = postcode[0]
    if first == "0":
        return "NT" if number >= 800 else None
    return {"1": "NSW", "2": "NSW", "3": "VIC", "8": "VIC", "4": "QLD", "9": "QLD", "5": "SA", "6": "WA",
            "7": "TAS"}.get(first)


def _km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


GRID = 1000  # outline coordinates are thousandths of a degree


def _decode(ring: list[int]) -> list[tuple[int, int]]:
    x, y = ring[0], ring[1]
    points = [(x, y)]
    for i in range(2, len(ring) - 1, 2):
        x += ring[i]
        y += ring[i + 1]
        points.append((x, y))
    return points


def _in_rings(rings: list[list[int]], x: float, y: float) -> bool:
    """Even-odd rule over all of a polygon's rings, so holes are outside."""
    inside = False
    for ring in rings:
        points = _decode(ring)
        j = len(points) - 1
        for i, (xi, yi) in enumerate(points):
            xj, yj = points[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                inside = not inside
            j = i
    return inside


def contains(row: list[Any], lat: float, lon: float) -> bool:
    """Is the point inside this postcode's area (its outline, else its box)?"""
    _, _, south, west, north, east = row[:6]
    if not (south <= lat <= north and west <= lon <= east):
        return False
    outline = row[6] if len(row) > 6 else None
    if not outline:
        return True
    x, y = lon * GRID, lat * GRID
    return any(_in_rings(polygon, x, y) for polygon in outline)


def find(table: dict[str, Any], lat: float, lon: float) -> Match | None:
    """The postcode for a point. `table` is the loaded data/postcodes.json."""
    if table.get("format") not in (FORMAT, *OLD_FORMATS):
        raise ValueError("not a postcode points table")
    rows = table.get("postcodes") or {}
    best: tuple[float, str] | None = None
    nearest: tuple[float, str] | None = None
    for code, row in rows.items():
        km = _km(lat, lon, row[0], row[1])
        if nearest is None or km < nearest[0]:
            nearest = (km, code)
        if (best is None or km < best[0]) and contains(row, lat, lon):
            best = (km, code)
    if best is not None:
        return Match(best[1], True, round(best[0], 1))
    if nearest is not None:
        return Match(nearest[1], False, round(nearest[0], 1))
    return None
