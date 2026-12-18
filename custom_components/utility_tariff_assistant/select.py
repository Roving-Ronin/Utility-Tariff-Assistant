"""Active tariff: choose the plan in use."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntry, ConfigEntryChange
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import TariffConfigEntry
from .active import ActiveRuntime, plan_entries
from .const import (
    ACTIVE_UNIQUE_ID,
    CONF_GAS_ACTIVE_ENTRY,
    CONF_WATER_ACTIVE_ENTRY,
    DOMAIN,
    ELECTRICITY_DEVICE,
    GAS_UNIQUE_ID,
    WATER_UNIQUE_ID,
    signal_active,
    signal_gas,
    signal_water,
)
from .gas_runtime import GasRuntime, gas_plan_entries
from .gas_sensor import gas_device
from .water_runtime import WaterRuntime, water_plan_entries
from .water_sensor import water_device

PARALLEL_UPDATES = 0
NO_PLAN = "No active plan"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TariffConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    entities: list[SelectEntity] = [ActivePlanSelect(entry.runtime_data)] if entry.runtime_data.electricity else []
    if (gas_runtime := entry.runtime_data.gas) is not None:
        entities.append(GasPlanSelect(gas_runtime))
    if (water_runtime := entry.runtime_data.water) is not None:
        entities.append(WaterPlanSelect(water_runtime))
    async_add_entities(entities)


class GasPlanSelect(SelectEntity):
    """The gas plan in use (the Gas Tariff device), chosen from the gas plans."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "gas_active_plan"
    _attr_icon = "mdi:list-status"

    def __init__(self, runtime: GasRuntime) -> None:
        self.runtime = runtime
        self._attr_unique_id = f"{GAS_UNIQUE_ID}_active_plan"
        self.entity_id = "select.uta_gas_active_tariff_plan"
        self._attr_device_info = gas_device()
        self.hass = runtime.hass
        self._by_name: dict[str, str] = {}
        self._update()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_gas(), self._async_refresh))
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._async_entries_changed))
        self._update()

    @callback
    def _async_entries_changed(self, _change: ConfigEntryChange, entry: ConfigEntry) -> None:
        if entry.domain == DOMAIN:
            self._async_refresh()

    @callback
    def _async_refresh(self) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        self._by_name = {e.title: e.entry_id for e in gas_plan_entries(self.hass)}
        active = self.runtime.options.get(CONF_GAS_ACTIVE_ENTRY)
        current = next((n for n, i in self._by_name.items() if i == active), None)
        self._attr_options = [*self._by_name] if current else [NO_PLAN, *self._by_name]
        self._attr_current_option = current or NO_PLAN

    async def async_select_option(self, option: str) -> None:
        if option not in self._by_name:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_plan")
        entry = self.runtime.entry  # Active Tariff reloads with the new gas plan in use
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_GAS_ACTIVE_ENTRY: self._by_name[option]})


class WaterPlanSelect(GasPlanSelect):
    """The water plan in use (the Water Tariff device), chosen from the water plans (moving house: another area)."""

    _attr_translation_key = "water_active_plan"
    _attr_icon = "mdi:list-status"

    def __init__(self, runtime: WaterRuntime) -> None:  # noqa: D107
        self.runtime = runtime  # type: ignore[assignment]
        self._attr_unique_id = f"{WATER_UNIQUE_ID}_active_plan"
        self.entity_id = "select.uta_water_active_tariff_plan"
        self._attr_device_info = water_device()
        self.hass = runtime.hass
        self._by_name = {}
        self._update()

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_water(), self._async_refresh))
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._async_entries_changed))
        self._update()

    def _update(self) -> None:
        self._by_name = {e.title: e.entry_id for e in water_plan_entries(self.hass)}
        active = self.runtime.options.get(CONF_WATER_ACTIVE_ENTRY)
        current = next((n for n, i in self._by_name.items() if i == active), None)
        self._attr_options = [*self._by_name] if current else [NO_PLAN, *self._by_name]
        self._attr_current_option = current or NO_PLAN

    async def async_select_option(self, option: str) -> None:
        if option not in self._by_name:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_plan")
        entry = self.runtime.entry  # Active Tariff reloads with the new water plan in use
        self.hass.config_entries.async_update_entry(
            entry, options={**entry.options, CONF_WATER_ACTIVE_ENTRY: self._by_name[option]})


class ActivePlanSelect(SelectEntity):
    """The plan in use, chosen from the imported plans (by their names in Home Assistant)."""

    _attr_has_entity_name = False  # named on its own, like the grid sensors
    _attr_should_poll = False
    _attr_name = "Plan"  # shown after the device: "Active Tariff Plan"
    _attr_icon = "mdi:list-status"

    def __init__(self, runtime: ActiveRuntime) -> None:
        self.runtime = runtime
        self._attr_unique_id = f"{ACTIVE_UNIQUE_ID}_active_plan"
        self.entity_id = "select.uta_grid_active_tariff_plan"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, ACTIVE_UNIQUE_ID)},
            name=ELECTRICITY_DEVICE,
            manufacturer="Utility Tariff Assistant",
            entry_type=DeviceEntryType.SERVICE,
        )
        self._by_name: dict[str, str] = {}
        self.hass = runtime.hass
        self._update()  # options are read before the entity is added

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_active(), self._async_refresh))
        # Plans added, renamed or removed change the options
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_CONFIG_ENTRY_CHANGED, self._async_entries_changed)
        )
        self._update()

    @callback
    def _async_entries_changed(self, _change: ConfigEntryChange, entry: ConfigEntry) -> None:
        if entry.domain == DOMAIN:
            self._async_refresh()

    @callback
    def _async_refresh(self) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        self._by_name = {}
        for entry in plan_entries(self.hass):
            name, n = entry.title, 2
            while name in self._by_name:  # two plans with the same name: number the later ones
                name, n = f"{entry.title} ({n})", n + 1
            self._by_name[name] = entry.entry_id
        active = self.runtime.active_entry_id
        current = next((name for name, entry_id in self._by_name.items() if entry_id == active), None)
        self._attr_options = [*self._by_name] if current else [NO_PLAN, *self._by_name]
        self._attr_current_option = current or NO_PLAN
        scheduled = self.runtime.scheduled_switch
        target = self.hass.config_entries.async_get_entry(scheduled[0]) if scheduled else None
        self._attr_extra_state_attributes = {
            "scheduled_plan": target.title if target else None,
            "scheduled_at": dt_util.as_local(scheduled[1]).isoformat() if scheduled else None,
        }

    async def async_select_option(self, option: str) -> None:
        if option == NO_PLAN:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="choose_a_plan")
        self.runtime.async_set_active(self._by_name[option])
