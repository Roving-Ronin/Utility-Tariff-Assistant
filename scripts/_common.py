"""Shared helpers for the repo scripts. Not part of the integration."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
PLANS_DIR = REPO_ROOT / "plans"
INDEX_DIR = PLANS_DIR / "index"  # one file per country, state and customer type, and manifest.json
INTEGRATION_DIR = REPO_ROOT / "custom_components" / "utility_tariff_assistant"

# Import the engine as a top-level package so Home Assistant is not needed.
sys.path.insert(0, str(INTEGRATION_DIR))

from engine import validate_plan  # noqa: E402,F401  (re-exported for scripts)
from engine.library_paths import PLAN_PATH, current_path, fuel_folder  # noqa: E402,F401  (re-exported)


def slug(text: str | None) -> str:
    """Letters and digits only, keeping case: 'Essential Energy' -> 'EssentialEnergy'."""
    return re.sub(r"[^A-Za-z0-9]", "", text or "")


def plan_filename(plan: dict[str, Any], plan_slug: str | None = None) -> str:
    """<Retailer>-<PlanSlug>-<Region>-<DNSP>-<YYYYMMDD>.json (DNSP omitted if none)."""
    parts = [slug(plan["retailer"]), plan_slug or slug(plan["plan"]), slug(plan["region"])]
    if plan.get("dnsp"):
        parts.append(slug(plan["dnsp"]))
    parts.append(plan["effective_from"].replace("-", ""))
    return "-".join(parts) + ".json"


def plan_relpath(plan: dict[str, Any], plan_slug: str | None = None) -> Path:
    """<country>/<Fuel>/<region>/<Retailer>/<file>: a folder per fuel (Electricity, Gas, Water), and per retailer, which
    keeps every folder under GitHub's 1,000-file listing."""
    return (Path(plan["country"]) / fuel_folder(plan) / plan["region"] / slug(plan["retailer"])
            / plan_filename(plan, plan_slug))


def filename_problems(path: Path, plan: dict[str, Any]) -> list[str]:
    """Check a library file's folder and name against its contents.

    The plan slug is free (contributors may shorten long plan names; a plan ID may follow it after a dash),
    so only retailer, region, DNSP and date are compared.
    """
    problems = []
    rel = path.relative_to(PLANS_DIR)
    if len(rel.parts) != 5:
        return [f"must sit at plans/<country>/<Fuel>/<region>/<Retailer>/<file>, not plans/{rel}"]
    country, fuel, region, retailer, name = rel.parts
    if country != plan.get("country"):
        problems.append(f"folder country {country!r} does not match country {plan.get('country')!r}")
    if fuel != fuel_folder(plan):
        problems.append(f"folder {fuel!r} should be {fuel_folder(plan)!r}")
    if region != plan.get("region"):
        problems.append(f"folder region {region!r} does not match region {plan.get('region')!r}")
    if retailer != slug(plan.get("retailer")):
        problems.append(f"folder retailer {retailer!r} should be {slug(plan.get('retailer'))!r}")

    dnsp = rf"-{re.escape(slug(plan.get('dnsp')))}" if plan.get("dnsp") else ""
    pattern = (
        rf"^{re.escape(slug(plan.get('retailer')))}-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)?-{re.escape(slug(plan.get('region')))}"
        rf"{dnsp}-{re.escape(str(plan.get('effective_from', '')).replace('-', ''))}\.json$"
    )
    if not re.match(pattern, name):
        problems.append(f"file name should be {plan_filename(plan, '<PlanSlug>')}")
    return problems


def load_json(path: Path) -> Any:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def dump_json(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def every_plan_file(plans_dir: Path | None = None) -> list[Path]:
    """Plans of every fuel (electricity, gas, water): for the tools that treat each plan on its own (the weekly check,
    pruning, renaming)."""
    from engine.library_paths import FUEL_FOLDERS  # noqa: PLC0415  (the engine is on sys.path above)
    return [p for fuel in FUEL_FOLDERS.values() for p in plan_files(plans_dir, fuel)]


def plan_files(plans_dir: Path | None = None, fuel: str = "Electricity") -> list[Path]:
    # Plans live in plans/<country>/<Fuel>/<region>/<Retailer>/ (one fuel at a time: the tools here are electricity's);
    # files directly in plans/ (checks.json, retired.json) or a country's folder (plans/AU/retailers.json,
    # postcodes.json) and the split index (plans/index/) are generated data.
    return sorted(
        p for p in (plans_dir or PLANS_DIR).glob(f"*/{fuel}/*/*/*.json")
        if re.fullmatch(r"[A-Z]{2}", p.parents[3].name)
    )
