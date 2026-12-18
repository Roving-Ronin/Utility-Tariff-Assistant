"""Victoria's daily gas heating values by zone, from AEMO's INT139a (Daily Zonal Heating Value).

Writes plans/AU/Gas/heating_values.json: zone number -> its name and the heating value (MJ/m³) of each gas day.
AEMO publishes the last 90 gas days each morning (about 9:30 AEST, a day in arrears) in NEMWeb's VicGas folder;
each run merges them with the file's own days and keeps the last KEEP_DAYS, so a bill up to Home Assistant's
100 days back still finds its days. Home Assistant uses a zone's value for a day no entered bill covers.

Source: AEMO, INT139a Daily Zonal Heating Value (heating_value is GJ/1000 m³, the same number as MJ/m³). AEMO's
copyright permissions allow any use with attribution to AEMO as the author: the file carries it.

    python scripts/fetch_heating_values.py                 # fetch from NEMWeb
    python scripts/fetch_heating_values.py --from FILE.csv # a saved copy of the report
    python scripts/fetch_heating_values.py --check         # only report what would change
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from _common import dump_json

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "plans" / "AU" / "Gas" / "heating_values.json"
FOLDER = "https://nemweb.com.au/Reports/Current/VicGas/"
# The file AEMO keeps current (checked 2026-12-11: int139a_v4_daily_zonal_heating_1.csv); the version can change,
# so the folder listing is read for it
REPORT = re.compile(r"int139a_v\d+_daily_zonal_heating(?:_value)?_1\.csv", re.IGNORECASE)
COLUMNS = {"gas_date", "hv_zone", "hv_zone_desc", "heating_value"}
KEEP_DAYS = 120
# Believable heating values (MJ/m³): natural gas is about 36-42; anything outside fails the run
LOW, HIGH = 30.0, 45.0
# Zones that serve plant, not households (compressor stations, gas-fired power stations, heater fuel, a refinery,
# a mineral plant, on-site values): kept in the file, marked so Home Assistant doesn't offer them
NOT_HOUSEHOLD = re.compile(r"compressor|\bcs\b|gpg|fuel gas|on site|qenos|iluka|plant|city gate", re.IGNORECASE)
SOURCE = ("AEMO, INT139a Daily Zonal Heating Value (NEMWeb, VicGas). Used under AEMO's copyright permissions: "
          "any use, with attribution to AEMO as the author.")


class ReportError(Exception):
    """The report couldn't be read or doesn't look as expected: nothing is written."""


def _get(url: str) -> bytes:
    if not url.startswith(FOLDER):
        raise ReportError(f"not NEMWeb's VicGas folder: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "utility-tariff-assistant (heating values)"})  # noqa: S310
    with urllib.request.urlopen(request, timeout=60) as resp:  # noqa: S310 (only NEMWeb's https folder, checked above)
        return resp.read()


def fetch_report() -> tuple[str, str]:
    """(file name, CSV text) of the current INT139a in NEMWeb's VicGas folder."""
    listing = _get(FOLDER).decode("utf-8", "replace")
    names = sorted(set(REPORT.findall(listing)))
    if not names:
        raise ReportError(f"no INT139a report in {FOLDER}")
    name = names[-1]  # the highest version, should there be two
    return name, _get(FOLDER + name).decode("utf-8-sig")


def _day(text: str) -> str:
    """'09 Dec 2026' -> '2026-12-09'."""
    return datetime.strptime(text.strip(), "%d %b %Y").date().isoformat()


def _name(text: str) -> str:
    """'VIC Ballarat' -> 'Ballarat' (every Victorian zone starts with the state)."""
    return re.sub(r"^VIC\s+", "", text.strip())


def parse(text: str) -> dict[str, dict]:
    """Zone number -> {"name", "household", "values": {date: MJ/m³}}. Fails on a changed layout or a value that
    isn't believable, so a broken report never reaches the file."""
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows or not COLUMNS <= set(rows[0]):
        raise ReportError(f"unexpected columns: {sorted(rows[0]) if rows else 'none'}")
    zones: dict[str, dict] = {}
    for row in rows:
        try:
            zone, value = str(int(row["hv_zone"])), float(row["heating_value"])
            day = _day(row["gas_date"])
        except (TypeError, ValueError) as err:
            raise ReportError(f"unreadable row {row}: {err}") from err
        if not LOW <= value <= HIGH:
            raise ReportError(f"zone {zone} on {day}: {value} MJ/m³ isn't believable")
        name = row.get("hv_zone_desc") or zone
        entry = zones.setdefault(zone, {"name": _name(name), "household": not NOT_HOUSEHOLD.search(name),
                                        "values": {}})
        entry["values"][day] = value
    return zones


def merge(old: dict[str, dict], new: dict[str, dict], today: date) -> dict[str, dict]:
    """The report's days win; older days the file had stay, back to KEEP_DAYS. A zone AEMO no longer reports keeps
    its days until they age out."""
    oldest = (today - timedelta(days=KEEP_DAYS)).isoformat()
    out: dict[str, dict] = {}
    for zone in sorted({*old, *new}, key=int):
        before, after = old.get(zone) or {}, new.get(zone) or {}
        values = {**(before.get("values") or {}), **(after.get("values") or {})}
        values = {day: values[day] for day in sorted(values) if day >= oldest}
        if not values:
            continue
        out[zone] = {"name": after.get("name") or before.get("name") or zone,
                     "household": after.get("household", before.get("household", True)), "values": values}
    return out


def document(zones: dict[str, dict], report: str) -> dict:
    return {"format": "uta_heating_values", "version": 1,
            "updated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "source": SOURCE, "report": report, "unit": "MJ/m3", "states": {"VIC": {"zones": zones}}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="source", help="a saved INT139a CSV instead of fetching")
    parser.add_argument("--check", action="store_true", help="only report, write nothing")
    args = parser.parse_args()
    try:
        if args.source:
            name, text = Path(args.source).name, Path(args.source).read_text(encoding="utf-8-sig")
        else:
            name, text = fetch_report()
        new = parse(text)
    except (OSError, ReportError) as err:
        print(f"::error::Heating values not updated: {err}")
        return 1
    old = {}
    if OUT.exists():
        old = (json.loads(OUT.read_text(encoding="utf-8")).get("states") or {}).get("VIC", {}).get("zones") or {}
    zones = merge(old, new, datetime.now(UTC).date())
    days = {day for zone in new.values() for day in zone["values"]}
    print(f"{name}: {len(new)} zones ({sum(z['household'] for z in new.values())} for households), "
          f"{len(days)} gas days, {min(days)} to {max(days)}")
    if (old and {k: v["values"] for k, v in old.items()} == {k: v["values"] for k, v in zones.items()}
            and all(old[k].get("name") == zones[k]["name"] for k in zones)):
        print("No change")
        return 0
    if not args.check:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(dump_json(document(zones, name)), encoding="utf-8")
        print(f"wrote {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
