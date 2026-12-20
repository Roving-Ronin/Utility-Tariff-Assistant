"""Water in Home Assistant: the Water Tariff device on Active Tariff and water plan entries (v1.5.0)."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import pytest
from homeassistant.const import EntityCategory
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir

from custom_components.utility_tariff_assistant.const import (
    ACTIVE_TITLE,
    ACTIVE_UNIQUE_ID,
    CONF_KIND,
    CONF_PLAN,
    CONF_PLAN_JSON,
    CONF_PLAN_SOURCE,
    CONF_SLUG,
    CONF_SOURCE,
    CONF_WATER_ACTIVE_ENTRY,
    CONF_WATER_METER_MM,
    CONF_WATER_SENSOR,
    CONF_WATER_SEWERED,
    CONF_WATER_SKIP,
    DOMAIN,
    KIND_ACTIVE,
    KIND_PLAN,
    LIBRARY_BASE_URL,
    LIBRARY_POSTCODES_BY_FUEL,
    SOURCE_PASTE,
)
from custom_components.utility_tariff_assistant.engine import water

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed  # noqa: E402

from .conftest import mock_library  # noqa: E402

PLANS = Path(__file__).resolve().parent.parent / "plans"
GOULBURN_FILE = "plans/AU/Water/NSW/GoulburnMulwareeCouncil/GoulburnMulwareeCouncil-Residential-NSW-Goulburn-20260701.json"
SYDNEY_FILE = "plans/AU/Water/NSW/SydneyWater/SydneyWater-Residential-NSW-SydneyWater-20260701.json"
METER = "sensor.water_meter"
LITRES = {"unit_of_measurement": "L", "device_class": "water", "state_class": "total_increasing"}
SLUG = "uta_goulburnmulwareecouncil_residential"


def _plan(file: str) -> dict:
    return json.loads((PLANS.parent / file).read_text(encoding="utf-8"))


@pytest.fixture
def goulburn() -> dict:
    return _plan(GOULBURN_FILE)


@pytest.fixture
def water_entry(hass, goulburn) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, version=2, title="Goulburn Mulwaree Council - Residential",
                            data={CONF_KIND: KIND_PLAN, CONF_SLUG: SLUG},
                            options={CONF_PLAN: goulburn, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}})
    entry.add_to_hass(hass)
    return entry


def _hub(hass, water_entry, **options) -> MockConfigEntry:
    """Active Tariff with the Water Tariff only: the plan in use, a meter in litres, a 20 mm meter on sewer, bills on
    meter reads with one started on 1 December."""
    hub = MockConfigEntry(domain=DOMAIN, version=2, title=ACTIVE_TITLE, unique_id=ACTIVE_UNIQUE_ID,
                          data={CONF_KIND: KIND_ACTIVE},
                          options={CONF_WATER_ACTIVE_ENTRY: water_entry.entry_id, CONF_WATER_SENSOR: METER,
                                   CONF_WATER_METER_MM: 20, CONF_WATER_SEWERED: True,
                                   "water_billing_mode": "reads", "water_billing_starts": ["2026-12-01"], **options})
    hub.add_to_hass(hass)
    return hub


async def _start(hass, freezer, when: str, entry) -> None:
    freezer.move_to(when)
    hass.states.async_set(METER, "100000", LITRES)
    await hass.config_entries.async_setup(entry.entry_id)  # sets up every entry of the integration
    await hass.async_block_till_done()


def _num(hass, entity_id: str) -> float:
    state = hass.states.get(entity_id)
    assert state is not None and state.state not in ("unknown", "unavailable"), (entity_id, state)
    return float(state.state)


def _device(hass, identifier: str):
    devices = dr.async_get(hass)
    return next((d for entry in hass.config_entries.async_entries(DOMAIN)
                 for d in dr.async_entries_for_config_entry(devices, entry.entry_id)
                 if (DOMAIN, identifier) in d.identifiers), None)


async def test_water_tariff_counts_the_meter_for_the_price(hass, sydney, freezer, water_entry, goulburn):
    """The water meter is counted for the step this bill has reached: the price of the next kL. Usage, bills and costs
    are Utility Bill Assistant's (stage 5): none here."""
    _hub(hass, water_entry)
    await _start(hass, freezer, "2026-11-20T09:00:00+11:00", water_entry)  # set up before this bill started
    freezer.move_to("2026-12-03T09:00:00+11:00")
    async_fire_time_changed(hass)  # the midnights passed: a new bill period (the steps reset)
    await hass.async_block_till_done()
    hass.states.async_set(METER, "103000", LITRES)  # 3 kL
    await hass.async_block_till_done()

    fixed_day = (221 + 864) / 365
    assert _num(hass, "sensor.uta_water_fixed_charges_rate") == pytest.approx(fixed_day, abs=1e-5)
    charges = hass.states.get("sensor.uta_water_fixed_charges_rate").attributes["charges"]
    assert set(charges) == {"water_access", "sewerage"}
    # 1-3 December: past Goulburn's 0.8 kL a day x 3 days, the second step's price; m³ is kL, for the Energy dashboard
    price = hass.states.get("sensor.uta_water_import_price")
    assert float(price.state) == pytest.approx(4.89) and price.attributes["unit_of_measurement"] == "AUD/m³"
    assert price.attributes["kl_this_bill"] == pytest.approx(3.0)
    assert hass.states.get("select.uta_water_active_tariff_plan").state == "Goulburn Mulwaree Council - Residential"
    # Diagnostics: the meter size priced on and step 1's allowance for it (Goulburn: 0.8 kL a day on 20 mm), applied
    # over the bill: 3 days so far, 2,400 L, of which 3,000 L used
    size = hass.states.get("sensor.uta_water_meter_size")
    assert size.state == "20" and size.attributes["unit_of_measurement"] == "mm"
    allowance = hass.states.get("sensor.uta_water_step_1_allowance")
    assert allowance.state == "800" and allowance.attributes["unit_of_measurement"] == "L"
    assert allowance.attributes["resets"] == "day" and allowance.attributes["rate_above"] == pytest.approx(4.89)
    assert allowance.attributes["allowance_this_bill"] == 2400 and allowance.attributes["used_this_bill"] == 3000
    # The step reached: step 2, as the price (3,000 L past 2,400 L allowed so far)
    step = hass.states.get("sensor.uta_water_current_step")
    assert step.state == "2" and step.attributes["rate"] == pytest.approx(4.89)
    assert step.attributes["used_this_bill"] == 3000 and step.attributes["step_ends_at"] is None
    # The name says how often it resets; the entity ID doesn't (it can't follow a plan)
    assert allowance.attributes["friendly_name"] == "Water Tariff Step 1 Allowance (Daily)"
    registry = er.async_get(hass)
    for diagnostic in ("sensor.uta_water_meter_size", "sensor.uta_water_step_1_allowance",
                       "sensor.uta_water_current_step"):
        assert registry.async_get(diagnostic).entity_category == EntityCategory.DIAGNOSTIC
        assert "state_class" not in hass.states.get(diagnostic).attributes  # no long-term statistics
        assert registry.async_get(diagnostic).options["sensor"]["suggested_display_precision"] == 0  # 800 L, not 800.00
    for gone in ("sensor.uta_water_usage", "sensor.uta_water_usage_cost_total", "sensor.uta_water_fixed_charges_total",
                 "sensor.uta_water_bill_total", "number.uta_water_meter_reading"):
        assert hass.states.get(gone) is None, gone
    # The plan entry's own figures follow the home's settings
    assert _num(hass, f"sensor.{SLUG}_fixed_charges") == pytest.approx(fixed_day, abs=1e-5)
    assert _num(hass, f"sensor.{SLUG}_import_price") == pytest.approx(4.89)

    # A device of its own on Active Tariff; water only: no Electricity Tariff device and no "no active plan" repair
    device = _device(hass, "active_water_tariff")
    assert device.name == "Water Tariff"
    assert _device(hass, ACTIVE_UNIQUE_ID) is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, "no_active_plan") is None
    assert hass.states.get("sensor.uta_water_import_price").attributes["friendly_name"] == "Water Tariff Usage Price"


async def test_a_larger_meter_and_no_sewer(hass, sydney, freezer, water_entry, goulburn):
    _hub(hass, water_entry, **{CONF_WATER_METER_MM: 25, CONF_WATER_SEWERED: False})
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", water_entry)
    hass.states.async_set(METER, "103000", LITRES)
    await hass.async_block_till_done()
    # 25 mm: the larger access charge, no sewerage; a 1.3 kL a day allowance (3 kL in 3 days stays in step 1)
    assert _num(hass, "sensor.uta_water_fixed_charges_rate") == pytest.approx(347 / 365, abs=1e-5)
    assert _num(hass, "sensor.uta_water_import_price") == pytest.approx(3.61)
    assert hass.states.get("sensor.uta_water_meter_size").state == "25"
    assert hass.states.get("sensor.uta_water_step_1_allowance").state == "1300"
    step = hass.states.get("sensor.uta_water_current_step")  # 3 kL of 3.9 kL so far: still step 1
    assert step.state == "1" and step.attributes["step_ends_at"] == 3900 and step.attributes["left_before_next_step"] == 900


async def test_optional_charges_skipped(hass, sydney, freezer):
    """Sydney Water: stormwater only for homes in a stormwater area."""
    plan = _plan(SYDNEY_FILE)
    entry = MockConfigEntry(domain=DOMAIN, version=2, title="Sydney Water - Residential",
                            data={CONF_KIND: KIND_PLAN, CONF_SLUG: "uta_sydneywater_residential"},
                            options={CONF_PLAN: plan, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}})
    entry.add_to_hass(hass)
    _hub(hass, entry, **{CONF_WATER_METER_MM: None, CONF_WATER_SKIP: ["stormwater"]})
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", entry)
    charges = hass.states.get("sensor.uta_water_fixed_charges_rate").attributes["charges"]
    assert set(charges) == {"water_access", "sewerage"}  # wastewater, Sydney Water's word
    assert charges["water_access"]["per_day"] == pytest.approx(26.65 / 92, abs=1e-4)
    # One price for every meter and no steps: those diagnostics aren't made at all (not left unavailable)
    for absent in ("sensor.uta_water_meter_size", "sensor.uta_water_step_1_allowance", "sensor.uta_water_current_step"):
        assert hass.states.get(absent) is None, absent
        assert er.async_get(hass).async_get(absent) is None, absent


async def test_a_water_plan_first_sets_up_the_water_tariff(hass, sydney, goulburn):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SOURCE: SOURCE_PASTE})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PLAN_JSON: json.dumps(goulburn)})
    assert result["step_id"] == "water_meter"  # the home's settings, not the electricity sensors
    sizes = [o["value"] for o in result["data_schema"].schema[CONF_WATER_METER_MM].config["options"]]
    assert sizes[:3] == ["20", "25", "32"]
    assert result["description_placeholders"]["plan"] == "Goulburn Mulwaree Council - Goulburn"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        CONF_WATER_METER_MM: "25", CONF_WATER_SEWERED: True,
        "water_billing_mode": "reads", "water_billing_day": 1, "water_billing_every": 91})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    hub = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get(CONF_KIND) == KIND_ACTIVE)
    assert hub.options[CONF_WATER_ACTIVE_ENTRY] == result["result"].entry_id
    assert hub.options[CONF_WATER_METER_MM] == 25
    assert hass.states.get("sensor.uta_water_import_price") is not None
    assert hass.states.get("sensor.uta_grid_import_price") is None  # no electricity
    # Its settings open straight on water
    result = await hass.config_entries.options.async_init(hub.entry_id)
    assert result["step_id"] == "water"
    hass.config_entries.options.async_abort(result["flow_id"])
    # A water plan entry's own options: no Share (water goes through a water request)
    result = await hass.config_entries.options.async_init(hub.options[CONF_WATER_ACTIVE_ENTRY])
    assert "share" not in result["menu_options"]


async def test_water_plan_from_the_library(hass, sydney, goulburn, aioclient_mock):
    """Fuel Water reads the water index and postcode table; the plan goes on to the home's settings."""
    mock_library(aioclient_mock, [{"file": "plans/AU/Electricity/NSW/A/A-Plan-NSW-Essential-20260701.json",
                                   "country": "AU", "region": "NSW", "dnsp": "Essential Energy", "retailer": "A",
                                   "plan": "Plan", "effective_from": "2026-07-01"}])  # the first form's countries
    entry = {"file": GOULBURN_FILE, "country": "AU", "region": "NSW", "dnsp": "Goulburn",
             "retailer": "Goulburn Mulwaree Council", "plan": "Residential", "plan_id": None,
             "customer_type": "residential", "effective_from": "2026-07-01", "effective_to": None}
    mock_library(aioclient_mock, [entry], fuel="water")
    aioclient_mock.get(LIBRARY_BASE_URL + LIBRARY_POSTCODES_BY_FUEL["water"].format(country="AU"),
                       text=json.dumps({"format": "uta_postcodes", "postcodes": {"2580": {"Goulburn": 1}}}))
    aioclient_mock.get(LIBRARY_BASE_URL + GOULBURN_FILE, text=json.dumps(goulburn))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SOURCE: "library"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"fuel": "water", "customer_type": "residential", "country": "au"})
    assert result["step_id"] == "library_postcode"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"postcode": "2580"})
    assert result["step_id"] == "library_retailer"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"retailer": "Goulburn Mulwaree Council"})
    assert result["step_id"] == "library_plan"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"library_file": GOULBURN_FILE})
    assert result["step_id"] == "water_meter"


def test_quarter_starts_and_fixed_between():
    assert water.quarter_starts(date(2026, 12, 15), date(2027, 4, 1)) == [date(2027, 1, 1), date(2027, 4, 1)]
    fixed = water.Fixed("water_access", "Water access", "water", "water_bill", 221 / 365, unit="per_year")
    assert water.fixed_between(fixed, date(2026, 12, 1), date(2026, 12, 31)) == pytest.approx(31 * 221 / 365)
    assert water.fixed_between(fixed, date(2026, 12, 1), date(2027, 1, 1), "quarterly") == pytest.approx(221 / 4)
    daily = water.Fixed("x", "X", "other", "water_bill", 2.0, unit="per_day")  # per-day charges stay by the day
    assert water.fixed_between(daily, date(2026, 12, 1), date(2026, 12, 10), "quarterly") == pytest.approx(20.0)


async def _dashboard(hass, *sources) -> None:
    from homeassistant.components.energy.data import async_get_manager  # noqa: PLC0415

    manager = await async_get_manager(hass)
    manager.data = {"energy_sources": list(sources)}


async def test_the_energy_dashboards_water_meter_is_suggested(hass, sydney, goulburn):
    """A water meter already in the Energy dashboard is suggested, so the Water Tariff counts the same one."""
    hass.states.async_set("sensor.house_water", "1234", LITRES)
    hass.states.async_set("sensor.gas_main", "10", {"unit_of_measurement": "m³", "device_class": "gas"})
    await _dashboard(hass, {"type": "gas", "stat_energy_from": "sensor.gas_main"},
                     {"type": "water", "stat_energy_from": "sensor.house_water"})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SOURCE: SOURCE_PASTE})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PLAN_JSON: json.dumps(goulburn)})
    assert result["step_id"] == "water_meter"
    assert result["description_placeholders"]["found"] == "Energy dashboard"
    field = next(k for k in result["data_schema"].schema if k == CONF_WATER_SENSOR)
    assert field.description == {"suggested_value": "sensor.house_water"}


async def test_no_suggestion_without_a_readable_meter(hass, sydney):
    from custom_components.utility_tariff_assistant.meters import async_dashboard_meter  # noqa: PLC0415

    hass.states.async_set("sensor.flow_rate", "3", {"unit_of_measurement": "L/min"})  # a flow rate isn't a meter
    await _dashboard(hass, {"type": "water", "stat_energy_from": "sensor.flow_rate"},
                     {"type": "water", "stat_energy_from": "external:water"})  # a statistic, not an entity
    assert await async_dashboard_meter(hass, "water") is None
    hass.states.async_set("sensor.gas_mj", "10", {"unit_of_measurement": "MJ"})
    await _dashboard(hass, {"type": "gas", "stat_energy_from": "sensor.gas_mj"})
    assert await async_dashboard_meter(hass, "gas") == "sensor.gas_mj"


async def test_settings_apply_whichever_entry_sets_up_first(hass, sydney, freezer, water_entry):
    """Active Tariff set up before the plan entry (newer Home Assistant can): the first values already use the
    home's settings, not the defaults."""
    hub = _hub(hass, water_entry, **{CONF_WATER_METER_MM: 25})
    freezer.move_to("2026-12-30T09:00:00+11:00")
    hass.states.async_set(METER, "100000", LITRES)
    await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    attributes = hass.states.get("sensor.uta_water_fixed_charges_rate").attributes
    assert attributes["meter_mm"] == 25


# ----- the request link (v1.5.2) --------------------------------------------


async def test_report_this_areas_prices(hass, sydney, freezer, water_entry):
    from urllib.parse import parse_qs, urlsplit  # noqa: PLC0415

    _hub(hass, water_entry, **{CONF_WATER_METER_MM: 25})
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", water_entry)
    result = await hass.config_entries.options.async_init(water_entry.entry_id)
    assert "report" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "report"})
    assert result["step_id"] == "report"
    query = parse_qs(urlsplit(result["description_placeholders"]["url"]).query)
    assert query["provider"] == ["Goulburn Mulwaree Council"] and query["meter-size"] == ["25mm"]
    data = json.loads(query["data"][0])
    assert data["access"] == {"rate": 221.0, "unit": "per_year", "billed_on": "water_bill"}
    assert data["effective_from"] == "2026-07-01"


# ----- meter readings by hand and the Meter Reading (maintainer 2026-12-19) ---------------------------------------



async def test_a_quarterly_allowance_is_named_so(hass, sydney, freezer):
    """Riverina Water's first step resets each quarter: the name says so, the entity ID stays the same."""
    plan = _plan("plans/AU/Water/NSW/RiverinaWater/RiverinaWater-Residential-NSW-RiverinaWater-20260701.json")
    entry = MockConfigEntry(domain=DOMAIN, version=2, title="Riverina Water - Residential",
                            data={CONF_KIND: KIND_PLAN, CONF_SLUG: "uta_riverinawater_residential"},
                            options={CONF_PLAN: plan, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}})
    entry.add_to_hass(hass)
    _hub(hass, entry)
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", entry)
    allowance = hass.states.get("sensor.uta_water_step_1_allowance")
    assert allowance.attributes["friendly_name"] == "Water Tariff Step 1 Allowance (Quarterly)"
    assert allowance.attributes["resets"] == "quarter" and "allowance_this_bill" not in allowance.attributes


async def test_switching_to_a_plan_without_steps_removes_the_step_sensors(hass, sydney, freezer, water_entry):
    """Choosing another water plan reloads the Water Tariff: diagnostics that don't apply to it go from the registry,
    and come back with the same entity IDs on a plan they apply to."""
    sydney_entry = MockConfigEntry(domain=DOMAIN, version=2, title="Sydney Water - Residential",
                                   data={CONF_KIND: KIND_PLAN, CONF_SLUG: "uta_sydneywater_residential"},
                                   options={CONF_PLAN: _plan(SYDNEY_FILE), CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_PASTE}})
    sydney_entry.add_to_hass(hass)
    hub = _hub(hass, water_entry)
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", water_entry)
    registry = er.async_get(hass)
    assert registry.async_get("sensor.uta_water_current_step") is not None

    await hass.services.async_call("select", "select_option", {"entity_id": "select.uta_water_active_tariff_plan",
                                                               "option": "Sydney Water - Residential"}, blocking=True)
    await hass.async_block_till_done()
    for gone in ("sensor.uta_water_meter_size", "sensor.uta_water_step_1_allowance", "sensor.uta_water_current_step"):
        assert registry.async_get(gone) is None, gone

    await hass.services.async_call("select", "select_option", {"entity_id": "select.uta_water_active_tariff_plan",
                                                               "option": "Goulburn Mulwaree Council - Residential"},
                                   blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.uta_water_current_step") is not None
    assert hass.states.get("sensor.uta_water_step_1_allowance").state == "800"
    assert hub.options[CONF_WATER_ACTIVE_ENTRY] == water_entry.entry_id
