"""Setup's grid sensor suggestions (meters.py, maintainer 2026-12-09): the Energy dashboard first, then a known
system from the library's plans/meters.json, and only running energy totals."""

from __future__ import annotations

import json
from pathlib import Path

from homeassistant import config_entries
from homeassistant.components.energy.data import async_get_manager
from homeassistant.helpers import entity_registry as er
import pytest

from custom_components.utility_tariff_assistant import meters
from custom_components.utility_tariff_assistant.const import (
    CONF_EXPORT_SENSOR, CONF_IMPORT_SENSOR, CONF_PLAN_JSON, CONF_SOURCE, DOMAIN, SOURCE_PASTE,
)

from .conftest import KNOWN_METERS

KNOWN = json.loads((Path(__file__).resolve().parent.parent / "plans" / "meters.json").read_text())["systems"]
TOTAL = {"device_class": "energy", "state_class": "total", "unit_of_measurement": "kWh"}


def _sensor(hass, platform, unique_id, entity_id, attributes=TOTAL, value="1234.5"):
    er.async_get(hass).async_get_or_create("sensor", platform, unique_id, suggested_object_id=entity_id.split(".")[1])
    hass.states.async_set(entity_id, value, attributes)


async def test_energy_dashboard_comes_first(hass):
    _sensor(hass, "sigen", "e1_plant_accumulated_grid_import_energy", "sensor.sigen_plant_total_imported_energy")
    hass.states.async_set("sensor.meter_in", "10", TOTAL)
    hass.states.async_set("sensor.meter_out", "20", {**TOTAL, "unit_of_measurement": "MWh"})
    manager = await async_get_manager(hass)
    manager.data = {"energy_sources": [{"type": "grid", "flow_from": [{"stat_energy_from": "sensor.meter_in"}],
                                        "flow_to": [{"stat_energy_to": "sensor.meter_out"}]}]}
    KNOWN_METERS.extend(KNOWN)
    found = await meters.async_detect(hass)
    assert found.source == "Energy dashboard"
    assert found.sensors == {CONF_IMPORT_SENSOR: "sensor.meter_in", CONF_EXPORT_SENSOR: "sensor.meter_out"}


@pytest.mark.parametrize(("platform", "imp", "exp", "name"), [
    ("sigen", "01ABC_plant_accumulated_grid_import_energy", "01ABC_plant_accumulated_grid_export_energy",
     "Sigenergy Local Modbus"),
    ("mqtt", "sigen_0_grid_sensor_lifetime_import_energy", "sigen_0_grid_sensor_lifetime_export_energy",
     "sigenergy2mqtt"),
    ("integration", "imported_energy_total", "exported_energy_total", "Energy Manager"),
])
async def test_known_systems(hass, platform, imp, exp, name):
    _sensor(hass, platform, imp, "sensor.renamed_import")  # matched by unique ID, whatever the entity ID
    _sensor(hass, platform, exp, "sensor.renamed_export")
    found = meters.from_known_systems(hass, KNOWN)
    assert found.source == name
    assert found.sensors == {CONF_IMPORT_SENSOR: "sensor.renamed_import", CONF_EXPORT_SENSOR: "sensor.renamed_export"}


async def test_only_energy_totals_are_suggested(hass):
    _sensor(hass, "integration", "imported_energy_total", "sensor.daily_import",
            {**TOTAL, "state_class": "measurement"})  # not a running total
    _sensor(hass, "integration", "exported_energy_total", "sensor.export_power",
            {"device_class": "power", "state_class": "measurement", "unit_of_measurement": "kW"})
    assert meters.from_known_systems(hass, KNOWN) is None
    assert await meters.async_detect(hass) is None


async def test_setup_suggests_what_it_found(hass, sydney, plan_data):
    _sensor(hass, "sigen", "e1_plant_accumulated_grid_import_energy", "sensor.sigen_plant_total_imported_energy")
    _sensor(hass, "sigen", "e1_plant_accumulated_grid_export_energy", "sensor.sigen_plant_total_exported_energy")
    KNOWN_METERS.extend(KNOWN)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_SOURCE: SOURCE_PASTE})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PLAN_JSON: json.dumps(plan_data)})
    assert result["step_id"] == "meters"
    assert result["description_placeholders"] == {"found": "Sigenergy Local Modbus"}
    suggested = {str(k): (k.description or {}).get("suggested_value") for k in result["data_schema"].schema}
    assert suggested[CONF_IMPORT_SENSOR] == "sensor.sigen_plant_total_imported_energy"
    assert suggested[CONF_EXPORT_SENSOR] == "sensor.sigen_plant_total_exported_energy"


def test_gwh_is_read():
    from custom_components.utility_tariff_assistant.const import ENERGY_UNIT_FACTORS

    assert ENERGY_UNIT_FACTORS["GWh"] == 1_000_000.0
