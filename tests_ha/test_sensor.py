"""Plan entries and Active tariff through real Home Assistant state changes."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.utility_tariff_assistant.const import (
    CONF_ACTIVE_ENTRY,
    CONF_KIND,
    CONF_PLAN,
    CONF_PLAN_SOURCE,
    CONF_SLUG,
    CONF_SOURCE,
    DOMAIN,
    KIND_ACTIVE,
    KIND_PLAN,
    SOURCE_PASTE,
)


from .conftest import EXPORT, IMPORT, SLUG

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import (  # noqa: E402
    MockConfigEntry,
    async_fire_time_changed,
)

SYD = ZoneInfo("Australia/Sydney")


KWH = {"unit_of_measurement": "kWh", "device_class": "energy", "state_class": "total_increasing"}


def syd(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=SYD)


def num(hass, entity_id: str) -> float:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return float(state.state)


def own_name(hass, entity_id: str) -> str | None:
    """The name the integration gives an Active tariff entity. Home Assistant 2026.10+ shows it after the device name
    ("Active Tariff Grid - Import Price"), and users can change that display, so tests check this instead."""
    return er.async_get(hass).async_get(entity_id).original_name


async def _setup(hass, freezer, when: str, *entries) -> None:
    freezer.move_to(syd(when))
    hass.states.async_set(IMPORT, "1000.0", KWH)
    hass.states.async_set(EXPORT, "500.0", KWH)
    for entry in entries:
        if entry.state is not ConfigEntryState.LOADED:
            assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _at(hass, freezer, when: str, **readings: str) -> None:
    freezer.move_to(syd(when))
    if "imp" in readings:
        hass.states.async_set(IMPORT, readings["imp"], KWH)
    if "exp" in readings:
        hass.states.async_set(EXPORT, readings["exp"], KWH)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def flat_plan(plan_data: dict, rate: float, feed_in: float, supply: float) -> dict:
    plan = json.loads(json.dumps(plan_data))
    plan.update(retailer="Flat Co", plan="Residential Flat", plan_id="FLT1000001MRE1")
    plan["supply_charge"] = {"rate": supply, "unit": "per_day"}
    plan["import"] = {"periods": [{"id": "anytime", "name": "Anytime", "rate": rate, "default": True}]}
    plan["export"] = {"periods": [{"id": "feed_in", "name": "Feed-in", "rate": feed_in, "default": True}]}
    return plan


@pytest.fixture
def flat_entry(hass, plan_data) -> MockConfigEntry:
    plan = flat_plan(plan_data, 0.30, 0.04, 1.0)
    entry = MockConfigEntry(
        domain=DOMAIN, version=2, title="Flat Co - Flat",
        data={CONF_KIND: KIND_PLAN, CONF_SLUG: "uta_flatco_flat"},
        options={CONF_PLAN: plan, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}},
    )
    entry.add_to_hass(hass)
    return entry


async def test_plan_price_sensors(hass, sydney, entry, hub, freezer):
    await _setup(hass, freezer, "2026-11-04 16:00", entry, hub)
    assert entry.state is ConfigEntryState.LOADED
    price = hass.states.get(f"sensor.{SLUG}_import_price")
    assert float(price.state) == pytest.approx(0.45331)
    attributes = price.attributes
    assert attributes["unit_of_measurement"] == "AUD/kWh"
    assert attributes["period"] == "peak" and attributes["period_name"] == "Peak"
    assert attributes["start_time"] == syd("2026-11-04 15:00").isoformat()
    assert attributes["end_time"] == syd("2026-11-04 21:00").isoformat()
    assert attributes["interpolation_mode"] == "previous"  # HAEO reads steps, not ramps
    assert attributes["forecast"][0] == {"time": syd("2026-11-04 16:00").isoformat(), "value": pytest.approx(0.45331)}
    assert len(attributes["forecasts"]) == 144  # Amber layout, 30-min slots, 72 h
    assert attributes["forecasts"][0]["start_time"] == syd("2026-11-04 16:00").isoformat()
    assert attributes["plan_id"] == "COV1117612MRE3"
    assert attributes["friendly_name"] == "CovaU - SolarMax TOU Import Price"  # Title Case names
    assert hass.states.get(f"sensor.{SLUG}_export_super_used").attributes["friendly_name"] == (
        "CovaU - SolarMax TOU Export Super FiT Used"
    )
    assert own_name(hass, "sensor.uta_grid_supply_charge_rate") is not None
    assert num(hass, f"sensor.{SLUG}_export_price") == pytest.approx(0.05)
    # Meters, period and bill sensors are gone
    assert hass.states.get(f"sensor.{SLUG}_import_peak_energy_today") is None
    assert num(hass, f"sensor.{SLUG}_supply_charge") == pytest.approx(2.29999)  # the plan's daily supply charge
    # 2 energy sources + the plan's 2 prices, 2 capped-rate "used" sensors (Free, Super FiT) and supply charge +
    # Active tariff's 2 prices and supply charge rate. No totals, bill estimates or Cheapest Plan (Utility Bill
    # Assistant's since stage 5)
    assert len(hass.states.async_entity_ids("sensor")) == 2 + 5 + 3
    assert hass.states.get("sensor.uta_grid_import_cost_lifetime") is None
    assert hass.states.get(f"sensor.{SLUG}_bill_estimate_total") is None


async def test_grid_sensors_follow_the_active_plan(hass, sydney, entry, hub, flat_entry, freezer):
    await _setup(hass, freezer, "2026-11-04 16:00", entry, flat_entry, hub)
    grid = hass.states.get("sensor.uta_grid_import_price")
    assert float(grid.state) == pytest.approx(0.45331)
    assert grid.attributes["active_plan"] == "CovaU - SolarMax TOU"
    assert own_name(hass, "sensor.uta_grid_import_price") == "Grid - Import Price"
    assert grid.attributes["source_entity"] == f"sensor.{SLUG}_import_price"
    assert grid.attributes["forecast"] == hass.states.get(f"sensor.{SLUG}_import_price").attributes["forecast"]
    assert num(hass, "sensor.uta_grid_export_price") == pytest.approx(0.05)
    assert hass.states.get("sensor.uta_grid_supply_charge") is None  # the rate is on each plan
    # ...and the plan in use's rate is on Active tariff, following it
    rate = hass.states.get("sensor.uta_grid_supply_charge_rate")
    assert float(rate.state) == pytest.approx(2.29999)
    assert rate.attributes["active_plan"] == "CovaU - SolarMax TOU"
    assert rate.attributes["unit_of_measurement"] == "AUD/d"
    assert own_name(hass, "sensor.uta_grid_supply_charge_rate") == "Supply Charge Rate"

    select = hass.states.get("select.uta_grid_active_tariff_plan")
    assert select.state == "CovaU - SolarMax TOU"
    assert own_name(hass, "select.uta_grid_active_tariff_plan") == "Plan"
    assert select.attributes["options"] == ["CovaU - SolarMax TOU", "Flat Co - Flat"]
    await hass.services.async_call(
        "select", "select_option", {"entity_id": "select.uta_grid_active_tariff_plan", "option": "Flat Co - Flat"}, blocking=True
    )
    await hass.async_block_till_done()
    assert num(hass, "sensor.uta_grid_import_price") == pytest.approx(0.30)
    assert num(hass, "sensor.uta_grid_export_price") == pytest.approx(0.04)
    assert num(hass, "sensor.uta_grid_supply_charge_rate") == pytest.approx(
        num(hass, "sensor.uta_flatco_flat_supply_charge"))
    assert hass.states.get("sensor.uta_grid_supply_charge_rate").attributes["active_plan"] == "Flat Co - Flat"
    assert hass.states.get("sensor.uta_grid_import_price").attributes["source_entity"] == (
        "sensor.uta_flatco_flat_import_price"
    )

    # The action, by plan entry
    await hass.services.async_call(DOMAIN, "set_active_plan", {"config_entry": entry.entry_id}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("select.uta_grid_active_tariff_plan").state == "CovaU - SolarMax TOU"
    assert num(hass, "sensor.uta_grid_import_price") == pytest.approx(0.45331)


def slots(hass, entity_id: str) -> int:
    return len(hass.states.get(entity_id).attributes["forecasts"])


async def test_forecast_length_follows_the_plan_in_use(hass, sydney, entry, flat_entry, hub, freezer):
    """The plan in use forecasts as far ahead as Active tariff's forecast_days (default 3 days), the other plans a
    day; switching plans or changing the option rebuilds them without a reload (maintainer 2026-12-24)."""
    await _setup(hass, freezer, "2026-11-04 16:00", entry, flat_entry, hub)
    assert slots(hass, f"sensor.{SLUG}_import_price") == 144  # in use: 72 hours
    assert slots(hass, "sensor.uta_grid_import_price") == 144
    assert slots(hass, "sensor.uta_flatco_flat_import_price") == 48  # not in use: 24 hours
    assert slots(hass, "sensor.uta_flatco_flat_export_price") == 48
    last = hass.states.get(f"sensor.{SLUG}_import_price").attributes["forecast"][-1]["time"]
    assert last == syd("2026-11-07 16:00").isoformat()

    hass.config_entries.async_update_entry(hub, options={**hub.options, "forecast_days": 7})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert slots(hass, f"sensor.{SLUG}_import_price") == 336
    assert slots(hass, f"sensor.{SLUG}_export_price") == 336
    assert slots(hass, "sensor.uta_grid_export_price") == 336
    assert slots(hass, "sensor.uta_flatco_flat_import_price") == 48

    await hass.services.async_call(DOMAIN, "set_active_plan", {"config_entry": flat_entry.entry_id}, blocking=True)
    await hass.async_block_till_done()
    assert slots(hass, "sensor.uta_flatco_flat_import_price") == 336
    assert slots(hass, "sensor.uta_grid_import_price") == 336
    assert slots(hass, f"sensor.{SLUG}_import_price") == 48

    hass.config_entries.async_update_entry(hub, options={**hub.options, "forecast_days": 1})
    await hass.async_block_till_done()
    assert slots(hass, "sensor.uta_grid_import_price") == 48
    # A tick keeps the length
    await _at(hass, freezer, "2026-11-04 16:30")
    assert slots(hass, "sensor.uta_grid_import_price") == 48
    assert slots(hass, f"sensor.{SLUG}_import_price") == 48


async def test_free_cap_moves_price_and_used_sensor(hass, sydney, entry, hub, freezer):
    await _setup(hass, freezer, "2026-11-04 11:00", entry, hub)
    assert num(hass, "sensor.uta_grid_import_price") == pytest.approx(0.0)
    used = hass.states.get(f"sensor.{SLUG}_import_free_used")
    assert float(used.state) == 0.0
    assert used.attributes["cap_kwh"] == 50 and used.attributes["resets"] == "day"
    assert used.attributes["over_cap_rate_from"] == "shoulder"
    await _at(hass, freezer, "2026-11-04 12:00", imp="1055.0")
    assert num(hass, "sensor.uta_grid_import_price") == pytest.approx(0.27478)
    used = hass.states.get(f"sensor.{SLUG}_import_free_used")
    assert float(used.state) == pytest.approx(55.0)
    assert used.attributes["remaining_kwh"] == 0
    assert hass.states.get(f"sensor.{SLUG}_export_super_used").attributes["cap_kwh"] == 30


async def test_removing_the_active_plan_leaves_no_plan(hass, sydney, entry, hub, flat_entry, freezer):
    await _setup(hass, freezer, "2026-11-04 16:00", entry, flat_entry, hub)
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert hub.options[CONF_ACTIVE_ENTRY] is None  # never switched to another plan on its own
    assert hass.states.get("sensor.uta_grid_import_price").state == "unavailable"
    assert hass.states.get("select.uta_grid_active_tariff_plan").state == "No active plan"
    assert ir.async_get(hass).async_get_issue(DOMAIN, "no_active_plan")
    hub.runtime_data.async_set_active(flat_entry.entry_id)
    await hass.async_block_till_done()
    assert num(hass, "sensor.uta_grid_import_price") == pytest.approx(0.30)
    assert not ir.async_get(hass).async_get_issue(DOMAIN, "no_active_plan")


async def test_no_files_in_the_config_folder(hass, sydney, entry, hub, freezer):
    """Plans live in their config entries: nothing is written under the config folder (v2.0.0b13)."""
    await _setup(hass, freezer, "2026-11-04 16:00", entry, hub)
    assert not (Path(hass.config.config_dir) / "utility_tariff_assistant").exists()


async def test_version_1_entry_moves_to_active_tariff(hass, sydney, legacy_entry, freezer):
    registry = er.async_get(hass)
    # Entities the old version made: a meter (retired) and the price sensor (renamed)
    registry.async_get_or_create("sensor", DOMAIN, f"{legacy_entry.entry_id}_import_peak_energy_day",
                                 config_entry=legacy_entry, suggested_object_id="electricity_import_peak_energy_today")
    registry.async_get_or_create("sensor", DOMAIN, f"{legacy_entry.entry_id}_import_price",
                                 config_entry=legacy_entry, suggested_object_id="electricity_import_price")
    await _setup(hass, freezer, "2026-11-04 16:00", legacy_entry)
    await hass.async_block_till_done()
    assert legacy_entry.version == 2
    assert legacy_entry.data == {CONF_KIND: KIND_PLAN, CONF_SLUG: SLUG}
    assert registry.async_get("sensor.electricity_import_peak_energy_today") is None
    assert registry.async_get("sensor.electricity_import_price") is None
    assert num(hass, f"sensor.{SLUG}_import_price") == pytest.approx(0.45331)
    hub = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get(CONF_KIND) == KIND_ACTIVE)
    assert hub.options[CONF_ACTIVE_ENTRY] == legacy_entry.entry_id
    assert hub.options["import_sensor"] == IMPORT  # taken from the old entry
    assert num(hass, "sensor.uta_grid_import_price") == pytest.approx(0.45331)


async def test_plan_loads_off_event_loop(hass, sydney, entry, hub, freezer, monkeypatch):
    """Validation, time zone and holiday loading read files: never on the loop.

    (HA's blocking-call detector doesn't fire in this test harness, so check the thread directly.)
    """
    import threading

    from custom_components import utility_tariff_assistant as integration

    threads = []
    real = integration.check_plan

    def spy(plan):
        threads.append(threading.current_thread())
        return real(plan)

    monkeypatch.setattr(integration, "check_plan", spy)
    await _setup(hass, freezer, "2026-11-04 16:00", entry, hub)
    assert threads
    assert threading.main_thread() not in threads


async def test_unload(hass, sydney, entry, hub, freezer):
    await _setup(hass, freezer, "2026-11-04 16:00", entry, hub)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert hass.states.get("sensor.uta_grid_import_price").state == "unavailable"


async def test_diagnostics(hass, sydney, entry, hub, freezer):
    from custom_components.utility_tariff_assistant.diagnostics import async_get_config_entry_diagnostics

    hass.config_entries.async_update_entry(hub, options={**hub.options, "postcode": "2580"})
    await _setup(hass, freezer, "2026-11-04 16:00", entry, hub)
    plan = await async_get_config_entry_diagnostics(hass, entry)
    assert plan["plan"]["plan_id"] == "COV1117612MRE3" and set(plan["ledgers"]) == {"import", "export"}
    active = await async_get_config_entry_diagnostics(hass, hub)
    assert active["active_plan"] == "CovaU - SolarMax TOU" and "totals" not in active
    assert active["options"]["postcode"] == "**REDACTED**"  # where the user lives


async def test_scheduled_plan_switch(hass, sydney, entry, hub, flat_entry, freezer):
    await _setup(hass, freezer, "2026-11-04 15:00", entry, flat_entry, hub)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "schedule_plan_switch", {
            "config_entry": flat_entry.entry_id, "at": "2026-11-04 14:00:00"}, blocking=True)
    await hass.services.async_call(DOMAIN, "schedule_plan_switch", {
        "config_entry": flat_entry.entry_id, "at": "2026-11-05 00:00:00"}, blocking=True)
    await hass.async_block_till_done()
    select = hass.states.get("select.uta_grid_active_tariff_plan")
    assert select.state == "CovaU - SolarMax TOU"
    assert select.attributes["scheduled_plan"] == "Flat Co - Flat"
    assert datetime.fromisoformat(select.attributes["scheduled_at"]) == syd("2026-11-05 00:00")

    await _at(hass, freezer, "2026-11-05 00:00:01")
    select = hass.states.get("select.uta_grid_active_tariff_plan")
    assert select.state == "Flat Co - Flat" and select.attributes["scheduled_plan"] is None
    assert num(hass, "sensor.uta_grid_import_price") == pytest.approx(0.30)


async def test_a_switch_missed_while_off_happens_at_start(hass, sydney, entry, hub, flat_entry, freezer):
    await _setup(hass, freezer, "2026-11-04 15:00", entry, flat_entry, hub)
    await hass.services.async_call(DOMAIN, "schedule_plan_switch", {
        "config_entry": flat_entry.entry_id, "at": "2026-11-04 18:00:00"}, blocking=True)
    assert await hass.config_entries.async_unload(hub.entry_id)
    freezer.move_to(syd("2026-11-04 20:00"))
    assert await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("select.uta_grid_active_tariff_plan").state == "Flat Co - Flat"

    # Cancelling: nothing waits
    await hass.services.async_call(DOMAIN, "schedule_plan_switch", {
        "config_entry": entry.entry_id, "at": "2026-11-06 00:00:00"}, blocking=True)
    await hass.services.async_call(DOMAIN, "cancel_plan_switch", {}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("select.uta_grid_active_tariff_plan").attributes["scheduled_plan"] is None


async def test_removing_the_scheduled_plan_cancels_the_switch(hass, sydney, entry, hub, flat_entry, freezer):
    await _setup(hass, freezer, "2026-11-04 15:00", entry, flat_entry, hub)
    await hass.services.async_call(DOMAIN, "schedule_plan_switch", {
        "config_entry": flat_entry.entry_id, "at": "2026-11-05 00:00:00"}, blocking=True)
    assert await hass.config_entries.async_remove(flat_entry.entry_id)
    await hass.async_block_till_done()
    assert hub.options["switch_to"] is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, "scheduled_plan_missing") is not None
    await _at(hass, freezer, "2026-11-05 00:00:01")
    assert hass.states.get("select.uta_grid_active_tariff_plan").state == "CovaU - SolarMax TOU"


async def test_schedule_a_switch_in_the_options(hass, sydney, entry, hub, flat_entry, freezer):
    await _setup(hass, freezer, "2026-11-04 15:00", entry, flat_entry, hub)
    result = await hass.config_entries.options.async_init(hub.entry_id)
    base = {key: value for key, value in hub.options.items()
            if key in result["data_schema"].schema and value is not None}
    base["active_entry"] = entry.entry_id
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "switch_to": entry.entry_id, "switch_at": "2026-11-05 00:00:00"})
    assert result["errors"] == {"switch_to": "switch_same_plan"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "switch_to": flat_entry.entry_id})
    assert result["errors"] == {"switch_at": "switch_at_required"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "switch_to": flat_entry.entry_id, "switch_at": "2026-11-05 00:00:00"})
    assert result["type"].value == "create_entry"
    await hass.async_block_till_done()
    assert hass.states.get("select.uta_grid_active_tariff_plan").attributes["scheduled_plan"] == "Flat Co - Flat"
    await _at(hass, freezer, "2026-11-05 00:00:01")
    assert hass.states.get("select.uta_grid_active_tariff_plan").state == "Flat Co - Flat"

