"""Plan IDs: cleaning what people type, the lookup file a plan ID is in, and plan families. Pure.

Shared by scripts/build_index.py (which writes plans/index/ids/<KEY>.json) and Home Assistant (which reads the one
file for the ID typed), so both always agree on the key.
"""

from __future__ import annotations

import re

_VERSION = re.compile(r"^([A-Z0-9]*\d[A-Z]+)\d+$")  # code + number + letters (MRE) + version: COV1117612MRE3


def clean_plan_id(text: str | None) -> str | None:
    """'COV1117612MRE3' from ' cov1117612mre3@EME ' (case, spaces and Energy Made Easy's @EME suffix don't
    matter); None when nothing is left. Victorian @VEC IDs keep no suffix either: the library stores IDs bare."""
    code = re.sub(r"\s+", "", text or "").split("@", 1)[0].upper()
    return code or None


def plan_id_key(plan_id: str | None) -> str | None:
    """The lookup file a plan ID is in: its first three letters or digits ('COV', 'AGL', '1ST'; WA's 'A2'). Short
    files that each hold one retailer's IDs, so a search downloads only one."""
    code = re.sub(r"[^A-Z0-9]", "", clean_plan_id(plan_id) or "")
    return code[:3] or None


def plan_family(plan_id: str | None) -> str:
    """The plan ID without its version: COV1117612MRE3 -> COV1117612MRE. IDs without a version are their own."""
    code = clean_plan_id(plan_id) or ""
    match = _VERSION.match(code)
    return match.group(1) if match else code


def plan_version(plan_id: str | None) -> int | None:
    """The version number at the end of a plan ID (3 for COV1117612MRE3), None when it has none."""
    code = clean_plan_id(plan_id) or ""
    match = _VERSION.match(code)
    return int(code[len(match.group(1)):]) if match else None


def plan_ids_of(plan: dict | None) -> list[str]:
    """Every plan ID a plan or index entry stands for: its `plan_ids` (sibling plans merged because they're priced
    the same, e.g. one per network tariff), else its `plan_id`. Cleaned, in order, no repeats."""
    plan = plan or {}
    found = [clean_plan_id(i) for i in (plan.get("plan_ids") or [plan.get("plan_id")]) if isinstance(i, str)]
    return list(dict.fromkeys(i for i in found if i))
