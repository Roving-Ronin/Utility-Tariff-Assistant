"""Backfill from Home Assistant's long-term statistics: the bill period so far, counted again.

The energy sensors' hourly statistics (and the 5-minute ones for the last hour) are replayed through every plan
entry's meters from the start of the bill period (at most `HISTORY_DAYS` back), so capped-rate counters, each
day's figures and Active tariff's Today and Total start filled in. An hour that crosses a period boundary is shared
out by time, as any reading is (exact for boundaries on the hour). Demand charges aren't rebuilt: a peak half hour
can't be told from hourly figures. Running it again replaces what it counted, it doesn't add to it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import partial
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .active import ActiveRuntime, load_cost_key, plan_entries
from .const import CONF_CL_SENSORS, CONF_EXPORT_SENSOR, CONF_IMPORT_SENSOR, DOMAIN, STREAM_EXPORT, STREAM_IMPORT
from .engine.meter import HISTORY_DAYS
from .runtime import TariffRuntime

_LOGGER = logging.getLogger(__name__)


Change = tuple[datetime, datetime, float]  # kWh used from, to


def _changes(rows: list[dict[str, Any]]) -> list[Change]:
    return [(datetime.fromtimestamp(row["start"], UTC), datetime.fromtimestamp(row["end"], UTC), float(row["change"]))
            for row in rows if row.get("change") is not None]


async def async_statistics(
    hass: HomeAssistant, entity_ids: set[str], start: datetime
) -> dict[str, list[Change]]:
    """kWh used per hour from `start` for each sensor, then per 5 minutes after the last full hour (sensors with no
    statistics are left out). Units are converted to kWh by the recorder."""
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415  (only with the recorder)
    from homeassistant.components.recorder.statistics import statistics_during_period  # noqa: PLC0415

    recorder = get_instance(hass)
    units = {"energy": "kWh"}
    hourly = await recorder.async_add_executor_job(
        statistics_during_period, hass, start, None, entity_ids, "hour", units, {"change"})
    out = {entity_id: _changes(rows) for entity_id, rows in hourly.items() if rows}
    tail_start = max((changes[-1][1] for changes in out.values() if changes), default=start)
    recent = await recorder.async_add_executor_job(
        statistics_during_period, hass, tail_start, None, entity_ids, "5minute", units, {"change"})
    for entity_id, rows in recent.items():
        last = out[entity_id][-1][1] if out.get(entity_id) else start
        out.setdefault(entity_id, []).extend(c for c in _changes(rows) if c[0] >= last)
    return out


async def async_gas_statistics(
    hass: HomeAssistant, entity_id: str, start: datetime
) -> tuple[list[tuple[datetime, float]], str | None]:
    """The gas meter's hourly `change` from `start`, in its own unit (m³ stays m³: the heat value is applied per
    bill), and that unit."""
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415  (only with the recorder)
    from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
        get_metadata,
        statistics_during_period,
    )

    recorder = get_instance(hass)
    # The recorder's executor takes positional arguments only
    metadata = await recorder.async_add_executor_job(partial(get_metadata, hass, statistic_ids={entity_id}))
    unit = (metadata.get(entity_id) or (None, {}))[1].get("unit_of_measurement")
    rows = await recorder.async_add_executor_job(
        statistics_during_period, hass, start, None, {entity_id}, "hour", None, {"change"})
    return [(start_, change) for start_, _end, change in _changes(rows.get(entity_id) or [])], unit


def _sensors(hub: ConfigEntry) -> dict[str, str]:
    """Active tariff's energy sensors by what they count: import, export, controlled_load_<slot>."""
    sensors = {STREAM_IMPORT: hub.options.get(CONF_IMPORT_SENSOR), STREAM_EXPORT: hub.options.get(CONF_EXPORT_SENSOR)}
    sensors |= {f"controlled_load_{slot}": hub.options.get(key) for slot, key in CONF_CL_SENSORS.items()}
    return {what: entity_id for what, entity_id in sensors.items() if entity_id}


async def async_backfill(hass: HomeAssistant, hub: ConfigEntry) -> dict[str, Any]:
    """Count the bill period so far again from the statistics. Returns what was done (for the action's response)."""
    if "recorder" not in hass.config.components:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_recorder")
    active: ActiveRuntime = hub.runtime_data
    sensors = _sensors(hub)
    if not sensors:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_energy_sensors")
    today = active.today()
    # From the last bill's start, so each plan's Bill Estimate - Last Bill is filled in too (the comparison)
    last_bill = active.billing().start_for(active.bill_start() - timedelta(days=1))
    start_day = max(last_bill, today - timedelta(days=HISTORY_DAYS))
    in_use = active.plan_runtime
    start = in_use.resolver.at(start_day, 0) if in_use else datetime.combine(start_day, datetime.min.time(), UTC)
    found = await async_statistics(hass, set(sensors.values()), start.astimezone(UTC))

    runtimes = [e.runtime_data for e in plan_entries(hass)
                if e.state is ConfigEntryState.LOADED and isinstance(getattr(e, "runtime_data", None), TariffRuntime)]
    for runtime in runtimes:
        for stream, entity_id in runtime.sources.items():
            if entity_id in found:  # no statistics: its meter carries on as it was
                runtime.async_replay(stream, start, found[entity_id])

    if in_use is not None:
        days: dict[str, dict[Any, tuple[float, float]]] = {}
        for what, key in ((STREAM_IMPORT, "import_cost"), (STREAM_EXPORT, "export_compensation")):
            if sensors.get(what) in found and what in in_use.ledgers:
                days[key] = in_use.ledgers[what].day_totals()
        for slot, load_id in in_use.loads.items():
            if sensors.get(f"controlled_load_{slot}") in found and load_id in in_use.ledgers:
                days[load_cost_key(slot)] = in_use.ledgers[load_id].day_totals()
        active.async_rebuild(start_day, days)

    return {
        "from": start_day.isoformat(),
        "days": (today - start_day).days + 1,
        "kwh": {entity_id: round(sum(max(c[2], 0.0) for c in changes), 3) for entity_id, changes in found.items()},
        "no_statistics": sorted(set(sensors.values()) - set(found)),
        "plans": len(runtimes),
    }


async def async_backfill_quietly(hass: HomeAssistant, hub: ConfigEntry) -> None:
    """The backfill run when Active tariff is first set up: a missing recorder or sensor just means nothing to do."""
    try:
        result = await async_backfill(hass, hub)
    except ServiceValidationError:
        return
    except Exception:
        _LOGGER.exception("Backfill from statistics failed")
        return
    _LOGGER.info("Backfilled from statistics: %s", result)
