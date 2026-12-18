"""Controlled loads: Active tariff's two controlled-load meters, matched to each plan's loads."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError

from custom_components.utility_tariff_assistant import sensor as sensor_module
from custom_components.utility_tariff_assistant.const import CONF_CL_SENSORS, CONF_CL_SLOTS, CONF_PLAN

from .conftest import SLUG

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import async_fire_time_changed  # noqa: E402

SYD = ZoneInfo("Australia/Sydney")
KWH = {"unit_of_measurement": "kWh", "device_class": "energy", "state_class": "total_increasing"}
CL1 = "sensor.hot_water_energy"
LOADS = [
    {"id": "single_rate_controlled_load", "name": "Controlled Load", "supply_charge": {"rate": 0.05, "unit": "per_day"},
     "periods": [{"id": "anytime", "name": "Controlled Load", "rate": 0.20, "default": True}]},
    {"id": "controlled_load_2", "name": "Controlled Load 2", "supply_charge": {"rate": 0.07, "unit": "per_day"},
     "periods": [{"id": "anytime", "name": "Controlled Load 2", "rate": 0.25, "default": True}]},
]


@pytest.fixture(autouse=True)
def write_totals_at_once(monkeypatch):
    monkeypatch.setattr(sensor_module, "TOTAL_WRITE_INTERVAL", 0.0)


@pytest.fixture
def with_loads(hass, entry, hub):
    """The plan gets two controlled loads; Active tariff meters controlled load 1 only."""
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_PLAN: {**entry.options[CONF_PLAN],
                                                                                        "controlled_load": LOADS}})
    hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_CL_SENSORS[1]: CL1})


def syd(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=SYD)


def num(hass, entity_id: str) -> float:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return float(state.state)


async def _start(hass, freezer, entry, hub, when="2026-11-04 16:00"):
    freezer.move_to(syd(when))
    hass.states.async_set(CL1, "100.0", KWH)
    for item in (entry, hub):
        if item.state is not ConfigEntryState.LOADED:  # setting up a domain sets up every entry
            assert await hass.config_entries.async_setup(item.entry_id)
    await hass.async_block_till_done()


async def test_loads_are_matched_metered_and_charged(hass, sydney, entry, hub, with_loads, freezer):
    await _start(hass, freezer, entry, hub)
    # The plan entry prices both loads, by slot; Active tariff only the metered one
    assert num(hass, f"sensor.{SLUG}_controlled_load_1_price") == pytest.approx(0.20)
    assert num(hass, f"sensor.{SLUG}_controlled_load_2_price") == pytest.approx(0.25)
    assert num(hass, "sensor.uta_grid_controlled_load_1_price") == pytest.approx(0.20)
    assert num(hass, "sensor.uta_grid_controlled_load_1_supply_charge_rate") == pytest.approx(0.05)
    assert hass.states.get("sensor.uta_grid_controlled_load_2_price") is None

    house = num(hass, "sensor.uta_grid_supply_charge_lifetime")
    assert num(hass, "sensor.uta_grid_controlled_load_1_supply_charge_lifetime") == pytest.approx(0.05)  # today

    freezer.move_to(syd("2026-11-04 17:00"))
    hass.states.async_set(CL1, "110.0", KWH)
    await hass.async_block_till_done()
    cost = hass.states.get("sensor.uta_grid_controlled_load_1_cost_lifetime")
    assert float(cost.state) == pytest.approx(10 * 0.20)
    assert cost.attributes["energy_kwh"] == pytest.approx(10)
    assert cost.attributes["source"] == CL1

    freezer.move_to(syd("2026-11-05 00:00:02"))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert num(hass, "sensor.uta_grid_controlled_load_1_supply_charge_lifetime") == pytest.approx(0.10)
    # The house's supply charge is its own total: the controlled load's fee isn't in it
    assert num(hass, "sensor.uta_grid_supply_charge_lifetime") == pytest.approx(2 * house)
    # ...and Supply Charges adds them up (it can't be calibrated itself)
    both = hass.states.get("sensor.uta_grid_supply_charges_lifetime")
    assert float(both.state) == pytest.approx(2 * house + 0.10)
    assert both.attributes["daily_rate"] == pytest.approx(house + 0.05)
    assert num(hass, "sensor.uta_grid_supply_charges_today") == pytest.approx(house + 0.05)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call("utility_tariff_assistant", "calibrate", {
            "entity_id": "sensor.uta_grid_supply_charges_lifetime", "value": 1}, blocking=True)
    # The plan entry shows each daily rate
    assert num(hass, f"sensor.{SLUG}_controlled_load_1_supply_charge") == pytest.approx(0.05)
    assert num(hass, f"sensor.{SLUG}_controlled_load_2_supply_charge") == pytest.approx(0.07)


async def test_without_a_controlled_load_sensor_there_are_no_load_entities(hass, sydney, entry, hub, freezer):
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_PLAN: {**entry.options[CONF_PLAN],
                                                                                        "controlled_load": LOADS}})
    await _start(hass, freezer, entry, hub)
    assert hass.states.get("sensor.uta_grid_controlled_load_1_price") is None
    assert hass.states.get("sensor.uta_grid_controlled_load_1_supply_charge_rate") is None
    assert hass.states.get("sensor.uta_grid_controlled_load_1_supply_charge_lifetime") is None
    assert hass.states.get("sensor.uta_grid_supply_charges_lifetime") is None


async def test_the_plan_entry_can_match_its_loads_by_hand(hass, sydney, entry, hub, with_loads, freezer):
    """A plan whose CL2 is the household's only controlled load (on slot 1)."""
    await _start(hass, freezer, entry, hub)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "controlled_load" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "controlled_load"})
    assert result["step_id"] == "controlled_load"
    both = {"single_rate_controlled_load": "1", "controlled_load_2": "1"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], both)
    assert result["errors"] == {"base": "controlled_load_slot_twice"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"single_rate_controlled_load": "0", "controlled_load_2": "1"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_CL_SLOTS] == {"single_rate_controlled_load": 0, "controlled_load_2": 1}
    await hass.async_block_till_done()
    assert num(hass, "sensor.uta_grid_controlled_load_1_price") == pytest.approx(0.25)
    assert hass.states.get(f"sensor.{SLUG}_controlled_load_2_price") is None  # its load is now slot 1


async def test_setting_a_controlled_load_sensor_adds_its_entities(hass, sydney, entry, hub, freezer):
    hass.config_entries.async_update_entry(entry, options={**entry.options, CONF_PLAN: {**entry.options[CONF_PLAN],
                                                                                        "controlled_load": LOADS}})
    await _start(hass, freezer, entry, hub)
    result = await hass.config_entries.options.async_init(hub.entry_id)
    data = {key: value for key, value in hub.options.items() if key in result["data_schema"].schema}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**data, "active_entry": entry.entry_id, CONF_CL_SENSORS[2]: CL1})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert num(hass, "sensor.uta_grid_controlled_load_2_price") == pytest.approx(0.25)


def test_setup_shows_only_the_plans_control_load_pickers():
    """The first plan's sensor step offers control-load sensors only for the loads that plan has (maintainer
    2026-12-09): none for a plan without, Control load 2 alone for a plan whose only load is CL2."""
    from custom_components.utility_tariff_assistant.config_flow import meters_schema, plan_load_slots

    def fields(plan):
        return {str(key) for key in meters_schema({}, plan_load_slots(plan)).schema}

    assert not {"controlled_load_1_sensor", "controlled_load_2_sensor"} & fields({"controlled_load": []})
    cl2 = {"controlled_load": [{"id": "controlled_load", "name": "Controlled Load 2"}]}
    assert {"controlled_load_2_sensor"} == {"controlled_load_1_sensor", "controlled_load_2_sensor"} & fields(cl2)
    both = {"controlled_load": [{"id": "cl1", "name": "CL1"}, {"id": "cl2", "name": "CL2"}]}
    assert {"controlled_load_1_sensor", "controlled_load_2_sensor"} <= fields(both)
    assert {"controlled_load_1_sensor", "controlled_load_2_sensor"} <= {str(k) for k in meters_schema({}).schema}
