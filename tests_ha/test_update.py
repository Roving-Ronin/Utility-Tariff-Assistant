"""Plan updates from the library: found, described, installed in place."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from zoneinfo import ZoneInfo

import pytest

from homeassistant.helpers import entity_registry as er

from custom_components.utility_tariff_assistant import updates
from custom_components.utility_tariff_assistant.const import (
    CONF_LIBRARY_FILE,
    CONF_PLAN,
    CONF_PLAN_SOURCE,
    CONF_SOURCE,
    LIBRARY_BASE_URL,
    SOURCE_LIBRARY,
)

from .conftest import EXPORT, IMPORT, SLUG, mock_library

pytest.importorskip("pytest_homeassistant_custom_component")
from pytest_homeassistant_custom_component.common import async_fire_time_changed  # noqa: E402

SYD = ZoneInfo("Australia/Sydney")
OLD = "plans/AU/Electricity/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20260701.json"
NEW = "plans/AU/Electricity/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20270101.json"


def index_entry(file: str, plan: dict) -> dict:
    return {"file": file, "country": "AU", "region": "NSW", "dnsp": plan["dnsp"], "retailer": plan["retailer"],
            "plan": plan["plan"], "plan_id": plan["plan_id"], "effective_from": plan["effective_from"],
            "effective_to": plan.get("effective_to")}


def newer(plan_data: dict) -> dict:
    plan = json.loads(json.dumps(plan_data))
    plan.update(plan_id="COV1117612MRE4", effective_from="2027-01-01")
    peak = next(p for p in plan["import"]["periods"] if p["id"] == "peak")
    peak["rate"] = 0.4621
    plan["confirmations"] = [{"date": "2027-01-02", "by": "octocat", "issue": 99}]  # library field: not copied
    return plan


# ----- pure ---------------------------------------------------------------------


def test_family_and_candidates(plan_data):
    assert updates.family("COV1117612MRE3") == "COV1117612MRE"
    assert updates.family("COV1117612MRE3@EME") == "COV1117612MRE"
    assert updates.family("VIC123456@VEC") == "VIC123456"
    later = newer(plan_data)
    other_network = {**later, "dnsp": "Ausgrid"}
    ended = {**later, "plan_id": "COV1117612MRE2", "effective_from": "2025-07-01", "effective_to": "2026-06-30"}
    index = [index_entry(OLD, plan_data), index_entry(NEW, later), index_entry("x", other_network),
             index_entry("y", ended)]
    assert [e["file"] for e in updates.candidates(index, plan_data, "2026-11-22")] == [NEW, OLD]
    # Another feed-in option of the same plan is a different plan
    option_b = {**later, "feed_in_option": "B"}
    assert "z" not in [e["file"] for e in updates.candidates(
        index + [{**index_entry("z", option_b), "feed_in_option": "B"}], plan_data, "2026-11-22")]


def test_candidates_follow_a_plan_into_its_merged_sibling(plan_data):
    """Pinned to one sibling's ID: the plan merged under another ID (listing both) is its update."""
    pinned = {**plan_data, "plan_id": "COV1118750SRE1"}
    merged = {**plan_data, "plan_id": "COV1118747SRE1", "plan_ids": ["COV1118747SRE1", "COV1118750SRE1"]}
    entry = {**index_entry("m", merged), "plan_ids": merged["plan_ids"]}
    assert [e["file"] for e in updates.candidates([entry], pinned, "2026-11-22")] == ["m"]


def test_describe_changes(plan_data):
    lines = updates.describe_changes(plan_data, newer(plan_data))
    assert "Plan ID: COV1117612MRE3 → COV1117612MRE4" in lines
    assert "Import Peak: 0.45331 → 0.4621" in lines
    assert any(line.startswith("From: 2026-07-01") for line in lines)
    capped = json.loads(json.dumps(plan_data))
    free = next(p for p in capped["import"]["periods"] if p["id"] == "free")
    free["tiers"][0]["up_to_kwh"] = 40
    assert updates.describe_changes(plan_data, capped) == [
        "Import Free: 0.0 up to 50 kWh, then as shoulder → 0.0 up to 40 kWh, then as shoulder"
    ]


# ----- in Home Assistant -------------------------------------------------------


async def test_update_found_and_installed_in_place(hass, sydney, entry, hub, plan_data, aioclient_mock, freezer):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: OLD}}
    )
    later = newer(plan_data)
    mock_library(aioclient_mock, [index_entry(OLD, plan_data), index_entry(NEW, later)])
    aioclient_mock.get(LIBRARY_BASE_URL + OLD, text=json.dumps(plan_data))
    aioclient_mock.get(LIBRARY_BASE_URL + NEW, text=json.dumps(later))

    freezer.move_to(datetime(2026, 11, 22, 16, 0, tzinfo=SYD))
    hass.states.async_set(IMPORT, "1000.0", {"unit_of_measurement": "kWh"})
    hass.states.async_set(EXPORT, "500.0", {"unit_of_measurement": "kWh"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    update_id = f"update.{SLUG}_plan"
    assert hass.states.get(update_id).state == "off"  # not checked yet: Home Assistant starts first

    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(update_id)
    assert state.state == "on"
    assert state.attributes["installed_version"] == "COV1117612MRE3 · from 2026-07-01"
    assert state.attributes["latest_version"] == "COV1117612MRE4 · from 2027-01-01"
    assert "Import Peak: 0.45331 → 0.4621" in state.attributes["release_summary"]

    registry = er.async_get(hass)
    before = {e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)}
    await hass.services.async_call("update", "install", {"entity_id": update_id}, blocking=True)
    await hass.async_block_till_done()
    assert entry.options[CONF_PLAN]["plan_id"] == "COV1117612MRE4"
    assert "confirmations" not in entry.options[CONF_PLAN]
    assert entry.options[CONF_PLAN_SOURCE][CONF_LIBRARY_FILE] == NEW
    assert entry.title == "CovaU - SolarMax TOU"
    assert {e.entity_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)} == before
    assert hass.states.get(update_id).attributes["installed_version"] == "COV1117612MRE4 · from 2027-01-01"


async def test_replaced_by_is_followed(hass, sydney, entry, hub, plan_data, aioclient_mock, freezer):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: OLD}}
    )
    replacement = json.loads(json.dumps(plan_data))
    replacement.update(plan_id="COV2220000MRE1", plan="SolarMax Residential TOU 2")
    withdrawn = {**plan_data, "effective_to": "2026-11-20", "replaced_by": NEW}
    aioclient_mock.get(LIBRARY_BASE_URL + OLD, text=json.dumps(withdrawn))
    aioclient_mock.get(LIBRARY_BASE_URL + NEW, text=json.dumps(replacement))
    freezer.move_to(datetime(2026, 11, 22, 16, 0, tzinfo=SYD))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(f"update.{SLUG}_plan")
    assert state.state == "on"
    assert state.attributes["latest_version"] == "COV2220000MRE1 · from 2026-07-01"


async def test_deleted_plan_follows_retired_json(hass, sydney, entry, hub, plan_data, aioclient_mock, freezer):
    """The entry's library file was deleted long after it ended: plans/retired.json still names its replacement."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: OLD}}
    )
    replacement = json.loads(json.dumps(plan_data))
    replacement.update(plan_id="COV2220000MRE1", plan="SolarMax Residential TOU 2")
    aioclient_mock.get(LIBRARY_BASE_URL + OLD, status=404)
    aioclient_mock.get(LIBRARY_BASE_URL + "plans/retired.json", text=json.dumps(
        {"plans": {OLD: {"ended": "2025-06-30", "replaced_by": NEW}}}))
    aioclient_mock.get(LIBRARY_BASE_URL + NEW, text=json.dumps(replacement))
    freezer.move_to(datetime(2026, 11, 22, 16, 0, tzinfo=SYD))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(f"update.{SLUG}_plan")
    assert state.state == "on"
    assert state.attributes["latest_version"] == "COV2220000MRE1 · from 2026-07-01"


RENAMED = "plans/AU/Electricity/NSW/CovaU/CovaU-SolarMaxResidentialTOU-NSW-EssentialEnergy-20260701.json"


@pytest.mark.parametrize("newer_listed", [False, True])
async def test_renamed_file_is_followed_quietly(hass, sydney, entry, hub, plan_data, aioclient_mock, freezer,
                                                newer_listed):
    """A library file moved to a shorter name (scripts/rename_plans.py): no update for the move alone, but a newer
    version of the plan is still offered."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: OLD}}
    )
    installed = entry.options[CONF_PLAN]
    aioclient_mock.get(LIBRARY_BASE_URL + OLD, status=404)
    aioclient_mock.get(LIBRARY_BASE_URL + "plans/retired.json", text=json.dumps(
        {"plans": {OLD: {"renamed": "2026-12-02", "replaced_by": RENAMED}}}))
    aioclient_mock.get(LIBRARY_BASE_URL + RENAMED, text=json.dumps(installed))
    entries = [index_entry(RENAMED, installed)]
    if newer_listed:
        aioclient_mock.get(LIBRARY_BASE_URL + NEW, text=json.dumps(newer(installed)))
        entries.append(index_entry(NEW, newer(installed)))
    mock_library(aioclient_mock, entries)
    freezer.move_to(datetime(2026, 11, 22, 16, 0, tzinfo=SYD))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(f"update.{SLUG}_plan").state == ("on" if newer_listed else "off")


async def test_entry_pinned_before_the_fuel_folders(hass, sydney, entry, hub, plan_data, aioclient_mock, freezer):
    """An entry added before 2026-12-10 names plans/AU/NSW/...: the update check reads the plan at
    plans/AU/Electricity/NSW/... (same plan, so no update for the move alone)."""
    legacy = OLD.replace("plans/AU/Electricity/", "plans/AU/")
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: legacy}}
    )
    installed = entry.options[CONF_PLAN]
    aioclient_mock.get(LIBRARY_BASE_URL + OLD, text=json.dumps(installed))
    mock_library(aioclient_mock, [index_entry(OLD, installed)])
    freezer.move_to(datetime(2026, 11, 22, 16, 0, tzinfo=SYD))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(f"update.{SLUG}_plan").state == "off"
    assert any(str(call[1]).endswith(OLD) for call in aioclient_mock.mock_calls)
    assert not any(str(call[1]).endswith(legacy) for call in aioclient_mock.mock_calls)


@pytest.mark.parametrize("newer_listed", [False, True])
async def test_renamed_file_whose_name_went_to_a_sibling(hass, sydney, entry, hub, plan_data, aioclient_mock, freezer,
                                                         newer_listed):
    """The 2026-12-02 rename gave a sibling plan (another plan ID) this plan's old file name: the plan there now isn't
    this one, so its move is followed quietly and the sibling is never offered."""
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: OLD}}
    )
    installed = entry.options[CONF_PLAN]
    sibling = {**installed, "plan_id": "SIB1118799MRE1", "plan_ids": ["SIB1118799MRE1"],
               "plan": installed["plan"] + " (CL1)"}
    aioclient_mock.get(LIBRARY_BASE_URL + OLD, text=json.dumps(sibling))
    aioclient_mock.get(LIBRARY_BASE_URL + "plans/retired.json", text=json.dumps(
        {"plans": {OLD: {"renamed": "2026-12-02", "replaced_by": RENAMED}}}))
    aioclient_mock.get(LIBRARY_BASE_URL + RENAMED, text=json.dumps(installed))
    entries = [index_entry(OLD, sibling), index_entry(RENAMED, installed)]
    if newer_listed:
        aioclient_mock.get(LIBRARY_BASE_URL + NEW, text=json.dumps(newer(installed)))
        entries.append(index_entry(NEW, newer(installed)))
    mock_library(aioclient_mock, entries)
    freezer.move_to(datetime(2026, 11, 22, 16, 0, tzinfo=SYD))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    state = hass.states.get(f"update.{SLUG}_plan")
    assert state.state == ("on" if newer_listed else "off")
    assert "SIB1118799MRE1" not in str(state.attributes.get("latest_version"))


async def test_deleted_plan_without_replacement_shows_no_update(hass, sydney, entry, hub, plan_data, aioclient_mock,
                                                                freezer):
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_PLAN_SOURCE: {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: OLD}}
    )
    aioclient_mock.get(LIBRARY_BASE_URL + OLD, status=404)
    aioclient_mock.get(LIBRARY_BASE_URL + "plans/retired.json", text=json.dumps({"plans": {OLD: {"ended": "2025-06-30"}}}))
    mock_library(aioclient_mock, [])
    freezer.move_to(datetime(2026, 11, 22, 16, 0, tzinfo=SYD))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(f"update.{SLUG}_plan").state == "off"


async def test_pasted_plans_have_nothing_to_follow(hass, sydney, entry, hub, freezer):
    freezer.move_to(datetime(2026, 11, 22, 16, 0, tzinfo=SYD))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(timedelta(seconds=61))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(f"update.{SLUG}_plan").state == "off"
