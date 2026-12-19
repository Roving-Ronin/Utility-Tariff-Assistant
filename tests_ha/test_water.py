"""Water in Home Assistant: the Water Tariff device on Active Tariff and water plan entries (v1.5.0)."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import pytest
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
    CONF_WATER_FIXED_BILLING,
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


async def test_water_tariff_counts_the_meter_and_prices_the_bill(hass, sydney, freezer, water_entry, goulburn):
    _hub(hass, water_entry)
    await _start(hass, freezer, "2026-11-20T09:00:00+11:00", water_entry)  # set up before this bill started
    freezer.move_to("2026-12-03T09:00:00+11:00")
    async_fire_time_changed(hass)  # the midnights passed: the November bill closes
    await hass.async_block_till_done()
    hass.states.async_set(METER, "103000", LITRES)  # 3 kL
    await hass.async_block_till_done()

    assert _num(hass, "sensor.uta_water_usage") == pytest.approx(3.0)
    # This bill so far, 1-3 December: Goulburn's 0.8 kL a day x 3 days at $3.61, the rest at $4.89
    expected = water.usage_cost(goulburn, 3.0, 3, True, 20).total
    assert expected == pytest.approx(2.4 * 3.61 + 0.6 * 4.89)
    assert _num(hass, "sensor.uta_water_usage_cost_total") == pytest.approx(expected, abs=1e-4)
    fixed_day = (221 + 864) / 365
    assert _num(hass, "sensor.uta_water_fixed_charges_rate") == pytest.approx(fixed_day, abs=1e-5)
    assert _num(hass, "sensor.uta_water_fixed_charges_total") == pytest.approx(3 * fixed_day, abs=1e-4)
    assert _num(hass, "sensor.uta_water_fixed_charges_today") == pytest.approx(fixed_day, abs=1e-4)
    assert _num(hass, "sensor.uta_water_bill_total") == pytest.approx(expected + 3 * fixed_day, abs=1e-4)
    # Past the allowance: the second step's price; m³ is kL, for the Energy dashboard's water cost
    price = hass.states.get("sensor.uta_water_import_price")
    assert float(price.state) == pytest.approx(4.89) and price.attributes["unit_of_measurement"] == "AUD/m³"
    charges = hass.states.get("sensor.uta_water_fixed_charges_total").attributes["charges"]
    assert set(charges) == {"water_access", "sewerage"}
    # The November bill (counting from 20 November) closed into the lifetime totals
    lifetime = _num(hass, "sensor.uta_water_fixed_charges_lifetime")
    assert lifetime == pytest.approx((11 + 3) * fixed_day, abs=1e-3)
    assert hass.states.get("select.uta_water_active_tariff_plan").state == "Goulburn Mulwaree Council - Residential"
    # The plan entry's own figures follow the home's settings
    assert _num(hass, f"sensor.{SLUG}_fixed_charges") == pytest.approx(fixed_day, abs=1e-5)
    assert _num(hass, f"sensor.{SLUG}_import_price") == pytest.approx(4.89)

    # A device of its own on Active Tariff; water only: no Electricity Tariff device and no "no active plan" repair
    device = _device(hass, "active_water_tariff")
    assert device.name == "Water Tariff"
    assert _device(hass, ACTIVE_UNIQUE_ID) is None
    assert ir.async_get(hass).async_get_issue(DOMAIN, "no_active_plan") is None
    registry = er.async_get(hass)
    assert registry.async_get("sensor.uta_water_bill_total").unique_id == "active_water_tariff_bill_total"
    assert hass.states.get("sensor.uta_water_bill_total").attributes["friendly_name"] == "Water Tariff Water Bill - Total"


async def test_a_larger_meter_and_no_sewer(hass, sydney, freezer, water_entry, goulburn):
    _hub(hass, water_entry, **{CONF_WATER_METER_MM: 25, CONF_WATER_SEWERED: False})
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", water_entry)
    hass.states.async_set(METER, "103000", LITRES)
    await hass.async_block_till_done()
    # 25 mm: the larger access charge, no sewerage; a 1.3 kL a day allowance (3 kL in 3 days stays in step 1)
    assert _num(hass, "sensor.uta_water_fixed_charges_rate") == pytest.approx(347 / 365, abs=1e-5)
    assert _num(hass, "sensor.uta_water_import_price") == pytest.approx(3.61)


async def test_quarterly_fixed_charges_come_in_advance(hass, sydney, freezer, water_entry):
    """A council that bills a quarter of each yearly charge every calendar quarter: on 1 January, the quarter."""
    _hub(hass, water_entry, **{CONF_WATER_FIXED_BILLING: "quarterly"})
    await _start(hass, freezer, "2026-12-30T09:00:00+11:00", water_entry)
    assert _num(hass, "sensor.uta_water_fixed_charges_total") == pytest.approx(0.0)  # no quarter started yet
    freezer.move_to("2027-01-01T00:00:05+11:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _num(hass, "sensor.uta_water_fixed_charges_total") == pytest.approx((221 + 864) / 4, abs=1e-3)
    assert _num(hass, "sensor.uta_water_fixed_charges_today") == pytest.approx((221 + 864) / 4, abs=1e-3)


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


async def test_a_water_plan_first_sets_up_the_water_tariff(hass, sydney, goulburn):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SOURCE: SOURCE_PASTE})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PLAN_JSON: json.dumps(goulburn)})
    assert result["step_id"] == "water_meter"  # the home's settings, not the electricity sensors
    sizes = [o["value"] for o in result["data_schema"].schema[CONF_WATER_METER_MM].config["options"]]
    assert sizes[:3] == ["20", "25", "32"]
    assert result["description_placeholders"]["plan"] == "Goulburn Mulwaree Council - Goulburn"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        CONF_WATER_METER_MM: "25", CONF_WATER_SEWERED: True, CONF_WATER_FIXED_BILLING: "quarterly",
        "water_billing_mode": "reads", "water_billing_day": 1, "water_billing_every": 91})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    hub = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get(CONF_KIND) == KIND_ACTIVE)
    assert hub.options[CONF_WATER_ACTIVE_ENTRY] == result["result"].entry_id
    assert hub.options[CONF_WATER_METER_MM] == 25 and hub.options[CONF_WATER_FIXED_BILLING] == "quarterly"
    assert hass.states.get("sensor.uta_water_bill_total") is not None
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
    hub = _hub(hass, water_entry, **{CONF_WATER_FIXED_BILLING: "quarterly"})
    freezer.move_to("2026-12-30T09:00:00+11:00")
    hass.states.async_set(METER, "100000", LITRES)
    await hass.config_entries.async_setup(hub.entry_id)
    await hass.async_block_till_done()
    assert _num(hass, "sensor.uta_water_fixed_charges_total") == pytest.approx(0.0)  # quarterly: none yet
    attributes = hass.states.get("sensor.uta_water_fixed_charges_rate").attributes
    assert attributes["fixed_billing"] == "quarterly"


# ----- part 3: bills entered and read, and the request link (v1.5.2) --------------------------------------------


def _hub_no_meter(hass, water_entry):
    hub = _hub(hass, water_entry, **{CONF_WATER_SENSOR: None, "water_billing_starts": []})
    return hub


async def _start_no_meter(hass, freezer, entry) -> None:
    freezer.move_to("2026-12-05T09:00:00+11:00")
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_enter_a_water_bill_without_a_meter(hass, sydney, freezer, water_entry, goulburn):
    hub = _hub_no_meter(hass, water_entry)
    await _start_no_meter(hass, freezer, water_entry)
    result = await hass.services.async_call(
        DOMAIN, "enter_water_bill", {"start": "2026-10-01", "end": "2026-12-02", "usage_kl": 30},
        blocking=True, return_response=True)
    days = 63
    usage = water.usage_cost(goulburn, 30.0, days, True, 20).total
    assert usage == pytest.approx(30 * 3.61)  # 30 kL is under 0.8 kL a day x 63 days
    assert result["kl"] == 30 and result["usage_cost"] == pytest.approx(usage, abs=0.01)
    assert result["fixed_charges"] == pytest.approx(days * (221 + 864) / 365, abs=0.01)
    # The bill is a bill period; the next starts the day after it
    assert hub.options["water_billing_starts"][-2:] == ["2026-10-01", "2026-12-03"]
    await hass.async_block_till_done()
    assert _num(hass, "sensor.uta_water_usage_cost_lifetime") == pytest.approx(usage, abs=0.01)
    # The same bill again replaces it (no day counted twice)
    await hass.services.async_call(DOMAIN, "enter_water_bill", {
        "start": "2026-10-01", "end": "2026-12-02", "start_read": 1000, "end_read": 1030}, blocking=True)
    await hass.async_block_till_done()
    assert _num(hass, "sensor.uta_water_usage_cost_lifetime") == pytest.approx(usage, abs=0.01)


async def test_bad_water_bills_are_refused(hass, sydney, freezer, water_entry):
    from homeassistant.exceptions import ServiceValidationError  # noqa: PLC0415

    _hub_no_meter(hass, water_entry)
    await _start_no_meter(hass, freezer, water_entry)
    for data in ({"start": "2026-11-01", "end": "2026-10-01", "usage_kl": 3},  # ends before it starts
                 {"start": "2026-10-01", "end": "2026-12-02"},  # no kL and no reads
                 {"start": "2026-10-01", "end": "2026-12-02", "start_read": 10, "end_read": 5}):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "enter_water_bill", data, blocking=True, return_response=True)


async def test_read_a_water_bill(hass, sydney, freezer, water_entry):
    """The AI Task entity's reading: figures only, a request link that the request workflow accepts, entered on ask."""
    import sys  # noqa: PLC0415
    from urllib.parse import parse_qs, urlsplit  # noqa: PLC0415

    from homeassistant.core import SupportsResponse  # noqa: PLC0415

    _hub_no_meter(hass, water_entry)
    await _start_no_meter(hass, freezer, water_entry)
    asked = {}

    async def generate_data(call):
        asked.update(call.data)
        return {"data": {"start": "2026-10-01", "end": "2026-12-02", "start_read": 1000, "end_read": 1030,
                         "usage_kl": 30, "usage_rate": 3.61, "usage_rate_2": 4.89, "step_limit_kl_per_day": 0.8,
                         "access_rate": 221, "access_unit": "per_year", "sewerage_rate": 864,
                         "sewerage_unit": "per_year", "amount": 603.45, "meter_mm": 20,
                         "provider": "Goulburn Mulwaree Council", "name": "A. Person", "address": "1 Some St"}}

    hass.services.async_register("ai_task", "generate_data", generate_data, supports_response=SupportsResponse.ONLY)
    result = await hass.services.async_call(
        DOMAIN, "read_water_bill", {"bill": {"media_content_id": "media-source://media_source/local/bill.pdf",
                                             "media_content_type": "application/pdf"}, "enter": True},
        blocking=True, return_response=True)
    assert "name" not in asked["structure"] and "address" not in asked["structure"]  # never asked for
    assert "name" not in result["read"] and "address" not in result["read"]  # and dropped if the AI gives them
    assert result["entered"]["kl"] == 30
    query = parse_qs(urlsplit(result["request_link"]).query)
    assert query["template"] == ["water_rates.yml"] and query["provider"] == ["Goulburn Mulwaree Council"]
    assert query["state"] == ["NSW"] and query["meter-size"] == ["20mm"] and query["sewer"] == ["Yes"]
    assert "postcode" not in query  # Active Tariff's postcode stays in Home Assistant
    data = json.loads(query["data"][0])
    assert data["usage"] == {"steps": [{"up_to_kl": 0.8, "rate": 3.61}, {"rate": 4.89}], "reset": "day"}
    # The request workflow's own checker takes these figures as they are
    sys.path.insert(0, str(PLANS.parent / "scripts"))
    import water_request  # noqa: PLC0415

    cleaned, problems = water_request.clean_figures(data)
    assert problems == [] and cleaned["access"]["rate"] == 221 and cleaned["charges"][0]["kind"] == "sewerage"


async def test_reading_needs_an_ai_task(hass, sydney, freezer, water_entry):
    from homeassistant.exceptions import ServiceValidationError  # noqa: PLC0415

    _hub_no_meter(hass, water_entry)
    await _start_no_meter(hass, freezer, water_entry)
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(DOMAIN, "read_water_bill", {"bill": {"media_content_id": "x"}},
                                       blocking=True, return_response=True)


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


async def _water_reading(hass, reading: float, day: str | None = None, **extra) -> dict:
    data = {"reading": reading} | ({"date": day} if day else {}) | extra
    response = await hass.services.async_call(DOMAIN, "record_water_meter_reading", data, blocking=True,
                                              return_response=True)
    await hass.async_block_till_done()
    return response


async def test_water_meter_readings_by_hand(hass, sydney, freezer, water_entry, goulburn):
    """No water meter sensor: the first reading is the starting point, the next spreads the kL since over the days
    after it; the Meter Reading shows the last reading and takes a new one; correct only moves it, counting nothing."""
    _hub_no_meter(hass, water_entry)
    await _start_no_meter(hass, freezer, water_entry)  # 5 December
    assert hass.states.get("sensor.uta_water_usage").state == "unavailable"
    assert hass.states.get("number.uta_water_meter_reading").state == "unknown"
    assert (await _water_reading(hass, 1000.0, "2026-12-01"))["first_reading"]
    assert _num(hass, "number.uta_water_meter_reading") == 1000.0
    assert (await _water_reading(hass, 1004.0))["used_kl"] == pytest.approx(4.0)  # 2-5 December, 1 kL a day
    assert _num(hass, "sensor.uta_water_usage") == pytest.approx(4.0)
    # Today's cost: the bill (calendar month so far) less yesterday's, steps over the bill's days
    assert _num(hass, "sensor.uta_water_usage_cost_today") == pytest.approx(
        water.usage_cost(goulburn, 4.0, 5, True, 20).total - water.usage_cost(goulburn, 3.0, 4, True, 20).total,
        abs=0.01)
    # The Meter Reading box is a reading too
    await hass.services.async_call("number", "set_value", {"entity_id": "number.uta_water_meter_reading",
                                                           "value": 1006.0}, blocking=True)
    await hass.async_block_till_done()
    assert _num(hass, "sensor.uta_water_usage") == pytest.approx(6.0)
    assert hass.states.get("number.uta_water_meter_reading").attributes["last_reading_date"] == "2026-12-05"
    with pytest.raises(Exception, match="correct the reading only"):  # noqa: B017
        await _water_reading(hass, 1005.0)
    # A new meter reading 0: moved, nothing counted, and the next reading counts from it
    assert (await _water_reading(hass, 0.0, correct_only=True))["corrected"]
    assert _num(hass, "sensor.uta_water_usage") == pytest.approx(6.0)
    assert _num(hass, "number.uta_water_meter_reading") == 0.0
    assert (await _water_reading(hass, 0.5))["used_kl"] == pytest.approx(0.5)


async def test_water_meter_reading_lines_up_a_sensor(hass, sydney, freezer, water_entry):
    """With a meter sensor, the dial's figure only lines the Meter Reading up (an offset): usage is the sensor's."""
    _hub(hass, water_entry)
    await _start(hass, freezer, "2026-12-03T09:00:00+11:00", water_entry)  # the meter at 100000 L
    assert _num(hass, "number.uta_water_meter_reading") == pytest.approx(100.0)
    await hass.services.async_call("number", "set_value", {"entity_id": "number.uta_water_meter_reading",
                                                           "value": 102.5}, blocking=True)
    await hass.async_block_till_done()
    assert _num(hass, "number.uta_water_meter_reading") == pytest.approx(102.5)
    hass.states.async_set(METER, "101000", LITRES)  # +1 kL
    await hass.async_block_till_done()
    assert _num(hass, "number.uta_water_meter_reading") == pytest.approx(103.5)
    assert _num(hass, "sensor.uta_water_usage") == pytest.approx(1.0)  # the sensor's, not the offset
    state = hass.states.get("number.uta_water_meter_reading")
    assert state.attributes["calibrations"][-1]["drift"] == pytest.approx(2.5)
    assert state.attributes["unit_of_measurement"] == "kL"
    with pytest.raises(Exception, match="meter sensor is set"):  # noqa: B017
        await _water_reading(hass, 200.0)


async def test_a_bills_reads_are_definitive(hass, sydney, freezer, water_entry):
    """Hand readings never change an entered bill's days, and a bill entered after them re-spreads only the days
    after its end, from its end read to the last reading (maintainer 2026-12-19)."""
    hub = _hub_no_meter(hass, water_entry)
    await _start_no_meter(hass, freezer, water_entry)  # 5 December
    await _water_reading(hass, 1000.0, "2026-12-01")
    await _water_reading(hass, 1010.0)  # 2.5 kL a day over 2-5 December
    await hass.services.async_call(DOMAIN, "enter_water_bill", {
        "start": "2026-12-01", "end": "2026-12-03", "start_read": 1000, "end_read": 1003}, blocking=True)
    await hass.async_block_till_done()
    days = hass.config_entries.async_get_entry(hub.entry_id).runtime_data.water.days
    assert sum(v for d, v in days.items() if d <= date(2026, 12, 3)) == pytest.approx(3.0)  # the bill's 3 kL
    assert days[date(2026, 12, 4)] == pytest.approx(3.5) and days[date(2026, 12, 5)] == pytest.approx(3.5)  # 1010 - 1003
    assert _num(hass, "number.uta_water_meter_reading") == 1010.0  # the last reading still stands
