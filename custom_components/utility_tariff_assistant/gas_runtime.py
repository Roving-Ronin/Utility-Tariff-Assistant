"""Gas: the Gas Tariff device on Active Tariff, and gas plan entries.

The gas meter is counted a day at a time, in its own unit (m³ for a household meter), so a bill's heat value and
correction factor can be applied to its days later: entering a bill reprices it from the same counts. Each plan's
bill is priced over its days (engine.gas): blocks per day are the limit x the bill's days, as basic meters are billed.

Settings live in Active Tariff's options, `gas_*` (gas has its own bill periods: two- or three-monthly reads); the
counts and entered bills in its own store.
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
KEEP_BILLS = 6  # entered bills kept (each covers its own days' heat value and correction)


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
    """A gas plan entry: its resolver, and its prices and bills from the Gas Tariff's counts."""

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

    def bill(self, which: str = "total") -> dict[str, Any] | None:
        hub = self.hub()
        return hub.price_bill(self, which) if hub else None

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


class GasRuntime:
    """The Gas Tariff on Active Tariff: the meter counted per day, bill periods, entered bills, the plan in use."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass, self.entry = hass, entry
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.gas")
        self.days: dict[date, float] = {}  # the meter's own unit (m³, or MJ for an energy meter)
        self.unit: str | None = None
        self.last_reading: float | None = None
        self.lifetime: dict[str, float] = {"m3": 0.0, "mj": 0.0}  # counted since set up, for the usage sensors
        self.read_date: date | None = None  # the last meter reading entered by hand (no meter sensor)
        self.meter_offset = 0.0  # m³ added to a meter sensor's figure so the Meter Reading matches the dial
        self.calibrations: list[dict[str, Any]] = []  # the last few: date, sensor's figure, the dial, drift
        self.closed: dict[str, dict[str, float]] = {}  # finished bills by start: their cost and supply
        self.bills: list[dict[str, Any]] = []  # entered: start, end, reads, heat value, correction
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
        """(heat value, correction factor) for a day: the entered bill covering it; else, with a Victorian heating
        value zone, AEMO's value for the day (or the latest within ZONE_STALE_DAYS: AEMO publishes a day in arrears)
        with the last bill's correction factor; else the latest bill before it (maintainer 2026-12-11: the last
        bill's figures stand in until this bill's are entered, which reprices its days); else the options' (setup,
        before any bill); else typical values."""
        when = day.isoformat()
        for bill in self.bills:
            if bill["start"] <= when <= bill["end"]:
                return float(bill["heating_value"]), float(bill["correction"])
        earlier = [bill for bill in self.bills if bill["end"] < when]
        last = max(earlier, key=lambda bill: bill["end"]) if earlier else None
        correction = (float(last["correction"]) if last else
                      float(self.options.get(CONF_GAS_CORRECTION) or gas.TYPICAL_CORRECTION))
        if (zone := self.zone_value(day)) is not None:
            return zone, correction
        if last:
            return float(last["heating_value"]), correction
        return (float(self.options.get(CONF_GAS_HEATING_VALUE) or gas.TYPICAL_HEATING_VALUE),
                float(self.options.get(CONF_GAS_CORRECTION) or gas.TYPICAL_CORRECTION))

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

    # ----- bills -------------------------------------------------------------------------------------------

    def price_bill(self, plan: GasPlanRuntime, which: str = "total") -> dict[str, Any] | None:
        """A plan's bill for this bill period so far (`total`) or the last one (`last_bill`): usage, supply, days."""
        today = dt_util.now().date()
        cycle = self.billing()
        first = cycle.start_for(today)
        if which == "last_bill":
            last = first - timedelta(days=1)
            first = cycle.start_for(last)
        else:
            last = today
        if which == "last_bill" and not any(first <= d <= last for d in self.days):
            return None  # nothing counted for it (set up since): no estimate, rather than its supply charge alone
        parts = gas.bill_parts(self.mj_by_day(first, last), first, last, blocks_on(plan.resolver))
        usage = gas.price_bill(parts)
        days = gas.days_between(first, last)
        supply = sum(plan.supply_rate(d) for d in days)
        counted_from = min(self.days) if self.days else None
        return {
            "total": round(usage + supply, 2), "usage": round(usage, 2), "supply": round(supply, 2),
            "mj": round(sum(p.mj for p in parts), 1), "days": len(days),
            "from": first.isoformat(), "to": last.isoformat(),
            "complete": counted_from is not None and counted_from <= first,
        }

    def totals(self) -> dict[str, dict[str, float]]:
        """The plan in use's cost and supply: today, this bill, all time (closed bills + this one)."""
        plan = self.plan_runtime
        if plan is None:
            return {}
        today = dt_util.now().date()
        start = self.billing().start_for(today)
        bill = self._bill_to(plan, start, today)  # unrounded: the totals round only for display
        before = self._bill_to(plan, start, today - timedelta(days=1)) if today > start else {"usage": 0.0, "supply": 0.0}
        closed_cost = sum(b["cost"] for k, b in self.closed.items() if k < start.isoformat())
        closed_supply = sum(b["supply"] for k, b in self.closed.items() if k < start.isoformat())
        return {
            "import_cost": {"today": bill["usage"] - before["usage"], "total": bill["usage"],
                            "lifetime": closed_cost + bill["usage"]},
            "supply_charge": {"today": bill["supply"] - before["supply"], "total": bill["supply"],
                              "lifetime": closed_supply + bill["supply"]},
            # The gas bill: usage + supply (maintainer 2026-12-18, as water's Bill)
            "bill": {"today": bill["usage"] + bill["supply"] - before["usage"] - before["supply"],
                     "total": bill["usage"] + bill["supply"],
                     "lifetime": closed_cost + closed_supply + bill["usage"] + bill["supply"]},
        }

    def usage(self, unit: str) -> dict[str, float] | None:
        """Gas used today and this bill, in MJ (with each day's figures) or m³ (a volume meter only)."""
        if not self.unit or (unit == "m3" and not gas.is_volume(self.unit)):
            return None
        today = dt_util.now().date()
        start = self.billing().start_for(today)
        if unit == "mj":
            days = self.mj_by_day(start, today)
        else:
            factor = gas.VOLUME_TO_M3[self.unit]
            days = {d: v * factor for d, v in self.days.items() if start <= d <= today}
        return {"today": days.get(today, 0.0), "total": sum(days.values())}

    def _bill_to(self, plan: GasPlanRuntime, first: date, last: date) -> dict[str, float]:
        parts = gas.bill_parts(self.mj_by_day(first, last), first, last, blocks_on(plan.resolver))
        return {"usage": gas.price_bill(parts), "supply": sum(plan.supply_rate(d) for d in gas.days_between(first, last))}

    def close_finished_bills(self) -> None:
        """Bills that ended since the last look: keep what they cost on the plan in use (for the lifetime totals)."""
        plan = self.plan_runtime
        if plan is None or not self.days:
            return
        cycle = self.billing()
        today = dt_util.now().date()
        start = cycle.start_for(min(self.days))
        current = cycle.start_for(today)
        while start < current:
            end = (cycle.next_start(start) or current) - timedelta(days=1)
            if start.isoformat() not in self.closed:
                priced = self._bill_to(plan, start, min(end, current - timedelta(days=1)))
                self.closed[start.isoformat()] = {"cost": round(priced["usage"], 4), "supply": round(priced["supply"], 4)}
            start = end + timedelta(days=1)

    async def async_enter_bill(self, start: date, end: date, heating_value: float, correction: float,
                               start_read: float | None = None, end_read: float | None = None,
                               next_read: date | None = None) -> dict[str, Any]:
        """A bill's figures: its days take its heat value and correction factor (and, with both reads on a volume
        meter, are scaled to what the meter read); the day after its end starts the next bill period."""
        if end < start:
            raise ValueError("the bill ends before it starts")
        if heating_value <= 0 or correction <= 0:
            raise ValueError("heat value and correction factor must be above 0")
        bill = {"start": start.isoformat(), "end": end.isoformat(), "heating_value": heating_value,
                "correction": correction}
        if start_read is not None and end_read is not None and end_read < start_read:
            raise ValueError("the end read is below the start read")
        if start_read is not None and end_read is not None and not self.sensor and not self.unit:
            self.unit = "m³"  # no meter sensor: the bill's reads are the usage (maintainer 2026-12-18)
        if start_read is not None and end_read is not None and gas.is_volume(self.unit):
            billed = end_read - start_read
            bill |= {"start_read": start_read, "end_read": end_read, "billed": billed}
            before = self._range_usage(start, end)
            # With a meter the counted days are scaled to the reads; without one the bill is spread evenly
            self.days = gas.scale_to_reads(self.days, start, end, billed / gas.VOLUME_TO_M3[self.unit or "m³"])
            if not self.sensor:
                self._add_lifetime(before, self._range_usage(start, end))
                if self.read_date is None or end >= self.read_date:
                    self.last_reading, self.read_date = end_read, end
                elif self.last_reading is not None:
                    # Hand readings after the bill: the days between its end and the last reading are what the meter
                    # read since the bill's end read (the bill's reads are definitive; maintainer 2026-12-19)
                    self.bills = [*self.bills, bill]  # its days are left alone while re-spreading
                    self._spread(end + timedelta(days=1), self.read_date, self.last_reading - end_read, replace=True)
                    self.bills.remove(bill)
        self.bills = sorted([b for b in self.bills if not (b["start"] == bill["start"])] + [bill],
                            key=lambda b: b["start"])[-KEEP_BILLS:]
        self.closed.pop(start.isoformat(), None)  # repriced from the bill's own figures when next closed
        self._save()
        next_start = end + timedelta(days=1)
        options = dict(self.options)
        if next_start <= dt_util.now().date():
            plain = gas_cycle(options)
            options["gas_billing_starts"] = [d.isoformat() for d in plain.with_start(next_start).starts
                                             if d.isoformat() != _after(options.get("gas_billing_next_read"))]
        if next_read is not None:  # the bill's "Next Scheduled Meter Read Date": the next bill starts the day after
            options["gas_billing_next_read"] = next_read.isoformat()
        if options != dict(self.options):
            self.hass.config_entries.async_update_entry(self.entry, options=options)
        self.async_changed()
        result: dict[str, Any] = {"start": bill["start"], "end": bill["end"],
                                  "mj": round(sum(self.mj_by_day(start, end).values()), 2)}
        if (plan := self.plan_runtime) is not None:
            # What the bill comes to on the plan in use, as enter_water_bill's response (Utility Bill Assistant
            # checks the retailer's bill against it)
            priced = self._bill_to(plan, start, end)
            result |= {"usage_cost": round(priced["usage"], 2), "supply": round(priced["supply"], 2),
                       "bill": round(priced["usage"] + priced["supply"], 2)}
        return result

    def _range_usage(self, first: date, last: date) -> tuple[float, float]:
        """(m³, MJ) counted on these days."""
        factor = gas.VOLUME_TO_M3.get(self.unit or "", 0.0)
        days = {d: v for d, v in self.days.items() if first <= d <= last}
        return sum(days.values()) * factor, sum(self.to_mj(v, d) for d, v in days.items())

    def _add_lifetime(self, before: tuple[float, float], after: tuple[float, float]) -> None:
        """Hand-entered usage onto the running totals (only ever up: they're total_increasing sensors)."""
        self.lifetime["m3"] += max(0.0, after[0] - before[0])
        self.lifetime["mj"] += max(0.0, after[1] - before[1])

    def _reopen(self, first: date, last: date) -> None:
        """Finished bills over these days go, so they're priced again from the new counts when next closed."""
        cycle, today = self.billing(), dt_util.now().date()
        for key in list(self.closed):
            start = date.fromisoformat(key)
            end = (cycle.next_start(start) or today) - timedelta(days=1)
            if start <= last and end >= first:
                del self.closed[key]

    def _billed(self, first: date, last: date) -> list[dict[str, Any]]:
        """Entered bills with meter reads over these days: their days are the bill's, never a hand reading's."""
        return [b for b in self.bills if "end_read" in b and b["start"] <= last.isoformat() and b["end"] >= first.isoformat()]

    def _spread(self, first: date, last: date, m3: float, replace: bool = False) -> None:
        """m³ evenly over these days, added (or in place of what they held, `replace`); days a bill with reads covers
        are left alone."""
        days = [d for d in gas.days_between(first, last) if not self._billed(d, d)]
        if not days:
            return
        before = self._range_usage(first, last)
        for d in days:
            share = max(m3, 0.0) / gas.VOLUME_TO_M3[self.unit or "m³"] / len(days)
            self.days[d] = share if replace else self.days.get(d, 0.0) + share
        self._add_lifetime(before, self._range_usage(first, last))
        self._reopen(first, last)

    def record_reading(self, reading: float, day: date, correct_only: bool = False) -> dict[str, Any]:
        """A meter reading entered by hand (no meter sensor; maintainer 2026-12-18): the gas since the last reading
        is spread evenly over the days after it, up to this one. The first reading is the starting point.
        `correct_only` (a typo, a new meter; maintainer 2026-12-19) moves the reading and counts no gas. A bill's
        meter reads are definitive (maintainer 2026-12-19): a hand reading never changes its days, and counts from its
        end read when it's later than the last reading."""
        if self.sensor:
            raise ValueError("a gas meter sensor is set: readings come from it")
        if reading < 0:
            raise ValueError("a reading can't be below 0")
        if day > dt_util.now().date():
            raise ValueError("the reading's date is in the future")
        first_reading = self.last_reading is None or self.read_date is None
        self.unit = self.unit or "m³"
        if correct_only:
            self.last_reading, self.read_date = reading, day
            self._save()
            self.async_changed()
            return {"date": day.isoformat(), "reading": reading, "used_m3": 0.0, "first_reading": first_reading,
                    "corrected": True}
        if self.read_date is not None and day < self.read_date:
            raise ValueError(f"the last reading was on {self.read_date.isoformat()}: enter readings in order")
        if self.last_reading is not None and self.read_date is not None and reading < self.last_reading:
            raise ValueError(f"the reading is below the last one ({self.last_reading}); to fix a reading, "
                             "use correct the reading only")
        used = 0.0
        if not first_reading:
            used = reading - self.last_reading
            first = min(self.read_date + timedelta(days=1), day)
            self._spread(first, day, used)
        self.last_reading, self.read_date = reading, day
        self.close_finished_bills()
        self._save()
        self.async_changed()
        return {"date": day.isoformat(), "reading": reading, "used_m3": round(used, 3), "first_reading": first_reading}

    # ----- the Meter Reading (maintainer 2026-12-19) ------------------------------------------------------

    def _sensor_m3(self) -> float | None:
        """The meter sensor's figure now, in m³ (a volume meter only)."""
        reading = self._reading(self.hass.states.get(self.sensor)) if self.sensor else None
        if reading is None or not gas.is_volume(reading[1]):
            return None
        return reading[0] * gas.VOLUME_TO_M3[reading[1]]

    def meter_now(self) -> float | None:
        """What the meter should read now: a meter sensor's figure lined up with the dial, else the last reading."""
        if self.sensor:
            figure = self._sensor_m3()
            return None if figure is None else figure + self.meter_offset
        return self.last_reading if self.read_date is not None else None

    def set_meter(self, reading: float, day: date) -> dict[str, Any]:
        """The dial's figure: with a meter sensor it lines the Meter Reading up (usage unchanged: the sensor counted
        it); without one it's a reading (the gas since counted)."""
        if not self.sensor:
            return self.record_reading(reading, day)
        figure = self._sensor_m3()
        if figure is None:
            raise ValueError("the gas meter sensor has no m³ figure to line up")
        before = self.meter_offset
        self.meter_offset = reading - figure
        self.calibrations = [*self.calibrations, {"date": day.isoformat(), "sensor": round(figure, 3),
                                                  "meter": reading, "drift": round(self.meter_offset - before, 3)}][-5:]
        self._save()
        self.async_changed()
        return {"date": day.isoformat(), "reading": reading, "offset": round(self.meter_offset, 3)}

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
            delta = value - self.last_reading
            day = dt_util.as_local(moment).date()
            self.days[day] = self.days.get(day, 0.0) + delta
            self.lifetime["m3"] += delta * gas.VOLUME_TO_M3.get(unit, 0.0)
            self.lifetime["mj"] += self.to_mj(delta, day)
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
                "last_reading": self.last_reading, "lifetime": self.lifetime, "closed": self.closed,
                "read_date": self.read_date.isoformat() if self.read_date else None,
                "meter_offset": self.meter_offset, "calibrations": self.calibrations,
                "bills": self.bills, "sensor": self.sensor, "zone": self.options.get(CONF_GAS_HEATING_ZONE),
                "zone_values": self.zone_values}

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        if stored.get("sensor") == self.sensor:  # another meter: start afresh
            self.days = {date.fromisoformat(d): float(v) for d, v in (stored.get("days") or {}).items()}
            self.unit, self.last_reading = stored.get("unit"), stored.get("last_reading")
            self.lifetime = {**self.lifetime, **(stored.get("lifetime") or {})}
            self.closed = stored.get("closed") or {}
            self.read_date = date.fromisoformat(stored["read_date"]) if stored.get("read_date") else None
            self.meter_offset = float(stored.get("meter_offset") or 0.0)
            self.calibrations = stored.get("calibrations") or []
        self.bills = stored.get("bills") or []
        if stored.get("zone") and stored.get("zone") == self.options.get(CONF_GAS_HEATING_ZONE):
            self.zone_values = {str(d): float(v) for d, v in (stored.get("zone_values") or {}).items()}
        await self.async_load_zone()
        if self.sensor:
            self._unsubs.append(async_track_state_change_event(self.hass, [self.sensor], self._async_meter_changed))
            if (reading := self._reading(self.hass.states.get(self.sensor))) is not None and self.last_reading is None:
                self.unit, self.last_reading = reading[1], reading[0]  # a baseline: counting starts from here
        self.close_finished_bills()
        self._schedule_midnight()

    def _schedule_midnight(self) -> None:
        tomorrow = dt_util.start_of_local_day() + timedelta(days=1)
        self._unsubs.append(async_track_point_in_utc_time(self.hass, self._async_midnight, dt_util.as_utc(tomorrow)))

    async def _async_midnight(self, _now: datetime) -> None:
        # A new day: today's totals restart, a bill may have ended (supply charges count whole days); AEMO's
        # values for yesterday are out by morning, read once a day
        await self.async_load_zone()
        self.close_finished_bills()
        self._save()
        self.async_changed()
        self._schedule_midnight()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data())

    async def async_backfill(self, statistics) -> dict[str, Any]:  # noqa: ANN001  (backfill.async_gas_statistics)
        """This bill period so far again from the recorder's hourly statistics (in the meter's unit)."""
        if not self.sensor:
            return {"days": 0}
        first = self.billing().start_for(dt_util.now().date() - timedelta(days=1))
        first = self.billing().start_for(first - timedelta(days=1))  # the last bill too, for the comparison
        changes, unit = await statistics(self.hass, self.sensor, dt_util.as_utc(dt_util.start_of_local_day(first)))
        if not changes:
            return {"days": 0, "from": first.isoformat()}
        days: dict[date, float] = {}
        for start, amount in changes:
            day = dt_util.as_local(start).date()
            days[day] = days.get(day, 0.0) + amount
        self.days = {**{d: v for d, v in self.days.items() if d < first}, **days}
        self.unit = unit or self.unit
        self._save()
        self.async_changed()
        return {"days": len(days), "from": first.isoformat(), "amount": round(sum(days.values()), 3), "unit": self.unit}
