"""Answer a "Water prices for my area" issue (workflow Water requests).

The issue's fields come in a JSON file the workflow's github-script wrote (`--fields`): only the fields that passed
its checks (a 4-digit postcode, a state, an https link, the provider's name) and the Home Assistant figures as a
JSON value, never the issue text itself. This script:
- finds the postcode's council areas (plans/AU/Water/councils.json) and water supply areas (postcodes.json);
- with Home Assistant's figures, compares them with the library's plan for that area (matches: a confirmation;
  differs: the differences, and the plan back to Needs review), or, for an area the library doesn't have, drafts a
  utilities.json entry for the maintainer's pull request (never merged on its own);
- writes the reply (`--reply`) and what happened (`--result`: action = reply | confirm | problem | draft).

    python scripts/water_request.py --fields fields.json --issue 12 --login someone --reply reply.md --result out.json
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "custom_components" / "utility_tariff_assistant"))

import build_water_plans  # noqa: E402
from _common import PLANS_DIR, plan_relpath  # noqa: E402

from engine import water  # noqa: E402

WATER = PLANS_DIR / "AU" / "Water"
STATES = {"NSW": "1", "VIC": "2", "QLD": "3", "SA": "4", "WA": "5", "TAS": "6", "NT": "7", "ACT": "8"}
UNITS = {"per_day", "per_quarter", "per_year"}
KINDS = {"sewerage", "drainage", "other"}
TOLERANCE = 0.005  # half a cent: price lists round
BROWSER = "https://roving-ronin.github.io/Utility-Tariff-Assistant/"
ISSUES = "https://github.com/Roving-Ronin/Utility-Tariff-Assistant/issues"


def load(name: str) -> dict[str, Any]:
    return json.loads((WATER / name).read_text())


def number(value: Any, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float) or math.isnan(value):
        return None
    return float(value) if low <= value <= high else None


def clean_figures(raw: Any) -> tuple[dict[str, Any], list[str]]:
    """Home Assistant's figures, kept only where they make sense (else noted): the access charge, usage (a rate or
    steps), other charges, meter size, sewer, the date the prices start."""
    problems: list[str] = []
    if not isinstance(raw, dict):
        return {}, (["the Home Assistant figures aren't readable"] if raw not in (None, "") else [])
    out: dict[str, Any] = {}
    access = raw.get("access")
    if isinstance(access, dict) and number(access.get("rate"), 0, 20000) is not None and access.get("unit") in UNITS:
        out["access"] = {"rate": float(access["rate"]), "unit": access["unit"],
                         "billed_on": access.get("billed_on") if access.get("billed_on") in water.BILLED_ON else "water_bill"}
    elif access is not None:
        problems.append("the access charge needs a rate and a unit (per_day, per_quarter or per_year)")
    usage = raw.get("usage")
    if isinstance(usage, dict) and number(usage.get("rate"), 0, 20) is not None:
        out["usage"] = {"rate": float(usage["rate"])}
    elif isinstance(usage, dict) and isinstance(usage.get("steps"), list) and 2 <= len(usage["steps"]) <= 5:
        steps, previous = [], 0.0
        for i, step in enumerate(usage["steps"]):
            rate = number((step or {}).get("rate"), 0, 20)
            limit = (step or {}).get("up_to_kl")
            last = i == len(usage["steps"]) - 1
            if rate is None or (last and limit is not None) or (not last and (number(limit, previous + 1e-9, 1000) is None)):
                problems.append("the usage steps need a rate each and rising limits (none on the last)")
                steps = []
                break
            steps.append({"up_to_kl": float(limit), "rate": rate} if not last else {"rate": rate})
            previous = float(limit) if not last else previous
        if steps:
            reset = usage.get("reset", "day")
            out["usage"] = {"steps": steps, "reset": reset if reset in ("day", "quarter", "bill", "year") else "day"}
    elif usage is not None:
        problems.append("the usage price needs a rate, or steps")
    charges = []
    for charge in raw.get("charges") or ():
        if (isinstance(charge, dict) and isinstance(charge.get("name"), str) and charge.get("kind") in KINDS
                and number(charge.get("rate"), 0, 20000) is not None and charge.get("unit") in UNITS):
            charges.append({"name": re.sub(r"[^\w ()/&,.'-]", "", charge["name"])[:60].strip() or charge["kind"].title(),
                            "kind": charge["kind"], "rate": float(charge["rate"]), "unit": charge["unit"],
                            "billed_on": charge.get("billed_on") if charge.get("billed_on") in water.BILLED_ON else "water_bill"})
        else:
            problems.append("a fixed charge needs a name, kind, rate and unit")
    if charges:
        out["charges"] = charges
    meter = raw.get("meter_mm")
    if meter is not None:
        if isinstance(meter, int) and 15 <= meter <= 300:
            out["meter_mm"] = meter
        else:
            problems.append("the meter size isn't one in mm")
    if isinstance(raw.get("sewered"), bool):
        out["sewered"] = raw["sewered"]
    if isinstance(raw.get("effective_from"), str) and re.fullmatch(r"20\d\d-\d\d-\d\d", raw["effective_from"]):
        out["effective_from"] = raw["effective_from"]
    return out, problems


def areas_for(postcode: str) -> tuple[dict[str, float], dict[str, int]]:
    councils = load("councils.json")["postcodes"].get(postcode, {})
    supply = load("postcodes.json")["postcodes"].get(postcode, {})
    return councils, supply


def council_postcodes(council: str) -> list[str]:
    """Every postcode at least half in the council area."""
    table = load("councils.json")["postcodes"]
    return sorted(pc for pc, shares in table.items() if shares.get(council, 0) >= 0.5)


def provider(council: str) -> dict[str, Any] | None:
    """The council's water supplier, website and fees page (plans/AU/Water/providers.json), where known."""
    path = WATER / "providers.json"
    if not path.exists():
        return None
    return next((p for p in json.loads(path.read_text())["councils"] if p["lga"] == council), None)


def library_plan(area: str) -> dict[str, Any] | None:
    plans = [p for p in build_water_plans.build(load("utilities.json")) if p["dnsp"] == area]
    return plans[0] if plans else None


def differences(plan: dict[str, Any], figures: dict[str, Any]) -> list[str]:
    """Where the Home Assistant figures differ from the library's plan (only the parts given)."""
    out = []
    meter = figures.get("meter_mm")
    sizes = water.meter_sizes(plan)
    size = next((s for s in (plan.get("meter_sizes") or {}).get("sizes", ()) if s["mm"] == meter), None) if meter else None
    # Charges on the council's rates notice aren't in the library (it covers the water notice only): not compared
    if "access" in figures and figures["access"]["billed_on"] != "rates_notice":
        given = water.per_day(figures["access"])
        if meter and sizes and size is None:
            out.append(f"meter size {meter}mm: the library's plan has no price for it")
        else:
            ours = water.per_day(plan["supply_charge"], size.get("supply_charge") if size else None)
            if size and "supply_charge" not in size:
                out.append(f"water access for {meter}mm: {figures['access']['rate']} {figures['access']['unit']} "
                           "(not in the library yet)")
            elif abs(given - ours) * 365 > TOLERANCE * 365:
                out.append(f"water access: {figures['access']['rate']} {figures['access']['unit']} "
                           f"(the library has {(size or {}).get('supply_charge', plan['supply_charge']['rate'])} "
                           f"{plan['supply_charge']['unit']})")
    if "usage" in figures:
        period = plan["import"]["periods"][0]
        tiers = (size or {}).get("tiers") or period.get("tiers")
        ours = [(t.get("up_to_kl"), t["rate"]) for t in tiers] if tiers else [(None, period["rate"])]
        theirs = ([(s.get("up_to_kl"), s["rate"]) for s in figures["usage"]["steps"]] if "steps" in figures["usage"]
                  else [(None, figures["usage"]["rate"])])
        sewered = plan.get("sewered_import")
        alt = ([(t.get("up_to_kl"), t["rate"]) for t in sewered["periods"][0].get("tiers", ())] or
               [(None, sewered["periods"][0].get("rate"))]) if sewered else None
        same = lambda a, b: len(a) == len(b) and all(  # noqa: E731
            x[0] == y[0] and abs(x[1] - y[1]) <= TOLERANCE for x, y in zip(a, b, strict=True))
        if not same(ours, theirs) and not (alt and same(alt, theirs)):
            out.append(f"usage: {figures['usage']} (the library has {ours})")
    for charge in figures.get("charges", ()):
        if charge["billed_on"] == "rates_notice":
            continue
        match = [c for c in plan.get("charges") or () if c["kind"] == charge["kind"]]
        if not match:
            out.append(f"{charge['name']} ({charge['kind']}): not in the library's plan")
            continue
        ours = water.per_day(match[0], (size or {}).get("charges", {}).get(match[0]["id"]))
        if abs(water.per_day(charge) - ours) * 365 > TOLERANCE * 365 and not match[0].get("property_value"):
            out.append(f"{charge['name']}: {charge['rate']} {charge['unit']} (the library has {match[0]['rate']} {match[0]['unit']})")
    return out


def draft(fields: dict[str, Any], figures: dict[str, Any], council: str) -> dict[str, Any]:
    """A utilities.json entry for a council the library doesn't have, for the maintainer's pull request."""
    charges = []
    rates = [c["name"] for c in figures.get("charges", ()) if c["billed_on"] == "rates_notice"]
    for index, charge in enumerate(c for c in figures.get("charges", ()) if c["billed_on"] != "rates_notice"):
        cid = charge["kind"] if charge["kind"] not in {c["id"] for c in charges} else f"{charge['kind']}_{index}"
        charges.append({"id": cid, **{k: v for k, v in charge.items() if k != "billed_on"}})
    access = figures["access"]
    if access["billed_on"] == "rates_notice":  # left out: the library covers the water notice only
        rates.insert(0, "water access")
        access = {"rate": 0.0, "unit": "per_year"}
    else:
        access = {k: v for k, v in access.items() if k != "billed_on"}
    plan: dict[str, Any] = {
        "area": council, "plan": "Residential", "access": access, "usage": figures["usage"],
        "notes": (f"From a water prices request (issue #{fields['issue']}), figures from a {figures.get('meter_mm', 20)}mm "
                  f"home's bill. Check them against the price list before merging."),
    }
    if charges:
        plan["charges"] = charges
    if figures.get("effective_from"):
        plan["effective_from"] = figures["effective_from"]
    if rates:
        plan["notes"] += (f" On the council's rates notice, so left out: {', '.join(rates)}.")
    if figures.get("meter_mm", 20) != 20:
        plan["notes"] += " Not a 20mm meter: the 20mm prices are needed for supply_charge."
    return {
        "utility": fields["provider"], "state": fields["state"], "areas": [{"area": council, "lgas": [council]}],
        "source": {"url": fields.get("price_list") or f"{ISSUES}/{fields['issue']}",
                   "document": f"Water prices request #{fields['issue']}"},
        "plans": [plan],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fields", type=Path, required=True)
    parser.add_argument("--issue", required=True)
    parser.add_argument("--login", required=True)
    parser.add_argument("--reply", type=Path, required=True)
    parser.add_argument("--result", type=Path, required=True)
    args = parser.parse_args(argv)
    fields = json.loads(args.fields.read_text())
    fields["issue"] = args.issue
    postcode = fields["postcode"]
    councils, supply = areas_for(postcode)
    figures, problems = clean_figures(fields.get("figures"))
    lines = [f"Thanks! Postcode **{postcode}**:"]
    result: dict[str, Any] = {"action": "reply"}
    if not councils:
        lines.append("- isn't in the ABS postcode table, so its council couldn't be found. The maintainer will look.")
    else:
        lines.append("- council area: " + ", ".join(f"{c} ({round(s * 100)}%)" for c, s in councils.items()))
    if supply:
        lines.append("- the library's water supply area: " + ", ".join(supply))
    else:
        lines.append("- no water supply area in the library yet")
    for problem in problems:
        lines.append(f"- Home Assistant's figures: {problem} (that part is left out)")

    if supply and len(supply) == 1 and figures:
        area = next(iter(supply))
        plan = library_plan(area)
        found = differences(plan, figures) if plan else []
        relpath = f"plans/{plan_relpath(plan)}" if plan else ""
        if plan and not found:
            lines.append(f"\nYour figures match the library's plan for {area}. It's recorded as a confirmation.")
            result = {"action": "confirm", "file": relpath}
        elif plan:
            lines += ["", f"Your figures differ from the library's plan for {area}:", *[f"- {d}" for d in found],
                      "", "The plan is marked **Needs review** until the maintainer checks the price list."]
            result = {"action": "problem", "file": relpath, "differences": found}
    elif not supply and councils:
        council = next(iter(councils))
        others = council_postcodes(council)
        known = provider(council)
        if known:
            who = known["council"] if known["water"] == "the council" else known["water"]
            lines.append(f"\nWater here is usually supplied by **{who}**"
                         + (f" ({known['note']})" if known.get("note") else "") + ".")
            if known.get("fees_page"):
                lines.append(f"The council's fees and charges: {known['fees_page']}")
        lines += ["", f"Adding {council} would cover {len(others)} postcode{'s' * (len(others) != 1)}: {', '.join(others)}."]
        if len(councils) > 1:
            lines.append(f"This postcode is split with {', '.join(list(councils)[1:])}: the price list says which towns each supplies.")
        if figures.get("access") and figures.get("usage"):
            entry = draft(fields, figures, council)
            result = {"action": "draft", "entry": entry}
            lines.append("\nYour Home Assistant figures are drafted into a pull request for the maintainer to check against the "
                         "price list (it isn't added until then).")
    lines += ["", "For whoever adds it:", "- [ ] the supply area (the whole council, or particular towns)",
              "- [ ] water access by meter size, and which notice it's on", "- [ ] usage prices and steps",
              "- [ ] sewerage (fixed, usage) and other charges on the water bill", "- [ ] the price list link and the date the prices start",
              "", f"The library's water plans: {BROWSER}#/?fuel=water"]
    args.reply.write_text("\n".join(lines) + "\n")
    args.result.write_text(json.dumps(result, indent=2) + "\n")
    print(result["action"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
