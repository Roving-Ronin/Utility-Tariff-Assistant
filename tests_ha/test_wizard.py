"""Build a plan step by step: the pure assembly and the flow."""

from __future__ import annotations

from datetime import date
import json
from pathlib import Path

import pytest

from homeassistant.data_entry_flow import FlowResultType

from custom_components.utility_tariff_assistant import wizard
from custom_components.utility_tariff_assistant.const import (
    CONF_PLAN,
    CONF_PLAN_SOURCE,
    CONF_SOURCE,
    DOMAIN,
    LIBRARY_BASE_URL,
    SOURCE_BUILD,
)
from custom_components.utility_tariff_assistant.engine import Resolver, load_plan, validate_plan
from custom_components.utility_tariff_assistant.wizard import AFTER_CAP_RATE, Draft, DraftPeriod

from .conftest import through_meters

TODAY = date(2026, 11, 20)


def _solarmax_like() -> Draft:
    draft = Draft(country="AU", region="NSW", dnsp="Essential Energy", retailer="Covau",
                  plan="SolarMax Residential TOU", plan_id="COV1117612MRE3",
                  effective_from="2026-07-01", supply_charge=2.3)
    imp = draft.streams["import"]
    imp.add(DraftPeriod(name="Shoulder", rate=0.27478, default=True))
    imp.add(DraftPeriod(name="Off-peak", rate=0.165, windows=[wizard.window("all", None, "00:00:00", "06:00:00")]))
    imp.add(DraftPeriod(name="Free", rate=0.0, windows=[wizard.window("all", None, "11:00", "14:00")],
                        cap_kwh=50, after_cap="shoulder"))
    imp.add(DraftPeriod(name="Peak", rate=0.45331, windows=[wizard.window("all", None, "15:00", "21:00")]))
    exp = draft.streams["export"]
    exp.add(DraftPeriod(name="Standard FiT", rate=0.05, default=True))
    exp.add(DraftPeriod(name="Super FiT", rate=0.15, windows=[wizard.window("all", None, "18:00", "21:00")],
                        cap_kwh=30, after_cap="standard_fit"))
    return draft


def test_assembled_plan_validates_and_prices_like_the_library_file():
    plan = wizard.assemble_plan(_solarmax_like(), TODAY)
    result = validate_plan(plan)
    assert result.ok, result.errors
    resolver = Resolver(load_plan(plan))
    from zoneinfo import ZoneInfo
    from datetime import datetime
    at = lambda t: datetime.fromisoformat(t).replace(tzinfo=ZoneInfo("Australia/Sydney"))  # noqa: E731
    assert resolver.rate_at("import", at("2026-11-04 16:00")).rate == pytest.approx(0.45331)
    assert resolver.rate_at("import", at("2026-11-04 03:00")).period.id == "off_peak"
    assert resolver.rate_at("import", at("2026-11-04 12:00"), {"free": 60}).rate == pytest.approx(0.27478)
    assert resolver.rate_at("export", at("2026-11-04 19:00"), {"super_fit": 31}).rate == pytest.approx(0.05)
    assert plan["import"]["periods"][-1]["default"] is True
    assert plan["timezone"] == "Australia/Sydney"


def test_flat_with_rate_after_cap_and_custom_days():
    draft = Draft(region="QLD", retailer="R", plan="P", supply_charge=1.0)
    draft.streams["import"].add(DraftPeriod(name="Anytime", rate=0.3, default=True))
    draft.streams["export"].add(DraftPeriod(name="Feed-in", rate=0.1, default=True, cap_kwh=10,
                                            after_cap=AFTER_CAP_RATE, rate_after_cap=0.02, cap_reset="bill"))
    plan = wizard.assemble_plan(draft, TODAY)
    assert validate_plan(plan).ok
    assert plan["export"]["periods"][0]["tiers"] == [{"up_to_kwh": 10, "rate": 0.1}, {"rate": 0.02}]
    assert plan["timezone"] == "Australia/Brisbane"
    assert plan["effective_from"] == "2026-11-20"
    assert "dnsp" not in plan
    assert wizard.window("custom", ["sat", "mon"], "07:00", "09:00")["days"] == ["mon", "sat"]


def test_ids():
    assert wizard.slug_id("Off-peak (EV)") == "off_peak_ev"
    assert wizard.unique_id("Peak", {"peak"}) == "peak_2"


def test_library_filters():
    entries = [
        {"file": "a", "country": "AU", "region": "NSW", "dnsp": "Ausgrid", "retailer": "B", "plan": "P1", "effective_from": "2025-07-01"},
        {"file": "b", "country": "AU", "region": "NSW", "dnsp": "Ausgrid", "retailer": "B", "plan": "P2", "effective_from": "2026-07-01"},
        {"file": "c", "country": "AU", "region": "NSW", "dnsp": "Ausgrid", "retailer": "A", "plan": "P3", "effective_from": "2026-07-01"},
        {"file": "d", "country": "AU", "region": "VIC", "retailer": "C", "plan": "P4", "effective_from": "2026-07-01"},
    ]
    assert wizard.dnsps(entries, "AU", "VIC") == [""]
    assert wizard.retailers(entries, "AU", "NSW", "Ausgrid") == ["A", "B"]
    picked = wizard.filter_entries(entries, country="AU", region="NSW", dnsp="Ausgrid", retailer="B")
    assert [e["file"] for e in wizard.plans_newest_first(picked)] == ["b", "a"]
    assert wizard.pick_default(["ACT", "NSW"], "NSW") == "NSW"
    assert wizard.pick_default(["VIC"], "NSW") == "VIC"


async def _configure(hass, flow_id, data):
    return await hass.config_entries.flow.async_configure(flow_id, data)


RETAILERS = {"format": "uta_retailers", "version": 1, "retailers": [
    {"name": "CovaU", "distributors": {"Essential Energy": {"state": "NSW", "residential": 3, "business": 0}}},
    {"name": "AGL", "distributors": {"Essential Energy": {"state": "NSW", "residential": 9, "business": 4},
                                     "Ausgrid": {"state": "NSW", "residential": 9, "business": 4}}},
    {"name": "Biz Only", "distributors": {"Essential Energy": {"state": "NSW", "residential": 0, "business": 2}}},
]}


def test_retailers_on_a_network():
    rows = RETAILERS["retailers"]
    assert wizard.retailers_on(rows, "Essential Energy", "residential") == ["AGL", "CovaU"]
    assert wizard.retailers_on(rows, "Essential Energy") == ["AGL", "Biz Only", "CovaU"]
    assert wizard.retailers_on(rows, "Western Power") == []


async def test_build_flow(hass, sydney, aioclient_mock):
    aioclient_mock.get(LIBRARY_BASE_URL + "plans/AU/retailers.json", text=json.dumps(RETAILERS))
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await _configure(hass, result["flow_id"], {CONF_SOURCE: SOURCE_BUILD})
    assert result["step_id"] == "build"
    fid = result["flow_id"]
    result = await _configure(hass, fid, {"country": "au", "region": "NSW"})
    assert result["step_id"] == "build_network"
    result = await _configure(hass, fid, {"dnsp": "Essential Energy", "customer_type": "residential"})
    assert result["step_id"] == "build_details"
    # The retailers selling residential plans on Essential Energy are offered (typing another works too)
    retailer = result["data_schema"].schema["retailer"].config
    assert [o["value"] for o in retailer["options"]] == ["AGL", "CovaU"] and retailer["custom_value"]
    result = await _configure(hass, fid, {
        "retailer": "Covau", "plan_name": "SolarMax Residential TOU",
        "effective_from": "2026-07-01", "supply_charge": 2.3,
        "import_type": "tou", "export_type": "flat",
    })
    assert result["step_id"] == "build_import_default"
    result = await _configure(hass, fid, {"name": "Shoulder", "rate": 0.27478})
    assert result["step_id"] == "build_import_period"
    # Cap with "rate" after it but no rate: error
    bad = {"name": "Free", "rate": 0, "days": "all", "start": "11:00:00", "end": "14:00:00", "cap_kwh": 50,
           "after_cap": AFTER_CAP_RATE}
    result = await _configure(hass, fid, bad)
    assert result["errors"] == {"rate_after_cap": "rate_after_cap_required"}
    result = await _configure(hass, fid, {**bad, "after_cap": "shoulder"})
    assert result["type"] is FlowResultType.MENU
    result = await _configure(hass, fid, {"next_step_id": "build_import_period"})
    result = await _configure(hass, fid, {"name": "Peak", "rate": 0.45, "days": "weekdays",
                                          "start": "07:00:00", "end": "07:00:00"})
    assert result["errors"] == {"end": "times_equal"}
    result = await _configure(hass, fid, {"name": "Peak", "rate": 0.45, "days": "weekdays",
                                          "start": "07:00:00", "end": "09:00:00"})
    result = await _configure(hass, fid, {"next_step_id": "build_import_window"})
    assert result["description_placeholders"]["period"] == "Peak"
    result = await _configure(hass, fid, {"days": "weekdays", "start": "17:00:00", "end": "20:00:00"})
    result = await _configure(hass, fid, {"next_step_id": "build_import_done"})
    assert result["step_id"] == "build_export_flat"
    result = await _configure(hass, fid, {"name": "Feed-in", "rate": 0.05})
    assert result["step_id"] == "build_review"
    assert "Peak: 0.45" in result["description_placeholders"]["summary"]
    result = await _configure(hass, fid, {"action": "save"})
    result = await through_meters(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Covau - SolarMax TOU"

    options = result["options"]
    plan = options[CONF_PLAN]
    assert plan["customer_type"] == "residential"
    peak = next(p for p in plan["import"]["periods"] if p["id"] == "peak")
    assert peak["windows"] == [
        {"days": "weekdays", "start": "07:00", "end": "09:00"},
        {"days": "weekdays", "start": "17:00", "end": "20:00"},
    ]
    assert options[CONF_PLAN_SOURCE] == {CONF_SOURCE: SOURCE_BUILD}
    assert not (Path(hass.config.config_dir) / "utility_tariff_assistant").exists()  # nothing written to the config folder


async def test_build_start_over(hass, sydney):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    fid = (await _configure(hass, result["flow_id"], {CONF_SOURCE: SOURCE_BUILD}))["flow_id"]
    await _configure(hass, fid, {"country": "au", "region": "VIC"})
    await _configure(hass, fid, {"customer_type": "business"})  # no distributor: nothing to suggest
    await _configure(hass, fid, {"retailer": "R", "plan_name": "P", "effective_from": "2026-07-01",
                                 "supply_charge": 1, "import_type": "flat", "export_type": "flat"})
    await _configure(hass, fid, {"name": "Anytime", "rate": 0.3})
    result = await _configure(hass, fid, {"name": "Feed-in", "rate": 0.04})
    assert result["step_id"] == "build_review"
    result = await _configure(hass, fid, {"action": "start_over"})
    assert result["step_id"] == "build"


async def test_build_from_options_replaces_plan(hass, sydney, entry, aioclient_mock):
    aioclient_mock.get(LIBRARY_BASE_URL + "plans/AU/retailers.json", status=404)  # no list: the retailer is typed
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    opt = hass.config_entries.options
    result = await opt.async_init(entry.entry_id)
    result = await opt.async_configure(result["flow_id"], {"next_step_id": "plan"})
    fid = result["flow_id"]
    result = await opt.async_configure(fid, {CONF_SOURCE: SOURCE_BUILD})
    assert result["step_id"] == "build"
    await opt.async_configure(fid, {"country": "au", "region": "NSW"})
    await opt.async_configure(fid, {"dnsp": "Ausgrid", "customer_type": "residential"})
    await opt.async_configure(fid, {"retailer": "R", "plan_name": "Flat", "effective_from": "2026-07-01",
                                    "supply_charge": 1.1, "import_type": "flat", "export_type": "flat"})
    await opt.async_configure(fid, {"name": "Anytime", "rate": 0.31})
    await opt.async_configure(fid, {"name": "Feed-in", "rate": 0.04})
    result = await opt.async_configure(fid, {"action": "save"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert entry.options[CONF_PLAN]["plan"] == "Flat"
    assert entry.options[CONF_PLAN_SOURCE][CONF_SOURCE] == SOURCE_BUILD
    # Same entry, same entity IDs and name: only the plan changed
    assert entry.title == "CovaU - SolarMax TOU"
    assert hass.states.get("sensor.uta_covau_solarmaxtou_import_price").state == "0.31"


def test_current_hides_ended_plans():
    entries = [{"plan": "a"}, {"plan": "b", "effective_to": "2026-11-20"}, {"plan": "c", "effective_to": "2026-11-21"},
               {"plan": "d", "effective_to": None}]
    assert [e["plan"] for e in wizard.current(entries, "2026-11-21")] == ["a", "c", "d"]


def test_plan_label_puts_the_plan_id_before_the_date():
    entry = {"plan": "SolarMax Residential TOU", "plan_id": "COV1117612MRE3", "effective_from": "2026-07-01"}
    assert wizard.plan_label(entry) == "SolarMax Residential TOU · COV1117612MRE3 · from 2026-07-01"
    assert wizard.plan_label({"plan": "Home", "effective_from": "2026-07-01"}) == "Home · from 2026-07-01"
    assert wizard.plan_label({"plan": "Ezi Peak", "plan_id": "SLV1213507MRE1", "effective_from": "2026-10-22",
                              "effective_to": "2028-06-30"}) == "Ezi Peak · SLV1213507MRE1 · from 2026-10-22 · ends 2028-06-30"


def test_plan_labels_use_the_short_name():
    """The pickers come after the state and network are chosen: the name doesn't repeat them, or the retailer,
    but keeps the customer type."""
    entry = {"retailer": "CovaU", "plan": "CovaU SolarMax NSW Essential Residential TOU", "plan_id": "COV1117612MRE3",
             "region": "NSW", "dnsp": "Essential Energy", "effective_from": "2026-07-01"}
    assert wizard.plan_label(entry) == "SolarMax Residential TOU · COV1117612MRE3 · from 2026-07-01"
    assert wizard.plan_id_label(entry) == (
        "CovaU - SolarMax Residential TOU · Essential Energy NSW · COV1117612MRE3 · from 2026-07-01")
    assert wizard.plan_label({"plan": "", "effective_from": "2026-07-01"}) == "? · from 2026-07-01"
    # The retailer's word stays when it's the plan's brand
    assert wizard.picker_name({"retailer": "Red Energy", "plan": "Red BCNA"}) == "Red BCNA"
    assert wizard.picker_name({"retailer": "Kogan Energy", "plan": "Kogan Energy with free FIRST"}) == (
        "Kogan Energy with free FIRST")
    assert wizard.picker_name({"retailer": "Origin Energy", "plan": "Origin Go Variable"}) == "Go Variable"
    assert wizard.picker_name({"retailer": "GloBird Energy", "plan": "GloBird GLOBIZ Small Business (Flat Rate With "
                               "Controlled Load)-AusNet Services (electricity)"}) == (
        "GLOBIZ Small Business (Flat Rate With Controlled Load) (electricity)")


@pytest.mark.parametrize(("retailer", "plan", "name", "slug"), [
    ("CovaU", "SolarMax Residential TOU", "CovaU - SolarMax TOU", "uta_covau_solarmaxtou"),
    ("AGL", "Residential Solar Savers", "AGL - Solar Savers", "uta_agl_solarsavers"),
    ("Future X Power", "Endeavour - RESI Time of Use FY27", "Future X Power - Time of Use FY27",
     "uta_futurexpower_timeofusefy27"),
    ("GEE Energy", "GEE Smart Value ESSNR Time of Use + CL1", "GEE Energy - Smart Value ESSNR Time of Use + CL1",
     "uta_geeenergy_smartvalueessnrtimeofusecl1"),
    ("Indigo Power", "Indigo Power Retail - Community Energy Hub", "Indigo Power - Retail - Community Energy Hub",
     "uta_indigopower_retailcommunityenergyhub"),
    ("ENGIE", "NSW ENGIE -Home Business GreenPower Elec", "ENGIE - Home GreenPower Elec",
     "uta_engie_homegreenpowerelec"),
    ("ENGIE", "NSW - ENGIE - Perks Elec (Single Rate Controlled Load)",
     "ENGIE - Perks Elec (Single Rate Controlled Load)", "uta_engie_perkselecsingleratecontrolledloa"),  # slugs are cut short
    ("Horizon Power", "A2 Residential (Onslow)", "Horizon Power - A2 (Onslow)", "uta_horizonpower_a2onslow"),
    ("GloBird", "Residential", "GloBird - Residential", "uta_globird_residential"),  # nothing left: keep it
])
def test_plan_names_in_home_assistant(retailer, plan, name, slug):
    entry = {"retailer": retailer, "plan": plan}
    assert wizard.display_name(entry) == name
    assert wizard.entity_slug(entry) == slug


def test_feed_in_options_get_their_own_entity_ids():
    a = {"retailer": "Red Energy", "plan": "Qantas Red Saver (Bundled)(Demand) (FIT Option A)", "feed_in_option": "A"}
    b = {**a, "plan": "Qantas Red Saver (Bundled)(Demand) (FIT Option B)", "feed_in_option": "B"}
    assert wizard.entity_slug(a) == "uta_redenergy_qantasredsaverbundleddemandfita"
    assert wizard.entity_slug(b) == "uta_redenergy_qantasredsaverbundleddemandfitb"
    assert wizard.display_name(b) == "Red Energy - Qantas Red Saver (Bundled)(Demand) (FIT Option B)"


def test_clean_postcode():
    assert wizard.clean_postcode(" 2580 ") == "2580"
    assert wizard.clean_postcode("0800") == "0800"  # Darwin
    for bad in ("", "258", "25800", "1234", "abcd", "0100"):  # 1xxx: PO boxes and large mail receivers
        assert wizard.clean_postcode(bad) is None


def test_postcode_networks():
    entries = [  # the index manifest's parts
        {"country": "AU", "region": "NSW", "dnsps": ["Ausgrid", "Essential Energy"]},
        {"country": "AU", "region": "ACT", "dnsps": ["Evoenergy"]},
    ]
    networks = {"2620": {"Evoenergy": 755, "Essential Energy": 2347}, "2600": {"Evoenergy": 700},
                "2580": {"Essential Energy": 900, "Unknown Net": 5}}
    # 2620's networks are in two states: each with the state its plans are listed under
    assert wizard.postcode_networks("2620", networks, entries, "AU") == [("Essential Energy", "NSW"), ("Evoenergy", "ACT")]
    assert wizard.postcode_networks("2600", networks, entries, "AU") == [("Evoenergy", "ACT")]
    assert wizard.postcode_networks("2580", networks, entries, "AU") == [("Essential Energy", "NSW")]
    assert wizard.postcode_networks("2000", networks, entries, "AU") == []  # not in the table


def test_current_parts():
    parts = [
        {"country": "AU", "region": "NSW", "customer_type": "residential", "file": "n", "ongoing": 3},
        {"country": "AU", "region": "VIC", "customer_type": "residential", "file": "v", "ongoing": 0,
         "last_end": "2026-11-30"},  # every plan has ended
        {"country": "AU", "region": "QLD", "customer_type": "residential", "file": "q", "ongoing": 0,
         "last_end": "2027-06-30"},
        {"country": "AU", "region": "SA", "customer_type": "business", "file": "s", "ongoing": 1},
    ]
    current = wizard.current_parts(parts, "residential", "2026-12-01")
    assert [p["file"] for p in current] == ["n", "q"]
    assert wizard.part_countries(current) == ["AU"]
    assert wizard.part_regions(current, "AU") == ["NSW", "QLD"]
    assert wizard.part_file(current, "AU", "QLD") == "q" and wizard.part_file(current, "AU", "VIC") is None


# ----- plan ID search ---------------------------------------------------------

def _entry(plan_id, file, dnsp="Essential Energy", **extra):
    return {"file": file, "plan_id": plan_id, "dnsp": dnsp, "region": "NSW", "retailer": "CovaU",
            "plan": "Basics", "effective_from": "2026-07-01", **extra}


def test_find_plan_id():
    lookup = {
        "COV1118750SRE1": [_entry("COV1118750SRE1", "a.json"),
                           _entry("COV1118750SRE1", "old.json", effective_from="2025-07-01",
                                  effective_to="2026-06-30")],
        "COV1117612MRE3": [_entry("COV1117612MRE3", "mre3.json")],
        "COV1117612MRE4": [_entry("COV1117612MRE4", "mre4.json", customer_type="business")],
    }
    today = "2026-12-02"
    found = wizard.find_plan_id("cov1118750sre1@eme", lookup, today)
    assert [e["file"] for e in found.exact] == ["a.json"]  # the ended version isn't offered
    # Bill shows an older version: the library's newer ones, for the customer type asked
    found = wizard.find_plan_id("COV1117612MRE2", lookup, today, "residential")
    assert found.exact == [] and [e["file"] for e in found.newer] == ["mre3.json"]
    found = wizard.find_plan_id("COV1117612MRE2", lookup, today)
    assert {e["file"] for e in found.newer} == {"mre3.json", "mre4.json"}
    # A newer number than the library's, an unknown ID, or nothing at all
    assert not wizard.find_plan_id("COV1117612MRE9", lookup, today).newer
    assert not wizard.find_plan_id("COV999", lookup, today).exact
    assert wizard.find_plan_id("  ", lookup, today) is None


def test_plan_id_label():
    entry = _entry("COV1118750SRE1", "a.json", feed_in_option="A", effective_to="2027-06-30")
    assert wizard.plan_id_label(entry) == (
        "CovaU - Basics (FIT Option A) · Essential Energy NSW · COV1118750SRE1 · from 2026-07-01 · ends 2027-06-30")


def test_sold_at_hides_plans_excluded_at_the_postcode():
    entries = [{"file": "a"}, {"file": "b", "excluded_postcodes": ["2580", "2620"]}]
    assert [e["file"] for e in wizard.sold_at(entries, "2580")] == ["a"]
    assert [e["file"] for e in wizard.sold_at(entries, "2650")] == ["a", "b"]
    assert wizard.sold_at(entries, None) == entries


def test_plan_types_filter():
    """The library step's rule: a price shape ticked, and Demand / Controlled Load exactly as ticked."""
    entries = [{"file": "a", "plan_types": ["Single Rate"]}, {"file": "b", "plan_types": ["Time of Use", "Demand"]},
               {"file": "c", "plan_types": ["Time of Use", "Controlled Load"]}, {"file": "d", "plan_types": ["Time of Use"]},
               {"file": "gas"}]
    assert wizard.types_present(entries) == ["Single Rate", "Time of Use", "Demand", "Controlled Load"]
    files = lambda wanted: [e["file"] for e in wizard.of_types(entries, wanted)]  # noqa: E731
    assert files([]) == ["a", "b", "c", "d", "gas"]
    assert files(["Time of Use"]) == ["d"]  # no demand or controlled load plans
    assert files(["Single Rate", "Time of Use"]) == ["a", "d"]  # either price shape
    assert files(["Time of Use", "Controlled Load"]) == ["c"]
    assert files(["Controlled Load"]) == ["c"]  # any price shape
    assert files(["Demand", "Controlled Load"]) == []


def test_ev_plan_filters_only_when_ticked():
    """EV Plan (maintainer 2026-12-23): ticked, only plans sold for EVs; unticked, they list with the rest."""
    entries = [{"file": "ev", "plan_types": ["Time of Use", "EV Plan"]}, {"file": "tou", "plan_types": ["Time of Use"]},
               {"file": "ev_cl", "plan_types": ["Time of Use", "Controlled Load", "EV Plan"]}]
    assert wizard.types_present(entries) == ["Time of Use", "Controlled Load", "EV Plan"]
    assert "ev_plan" in wizard.PLAN_TYPE_KEYS
    files = lambda wanted: [e["file"] for e in wizard.of_types(entries, wanted)]  # noqa: E731
    assert files(["Time of Use"]) == ["ev", "tou"]
    assert files(["EV Plan"]) == ["ev"]
    assert files(["EV Plan", "Controlled Load"]) == ["ev_cl"]
