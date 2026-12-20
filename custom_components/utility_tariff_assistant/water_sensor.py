"""Water sensors: the Water Tariff device on Active Tariff (price, fixed charges a day, and the diagnostics: meter size
and step 1 allowance), and each water plan's.

Named with their device, as gas's: the Water Tariff page shows "Usage Price", elsewhere it's "Water Tariff Usage
Price". Entity IDs are set here, never from the plan: `sensor.uta_water_*`, and `sensor.<slug>_*`.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfLength, UnitOfVolume
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .const import CONF_SLUG, DOMAIN, WATER_DEVICE, WATER_SLUG, WATER_UNIQUE_ID, signal_water
from .water_runtime import WaterPlanRuntime, WaterRuntime, home_settings, usage_steps

ALLOWANCE_RESETS = ("day", "quarter", "year")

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
    return [WaterPriceSensor(runtime), WaterFixedRateSensor(runtime), WaterMeterSizeSensor(runtime),
            WaterAllowanceSensor(runtime)]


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


class WaterMeterSizeSensor(WaterTariffEntity):
    """The meter size the plan in use is priced on (maintainer 2026-12-20): the setting when the plan prices it, else the
    plan's default. Plans with one price for every meter have none. Diagnostic and without long-term statistics: it's a
    setting, not a measurement."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_native_unit_of_measurement = UnitOfLength.MILLIMETERS
    _attr_suggested_display_precision = 0
    _attr_icon = "mdi:pipe"

    def __init__(self, runtime: WaterRuntime) -> None:
        super().__init__(runtime, "meter_size")

    @property
    def available(self) -> bool:
        plan = self.runtime.plan_runtime
        return plan is not None and plan.settings()["meter_mm"] is not None

    def _update(self) -> None:
        plan = self.runtime.plan_runtime
        self._attr_native_value = plan.settings()["meter_mm"] if plan else None
        self._attr_extra_state_attributes = self._plan()


class WaterAllowanceSensor(WaterTariffEntity):
    """The water the plan in use's cheaper first step covers, for the meter size (maintainer 2026-12-20), in litres; how
    often it resets and the steps' prices in the attributes. Plans without steps have none. A daily allowance is
    applied over the bill on a meter read every few months, so it also shows the allowance so far this bill and the
    water used against it. Diagnostic, no long-term statistics."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.WATER
    _attr_native_unit_of_measurement = UnitOfVolume.LITERS
    _attr_suggested_display_precision = 0  # whole litres (the water class would show 800.00)
    _attr_icon = "mdi:water-check-outline"

    def __init__(self, runtime: WaterRuntime) -> None:
        super().__init__(runtime, "step_1_allowance")
        # The name says how often the allowance resets ("Step 1 Allowance (Daily)"): from the plan in use's pinned copy,
        # read now since the entity ID can't follow a plan (maintainer 2026-12-20). Choosing another water plan
        # reloads Active Tariff, so the name follows it.
        entry = runtime.active_entry
        plan = (entry.options.get("plan") if entry else None) or {}
        if plan.get("import"):
            steps, reset = usage_steps(plan, home_settings(dict(runtime.options), plan)["meter_mm"])
            if steps and steps[0].get("up_to_kl") is not None and reset in ALLOWANCE_RESETS:
                self._attr_translation_key = f"water_step_1_allowance_{reset}"

    def _steps(self) -> tuple[list[dict[str, Any]], str]:
        plan = self.runtime.plan_runtime
        if plan is None:
            return [], "day"
        return usage_steps(plan.plan, plan.settings()["meter_mm"])

    @property
    def available(self) -> bool:
        steps, _reset = self._steps()
        return bool(steps) and steps[0].get("up_to_kl") is not None

    def _update(self) -> None:
        steps, reset = self._steps()
        plan = self.runtime.plan_runtime
        if plan is None or not steps or steps[0].get("up_to_kl") is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = self._plan()
            return
        first = steps[0]["up_to_kl"]
        self._attr_native_value = round(first * 1000)
        attributes: dict[str, Any] = {
            **self._plan(), "resets": reset, "meter_mm": plan.settings()["meter_mm"],
            "step_1_rate": steps[0]["rate"], "rate_above": steps[1]["rate"] if len(steps) > 1 else None,
            "steps": [{"up_to_l": round(s["up_to_kl"] * 1000) if s.get("up_to_kl") is not None else None,
                       "rate": s["rate"]} for s in steps],
        }
        if reset == "day":
            attributes.update(self.runtime.allowance_this_bill(plan, first))
        self._attr_extra_state_attributes = attributes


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
