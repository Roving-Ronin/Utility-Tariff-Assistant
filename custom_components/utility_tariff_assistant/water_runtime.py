"""Water: the Water Tariff device on Active Tariff, and water plan entries (format 3).

A home has one water utility, so there's no plan comparison: the Water Tariff prices the plan in use for this home's
settings (meter size, sewer, optional charges, property-value figures) over water's own bill periods (most meters
are read quarterly). The meter is optional: without one, the fixed charges still add up, which is most of a council's
water notice.

Usage is counted a day at a time in kL, so each bill is priced over its days: a step "per day" is its limit x the
bill's days (as a quarterly read is billed), a quarter's per quarter, a year's against the financial year so far.
Fixed charges come by the day, or as a quarter of the yearly charge each calendar quarter in advance (councils that
bill that way: Goulburn). The Water bill is usage plus the fixed charges the user includes (`water_bill_includes`:
usage only, + water access, + sewerage (the default), or everything); changing it recounts every stored bill from its
parts and rewrites the totals' recorded statistics (water_statistics.py).

Settings live in Active Tariff's options, `water_*`; counts and finished bills (each with its parts, so a later
choice of what the bill total includes can recount them) in its own store.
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
    CONF_WATER_BILL_INCLUDES,
    DEFAULT_WATER_BILL_INCLUDES,
    CONF_WATER_FIGURES,
    CONF_WATER_FIXED_BILLING,
    CONF_WATER_METER_MM,
    CONF_WATER_SENSOR,
    CONF_WATER_SEWERED,
    CONF_WATER_SKIP,
    DOMAIN,
    KIND_PLAN,
    WATER_BILL_INCLUDES,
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
        "fixed_billing": options.get(CONF_WATER_FIXED_BILLING) if options.get(CONF_WATER_FIXED_BILLING)
        in water.FIXED_BILLING else "daily",
    }


def bill_includes(options: dict[str, Any]) -> str:
    value = options.get(CONF_WATER_BILL_INCLUDES)
    return value if value in WATER_BILL_INCLUDES else DEFAULT_WATER_BILL_INCLUDES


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
    """The Water Tariff on Active Tariff: the meter counted per day (kL), bill periods, the plan in use, totals."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass, self.entry = hass, entry
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.water")
        self.days: dict[date, float] = {}  # kL a day
        self.unit: str | None = None
        self.last_reading: float | None = None
        self.lifetime_kl = 0.0  # counted since set up, for the usage sensor
        self.since: date = dt_util.now().date()  # the Water Tariff's first day: fixed charges count from it
        self.closed: dict[str, dict[str, Any]] = {}  # finished bills by start: their parts (kL, usage, each charge)
        self.includes_before: str | None = None  # the Water bill's make-up when last stopped
        self.bills: list[dict[str, Any]] = []  # bills entered: start, end, kL (and the meter reads)
        self.rewrite: Any = None  # the statistics rewrite after a make-up change (a task), for tests
        self.read_date: date | None = None  # the last meter reading entered by hand (no meter sensor), in kL
        self.meter_offset = 0.0  # kL added to a meter sensor's figure so the Meter Reading matches the dial
        self.calibrations: list[dict[str, Any]] = []  # the last few: date, sensor's figure, the dial, drift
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

    # ----- prices and bills --------------------------------------------------------------------------------

    def kl_between(self, first: date, last: date) -> float:
        return sum(v for d, v in self.days.items() if first <= d <= last)

    def _already(self, first: date) -> float:
        """kL used in the financial year before `first` (yearly steps)."""
        return self.kl_between(water.financial_year_start(first), first - timedelta(days=1))

    def parts(self, plan: WaterPlanRuntime, first: date, last: date) -> dict[str, Any]:
        """A stretch of a bill priced: kL, usage (water, sewerage) and each fixed charge, unrounded."""
        settings = plan.settings()
        kl = self.kl_between(first, last)
        days = water.days_in(first, last)
        usage = water.usage_cost(plan.plan, kl, days, settings["sewered"], settings["meter_mm"], self._already(first))
        charges = fixed_for(plan.plan, settings)
        fixed = {f.id: water.fixed_between(f, max(first, self.since), last, settings["fixed_billing"]) for f in charges}
        return {"kl": kl, "water": usage.water, "sewerage": usage.sewerage, "fixed": fixed,
                "kinds": {f.id: f.kind for f in charges}}

    def kind_of(self, charge_id: str, parts: dict[str, Any]) -> str:
        """A fixed charge's kind: as the bill stored it, else the plan in use's, else water access's or other."""
        if kind := (parts.get("kinds") or {}).get(charge_id):
            return kind
        plan = self.plan_runtime
        known = {f.id: f.kind for f in water.fixed_charges(plan.plan)} if plan else {}
        return known.get(charge_id, "water" if charge_id == water.WATER_ACCESS else "other")

    def amounts(self, parts: dict[str, Any], includes: str | None = None) -> dict[str, float]:
        """A bill's parts as the totals: usage cost, fixed charges, and the Water bill (usage + the fixed charges of
        the kinds `includes` names; the setting's by default)."""
        kinds = WATER_BILL_INCLUDES[includes or bill_includes(dict(self.options))]
        usage = parts["water"] + parts["sewerage"]
        fixed = sum(parts["fixed"].values())
        included = sum(v for k, v in parts["fixed"].items() if self.kind_of(k, parts) in kinds)
        return {"usage_cost": usage, "fixed_charges": fixed, "bill": usage + included}

    def fixed_by_day(self, last: date) -> dict[date, dict[str, float]]:
        """Each day's fixed charges by kind, from the first day counted to `last`: finished bills' stored amounts
        spread over their days (or, billed quarterly, over the quarters' first days in them), this bill's from the
        plan in use. For rewriting the Water bill's recorded statistics when its make-up changes."""
        out: dict[date, dict[str, float]] = {}

        def add(day: date, kind: str, amount: float) -> None:
            out.setdefault(day, {})
            out[day][kind] = out[day].get(kind, 0.0) + amount

        mode = home_settings(dict(self.options), self.plan_runtime.plan)["fixed_billing"] if self.plan_runtime else "daily"
        for start, parts in self.closed.items():
            first, end = max(date.fromisoformat(start), self.since), date.fromisoformat(parts["end"])
            if end < first:
                continue
            days = [first + timedelta(days=n) for n in range((end - first).days + 1)]
            quarters = water.quarter_starts(first, end) if mode == "quarterly" else []
            for charge_id, amount in (parts.get("fixed") or {}).items():
                spread = quarters or days
                for day in spread:
                    add(day, self.kind_of(charge_id, parts), amount / len(spread))
        plan = self.plan_runtime
        if plan is not None:
            settings = plan.settings()
            first = max(self.billing().start_for(last), self.since)
            day = first
            while day <= last:
                for f in fixed_for(plan.plan, settings):
                    if amount := water.fixed_between(f, day, day, settings["fixed_billing"]):
                        add(day, f.kind, amount)
                day += timedelta(days=1)
        return out

    def price_now(self, plan: WaterPlanRuntime) -> tuple[float, dict[str, Any]]:
        today = dt_util.now().date()
        first = self.billing().start_for(today)
        settings = plan.settings()
        kl = self.kl_between(first, today)
        rate = water.usage_rate(plan.plan, kl, water.days_in(first, today), settings["sewered"], settings["meter_mm"],
                                self._already(first))
        return rate.total, {"water": round(rate.water, 4), "sewerage": round(rate.sewerage, 4),
                            "bill_start": first.isoformat(), "kl_this_bill": round(kl, 3)}

    def totals(self) -> dict[str, dict[str, float]]:
        """The plan in use's usage cost, fixed charges and Water bill: today, this bill, all time."""
        plan = self.plan_runtime
        if plan is None:
            return {}
        today = dt_util.now().date()
        start = self.billing().start_for(today)
        bill = self.amounts(self.parts(plan, start, today))
        before = (self.amounts(self.parts(plan, start, today - timedelta(days=1))) if today > start
                  else dict.fromkeys(bill, 0.0))
        closed = [self.amounts(p) for k, p in self.closed.items() if k < start.isoformat()]
        return {key: {"today": bill[key] - before[key], "total": bill[key],
                      "lifetime": sum(c[key] for c in closed) + bill[key]} for key in bill}

    def fixed_detail(self) -> dict[str, Any]:
        """Each fixed charge this bill so far and per day, for the sensors' attributes."""
        plan = self.plan_runtime
        if plan is None:
            return {}
        today = dt_util.now().date()
        start = self.billing().start_for(today)
        settings = plan.settings()
        return {f.id: {"name": f.name, "per_day": round(f.per_day, 4),
                       "this_bill": round(water.fixed_between(f, max(start, self.since), today,
                                                              settings["fixed_billing"]), 2)}
                for f in fixed_for(plan.plan, settings)}

    def close_finished_bills(self) -> None:
        """Bills that ended since the last look: keep their parts on the plan in use (for the lifetime totals)."""
        plan = self.plan_runtime
        if plan is None:
            return
        cycle = self.billing()
        today = dt_util.now().date()
        start = cycle.start_for(self.since)
        current = cycle.start_for(today)
        while start < current:
            end = (cycle.next_start(start) or current) - timedelta(days=1)
            if start.isoformat() not in self.closed:
                parts = self.parts(plan, start, min(end, current - timedelta(days=1)))
                self.closed[start.isoformat()] = {
                    "end": min(end, current - timedelta(days=1)).isoformat(), "plan": plan.entry.title,
                    "kl": round(parts["kl"], 4), "water": round(parts["water"], 4),
                    "sewerage": round(parts["sewerage"], 4),
                    "fixed": {k: round(v, 4) for k, v in parts["fixed"].items()}, "kinds": parts["kinds"]}
            start = end + timedelta(days=1)
        self.closed = dict(sorted(self.closed.items())[-KEEP_CLOSED:])

    # ----- bills entered --------------------------------------------------------------------------------------

    def enter_bill(self, start: date, end: date, kl: float, next_read: date | None = None,
                   reads: tuple[float, float] | None = None) -> dict[str, Any]:
        """A water bill: its kL on its days (the counted days scaled to it, else spread evenly), and the day after it
        ends starts the next water bill period. Returns the bill priced on the plan in use."""
        from .water_bills import bill_days, check_bill  # noqa: PLC0415

        today = dt_util.now().date()
        check_bill(start, end, today)
        before = self.kl_between(start, end)
        self.days = {d: v for d, v in bill_days(self.days, start, end, kl).items()
                     if d >= today - timedelta(days=KEEP_DAYS)}
        if not self.sensor:
            # No meter: the bill is the usage (only ever up: the usage sensor is total_increasing), and its end read
            # becomes the last reading for readings entered by hand (maintainer 2026-12-19)
            self.lifetime_kl += max(0.0, self.kl_between(start, end) - before)
            if reads and (self.read_date is None or end >= self.read_date):
                self.last_reading, self.read_date = reads[1], end
        self.since = min(self.since, start)  # fixed charges count from the first bill's days too
        bill = {"start": start.isoformat(), "end": end.isoformat(), "kl": round(kl, 4)}
        if reads:
            bill |= {"start_read": reads[0], "end_read": reads[1]}
        self.bills = sorted([b for b in self.bills if b["start"] != bill["start"]] + [bill],
                            key=lambda b: b["start"])[-KEEP_CLOSED:]
        if (not self.sensor and reads and self.read_date is not None and self.last_reading is not None
                and end < self.read_date):
            # Hand readings after the bill: the days between its end and the last reading are what the meter read
            # since the bill's end read (a bill's reads are definitive; maintainer 2026-12-19)
            self._spread(end + timedelta(days=1), self.read_date, self.last_reading - reads[1], replace=True)
        # Finished bills overlapping it go (they're priced again over the new bill periods when next closed), so no
        # day is counted twice in the lifetime totals
        self.closed = {k: v for k, v in self.closed.items() if v["end"] < bill["start"] or k > bill["end"]}
        options = dict(self.options)
        next_start = end + timedelta(days=1)
        if next_start <= today:
            cycle = self.billing()
            after = options.get("water_billing_next_read")
            after = (date.fromisoformat(after) + timedelta(days=1)).isoformat() if after else None
            options["water_billing_starts"] = [d.isoformat() for d in cycle.with_start(next_start).starts
                                               if d.isoformat() != after]
            # the bill itself is a bill period: its start too (meter reads)
            options["water_billing_starts"] = sorted({*options["water_billing_starts"], start.isoformat()})[-6:]
        if next_read is not None:
            options["water_billing_next_read"] = next_read.isoformat()
        self._save()
        result = {"start": bill["start"], "end": bill["end"], "kl": bill["kl"]}
        plan = self.plan_runtime
        if plan is not None:
            amounts = self.amounts(self.parts(plan, start, end))
            result |= {key: round(value, 2) for key, value in amounts.items()}
        if options != dict(self.options):
            # New bill periods: Active Tariff reloads, and its start closes the finished bills over them
            self.hass.config_entries.async_update_entry(self.entry, options=options)
        else:
            self.close_finished_bills()  # the same periods: the bills it replaced are priced again now
            self._save()
            self.async_changed()
        return result

    # ----- meter readings by hand, and the Meter Reading (maintainer 2026-12-19) ------------------------------

    def record_reading(self, reading: float, day: date, correct_only: bool = False) -> dict[str, Any]:
        """A meter reading entered by hand (kL; no meter sensor): the water since the last reading is spread evenly
        over the days after it, up to this one. The first reading is the starting point. `correct_only` (a typo, a
        new meter) moves the reading and counts no water."""
        if self.sensor:
            raise ValueError("a water meter sensor is set: readings come from it")
        if reading < 0:
            raise ValueError("a reading can't be below 0")
        today = dt_util.now().date()
        if day > today:
            raise ValueError("the reading's date is in the future")
        first_reading = self.last_reading is None or self.read_date is None
        if correct_only:
            self.last_reading, self.read_date = reading, day
            self._save()
            self.async_changed()
            return {"date": day.isoformat(), "reading": reading, "used_kl": 0.0, "first_reading": first_reading,
                    "corrected": True}
        if self.read_date is not None and day < self.read_date:
            raise ValueError(f"the last reading was on {self.read_date.isoformat()}: enter readings in order")
        if not first_reading and reading < self.last_reading:
            raise ValueError(f"the reading is below the last one ({self.last_reading}); to fix a reading, "
                             "use correct the reading only")
        used = 0.0
        if not first_reading:
            used = reading - self.last_reading
            self._spread(min(self.read_date + timedelta(days=1), day), day, used)
        self.last_reading, self.read_date = reading, day
        self.close_finished_bills()
        self._save()
        self.async_changed()
        return {"date": day.isoformat(), "reading": reading, "used_kl": round(used, 3), "first_reading": first_reading}

    def _billed(self, day: date) -> bool:
        """A day an entered bill covers: its kL are the bill's, never a hand reading's (maintainer 2026-12-19)."""
        return any(b["start"] <= day.isoformat() <= b["end"] for b in self.bills)

    def _spread(self, first: date, last: date, kl: float, replace: bool = False) -> None:
        """kL evenly over these days, added (or in place of what they held, `replace`); days an entered bill covers
        are left alone."""
        days = [first + timedelta(days=n) for n in range(water.days_in(first, last))]
        days = [d for d in days if not self._billed(d)]
        if not days:
            return
        before = self.kl_between(first, last)
        for d in days:
            self.days[d] = max(kl, 0.0) / len(days) + (0.0 if replace else self.days.get(d, 0.0))
        self.lifetime_kl += max(0.0, self.kl_between(first, last) - before)
        self.since = min(self.since, first)
        # Finished bill periods over these days are priced again from the new counts
        self.closed = {k: v for k, v in self.closed.items() if v["end"] < first.isoformat() or k > last.isoformat()}

    def _sensor_kl(self) -> float | None:
        reading = self._reading(self.hass.states.get(self.sensor)) if self.sensor else None
        return None if reading is None else reading[0] * VOLUME_TO_KL[reading[1]]

    def meter_now(self) -> float | None:
        """What the meter should read now (kL): a meter sensor's figure lined up with the dial, else the last
        reading."""
        if self.sensor:
            figure = self._sensor_kl()
            return None if figure is None else figure + self.meter_offset
        return self.last_reading if self.read_date is not None else None

    def set_meter(self, reading: float, day: date) -> dict[str, Any]:
        """The dial's figure: with a meter sensor it lines the Meter Reading up (usage unchanged: the sensor counted
        it); without one it's a reading (the water since counted)."""
        if not self.sensor:
            return self.record_reading(reading, day)
        figure = self._sensor_kl()
        if figure is None:
            raise ValueError("the water meter sensor has no figure to line up")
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
            kl = (value - self.last_reading) * VOLUME_TO_KL[unit]
            day = dt_util.as_local(moment).date()
            self.days[day] = self.days.get(day, 0.0) + kl
            self.lifetime_kl += kl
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
                "last_reading": self.last_reading, "lifetime_kl": self.lifetime_kl, "since": self.since.isoformat(),
                # The make-up these totals were last shown with (the options may already hold a new one at stop)
                "closed": self.closed, "sensor": self.sensor, "bills": self.bills,
                "read_date": self.read_date.isoformat() if self.read_date else None,
                "meter_offset": self.meter_offset, "calibrations": self.calibrations,
                "bill_includes": self.includes_before or bill_includes(dict(self.options))}

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        if stored.get("since"):
            self.since = date.fromisoformat(stored["since"])
        self.closed = stored.get("closed") or {}
        self.bills = stored.get("bills") or []
        # The Water bill's make-up changed while stopped (its options): rewrite its recorded statistics to match
        self.includes_before = stored.get("bill_includes")
        if stored.get("sensor") == self.sensor:  # another meter: its counting starts afresh (bills are kept)
            self.days = {date.fromisoformat(d): float(v) for d, v in (stored.get("days") or {}).items()}
            self.unit, self.last_reading = stored.get("unit"), stored.get("last_reading")
            self.lifetime_kl = float(stored.get("lifetime_kl") or 0.0)
            self.read_date = date.fromisoformat(stored["read_date"]) if stored.get("read_date") else None
            self.meter_offset = float(stored.get("meter_offset") or 0.0)
            self.calibrations = stored.get("calibrations") or []
        if self.sensor:
            self._unsubs.append(async_track_state_change_event(self.hass, [self.sensor], self._async_meter_changed))
            if (reading := self._reading(self.hass.states.get(self.sensor))) is not None and self.last_reading is None:
                self.unit, self.last_reading = reading[1], reading[0]  # a baseline: counting starts from here
        self.close_finished_bills()
        self._save()
        self._schedule_midnight()
        now = bill_includes(dict(self.options))
        if self.includes_before and self.includes_before != now:
            # The Water bill's make-up changed: its totals recount from the bills' parts at once; its recorded
            # statistics are rewritten to match (once the entities are there)
            from .water_statistics import async_rewrite_bill_statistics  # noqa: PLC0415

            self.rewrite = self.hass.async_create_task(
                async_rewrite_bill_statistics(self.hass, self, self.includes_before, now))
        self.includes_before = now

    def _schedule_midnight(self) -> None:
        tomorrow = dt_util.start_of_local_day() + timedelta(days=1)
        self._unsubs.append(async_track_point_in_utc_time(self.hass, self._async_midnight, dt_util.as_utc(tomorrow)))

    async def _async_midnight(self, _now: datetime) -> None:
        # A new day: today's totals restart, fixed charges add a day (or a quarter), a bill may have ended
        self.close_finished_bills()
        self._save()
        self.async_changed()
        self._schedule_midnight()

    async def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        await self._store.async_save(self._data())
