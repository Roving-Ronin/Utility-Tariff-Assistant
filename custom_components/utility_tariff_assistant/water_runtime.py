"""Water: the Water Tariff device on Active Tariff, and water plan entries (format 3).

A home has one water utility. The Water Tariff prices the plan in use for this home's settings (meter size, sewer,
optional charges, property-value figures): the price of the next kL (its usage this bill against the steps: a step
"per day" is its limit x the bill's days, a quarter's per quarter, a year's against the financial year so far), and
the fixed charges a day. The meter is optional (without one, the first step's price). Bills, readings by hand, usage
and costs are Utility Bill Assistant's (Option 1 stage 5).

Settings live in Active Tariff's options, `water_*`; the counts in its own store.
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
    CONF_KIND,
    CONF_WATER_ACTIVE_ENTRY,
    CONF_WATER_FIGURES,
    CONF_WATER_METER_MM,
    CONF_WATER_SENSOR,
    CONF_WATER_SEWERED,
    CONF_WATER_SKIP,
    DOMAIN,
    KIND_PLAN,
    WATER_BILLING_KEYS,
    signal_water,
)
from .engine import water
from .engine.billing import BillingCycle
from .engine.resolver import Resolver

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
KEEP_DAYS = 400  # a financial year's use for yearly steps, and a bill or two before it
KEEP_CLOSED = 40  # finished bills kept with their parts (ten years of quarters)

# What a water meter sensor can report, as kL (HA's volume units; kL is m³)
VOLUME_TO_KL = {"L": 0.001, "mL": 0.000001, "kL": 1.0, "m³": 1.0, "gal": 0.00378541178, "ft³": 0.0283168466,
                "CCF": 2.83168466, "MCF": 28.3168466}


def is_water_plan(plan: dict[str, Any] | None) -> bool:
    return bool(plan) and plan.get("fuel") == "water"


def water_plan_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Every water plan entry, by title."""
    entries = [e for e in hass.config_entries.async_entries(DOMAIN)
               if e.data.get(CONF_KIND, KIND_PLAN) == KIND_PLAN and is_water_plan(e.options.get("plan"))]
    return sorted(entries, key=lambda e: e.title.lower())


def water_cycle(options: dict[str, Any]) -> BillingCycle:
    """Water's own bill periods, from the `water_billing_*` options (as electricity's from `billing_*`)."""
    plain = {key.removeprefix("water_"): options.get(key) for key in WATER_BILLING_KEYS}
    plain["billing_mode"] = plain.get("billing_mode") or "reads"
    try:
        return BillingCycle.from_options(plain)
    except ValueError:
        return BillingCycle(day=int(plain.get("billing_day") or 1))


def home_settings(options: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    """The home's water settings for a plan, kept to what it prices: a meter size it has (else its default), sewer,
    optional charges skipped and property-value figures it has."""
    sizes = water.meter_sizes(plan)
    meter = options.get(CONF_WATER_METER_MM)
    try:
        meter = int(meter) if meter not in (None, "") else None
    except (TypeError, ValueError):
        meter = None
    if sizes and meter not in sizes:
        meter = (plan.get("meter_sizes") or {}).get("default", water.DEFAULT_METER_MM)
        meter = meter if meter in sizes else sizes[0]
    ids = {c["id"] for c in plan.get("charges") or ()}
    figures = {k: float(v) for k, v in (options.get(CONF_WATER_FIGURES) or {}).items()
               if k in ids and isinstance(v, (int, float)) and v >= 0}
    return {
        "meter_mm": meter if sizes else None,
        "sewered": options.get(CONF_WATER_SEWERED, True) is not False,
        "skip": [c for c in options.get(CONF_WATER_SKIP) or () if c in ids],
        "figures": figures,
        "fixed_billing": "daily",  # how the charges add up was the totals' (Utility Bill Assistant's now)
    }


def usage_steps(plan: dict[str, Any], meter_mm: int | None) -> tuple[list[dict[str, Any]], str]:
    """The plan's water usage steps for a meter size (its own steps when the price list gives them per size) and how
    often they reset (day, quarter or year). The price comes from the engine; this is what the steps are."""
    period = next(iter((plan.get("import") or {}).get("periods") or ()), {})
    steps = period.get("tiers") or []
    for size in (plan.get("meter_sizes") or {}).get("sizes", ()):
        if size.get("mm") == meter_mm and size.get("tiers"):
            steps = size["tiers"]
    return [dict(step) for step in steps], period.get("tier_reset", "day")


def fixed_for(plan: dict[str, Any], settings: dict[str, Any]) -> list[water.Fixed]:
    """The home's fixed charges on the water notice (charges on a rates notice aren't the water bill's)."""
    return [f for f in water.fixed_charges(plan, settings["meter_mm"], settings["sewered"], settings["figures"],
                                           settings["skip"]) if f.billed_on == "water_bill"]


class WaterPlanRuntime:
    """A water plan entry: its plan and resolver; its prices from the Water Tariff's counts and the home's settings."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, resolver: Resolver) -> None:
        self.hass, self.entry, self.resolver = hass, entry, resolver

    @property
    def plan(self) -> dict[str, Any]:
        return self.entry.options["plan"]

    @property
    def currency(self) -> str:
        return self.plan.get("currency") or "AUD"

    def hub(self) -> WaterRuntime | None:
        from . import active_entry  # noqa: PLC0415  (the package imports this module)
        hub = active_entry(self.hass)
        # Setting up counts: the Water Tariff's sensors work out their first values during Active Tariff's own setup
        ready = (ConfigEntryState.LOADED, ConfigEntryState.SETUP_IN_PROGRESS)
        active = getattr(hub, "runtime_data", None) if hub and hub.state in ready else None
        return getattr(active, "water", None)

    def settings(self) -> dict[str, Any]:
        hub = self.hub()
        return home_settings(dict(hub.options) if hub else {}, self.plan)

    def fixed(self) -> list[water.Fixed]:
        return fixed_for(self.plan, self.settings())

    def price_now(self) -> tuple[float, dict[str, Any]]:
        """The price of the next kL: this bill's usage so far against the steps (the first step without a meter)."""
        hub = self.hub()
        if hub is not None:
            return hub.price_now(self)
        rate = water.usage_rate(self.plan, 0.0, 1.0, True)
        return rate.total, {"water": round(rate.water, 4), "sewerage": round(rate.sewerage, 4)}


class WaterRuntime:
    """The Water Tariff on Active Tariff: the meter counted per day (kL), for the step reached (the water price); bill
    periods; the plan in use. Bills, readings by hand and totals are Utility Bill Assistant's (stage 5)."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass, self.entry = hass, entry
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.water")
        self.days: dict[date, float] = {}  # kL a day
        self.unit: str | None = None
        self.last_reading: float | None = None
        self._unsubs: list[Any] = []

    # ----- settings ----------------------------------------------------------------------------------------

    @property
    def options(self) -> dict[str, Any]:
        return self.entry.options

    @property
    def sensor(self) -> str | None:
        return self.options.get(CONF_WATER_SENSOR)

    def billing(self) -> BillingCycle:
        return water_cycle(dict(self.options))

    @property
    def active_entry(self) -> ConfigEntry | None:
        entry_id = self.options.get(CONF_WATER_ACTIVE_ENTRY)
        return self.hass.config_entries.async_get_entry(entry_id) if entry_id else None

    @property
    def plan_runtime(self) -> WaterPlanRuntime | None:
        entry = self.active_entry
        # Setting up counts: the plan entry tells the Water Tariff it's there from its own setup
        ready = (ConfigEntryState.LOADED, ConfigEntryState.SETUP_IN_PROGRESS)
        runtime = getattr(entry, "runtime_data", None) if entry and entry.state in ready else None
        return runtime if isinstance(runtime, WaterPlanRuntime) else None

    # ----- the price -----------------------------------------------------------------------------------------

    def kl_between(self, first: date, last: date) -> float:
        return sum(v for d, v in self.days.items() if first <= d <= last)

    def _already(self, first: date) -> float:
        """kL used in the financial year before `first` (yearly steps)."""
        return self.kl_between(water.financial_year_start(first), first - timedelta(days=1))

    def price_now(self, plan: WaterPlanRuntime) -> tuple[float, dict[str, Any]]:
        today = dt_util.now().date()
        first = self.billing().start_for(today)
        settings = plan.settings()
        kl = self.kl_between(first, today)
        rate = water.usage_rate(plan.plan, kl, water.days_in(first, today), settings["sewered"], settings["meter_mm"],
                                self._already(first))
        return rate.total, {"water": round(rate.water, 4), "sewerage": round(rate.sewerage, 4),
                            "bill_start": first.isoformat(), "kl_this_bill": round(kl, 3)}

    def allowance_this_bill(self, plan: WaterPlanRuntime, per_day_kl: float) -> dict[str, Any]:
        """A daily step 1 allowance as a bill applies it on a meter read every few months: per day x the bill's days
        so far, against this bill's kL (what decides the price, not any one day's use)."""
        today = dt_util.now().date()
        first = self.billing().start_for(today)
        return {"bill_start": first.isoformat(),
                "allowance_this_bill": round(per_day_kl * 1000 * water.days_in(first, today)),
                "used_this_bill": round(self.kl_between(first, today) * 1000)}

    # ----- counting ----------------------------------------------------------------------------------------

    def _reading(self, state: State | None) -> tuple[float, str] | None:
        if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
            return None
        unit = state.attributes.get("unit_of_measurement")
        if unit not in VOLUME_TO_KL:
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
            self.days[day] = self.days.get(day, 0.0) + (value - self.last_reading) * VOLUME_TO_KL[unit]
        self.last_reading = value  # a meter reset (lower value): counting carries on from it
        oldest = dt_util.now().date() - timedelta(days=KEEP_DAYS)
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
        async_dispatcher_send(self.hass, signal_water())

    def _save(self) -> None:
        self._store.async_delay_save(self._data, 30)

    def _data(self) -> dict[str, Any]:
        return {"days": {d.isoformat(): v for d, v in self.days.items()}, "unit": self.unit,
                "last_reading": self.last_reading, "sensor": self.sensor}

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        if stored.get("sensor") == self.sensor:  # another meter: its counting starts afresh
            self.days = {date.fromisoformat(d): float(v) for d, v in (stored.get("days") or {}).items()}
            self.unit, self.last_reading = stored.get("unit"), stored.get("last_reading")
        if self.sensor:
            self._unsubs.append(async_track_state_change_event(self.hass, [self.sensor], self._async_meter_changed))
            if (reading := self._reading(self.hass.states.get(self.sensor))) is not None and self.last_reading is None:
                self.unit, self.last_reading = reading[1], reading[0]  # a baseline: counting starts from here
        self._schedule_midnight()

    def _schedule_midnight(self) -> None:
        tomorrow = dt_util.start_of_local_day() + timedelta(days=1)
        self._unsubs.append(async_track_point_in_utc_time(self.hass, self._async_midnight, dt_util.as_utc(tomorrow)))

    async def _async_midnight(self, _now: datetime) -> None:
        # A new day: a bill period may have started (the steps reset)
        self.async_changed()
        self._schedule_midnight()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data())
