"""Backfill from Home Assistant's long-term statistics: the bill period so far, counted again."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError

from custom_components.utility_tariff_assistant import sensor as sensor_module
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


@pytest.fixture(autouse=True)
def write_totals_at_once(monkeypatch):
    monkeypatch.setattr(sensor_module, "TOTAL_WRITE_INTERVAL", 0.0)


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
    assert num(hass, "sensor.uta_grid_import_cost_total") == 0  # nothing counted yet

    result = await hass.services.async_call(DOMAIN, "backfill", {}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert result["from"] == "2026-09-15" and result["days"] == 51  # from the last bill's start (the comparison)
    assert result["kwh"][IMPORT] == pytest.approx(3.0) and result["no_statistics"] == []

    assert num(hass, "sensor.uta_grid_import_cost_today") == pytest.approx(2 * PEAK, abs=1e-4)
    assert num(hass, "sensor.uta_grid_import_cost_total") == pytest.approx(3 * PEAK, abs=1e-4)
    assert num(hass, "sensor.uta_grid_import_cost_lifetime") == pytest.approx(3 * PEAK, abs=1e-4)
    # The comparison: this bill so far and the last bill (15 Sep - 14 Oct: supply only), complete from the backfill
    estimate = hass.states.get(f"sensor.{SLUG}_bill_estimate_total")
    assert float(estimate.state) == pytest.approx(21 * SUPPLY + 3 * PEAK - estimate.attributes["feed_in"], abs=0.01)
    assert estimate.attributes["complete"] is True and estimate.attributes["start"] == "2026-10-15"
    last = hass.states.get(f"sensor.{SLUG}_bill_estimate_last_bill")
    assert float(last.state) == pytest.approx(30 * SUPPLY, abs=0.01) and last.attributes["days"] == 30
    cheapest = hass.states.get("sensor.uta_grid_cheapest_plan")
    assert cheapest.state == "CovaU - SolarMax TOU"
    assert cheapest.attributes["plans"][0]["in_use"] is True
    assert num(hass, "sensor.uta_grid_supply_charge_total") == pytest.approx(21 * SUPPLY)
    assert num(hass, "sensor.uta_grid_supply_charge_today") == pytest.approx(SUPPLY)
    lifetime = hass.states.get("sensor.uta_grid_supply_charge_lifetime")
    assert lifetime.attributes["days_counted"] == 51
    assert float(lifetime.state) == pytest.approx(51 * SUPPLY)
    # Feed-in on 3 Nov at the Super FiT's off-hours rate: counted, not today
    assert num(hass, "sensor.uta_grid_export_compensation_today") == 0
    assert num(hass, "sensor.uta_grid_export_compensation_total") > 0

    # Counting carries on from the live sensor; running it again replaces, doesn't add
    freezer.move_to(syd("2026-11-04 17:00"))
    hass.states.async_set(IMPORT, "1004.0", KWH)
    await hass.async_block_till_done()
    assert num(hass, "sensor.uta_grid_import_cost_today") == pytest.approx(3 * PEAK, abs=1e-4)
    await hass.services.async_call(DOMAIN, "backfill", {}, blocking=True, return_response=True)
    await hass.async_block_till_done()
    assert num(hass, "sensor.uta_grid_supply_charge_total") == pytest.approx(21 * SUPPLY)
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
