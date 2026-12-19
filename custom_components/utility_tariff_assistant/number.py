"""The Meter Reading for the Gas and Water Tariffs (maintainer 2026-12-19): what the meter should read now, and a box
to type what it does read.

With a meter sensor, typing the dial's figure lines the reading up with it (an offset: usage isn't touched, the
sensor already counted it). Without one, it's a reading: the gas or water since the last one is spread over the days
between and priced. Entity IDs are set here: `number.uta_gas_meter_reading`, `number.uta_water_meter_reading`.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, GAS_SLUG, GAS_UNIQUE_ID, WATER_SLUG, WATER_UNIQUE_ID, signal_gas, signal_water
from .gas_sensor import gas_device
from .water_sensor import water_device


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback) -> None:
    active = entry.runtime_data
    entities: list[NumberEntity] = []
    if getattr(active, "gas", None) is not None:
        entities.append(MeterReading(active.gas, "gas"))
    if getattr(active, "water", None) is not None:
        entities.append(MeterReading(active.water, "water"))
    async_add_entities(entities)


class MeterReading(NumberEntity):
    """The gas meter's figure in m³, or the water meter's in kL (= m³)."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 0
    _attr_native_max_value = 100_000_000
    _attr_native_step = 0.001
    _attr_icon = "mdi:counter"

    def __init__(self, runtime: Any, fuel: str) -> None:
        self.runtime, self.fuel = runtime, fuel
        self._attr_translation_key = f"{fuel}_meter_reading"
        if fuel == "gas":
            self._attr_unique_id = f"{GAS_UNIQUE_ID}_meter_reading"
            self.entity_id = f"number.{GAS_SLUG}_meter_reading"
            self._attr_device_info = gas_device()
            self._attr_device_class = NumberDeviceClass.GAS
            self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
        else:
            self._attr_unique_id = f"{WATER_UNIQUE_ID}_meter_reading"
            self.entity_id = f"number.{WATER_SLUG}_meter_reading"
            self._attr_device_info = water_device()
            self._attr_native_unit_of_measurement = "kL"  # what water notices print (Home Assistant's water class has no kL)

    async def async_added_to_hass(self) -> None:
        signal = signal_gas() if self.fuel == "gas" else signal_water()
        self.async_on_remove(async_dispatcher_connect(self.hass, signal, self._async_refresh))

    @callback
    def _async_refresh(self) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        value = self.runtime.meter_now()
        return None if value is None else round(value, 3)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        runtime = self.runtime
        if runtime.sensor:
            return {"meter_sensor": runtime.sensor, "offset": round(runtime.meter_offset, 3),
                    "calibrations": runtime.calibrations}
        return {"last_reading_date": runtime.read_date.isoformat() if runtime.read_date else None}

    async def async_set_native_value(self, value: float) -> None:
        try:
            self.runtime.set_meter(value, dt_util.now().date())
        except ValueError as err:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key=f"bad_{self.fuel}_reading",
                                         translation_placeholders={"detail": str(err)}) from err
