#!/usr/bin/env python3
"""Rebuild the library index from the plan files.

plans/index/<CC>-<REGION>-<customer>.json: one per country, state and customer type (plans that don't say which
customer type are in both), so Home Assistant and the plan browser load only the part picked; and
plans/index/manifest.json listing the parts (with each part's distributors and whether it has current plans); and
plans/index/ids/<KEY>.json, plan ID -> its index entries, one file per plan-ID key (`engine.plan_ids.plan_id_key`:
'COV', 'AGL'), so a plan ID typed in Home Assistant downloads one small file.
(plans/index.json, the whole library in one file, was retired after v0.1.0b8.)

    python scripts/build_index.py          # write the index
    python scripts/build_index.py --check  # exit 1 if the index is out of date
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from datetime import UTC, datetime

from _common import INDEX_DIR, PLANS_DIR, dump_json, load_json, plan_files
from engine.plan_ids import plan_id_key, plan_ids_of
from engine.plan_types import plan_types

INDEX_FIELDS = (
    "country", "region", "dnsp", "retailer", "plan", "plan_id", "customer_type",
    "effective_from", "effective_to",
)


# Each fuel's own index: electricity's at plans/index/ (what released versions read), gas at plans/index/gas/
# (2026-12-10: a version that reads gas plans reads it; older ones never see it)
FUEL_INDEXES = {"Electricity": INDEX_DIR, "Gas": INDEX_DIR / "gas", "Water": INDEX_DIR / "water"}


def build_entries(fuel: str = "Electricity") -> list[dict]:
    entries = []
    for path in plan_files(fuel=fuel):
        plan = load_json(path)
        entry = {"file": f"plans/{path.relative_to(PLANS_DIR).as_posix()}"}
        entry.update({key: plan.get(key) for key in INDEX_FIELDS})
        if plan.get("feed_in_option"):  # only plans offered with a choice of feed-in have one
            entry["feed_in_option"] = plan["feed_in_option"]
        if plan.get("plan_ids"):  # only merged siblings have one (every ID they stand for)
            entry["plan_ids"] = plan["plan_ids"]
        if types := plan_types(plan):  # electricity: Home Assistant's Plan type step (as the plan browser's filter)
            entry["plan_types"] = types
        if plan.get("excluded_postcodes"):  # postcodes on its network where it isn't sold
            entry["excluded_postcodes"] = plan["excluded_postcodes"]
        entry["source_checked"] = (plan.get("source") or {}).get("checked")
        entries.append(entry)
    entries.sort(key=lambda e: (e["country"], e["region"], e["retailer"], e["plan"], e["dnsp"] or "", e["effective_from"]))
    return entries


CUSTOMER_TYPES = ("residential", "business")
MANIFEST = INDEX_DIR / "manifest.json"
IDS_DIR = INDEX_DIR / "ids"


def id_files(entries: list[dict]) -> dict[str, dict[str, list[dict]]]:
    """Lookup file name -> {plan ID -> its index entries}. A plan ID can have several entries: one per distributor,
    feed-in option or dated version. Plans without an ID aren't in any."""
    files: dict[str, dict[str, list[dict]]] = {}
    for entry in entries:
        for plan_id in plan_ids_of(entry):  # a merged plan is found by any of its IDs
            if key := plan_id_key(plan_id):
                files.setdefault(f"{key}.json", {}).setdefault(plan_id, []).append(entry)
    return {name: dict(sorted(ids.items())) for name, ids in sorted(files.items())}


def _ids_doc(ids: dict[str, list[dict]]) -> dict:
    return {"format": "ha_tariff_plan_ids", "version": 1, "plans": ids}


def part_name(country: str, region: str, customer: str) -> str:
    return f"{country}-{region}-{customer}.json"


def split(entries: list[dict], folder: str = "plans/index") -> tuple[list[dict], dict[str, list[dict]]]:
    """(manifest parts, file name -> entries). A plan without a customer type is in both of its state's parts.
    Each part lists its distributors, how many plans have no end date (`ongoing`) and the latest end date, so a
    client can tell whether a part has current plans without loading it."""
    files: dict[str, list[dict]] = {}
    keys: dict[str, tuple[str, str, str]] = {}
    for entry in entries:
        types = [entry["customer_type"]] if entry.get("customer_type") in CUSTOMER_TYPES else list(CUSTOMER_TYPES)
        for customer in types:
            name = part_name(entry["country"], entry["region"], customer)
            files.setdefault(name, []).append(entry)
            keys[name] = (entry["country"], entry["region"], customer)
    parts = []
    for name in sorted(files):
        country, region, customer = keys[name]
        part = files[name]
        ends = [e["effective_to"] for e in part if e.get("effective_to")]
        parts.append({
            "country": country, "region": region, "customer_type": customer,
            "file": f"{folder}/{name}", "plans": len(part),
            "ongoing": sum(1 for e in part if not e.get("effective_to")),
            "last_end": max(ends) if ends else None,
            "dnsps": sorted({e["dnsp"] for e in part if e.get("dnsp")}),
        })
    return parts, files


def _stamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _part_doc(entries: list[dict]) -> dict:
    return {"format": "ha_tariff_index", "version": 1, "plans": entries}


def check(entries: list[dict], index_dir: Path = INDEX_DIR) -> list[str]:
    """What's out of date (empty when everything is current)."""
    stale = []
    rel = f"plans/{index_dir.relative_to(PLANS_DIR).as_posix()}"
    manifest_path, ids_dir = index_dir / "manifest.json", index_dir / "ids"
    if not entries and not index_dir.exists():
        return stale  # a fuel with no plans yet needs no index
    parts, files = split(entries, rel)
    manifest = load_json(manifest_path) if manifest_path.exists() else {}
    if manifest.get("parts") != parts:
        stale.append(f"{rel}/manifest.json")
    for name, part in files.items():
        path = index_dir / name
        if not path.exists() or load_json(path).get("plans") != part:
            stale.append(f"{rel}/{name}")
    present = {p.name for p in index_dir.glob("*.json")} - {"manifest.json"} if index_dir.exists() else set()
    stale += [f"{rel}/{name} (no longer needed)" for name in sorted(present - set(files))]
    ids = id_files(entries)
    for name, table in ids.items():
        path = ids_dir / name
        if not path.exists() or load_json(path).get("plans") != table:
            stale.append(f"{rel}/ids/{name}")
    present = {p.name for p in ids_dir.glob("*.json")} if ids_dir.exists() else set()
    stale += [f"{rel}/ids/{name} (no longer needed)" for name in sorted(present - set(ids))]
    return stale


def write(entries: list[dict], index_dir: Path = INDEX_DIR) -> int:
    if not entries and not index_dir.exists():
        return 0
    parts, files = split(entries, f"plans/{index_dir.relative_to(PLANS_DIR).as_posix()}")
    manifest_path, ids_dir = index_dir / "manifest.json", index_dir / "ids"
    index_dir.mkdir(exist_ok=True)
    for old in index_dir.glob("*.json"):  # this folder only: gas/ under electricity's isn't touched
        if old.name != "manifest.json" and old.name not in files:
            old.unlink()
    for name, part in files.items():
        (index_dir / name).write_text(dump_json(_part_doc(part)), encoding="utf-8")
    ids = id_files(entries)
    ids_dir.mkdir(exist_ok=True)
    for old in ids_dir.glob("*.json"):
        if old.name not in ids:
            old.unlink()
    for name, table in ids.items():
        (ids_dir / name).write_text(dump_json(_ids_doc(table)), encoding="utf-8")
    manifest_path.write_text(dump_json({"format": "ha_tariff_index_manifest", "version": 1, "updated_at": _stamp(),
                                        "parts": parts}), encoding="utf-8")
    return len(files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="only check the index is current")
    args = parser.parse_args()

    stale: list[str] = []
    for fuel, index_dir in FUEL_INDEXES.items():
        entries = build_entries(fuel)
        rel = f"plans/{index_dir.relative_to(PLANS_DIR).as_posix()}/"
        if args.check:
            stale += check(entries, index_dir)
            if entries or index_dir.exists():
                print(f"{fuel}: {len(entries)} plans")
            continue
        parts = write(entries, index_dir)
        if parts:
            print(f"wrote {rel} ({len(entries)} {fuel.lower()} plans, {parts} parts)")
    if args.check:
        if stale:
            print("The index is out of date (run scripts/build_index.py): " + ", ".join(stale), file=sys.stderr)
            return 1
        print("The index is current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
