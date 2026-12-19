"""Gas in Home Assistant: the Gas Tariff device on Active Tariff, gas plan entries, and entering a gas bill."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.utility_tariff_assistant.const import (
    ACTIVE_TITLE,
    ACTIVE_UNIQUE_ID,
    CONF_GAS_ACTIVE_ENTRY,
    CONF_GAS_CORRECTION,
    CONF_GAS_HEATING_VALUE,
    CONF_GAS_SENSOR,
    CONF_KIND,
    CONF_PLAN,
    CONF_PLAN_JSON,
    CONF_PLAN_SOURCE,
    CONF_SLUG,
    CONF_SOURCE,
    DOMAIN,
    KIND_ACTIVE,
    KIND_PLAN,
    SOURCE_PASTE,
)
from custom_components.utility_tariff_assistant import wizard
from custom_components.utility_tariff_assistant.const import LIBRARY_BASE_URL, LIBRARY_POSTCODES_BY_FUEL
from custom_components.utility_tariff_assistant.engine import gas
from custom_components.utility_tariff_assistant.engine.model import load_plan

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed  # noqa: E402

from .conftest import HEATING_ZONES, mock_library  # noqa: E402

PLANS = Path(__file__).resolve().parent.parent / "plans"
# A real library gas plan: AGL Residential Seniors, Jemena Country Network (four blocks a day)
GAS_PLAN = PLANS / "AU/Gas/NSW/AGL/AGL-ResidentialSeniors-NSW-JemenaCountryNetwork-20261110.json"
METER = "sensor.gas_meter"
M3 = {"unit_of_measurement": "m³", "device_class": "gas", "state_class": "total_increasing"}
SLUG = "uta_agl_residentialseniors"


@pytest.fixture
def gas_plan() -> dict:
    return json.loads(GAS_PLAN.read_text(encoding="utf-8"))


@pytest.fixture
def gas_entry(hass, gas_plan) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, version=2, title="AGL - Residential Seniors",
                            data={CONF_KIND: KIND_PLAN, CONF_SLUG: SLUG},
                            options={CONF_PLAN: gas_plan, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}})
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def gas_hub(hass, gas_entry) -> MockConfigEntry:
    """Active Tariff with the Gas Tariff only: a gas plan in use, an m³ meter, the maintainer's bill's figures,
    bills on meter reads with one started on 1 December."""
    hub = MockConfigEntry(domain=DOMAIN, version=2, title=ACTIVE_TITLE, unique_id=ACTIVE_UNIQUE_ID,
                          data={CONF_KIND: KIND_ACTIVE},
                          options={CONF_GAS_ACTIVE_ENTRY: gas_entry.entry_id, CONF_GAS_SENSOR: METER,
                                   CONF_GAS_HEATING_VALUE: 38.66, CONF_GAS_CORRECTION: 0.9708,
                                   "gas_billing_mode": "reads", "gas_billing_starts": ["2026-12-01"]})
    hub.add_to_hass(hass)
    return hub


async def _start(hass, freezer, when: str, *entries) -> None:
    freezer.move_to(when)
    hass.states.async_set(METER, "8539.0", M3)
    await hass.config_entries.async_setup(entries[0].entry_id)  # sets up every entry of the integration
    await hass.async_block_till_done()


def _device(hass, identifier: str):
    """Our device with this identifier (async_get_device is deprecated in newer Home Assistant)."""
    devices = dr.async_get(hass)
    return next((d for entry in hass.config_entries.async_entries(DOMAIN)
                 for d in dr.async_entries_for_config_entry(devices, entry.entry_id)
                 if (DOMAIN, identifier) in d.identifiers), None)


def _num(hass, entity_id: str) -> float:
    state = hass.states.get(entity_id)
    assert state is not None and state.state not in ("unknown", "unavailable"), (entity_id, state)
    return float(state.state)


def _expected_cost(gas_plan: dict, mj: float, days: int) -> float:
    period = load_plan(gas_plan).stream("import").periods[0]
    return gas.price_part(gas.Part(mj, days, gas.blocks_from_tiers(period.tiers))).cost


async def test_gas_tariff_counts_the_meter_and_prices_the_bill(hass, sydney, freezer, gas_entry, gas_hub, gas_plan):
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", gas_entry, gas_hub)
    hass.states.async_set(METER, "8549.0", M3)  # 10 m³
    await hass.async_block_till_done()

    mj = 10 * 0.9708 * 38.66
    assert _num(hass, "sensor.uta_gas_usage_m3") == pytest.approx(10.0)
    assert _num(hass, "sensor.uta_gas_usage_mj") == pytest.approx(mj, abs=0.01)
    # This bill so far: 1-3 December, so the blocks are their limits x 3 days
    assert _num(hass, "sensor.uta_gas_import_cost_total") == pytest.approx(_expected_cost(gas_plan, mj, 3), abs=0.001)
    supply = gas_plan["supply_charge"]["rate"]
    assert _num(hass, "sensor.uta_gas_supply_charge_total") == pytest.approx(3 * supply, abs=0.0001)
    assert _num(hass, "sensor.uta_gas_supply_charge_today") == pytest.approx(supply, abs=0.0001)
    assert _num(hass, "sensor.uta_gas_supply_charge_rate") == pytest.approx(supply)
    # 375 MJ is past the first three blocks' limits x 3 days (90.411 x 3 = 271 MJ): the last block's price
    tiers = gas_plan["import"]["periods"][0]["tiers"]
    assert _num(hass, "sensor.uta_gas_import_price_mj") == pytest.approx(tiers[-1]["rate"])
    assert _num(hass, "sensor.uta_gas_import_price_m3") == pytest.approx(tiers[-1]["rate"] * 38.66 * 0.9708, abs=1e-6)
    # Usage today and this bill, and the Gas Bill (usage + supply), as water's (maintainer 2026-12-18)
    assert _num(hass, "sensor.uta_gas_usage_m3_today") == pytest.approx(10.0)
    assert _num(hass, "sensor.uta_gas_usage_m3_total") == pytest.approx(10.0)
    assert _num(hass, "sensor.uta_gas_usage_mj_total") == pytest.approx(mj, abs=0.01)
    assert _num(hass, "sensor.uta_gas_bill_total") == pytest.approx(
        _num(hass, "sensor.uta_gas_import_cost_total") + _num(hass, "sensor.uta_gas_supply_charge_total"), abs=1e-4)
    assert _num(hass, "sensor.uta_gas_bill_today") == pytest.approx(
        _num(hass, "sensor.uta_gas_import_cost_today") + _num(hass, "sensor.uta_gas_supply_charge_today"), abs=1e-4)
    assert hass.states.get("sensor.uta_gas_bill_lifetime").attributes["device_class"] == "monetary"
    assert hass.states.get("sensor.uta_gas_cheapest_plan").state == "AGL - Residential Seniors"
    assert hass.states.get("select.uta_gas_active_tariff_plan").state == "AGL - Residential Seniors"
    # The plan entry's own figures
    assert _num(hass, f"sensor.{SLUG}_bill_estimate_total") == pytest.approx(
        round(_expected_cost(gas_plan, mj, 3) + 3 * supply, 2))
    assert hass.states.get(f"sensor.{SLUG}_import_price_mj") is not None

    # One device a fuel on the one Active Tariff entry (maintainer 2026-12-11), named on the device page without it
    gas_device = _device(hass, "active_gas_tariff")
    assert gas_device.name == "Gas Tariff" and gas_device in dr.async_entries_for_config_entry(dr.async_get(hass), gas_hub.entry_id)
    registry = er.async_get(hass)
    assert registry.async_get("sensor.uta_gas_import_price_mj").translation_key == "gas_import_price_mj"
    assert registry.async_get("sensor.uta_gas_usage_m3").unique_id == "active_gas_tariff_usage_m3"
    assert hass.states.get("sensor.uta_gas_import_price_mj").attributes["friendly_name"] == (
        "Gas Tariff Import Price (MJ)")


async def test_entering_a_gas_bill(hass, sydney, freezer, gas_entry, gas_hub):
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", gas_entry, gas_hub)
    hass.states.async_set(METER, "8549.0", M3)
    await hass.async_block_till_done()
    # The bill read 12 m³ over 1-2 December with its own figures: the counted days scale to it and take them
    response = await hass.services.async_call(
        DOMAIN, "enter_gas_bill",
        {"start": "2026-12-01", "end": "2026-12-02", "heating_value": 38.0, "correction": 1.0,
         "start_read": 8537.0, "end_read": 8549.0, "next_read": "2027-02-12"},
        blocking=True, return_response=True)
    await hass.async_block_till_done()
    # Everything was counted today (3 December), outside that bill: nothing to scale, its days take 12 m³ evenly
    assert response["mj"] == pytest.approx(12 * 38.0)
    # What the bill comes to on the plan in use (Utility Bill Assistant checks the retailer's bill against it)
    assert response["supply"] == pytest.approx(2 * gas_entry.options["plan"]["supply_charge"]["rate"], abs=0.01)
    assert response["usage_cost"] > 0
    assert response["bill"] == pytest.approx(response["usage_cost"] + response["supply"], abs=0.01)
    hub = hass.config_entries.async_get_entry(gas_hub.entry_id)
    assert "2026-12-03" in hub.options["gas_billing_starts"]  # the next bill starts the day after its end
    assert hub.options["gas_billing_next_read"] == "2027-02-12"  # and the one after rolls by itself on 13 February
    assert "2027-02-13" not in hub.options["gas_billing_starts"]  # from its own option, not a manual start
    # Days after the bill take its figures until the next bill's are entered (not the setup's 38.66 / 0.9708)
    from datetime import date  # noqa: PLC0415
    gas_runtime = hub.runtime_data.gas
    assert gas_runtime.factors(date(2026, 12, 3)) == (38.0, 1.0)
    assert gas_runtime.factors(date(2026, 11, 30)) == (38.66, 0.9708)  # before any bill: the setup's
    with pytest.raises(Exception):  # noqa: B017  (a ServiceValidationError: ends before it starts)
        await hass.services.async_call(
            DOMAIN, "enter_gas_bill",
            {"start": "2026-12-02", "end": "2026-12-01", "heating_value": 38.0, "correction": 1.0}, blocking=True)


@pytest.fixture
def gas_hub_no_meter(hass, gas_entry) -> MockConfigEntry:
    """Active Tariff with a gas plan in use and no gas meter sensor: usage comes from readings entered by hand."""
    hub = MockConfigEntry(domain=DOMAIN, version=2, title=ACTIVE_TITLE, unique_id=ACTIVE_UNIQUE_ID,
                          data={CONF_KIND: KIND_ACTIVE},
                          options={CONF_GAS_ACTIVE_ENTRY: gas_entry.entry_id,
                                   CONF_GAS_HEATING_VALUE: 38.0, CONF_GAS_CORRECTION: 1.0,
                                   "gas_billing_mode": "reads", "gas_billing_starts": ["2026-12-01"]})
    hub.add_to_hass(hass)
    return hub


async def _reading(hass, reading: float, day: str | None = None) -> dict:
    data = {"reading": reading} | ({"date": day} if day else {})
    response = await hass.services.async_call(DOMAIN, "record_gas_meter_reading", data, blocking=True,
                                              return_response=True)
    await hass.async_block_till_done()
    return response


async def test_meter_readings_by_hand(hass, sydney, freezer, gas_entry, gas_hub_no_meter):
    """No gas meter sensor (maintainer 2026-12-18): the first reading is the starting point, the next spreads the gas
    since over the days after it, and the usage and cost sensors count it."""
    freezer.move_to("2026-12-03T09:00:00+11:00")
    await hass.config_entries.async_setup(gas_entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.uta_gas_usage_m3_total").state == "unavailable"  # nothing read yet
    first = await _reading(hass, 8500.0, "2026-12-01")
    assert first["first_reading"] and first["used_m3"] == 0
    second = await _reading(hass, 8510.0)  # today, 3 December: 10 m³ over 2-3 December
    assert second["used_m3"] == pytest.approx(10.0) and not second["first_reading"]
    assert _num(hass, "sensor.uta_gas_usage_m3_total") == pytest.approx(10.0)
    assert _num(hass, "sensor.uta_gas_usage_m3_today") == pytest.approx(5.0)
    assert _num(hass, "sensor.uta_gas_usage_m3") == pytest.approx(10.0)
    assert _num(hass, "sensor.uta_gas_usage_mj") == pytest.approx(380.0)
    assert _num(hass, "sensor.uta_gas_import_cost_total") > 0
    with pytest.raises(Exception, match="enter readings in order"):  # noqa: B017
        await _reading(hass, 8520.0, "2026-12-02")
    with pytest.raises(Exception, match="below the last one"):  # noqa: B017
        await _reading(hass, 8505.0)
    # A bill's reads without a meter: its usage is spread over its days (the readings' shape kept), lifetime up only
    await hass.services.async_call(
        DOMAIN, "enter_gas_bill",
        {"start": "2026-12-01", "end": "2026-12-03", "heating_value": 38.0, "correction": 1.0,
         "start_read": 8500.0, "end_read": 8512.0}, blocking=True)
    await hass.async_block_till_done()
    assert _num(hass, "sensor.uta_gas_usage_m3_total") == pytest.approx(12.0)
    assert _num(hass, "sensor.uta_gas_usage_m3") == pytest.approx(12.0)
    assert (await _reading(hass, 8515.0))["used_m3"] == pytest.approx(3.0)  # from the bill's end read


async def test_gas_meter_reading_and_corrections(hass, sydney, freezer, gas_entry, gas_hub_no_meter):
    """No gas meter sensor: the Meter Reading shows the last reading and takes a new one; correct only moves it
    (lower too) without counting gas (maintainer 2026-12-19)."""
    freezer.move_to("2026-12-03T09:00:00+11:00")
    await hass.config_entries.async_setup(gas_entry.entry_id)
    await hass.async_block_till_done()
    await _reading(hass, 8500.0, "2026-12-01")
    await hass.services.async_call("number", "set_value", {"entity_id": "number.uta_gas_meter_reading",
                                                           "value": 8504.0}, blocking=True)
    await hass.async_block_till_done()
    assert _num(hass, "number.uta_gas_meter_reading") == 8504.0
    assert _num(hass, "sensor.uta_gas_usage_m3_total") == pytest.approx(4.0)
    corrected = await hass.services.async_call(DOMAIN, "record_gas_meter_reading",
                                               {"reading": 8503.0, "correct_only": True}, blocking=True,
                                               return_response=True)
    await hass.async_block_till_done()
    assert corrected["corrected"] and _num(hass, "number.uta_gas_meter_reading") == 8503.0
    assert _num(hass, "sensor.uta_gas_usage_m3_total") == pytest.approx(4.0)  # nothing counted


async def test_a_gas_bills_reads_are_definitive(hass, sydney, freezer, gas_entry, gas_hub_no_meter):
    """A gas bill entered after hand readings keeps its own reads for its days; the days after it come from its end
    read to the last reading (maintainer 2026-12-19)."""
    from datetime import date  # noqa: PLC0415

    freezer.move_to("2026-12-05T09:00:00+11:00")
    await hass.config_entries.async_setup(gas_entry.entry_id)
    await hass.async_block_till_done()
    await _reading(hass, 8500.0, "2026-12-01")
    await _reading(hass, 8510.0)  # 2.5 m³ a day over 2-5 December
    await hass.services.async_call(DOMAIN, "enter_gas_bill", {
        "start": "2026-12-01", "end": "2026-12-03", "heating_value": 38.0, "correction": 1.0,
        "start_read": 8500.0, "end_read": 8503.0}, blocking=True)
    await hass.async_block_till_done()
    days = hass.config_entries.async_get_entry(gas_hub_no_meter.entry_id).runtime_data.gas.days
    assert sum(v for d, v in days.items() if d <= date(2026, 12, 3)) == pytest.approx(3.0)
    assert days[date(2026, 12, 4)] == pytest.approx(3.5) and days[date(2026, 12, 5)] == pytest.approx(3.5)
    assert _num(hass, "sensor.uta_gas_usage_m3_total") == pytest.approx(7.0)  # the next bill period began 4 December


async def test_gas_meter_reading_lines_up_a_sensor(hass, sydney, freezer, gas_entry, gas_hub):
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", gas_entry, gas_hub)  # the sensor at 8539 m³
    assert _num(hass, "number.uta_gas_meter_reading") == pytest.approx(8539.0)
    await hass.services.async_call("number", "set_value", {"entity_id": "number.uta_gas_meter_reading",
                                                           "value": 8541.2}, blocking=True)
    await hass.async_block_till_done()
    hass.states.async_set(METER, "8540.0", M3)
    await hass.async_block_till_done()
    assert _num(hass, "number.uta_gas_meter_reading") == pytest.approx(8542.2)
    assert _num(hass, "sensor.uta_gas_usage_m3") == pytest.approx(1.0)  # the sensor's, not the offset
    assert er.async_get(hass).async_get("number.uta_gas_meter_reading").unique_id == "active_gas_tariff_meter_reading"


async def test_readings_by_hand_need_no_meter_sensor(hass, sydney, freezer, gas_entry, gas_hub):
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", gas_entry, gas_hub)
    with pytest.raises(Exception, match="meter sensor is set"):  # noqa: B017
        await _reading(hass, 8600.0)


async def test_a_gas_plan_first_sets_up_the_gas_tariff(hass, sydney, gas_plan):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SOURCE: SOURCE_PASTE})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PLAN_JSON: json.dumps(gas_plan)})
    assert result["step_id"] == "gas_meter"  # the gas meter, not the electricity sensors
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        CONF_GAS_SENSOR: METER, CONF_GAS_HEATING_VALUE: 38.66, CONF_GAS_CORRECTION: 0.9708,
        "gas_billing_mode": "reads", "gas_billing_day": 1, "gas_billing_every": 91})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    hub = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get(CONF_KIND) == KIND_ACTIVE)
    assert hub.options[CONF_GAS_ACTIVE_ENTRY] == result["result"].entry_id
    assert hub.options[CONF_GAS_SENSOR] == METER and hub.options[CONF_GAS_HEATING_VALUE] == 38.66
    assert hass.states.get("select.uta_gas_active_tariff_plan") is not None
    # No electricity plans: Active Tariff's settings open on gas, and no "no active plan" repair
    from homeassistant.helpers import issue_registry as ir  # noqa: PLC0415
    assert ir.async_get(hass).async_get_issue(DOMAIN, "no_active_plan") is None
    result = await hass.config_entries.options.async_init(hub.entry_id)
    assert result["step_id"] == "gas"
    hass.config_entries.options.async_abort(result["flow_id"])
    # Gas only: no Electricity Tariff device or sensors (maintainer 2026-12-11)
    assert hass.states.get("sensor.uta_grid_import_price") is None
    assert hass.states.get("select.uta_grid_active_tariff_plan") is None
    assert _device(hass, ACTIVE_UNIQUE_ID) is None

    # The first electricity plan brings the Electricity Tariff, with it in use
    from .conftest import PLAN_FILE  # noqa: PLC0415
    electricity = MockConfigEntry(domain=DOMAIN, version=2, title="CovaU - SolarMax TOU",
                                  data={CONF_KIND: KIND_PLAN, CONF_SLUG: "uta_covau_solarmaxtou"},
                                  options={CONF_PLAN: json.loads(PLAN_FILE.read_text()),
                                           CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}})
    electricity.add_to_hass(hass)
    await hass.config_entries.async_setup(electricity.entry_id)
    await hass.async_block_till_done()
    hub = hass.config_entries.async_get_entry(hub.entry_id)
    assert hub.options["active_entry"] == electricity.entry_id
    assert hass.states.get("sensor.uta_grid_import_price") is not None
    assert _device(hass, ACTIVE_UNIQUE_ID).name == "Electricity Tariff"
    assert hass.states.get("sensor.uta_gas_usage_mj") is not None  # gas carries on


async def test_electricity_keeps_its_entities_on_its_own_device(hass, sydney, freezer, entry, hub):
    # The device is "Electricity Tariff" now (maintainer 2026-12-11); its entities' IDs and names don't change
    freezer.move_to("2026-12-03T09:00:00+11:00")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    device = _device(hass, ACTIVE_UNIQUE_ID)
    assert device.name == "Electricity Tariff"
    registry = er.async_get(hass)
    assert registry.async_get("sensor.uta_grid_import_price").unique_id == "active_tariff_import_price"
    assert registry.async_get("sensor.uta_grid_import_price").original_name == "Grid - Import Price"
    assert _device(hass, "active_gas_tariff") is None  # no gas yet
    # Gas plans aren't offered as the electricity plan
    assert "AGL" not in str(hass.states.get("select.uta_grid_active_tariff_plan").attributes["options"])


# ----- gas in the library steps (stage 3) -----------------------------------------------------------------------

GAS_FILE = "plans/AU/Gas/NSW/AGL/AGL-ResidentialSeniors-NSW-JemenaCountryNetwork-20261110.json"
CAPITAL, COUNTRY = "Jemena - Capital Region", "Jemena Country Network"


def _gas_index(source: dict, file: str, **changes) -> dict:
    entry = {k: source.get(k) for k in ("country", "region", "dnsp", "retailer", "plan", "plan_id", "customer_type",
                                      "effective_from", "effective_to", "fuel")}
    return {"file": file, **entry, **changes}


def _zone_library(gas_plan: dict) -> list[dict]:
    """Goulburn 2580: AGL has plans in both zones (Capital Region shown), Red Energy in Country only (kept)."""
    return [
        _gas_index(gas_plan, GAS_FILE),  # AGL, Country
        _gas_index(gas_plan, "plans/AU/Gas/NSW/AGL/AGL-ResidentialSeniors-NSW-JemenaCapitalRegion-20261110.json",
                   dnsp=CAPITAL),
        _gas_index(gas_plan, "plans/AU/Gas/NSW/RedEnergy/RedEnergy-Gas-NSW-JemenaCountryNetwork-20261101.json",
                   retailer="Red Energy", plan="Red Gas", plan_id="RED1000001MRG1", effective_from="2026-11-01"),
    ]


# Capital Region covers 4 postcodes, Country more: Capital Region is the smaller zone
GAS_NETWORKS = {"format": "uta_postcodes", "postcodes": {
    "2580": {CAPITAL: 7, COUNTRY: 11}, "2582": {CAPITAL: 7, COUNTRY: 11}, "2586": {CAPITAL: 7, COUNTRY: 11},
    "2594": {CAPITAL: 7, COUNTRY: 11}, "2579": {COUNTRY: 11}, "2650": {COUNTRY: 11}, "2800": {COUNTRY: 11}}}


def test_one_zone_per_retailer(gas_plan):
    entries = _zone_library(gas_plan)
    sizes = wizard.zone_sizes(GAS_NETWORKS["postcodes"], [CAPITAL, COUNTRY])
    assert sizes == {CAPITAL: 4, COUNTRY: 7}
    kept = wizard.one_zone(entries, [CAPITAL, COUNTRY], sizes)
    assert [(e["retailer"], e["dnsp"]) for e in kept] == [("AGL", CAPITAL), ("Red Energy", COUNTRY)]


async def test_gas_plan_from_the_library(hass, sydney, gas_plan, aioclient_mock):
    """Fuel Gas reads the gas index and postcode table; at a postcode in two zones each retailer's plans come from
    one zone (no distributor step); the plan goes on to the gas meter."""
    mock_library(aioclient_mock, [{"file": "plans/AU/Electricity/NSW/A/A-Plan-NSW-Essential-20260701.json",
                                   "country": "AU", "region": "NSW", "dnsp": "Essential Energy", "retailer": "A",
                                   "plan": "Plan", "effective_from": "2026-07-01"}])  # the first form's countries
    mock_library(aioclient_mock, _zone_library(gas_plan), fuel="gas")
    aioclient_mock.get(LIBRARY_BASE_URL + LIBRARY_POSTCODES_BY_FUEL["gas"].format(country="AU"),
                       text=json.dumps(GAS_NETWORKS))
    capital = {**gas_plan, "dnsp": CAPITAL}
    aioclient_mock.get(LIBRARY_BASE_URL + _zone_library(gas_plan)[1]["file"], text=json.dumps(capital))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SOURCE: "library"})
    assert result["step_id"] == "library"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"fuel": "gas", "customer_type": "residential", "country": "au"})
    assert result["step_id"] == "library_postcode"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"postcode": "2580"})
    assert result["step_id"] == "library_retailer"
    assert result["description_placeholders"]["dnsp"] == f"{CAPITAL} / {COUNTRY}"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"retailer": "AGL"})
    assert result["step_id"] == "library_plan"
    files = [o["value"] for o in result["data_schema"].schema["library_file"].config["options"]]
    assert files == [_zone_library(gas_plan)[1]["file"]]  # AGL's Capital Region plan only
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"library_file": files[0]})
    assert result["step_id"] == "gas_meter"


async def test_gas_plan_id_and_updates_read_the_gas_index(hass, sydney, freezer, gas_entry, gas_hub, gas_plan,
                                                          aioclient_mock):
    """A gas plan entry from the library gets an update entity that looks in the gas index."""
    later = {**gas_plan, "plan_id": "AGL1055932MRG6", "effective_from": "2027-01-01",
             "supply_charge": {"rate": 0.85, "unit": "per_day"}}
    new_file = GAS_FILE.replace("20261110", "20270101")
    mock_library(aioclient_mock, [_gas_index(gas_plan, GAS_FILE), _gas_index(later, new_file)], fuel="gas")
    aioclient_mock.get(LIBRARY_BASE_URL + GAS_FILE, text=json.dumps(gas_plan))
    aioclient_mock.get(LIBRARY_BASE_URL + new_file, text=json.dumps(later))
    hass.config_entries.async_update_entry(gas_entry, options={
        **gas_entry.options, CONF_PLAN_SOURCE: {CONF_SOURCE: "library", "library_file": GAS_FILE}})
    await _start(hass, freezer, "2026-12-05 10:00:00+11:00", gas_entry, gas_hub)
    update_id = f"update.{SLUG}_plan"
    assert hass.states.get(update_id) is not None
    from datetime import timedelta  # noqa: PLC0415
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(update_id)
    assert state.state == "on"
    assert state.attributes["latest_version"] == "AGL1055932MRG6 · from 2027-01-01"
    assert "Supply charge: 0.810326 → 0.85 per day" in state.attributes["release_summary"]

    # Replacing the plan reads only the gas library: the fuel isn't asked
    result = await hass.config_entries.options.async_init(gas_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "plan"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_SOURCE: "library"})
    assert result["step_id"] == "library" and "fuel" not in result["data_schema"].schema
    # ...and a pasted electricity plan is refused
    from .conftest import PLAN_FILE  # noqa: PLC0415
    result = await hass.config_entries.options.async_init(gas_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "plan"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_SOURCE: SOURCE_PASTE})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {CONF_PLAN_JSON: PLAN_FILE.read_text()})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "wrong_fuel"


# ----- Victoria's heating value zones (stage 4) -----------------------------------------------------------------

async def test_heating_value_zone_fills_days_no_bill_covers(hass, sydney, freezer, gas_entry, gas_hub):
    """A Victorian zone's AEMO values are used for days no entered bill covers (with the last bill's correction), the
    latest within a week when AEMO hasn't published the day yet; an entered bill still wins for its own days."""
    from datetime import date  # noqa: PLC0415
    HEATING_ZONES.update({
        "441": {"name": "Ballarat", "household": True, "values": {"2026-12-01": 38.9, "2026-12-02": 39.1}},
        "405": {"name": "Brooklyn Compressor Station", "household": False, "values": {"2026-12-02": 37.0}}})
    hass.config_entries.async_update_entry(gas_hub, options={**gas_hub.options, "gas_heating_zone": "441"})
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", gas_entry, gas_hub)
    runtime = hass.config_entries.async_get_entry(gas_hub.entry_id).runtime_data.gas
    assert runtime.factors(date(2026, 12, 2)) == (39.1, 0.9708)  # the zone's value, the setup's correction
    assert runtime.factors(date(2026, 12, 3)) == (39.1, 0.9708)  # not out yet: the latest within 10 days
    assert runtime.factors(date(2026, 12, 20)) == (38.66, 0.9708)  # 18 days old: the setup's figures
    await hass.services.async_call(
        DOMAIN, "enter_gas_bill", {"start": "2026-12-01", "end": "2026-12-01", "heating_value": 38.0,
                                   "correction": 0.98}, blocking=True, return_response=True)
    assert runtime.factors(date(2026, 12, 1)) == (38.0, 0.98)  # the bill's own day
    assert runtime.factors(date(2026, 12, 2)) == (39.1, 0.98)  # the zone, the last bill's correction

    # The settings list household zones only
    result = await hass.config_entries.options.async_init(gas_hub.entry_id)
    if result["type"] is FlowResultType.MENU:
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "gas"})
    zones = result["data_schema"].schema["gas_heating_zone"].config["options"]
    assert [z["label"] for z in zones] == ["Ballarat"]


def test_device_entry_on_old_and_new_home_assistant():
    # Newer Home Assistant gives a device one config entry and refuses config_entries; older ones have only that
    from types import SimpleNamespace  # noqa: PLC0415

    from custom_components.utility_tariff_assistant import _device_entry  # noqa: PLC0415

    assert _device_entry(SimpleNamespace(config_entry_id="new")) == "new"
    assert _device_entry(SimpleNamespace(config_entries={"old"})) == "old"
    assert _device_entry(SimpleNamespace(config_entries=set())) is None
