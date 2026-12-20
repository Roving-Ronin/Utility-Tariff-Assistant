"""Water sensors: the Water Tariff device on Active Tariff (price, fixed charges a day), and each water plan's.

Named with their device, as gas's: the Water Tariff page shows "Usage Price", elsewhere it's "Water Tariff Usage
Price". Entity IDs are set here, never from the plan: `sensor.uta_water_*`, and `sensor.<slug>_*`.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import UnitOfVolume
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .const import CONF_SLUG, DOMAIN, WATER_DEVICE, WATER_SLUG, WATER_UNIQUE_ID, signal_water
from .water_runtime import WaterPlanRuntime, WaterRuntime

def water_device() -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, WATER_UNIQUE_ID)}, name=WATER_DEVICE,
                      manufacturer="Utility Tariff Assistant", entry_type=DeviceEntryType.SERVICE)


class WaterEntity(SensorEntity):
    """An entity that follows the Water Tariff's counts (and the plan in use)."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_water(), self._async_refresh))
        self._update()

    @callback
    def _async_refresh(self) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        """Recompute the state."""


class WaterTariffEntity(WaterEntity):
    def __init__(self, runtime: WaterRuntime, key: str) -> None:
        self.runtime = runtime
        self._attr_unique_id = f"{WATER_UNIQUE_ID}_{key}"
        self._attr_translation_key = f"water_{key}"
        self.entity_id = f"sensor.{WATER_SLUG}_{key}"
        self._attr_device_info = water_device()

    def _plan(self) -> dict[str, Any]:
        entry = self.runtime.active_entry
        return {"active_plan": entry.title if entry else None}

    @property
    def available(self) -> bool:
        return self.runtime.plan_runtime is not None


def water_tariff_entities(runtime: WaterRuntime) -> list[SensorEntity]:
    return [WaterPriceSensor(runtime), WaterFixedRateSensor(runtime)]


class WaterPriceSensor(WaterTariffEntity):
    """The plan in use's price of the next kL: the step this bill has reached, sewerage usage included on sewer."""

    _attr_suggested_display_precision = 4
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:water"

    def __init__(self, runtime: WaterRuntime) -> None:
        super().__init__(runtime, "import_price")

    def _update(self) -> None:
        plan = self.runtime.plan_runtime
        if plan is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = self._plan()
            return
        rate, attributes = plan.price_now()
        self._attr_native_unit_of_measurement = f"{plan.currency}/{UnitOfVolume.CUBIC_METERS}"
        self._attr_native_value = round(rate, 6)
        self._attr_extra_state_attributes = {**self._plan(), **attributes,
                                             "forecast": [{"time": dt_util.now().isoformat(),
                                                           "value": self._attr_native_value}]}


class WaterFixedRateSensor(WaterTariffEntity):
    """The home's fixed charges a day (water access, sewerage, other on the water notice), each in the attributes."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:water-check"

    def __init__(self, runtime: WaterRuntime) -> None:
        super().__init__(runtime, "fixed_charges_rate")

    def _update(self) -> None:
        plan = self.runtime.plan_runtime
        if plan is None:
            self._attr_native_value = None
            return
        fixed = plan.fixed()
        self._attr_native_unit_of_measurement = f"{plan.currency}/d"
        self._attr_native_value = round(sum(f.per_day for f in fixed), 6)
        settings = plan.settings()
        self._attr_extra_state_attributes = {
            **self._plan(), "charges": {f.id: {"name": f.name, "per_day": round(f.per_day, 4)} for f in fixed},
            "meter_mm": settings["meter_mm"], "sewered": settings["sewered"],
        }


class WaterPlanEntity(WaterEntity):
    def __init__(self, runtime: WaterPlanRuntime, key: str, translation_key: str) -> None:
        self.runtime = runtime
        entry = runtime.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = translation_key
        self.entity_id = f"sensor.{entry.data[CONF_SLUG]}_{key}"
        plan = runtime.plan
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title,
                                            manufacturer=plan.get("retailer"), model=plan.get("dnsp"),
                                            entry_type=DeviceEntryType.SERVICE)


def water_plan_entities(runtime: WaterPlanRuntime) -> list[SensorEntity]:
    return [WaterPlanPriceSensor(runtime), WaterPlanFixedSensor(runtime)]


class WaterPlanPriceSensor(WaterPlanEntity):
    """This plan's price of the next kL (unique ID `{entry_id}_import_price`, as other plans', so tools find it)."""

    _attr_suggested_display_precision = 4
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:water"

    def __init__(self, runtime: WaterPlanRuntime) -> None:
        super().__init__(runtime, "import_price", "water_plan_import_price")

    def _update(self) -> None:
        rate, attributes = self.runtime.price_now()
        self._attr_native_unit_of_measurement = f"{self.runtime.currency}/{UnitOfVolume.CUBIC_METERS}"
        self._attr_native_value = round(rate, 6)
        self._attr_extra_state_attributes = {**attributes, "forecast": [{"time": dt_util.now().isoformat(),
                                                                         "value": self._attr_native_value}]}


class WaterPlanFixedSensor(WaterPlanEntity):
    """This plan's fixed charges a day for the home's settings."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:water-check"

    def __init__(self, runtime: WaterPlanRuntime) -> None:
        super().__init__(runtime, "fixed_charges", "water_plan_fixed_charges")

    def _update(self) -> None:
        fixed = self.runtime.fixed()
        self._attr_native_unit_of_measurement = f"{self.runtime.currency}/d"
        self._attr_native_value = round(sum(f.per_day for f in fixed), 6)
        self._attr_extra_state_attributes = {"charges": {f.id: {"name": f.name, "per_day": round(f.per_day, 4)}
                                                         for f in fixed}}
