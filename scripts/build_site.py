#!/usr/bin/env python3
"""Build the plan browser (GitHub Pages) into a folder.

Copies the static page in site/, the library plans, and writes every plan's index entry with its validation
result, so the page shows what the validator found without re-checking: one file per state
(data/library/<CC>-<REGION>.json; gas: data/library/gas/<CC>-<REGION>.json), listed in data/library.json with each
part's fuel, so the page loads only the state and fuel it shows. Coverage and postcodes come from
plans/AU/retailers.json and postcodes.json (gas: plans/AU/Gas/...; derived facts only).

    python scripts/build_site.py            # into _site/
    python scripts/build_site.py --out /tmp/site
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

from plan_feedback import CONFIRMATIONS_NEEDED, current_confirmations
from _common import INTEGRATION_DIR, PLANS_DIR, REPO_ROOT, dump_json, load_json, plan_files
from engine.library_paths import FUEL_FOLDERS
from engine.plan_types import plan_types  # the Plan type filter (Home Assistant reads the same from the index)
from rate_summary import summary  # the list's rate columns
from validate_plans import check_files

SITE_DIR = REPO_ROOT / "site"
INDEX_FIELDS = (
    "country", "region", "dnsp", "retailer", "plan", "plan_id", "customer_type",
    "effective_from", "effective_to",
)


def eme_checks() -> dict:
    """plans/checks.json's results by plan path (the weekly check against Energy Made Easy), or {}."""
    path = PLANS_DIR / "checks.json"
    return (load_json(path).get("plans") or {}) if path.exists() else {}


def library(results) -> dict:
    checks = eme_checks()
    plans = []
    for result in results:
        plan = result.plan or {}
        entry = {key: plan.get(key) for key in INDEX_FIELDS}
        entry["fuel"] = plan.get("fuel") or "electricity"
        if plan.get("plan_ids"):  # merged siblings: every ID, for the list and its search
            entry["plan_ids"] = plan["plan_ids"]
        if plan.get("excluded_postcodes"):  # the Postcode box hides it there
            entry["excluded_postcodes"] = plan["excluded_postcodes"]
        entry.update(
            file=result.rel,
            source_checked=(plan.get("source") or {}).get("checked"),
            needs_review=bool(plan.get("needs_review")),
            plan_types=plan_types(plan) if plan else [],
            rates=summary(plan) if plan else {},
            confirmations=len(current_confirmations(plan)),
            errors=result.errors,
            warnings=result.warnings,
        )
        if check := checks.get(result.rel):
            entry["eme_check"] = check
        plans.append(entry)
    return {
        "format": "ha_tariff_site",
        "version": 1,
        "built_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "confirmations_needed": CONFIRMATIONS_NEEDED,
        "plans": plans,
    }


def site_manifest(lib: dict, data: Path) -> dict:
    """Write one file per country and state (compact) and return the manifest listing them."""
    by_part: dict[tuple[str, str, str], list[dict]] = {}
    for entry in lib["plans"]:
        by_part.setdefault((entry["fuel"], entry["country"] or "", entry["region"] or ""), []).append(entry)
    parts = []
    for (fuel, country, region), entries in sorted(by_part.items()):
        # Electricity keeps the paths it had before fuels (bookmarks, caches); other fuels get a folder each
        name = f"{fuel}/{country}-{region}.json" if fuel != "electricity" else f"{country}-{region}.json"
        target = data / "library" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps({"plans": entries}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        parts.append({"fuel": fuel, "country": country, "region": region, "file": f"data/library/{name}",
                      "plans": len(entries), "dnsps": sorted({e["dnsp"] for e in entries if e.get("dnsp")})})
    return {key: lib[key] for key in ("format", "built_at", "confirmations_needed")} | {
        "version": 2, "plans": len(lib["plans"]), "parts": parts}


def build(out: Path) -> dict:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(SITE_DIR, out)
    shutil.copyfile(INTEGRATION_DIR / "brand" / "icon.png", out / "icon.png")
    # Each fuel checked on its own (the same-plan check compares plans of one fuel)
    results = [r for fuel in FUEL_FOLDERS.values() for r in check_files(plan_files(fuel=fuel))]
    for result in results:
        target = out / result.rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(result.path, target)
    data = out / "data"
    data.mkdir(exist_ok=True)
    lib = library(results)
    (data / "library.json").write_text(dump_json(site_manifest(lib, data)), encoding="utf-8")
    for source, target in ((PLANS_DIR / "AU", data), (PLANS_DIR / "AU" / "Gas", data / "gas")):
        target.mkdir(exist_ok=True)
        retailers = source / "retailers.json"
        if retailers.exists():
            coverage = load_json(retailers)
            slim = {k: coverage.get(k) for k in ("updated_at", "source", "retailers", "distributors")}
            (target / "coverage.json").write_text(json.dumps(slim, ensure_ascii=False), encoding="utf-8")
        postcodes = source / "postcodes.json"
        if postcodes.exists():  # postcode -> distributor -> plan count: facts only, for the Postcode box
            table = load_json(postcodes)
            slim = {k: table.get(k) for k in ("updated_at", "source", "postcodes")}
            (target / "postcodes.json").write_text(json.dumps(slim, ensure_ascii=False, separators=(",", ":")),
                                                   encoding="utf-8")
    # Water: the postcode table, and coverage from the hand-kept utilities table (areas and price lists, no prices)
    water = data / "water"
    water.mkdir(exist_ok=True)
    utilities = load_json(PLANS_DIR / "AU" / "Water" / "utilities.json")
    slim = {"checked": utilities.get("checked"), "utilities": [
        {"utility": u["utility"], "state": u["state"], "source": u["source"],
         "areas": [{**a, "source": next((p.get("source") for p in u["plans"] if p["area"] == a["area"] and p.get("source")),
                                        u["source"])} for a in u["areas"]]} for u in utilities["utilities"]]}
    (water / "coverage.json").write_text(json.dumps(slim, ensure_ascii=False), encoding="utf-8")
    postcodes = PLANS_DIR / "AU" / "Water" / "postcodes.json"
    if postcodes.exists():
        table = load_json(postcodes)
        slim = {k: table.get(k) for k in ("updated_at", "source", "postcodes")}
        # Postcodes with no supply area in the library: who usually supplies their water (the council holding most of
        # the postcode, from councils.json and the hand-kept providers.json), for "Tell us your water provider"
        councils, providers = PLANS_DIR / "AU" / "Water" / "councils.json", PLANS_DIR / "AU" / "Water" / "providers.json"
        if councils.exists() and providers.exists():
            known = {row["lga"]: row for row in load_json(providers)["councils"]}
            slim["providers"] = {}
            for code, shares in load_json(councils)["postcodes"].items():
                if code in slim["postcodes"] or not shares:
                    continue
                row = known.get(next(iter(shares)))
                if row:
                    slim["providers"][code] = {k: row[k] for k in ("council", "water", "fees_page", "note") if k in row}
        (water / "postcodes.json").write_text(json.dumps(slim, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (out / ".nojekyll").write_text("", encoding="utf-8")
    return lib


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "_site")
    args = parser.parse_args()
    lib = build(args.out.resolve())
    errors = sum(len(p["errors"]) for p in lib["plans"])
    print(f"Site built in {args.out}: {len(lib['plans'])} plan(s), {errors} validation error(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
