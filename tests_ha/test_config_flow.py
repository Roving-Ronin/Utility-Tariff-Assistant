"""Config and options flow tests."""

from __future__ import annotations

from datetime import date
import json

import pytest

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.utility_tariff_assistant.const import (
    CONF_POSTCODE,
    LIBRARY_POSTCODES,
    CONF_ACTIVE_ENTRY,
    CONF_KIND,
    CONF_SLUG,
    KIND_ACTIVE,
    KIND_PLAN,
    CONF_BILLING_DAY,
    CONF_IMPORT_SENSOR,
    CONF_LIBRARY_FILE,
    CONF_PLAN,
    CONF_PLAN_JSON,
    CONF_PLAN_SOURCE,
    CONF_SOURCE,
    DOMAIN,
    LIBRARY_BASE_URL,
    LIBRARY_MANIFEST,
    SOURCE_LIBRARY,
    SOURCE_PASTE,
)

from .conftest import EXPORT, IMPORT, PLAN_FILE, mock_library, through_meters


async def _start(hass, source: str):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SOURCE: source}
    )


async def test_paste_flow_creates_entry(hass, sydney, plan_data):
    result = await _start(hass, SOURCE_PASTE)
    assert result["step_id"] == "paste"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PLAN_JSON: json.dumps(plan_data)}
    )
    # The first plan asks for Active tariff's energy sensors, so they aren't missed
    result = await through_meters(hass, result, import_sensor=IMPORT, export_sensor=EXPORT)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "CovaU - SolarMax TOU"  # retailer - plan, without customer type or network
    assert result["data"] == {CONF_KIND: KIND_PLAN, CONF_SLUG: "uta_covau_solarmaxtou"}
    assert result["options"][CONF_PLAN]["plan"] == "SolarMax Residential TOU"
    await hass.async_block_till_done()
    # The first plan creates Active tariff, with it in use
    hub = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get(CONF_KIND) == KIND_ACTIVE)
    assert hub.title == "Active Tariff"
    assert hub.options[CONF_ACTIVE_ENTRY] == result["result"].entry_id
    assert hub.options["import_sensor"] == IMPORT and hub.options["export_sensor"] == EXPORT
    assert "backfill" not in hub.data  # backfilled once at setup (here no recorder: nothing to do)
    assert hass.states.get("sensor.uta_grid_import_price") is not None

    # A second plan doesn't ask again
    result = await _start(hass, SOURCE_PASTE)
    second = {**plan_data, "plan": "Second Plan", "plan_id": "COV9999999MRE1"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PLAN_JSON: json.dumps(second)})
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_paste_bad_json(hass, sydney):
    result = await _start(hass, SOURCE_PASTE)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PLAN_JSON: "{not json"}
    )
    assert result["errors"] == {"base": "invalid_json"}


async def test_paste_invalid_plan(hass, sydney, plan_data):
    plan_data["import"]["periods"][-1]["default"] = False  # no default period
    result = await _start(hass, SOURCE_PASTE)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PLAN_JSON: json.dumps(plan_data)}
    )
    assert result["errors"] == {"base": "invalid_plan"}
    assert result["description_placeholders"]["detail"]


INDEX = {
    "plans": [
        {"file": "plans/AU/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20260701.json", "country": "AU",
         "region": "NSW", "dnsp": "Essential Energy", "retailer": "CovaU", "plan": "SolarMax Residential TOU",
         "plan_id": "COV1117612MRE3", "effective_from": "2026-07-01"},
        {"file": "plans/AU/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20250701.json", "country": "AU",
         "region": "NSW", "dnsp": "Essential Energy", "retailer": "CovaU", "plan": "SolarMax Residential TOU",
         "effective_from": "2025-07-01"},
        # Ended (an old version, and a plan withdrawn from Energy Made Easy): never offered
        {"file": "plans/AU/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20240701.json", "country": "AU",
         "region": "NSW", "dnsp": "Essential Energy", "retailer": "CovaU", "plan": "SolarMax Residential TOU",
         "effective_from": "2024-07-01", "effective_to": "2025-06-30"},
        {"file": "plans/AU/QLD/Gone/Gone-Plan-QLD-Energex-20250701.json", "country": "AU", "region": "QLD",
         "dnsp": "Energex", "retailer": "Gone", "plan": "Plan", "effective_from": "2025-07-01",
         "effective_to": "2026-01-31"},
        {"file": "plans/AU/NSW/Other/Other-Plan-NSW-Ausgrid-20260701.json", "country": "AU", "region": "NSW",
         "dnsp": "Ausgrid", "retailer": "Other", "plan": "Plan", "effective_from": "2026-07-01"},
        {"file": "plans/AU/VIC/X/X-Y-VIC-Jemena-20260701.json", "country": "AU", "region": "VIC",
         "dnsp": "Jemena", "retailer": "X", "plan": "Y", "effective_from": "2026-07-01"},
        # Business only: hidden from a residential search
        {"file": "plans/AU/SA/B/B-Biz-SA-SAPowerNetworks-20260701.json", "country": "AU", "region": "SA",
         "dnsp": "SA Power Networks", "retailer": "B", "plan": "Biz", "customer_type": "business",
         "effective_from": "2026-07-01"},
    ]
}


def _suggested(result, key):
    for field_key in result["data_schema"].schema:
        if str(field_key) == key:
            return (field_key.description or {}).get("suggested_value")
    raise KeyError(key)


def _options(result, key):
    """The option values offered by a select field in a form."""
    for field_key, sel in result["data_schema"].schema.items():
        if str(field_key) == key:
            return [o["value"] if isinstance(o, dict) else o for o in sel.config["options"]]
    raise KeyError(key)


async def test_library_flow(hass, sydney, aioclient_mock):
    file = INDEX["plans"][0]["file"]
    mock_library(aioclient_mock, INDEX["plans"])
    # Library feedback fields (newer than some releases) load, and aren't copied into the entry
    plan = json.loads(PLAN_FILE.read_text(encoding="utf-8"))
    plan["confirmations"] = [{"date": "2026-11-21", "by": "octocat", "issue": 34}]
    plan["problems"] = [{"date": "2026-11-22", "issue": 35}]
    aioclient_mock.get(LIBRARY_BASE_URL + file, text=json.dumps(plan))
    result = await _start(hass, SOURCE_LIBRARY)
    assert result["step_id"] == "library"
    assert _options(result, "country") == ["au"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"customer_type": "residential", "country": "au"}
    )
    # Australia: postcode first. No Home zone in Australia and none saved: nothing suggested; blank skips it
    assert result["step_id"] == "library_postcode"
    assert _suggested(result, CONF_POSTCODE) is None
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "library_region"
    assert _options(result, "region") == ["NSW", "VIC"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"region": "NSW"})
    assert result["step_id"] == "library_dnsp"
    assert _options(result, "dnsp") == ["Ausgrid", "Essential Energy"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"dnsp": "Essential Energy"})
    assert result["step_id"] == "library_retailer"
    assert _options(result, "retailer") == ["CovaU"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"retailer": "CovaU"})
    assert result["step_id"] == "library_plan"
    # Newest first
    assert _options(result, CONF_LIBRARY_FILE) == [file, INDEX["plans"][1]["file"]]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_LIBRARY_FILE: file}
    )
    result = await through_meters(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_PLAN_SOURCE] == {
        CONF_SOURCE: SOURCE_LIBRARY,
        CONF_LIBRARY_FILE: file,
    }
    assert "confirmations" not in result["options"][CONF_PLAN]
    assert "problems" not in result["options"][CONF_PLAN]


TYPE_INDEX = [
    {"file": "plans/AU/Electricity/NSW/Other/Other-Flat-NSW-Ausgrid-20260701.json", "country": "AU", "region": "NSW",
     "dnsp": "Ausgrid", "retailer": "Other", "plan": "Flat", "effective_from": "2026-07-01",
     "plan_types": ["Single Rate"]},
    {"file": "plans/AU/Electricity/NSW/Other/Other-TOUCL1-NSW-Ausgrid-20260701.json", "country": "AU",
     "region": "NSW", "dnsp": "Ausgrid", "retailer": "Other", "plan": "TOU (CL1)", "effective_from": "2026-07-01",
     "plan_types": ["Time of Use", "Controlled Load"]},
    {"file": "plans/AU/Electricity/NSW/Other/Other-TOU-NSW-Ausgrid-20260701.json", "country": "AU",
     "region": "NSW", "dnsp": "Ausgrid", "retailer": "Other", "plan": "TOU", "effective_from": "2026-07-01",
     "plan_types": ["Time of Use"]},
    {"file": "plans/AU/Electricity/NSW/Same/Same-TOU-NSW-Ausgrid-20260701.json", "country": "AU",
     "region": "NSW", "dnsp": "Ausgrid", "retailer": "Same", "plan": "TOU", "effective_from": "2026-07-01",
     "plan_types": ["Time of Use"]},
]


async def _to_retailer(hass, aioclient_mock, entries):
    mock_library(aioclient_mock, entries)
    result = await _start(hass, SOURCE_LIBRARY)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"customer_type": "residential", "country": "au"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})  # no postcode
    if result["step_id"] == "library_region":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"region": "NSW"})
    if result["step_id"] == "library_dnsp":
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"dnsp": "Ausgrid"})
    assert result["step_id"] == "library_retailer"
    return result


async def test_library_plan_type_step(hass, sydney, aioclient_mock):
    """After the retailer, Plan type (the plan browser's filter) lists only the types its plans have; the plan list
    follows it (Demand and Controlled Load exactly as ticked), a choice with nothing left says so, and nothing ticked lists every plan."""
    result = await _to_retailer(hass, aioclient_mock, TYPE_INDEX)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"retailer": "Other"})
    assert result["step_id"] == "library_plan_type"
    assert _options(result, "plan_types") == ["single_rate", "time_of_use", "controlled_load"]
    field = next(sel for key, sel in result["data_schema"].schema.items() if str(key) == "plan_types")
    assert field.config["mode"] == "list" and field.config["multiple"]  # tick boxes, not a drop-down
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"plan_types": ["single_rate", "controlled_load"]})
    assert result["errors"] == {"plan_types": "library_no_plan_type"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"plan_types": ["time_of_use"]})
    assert result["step_id"] == "library_plan"
    assert _options(result, CONF_LIBRARY_FILE) == [TYPE_INDEX[2]["file"]]  # Time of Use without controlled load


async def test_library_plan_type_skipped(hass, sydney, aioclient_mock):
    """A retailer whose plans are all one kind goes straight to its plans; nothing ticked lists them all."""
    result = await _to_retailer(hass, aioclient_mock, TYPE_INDEX)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"retailer": "Same"})
    assert result["step_id"] == "library_plan"
    hass.config_entries.flow.async_abort(result["flow_id"])
    aioclient_mock.clear_requests()
    result = await _to_retailer(hass, aioclient_mock, TYPE_INDEX)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"retailer": "Other"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert len(_options(result, CONF_LIBRARY_FILE)) == 3


async def test_library_unreachable(hass, sydney, aioclient_mock):
    aioclient_mock.get(LIBRARY_BASE_URL + LIBRARY_MANIFEST, status=500)
    result = await _start(hass, SOURCE_LIBRARY)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_active_tariff_settings(hass, sydney, entry, hub):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(hub.entry_id)
    assert result["step_id"] == "active"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_ACTIVE_ENTRY: entry.entry_id, CONF_IMPORT_SENSOR: IMPORT, CONF_BILLING_DAY: 3}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hub.options[CONF_BILLING_DAY] == 3
    assert hub.options["export_sensor"] is None
    assert hub.options["forecast_days"] == 3  # the default, stored as a number of days
    # The plan entry was reloaded with the new sensors: export no longer counted
    assert "export" not in entry.runtime_data.ledgers


async def test_active_options_forecast_days(hass, sydney, entry, hub):
    """A drop-down of 1-7 days (maintainer 2026-12-24); the choice is stored as a number."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(hub.entry_id)
    if result["type"] is FlowResultType.MENU:
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "active"})
    field = next(k for k in result["data_schema"].schema if k == "forecast_days")
    assert field.default() == "3"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_ACTIVE_ENTRY: entry.entry_id, CONF_IMPORT_SENSOR: IMPORT, CONF_BILLING_DAY: 15,
                            "forecast_days": "5"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hub.options["forecast_days"] == 5
    assert len(hass.states.get("sensor.uta_grid_import_price").attributes["forecasts"]) == 240


async def test_plan_options_menu(hass, sydney, entry, hub):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["plan", "share"]


async def test_library_business_filter(hass, sydney, aioclient_mock):
    mock_library(aioclient_mock, INDEX["plans"])
    result = await _start(hass, SOURCE_LIBRARY)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"customer_type": "business", "country": "au"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    # Business plans, plus plans that don't say which customer type they're for
    assert _options(result, "region") == ["NSW", "SA", "VIC"]


NETWORKS = {"format": "uta_postcodes", "version": 1, "postcodes": {
    "2580": {"Essential Energy": 900},
    "2620": {"Essential Energy": 2347, "Evoenergy": 755},  # Queanbeyan: a boundary postcode
    "2000": {"Ausgrid": 800},
    "3000": {"CitiPower": 500},  # the library has no VIC plans on CitiPower
}}


async def _to_postcode(hass, aioclient_mock, networks=NETWORKS, customer_type="residential"):
    mock_library(aioclient_mock, INDEX["plans"])
    if networks is None:
        aioclient_mock.get(LIBRARY_BASE_URL + LIBRARY_POSTCODES.format(country="AU"), status=500)
    else:
        aioclient_mock.get(LIBRARY_BASE_URL + LIBRARY_POSTCODES.format(country="AU"), text=json.dumps(networks))
    result = await _start(hass, SOURCE_LIBRARY)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"customer_type": customer_type, "country": "au"}
    )
    assert result["step_id"] == "library_postcode"
    return result


async def test_postcode_one_distributor(hass, sydney, aioclient_mock):
    """One distributor: straight to the retailers; the postcode goes to Active tariff with the first plan."""
    file = INDEX["plans"][0]["file"]
    aioclient_mock.get(LIBRARY_BASE_URL + file, text=PLAN_FILE.read_text(encoding="utf-8"))
    result = await _to_postcode(hass, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTCODE: " 2580 "})
    assert result["step_id"] == "library_retailer"
    assert result["description_placeholders"] == {"region": "NSW", "dnsp": "Essential Energy"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"retailer": "CovaU"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_LIBRARY_FILE: file})
    result = await through_meters(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_POSTCODE] == "2580"
    await hass.async_block_till_done()
    hub = next(e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get("kind") == "active")
    assert hub.options[CONF_POSTCODE] == "2580"

    # The next plan starts from it
    result = await _to_postcode(hass, aioclient_mock)
    assert _suggested(result, CONF_POSTCODE) == "2580"


async def test_postcode_hides_plans_not_sold_there(hass, sydney, aioclient_mock):
    """A plan whose excluded_postcodes has the postcode isn't offered there (AGL's Essential plans skip 2580)."""
    plans = [{**INDEX["plans"][0], "excluded_postcodes": ["2580"]}]
    mock_library(aioclient_mock, plans)
    aioclient_mock.get(LIBRARY_BASE_URL + LIBRARY_POSTCODES.format(country="AU"), text=json.dumps(NETWORKS))
    result = await _start(hass, SOURCE_LIBRARY)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"customer_type": "residential", "country": "au"}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTCODE: "2580"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "library_none_at_postcode"


async def test_postcode_boundary(hass, sydney, aioclient_mock):
    """Two distributors at a postcode, in two states (2620: Essential Energy NSW, Evoenergy ACT): just those, most
    plans first; the one picked sets the state."""
    index = {"plans": INDEX["plans"] + [
        {"file": "plans/AU/ACT/A/A-Evo-ACT-Evoenergy-20260701.json", "country": "AU", "region": "ACT",
         "dnsp": "Evoenergy", "retailer": "A", "plan": "Evo", "effective_from": "2026-07-01"}]}
    mock_library(aioclient_mock, index["plans"])
    aioclient_mock.get(LIBRARY_BASE_URL + LIBRARY_POSTCODES.format(country="AU"), text=json.dumps(NETWORKS))
    result = await _start(hass, SOURCE_LIBRARY)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"customer_type": "residential", "country": "au"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTCODE: "2620"})
    assert result["step_id"] == "library_dnsp"
    assert _options(result, "dnsp") == ["Essential Energy", "Evoenergy"]
    assert result["description_placeholders"] == {"region": "NSW / ACT", "postcode": "2620"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"dnsp": "Evoenergy"})
    assert result["step_id"] == "library_retailer"
    assert result["description_placeholders"] == {"region": "ACT", "dnsp": "Evoenergy"}
    assert _options(result, "retailer") == ["A"]


async def test_postcode_no_known_distributor(hass, sydney, aioclient_mock):
    """The library has none of the postcode's networks: the state's distributors."""
    result = await _to_postcode(hass, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTCODE: "3000"})
    assert result["step_id"] == "library_dnsp"
    assert result["description_placeholders"]["region"] == "VIC"
    assert _options(result, "dnsp") == ["Jemena"]


async def test_postcode_table_unreachable(hass, sydney, aioclient_mock):
    result = await _to_postcode(hass, aioclient_mock, networks=None)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTCODE: "2580"})
    assert result["step_id"] == "library_dnsp"
    assert _options(result, "dnsp") == ["Ausgrid", "Essential Energy"]


async def test_postcode_state_without_plans(hass, sydney, aioclient_mock):
    """A postcode in a state the library has no plans for: choose the state."""
    result = await _to_postcode(hass, aioclient_mock)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTCODE: "4000"})
    assert result["step_id"] == "library_region"


async def test_postcode_invalid(hass, sydney, aioclient_mock):
    result = await _to_postcode(hass, aioclient_mock)
    for text in ("258", "1234", "abcd", "0100"):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_POSTCODE: text})
        assert result["step_id"] == "library_postcode"
        assert result["errors"] == {CONF_POSTCODE: "invalid_postcode"}


async def test_postcode_from_home_zone(hass, sydney, aioclient_mock):
    """Home zone in Goulburn: 2580 suggested, from the shipped ABS table (offline)."""
    await hass.config.async_update(latitude=-34.754, longitude=149.718, country="AU")
    result = await _to_postcode(hass, aioclient_mock)
    assert _suggested(result, CONF_POSTCODE) == "2580"
    # Never set (Home Assistant's default is Amsterdam), or not in Australia: no suggestion
    await hass.config.async_update(latitude=52.37, longitude=4.89, country=None)
    result = await _to_postcode(hass, aioclient_mock)
    assert _suggested(result, CONF_POSTCODE) is None
    await hass.config.async_update(latitude=-34.754, longitude=149.718, country="NZ")
    result = await _to_postcode(hass, aioclient_mock)
    assert _suggested(result, CONF_POSTCODE) is None


async def test_active_tariff_postcode(hass, sydney, entry, hub):
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    base = {CONF_ACTIVE_ENTRY: entry.entry_id, CONF_IMPORT_SENSOR: IMPORT, CONF_BILLING_DAY: 1}
    result = await hass.config_entries.options.async_init(hub.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**base, CONF_POSTCODE: "25800"})
    assert result["errors"] == {CONF_POSTCODE: "invalid_postcode"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**base, CONF_POSTCODE: "2620"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hub.options[CONF_POSTCODE] == "2620"
    result = await hass.config_entries.options.async_init(hub.entry_id)
    assert _suggested(result, CONF_POSTCODE) == "2620"
    result = await hass.config_entries.options.async_configure(result["flow_id"], base)
    assert hub.options[CONF_POSTCODE] is None
    await hass.async_block_till_done()  # the reload the options change starts


def test_postcode_table_path_is_the_countrys():
    """Home Assistant fetches the country's own table, where the Retailer coverage workflow writes it."""
    from pathlib import Path
    rel = LIBRARY_POSTCODES.format(country="AU")
    assert rel == "plans/AU/postcodes.json"
    assert (Path(__file__).resolve().parent.parent / rel).is_file()


# ----- plan ID search ---------------------------------------------------------

ID_INDEX = [
    *INDEX["plans"],
    # One plan ID on two distributors: a choice
    {"file": "plans/AU/NSW/Origin/Origin-Saver-NSW-Ausgrid-20260701.json", "country": "AU", "region": "NSW",
     "dnsp": "Ausgrid", "retailer": "Origin", "plan": "Saver", "plan_id": "ORI1000001MRE2",
     "effective_from": "2026-07-01"},
    {"file": "plans/AU/NSW/Origin/Origin-Saver-NSW-EndeavourEnergy-20260701.json", "country": "AU", "region": "NSW",
     "dnsp": "Endeavour Energy", "retailer": "Origin", "plan": "Saver", "plan_id": "ORI1000001MRE2",
     "effective_from": "2026-07-01"},
    # Only a newer version of AGL1055776MRE4 is in the library
    {"file": "plans/AU/NSW/AGL/AGL-SmartSaver-NSW-EssentialEnergy-20261110.json", "country": "AU", "region": "NSW",
     "dnsp": "Essential Energy", "retailer": "AGL", "plan": "Smart Saver", "plan_id": "AGL1055776MRE5",
     "effective_from": "2026-11-10"},
]


async def _search(hass, text):
    result = await _start(hass, SOURCE_LIBRARY)
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"customer_type": "residential", "country": "au", "plan_id": text}
    )


async def test_plan_id_one_match_goes_straight_to_the_plan(hass, sydney, aioclient_mock):
    file = INDEX["plans"][0]["file"]
    mock_library(aioclient_mock, ID_INDEX)
    aioclient_mock.get(LIBRARY_BASE_URL + file, text=PLAN_FILE.read_text(encoding="utf-8"))
    # Case, spaces and Energy Made Easy's suffix don't matter; only the one lookup file is fetched
    result = await _search(hass, " cov1117612mre3@EME ")
    result = await through_meters(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"][CONF_PLAN_SOURCE] == {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: file}
    fetched = [str(call[1]) for call in aioclient_mock.mock_calls]
    assert [u for u in fetched if "/ids/" in u] == [f"{LIBRARY_BASE_URL}plans/index/ids/COV.json"]
    assert not any("plans/index/AU-" in u for u in fetched)  # no state's index downloaded


async def test_plan_id_on_two_distributors_offers_both(hass, sydney, aioclient_mock):
    mock_library(aioclient_mock, ID_INDEX)
    result = await _search(hass, "ORI1000001MRE2")
    assert result["step_id"] == "library_plan_id"
    assert result["description_placeholders"]["plan_id"] == "ORI1000001MRE2"
    assert _options(result, CONF_LIBRARY_FILE) == [ID_INDEX[-3]["file"], ID_INDEX[-2]["file"]]


async def test_plan_id_only_newer_version(hass, sydney, aioclient_mock):
    mock_library(aioclient_mock, ID_INDEX)
    result = await _search(hass, "AGL1055776MRE4")
    assert result["step_id"] == "library_plan_id_newer"
    assert _options(result, CONF_LIBRARY_FILE) == [ID_INDEX[-1]["file"]]


async def test_plan_id_not_found(hass, sydney, aioclient_mock):
    mock_library(aioclient_mock, ID_INDEX)
    # A newer number than the library's isn't offered the older plan; a prefix the library hasn't got is a 404
    aioclient_mock.get(f"{LIBRARY_BASE_URL}plans/index/ids/ZZZ.json", status=404)
    for text in ("AGL1055776MRE9", "ZZZ123MRE1"):
        result = await _search(hass, text)
        assert result["step_id"] == "library"
        assert result["errors"] == {"plan_id": "plan_id_not_found"}
        assert _suggested(result, "plan_id") == text  # kept, to correct it


# ----- bill periods -----------------------------------------------------------

async def test_active_tariff_bill_periods(hass, sydney, entry, hub):
    from custom_components.utility_tariff_assistant.engine import BillingCycle

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    base = {CONF_ACTIVE_ENTRY: entry.entry_id, CONF_IMPORT_SENSOR: IMPORT, CONF_BILLING_DAY: 1}
    # Every 28 days needs a start date
    result = await hass.config_entries.options.async_init(hub.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "billing_mode": "days", "billing_every": 28})
    assert result["errors"] == {"billing_anchor": "billing_anchor_required"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**base, "billing_mode": "days", "billing_every": 28, "billing_anchor": "2026-06-04"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    # The plan entry reloaded with the cycle
    assert entry.runtime_data.ledgers["import"].billing == BillingCycle(mode="days", every=28,
                                                                       anchor=date(2026, 6, 4))


async def test_start_bill_period_action(hass, sydney, entry, hub, freezer):
    from homeassistant.exceptions import ServiceValidationError

    freezer.move_to("2026-11-14 10:00:00+11:00")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "start_bill_period", {"date": "2026-11-12"}, blocking=True)
    await hass.async_block_till_done()
    assert hub.options["billing_starts"] == ["2026-11-12"]
    assert entry.runtime_data.ledgers["import"].billing.starts == (date(2026, 11, 12),)
    await hass.services.async_call(DOMAIN, "start_bill_period", {}, blocking=True)  # today
    assert hub.options["billing_starts"] == ["2026-11-12", "2026-11-14"]
    for bad in ("2026-11-20", "2026-08-01"):  # the future, or past the kept days (100: a quarter's bill)
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, "start_bill_period", {"date": bad}, blocking=True)
