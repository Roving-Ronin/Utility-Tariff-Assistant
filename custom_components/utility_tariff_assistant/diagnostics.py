"""Diagnostics: the plan and the counting state (plan entries), or the plan in use and totals (Active tariff)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from . import TariffConfigEntry
from .active import ActiveRuntime
from .const import CONF_PLAN, CONF_POSTCODE

REDACT = {CONF_POSTCODE}  # where the user lives


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: TariffConfigEntry
) -> dict[str, Any]:
    runtime = entry.runtime_data
    if isinstance(runtime, ActiveRuntime):
        return {
            "data": dict(entry.data),
            "options": async_redact_data(dict(entry.options), REDACT),
            "active_plan": runtime.active_entry.title if runtime.active_entry else None,
            "totals": runtime.totals,
            "days_counted": runtime.days_counted,
        }
    options = async_redact_data({k: v for k, v in entry.options.items() if k != CONF_PLAN}, REDACT)
    return {
        "data": dict(entry.data),
        "options": options,
        "plan": entry.options.get(CONF_PLAN),
        "sources": runtime.sources,
        "controlled_load_slots": runtime.loads,
        "source_ok": runtime.source_ok,
        "ledgers": {s: ledger.to_dict() for s, ledger in runtime.ledgers.items()},
        "demand": {c: meter.to_dict() for c, meter in runtime.demand.items()},
    }
