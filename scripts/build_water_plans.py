"""Write the water plans (plans/AU/Water/<state>/<Utility>/) from the hand-kept plans/AU/Water/utilities.json.

Water prices are set once a year (1 July) by each utility or its regulator, and no feed publishes them, so they're
entered by hand in utilities.json from the utility's own price list (its `source`) and written here as plans
(format version 3: `fuel: water`, per kL, the access charge as published). A plan already in the library with the same
prices is left alone (its review status and confirmations kept); new prices for a later date add a file and end the
old one the day before. Nothing is ever deleted.

    python scripts/build_water_plans.py            # write
    python scripts/build_water_plans.py --check    # fail if a plan would change (CI)
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "custom_components" / "utility_tariff_assistant"))

from _common import PLANS_DIR, dump_json, plan_relpath  # noqa: E402

from engine import validate_plan  # noqa: E402
from engine.model import WATER_VERSION  # noqa: E402

UTILITIES = PLANS_DIR / "AU" / "Water" / "utilities.json"
TIMEZONES = {"NSW": "Australia/Sydney", "ACT": "Australia/Sydney", "VIC": "Australia/Melbourne",
             "QLD": "Australia/Brisbane", "SA": "Australia/Adelaide", "WA": "Australia/Perth",
             "TAS": "Australia/Hobart", "NT": "Australia/Darwin"}
# What decides whether a plan changed (dates, review status, confirmations and notes don't)
PRICING = ("supply_charge", "import", "charges", "sewered_import", "sewerage_usage", "meter_sizes")
ORDER = ("format", "version", "fuel", "unit", "country", "region", "dnsp", "retailer", "plan", "customer_type",
         "effective_from", "effective_to", "source", "currency", "timezone", "holidays", "supply_charge", "charges",
         "meter_sizes", "import", "sewered_import", "sewerage_usage", "needs_review", "notes")


def usage(spec: dict[str, Any]) -> dict[str, Any]:
    period: dict[str, Any] = {"id": "usage", "name": "Usage"}
    if "steps" in spec:
        period["tiers"] = spec["steps"]
        period["tier_reset"] = spec.get("reset", "day")
    else:
        period["rate"] = spec["rate"]
    period["default"] = True
    return {"periods": [period]}


def sewerage_usage(spec: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"discharge_factor": spec.get("discharge_factor", 1.0)}
    if "tiers" in spec:
        out["tiers"] = spec["tiers"]
        out["tier_reset"] = spec.get("reset", "day")
    else:
        out["rate"] = spec["rate"]
    return out


def water_parts(spec: dict[str, Any]) -> dict[str, Any]:
    """A utilities.json plan's charges in the plan format (only the parts it has)."""
    out: dict[str, Any] = {"supply_charge": spec["access"]}
    if spec.get("charges"):
        out["charges"] = spec["charges"]
    if spec.get("sewered_usage"):
        out["sewered_import"] = usage(spec["sewered_usage"])
    if spec.get("sewerage_usage"):
        out["sewerage_usage"] = sewerage_usage(spec["sewerage_usage"])
    if spec.get("meter_sizes"):
        out["meter_sizes"] = spec["meter_sizes"]
    return out


def build(table: dict[str, Any]) -> list[dict[str, Any]]:
    plans = []
    for utility in table["utilities"]:
        for spec in utility["plans"]:
            source = spec.get("source") or utility["source"]
            plans.append({
                "format": "ha_tariff_plan",
                "version": WATER_VERSION,
                "fuel": "water",
                "unit": "kL",
                "country": "AU",
                "region": utility["state"],
                "dnsp": spec["area"],
                "retailer": utility["utility"],
                "plan": spec["plan"],
                "customer_type": "residential",
                "effective_from": spec.get("effective_from", table["effective_from"]),
                "effective_to": None,
                "source": {"type": "retailer_factsheet", "url": source["url"], "checked": table["checked"]},
                "currency": "AUD",
                "timezone": TIMEZONES[utility["state"]],
                "holidays": {"treat_as": "none"},
                **water_parts(spec),
                "import": usage(spec["usage"]),
                "needs_review": True,
                "notes": f"{spec['notes']} Charges are GST-free. From: {source['document']}.",
            })
            # Keys in the plan format's usual order
            plans[-1] = {k: plans[-1][k] for k in ORDER if k in plans[-1]}
    return plans


def same_pricing(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return all(a.get(k) == b.get(k) for k in PRICING)


def current(folder: Path, plan: dict[str, Any]) -> tuple[Path, dict[str, Any]] | None:
    """The library's latest plan for the same utility, area and plan name."""
    found = []
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        other = json.loads(path.read_text())
        if (other.get("retailer"), other.get("dnsp"), other.get("plan")) == (plan["retailer"], plan["dnsp"], plan["plan"]):
            found.append((other["effective_from"], path, other))
    return (found[-1][1], found[-1][2]) if found else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="report changes, write nothing; exit 1 if any")
    args = parser.parse_args(argv)
    plans = build(json.loads(UTILITIES.read_text()))
    changes, writes = [], {}
    for plan in plans:
        result = validate_plan(plan)
        if not result.ok:
            print(f"{plan['retailer']} {plan['dnsp']} {plan['plan']}: {result.errors}", file=sys.stderr)
            return 1
        path = PLANS_DIR / plan_relpath(plan)
        existing = current(path.parent, plan)
        if existing and same_pricing(existing[1], plan):
            old = existing[1]
            if existing[0] == path and (old.get("notes"), old.get("source", {}).get("url")) != (plan["notes"], plan["source"]["url"]):
                # Same prices, new wording or source: updated in place (review status and confirmations kept)
                writes[path] = {**old, "notes": plan["notes"], "source": {**old.get("source", {}), "url": plan["source"]["url"]}}
                changes.append(f"updated notes {path.relative_to(PLANS_DIR.parent)}")
            continue
        if existing and existing[1]["effective_from"] >= plan["effective_from"]:
            if existing[0] == path:  # same date, new prices: a correction
                # Same date, new prices: a correction (parts the plan no longer has go)
                kept = {k: v for k, v in existing[1].items() if k not in PRICING}
                fresh = {k: plan[k] for k in (*PRICING, "source", "notes") if k in plan}
                writes[path] = {k: {**kept, **fresh, "needs_review": True}[k] for k in [*ORDER, *kept] if k in {**kept, **fresh}}
                changes.append(f"corrected {path.relative_to(PLANS_DIR.parent)}")
                continue
            print(f"{path.name}: the library has a later plan ({existing[0].name})", file=sys.stderr)
            return 1
        if existing:
            old_path, old = existing
            old["effective_to"] = (date.fromisoformat(plan["effective_from"]) - timedelta(days=1)).isoformat()
            writes[old_path] = old
            changes.append(f"ended {old_path.relative_to(PLANS_DIR.parent)}")
        writes[path] = plan
        changes.append(f"added {path.relative_to(PLANS_DIR.parent)}")
    for line in changes:
        print(line)
    if args.check:
        return 1 if changes else 0
    for path, plan in writes.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dump_json(plan))
    print(f"{len(plans)} water plans, {len(changes)} changes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
