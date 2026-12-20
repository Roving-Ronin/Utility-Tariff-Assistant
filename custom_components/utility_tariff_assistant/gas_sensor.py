"""Gas sensors: the Gas Tariff device on Active Tariff (prices, supply charge rate, the heating value and correction
factor used for m³), and each gas plan's.

Named with their device (maintainer 2026-12-11): the Gas Tariff page shows "Import Price (MJ)", elsewhere it's
"Gas Tariff Import Price (MJ)". Entity IDs are set here, never from the plan: `sensor.uta_gas_*`, and
`sensor.<slug>_*` for a plan.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .const import CONF_GAS_HEATING_ZONE, CONF_SLUG, DOMAIN, GAS_DEVICE, GAS_SLUG, GAS_UNIQUE_ID, signal_gas
from .engine import gas
from .gas_runtime import GasPlanRuntime, GasRuntime, has_blocks

def gas_device() -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, GAS_UNIQUE_ID)}, name=GAS_DEVICE, manufacturer="Utility Tariff Assistant",
                      entry_type=DeviceEntryType.SERVICE)


class GasEntity(SensorEntity):
    """An entity that follows the Gas Tariff's counts (and the plan in use)."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_gas(), self._async_refresh))
        self._update()

    @callback
    def _async_refresh(self) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        """Recompute the state."""


class GasTariffEntity(GasEntity):
    def __init__(self, runtime: GasRuntime, key: str) -> None:
        self.runtime = runtime
        self._attr_unique_id = f"{GAS_UNIQUE_ID}_{key}"
        self._attr_translation_key = f"gas_{key}"
        self.entity_id = f"sensor.{GAS_SLUG}_{key}"
        self._attr_device_info = gas_device()

    def _plan(self) -> dict[str, Any]:
        entry = self.runtime.active_entry
        return {"active_plan": entry.title if entry else None}


def gas_tariff_entities(runtime: GasRuntime) -> list[SensorEntity]:
    entities: list[SensorEntity] = [
        GasPriceSensor(runtime, "MJ"), GasPriceSensor(runtime, "m³"), GasSupplyRateSensor(runtime),
        GasFactorSensor(runtime, "heating_value"), GasFactorSensor(runtime, "correction_factor")]
    # Current Step only for a plan in use with blocks (maintainer 2026-12-20: not made, rather than unavailable);
    # choosing another gas plan reloads Active Tariff, so it follows
    entry = runtime.active_entry
    if entry is not None and has_blocks(entry.options.get("plan") or {}):
        entities.append(GasStepSensor(runtime))
    return entities


class GasPriceSensor(GasTariffEntity):
    """The plan in use's price of the next MJ (or m³ of metered gas, with this bill's heat value and correction)."""

    _attr_suggested_display_precision = 4
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:fire"

    def __init__(self, runtime: GasRuntime, unit: str) -> None:
        self.unit = unit
        super().__init__(runtime, "import_price_mj" if unit == "MJ" else "import_price_m3")

    @property
    def available(self) -> bool:
        return self.runtime.plan_runtime is not None

    def _update(self) -> None:
        plan = self.runtime.plan_runtime
        if plan is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = self._plan()
            return
        rate, attributes = plan.price_now()
        hv, cf = self.runtime.factors(dt_util.now().date())
        self._attr_native_unit_of_measurement = f"{plan.currency}/{self.unit}"
        self._attr_native_value = round(rate if self.unit == "MJ" else gas.price_per_m3(rate, hv, cf), 6)
        self._attr_extra_state_attributes = {**self._plan(), **attributes, "heating_value": hv, "correction": cf,
                                             "forecast": [{"time": dt_util.now().isoformat(),
                                                           "value": self._attr_native_value}]}


class GasSupplyRateSensor(GasTariffEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:transmission-tower"

    def __init__(self, runtime: GasRuntime) -> None:
        super().__init__(runtime, "supply_charge_rate")

    @property
    def available(self) -> bool:
        return self.runtime.plan_runtime is not None

    def _update(self) -> None:
        plan = self.runtime.plan_runtime
        if plan is None:
            self._attr_native_value = None
            return
        self._attr_native_unit_of_measurement = f"{plan.currency}/d"
        self._attr_native_value = round(plan.supply_rate(dt_util.now().date()), 6)
        self._attr_extra_state_attributes = self._plan()


class GasFactorSensor(GasTariffEntity):
    """The heating value or pressure correction factor converting the meter's m³ to MJ today (maintainer 2026-12-20).
    The gas network's and the home's figures, not a plan's: the same for every gas plan. Diagnostic: they explain the
    m³ price rather than being one. Source: the Victorian zone's AEMO value, else the setting, else typical."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, runtime: GasRuntime, key: str) -> None:
        super().__init__(runtime, key)
        self.key = key
        if key == "heating_value":
            self._attr_native_unit_of_measurement = "MJ/m³"
            self._attr_suggested_display_precision = 2
            self._attr_icon = "mdi:fire-circle"
        else:
            self._attr_suggested_display_precision = 4
            self._attr_icon = "mdi:gauge"

    def _update(self) -> None:
        today = dt_util.now().date()
        values, sources = self.runtime.factors(today), self.runtime.factors_source(today)
        index = 0 if self.key == "heating_value" else 1
        self._attr_native_value = values[index]
        attributes: dict[str, Any] = {"source": sources[index]}
        if sources[index] == "zone":
            attributes["heating_zone"] = self.runtime.options.get(CONF_GAS_HEATING_ZONE)
        self._attr_extra_state_attributes = attributes


class GasStepSensor(GasTariffEntity):
    """The block (step) this bill has reached (maintainer 2026-12-20): the one the next MJ is priced in, from the
    engine's `step_reached` (the same as the price), with where it ends so far and the MJ left before the next. Made
    only for a plan in use with blocks. Diagnostic, no long-term statistics."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 0
    _attr_icon = "mdi:stairs-up"

    def __init__(self, runtime: GasRuntime) -> None:
        super().__init__(runtime, "current_step")

    @property
    def available(self) -> bool:
        return self.runtime.plan_runtime is not None

    def _update(self) -> None:
        plan = self.runtime.plan_runtime
        if plan is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = self._plan()
            return
        step = plan.step_now()
        self._attr_native_value = step.number
        self._attr_extra_state_attributes = {
            **self._plan(), "steps_in_plan": step.of, "rate": step.rate, "mj_this_bill": round(step.used, 1),
            "step_ends_at_mj": None if step.ends_at is None else round(step.ends_at, 1),
            "mj_left_before_next_step": None if step.left is None else round(step.left, 1),
        }


# ----- a gas plan entry ---------------------------------------------------------------------------------------


class GasPlanEntity(GasEntity):
    def __init__(self, runtime: GasPlanRuntime, key: str, object_id: str, translation_key: str) -> None:
        self.runtime = runtime
        entry = runtime.entry
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = translation_key
        self.entity_id = f"sensor.{entry.data[CONF_SLUG]}_{object_id}"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title,
                                            manufacturer=runtime.resolver.plan_for(dt_util.now().date()).retailer,
                                            model=runtime.resolver.plan_for(dt_util.now().date()).plan,
                                            entry_type=DeviceEntryType.SERVICE)


def gas_plan_entities(runtime: GasPlanRuntime) -> list[SensorEntity]:
    return [GasPlanPriceSensor(runtime, "MJ"), GasPlanPriceSensor(runtime, "m³"), GasPlanSupplySensor(runtime)]


class GasPlanPriceSensor(GasPlanEntity):
    """This plan's price of the next MJ on this bill's usage so far (unique ID `{entry_id}_import_price`, as an
    electricity plan's, so tools find a plan's price the same way)."""

    _attr_suggested_display_precision = 4
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:fire"

    def __init__(self, runtime: GasPlanRuntime, unit: str) -> None:
        self.unit = unit
        if unit == "MJ":
            super().__init__(runtime, "import_price", "import_price_mj", "gas_plan_import_price_mj")
        else:
            super().__init__(runtime, "import_price_m3", "import_price_m3", "gas_plan_import_price_m3")

    def _update(self) -> None:
        rate, attributes = self.runtime.price_now()
        hub = self.runtime.hub()
        hv, cf = hub.factors(dt_util.now().date()) if hub else (gas.TYPICAL_HEATING_VALUE, gas.TYPICAL_CORRECTION)
        self._attr_native_unit_of_measurement = f"{self.runtime.currency}/{self.unit}"
        self._attr_native_value = round(rate if self.unit == "MJ" else gas.price_per_m3(rate, hv, cf), 6)
        self._attr_extra_state_attributes = {**attributes, "forecast": [{"time": dt_util.now().isoformat(),
                                                                         "value": self._attr_native_value}]}


class GasPlanSupplySensor(GasPlanEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:transmission-tower"

    def __init__(self, runtime: GasPlanRuntime) -> None:
        super().__init__(runtime, "supply_charge", "supply_charge", "gas_plan_supply_charge")

    def _update(self) -> None:
        self._attr_native_unit_of_measurement = f"{self.runtime.currency}/d"
        self._attr_native_value = round(self.runtime.supply_rate(dt_util.now().date()), 6)
