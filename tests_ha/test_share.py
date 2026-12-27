"""Share this plan: the pre-filled GitHub link and the options flow step."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from homeassistant.data_entry_flow import FlowResultType

from custom_components.utility_tariff_assistant.const import (
    CONF_LIBRARY_FILE,
    CONF_SOURCE,
    SOURCE_LIBRARY,
    SOURCE_PASTE,
)
from custom_components.utility_tariff_assistant.share import (
    ISSUE_FORM_URL,
    KIND_CORRECTION,
    KIND_NEW,
    MAX_URL_LENGTH,
    build_confirm_link,
    build_share_link,
)


def _query(url: str) -> dict[str, str]:
    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == ISSUE_FORM_URL
    return {k: v[0] for k, v in parse_qs(parsed.query).items()}


def test_link_carries_the_plan(plan_data):
    link = build_share_link(plan_data, {CONF_SOURCE: SOURCE_PASTE}, "0.1.0b2")
    assert link.plan_in_link
    assert len(link.url) <= MAX_URL_LENGTH
    q = _query(link.url)
    assert q["template"] == "plan_submission.yml"
    assert q["title"] == "[Plan] CovaU SolarMax Residential TOU (NSW, Essential Energy)"
    assert q["kind"] == KIND_NEW
    assert q["state"] == "NSW"
    assert q["customer-type"] == "Residential"
    assert q["dnsp"] == "Essential Energy"
    assert q["plan-id"] == "COV1117612MRE3, from 2026-07-01"
    assert json.loads(q["plan-json"]) == plan_data
    assert "Utility Tariff Assistant 0.1.0b2" in q["source"]


def test_library_plan_is_a_correction(plan_data):
    source = {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: "plans/AU/NSW/x.json"}
    q = _query(build_share_link(plan_data, source, "0.1.0").url)
    assert q["kind"] == KIND_CORRECTION
    assert "plans/AU/NSW/x.json" in q["source"]


def test_gas_plan_opens_the_gas_form(plan_data):
    """A form per fuel (maintainer 2026-12-27): a gas plan's link opens gas_plan.yml, with the same field ids."""
    gas = {**plan_data, "fuel": "gas", "retailer": "1st Energy", "plan": "Gas Choice", "dnsp": "Jemena Coastal Network"}
    q = _query(build_share_link(gas, {CONF_SOURCE: SOURCE_PASTE}, "2.0.0").url)
    assert q["template"] == "gas_plan.yml"
    assert q["title"] == "[Gas] 1st Energy Gas Choice (NSW, Jemena Coastal Network)"
    assert q["dnsp"] == "Jemena Coastal Network"
    confirm = build_confirm_link(gas, {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: "plans/AU/Gas/NSW/x/y.json"})
    assert _query(confirm)["title"] == "[Confirm] 1st Energy Gas Choice (NSW, Jemena Coastal Network)"


def test_link_fields_are_on_the_forms(plan_data):
    """Every key the links carry is a field of the form they open (GitHub drops unknown keys silently)."""
    import yaml

    forms = Path(__file__).resolve().parents[1] / ".github" / "ISSUE_TEMPLATE"
    for plan, form in ((plan_data, "plan_submission.yml"), ({**plan_data, "fuel": "gas"}, "gas_plan.yml")):
        field_ids = {b["id"] for b in yaml.safe_load((forms / form).read_text())["body"] if "id" in b}
        q = _query(build_share_link(plan, {CONF_SOURCE: SOURCE_PASTE}, "2.0.0").url)
        assert set(q) - {"template", "title"} <= field_ids, form


def test_long_plan_leaves_json_out_of_the_link(plan_data):
    plan_data["notes"] = "x" * 10000
    link = build_share_link(plan_data, None, "0.1.0")
    assert not link.plan_in_link
    assert len(link.url) <= MAX_URL_LENGTH
    assert "plan-json" not in _query(link.url)
    assert json.loads(link.plan_json) == plan_data


def test_unknown_region_not_prefilled(plan_data):
    plan_data["region"] = "Elsewhere"
    assert "state" not in _query(build_share_link(plan_data, None, "0.1.0").url)


async def test_share_step(hass, sydney, entry):
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "share" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "share"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "share"
    assert result["description_placeholders"]["url"].startswith(ISSUE_FORM_URL)
    options_before = dict(entry.options)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "share_done"
    assert dict(entry.options) == options_before


async def test_share_step_long_plan(hass, sydney, entry, plan_data):
    plan_data["notes"] = "x" * 10000
    hass.config_entries.async_update_entry(entry, options={**entry.options, "plan": plan_data})
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "share"}
    )
    assert result["step_id"] == "share_paste"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["reason"] == "share_done"


LIB_FILE = "plans/AU/Electricity/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20260701.json"
# An entry pinned before the fuel folders (2026-12-10) names the old layout; its links use the new one
LEGACY_FILE = "plans/AU/NSW/CovaU/CovaU-SolarMaxTOU-NSW-EssentialEnergy-20260701.json"


def test_confirm_link(plan_data):
    """Fully filled, plan file and ID only; none for a plan that didn't come from the library."""
    url = build_confirm_link(plan_data, {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: LEGACY_FILE})
    assert _query(url) == {
        "template": "plan_confirmation.yml",
        "title": "[Confirm] CovaU SolarMax Residential TOU (NSW, Essential Energy)",
        "plan-file": LIB_FILE,
        "plan-id": "COV1117612MRE3",
    }
    assert build_confirm_link(plan_data, {CONF_SOURCE: SOURCE_PASTE}) is None
    assert build_confirm_link(plan_data, None) is None
    assert build_confirm_link(plan_data, {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: "../x.json"}) is None


async def test_confirm_step(hass, sydney, entry):
    # A pasted plan can't be confirmed: no menu item
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["menu_options"] == ["plan", "share"]
    hass.config_entries.options.async_abort(result["flow_id"])

    source = {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: LIB_FILE}
    hass.config_entries.async_update_entry(entry, options={**entry.options, "plan_source": source})
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["menu_options"] == ["plan", "share", "confirm"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "confirm"})
    assert result["step_id"] == "confirm"
    assert _query(result["description_placeholders"]["url"])["plan-file"] == LIB_FILE
    options_before = dict(entry.options)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "confirm_done"
    assert dict(entry.options) == options_before
