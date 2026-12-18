"""Water bills (v1.5.2): Enter water bill, Read water bill (Home Assistant's AI Task, figures only) and the link that
pre-fills the plan browser's water request form.

Entering a bill puts its kL on its days: scaled to the bill (the meter's days keep their shape) or, without a meter,
spread evenly; the day after it ends starts the next water bill period. So a home with no water meter still gets usage
costs, one bill at a time.

Reading a bill asks an AI Task entity (the user's own) for its figures through Home Assistant's `ai_task.generate_data`
action. The structure has no field for a name, address or account number, so none comes back; the figures go no
further than the action's response unless the user enters them or opens the request link (which they then check on
GitHub before submitting). The postcode isn't put in the link (Active Tariff keeps it in Home Assistant).
"""

from __future__ import annotations

from datetime import date
import json
from typing import Any
from urllib.parse import urlencode

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .engine import gas

ISSUE_FORM_URL = "https://github.com/Roving-Ronin/Utility-Tariff-Assistant/issues/new"
TEMPLATE = "water_rates.yml"
MAX_URL_LENGTH = 7500
UNITS = ("per_day", "per_quarter", "per_year")
STATES = ("NSW", "ACT", "VIC", "QLD", "SA", "WA", "TAS", "NT")
METER_SIZES = {20: "20mm", 25: "25mm", 32: "32mm", 40: "40mm"}

#: What the AI is asked to read off a water bill (Home Assistant's AI Task structure). Figures only: nothing personal.
BILL_STRUCTURE = {
    "start": {"description": "First day of the water usage period (the previous meter read's date + 1)",
              "required": True, "selector": {"date": {}}},
    "end": {"description": "Last day of the usage period (this meter read's date)", "required": True,
            "selector": {"date": {}}},
    "start_read": {"description": "Previous meter reading, in kL", "selector": {"number": {"mode": "box", "step": "any"}}},
    "end_read": {"description": "This meter reading, in kL", "selector": {"number": {"mode": "box", "step": "any"}}},
    "usage_kl": {"description": "Water used in the period, in kL (all usage lines added up)",
                 "selector": {"number": {"mode": "box", "step": "any"}}},
    "next_read": {"description": "Next scheduled meter read date, if printed", "selector": {"date": {}}},
    "meter_mm": {"description": "The water meter's size in mm, if printed (most houses 20)",
                 "selector": {"number": {"mode": "box", "step": 1}}},
    "usage_rate": {"description": "Water usage price in $ per kL (the first step's, if there are steps)",
                   "selector": {"number": {"mode": "box", "step": "any"}}},
    "step_limit_kl_per_day": {"description": "If usage has two prices: the kL a day (averaged) charged at the first",
                              "selector": {"number": {"mode": "box", "step": "any"}}},
    "usage_rate_2": {"description": "If usage has two prices: the second price in $ per kL",
                     "selector": {"number": {"mode": "box", "step": "any"}}},
    "access_rate": {"description": "Water access (availability) charge as printed, in $ (for the unit below)",
                    "selector": {"number": {"mode": "box", "step": "any"}}},
    "access_unit": {"description": "The water access charge's unit: per_day, per_quarter or per_year",
                    "selector": {"select": {"options": list(UNITS)}}},
    "sewerage_rate": {"description": "Sewerage (wastewater) access charge as printed, in $ (for the unit below)",
                      "selector": {"number": {"mode": "box", "step": "any"}}},
    "sewerage_unit": {"description": "The sewerage charge's unit: per_day, per_quarter or per_year",
                      "selector": {"select": {"options": list(UNITS)}}},
    "amount": {"description": "The bill's total for the period in $", "selector": {"number": {"mode": "box", "step": 0.01}}},
    "provider": {"description": "The council or water utility that sent the bill", "selector": {"text": {}}},
}
BILL_INSTRUCTIONS = (
    "This is an Australian water bill (a council's water notice or a water utility's bill). Read the usage period, "
    "the meter readings and the kL used, the usage price (and its steps, if any), the water access and sewerage "
    "charges with their units, the total, and the provider's name. Use the period's dates, not the issue or due "
    "date. Leave out anything the bill doesn't show and never guess a figure. Don't read names, addresses or account "
    "numbers."
)


def _number(value: Any, low: float, high: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        try:
            value = float(value)
        except (TypeError, ValueError):
            return None
    return float(value) if low <= value <= high else None


def _date(value: Any) -> date | None:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def clean_read(read: dict[str, Any]) -> dict[str, Any]:
    """The AI's reading kept to sane figures (anything else dropped), in the shapes the actions use."""
    out: dict[str, Any] = {}
    for key in ("start", "end", "next_read"):
        if (day := _date(read.get(key))) is not None:
            out[key] = day
    for key, low, high in (("start_read", 0, 1e8), ("end_read", 0, 1e8), ("usage_kl", 0, 100000),
                           ("usage_rate", 0, 20), ("usage_rate_2", 0, 20), ("step_limit_kl_per_day", 0, 100),
                           ("access_rate", 0, 20000), ("sewerage_rate", 0, 20000), ("amount", -100000, 100000)):
        if (number := _number(read.get(key), low, high)) is not None:
            out[key] = number
    if (meter := _number(read.get("meter_mm"), 15, 300)) is not None:
        out["meter_mm"] = int(meter)
    for key in ("access_unit", "sewerage_unit"):
        if read.get(key) in UNITS:
            out[key] = read[key]
    if isinstance(read.get("provider"), str):
        out["provider"] = " ".join(read["provider"].split())[:80]
    return out


def figures(read: dict[str, Any], sewered: bool | None = None) -> dict[str, Any]:
    """A cleaned reading as the water request form's figures (the `data` box: what scripts/water_request.py checks)."""
    out: dict[str, Any] = {}
    if "access_rate" in read and "access_unit" in read:
        out["access"] = {"rate": read["access_rate"], "unit": read["access_unit"], "billed_on": "water_bill"}
    if "usage_rate" in read and "usage_rate_2" in read and "step_limit_kl_per_day" in read:
        out["usage"] = {"steps": [{"up_to_kl": read["step_limit_kl_per_day"], "rate": read["usage_rate"]},
                                  {"rate": read["usage_rate_2"]}], "reset": "day"}
    elif "usage_rate" in read:
        out["usage"] = {"rate": read["usage_rate"]}
    if "sewerage_rate" in read and "sewerage_unit" in read:
        out["charges"] = [{"name": "Sewerage", "kind": "sewerage", "rate": read["sewerage_rate"],
                           "unit": read["sewerage_unit"], "billed_on": "water_bill"}]
    if "meter_mm" in read:
        out["meter_mm"] = read["meter_mm"]
    if sewered is not None:
        out["sewered"] = sewered
    return out


def plan_figures(plan: dict[str, Any]) -> dict[str, Any]:
    """A library plan's own prices as the form's figures (to report them as still right, or start a correction)."""
    out: dict[str, Any] = {}
    supply = plan.get("supply_charge") or {}
    if "rate" in supply and supply.get("unit") in UNITS:
        out["access"] = {"rate": supply["rate"], "unit": supply["unit"],
                         "billed_on": supply.get("billed_on", "water_bill")}
    periods = (plan.get("import") or {}).get("periods") or []
    if periods:
        period = periods[0]
        if period.get("tiers"):
            out["usage"] = {"steps": [{"up_to_kl": t["up_to_kl"], "rate": t["rate"]} if t.get("up_to_kl") is not None
                                      else {"rate": t["rate"]} for t in period["tiers"]],
                            "reset": period.get("tier_reset", "day")}
        elif "rate" in period:
            out["usage"] = {"rate": period["rate"]}
    charges = [{"name": c["name"], "kind": c["kind"], "rate": c["rate"], "unit": c["unit"],
                "billed_on": c.get("billed_on", "water_bill")}
               for c in plan.get("charges") or () if c.get("unit") in UNITS and not c.get("property_value")]
    if charges:
        out["charges"] = charges
    if plan.get("effective_from"):
        out["effective_from"] = plan["effective_from"]
    return out


def request_link(plan: dict[str, Any] | None, data: dict[str, Any], meter_mm: int | None = None,
                 sewered: bool | None = None, provider: str | None = None, note: str = "") -> str:
    """The plan browser's water request form, pre-filled: provider, state, price list, meter size, sewer and the
    figures (never the bill, a name, an address or the postcode: the user types the postcode on GitHub)."""
    plan = plan or {}
    query = {"template": TEMPLATE, "title": "[Water] "}
    if provider or plan.get("retailer"):
        query["provider"] = provider or plan["retailer"]
    if plan.get("region") in STATES:
        query["state"] = plan["region"]
    source = (plan.get("source") or {}).get("url")
    if isinstance(source, str) and source.startswith("https://"):
        query["price-list"] = source
    if meter_mm:
        query["meter-size"] = METER_SIZES.get(meter_mm, "50mm or larger")
    if sewered is not None:
        query["sewer"] = "Yes" if sewered else "No (septic or other)"
    if data.get("effective_from"):
        query["effective"] = data["effective_from"]
    if data:
        query["data"] = json.dumps(data, indent=1)
    if note:
        query["notes"] = note
    url = f"{ISSUE_FORM_URL}?{urlencode(query)}"
    if len(url) > MAX_URL_LENGTH:  # too long: the figures are left for the user to paste
        query.pop("data", None)
        url = f"{ISSUE_FORM_URL}?{urlencode(query)}"
    return url


def bill_days(days: dict[date, float], start: date, end: date, kl: float) -> dict[date, float]:
    """Days `start`-`end` carrying the bill's kL: the counted days scaled to it, else spread evenly."""
    return gas.scale_to_reads(days, start, end, kl)


async def async_read_bill(hass: HomeAssistant, bill: dict[str, Any], entity_id: str | None) -> dict[str, Any]:
    """Ask the user's AI Task entity for a water bill's figures (a photo or PDF, as a media item)."""
    if not hass.services.has_service("ai_task", "generate_data"):
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_ai_task")
    call: dict[str, Any] = {"task_name": "Read a water bill", "instructions": BILL_INSTRUCTIONS,
                            "structure": BILL_STRUCTURE, "attachments": [bill]}
    if entity_id:
        call["entity_id"] = entity_id
    reply = await hass.services.async_call("ai_task", "generate_data", call, blocking=True, return_response=True)
    return clean_read(dict((reply or {}).get("data") or {}))


def check_bill(start: date, end: date, today: date) -> None:
    if end < start:
        raise ValueError("the bill ends before it starts")
    if end > today:
        raise ValueError("the bill ends after today")
    if (end - start).days > 400:
        raise ValueError("a bill longer than 400 days")


def kl_of(usage_kl: float | None, start_read: float | None, end_read: float | None) -> float:
    if usage_kl is not None:
        return usage_kl
    if start_read is not None and end_read is not None:
        if end_read < start_read:
            raise ValueError("the end read is below the start read (a new meter? give the kL used)")
        return end_read - start_read
    raise ValueError("give the kL used, or both meter reads")


