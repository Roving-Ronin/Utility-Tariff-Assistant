"""Price sensors (with forecasts), capped-rate usage, and Active tariff's grid prices."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.util import dt as dt_util
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TariffConfigEntry
from .active import ActiveRuntime
from .const import (
    ACTIVE_SLUG,
    ELECTRICITY_DEVICE,
    ACTIVE_UNIQUE_ID,
    CONF_KIND,
    CONF_SLUG,
    DOMAIN,
    KIND_ACTIVE,
    STREAM_EXPORT,
    STREAM_IMPORT,
    signal_active,
)
from .engine import Period
from .gas_runtime import GasPlanRuntime
from .gas_sensor import gas_plan_entities, gas_tariff_entities
from .water_runtime import WaterPlanRuntime
from .water_sensor import water_plan_entities, water_tariff_entities
from .runtime import TariffRuntime

PARALLEL_UPDATES = 0

STREAM_LABEL = {STREAM_IMPORT: "Import", STREAM_EXPORT: "Export"}
FORECAST_ATTRIBUTES = frozenset({"forecast", "forecasts"})


async def async_setup_entry(
    hass: HomeAssistant,
    entry: TariffConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if entry.data.get(CONF_KIND) == KIND_ACTIVE:
        entities = active_entities(entry.runtime_data) if entry.runtime_data.electricity else []
        if (gas_runtime := entry.runtime_data.gas) is not None:
            entities += gas_tariff_entities(gas_runtime)  # the Gas Tariff device
        if (water_runtime := entry.runtime_data.water) is not None:
            entities += water_tariff_entities(water_runtime)  # the Water Tariff device
        # Drop the sensors Active tariff no longer makes (a control load's sensor cleared, the supply charge rate
        # that moved to the plans): left in the registry they'd show as unavailable for good
        made = {e.unique_id for e in entities}
        registry = er.async_get(hass)
        if not entry.runtime_data.electricity:
            # The entry's own devices, not async_get_device (deprecated in newer Home Assistant: identifiers are no
            # longer unique across config entries)
            device_registry = dr.async_get(hass)
            for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id):
                if (DOMAIN, ACTIVE_UNIQUE_ID) in device.identifiers:
                    device_registry.async_update_device(device.id, remove_config_entry_id=entry.entry_id)
        for item in er.async_entries_for_config_entry(registry, entry.entry_id):
            # the Meter Reading numbers went with stage 5 too
            if item.domain in ("sensor", "number") and item.unique_id not in made:
                registry.async_remove(item.entity_id)
        async_add_entities(entities)
        return

    if isinstance(entry.runtime_data, GasPlanRuntime):
        _remove_unmade(hass, entry, entities := gas_plan_entities(entry.runtime_data))
        async_add_entities(entities)
        return
    if isinstance(entry.runtime_data, WaterPlanRuntime):
        _remove_unmade(hass, entry, entities := water_plan_entities(entry.runtime_data))
        async_add_entities(entities)
        return
    plan_runtime: TariffRuntime = entry.runtime_data
    entities: list[SensorEntity] = [PlanPriceSensor(plan_runtime, s) for s in (STREAM_IMPORT, STREAM_EXPORT)]
    entities += [PlanPriceSensor(plan_runtime, load_id, slot=slot) for slot, load_id in plan_runtime.loads.items()]
    entities.append(PlanSupplySensor(plan_runtime))
    entities += [PlanSupplySensor(plan_runtime, slot) for slot in plan_runtime.loads]
    for stream in (STREAM_IMPORT, STREAM_EXPORT):
        entities += [CapUsedSensor(plan_runtime, stream, p) for p in plan_runtime.capped_periods(stream)]
    _remove_unmade(hass, entry, entities)
    async_add_entities(entities)


def _remove_unmade(hass: HomeAssistant, entry: TariffConfigEntry, entities: list[SensorEntity]) -> None:
    """Drop the sensors an entry no longer makes (bill estimates and demand peaks went with stage 5; a capped period
    gone): left in the registry they'd show as unavailable for good."""
    made = {e.unique_id for e in entities}
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.domain == "sensor" and item.unique_id not in made:
            registry.async_remove(item.entity_id)


def active_entities(runtime: ActiveRuntime) -> list[SensorEntity]:
    """Active tariff's sensors: the grid prices, each control load's price and the supply charge rates of the plan
    in use (costs, totals and the plan comparison are Utility Bill Assistant's: Option 1 stage 5)."""
    entities: list[SensorEntity] = [GridPriceSensor(runtime, STREAM_IMPORT), GridPriceSensor(runtime, STREAM_EXPORT),
                                    SupplyRateSensor(runtime)]
    entities += [GridPriceSensor(runtime, f"controlled_load_{slot}", slot=slot) for slot in runtime.loads_at_start]
    entities += [SupplyRateSensor(runtime, slot) for slot in runtime.loads_at_start]
    return entities


def price_attributes(runtime: TariffRuntime, stream: str) -> tuple[float, dict[str, Any]]:
    """The price now and the attributes optimisers read, laid out as Amber Express publishes them."""
    result = runtime.rate(stream)
    start, end = runtime.period_window(stream)
    plan = result.plan
    return round(result.rate, 6), {
        "start_time": start.isoformat() if start else None,
        "end_time": end.isoformat() if end else None,
        "period": result.period.id,
        "period_name": result.period.name,
        "charged_as": result.rate_period.id,
        "tier": result.tier_index,
        "retailer": plan.retailer,
        "plan": plan.plan,
        "plan_id": plan.plan_id,
        # Each price holds until the next point; without this HAEO interpolates `forecast` linearly
        "interpolation_mode": "previous",
        "forecast": runtime.forecast(stream),  # {time, value}: Nimbus, HAEO's own format
        "forecasts": runtime.intervals(stream),  # Amber's layout, 30-min slots: HAEO, EMHASS templates
    }


# ----- plan entries -----------------------------------------------------------


class PlanEntity(SensorEntity):
    """A plan entry's entity: one device per plan, updated by the plan's runtime."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, runtime: TariffRuntime, key: str, object_id: str) -> None:
        self.runtime = runtime
        entry = runtime.entry
        plan = runtime.plan
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        # The entity ID comes from the entry (fixed when it was created), never the plan's content
        self.entity_id = f"sensor.{entry.data[CONF_SLUG]}_{object_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer=plan.retailer,
            model=plan.plan,
            model_id=plan.plan_id,
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, self.runtime.signal, self._async_refresh))
        self._update()

    @callback
    def _async_refresh(self) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        """Recompute the state from the runtime."""


class PlanPriceSensor(PlanEntity):
    """This plan's price now, per kWh, with forecasts. Export is positive: what you're paid."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _unrecorded_attributes = FORECAST_ATTRIBUTES

    def __init__(self, runtime: TariffRuntime, stream: str, slot: int | None = None) -> None:
        # A controlled load is keyed by its slot, never the plan's own load id (entity IDs come from the entry)
        key = f"controlled_load_{slot}" if slot else stream
        super().__init__(runtime, f"{key}_price", f"{key}_price")
        self.stream = stream
        self._attr_native_unit_of_measurement = f"{runtime.currency}/{UnitOfEnergy.KILO_WATT_HOUR}"
        if slot:
            self._attr_translation_key = "controlled_load_price"
            self._attr_translation_placeholders = {"slot": str(slot)}
            self._attr_icon = "mdi:water-boiler"
        else:
            self._attr_translation_key = f"{stream}_price"
            self._attr_icon = ("mdi:transmission-tower-import" if stream == STREAM_IMPORT
                               else "mdi:transmission-tower-export")

    def _update(self) -> None:
        self._attr_native_value, self._attr_extra_state_attributes = price_attributes(self.runtime, self.stream)


class PlanSupplySensor(PlanEntity):
    """This plan's daily supply charge, or a control load's own (0 when the plan charges none for it)."""

    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:transmission-tower"

    def __init__(self, runtime: TariffRuntime, slot: int | None = None) -> None:
        key = f"controlled_load_{slot}_supply_charge" if slot else "supply_charge"
        super().__init__(runtime, key, key)
        self.slot = slot
        self._attr_native_unit_of_measurement = f"{runtime.currency}/d"
        if slot:
            self._attr_translation_key = "controlled_load_supply_charge"
            self._attr_translation_placeholders = {"slot": str(slot)}
        else:
            self._attr_translation_key = "supply_charge"

    def _update(self) -> None:
        today = self.runtime.resolver.local(dt_util.utcnow()).date()
        if self.slot:
            self._attr_native_value = round(self.runtime.load_supply(self.slot, today), 6)
        else:
            self._attr_native_value = round(self.runtime.resolver.plan_for(today).supply_charge, 6)


class CapUsedSensor(PlanEntity):
    """kWh counted toward a capped rate ("first 50 kWh free") since its last reset."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3
    _attr_icon = "mdi:gauge"

    def __init__(self, runtime: TariffRuntime, stream: str, period: Period) -> None:
        super().__init__(runtime, f"{stream}_{period.id}_used", f"{stream}_{period.id}_used")
        self.stream = stream
        self.period = period
        self._attr_translation_key = f"{stream}_used"
        self._attr_translation_placeholders = {"period": period.name}

    @property
    def available(self) -> bool:
        return self.stream in self.runtime.ledgers

    def _cap(self) -> tuple[float | None, Period]:
        current = next(
            (p for p in self.runtime.plan.stream(self.stream).periods if p.id == self.period.id), self.period
        )
        return next((t.up_to_kwh for t in current.tiers if t.up_to_kwh is not None), None), current

    def _update(self) -> None:
        used = self.runtime.used(self.stream, self.period.id)
        cap, period = self._cap()
        self._attr_native_value = round(used, 3) if used is not None else None
        ledger = self.runtime.ledgers.get(self.stream)
        self._attr_last_reset = None
        if ledger is not None and period.tier_reset in ledger.buckets:
            self._attr_last_reset = ledger.bucket_start_time(period.tier_reset)
        result = self.runtime.rate(self.stream)
        self._attr_extra_state_attributes = {
            "cap_kwh": cap,
            "remaining_kwh": round(max(cap - used, 0.0), 3) if cap is not None and used is not None else None,
            "resets": period.tier_reset,
            "over_cap_rate_from": next((t.use_period for t in period.tiers if t.use_period), None),
            "rate_now": round(result.rate, 6) if result.period.id == self.period.id else None,
            "source": self.runtime.sources.get(self.stream),
        }


class ActiveEntity(SensorEntity):
    """An Active tariff entity: follows whichever plan is in use.

    Named on its own ("Grid - Import Price"), not after the device: these are the names people pick in the Energy
    dashboard and optimisers."""

    _attr_has_entity_name = False
    _attr_should_poll = False

    def __init__(self, runtime: ActiveRuntime, key: str) -> None:
        self.runtime = runtime
        self._attr_unique_id = f"{ACTIVE_UNIQUE_ID}_{key}"
        self.entity_id = f"sensor.{ACTIVE_SLUG}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, ACTIVE_UNIQUE_ID)},
            name=ELECTRICITY_DEVICE,
            manufacturer="Utility Tariff Assistant",
            entry_type=DeviceEntryType.SERVICE,
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, signal_active(), self._async_refresh))
        self._update()

    @callback
    def _async_refresh(self) -> None:
        self._update()
        self.async_write_ha_state()

    def _update(self) -> None:
        """Recompute the state."""

    def _plan_attributes(self) -> dict[str, Any]:
        entry = self.runtime.active_entry
        return {"active_plan": entry.title if entry else None}


class SupplyRateSensor(ActiveEntity):
    """The plan in use's daily supply charge (or a control load's own fee): which of the plans' daily charges is the
    one being paid. The totals (`supply_charge_*`) add it up a day at a time."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4

    def __init__(self, runtime: ActiveRuntime, slot: int | None = None) -> None:
        super().__init__(runtime, f"controlled_load_{slot}_supply_charge_rate" if slot else "supply_charge_rate")
        self.slot = slot
        self._attr_name = f"Control Load {slot} Supply Charge Rate" if slot else "Supply Charge Rate"
        self._attr_icon = "mdi:water-boiler" if slot else "mdi:transmission-tower"

    @property
    def available(self) -> bool:
        return self.runtime.plan_runtime is not None

    def _update(self) -> None:
        plan_runtime = self.runtime.plan_runtime
        attributes = self._plan_attributes()
        if plan_runtime is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = attributes
            return
        self._attr_native_unit_of_measurement = f"{plan_runtime.currency}/d"
        today = plan_runtime.resolver.local(dt_util.utcnow()).date()
        if self.slot:
            value = plan_runtime.load_supply(self.slot, today)
            attributes["counted"] = self.runtime.load_sensor(self.slot) is not None
        else:
            value = plan_runtime.resolver.plan_for(today).supply_charge
        self._attr_native_value = round(value, 6)
        self._attr_extra_state_attributes = attributes


class GridPriceSensor(ActiveEntity):
    """The active plan's price now, with its forecasts: one fixed name for the Energy dashboard and optimisers."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _unrecorded_attributes = FORECAST_ATTRIBUTES

    def __init__(self, runtime: ActiveRuntime, key: str, slot: int | None = None) -> None:
        """`key`: import, export, or controlled_load_<slot> (the plan in use's load in that slot)."""
        super().__init__(runtime, f"{key}_price")
        self.key = key
        self.slot = slot
        if slot:
            self._attr_name = f"Control Load {slot} Price"
            self._attr_icon = "mdi:water-boiler"
        else:
            self._attr_name = f"Grid - {STREAM_LABEL[key]} Price"
            self._attr_icon = "mdi:transmission-tower-import" if key == STREAM_IMPORT else "mdi:transmission-tower-export"

    def _stream(self) -> str | None:
        """The active plan's stream for this sensor (None: the plan has no load in this slot)."""
        plan_runtime = self.runtime.plan_runtime
        if plan_runtime is None:
            return None
        return plan_runtime.loads.get(self.slot) if self.slot else self.key

    @property
    def available(self) -> bool:
        return self._stream() is not None

    def _update(self) -> None:
        plan_runtime = self.runtime.plan_runtime
        stream = self._stream()
        if plan_runtime is None or stream is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = self._plan_attributes()
            return
        self._attr_native_unit_of_measurement = f"{plan_runtime.currency}/{UnitOfEnergy.KILO_WATT_HOUR}"
        value, attributes = price_attributes(plan_runtime, stream)
        self._attr_native_value = value
        self._attr_extra_state_attributes = {
            **self._plan_attributes(),
            "source_entity": self.runtime.source_entity(self.key),
            **attributes,
        }


