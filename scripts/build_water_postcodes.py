"""Build plans/AU/Water/postcodes.json (postcode -> the water supply areas serving it) and councils.json (postcode ->
its council areas, for water area requests).

Water utilities supply by council area (a few by city or state), not by postcode, so this joins the ABS's Mesh Block
allocation files (ASGS Edition 3: Mesh Block -> postal area 2021, Mesh Block -> LGA 2025, Mesh Blocks 2021 with
their category and Greater Capital City area) with plans/AU/Water/utilities.json (each area's councils, GCCSAs,
states or postcodes). A postcode gets every area holding at least SHARE_MIN of its residential Mesh Blocks (all its
Mesh Blocks when none is residential), so a postcode across a boundary offers both; one mostly in a council not
listed offers only the areas above that share, or none. The value is the area's plan count,
as the electricity and gas tables.

The ABS files are CC BY 4.0 (© Commonwealth of Australia, ABS): keep the attribution in the file's `source` and the
README. Built by hand by the Water Postcodes (ABS) workflow, or locally:

    python scripts/build_water_postcodes.py --from DIR   # DIR holds POA_2021_AUST.xlsx, LGA_2025_AUST.xlsx, MB_2021_AUST.xlsx
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
WATER = REPO / "plans" / "AU" / "Water"
UTILITIES = WATER / "utilities.json"
OUT = WATER / "postcodes.json"
COUNCILS = WATER / "councils.json"  # postcode -> council areas and their shares (water requests name the council)

ABS = ("https://www.abs.gov.au/statistics/standards/australian-statistical-geography-standard-asgs/"
       "edition-3-july-2021-june-2026/access-and-downloads/allocation-files/")
FILES = {"poa": "POA_2021_AUST.xlsx", "lga": "LGA_2025_AUST.xlsx", "mb": "MB_2021_AUST.xlsx"}
SHARE_MIN = 0.10
SOURCE = ("ABS Australian Statistical Geography Standard (ASGS) Edition 3 allocation files (Mesh Blocks 2021, Postal "
          "Areas 2021, Local Government Areas 2025), © Commonwealth of Australia, CC BY 4.0; joined with the water "
          "utilities' supply areas in plans/AU/Water/utilities.json")


def read_rows(path: Path, columns: list[str]) -> list[tuple]:
    """The named columns of an ABS allocation workbook's first sheet (read-only: the files are large)."""
    import openpyxl  # in the workflow only

    sheet = openpyxl.load_workbook(path, read_only=True).worksheets[0]
    rows = sheet.iter_rows(values_only=True)
    header = list(next(rows))
    missing = [c for c in columns if c not in header]
    if missing:
        raise SystemExit(f"{path.name}: columns {missing} not found (the layout changed?)")
    index = [header.index(c) for c in columns]
    return [tuple(row[i] for i in index) for row in rows if row and row[0]]


def mesh_blocks(folder: Path) -> dict[str, dict[str, str]]:
    """Mesh Block -> postcode, LGA name, state code, GCCSA and category."""
    blocks: dict[str, dict[str, str]] = {}
    for mb, poa in read_rows(folder / FILES["poa"], ["MB_CODE_2021", "POA_CODE_2021"]):
        blocks[str(mb)] = {"poa": str(poa)}
    for mb, lga, state in read_rows(folder / FILES["lga"], ["MB_CODE_2021", "LGA_NAME_2025", "STATE_CODE_2021"]):
        blocks.setdefault(str(mb), {}).update(lga=str(lga), state=str(state))
    for mb, category, gccsa in read_rows(folder / FILES["mb"], ["MB_CODE_2021", "MB_CATEGORY_2021", "GCCSA_CODE_2021"]):
        blocks.setdefault(str(mb), {}).update(category=str(category), gccsa=str(gccsa))
    return blocks


def in_area(block: dict[str, str], area: dict[str, Any]) -> bool:
    poa = block.get("poa", "")
    if poa in area.get("exclude_postcodes", ()) or block.get("lga") in area.get("exclude_lgas", ()):
        return False
    return (poa in area.get("postcodes", ()) or block.get("lga") in area.get("lgas", ())
            or block.get("gccsa") in area.get("gccsa", ()) or block.get("state") in area.get("states", ()))


def unknown_names(blocks: dict[str, dict[str, str]], utilities: list[dict]) -> list[str]:
    """Council names in utilities.json that the LGA file doesn't have (a typo or a renamed council)."""
    lgas = {b.get("lga") for b in blocks.values()}
    return sorted({name for u in utilities for a in u["areas"]
                   for name in (*a.get("lgas", ()), *a.get("exclude_lgas", ())) if name not in lgas})


def postcode_table(blocks: dict[str, dict[str, str]], utilities: list[dict]) -> dict[str, dict[str, int]]:
    areas = [a for u in utilities for a in u["areas"]]
    plans = defaultdict(int)
    for u in utilities:
        for p in u["plans"]:
            plans[p["area"]] += 1
    weight: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))  # postcode -> area or "" -> blocks
    residential: dict[str, bool] = defaultdict(bool)
    for block in blocks.values():
        if "poa" in block and block.get("category") == "Residential":
            residential[block["poa"]] = True
    for block in blocks.values():
        poa = block.get("poa")
        if not poa or (residential[poa] and block.get("category") != "Residential"):
            continue
        weight[poa][""] += 1
        for area in areas:
            if in_area(block, area):
                weight[poa][area["area"]] += 1
    table = {}
    for poa in sorted(weight):
        total = weight[poa].pop("")
        # A sliver of an area (Queanbeyan's 2620 is 2% ACT) isn't offered: the rest is a council not listed
        found = {a: n for a, n in weight[poa].items() if n / total >= SHARE_MIN}
        if found:
            table[poa] = {a: plans[a] for a in sorted(found, key=lambda a: -found[a])}
    return table


def council_table(blocks: dict[str, dict[str, str]]) -> dict[str, dict[str, float]]:
    """Postcode -> each council area's share of its residential Mesh Blocks (all its blocks when none is
    residential), largest first, shares under 2% left out."""
    weight: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    residential: dict[str, bool] = defaultdict(bool)
    for block in blocks.values():
        if "poa" in block and block.get("category") == "Residential":
            residential[block["poa"]] = True
    for block in blocks.values():
        poa, lga = block.get("poa"), block.get("lga")
        if not poa or not lga or (residential[poa] and block.get("category") != "Residential"):
            continue
        weight[poa][lga] += 1
    table = {}
    for poa in sorted(weight):
        total = sum(weight[poa].values())
        shares = {lga: round(n / total, 2) for lga, n in weight[poa].items() if n / total >= 0.02}
        table[poa] = dict(sorted(shares.items(), key=lambda kv: -kv[1]))
    return table


def download(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in FILES.values():
        url = ABS + name
        if not url.startswith("https://www.abs.gov.au/"):
            raise SystemExit("unexpected URL")
        with urllib.request.urlopen(url, timeout=300) as response:  # noqa: S310 (fixed https ABS address)
            (folder / name).write_bytes(response.read())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--from", dest="folder", type=Path, help="folder with the three ABS workbooks")
    parser.add_argument("--download", type=Path, help="download the ABS workbooks into this folder first")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--councils", type=Path, default=COUNCILS)
    args = parser.parse_args(argv)
    folder = args.folder
    if args.download:
        download(args.download)
        folder = args.download
    if not folder:
        parser.error("--from or --download is needed")
    utilities = json.loads(UTILITIES.read_text())["utilities"]
    blocks = mesh_blocks(folder)
    unknown = unknown_names(blocks, utilities)
    if unknown:
        print(f"utilities.json names councils the ABS file doesn't have: {unknown}", file=sys.stderr)
        return 1
    table = postcode_table(blocks, utilities)
    missing = sorted({a["area"] for u in utilities for a in u["areas"]} - {a for v in table.values() for a in v})
    if missing:
        print(f"areas with no postcode: {missing}", file=sys.stderr)
        return 1
    out = {"format": "uta_postcodes", "version": 1, "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
           "fuel": "water", "source": SOURCE, "postcodes": table}
    args.out.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    councils = {"format": "uta_councils", "version": 1, "updated_at": out["updated_at"], "source": SOURCE,
                "postcodes": council_table(blocks)}
    args.councils.write_text(json.dumps(councils, separators=(",", ":"), ensure_ascii=False) + "\n")
    print(f"{len(table)} postcodes, {sum(len(v) > 1 for v in table.values())} with two or more areas")
    return 0


if __name__ == "__main__":
    sys.exit(main())
