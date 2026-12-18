"""Setup's suggestions for the grid energy sensors (maintainer 2026-12-09): the Energy dashboard's grid sensors
first, else a known system's (the library's `plans/meters.json`: platform + a unique ID pattern, so renamed entities
still match). Only running energy totals qualify: device class energy, state class total / total increasing, a unit
Utility Tariff Assistant reads (Wh, kWh, MWh, GWh)."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import CONF_EXPORT_SENSOR, CONF_IMPORT_SENSOR, ENERGY_UNIT_FACTORS
from .plan_source import async_fetch_known_meters

_LOGGER = logging.getLogger(__name__)
ENERGY_DASHBOARD = "Energy dashboard"
TOTALS = {SensorStateClass.TOTAL, SensorStateClass.TOTAL_INCREASING}


@dataclass
class Found:
    sensors: dict[str, str]  # CONF_IMPORT_SENSOR / CONF_EXPORT_SENSOR -> entity ID
    source: str  # "Energy dashboard" or the system's name


def is_energy_total(hass: HomeAssistant, entity_id: str) -> bool:
    """A running energy total in a unit we read (a power sensor or a daily-reset one never is)."""
    state = hass.states.get(entity_id)
    if state is None:
        return False
    return (state.attributes.get(ATTR_DEVICE_CLASS) == SensorDeviceClass.ENERGY
            and state.attributes.get("state_class") in TOTALS
            and state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) in ENERGY_UNIT_FACTORS)


async def _from_energy_dashboard(hass: HomeAssistant) -> dict[str, str]:
    """The grid import and export sensors picked in the Energy dashboard (its first of each)."""
    try:
        from homeassistant.components.energy.data import async_get_manager  # noqa: PLC0415

        manager = await async_get_manager(hass)
    except Exception:  # noqa: BLE001 - no Energy dashboard: nothing to suggest from it
        _LOGGER.debug("Energy dashboard preferences not readable", exc_info=True)
        return {}
    found: dict[str, str] = {}
    for source in (manager.data or {}).get("energy_sources") or []:
        if source.get("type") != "grid":
            continue
        # flow_from / flow_to lists; a flat source names its sensors itself
        imports = [f.get("stat_energy_from") for f in source.get("flow_from") or []] + [source.get("stat_energy_from")]
        exports = [f.get("stat_energy_to") for f in source.get("flow_to") or []] + [source.get("stat_energy_to")]
        for key, names in ((CONF_IMPORT_SENSOR, imports), (CONF_EXPORT_SENSOR, exports)):
            if key not in found and (name := next((n for n in names if n and is_energy_total(hass, n)), None)):
                found[key] = name
    return found


async def async_dashboard_meter(hass: HomeAssistant, kind: str) -> str | None:
    """The Energy dashboard's water or gas meter (its Water / Gas consumption source), when it's a sensor in a unit we
    read: setup suggests it, so the Water or Gas Tariff counts the meter the dashboard already shows."""
    from .engine import gas  # noqa: PLC0415
    from .water_runtime import VOLUME_TO_KL  # noqa: PLC0415

    units = set(VOLUME_TO_KL) if kind == "water" else set(gas.VOLUME_TO_M3) | set(gas.ENERGY_TO_MJ)
    try:
        from homeassistant.components.energy.data import async_get_manager  # noqa: PLC0415

        manager = await async_get_manager(hass)
    except Exception:  # noqa: BLE001 - no Energy dashboard: nothing to suggest from it
        _LOGGER.debug("Energy dashboard preferences not readable", exc_info=True)
        return None
    for source in (manager.data or {}).get("energy_sources") or []:
        name = source.get("stat_energy_from") if source.get("type") == kind else None
        # An entity (an external statistic, "domain:id", isn't one) whose unit we read
        if isinstance(name, str) and (state := hass.states.get(name)) is not None and (
                state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) in units):
            return name
    return None


def from_known_systems(hass: HomeAssistant, systems: list[dict[str, Any]]) -> Found | None:
    """The first known system with a matching import or export sensor in the entity registry."""
    registry = er.async_get(hass)
    for system in systems:
        platform = system.get("platform")
        patterns = {key: system.get(field) for key, field in ((CONF_IMPORT_SENSOR, "import"),
                                                              (CONF_EXPORT_SENSOR, "export"))}
        found: dict[str, str] = {}
        for entry in registry.entities.values():
            if entry.platform != platform or entry.domain != "sensor" or entry.disabled_by:
                continue
            for key, pattern in patterns.items():
                if key in found or not isinstance(pattern, str):
                    continue
                try:
                    if re.fullmatch(pattern, entry.unique_id or "") and is_energy_total(hass, entry.entity_id):
                        found[key] = entry.entity_id
                except re.error:
                    _LOGGER.warning("Known meters: bad pattern for %s: %s", system.get("name"), pattern)
        if found:
            return Found(found, str(system.get("name") or platform))
    return None


async def async_detect(hass: HomeAssistant) -> Found | None:
    """Setup's suggestion: the Energy dashboard's sensors, else a known system's; None when neither has any."""
    if found := await _from_energy_dashboard(hass):
        return Found(found, ENERGY_DASHBOARD)
    return from_known_systems(hass, await async_fetch_known_meters(hass))
