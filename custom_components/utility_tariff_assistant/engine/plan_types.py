"""Plan types: Single rate, Time of use, Demand, Controlled load. One list for the plan browser's Plan type filter, the
library index and Home Assistant's library step that filters by them. Pure."""

from __future__ import annotations

from typing import Any

# In this order wherever they're listed; a plan can be several (Time of use with Demand and Controlled load)
SINGLE_RATE, TIME_OF_USE, DEMAND, CONTROLLED_LOAD = "Single rate", "Time of use", "Demand", "Controlled load"
PLAN_TYPES = (SINGLE_RATE, TIME_OF_USE, DEMAND, CONTROLLED_LOAD)
# Single rate and Time of use describe the import prices, so asking for both means either
PRICE_SHAPES = (SINGLE_RATE, TIME_OF_USE)


def plan_types(plan: dict[str, Any]) -> list[str]:
    """What kind of plan. Electricity only: gas and water have none."""
    if plan.get("fuel", "electricity") != "electricity":
        return []
    periods = (plan.get("import") or {}).get("periods") or []
    types = [TIME_OF_USE if len(periods) > 1 else SINGLE_RATE]
    if plan.get("demand"):
        types.append(DEMAND)
    if plan.get("controlled_load"):
        types.append(CONTROLLED_LOAD)
    return types


def types_match(has: list[str], wanted: list[str]) -> bool:
    """Whether a plan of types `has` is what the library's Plan type step asked for (maintainer 2026-12-18): one of
    the price shapes ticked (Single rate, Time of use; none ticked = either), and Demand and Controlled load exactly as
    ticked (unticked = only plans without them). Nothing ticked: every plan. Stricter than the plan browser's filter,
    where an unticked Demand or Controlled load still lists plans with them."""
    if not wanted:
        return True
    shapes = [t for t in wanted if t in PRICE_SHAPES]
    return (not shapes or any(t in has for t in shapes)) and all(
        (t in has) == (t in wanted) for t in PLAN_TYPES if t not in PRICE_SHAPES)
