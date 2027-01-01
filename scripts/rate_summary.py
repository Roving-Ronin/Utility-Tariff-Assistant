"""A plan's headline rates for the plan browser's list (maintainer 2027-01-01): what Energy Manager's plan list shows,
worked out here so the page does no pricing of its own.

Electricity: Peak, Shoulder, Off-peak and Other by the import periods' names (a single-rate plan's one rate goes under
Peak, flagged `single`), Free as the windows of the import periods priced at $0, Feed-in paid (when feed-in pays more
than nothing), Best feed-in and the daily supply charge. Gas: Step 1 (the usage rate before any block) and the daily
supply charge. Rates are in dollars as the plan holds them; a column with several periods or seasons at different
rates is [lowest, highest]. Water: none (its charges don't reduce to a few columns).
"""

from __future__ import annotations

import re
from typing import Any

# Names as Energy Made Easy's plans use them (surveyed 2027-01-01 on the current library: Peak, Off Peak, Shoulder,
# Off-Peak, Summer Peak, Winter Off Peak, Non-Summer Non-Winter Shoulder, Peak Usage, Overnight...). Names that say
# nothing of the time ("Tariff 1", "Solar Soak", "Flexible", "Day") go under Other rather than be guessed.
OFF_PEAK = re.compile(r"off[\s-]?peak|overnight", re.IGNORECASE)
SHOULDER = re.compile(r"shoulder", re.IGNORECASE)
PEAK = re.compile(r"peak", re.IGNORECASE)


def _first_rate(period: dict[str, Any]) -> float | None:
    """The period's rate, or its first step's."""
    if isinstance(period.get("rate"), (int, float)):
        return float(period["rate"])
    for tier in period.get("tiers") or []:
        if isinstance(tier.get("rate"), (int, float)):
            return float(tier["rate"])
    return None


def _rates(period: dict[str, Any]) -> list[float]:
    """Every rate the period charges (its steps' too)."""
    out = [float(period["rate"])] if isinstance(period.get("rate"), (int, float)) else []
    out += [float(t["rate"]) for t in period.get("tiers") or [] if isinstance(t.get("rate"), (int, float))]
    return out


def _span(values: list[float]) -> float | list[float] | None:
    """One rate, or [lowest, highest] when they differ."""
    if not values:
        return None
    low, high = round(min(values), 6), round(max(values), 6)
    return low if low == high else [low, high]


def _hours(windows: list[dict[str, Any]]) -> list[str]:
    """'11:00–14:00' per window, days added when they aren't every day; each once, in order."""
    out: list[str] = []
    for w in windows:
        text = f"{w.get('start', '00:00')}–{w.get('end', '24:00')}"
        days = w.get("days", "all")
        if days not in ("all", None):
            text += f" ({days if isinstance(days, str) else ', '.join(days)})"
        if text not in out:
            out.append(text)
    return out


def _supply(plan: dict[str, Any]) -> float | None:
    supply = plan.get("supply_charge") or {}
    if supply.get("unit", "per_day") == "per_day" and isinstance(supply.get("rate"), (int, float)):
        return round(float(supply["rate"]), 6)
    return None


def electricity(plan: dict[str, Any]) -> dict[str, Any]:
    periods = (plan.get("import") or {}).get("periods") or []
    columns: dict[str, list[float]] = {"peak": [], "shoulder": [], "offpeak": [], "other": []}
    free: list[str] = []
    single = len({p.get("name") for p in periods}) == 1  # one rate (perhaps by season)
    for period in periods:
        first = _first_rate(period)
        if first is None:
            continue
        if first == 0 and not period.get("default"):
            free += [h for h in _hours(period.get("windows") or []) if h not in free]
            continue
        name = str(period.get("name") or period.get("id") or "")
        key = ("peak" if single else "offpeak" if OFF_PEAK.search(name) else "shoulder" if SHOULDER.search(name)
               else "peak" if PEAK.search(name) else "other")
        columns[key].append(first)
    out: dict[str, Any] = {key: span for key, values in columns.items() if (span := _span(values))}
    if single and out.get("peak"):
        out["single"] = True
    if free:
        out["free"] = free
    exports = (plan.get("export") or {}).get("periods") or []
    paid = [p for p in exports if any(r > 0 for r in _rates(p))]
    if paid:
        out["fit_best"] = round(max(r for p in paid for r in _rates(p)), 6)
        unpaid = [p for p in exports if p not in paid]
        if not unpaid:
            out["fit_paid"] = "All day"
        elif any(p.get("default") for p in unpaid):
            out["fit_paid"] = ", ".join(h for p in paid for h in _hours(p.get("windows") or [])) or "Some times"
        else:
            out["fit_paid"] = "Except " + ", ".join(h for p in unpaid for h in _hours(p.get("windows") or []))
    if (supply := _supply(plan)) is not None:
        out["supply"] = supply
    return out


def gas(plan: dict[str, Any]) -> dict[str, Any]:
    firsts = [r for p in (plan.get("import") or {}).get("periods") or [] if (r := _first_rate(p)) is not None]
    out: dict[str, Any] = {}
    if span := _span(firsts):
        out["step1"] = span
    if (supply := _supply(plan)) is not None:
        out["supply"] = supply
    return out


def summary(plan: dict[str, Any]) -> dict[str, Any]:
    """The plan's list columns, by fuel; {} for water or a plan that can't be read."""
    fuel = plan.get("fuel") or "electricity"
    if fuel == "electricity":
        return electricity(plan)
    if fuel == "gas":
        return gas(plan)
    return {}
