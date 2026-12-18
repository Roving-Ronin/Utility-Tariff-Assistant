"""Rewrite the Water bill totals' recorded statistics when what the bill includes changes (maintainer 2026-12-11).

The Water bill total can be the Energy dashboard's water cost ("an entity tracking the total costs"). Changing its
make-up (usage only, + water access, + sewerage, everything) changes every figure it has shown, so the history is
rewritten to match rather than showing one big jump: each hourly row's state and sum move by the fixed charges of the
kinds added (or less those taken out) up to that hour, from each day's amounts (`WaterRuntime.fixed_by_day`).

Long-term (hourly) statistics only: the recorder keeps 5-minute ones for about ten days and they can't be imported,
so the last days' finest graph keeps the old make-up until they age out. Needs the recorder; without it, nothing.
"""

from __future__ import annotations

from datetime import date, timedelta
from functools import partial
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import WATER_BILL_INCLUDES, WATER_UNIQUE_ID

_LOGGER = logging.getLogger(__name__)
PERIODS = ("today", "total", "lifetime")


def signed_kinds(before: str, after: str) -> dict[str, int]:
    """+1 for each kind of fixed charge the bill now includes and didn't, -1 for each it no longer does."""
    old, new = set(WATER_BILL_INCLUDES[before]), set(WATER_BILL_INCLUDES[after])
    return {**dict.fromkeys(new - old, 1), **dict.fromkeys(old - new, -1)}


def deltas(by_day: dict[date, dict[str, float]], signs: dict[str, int]) -> dict[date, float]:
    """Each day's change in the Water bill from the make-up change."""
    return {day: sum(amount * signs.get(kind, 0) for kind, amount in kinds.items()) for day, kinds in by_day.items()}


def period_start(period: str, day: date, runtime: Any) -> date | None:
    """Where a total's figure starts counting for a day (None: lifetime, from the first day)."""
    if period == "today":
        return day
    if period == "total":
        return runtime.billing().start_for(day)
    return None


async def async_rewrite_bill_statistics(hass: HomeAssistant, runtime: Any, before: str, after: str) -> int:
    """Rewrite the Water bill totals' hourly statistics for a make-up change from `before` to `after`. Returns the
    rows rewritten (0 without the recorder, or with nothing recorded yet)."""
    signs = signed_kinds(before, after)
    if not signs or "recorder" not in hass.config.components or runtime.plan_runtime is None:
        return 0
    from homeassistant.components.recorder import get_instance  # noqa: PLC0415  (only with the recorder)
    from homeassistant.components.recorder.statistics import (  # noqa: PLC0415
        async_import_statistics,
        get_metadata,
        statistics_during_period,
    )

    today = dt_util.now().date()
    daily = deltas(runtime.fixed_by_day(today), signs)
    if not any(daily.values()):
        return 0
    days = sorted(daily)
    registry = er.async_get(hass)
    recorder = get_instance(hass)
    written = 0
    for period in PERIODS:
        entity_id = registry.async_get_entity_id("sensor", "utility_tariff_assistant", f"{WATER_UNIQUE_ID}_bill_{period}")
        if entity_id is None:
            continue
        found = await recorder.async_add_executor_job(partial(get_metadata, hass, statistic_ids={entity_id}))
        metadata = found.get(entity_id)
        if metadata is None:
            continue
        start = dt_util.as_utc(dt_util.start_of_local_day(days[0]))
        rows = (await recorder.async_add_executor_job(
            statistics_during_period, hass, start, None, {entity_id}, "hour", None, {"state", "sum"})).get(entity_id)
        if not rows:
            continue
        new_rows = []
        for row in rows:
            moment = dt_util.utc_from_timestamp(row["start"]) if isinstance(row["start"], (int, float)) else row["start"]
            day = dt_util.as_local(moment + timedelta(minutes=59)).date()  # the hour's last state is that day's
            begin = period_start(period, day, runtime)
            cumulative = sum(v for d, v in daily.items() if d <= day)
            in_period = sum(v for d, v in daily.items() if d <= day and (begin is None or d >= begin))
            new_rows.append({"start": moment, "state": (row.get("state") or 0.0) + in_period,
                             "sum": (row.get("sum") or 0.0) + cumulative})
        async_import_statistics(hass, metadata[1], new_rows)
        written += len(new_rows)
    _LOGGER.info("Water bill now includes %s (was %s): %d hourly statistics rows rewritten", after, before, written)
    return written
