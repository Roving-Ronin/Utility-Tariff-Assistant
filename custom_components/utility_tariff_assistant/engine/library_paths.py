"""Where a plan lives in the library: plans/<country>/<Fuel>/<region>/<Retailer>/<file>.json.

Electricity plans moved from plans/<country>/<region>/<Retailer>/ to plans/<country>/Electricity/<region>/<Retailer>/
on 2026-12-10 (maintainer: a folder per fuel, before gas and water arrive). Entries pinned before then, old Confirm
links and older records still name the old layout: `current_path` maps it to the new one. Pure.
"""

from __future__ import annotations

import re

FUEL_FOLDERS = {"electricity": "Electricity", "gas": "Gas", "water": "Water"}

PLAN_PATH = re.compile(r"^plans/[A-Z]{2}/(?:Electricity|Gas|Water)/[A-Z]{2,3}/[A-Za-z0-9]+/[A-Za-z0-9-]+\.json$")
_OLD_PLAN_PATH = re.compile(r"^plans/([A-Z]{2})/([A-Z]{2,3})/([A-Za-z0-9]+/[A-Za-z0-9-]+\.json)$")


def fuel_folder(plan: dict) -> str:
    """The plan's fuel folder; a plan without a `fuel` is electricity."""
    return FUEL_FOLDERS.get(str(plan.get("fuel") or "electricity"), "Electricity")


def current_path(path: str) -> str:
    """A library path in today's layout: an electricity path from before the fuel folders gains 'Electricity'."""
    match = _OLD_PLAN_PATH.match(path)
    return f"plans/{match[1]}/Electricity/{match[2]}/{match[3]}" if match else path
