"""Active tariff: the plan in use, and the stable entities that follow it.

`sensor.uta_grid_import_price` and `_export_price` mirror the active plan entry's price sensors (a "CNAME"), so
the Energy dashboard, HAEO, EMHASS and Nimbus never change when the plan does. Costs, totals and bills are Utility
Bill Assistant's (Option 1 stage 5): nothing is counted here.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.util import dt as dt_util

from .engine import BillingCycle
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
    signal_active,
    signal_update,
)

if TYPE_CHECKING:
    from .runtime import TariffRuntime

_LOGGER = logging.getLogger(__name__)

ISSUE_NO_ACTIVE = "no_active_plan"
ISSUE_SWITCH_MISSING = "scheduled_plan_missing"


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
    """Active tariff's state: which plan is in use, and when it switches."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.gas: Any = None  # the Gas Tariff (gas_runtime.GasRuntime), when gas is set up
        self.water: Any = None  # the Water Tariff (water_runtime.WaterRuntime), when water is set up
        # The Electricity Tariff device exists only with an electricity plan or grid sensor (a gas-only Active Tariff
        # has none; maintainer 2026-12-11). Fixed at setup: the first electricity plan reloads Active Tariff.
        self.electricity = bool(plan_entries(hass) or entry.options.get(CONF_IMPORT_SENSOR)
                                or entry.options.get(CONF_EXPORT_SENSOR))
        self._unsub_plan: Callable[[], None] | None = None
        self._unsub_switch: Callable[[], None] | None = None
        self.settings = self.current_settings()
        self.loads_at_start = self.load_slots_set()  # the slots whose entities this setup made

    def current_settings(self) -> tuple[Any, ...]:
        """What the plan entries take from Active tariff: a change reloads them."""
        options = self.entry.options
        return (options.get(CONF_IMPORT_SENSOR), options.get(CONF_EXPORT_SENSOR), options.get(CONF_BILLING_DAY),
                options.get(CONF_BILLING_MODE), options.get(CONF_BILLING_EVERY), options.get(CONF_BILLING_ANCHOR),
                tuple(options.get(CONF_BILLING_STARTS) or ()), options.get("billing_next_read"),
                tuple(options.get(key) for key in CONF_CL_SENSORS.values()))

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
        options = {**self.entry.options, CONF_ACTIVE_ENTRY: entry_id}
        self.hass.config_entries.async_update_entry(self.entry, options=options)
        self.async_follow()

    # ----- life cycle ---------------------------------------------------

    async def async_start(self) -> None:
        self.async_follow()
        self.async_schedule_switch()

    async def async_stop(self) -> None:
        if self._unsub_switch:
            self._unsub_switch()
            self._unsub_switch = None
        if self._unsub_plan:
            self._unsub_plan()
            self._unsub_plan = None

    @callback
    def async_follow(self) -> None:
        """Listen to the active plan entry (again) and refresh everything that follows it."""
        if self._unsub_plan:
            self._unsub_plan()
            self._unsub_plan = None
        entry_id = self.active_entry_id
        if entry_id:
            self._unsub_plan = async_dispatcher_connect(
                self.hass, signal_update(entry_id), self._async_plan_changed
            )
        self._update_issue()
        self._async_plan_changed()
        self.hass.async_create_task(self._async_write_active_file())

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

    @callback
    def _async_plan_changed(self) -> None:
        """The active plan's prices changed: refresh the entities that follow it."""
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
