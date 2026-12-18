"""Active tariff: the plan in use, and the stable entities that follow it.

`sensor.uta_grid_import_price` and `_export_price` mirror the active plan entry's price sensors (a "CNAME"), so
the Energy dashboard, HAEO, EMHASS and Nimbus never change when the plan does. The running totals (import cost,
export compensation, supply charge) are kept here, so they carry on across plan switches:

- cost and compensation: each kWh the active plan's ledger counts adds what it cost under that plan (its own
  rate at that moment: caps, boundary splits). A switch starts from the new plan's ledger as it stands.
- demand charge: what the active plan's demand meters come to so far (peak kW x rate x days); a new peak re-prices
  the period's earlier days, so the total takes the difference. Like cost, a switch starts from the new plan's figure.
- supply charge: each day is added at 00:00 at the rate of the plan in use then; days missed while Home
  Assistant was off are added at start; counting starts the day Active tariff was set up.
- controlled loads (slots 1 and 2, each with its own energy sensor): their cost counts like import cost, and
  each load's own daily supply charge goes in its own total, only while its slot has a sensor (plans list
  controlled-load rates for households without the circuit too). The house's supply charge stays separate.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .engine import BillingCycle
from .engine.meter import HISTORY_DAYS
from .const import (
    ACTIVE_PLANS_DIR,
    CONF_ACTIVE_ENTRY,
    CONF_BILLING_ANCHOR,
    CONF_BILLING_DAY,
    CONF_BILLING_EVERY,
    CONF_BILLING_MODE,
    CONF_BILLING_STARTS,
    CONF_CL_SENSORS,
    CONF_EXPORT_SENSOR,
    CONF_IMPORT_SENSOR,
    CONF_KIND,
    CONF_PLAN,
    CONF_SLUG,
    CONF_SWITCH_AT,
    CONF_SWITCH_TO,
    DOMAIN,
    KIND_PLAN,
    SAVE_DELAY,
    STREAM_EXPORT,
    STREAM_IMPORT,
    signal_active,
    signal_update,
)

if TYPE_CHECKING:
    from .runtime import TariffRuntime

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1
ISSUE_NO_ACTIVE = "no_active_plan"
ISSUE_SWITCH_MISSING = "scheduled_plan_missing"


PERIODS = ("today", "total", "lifetime")  # since midnight, this bill period so far, never reset
SNAPSHOT_DAYS = HISTORY_DAYS + 1  # daily snapshots of the totals kept: a bill period can start that far back
SUPPLY_CHARGES = "supply_charges"  # the house's supply charge and each control load's own, added up (not stored)


def load_cost_key(slot: int) -> str:
    return f"controlled_load_{slot}_cost"


def load_supply_key(slot: int) -> str:
    return f"controlled_load_{slot}_supply_charge"


def plan_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Every electricity plan entry, by title (gas plans are the Gas Tariff's: gas_runtime.gas_plan_entries)."""
    entries = [
        e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get(CONF_KIND, KIND_PLAN) == KIND_PLAN
        and (e.options.get("plan") or {}).get("fuel", "electricity") == "electricity"
    ]
    return sorted(entries, key=lambda e: e.title.lower())


def write_plan_files(config_dir: str, files: dict[str, dict[str, Any] | None]) -> None:
    """Write (or, for None, delete) plan JSON files under the active plans folder. Runs in the executor."""
    folder = Path(config_dir) / ACTIVE_PLANS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    for name, plan in files.items():
        path = folder / name
        if plan is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


class ActiveRuntime:
    """Active tariff's state: which plan, and the totals."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.active")
        self.gas: Any = None  # the Gas Tariff (gas_runtime.GasRuntime), when gas is set up
        self.water: Any = None  # the Water Tariff (water_runtime.WaterRuntime), when water is set up
        # The Electricity Tariff device exists only with an electricity plan or grid sensor (a gas-only Active Tariff
        # has none; maintainer 2026-12-11). Fixed at setup: the first electricity plan reloads Active Tariff.
        self.electricity = bool(plan_entries(hass) or entry.options.get(CONF_IMPORT_SENSOR)
                                or entry.options.get(CONF_EXPORT_SENSOR))
        self.totals = {"import_cost": 0.0, "export_compensation": 0.0, "supply_charge": 0.0, "demand_charge": 0.0}
        for slot in CONF_CL_SENSORS:
            self.totals[load_cost_key(slot)] = 0.0
            self.totals[load_supply_key(slot)] = 0.0
        self.days_counted = 0
        # kWh behind the cost and compensation totals, and the totals' value then, since each was last calibrated:
        # the average rate is (total - base) / kWh
        self.energy = {"import_cost": 0.0, "export_compensation": 0.0,
                       **{load_cost_key(slot): 0.0 for slot in CONF_CL_SENSORS}}
        self.base = dict.fromkeys(self.energy, 0.0)
        self.last_reset: dict[str, str] = {}  # total -> when it was last calibrated (ISO), for the statistics
        self._supply_last_day: date | None = None
        self._seen: dict[str, dict[str, float]] = {}  # entry id -> stream -> ledger total_cost last counted
        # The totals at the start of each day (before that day's supply charge), for today's and the bill's figures
        self.snapshots: dict[str, dict[str, float]] = {}
        # Which plan was in use from which day ("from" None: before this was kept), for the actual bill
        self.plan_log: list[dict[str, Any]] = []
        self._unsub_plan: Callable[[], None] | None = None
        self._unsub_midnight: Callable[[], None] | None = None
        self._unsub_switch: Callable[[], None] | None = None
        self.settings = self.current_settings()
        self.loads_at_start = self.load_slots_set()  # the slots whose entities this setup made
        self.demand_at_start = self.plans_have_demand()  # whether this setup made the demand totals

    def current_settings(self) -> tuple[Any, ...]:
        """What the plan entries take from Active tariff: a change reloads them."""
        options = self.entry.options
        return (options.get(CONF_IMPORT_SENSOR), options.get(CONF_EXPORT_SENSOR), options.get(CONF_BILLING_DAY),
                options.get(CONF_BILLING_MODE), options.get(CONF_BILLING_EVERY), options.get(CONF_BILLING_ANCHOR),
                tuple(options.get(CONF_BILLING_STARTS) or ()), options.get("billing_next_read"),
                tuple(options.get(key) for key in CONF_CL_SENSORS.values()))

    def plans_have_demand(self) -> bool:
        """Whether any plan entry's plan has a demand charge (the demand totals exist only then)."""
        return any((e.options.get(CONF_PLAN) or {}).get("demand") for e in plan_entries(self.hass))

    def load_slots_set(self) -> tuple[int, ...]:
        """Controlled-load slots with an energy sensor."""
        return tuple(slot for slot, key in CONF_CL_SENSORS.items() if self.entry.options.get(key))

    def load_sensor(self, slot: int) -> str | None:
        return self.entry.options.get(CONF_CL_SENSORS[slot])

    # ----- the plan in use ----------------------------------------------

    @property
    def active_entry_id(self) -> str | None:
        return self.entry.options.get(CONF_ACTIVE_ENTRY)

    @property
    def active_entry(self) -> ConfigEntry | None:
        entry_id = self.active_entry_id
        entry = self.hass.config_entries.async_get_entry(entry_id) if entry_id else None
        return entry if entry and entry.domain == DOMAIN else None

    @property
    def plan_runtime(self) -> TariffRuntime | None:
        """The active plan entry's runtime, while it's loaded."""
        entry = self.active_entry
        # Setting up counts too: the plan entry calls `async_follow` from the end of its own setup
        if entry is None or entry.state not in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_IN_PROGRESS):
            return None
        return getattr(entry, "runtime_data", None)

    def source_entity(self, key: str) -> str | None:
        """The active plan entry's price sensor for `key` (import, export, controlled_load_1...)."""
        entry = self.active_entry
        return f"sensor.{entry.data[CONF_SLUG]}_{key}_price" if entry and CONF_SLUG in entry.data else None

    @callback
    def async_set_active(self, entry_id: str | None) -> None:
        """Point Active tariff at another plan entry (None: no plan in use)."""
        if entry_id == self.active_entry_id:
            return
        if self.active_entry_id:
            self.async_plan_switched_from(self.active_entry_id)
        options = {**self.entry.options, CONF_ACTIVE_ENTRY: entry_id}
        self.hass.config_entries.async_update_entry(self.entry, options=options)
        self.async_follow()

    # ----- life cycle ---------------------------------------------------

    async def async_start(self) -> None:
        stored = await self._store.async_load() or {}
        self.totals.update({k: float(v) for k, v in stored.get("totals", {}).items() if k in self.totals})
        self.days_counted = int(stored.get("days_counted", 0))
        if last := stored.get("supply_last_day"):
            self._supply_last_day = date.fromisoformat(last)
        self._seen = stored.get("seen", {})
        self.energy.update({k: float(v) for k, v in stored.get("energy", {}).items() if k in self.energy})
        self.base.update({k: float(v) for k, v in stored.get("base", {}).items() if k in self.base})
        self.last_reset = {k: v for k, v in stored.get("last_reset", {}).items() if k in self.totals}
        self.snapshots = {day: {k: float(v) for k, v in values.items()}
                          for day, values in (stored.get("snapshots") or {}).items()}
        self.plan_log = [row for row in stored.get("plan_log") or [] if isinstance(row, dict)]
        self.async_follow()
        self._snapshot(self.today())  # from before snapshots, or no plan in use: today counts from now
        self._schedule_midnight()
        self.async_schedule_switch()

    async def async_stop(self) -> None:
        if self._unsub_switch:
            self._unsub_switch()
            self._unsub_switch = None
        if self._unsub_plan:
            self._unsub_plan()
            self._unsub_plan = None
        if self._unsub_midnight:
            self._unsub_midnight()
            self._unsub_midnight = None
        await self._store.async_save(self._data())

    def _data(self) -> dict[str, Any]:
        return {
            "totals": self.totals,
            "days_counted": self.days_counted,
            "supply_last_day": self._supply_last_day.isoformat() if self._supply_last_day else None,
            "seen": self._seen,
            "energy": self.energy,
            "base": self.base,
            "last_reset": self.last_reset,
            "snapshots": self.snapshots,
            "plan_log": self.plan_log,
        }

    @callback
    def async_follow(self) -> None:
        """Listen to the active plan entry (again), count what it has since, and refresh everything."""
        if self._unsub_plan:
            self._unsub_plan()
            self._unsub_plan = None
        entry_id = self.active_entry_id
        if entry_id:
            self._unsub_plan = async_dispatcher_connect(
                self.hass, signal_update(entry_id), self._async_plan_changed
            )
        self._log_plan()
        self._update_issue()
        self._async_plan_changed()
        self._count_supply()
        self.hass.async_create_task(self._async_write_active_file())

    @callback
    def _log_plan(self) -> None:
        """Note the plan in use from today when it changed (the first note: from before this was kept)."""
        entry = self.active_entry
        entry_id = entry.entry_id if entry else None
        if self.plan_log and self.plan_log[-1].get("entry_id") == entry_id:
            if entry is not None:
                self.plan_log[-1]["title"] = entry.title  # renamed since
            return
        today = self.today()
        if self.plan_log and self.plan_log[-1].get("from") == today.isoformat():
            self.plan_log.pop()  # switched again the same day: the day's plan is the last one
        self.plan_log.append({"from": today.isoformat() if self.plan_log else None, "entry_id": entry_id,
                              "title": entry.title if entry else None})
        # Only what a bill can still reach: the plan in use as the oldest kept day began, and every change since
        oldest = (today - timedelta(days=SNAPSHOT_DAYS)).isoformat()
        while len(self.plan_log) > 1 and (self.plan_log[1].get("from") or "") <= oldest:
            self.plan_log.pop(0)
        self._store.async_delay_save(self._data, SAVE_DELAY)

    def plans_between(self, first: date, last: date) -> list[dict[str, Any]]:
        """The plans in use from `first` to `last`, each from the day it started (`first` at the earliest)."""
        out = []
        for i, row in enumerate(self.plan_log):
            begins = row.get("from")
            ends = self.plan_log[i + 1]["from"] if i + 1 < len(self.plan_log) else None
            if (begins and begins > last.isoformat()) or (ends and ends <= first.isoformat()):
                continue
            entry = self.hass.config_entries.async_get_entry(row["entry_id"]) if row.get("entry_id") else None
            out.append({"plan": entry.title if entry else row.get("title"),
                        "from": max(begins, first.isoformat()) if begins else first.isoformat()})
        return out

    def _net(self, values: dict[str, float]) -> float:
        """What a set of totals comes to on the bill: usage, control loads, supply charges and demand, less feed-in."""
        return sum(v for k, v in values.items() if k != "export_compensation") - values.get("export_compensation", 0.0)

    def bill_actual(self, which: str = "total") -> dict[str, Any] | None:
        """What Active tariff counted for this bill so far (`total`) or the last bill (`last_bill`), whichever plan
        was in use each day. None before a last bill has been counted."""
        this_start = self.bill_start()
        if which == "total":
            start, last, end_values = this_start, self.today(), self.totals
        else:
            start = self.billing().start_for(this_start - timedelta(days=1))
            last = this_start - timedelta(days=1)
            end_values = self.snapshots.get(this_start.isoformat())
            if end_values is None:
                return None
        base = self.snapshots.get(start.isoformat())
        return {
            "total": round(self._net(end_values) - self._net(base if base is not None else self._base(start)), 2),
            "start": start.isoformat(),
            "end": last.isoformat(),
            "complete": base is not None,  # counted from the bill's first day (or backfilled)
            "plans_used": self.plans_between(start, last),
        }

    @callback
    def _update_issue(self) -> None:
        # Only when there are electricity plans to choose from (a gas-only Active Tariff has none)
        if self.active_entry is None and plan_entries(self.hass):
            ir.async_create_issue(
                self.hass, DOMAIN, ISSUE_NO_ACTIVE, is_fixable=False, severity=ir.IssueSeverity.WARNING,
                translation_key=ISSUE_NO_ACTIVE,
            )
        else:
            ir.async_delete_issue(self.hass, DOMAIN, ISSUE_NO_ACTIVE)

    async def _async_write_active_file(self) -> None:
        entry = self.active_entry
        plan = dict(entry.options[CONF_PLAN]) if entry else None
        await self.hass.async_add_executor_job(write_plan_files, self.hass.config.config_dir, {"active.json": plan})

    # ----- totals -------------------------------------------------------

    @callback
    def _async_plan_changed(self) -> None:
        """The active plan's figures changed: add what its ledgers counted since we last looked."""
        runtime = self.plan_runtime
        if runtime is not None:
            seen = self._seen.setdefault(runtime.entry.entry_id, {})
            streams = [(STREAM_IMPORT, STREAM_IMPORT, "import_cost"), (STREAM_EXPORT, STREAM_EXPORT, "export_compensation")]
            # A controlled load is seen under its slot, so the plan's own load id never matters
            streams += [(load_id, f"controlled_load_{slot}", load_cost_key(slot)) for slot, load_id in runtime.loads.items()
                        if slot in self.load_slots_set()]
            for stream, mark, key in streams:
                ledger = runtime.ledgers.get(stream)
                if ledger is None:
                    continue
                last = seen.get(mark)
                last_kwh = seen.get(f"{mark}_kwh")
                # First look at this plan (or its ledger was cleared): start from where it stands, count nothing
                if last is not None and ledger.total_cost >= last:
                    self.totals[key] += ledger.total_cost - last
                if last_kwh is not None and ledger.total_kwh >= last_kwh:
                    self.energy[key] += ledger.total_kwh - last_kwh
                seen[mark] = ledger.total_cost
                seen[f"{mark}_kwh"] = ledger.total_kwh
            # Demand: the plan's charge so far (a new peak re-prices earlier days; each day adds a day's charge)
            demand = runtime.demand_total()
            if demand is not None:
                last = seen.get("demand")
                if last is not None and demand >= last:
                    self.totals["demand_charge"] += demand - last
                seen["demand"] = demand
            self._store.async_delay_save(self._data, SAVE_DELAY)
        async_dispatcher_send(self.hass, signal_active())

    @callback
    def async_calibrate(self, key: str, value: float, period: str = "lifetime") -> None:
        """Set a total (to match a bill, say). It carries on counting from `value`.

        Lifetime: the other periods keep their figures, and its `last_reset` moves to now, so Home Assistant's
        statistics start a new cycle there instead of counting the jump as cost. Today or this bill: only that
        figure changes (the lifetime total stays).
        """
        if period != "lifetime":
            start = self.period_start(period) or self.today()
            base = self.snapshots.setdefault(start.isoformat(), dict(self._base(start)))
            base[key] = self.totals[key] - float(value)
            self._store.async_delay_save(self._data, SAVE_DELAY)
            async_dispatcher_send(self.hass, signal_active())
            return
        delta = float(value) - self.totals[key]
        for snapshot in self.snapshots.values():
            snapshot[key] = snapshot.get(key, 0.0) + delta
        self.totals[key] = float(value)
        self.last_reset[key] = dt_util.utcnow().isoformat()
        if key in self.energy:
            self.energy[key] = 0.0
            self.base[key] = float(value)
        self._store.async_delay_save(self._data, SAVE_DELAY)
        async_dispatcher_send(self.hass, signal_active())

    @callback
    def async_plan_switched_from(self, entry_id: str) -> None:
        """Forget where we were in a plan's ledgers, so a later switch back counts nothing from the gap."""
        self._seen.pop(entry_id, None)

    @callback
    def _count_supply(self) -> None:
        """Add each day's supply charge not yet counted, up to and including today."""
        runtime = self.plan_runtime
        if runtime is None:
            return
        today = runtime.resolver.local(dt_util.utcnow()).date()
        day = self._supply_last_day + timedelta(days=1) if self._supply_last_day else today
        changed = False
        while day <= today:
            self._snapshot(day)  # the day starts here: its supply charge counts toward it
            self.totals["supply_charge"] += runtime.resolver.plan_for(day).supply_charge
            for slot in self.load_slots_set():  # a controlled load's own fee, only with its circuit metered
                self.totals[load_supply_key(slot)] += runtime.load_supply(slot, day)
            self.days_counted += 1
            self._supply_last_day = day
            day += timedelta(days=1)
            changed = True
        if changed:
            self._store.async_delay_save(self._data, SAVE_DELAY)
            async_dispatcher_send(self.hass, signal_active())

    # ----- a scheduled switch --------------------------------------------

    @property
    def scheduled_switch(self) -> tuple[str, datetime] | None:
        """The plan entry Active tariff switches to, and when (UTC); None when nothing is scheduled."""
        entry_id = self.entry.options.get(CONF_SWITCH_TO)
        when = dt_util.parse_datetime(self.entry.options.get(CONF_SWITCH_AT) or "")
        return (entry_id, dt_util.as_utc(when)) if entry_id and when else None

    @callback
    def async_schedule(self, entry_id: str | None, when: datetime | None) -> None:
        """Schedule a switch to `entry_id` at `when` (None: cancel). Saved in the options, so it survives restarts."""
        at = dt_util.as_utc(when).isoformat() if entry_id and when else None
        ir.async_delete_issue(self.hass, DOMAIN, ISSUE_SWITCH_MISSING)
        options = {**self.entry.options, CONF_SWITCH_TO: entry_id if at else None, CONF_SWITCH_AT: at}
        self.hass.config_entries.async_update_entry(self.entry, options=options)
        self.async_schedule_switch()

    @callback
    def async_schedule_switch(self) -> None:
        """(Re)arm the timer for the scheduled switch; one whose time passed while Home Assistant was off happens now."""
        if self._unsub_switch:
            self._unsub_switch()
            self._unsub_switch = None
        scheduled = self.scheduled_switch
        if scheduled is None:
            return
        if scheduled[1] <= dt_util.utcnow():
            self._async_switch_now(dt_util.utcnow())
        else:
            self._unsub_switch = async_track_point_in_utc_time(self.hass, self._async_switch_now, scheduled[1])
        async_dispatcher_send(self.hass, signal_active())

    @callback
    def _async_switch_now(self, _now: datetime) -> None:
        self._unsub_switch = None
        scheduled = self.scheduled_switch
        if scheduled is None:
            return
        entry_id = scheduled[0]
        options = {**self.entry.options, CONF_SWITCH_TO: None, CONF_SWITCH_AT: None}
        self.hass.config_entries.async_update_entry(self.entry, options=options)
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN or entry.data.get(CONF_KIND, KIND_PLAN) != KIND_PLAN:
            self.async_switch_missing()
            return
        self.async_set_active(entry_id)

    @callback
    def async_switch_missing(self) -> None:
        """The plan a switch was scheduled to is gone: drop the switch and say so (the plan in use stays)."""
        if self.entry.options.get(CONF_SWITCH_TO):
            self.hass.config_entries.async_update_entry(
                self.entry, options={**self.entry.options, CONF_SWITCH_TO: None, CONF_SWITCH_AT: None})
        ir.async_create_issue(self.hass, DOMAIN, ISSUE_SWITCH_MISSING, is_fixable=False,
                              severity=ir.IssueSeverity.WARNING, translation_key=ISSUE_SWITCH_MISSING)
        async_dispatcher_send(self.hass, signal_active())

    # ----- today, this bill ------------------------------------------------

    def today(self) -> date:
        runtime = self.plan_runtime
        return runtime.resolver.local(dt_util.utcnow()).date() if runtime else dt_util.now().date()

    def billing(self) -> BillingCycle:
        try:
            return BillingCycle.from_options(self.entry.options)
        except ValueError:  # an unfinished cycle (no start date): monthly on its day
            return BillingCycle(day=int(self.entry.options.get(CONF_BILLING_DAY, 1) or 1))

    def bill_start(self) -> date:
        return self.billing().start_for(self.today())

    def period_start(self, period: str) -> date | None:
        """The day a period's figure counts from (None: lifetime)."""
        if period == "today":
            return self.today()
        if period == "total":
            return self.bill_start()
        return None

    def _snapshot(self, day: date) -> None:
        """Note the totals as `day` starts (once), and forget snapshots older than a bill can start."""
        key = day.isoformat()
        if key not in self.snapshots:
            self.snapshots[key] = dict(self.totals)
        oldest = (day - timedelta(days=SNAPSHOT_DAYS)).isoformat()
        for old in [d for d in self.snapshots if d < oldest]:
            del self.snapshots[old]

    @callback
    def async_rebuild(self, start: date, days: dict[str, dict[date, tuple[float, float]]]) -> None:
        """Rebuild the totals from `start` (a backfill from Home Assistant's statistics): `days` is each cost total's
        kWh and cost per day, from the plan in use's replayed meters. What came before `start` stays (its
        snapshot, if there is one); supply charges are counted again for each day since; totals not in `days`
        (demand, and costs whose sensor has no statistics) carry on as they were."""
        runtime = self.plan_runtime
        if runtime is None:
            return
        today = self.today()
        before = self.snapshots.get(start.isoformat()) or {}
        supply_keys = ["supply_charge", *(load_supply_key(slot) for slot in self.load_slots_set())]
        rebuilt = [*days, *supply_keys]
        running = {key: before.get(key, 0.0) for key in rebuilt}
        day = start
        while day <= today:
            snapshot = dict(self.snapshots.get(day.isoformat()) or self.totals)
            snapshot.update(running)  # the rebuilt totals as the day starts; the others as they were
            self.snapshots[day.isoformat()] = snapshot
            running["supply_charge"] += runtime.resolver.plan_for(day).supply_charge
            for slot in self.load_slots_set():
                running[load_supply_key(slot)] += runtime.load_supply(slot, day)
            for key, per_day in days.items():
                running[key] += per_day.get(day, (0.0, 0.0))[1]
            day += timedelta(days=1)
        # Days counted: those before `start` as they were, then every day since
        if self._supply_last_day is not None and self.days_counted:
            first = self._supply_last_day - timedelta(days=self.days_counted - 1)
            overlap = max(0, (min(self._supply_last_day, today) - max(first, start)).days + 1)
            self.days_counted -= overlap
        self.days_counted += (today - start).days + 1
        self._supply_last_day = today
        self.totals.update(running)
        for key, per_day in days.items():
            if key in self.energy:
                self.energy[key] = sum(kwh for kwh, _ in per_day.values())
                self.base[key] = before.get(key, 0.0)
        # Count on from the replayed meters: the plan in use from where they stand now, the others when next in use
        self._seen = {}
        self._async_plan_changed()
        self._store.async_delay_save(self._data, SAVE_DELAY)
        async_dispatcher_send(self.hass, signal_active())

    def _base(self, start: date) -> dict[str, float]:
        """The totals when `start` began: its snapshot, else the first one after it (counting started later)."""
        key = start.isoformat()
        if key in self.snapshots:
            return self.snapshots[key]
        later = sorted(d for d in self.snapshots if d > key)
        return self.snapshots[later[0]] if later else dict(self.totals)

    def _raw(self, key: str, values: dict[str, float]) -> float:
        if key == SUPPLY_CHARGES:
            return values.get("supply_charge", 0.0) + sum(
                values.get(load_supply_key(slot), 0.0) for slot in self.load_slots_set())
        return values.get(key, 0.0)

    def value(self, key: str, period: str = "lifetime") -> float:
        """A total for a period: today, this bill period so far ("total"), or lifetime."""
        start = self.period_start(period)
        if start is None:
            return self._raw(key, self.totals)
        return self._raw(key, self.totals) - self._raw(key, self._base(start))

    @callback
    def _schedule_midnight(self) -> None:
        runtime = self.plan_runtime
        now = dt_util.utcnow()
        if runtime is not None:
            local = runtime.resolver.local(now)
            when = runtime.resolver.at(local.date() + timedelta(days=1), 0)
        else:
            when = dt_util.start_of_local_day() + timedelta(days=1)
        self._unsub_midnight = async_track_point_in_utc_time(
            self.hass, self._async_midnight, dt_util.as_utc(when) + timedelta(seconds=1)
        )

    async def _async_midnight(self, _now: datetime) -> None:
        self._unsub_midnight = None
        self._count_supply()  # notes each day as it starts (days missed included), then adds its supply charge
        self._snapshot(self.today())  # with no plan in use there's no supply charge, but today still starts
        self._async_plan_changed()  # a new day adds a day's demand charge
        self._schedule_midnight()
