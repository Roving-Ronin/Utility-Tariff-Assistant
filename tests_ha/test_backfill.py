"""Backfill from Home Assistant's long-term statistics: the bill period so far, counted again."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError

from custom_components.utility_tariff_assistant.const import DOMAIN

from .conftest import EXPORT, IMPORT, SLUG

pytest.importorskip("pytest_homeassistant_custom_component")
from homeassistant.components.recorder.models import StatisticMeanType  # noqa: E402
from homeassistant.components.recorder.statistics import async_import_statistics  # noqa: E402
from pytest_homeassistant_custom_component.components.recorder.common import (  # noqa: E402
    async_wait_recording_done,
)

SYD = ZoneInfo("Australia/Sydney")
KWH = {"unit_of_measurement": "kWh", "device_class": "energy", "state_class": "total_increasing"}
SUPPLY = 2.29999
PEAK, SHOULDER = 0.45331, 0.27478


@pytest.fixture
def mock_recorder_before_hass(async_test_recorder) -> None:
    """The recorder is set up before Home Assistant in this module (its statistics are what's backfilled)."""




def syd(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=SYD)


def num(hass, entity_id: str) -> float:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return float(state.state)


def import_hours(hass, entity_id: str, hours: dict[str, float], first: str, last: str) -> None:
    """Hourly statistics for a sensor from `first` to `last` (Sydney time): kWh used in the hours given, 0 in the rest."""
    rows, total, moment = [], 0.0, syd(first)  # a sum starts at 0 with the first statistics
    while moment <= syd(last):
        total += hours.get(moment.strftime("%Y-%m-%d %H:%M"), 0.0)
        rows.append({"start": moment, "state": total, "sum": total})
        moment += timedelta(hours=1)
    async_import_statistics(hass, {
        "has_mean": False, "has_sum": True, "mean_type": StatisticMeanType.NONE, "name": None,
        "source": "recorder", "statistic_id": entity_id, "unit_of_measurement": "kWh", "unit_class": "energy",
    }, rows)


async def test_backfill_fills_in_the_bill_period(recorder_mock, hass, sydney, entry, hub, freezer):
    """Billing day 15: the bill started 15 Oct. Statistics hold 1 kWh at peak on 20 Oct and an hour on 3 Nov that's
    half shoulder (14:30-15:00) and half peak; today (4 Nov) 2 kWh at peak."""
    freezer.move_to(syd("2026-11-04 16:30"))
    import_hours(hass, IMPORT, {"2026-10-20 18:00": 1.0, "2026-11-03 14:00": 0.0, "2026-11-04 15:00": 2.0},
                 "2026-10-15 00:00", "2026-11-04 15:00")
    import_hours(hass, EXPORT, {"2026-11-03 12:00": 5.0}, "2026-10-15 00:00", "2026-11-04 15:00")
    await async_wait_recording_done(hass)
    hass.states.async_set(IMPORT, "1003.0", KWH)
    hass.states.async_set(EXPORT, "1005.0", KWH)
    for item in (entry, hub):
        if item.state is not ConfigEntryState.LOADED:
            assert await hass.config_entries.async_setup(item.entry_id)
    await hass.async_block_till_done()
    assert num(hass, f"sensor.{SLUG}_import_free_used") == 0  # nothing counted yet

    result = await hass.services.async_call(DOMAIN, "backfill", {}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert result["from"] == "2026-09-15" and result["days"] == 51  # from the last bill's start
    assert result["kwh"][IMPORT] == pytest.approx(3.0) and result["no_statistics"] == []
    # The plan's meters are replayed: the Free cap counts nothing (no free-window import), and the ledger has the kWh
    runtime = entry.runtime_data
    assert runtime.ledgers["import"].total_kwh == pytest.approx(3.0, abs=1e-6)

    # Counting carries on from the live sensor; running it again replaces, doesn't add
    freezer.move_to(syd("2026-11-04 17:00"))
    hass.states.async_set(IMPORT, "1004.0", KWH)
    await hass.async_block_till_done()
    assert runtime.ledgers["import"].total_kwh == pytest.approx(4.0, abs=1e-6)
    await hass.services.async_call(DOMAIN, "backfill", {}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert entry.runtime_data.ledgers["import"].total_kwh == pytest.approx(3.0, abs=1e-6)
    assert num(hass, f"sensor.{SLUG}_import_free_used") == 0

async def test_backfill_needs_the_recorder(hass, sydney, entry, hub, freezer):
    freezer.move_to(syd("2026-11-04 16:30"))
    hass.states.async_set(IMPORT, "1000.0", KWH)
    for item in (entry, hub):
        if item.state is not ConfigEntryState.LOADED:
            assert await hass.config_entries.async_setup(item.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "backfill", {}, blocking=True, return_response=True)
