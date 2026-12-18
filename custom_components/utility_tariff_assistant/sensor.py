"""Price sensors (with forecasts), capped-rate usage, and Active tariff's grid sensors and totals."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy, UnitOfPower
from homeassistant.util import dt as dt_util
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import TariffConfigEntry
from .active import PERIODS, SUPPLY_CHARGES, ActiveRuntime, load_cost_key, load_supply_key, plan_entries
from .const import (
    ACTIVE_SLUG,
    ELECTRICITY_DEVICE,
    ACTIVE_UNIQUE_ID,
    CONF_EXPORT_SENSOR,
    CONF_IMPORT_SENSOR,
    CONF_KIND,
    CONF_SLUG,
    DOMAIN,
    KIND_ACTIVE,
    STREAM_EXPORT,
    STREAM_IMPORT,
    signal_active,
)
from .engine import DemandCharge, Period
from .gas_runtime import GasPlanRuntime
from .gas_sensor import gas_plan_entities, gas_tariff_entities
from .water_runtime import WaterPlanRuntime
from .water_sensor import water_plan_entities, water_tariff_entities
from .runtime import TariffRuntime

PARALLEL_UPDATES = 0

STREAM_LABEL = {STREAM_IMPORT: "Import", STREAM_EXPORT: "Export"}
FORECAST_ATTRIBUTES = frozenset({"forecast", "forecasts"})
# Totals change with every grid reading (some meters report every few seconds): write the state at most this often,
# so the history database stays small. Every reading is still counted.
TOTAL_WRITE_INTERVAL = 30.0  # seconds
COMPARE_INTERVAL = timedelta(minutes=5)  # the plan comparison looks at every plan's estimate this often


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
            if item.domain == "sensor" and item.unique_id not in made:
                registry.async_remove(item.entity_id)
        async_add_entities(entities)
        return

    if isinstance(entry.runtime_data, GasPlanRuntime):
        async_add_entities(gas_plan_entities(entry.runtime_data))
        return
    if isinstance(entry.runtime_data, WaterPlanRuntime):
        async_add_entities(water_plan_entities(entry.runtime_data))
        return
    plan_runtime: TariffRuntime = entry.runtime_data
    entities: list[SensorEntity] = [PlanPriceSensor(plan_runtime, s) for s in (STREAM_IMPORT, STREAM_EXPORT)]
    entities += [PlanPriceSensor(plan_runtime, load_id, slot=slot) for slot, load_id in plan_runtime.loads.items()]
    entities.append(PlanSupplySensor(plan_runtime))
    entities += [BillEstimateSensor(plan_runtime, which) for which in ("total", "last_bill")]
    entities += [PlanSupplySensor(plan_runtime, slot) for slot in plan_runtime.loads]
    for stream in (STREAM_IMPORT, STREAM_EXPORT):
        entities += [CapUsedSensor(plan_runtime, stream, p) for p in plan_runtime.capped_periods(stream)]
    entities += [DemandPeakSensor(plan_runtime, c) for c in plan_runtime.demand_charges()]
    async_add_entities(entities)


TOTAL_ICONS = {"import_cost": "mdi:cash-minus", "export_compensation": "mdi:cash-plus",
               "supply_charge": "mdi:transmission-tower", "demand_charge": "mdi:flash-alert",
               SUPPLY_CHARGES: "mdi:transmission-tower"}
PERIOD_LABEL = {"today": "Today", "total": "Total", "lifetime": "Lifetime"}


def active_totals(runtime: ActiveRuntime) -> list[tuple[str, str]]:
    """Active tariff's totals, `(key, label)`: demand only when one of the plans has a demand charge, control
    loads only for slots with an energy sensor (and then the supply charges added up too)."""
    keys = [("import_cost", "Import Cost"), ("export_compensation", "Export Compensation"),
            ("supply_charge", "Supply Charge")]
    if runtime.demand_at_start:
        keys.append(("demand_charge", "Demand Charge"))
    for slot in runtime.loads_at_start:
        keys += [(load_cost_key(slot), f"Control Load {slot} Cost"),
                 (load_supply_key(slot), f"Control Load {slot} Supply Charge")]
    if runtime.loads_at_start:
        keys.append((SUPPLY_CHARGES, "Supply Charges"))
    return keys


def active_entities(runtime: ActiveRuntime) -> list[SensorEntity]:
    """Active tariff's sensors: the grid prices, each control load's price, every total for today, this bill
    and all time, and the plan comparison."""
    entities: list[SensorEntity] = [GridPriceSensor(runtime, STREAM_IMPORT), GridPriceSensor(runtime, STREAM_EXPORT),
                                    SupplyRateSensor(runtime), CheapestPlanSensor(runtime)]
    entities += [GridPriceSensor(runtime, f"controlled_load_{slot}", slot=slot) for slot in runtime.loads_at_start]
    entities += [SupplyRateSensor(runtime, slot) for slot in runtime.loads_at_start]
    for key, label in active_totals(runtime):
        icon = TOTAL_ICONS.get(key, "mdi:water-boiler" if key.endswith("_cost") else "mdi:transmission-tower")
        entities += [TotalSensor(runtime, key, f"{label} - {PERIOD_LABEL[period]}", icon, period)
                     for period in PERIODS]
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


class BillEstimateSensor(PlanEntity):
    """What this plan comes to on your own readings: this bill so far, or the last bill (a plan comparison: every
    plan counts the same readings, in use or not)."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:receipt-text-outline"

    def __init__(self, runtime: TariffRuntime, which: str) -> None:
        super().__init__(runtime, f"bill_estimate_{which}", f"bill_estimate_{which}")
        self.which = which
        self._attr_translation_key = f"bill_estimate_{which}"
        self._attr_native_unit_of_measurement = runtime.currency
        if which == "total":  # this bill so far: starts again with each bill
            self._attr_state_class = SensorStateClass.TOTAL

    @property
    def available(self) -> bool:
        return self.runtime.bill_estimate(self.which) is not None

    def _update(self) -> None:
        estimate = self.runtime.bill_estimate(self.which)
        self._attr_native_value = estimate["total"] if estimate else None
        self._attr_extra_state_attributes = {k: v for k, v in (estimate or {}).items() if k != "total"}
        if estimate and self.which == "total":
            self._attr_last_reset = self.runtime.resolver.at(date.fromisoformat(estimate["start"]), 0)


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


DEMAND_OVER = {"month": "month", "bill": "bill", "rolling_12_months": "rolling 12 months"}


class DemandPeakSensor(PlanEntity):
    """A demand charge's measured demand (kW): the peak 30-minute reading in its windows this month (or bill, or
    12 months), and what the charge comes to so far."""

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.KILO_WATT
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:flash-alert"

    def __init__(self, runtime: TariffRuntime, charge: DemandCharge) -> None:
        super().__init__(runtime, f"demand_{charge.id}_peak", f"demand_{charge.id}_peak")
        self.charge = charge
        self._attr_translation_key = "demand_peak"
        self._attr_translation_placeholders = {"charge": charge.name}

    @property
    def available(self) -> bool:
        return self.charge.id in self.runtime.demand

    def _update(self) -> None:
        meter = self.runtime.demand.get(self.charge.id)
        if meter is None:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {"source": None}
            return
        now = dt_util.utcnow()
        today = self.runtime.resolver.local(now).date()
        current = meter.applies_on(today) or self.charge
        peak = meter.peak(today)
        start, end = meter.period_bounds(today)
        charge_so_far, days = meter.period_charge(today, today)
        self._attr_native_value = round(meter.demand_kw(today), 3)
        self._attr_extra_state_attributes = {
            "peak_at": self.runtime.resolver.local(peak.at).isoformat() if peak else None,
            "measured_over": DEMAND_OVER.get(meter.over, meter.over),
            "minimum_kw": current.measure.minimum_kw,
            "billable_kw": round(max(meter.demand_kw(today), current.measure.minimum_kw or 0.0), 3),
            "rate": current.rate,
            "unit": current.unit,
            "applies_today": meter.applies_on(today) is not None,
            "period_start": start.isoformat(),
            "period_end": (end - timedelta(days=1)).isoformat(),
            "days_counted": days,
            "charge_so_far": round(charge_so_far, 4),
            "source": self.runtime.sources.get(STREAM_IMPORT),
        }


# ----- Active tariff ----------------------------------------------------------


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


class TotalSensor(ActiveEntity):
    """A running $ total kept across plan switches (import cost, export compensation, supply and demand charges).

    Settable with the `calibrate` action (to match a bill); `last_reset` then moves to that moment, so the
    statistics start a new cycle instead of counting the jump."""

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _unrecorded_attributes = frozenset({"energy_kwh", "average_rate"})

    def __init__(self, runtime: ActiveRuntime, key: str, name: str, icon: str, period: str = "lifetime") -> None:
        super().__init__(runtime, f"{key}_{period}")
        self.key = key
        self.period = period
        self._attr_name = name
        self._attr_icon = icon
        self._last_write: datetime | None = None
        self._pending: Callable[[], None] | None = None

    @callback
    def _async_refresh(self) -> None:
        """Write at most every TOTAL_WRITE_INTERVAL seconds; a change in between is written when it's up."""
        now = dt_util.utcnow()
        wait = TOTAL_WRITE_INTERVAL - (now - self._last_write).total_seconds() if self._last_write else 0.0
        if wait <= 0:
            self._write(now)
        elif self._pending is None:
            self._pending = async_call_later(self.hass, wait, self._async_write_later)

    @callback
    def _async_write_later(self, _now: datetime) -> None:
        self._pending = None
        self._write(dt_util.utcnow())

    @callback
    def _write(self, now: datetime) -> None:
        self._last_write = now
        self._update()
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._pending:
            self._pending()
            self._pending = None

    @callback
    def async_calibrate(self, value: float) -> None:
        """Set this total (the `calibrate` action)."""
        if self.key == SUPPLY_CHARGES:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="calibrate_sum")
        self.runtime.async_calibrate(self.key, value, self.period)
        if self._pending:  # the new value goes out now, not after the wait
            self._pending()
            self._pending = None
        self._write(dt_util.utcnow())

    def _slot(self) -> int | None:
        """The controlled-load slot this total is for (None: a grid total)."""
        if self.key.startswith("controlled_load_"):
            return int(self.key.split("_")[2])
        return None

    def _stream(self) -> str | None:
        """The active plan's stream behind a cost total."""
        plan_runtime = self.runtime.plan_runtime
        if plan_runtime is None:
            return None
        if (slot := self._slot()) is not None:
            return plan_runtime.loads.get(slot)
        return STREAM_IMPORT if self.key == "import_cost" else STREAM_EXPORT

    def _daily_rate(self) -> float | None:
        """A supply charge total's rate today (the supply charges added up: all of them)."""
        plan_runtime = self.runtime.plan_runtime
        if plan_runtime is None:
            return None
        today = plan_runtime.resolver.local(dt_util.utcnow()).date()
        slots = self.runtime.load_slots_set() if self.key == SUPPLY_CHARGES else []
        if (slot := self._slot()) is not None and self.key != SUPPLY_CHARGES:
            return plan_runtime.load_supply(slot, today)
        return round(plan_runtime.resolver.plan_for(today).supply_charge
                     + sum(plan_runtime.load_supply(s, today) for s in slots), 6)

    def _source(self) -> str | None:
        if (slot := self._slot()) is not None:
            return self.runtime.load_sensor(slot)
        return self.runtime.entry.options.get(CONF_IMPORT_SENSOR if self.key == "import_cost" else CONF_EXPORT_SENSOR)

    @property
    def available(self) -> bool:
        # Supply charges are counted by the day, whatever the meters say (a controlled load's only with a sensor,
        # and these entities only exist then)
        if self.key in ("supply_charge", SUPPLY_CHARGES) or self.key.endswith("_supply_charge"):
            return True
        # Cost and compensation need the energy sensors: without them there's nothing counted
        plan_runtime = self.runtime.plan_runtime
        if self.key == "demand_charge":
            return plan_runtime is not None and STREAM_IMPORT in plan_runtime.ledgers
        stream = self._stream()
        return plan_runtime is not None and stream is not None and stream in plan_runtime.ledgers

    def _update(self) -> None:
        plan_runtime = self.runtime.plan_runtime
        # Keep the currency while no plan is in use, so the total's statistics don't break
        self._attr_native_unit_of_measurement = plan_runtime.currency if plan_runtime else "AUD"
        self._attr_native_value = round(self.runtime.value(self.key, self.period), 6)
        attributes = self._plan_attributes()
        start = self.runtime.period_start(self.period)
        if start is None:
            reset = self.runtime.last_reset.get(self.key)
            self._attr_last_reset = dt_util.parse_datetime(reset) if reset else None
        else:  # today's and the bill's figures start again each day / bill period
            self._attr_last_reset = dt_util.start_of_local_day(start)
            attributes["period_start"] = start.isoformat()
        if self.key == "supply_charge" and self.period == "lifetime":
            attributes["days_counted"] = self.runtime.days_counted
        elif self.key == SUPPLY_CHARGES or self.key.endswith("_supply_charge"):
            attributes["daily_rate"] = self._daily_rate()
        if self.key in self.runtime.energy and self.period == "lifetime":
            kwh = self.runtime.energy[self.key]
            counted = self.runtime.totals[self.key] - self.runtime.base[self.key]
            attributes["energy_kwh"] = round(kwh, 3)
            attributes["average_rate"] = round(counted / kwh, 6) if kwh > 0 else None
            attributes["source"] = self._source()
        self._attr_extra_state_attributes = attributes


class CheapestPlanSensor(ActiveEntity):
    """The cheapest of your plans on your own readings this bill so far, with every plan ranked (the plan
    comparison: each plan's Bill Estimate sensors)."""

    _attr_icon = "mdi:podium-gold"

    def __init__(self, runtime: ActiveRuntime) -> None:
        super().__init__(runtime, "cheapest_plan")
        self._attr_name = "Cheapest Plan"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # Every plan's estimate moves with each reading: look again every few minutes
        self.async_on_remove(async_track_time_interval(self.hass, self._async_tick, COMPARE_INTERVAL,
                                                         cancel_on_shutdown=True))

    @callback
    def _async_tick(self, _now: datetime) -> None:
        self._async_refresh()

    def _rows(self) -> list[dict[str, Any]]:
        in_use = self.runtime.active_entry_id
        rows = []
        for entry in plan_entries(self.hass):
            runtime = getattr(entry, "runtime_data", None)
            if not isinstance(runtime, TariffRuntime):
                continue
            this_bill, last_bill = runtime.bill_estimate("total"), runtime.bill_estimate("last_bill")
            if this_bill is None:
                continue
            rows.append({
                "plan": entry.title,
                "entity_id": f"sensor.{entry.data[CONF_SLUG]}_bill_estimate_total",
                "in_use": entry.entry_id == in_use,
                "this_bill": this_bill["total"],
                "start": this_bill["start"],
                "complete": this_bill["complete"],
                "last_bill": last_bill["total"] if last_bill else None,
                "last_bill_complete": last_bill["complete"] if last_bill else None,
            })
        rows.sort(key=lambda r: r["this_bill"])
        current = next((r for r in rows if r["in_use"]), None)
        for row in rows:
            row["vs_in_use"] = round(row["this_bill"] - current["this_bill"], 2) if current else None
            row["vs_in_use_last_bill"] = (round(row["last_bill"] - current["last_bill"], 2)
                                          if current and row["last_bill"] is not None
                                          and current["last_bill"] is not None else None)
        return rows

    @property
    def available(self) -> bool:
        return bool(self._rows())

    def _actual(self) -> dict[str, Any] | None:
        """What Active tariff counted, whichever plan was in use each day (a switch mid-bill shows here)."""
        this_bill, last_bill = self.runtime.bill_actual("total"), self.runtime.bill_actual("last_bill")
        if this_bill is None:
            return None
        return {
            "plan": "Active Tariff (actual)",
            "this_bill": this_bill["total"],
            "start": this_bill["start"],
            "complete": this_bill["complete"],
            "plans_used": this_bill["plans_used"],
            "last_bill": last_bill["total"] if last_bill else None,
            "last_bill_complete": last_bill["complete"] if last_bill else None,
            "plans_used_last_bill": last_bill["plans_used"] if last_bill else [],
        }

    def _update(self) -> None:
        rows = self._rows()
        self._attr_native_value = rows[0]["plan"] if rows else None
        self._attr_extra_state_attributes = {
            **self._plan_attributes(),
            "saving_this_bill": -rows[0]["vs_in_use"] if rows and rows[0]["vs_in_use"] is not None else None,
            "plans": rows,
            "actual": self._actual(),
        }
