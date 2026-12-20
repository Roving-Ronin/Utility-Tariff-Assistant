"""Gas: the Gas Tariff device on Active Tariff, and gas plan entries.

The gas meter is counted a day at a time, in its own unit (m³ for a household meter), converted to MJ with the
heating value (the Victorian zone's, else the settings') for the block this bill has reached: the price of the next
MJ (engine.gas: blocks per day are the limit x the bill's days, as basic meters are billed). Bills, readings by hand,
usage and costs are Utility Bill Assistant's (Option 1 stage 5).

Settings live in Active Tariff's options, `gas_*` (gas has its own bill periods: two- or three-monthly reads); the
counts in its own store.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_point_in_utc_time, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_GAS_ACTIVE_ENTRY,
    CONF_GAS_CORRECTION,
    CONF_GAS_HEATING_VALUE,
    CONF_GAS_HEATING_ZONE,
    CONF_GAS_SENSOR,
    CONF_KIND,
    DOMAIN,
    GAS_BILLING_KEYS,
    KIND_PLAN,
    signal_gas,
)
from .engine import gas
from .engine.billing import BillingCycle
from .engine.meter import HISTORY_DAYS
from .engine.resolver import Resolver

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
ZONE_STALE_DAYS = 10  # a zone value older than this isn't used (the table is updated weekly; a day in arrears)
ZONE_KEEP_DAYS = 120


def _after(read: str | None) -> str | None:
    return (date.fromisoformat(read) + timedelta(days=1)).isoformat() if read else None


def is_gas_plan(plan: dict[str, Any] | None) -> bool:
    return bool(plan) and plan.get("fuel") == "gas"


def gas_plan_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Every gas plan entry, by title."""
    entries = [e for e in hass.config_entries.async_entries(DOMAIN)
               if e.data.get(CONF_KIND, KIND_PLAN) == KIND_PLAN and is_gas_plan(e.options.get("plan"))]
    return sorted(entries, key=lambda e: e.title.lower())


def gas_cycle(options: dict[str, Any]) -> BillingCycle:
    """Gas's own bill periods, from the `gas_billing_*` options (as electricity's from `billing_*`)."""
    plain = {key.removeprefix("gas_"): options.get(key) for key in GAS_BILLING_KEYS}
    try:
        return BillingCycle.from_options(plain)
    except ValueError:
        return BillingCycle(day=int(plain.get("billing_day") or 1))


def blocks_on(resolver: Resolver):  # noqa: ANN201  (a function of a day, as engine.gas.bill_parts takes)
    """The blocks a gas plan charges on a day: its usage period then (seasons tell them apart)."""
    def on(day: date) -> gas.DayBlocks:
        noon = datetime(day.year, day.month, day.day, 12, tzinfo=resolver.tz)
        result = resolver.rate_at("import", noon)
        period = result.period
        if period.tiers:
            return period.id, gas.blocks_from_tiers(period.tiers), period.tier_reset or "day"
        return period.id, [gas.Block(None, result.rate)], "bill"
    return on


class GasPlanRuntime:
    """A gas plan entry: its resolver, and its prices from the Gas Tariff's count (the block this bill has reached)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, resolver: Resolver) -> None:
        self.hass, self.entry, self.resolver = hass, entry, resolver

    @property
    def currency(self) -> str:
        return self.resolver.plan_for(dt_util.now().date()).currency or "AUD"

    def supply_rate(self, day: date) -> float:
        return float(self.resolver.plan_for(day).supply_charge or 0.0)

    def hub(self) -> GasRuntime | None:
        from . import active_entry  # noqa: PLC0415  (the package imports this module)
        hub = active_entry(self.hass)
        active = getattr(hub, "runtime_data", None) if hub and hub.state is ConfigEntryState.LOADED else None
        return getattr(active, "gas", None)

    def price_now(self) -> tuple[float, dict[str, Any]]:
        """The price of the next MJ: the block this bill has reached (limits x the bill's days so far)."""
        hub = self.hub()
        today = dt_util.now().date()
        if hub is None:
            result = self.resolver.rate_at("import", dt_util.now())
            return result.rate, {}
        first = hub.billing().start_for(today)
        parts = gas.bill_parts(hub.mj_by_day(first, today), first, today, blocks_on(self.resolver))
        rate = gas.marginal_rate(parts[-1]) if parts else 0.0
        return rate, {"bill_start": first.isoformat(), "mj_this_bill": round(sum(p.mj for p in parts), 1)}

    def step_now(self) -> gas.Step:
        """The block this bill has reached (the engine's, as the price): this season's part of the bill; with no meter
        counted, step 1."""
        hub = self.hub()
        today = dt_util.now().date()
        if hub is None:
            _key, blocks, reset = blocks_on(self.resolver)(today)
            return gas.step_reached(gas.Part(0.0, 1, blocks, reset))
        first = hub.billing().start_for(today)
        parts = gas.bill_parts(hub.mj_by_day(first, today), first, today, blocks_on(self.resolver))
        return gas.step_reached(parts[-1])


def has_blocks(plan: dict[str, Any]) -> bool:
    """Whether a gas plan prices usage in more than one block (in any season): many are a single rate."""
    return any(len(period.get("tiers") or ()) > 1 for period in (plan.get("import") or {}).get("periods") or ())


class GasRuntime:
    """The Gas Tariff on Active Tariff: the meter counted per day, for the block this bill has reached (the gas price);
    bill periods; the plan in use. Bills, readings by hand and totals are Utility Bill Assistant's (stage 5)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass, self.entry = hass, entry
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.gas")
        self.days: dict[date, float] = {}  # the meter's own unit (m³, or MJ for an energy meter)
        self.unit: str | None = None
        self.last_reading: float | None = None
        self.zone_values: dict[str, float] = {}  # the heating value zone's MJ/m³ by ISO date (Victoria; AEMO)
        self._unsubs: list[Any] = []

    # ----- settings ----------------------------------------------------------------------------------------

    @property
    def options(self) -> dict[str, Any]:
        return self.entry.options

    @property
    def sensor(self) -> str | None:
        return self.options.get(CONF_GAS_SENSOR)

    def billing(self) -> BillingCycle:
        return gas_cycle(dict(self.options))

    def factors(self, day: date) -> tuple[float, float]:
        """(heat value, correction factor) for a day: with a Victorian heating value zone, AEMO's value for the day
        (or the latest within ZONE_STALE_DAYS: AEMO publishes a day in arrears); else the options'; else typical."""
        correction = float(self.options.get(CONF_GAS_CORRECTION) or gas.TYPICAL_CORRECTION)
        if (zone := self.zone_value(day)) is not None:
            return zone, correction
        return float(self.options.get(CONF_GAS_HEATING_VALUE) or gas.TYPICAL_HEATING_VALUE), correction

    def factors_source(self, day: date) -> tuple[str, str]:
        """Where each of factors(day) comes from: (heating value's, correction's), each zone / setting / typical."""
        correction = "setting" if self.options.get(CONF_GAS_CORRECTION) else "typical"
        if self.zone_value(day) is not None:
            return "zone", correction
        return ("setting" if self.options.get(CONF_GAS_HEATING_VALUE) else "typical"), correction

    def zone_value(self, day: date) -> float | None:
        """The heating value zone's figure for a day, else its latest in the ZONE_STALE_DAYS before it."""
        if not self.zone_values:
            return None
        oldest = (day - timedelta(days=ZONE_STALE_DAYS)).isoformat()
        known = [d for d in self.zone_values if oldest <= d <= day.isoformat()]
        return self.zone_values[max(known)] if known else None

    async def async_load_zone(self) -> None:
        """The chosen zone's daily values from the library (kept in the store, so a start offline still has them)."""
        zone = self.options.get(CONF_GAS_HEATING_ZONE)
        if not zone:
            self.zone_values = {}
            return
        from .plan_source import async_fetch_heating_zones  # noqa: PLC0415  (plan_source imports the engine only)
        values = ((await async_fetch_heating_zones(self.hass)).get(str(zone)) or {}).get("values")
        if isinstance(values, dict) and values:
            self.zone_values = {**self.zone_values, **{str(d): float(v) for d, v in values.items()}}
        oldest = (dt_util.now().date() - timedelta(days=ZONE_KEEP_DAYS)).isoformat()
        self.zone_values = {d: v for d, v in sorted(self.zone_values.items()) if d >= oldest}

    def to_mj(self, amount: float, day: date) -> float:
        if not self.unit:
            return 0.0
        return gas.to_mj(amount, self.unit, *self.factors(day))

    def mj_by_day(self, first: date, last: date) -> dict[date, float]:
        return {d: self.to_mj(v, d) for d, v in self.days.items() if first <= d <= last}

    @property
    def active_entry(self) -> ConfigEntry | None:
        entry_id = self.options.get(CONF_GAS_ACTIVE_ENTRY)
        return self.hass.config_entries.async_get_entry(entry_id) if entry_id else None

    @property
    def plan_runtime(self) -> GasPlanRuntime | None:
        entry = self.active_entry
        runtime = getattr(entry, "runtime_data", None) if entry and entry.state is ConfigEntryState.LOADED else None
        return runtime if isinstance(runtime, GasPlanRuntime) else None

    # ----- counting ----------------------------------------------------------------------------------------

    def _reading(self, state: State | None) -> tuple[float, str] | None:
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return None
        unit = state.attributes.get("unit_of_measurement")
        if unit not in gas.VOLUME_TO_M3 and unit not in gas.ENERGY_TO_MJ:
            return None
        try:
            return float(state.state), unit
        except ValueError:
            return None

    def _count(self, value: float, unit: str, moment: datetime) -> None:
        if self.unit and unit != self.unit:  # the meter changed unit: start again from this reading
            self.last_reading = None
        self.unit = unit
        if self.last_reading is not None and value >= self.last_reading:
            day = dt_util.as_local(moment).date()
            self.days[day] = self.days.get(day, 0.0) + value - self.last_reading
        self.last_reading = value  # a meter reset (lower value): counting carries on from it
        oldest = dt_util.now().date() - timedelta(days=HISTORY_DAYS)
        self.days = {d: v for d, v in self.days.items() if d >= oldest}

    @callback
    def _async_meter_changed(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if (reading := self._reading(new)) is None:
            return
        self._count(*reading, new.last_updated)
        self._save()
        self.async_changed()

    @callback
    def async_changed(self) -> None:
        async_dispatcher_send(self.hass, signal_gas())

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 30)

    def _data(self) -> dict[str, Any]:
        return {"days": {d.isoformat(): v for d, v in self.days.items()}, "unit": self.unit,
                "last_reading": self.last_reading, "sensor": self.sensor,
                "zone": self.options.get(CONF_GAS_HEATING_ZONE), "zone_values": self.zone_values}

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        if stored.get("sensor") == self.sensor:  # another meter: start afresh
            self.days = {date.fromisoformat(d): float(v) for d, v in (stored.get("days") or {}).items()}
            self.unit, self.last_reading = stored.get("unit"), stored.get("last_reading")
        if stored.get("zone") and stored.get("zone") == self.options.get(CONF_GAS_HEATING_ZONE):
            self.zone_values = {str(d): float(v) for d, v in (stored.get("zone_values") or {}).items()}
        await self.async_load_zone()
        if self.sensor:
            self._unsubs.append(async_track_state_change_event(self.hass, [self.sensor], self._async_meter_changed))
            if (reading := self._reading(self.hass.states.get(self.sensor))) is not None and self.last_reading is None:
                self.unit, self.last_reading = reading[1], reading[0]  # a baseline: counting starts from here
        self._schedule_midnight()

    def _schedule_midnight(self) -> None:
        tomorrow = dt_util.start_of_local_day() + timedelta(days=1)
        self._unsubs.append(async_track_point_in_utc_time(self.hass, self._async_midnight, dt_util.as_utc(tomorrow)))

    async def _async_midnight(self, _now: datetime) -> None:
        # A new day (a bill period may have started: the block resets); AEMO's values for yesterday are out by
        # morning, read once a day
        await self.async_load_zone()
        self._save()
        self.async_changed()
        self._schedule_midnight()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data())
