"""Gas sensors: the Gas Tariff device on Active Tariff (prices, usage, totals, cheapest plan), and each gas plan's.

Named with their device (maintainer 2026-12-11): the Gas Tariff page shows "Import Price (MJ)", elsewhere it's
"Gas Tariff Import Price (MJ)". Entity IDs are set here, never from the plan: `sensor.uta_gas_*`, and
`sensor.<slug>_*` for a plan.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .const import CONF_SLUG, DOMAIN, GAS_DEVICE, GAS_SLUG, GAS_UNIQUE_ID, signal_gas
from .engine import gas
from .gas_runtime import GasPlanRuntime, GasRuntime, gas_plan_entries

PERIODS = ("today", "total", "lifetime")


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
    entities: list[SensorEntity] = [GasPriceSensor(runtime, "MJ"), GasPriceSensor(runtime, "m³"),
                                    GasUsageSensor(runtime, "MJ"), GasUsageSensor(runtime, "m³"),
                                    GasSupplyRateSensor(runtime), GasCheapestPlanSensor(runtime)]
    entities += [GasTotalSensor(runtime, key, period) for key in ("import_cost", "supply_charge", "bill")
                 for period in PERIODS]
    entities += [GasPeriodUsageSensor(runtime, unit, period) for unit in ("MJ", "m³") for period in ("today", "total")]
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


class GasUsageSensor(GasTariffEntity):
    """Gas counted since set up: MJ (with each day's heat value and correction) for the Energy dashboard, and the
    meter's own m³."""

    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 1

    def __init__(self, runtime: GasRuntime, unit: str) -> None:
        self.unit = unit
        super().__init__(runtime, "usage_mj" if unit == "MJ" else "usage_m3")
        if unit == "MJ":
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.MEGA_JOULE
            self._attr_icon = "mdi:fire"
        else:
            self._attr_device_class = SensorDeviceClass.GAS
            self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
            self._attr_icon = "mdi:meter-gas"

    @property
    def available(self) -> bool:
        return self.runtime.unit is not None and (self.unit == "MJ" or gas.is_volume(self.runtime.unit))

    def _update(self) -> None:
        self._attr_native_value = round(self.runtime.lifetime["mj" if self.unit == "MJ" else "m3"], 3)
        self._attr_extra_state_attributes = {"meter": self.runtime.sensor, "meter_unit": self.runtime.unit}


class GasTotalSensor(GasTariffEntity):
    """What the plan in use charges for gas used, or its supply charge: today, this bill (Total), all time."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(self, runtime: GasRuntime, key: str, period: str) -> None:
        self.key, self.period = key, period
        super().__init__(runtime, f"{key}_{period}")
        self._attr_icon = {"import_cost": "mdi:cash-minus", "bill": "mdi:receipt-text"}.get(key, "mdi:transmission-tower")

    @property
    def available(self) -> bool:
        return self.runtime.plan_runtime is not None

    def _update(self) -> None:
        plan = self.runtime.plan_runtime
        totals = self.runtime.totals()
        if plan is None or not totals:
            self._attr_native_value = None
            return
        self._attr_native_unit_of_measurement = plan.currency
        self._attr_native_value = round(totals[self.key][self.period], 4)
        today = dt_util.now().date()
        start = {"today": today, "total": self.runtime.billing().start_for(today)}.get(self.period)
        self._attr_last_reset = dt_util.start_of_local_day(start) if start else None
        self._attr_extra_state_attributes = self._plan()


class GasPeriodUsageSensor(GasTariffEntity):
    """Gas used today and this bill (Total), in MJ or m³ (maintainer 2026-12-18); lifetime is Usage (MJ) / (m³)."""

    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    def __init__(self, runtime: GasRuntime, unit: str, period: str) -> None:
        self.unit, self.period = ("mj" if unit == "MJ" else "m3"), period
        super().__init__(runtime, f"usage_{self.unit}_{period}")
        if unit == "MJ":
            self._attr_device_class = SensorDeviceClass.ENERGY
            self._attr_native_unit_of_measurement = UnitOfEnergy.MEGA_JOULE
            self._attr_icon = "mdi:fire"
        else:
            self._attr_device_class = SensorDeviceClass.GAS
            self._attr_native_unit_of_measurement = UnitOfVolume.CUBIC_METERS
            self._attr_icon = "mdi:meter-gas"

    @property
    def available(self) -> bool:
        return self.runtime.usage(self.unit) is not None

    def _update(self) -> None:
        usage = self.runtime.usage(self.unit)
        self._attr_native_value = round(usage[self.period], 3) if usage else None
        today = dt_util.now().date()
        start = today if self.period == "today" else self.runtime.billing().start_for(today)
        self._attr_last_reset = dt_util.start_of_local_day(start)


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


class GasCheapestPlanSensor(GasTariffEntity):
    """The gas plans ranked by this bill so far (usage priced over the bill's days, plus supply)."""

    _attr_icon = "mdi:podium"

    def __init__(self, runtime: GasRuntime) -> None:
        super().__init__(runtime, "cheapest_plan")

    def _update(self) -> None:
        ranked = []
        for entry in gas_plan_entries(self.runtime.hass):
            plan = getattr(entry, "runtime_data", None)
            if isinstance(plan, GasPlanRuntime) and (bill := self.runtime.price_bill(plan)):
                ranked.append({"plan": entry.title, "entry_id": entry.entry_id, **bill})
        ranked.sort(key=lambda p: p["total"])
        self._attr_native_value = ranked[0]["plan"] if ranked else None
        active = self.runtime.active_entry
        current = next((p for p in ranked if active and p["entry_id"] == active.entry_id), None)
        self._attr_extra_state_attributes = {
            **self._plan(), "plans": ranked,
            "saving_this_bill": round(current["total"] - ranked[0]["total"], 2) if current and ranked else None,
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
    return [GasPlanPriceSensor(runtime, "MJ"), GasPlanPriceSensor(runtime, "m³"), GasPlanSupplySensor(runtime),
            GasBillSensor(runtime, "total"), GasBillSensor(runtime, "last_bill")]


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


class GasBillSensor(GasPlanEntity):
    """This plan's bill for this bill period so far, or the last one, on the Gas Tariff's counts."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:receipt-text"

    def __init__(self, runtime: GasPlanRuntime, which: str) -> None:
        self.which = which
        super().__init__(runtime, f"bill_estimate_{which}", f"bill_estimate_{which}", f"gas_plan_bill_{which}")
        if which == "total":
            self._attr_state_class = SensorStateClass.TOTAL

    def _update(self) -> None:
        bill = self.runtime.bill(self.which)
        self._attr_native_unit_of_measurement = self.runtime.currency
        self._attr_native_value = bill["total"] if bill else None
        self._attr_extra_state_attributes = bill or {}
        if self.which == "total" and bill:
            self._attr_last_reset = dt_util.start_of_local_day(date.fromisoformat(bill["from"]))

