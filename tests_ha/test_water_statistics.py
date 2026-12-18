"""The Water bill's make-up (v1.5.1): what its totals include, a change recounting every bill, and its recorded
statistics rewritten to match."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.utility_tariff_assistant.const import (
    CONF_WATER_BILL_INCLUDES,
    DOMAIN,
)
from custom_components.utility_tariff_assistant.water_statistics import deltas, signed_kinds

from .test_water import LITRES, METER, _hub, _num, _plan, SYDNEY_FILE  # noqa: F401  (fixtures below)
from .test_water import goulburn, water_entry  # noqa: F401  (pytest fixtures)

pytest.importorskip("pytest_homeassistant_custom_component")
from homeassistant.components.recorder import get_instance  # noqa: E402
from homeassistant.components.recorder.models import StatisticMeanType  # noqa: E402
from homeassistant.components.recorder.statistics import (  # noqa: E402
    async_import_statistics,
    statistics_during_period,
)
from pytest_homeassistant_custom_component.common import async_fire_time_changed  # noqa: E402
from pytest_homeassistant_custom_component.components.recorder.common import (  # noqa: E402
    async_wait_recording_done,
)

SYD = ZoneInfo("Australia/Sydney")
FIXED_DAY = (221 + 864) / 365  # Goulburn, 20 mm on sewer: water access + sewerage a day
ACCESS_DAY = 221 / 365


@pytest.fixture
def mock_recorder_before_hass(async_test_recorder) -> None:
    """The recorder is set up before Home Assistant in this module (its statistics are rewritten)."""


def syd(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=SYD)


def test_signed_kinds():
    assert signed_kinds("usage", "sewerage") == {"water": 1, "sewerage": 1}
    assert signed_kinds("all", "access") == {"sewerage": -1, "drainage": -1, "other": -1}
    assert signed_kinds("sewerage", "sewerage") == {}
    assert deltas({date(2026, 12, 1): {"water": 2.0, "sewerage": 3.0}}, {"sewerage": -1}) == {date(2026, 12, 1): -3.0}


async def _start(hass, freezer, entry) -> None:
    freezer.move_to(syd("2026-12-01 09:00"))
    hass.states.async_set(METER, "100000", LITRES)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.move_to(syd("2026-12-03 10:00"))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def test_the_bill_follows_its_make_up(hass, sydney, freezer, water_entry, goulburn):  # noqa: F811
    hub = _hub(hass, water_entry, **{CONF_WATER_BILL_INCLUDES: "usage"})
    await _start(hass, freezer, water_entry)
    hass.states.async_set(METER, "103000", LITRES)
    await hass.async_block_till_done()
    usage = _num(hass, "sensor.uta_water_usage_cost_total")
    assert _num(hass, "sensor.uta_water_bill_total") == pytest.approx(usage, abs=1e-4)  # usage only
    # + water access: Goulburn's access charge, not its sewerage
    hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_WATER_BILL_INCLUDES: "access"})
    await hass.async_block_till_done()
    assert _num(hass, "sensor.uta_water_bill_total") == pytest.approx(usage + 3 * ACCESS_DAY, abs=1e-3)
    assert _num(hass, "sensor.uta_water_fixed_charges_total") == pytest.approx(3 * FIXED_DAY, abs=1e-3)  # unchanged


async def test_the_default_leaves_out_drainage(hass, sydney, freezer):
    """Usage, access and sewerage by default; Sydney Water's stormwater (drainage) only with Everything."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: PLC0415

    from custom_components.utility_tariff_assistant.const import (  # noqa: PLC0415
        CONF_KIND,
        CONF_PLAN,
        CONF_PLAN_SOURCE,
        CONF_SLUG,
        CONF_SOURCE,
        CONF_WATER_METER_MM,
        KIND_PLAN,
        SOURCE_PASTE,
    )

    entry = MockConfigEntry(domain=DOMAIN, version=2, title="Sydney Water - Residential",
                            data={CONF_KIND: KIND_PLAN, CONF_SLUG: "uta_sydneywater_residential"},
                            options={CONF_PLAN: _plan(SYDNEY_FILE), CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}})
    entry.add_to_hass(hass)
    hub = _hub(hass, entry, **{CONF_WATER_METER_MM: None})
    await _start(hass, freezer, entry)
    stormwater = 30.26 / 92
    fixed = _num(hass, "sensor.uta_water_fixed_charges_total")
    assert _num(hass, "sensor.uta_water_bill_total") == pytest.approx(fixed - 3 * stormwater, abs=1e-3)
    hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_WATER_BILL_INCLUDES: "all"})
    await hass.async_block_till_done()
    assert _num(hass, "sensor.uta_water_bill_total") == pytest.approx(fixed, abs=1e-3)


async def test_a_change_rewrites_the_recorded_statistics(recorder_mock, hass, sydney, freezer, water_entry):  # noqa: F811
    """Usage only, then + access + sewerage: every hourly row moves by the fixed charges up to its day, so the
    history matches (no jump); the lifetime and this bill's totals alike."""
    hub = _hub(hass, water_entry, **{CONF_WATER_BILL_INCLUDES: "usage"})
    await _start(hass, freezer, water_entry)
    rows, moment = [], syd("2026-12-01 00:00")
    while moment <= syd("2026-12-03 08:00"):
        rows.append({"start": moment, "state": 1.0, "sum": 1.0})  # what usage alone recorded (flat, for the test)
        moment += timedelta(hours=1)
    for key in ("lifetime", "total"):
        async_import_statistics(hass, {
            "has_mean": False, "has_sum": True, "mean_type": StatisticMeanType.NONE, "name": None,
            "source": "recorder", "statistic_id": f"sensor.uta_water_bill_{key}", "unit_of_measurement": "AUD",
            "unit_class": None,
        }, rows)
    await async_wait_recording_done(hass)

    hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_WATER_BILL_INCLUDES: "sewerage"})
    await hass.async_block_till_done()
    runtime = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.entry_id == hub.entry_id).runtime_data.water
    assert await runtime.rewrite == 2 * len(rows)
    await async_wait_recording_done(hass)

    stats = await get_instance(hass).async_add_executor_job(
        statistics_during_period, hass, syd("2026-12-01 00:00"), None,
        {"sensor.uta_water_bill_lifetime", "sensor.uta_water_bill_total"}, "hour", None, {"state", "sum"})
    by_hour = {key: {datetime.fromtimestamp(r["start"], SYD).strftime("%d %H"): r
                     for r in stats[f"sensor.uta_water_bill_{key}"]} for key in ("lifetime", "total")}
    assert by_hour["lifetime"]["01 05"]["sum"] == pytest.approx(1.0 + FIXED_DAY, abs=1e-4)  # 1 December's
    assert by_hour["lifetime"]["03 05"]["sum"] == pytest.approx(1.0 + 3 * FIXED_DAY, abs=1e-4)  # three days'
    assert by_hour["lifetime"]["03 05"]["state"] == pytest.approx(1.0 + 3 * FIXED_DAY, abs=1e-4)
    assert by_hour["total"]["02 05"]["state"] == pytest.approx(1.0 + 2 * FIXED_DAY, abs=1e-4)  # this bill (1 Dec on)
    # Nothing changes when the make-up is set again to the same
    hass.config_entries.async_update_entry(hub, options={**hub.options, "water_billing_day": 2})
    await hass.async_block_till_done()
    runtime = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.entry_id == hub.entry_id).runtime_data.water
    assert runtime.rewrite is None


async def test_enter_gas_bill_with_the_recorder(recorder_mock, hass, sydney, freezer):
    """Enter gas bill reads the gas meter's statistics first: with the recorder running (every real install), that
    read must work (v1.4.0 passed a keyword the recorder's executor doesn't take)."""
    import json  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: PLC0415

    from custom_components.utility_tariff_assistant.const import (  # noqa: PLC0415
        ACTIVE_TITLE,
        ACTIVE_UNIQUE_ID,
        CONF_GAS_ACTIVE_ENTRY,
        CONF_GAS_SENSOR,
        CONF_KIND,
        CONF_PLAN,
        CONF_PLAN_SOURCE,
        CONF_SLUG,
        CONF_SOURCE,
        KIND_ACTIVE,
        KIND_PLAN,
        SOURCE_PASTE,
    )

    plan = json.loads((Path(__file__).resolve().parent.parent / "plans/AU/Gas/NSW/AGL"
                       / "AGL-ResidentialSeniors-NSW-JemenaCountryNetwork-20261110.json").read_text())
    entry = MockConfigEntry(domain=DOMAIN, version=2, title="AGL - Residential Seniors",
                            data={CONF_KIND: KIND_PLAN, CONF_SLUG: "uta_agl_residentialseniors"},
                            options={CONF_PLAN: plan, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}})
    entry.add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, version=2, title=ACTIVE_TITLE, unique_id=ACTIVE_UNIQUE_ID,
                    data={CONF_KIND: KIND_ACTIVE},
                    options={CONF_GAS_ACTIVE_ENTRY: entry.entry_id, CONF_GAS_SENSOR: "sensor.gas_meter",
                             "gas_billing_mode": "reads", "gas_billing_starts": ["2026-11-01"]}).add_to_hass(hass)
    freezer.move_to(syd("2026-12-05 10:00"))
    hass.states.async_set("sensor.gas_meter", "100", {"unit_of_measurement": "m³", "device_class": "gas",
                                                      "state_class": "total_increasing"})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.services.async_call(
        DOMAIN, "enter_gas_bill", {"start": "2026-11-01", "end": "2026-11-30", "heating_value": 38.66,
                                   "correction": 0.9708}, blocking=True, return_response=True)
    assert result["start"] == "2026-11-01" and result["end"] == "2026-11-30"
