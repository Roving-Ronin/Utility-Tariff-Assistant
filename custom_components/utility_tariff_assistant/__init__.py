"""Utility Tariff Assistant: Australian tariff plans as price and forecast sensors.

Two kinds of entry. One per imported plan (its own price sensors, capped-rate usage, library updates), and one
"Active tariff" that points at the plan in use: `sensor.uta_grid_import_price` / `_export_price` follow it, so
dashboards and optimisers never change when the plan does.
"""

from __future__ import annotations

from datetime import date, timedelta
import logging
from pathlib import Path
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry, ConfigEntryState
from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.const import EVENT_HOMEASSISTANT_STOP, Platform
from homeassistant.core import Event, HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import ConfigEntryError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import service
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from . import wizard
from .active import ActiveRuntime, plan_entries, write_plan_files
from .backfill import async_backfill, async_backfill_quietly, async_gas_statistics
from .const import (
    ACTIVE_UNIQUE_ID,
    ATTR_CONFIG_ENTRY,
    CONF_ACTIVE_ENTRY,
    CONF_BILLING_ANCHOR,
    CONF_BILLING_DAY,
    CONF_BILLING_EVERY,
    CONF_BILLING_MODE,
    CONF_CL_SENSORS,
    CONF_CL_SLOTS,
    CONF_POSTCODE,
    CONF_EXPORT_SENSOR,
    CONF_IMPORT_SENSOR,
    CONF_KIND,
    CONF_PLAN,
    CONF_SLUG,
    DOMAIN,
    KIND_ACTIVE,
    KIND_PLAN,
    ATTR_VALUE,
    SERVICE_CALIBRATE,
    SERVICE_START_BILL_PERIOD,
    CONF_BILLING_STARTS,
    SERVICE_SET_ACTIVE_PLAN,
    SERVICE_SCHEDULE_PLAN_SWITCH,
    SERVICE_BACKFILL,
    CARD_FILE,
    CARD_URL,
    DATA_BACKFILL,
    SERVICE_CANCEL_PLAN_SWITCH,
    CONF_SWITCH_AT,
    CONF_SWITCH_TO,
    STREAM_EXPORT,
    STREAM_IMPORT,
    CONF_GAS_ACTIVE_ENTRY,
    CONF_GAS_SENSOR,
    CONF_WATER_ACTIVE_ENTRY,
    CONF_WATER_SENSOR,
    SERVICE_ENTER_GAS_BILL,
    SERVICE_RECORD_GAS_READING,
    SERVICE_RECORD_WATER_READING,
    SERVICE_ENTER_WATER_BILL,
    SERVICE_READ_WATER_BILL,
)
from .engine import BillingCycle
from .engine.meter import HISTORY_DAYS
from .plan_source import PlanError, check_plan
from .runtime import TariffRuntime
from .gas_runtime import GasPlanRuntime, GasRuntime, is_gas_plan
from .water_runtime import WaterPlanRuntime, WaterRuntime, is_water_plan

_LOGGER = logging.getLogger(__name__)

PLAN_PLATFORMS = [Platform.SENSOR, Platform.UPDATE]
GAS_PLAN_PLATFORMS = [Platform.SENSOR, Platform.UPDATE]
ACTIVE_PLATFORMS = [Platform.SENSOR, Platform.SELECT, Platform.NUMBER]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type TariffConfigEntry = ConfigEntry[TariffRuntime | ActiveRuntime]

SET_ACTIVE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_CONFIG_ENTRY): cv.string,
        vol.Optional("device_id"): vol.Any(cv.string, [cv.string]),
    }
)


def active_entry(hass: HomeAssistant) -> ConfigEntry | None:
    """The Active tariff entry, if it exists."""
    return next(
        (e for e in hass.config_entries.async_entries(DOMAIN) if e.data.get(CONF_KIND) == KIND_ACTIVE), None
    )


async def _async_register_card(hass: HomeAssistant) -> None:
    """Serve the plan comparison card and load it on every dashboard (no resource to add by hand). The URL carries
    the version, so browsers fetch a new card after an update."""
    if getattr(hass, "http", None) is None:  # no web server (tests without it)
        return
    from homeassistant.components.frontend import add_extra_js_url  # noqa: PLC0415  (only with the frontend)
    from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415
    from homeassistant.loader import async_get_integration  # noqa: PLC0415

    integration = await async_get_integration(hass, DOMAIN)
    path = str(Path(__file__).parent / CARD_FILE)
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, path, True)])
    if "frontend" in hass.config.components:  # loaded first in Home Assistant (after_dependencies)
        add_extra_js_url(hass, f"{CARD_URL}?v={integration.version}")


def _device_entry(device: dr.DeviceEntry) -> str | None:
    """The config entry a device belongs to. Newer Home Assistant gives a device one (`config_entry_id`) and refuses
    `config_entries`; older releases have only `config_entries`."""
    if hasattr(device, "config_entry_id"):
        return device.config_entry_id
    return next(iter(device.config_entries), None)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the integration's actions and the plan comparison card."""
    await _async_register_card(hass)

    def _plan_entry(call: ServiceCall) -> ConfigEntry:
        """The plan entry an action names, by config entry or by its device."""
        entry_id = call.data.get(ATTR_CONFIG_ENTRY)
        if not entry_id and (device_ids := call.data.get("device_id")):
            device_id = device_ids[0] if isinstance(device_ids, list) else device_ids
            device = dr.async_get(hass).async_get(device_id)
            entry_id = _device_entry(device) if device else None
        entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
        if entry is None or entry.domain != DOMAIN or entry.data.get(CONF_KIND, KIND_PLAN) != KIND_PLAN:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="unknown_plan")
        return entry

    def _hub() -> ActiveRuntime:
        hub = active_entry(hass)
        if hub is None or hub.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_active_tariff")
        return hub.runtime_data

    async def _set_active(call: ServiceCall) -> None:
        entry = _plan_entry(call)
        _hub().async_set_active(entry.entry_id)

    async def _schedule_switch(call: ServiceCall) -> None:
        # Switch Active tariff to a plan at a set time (a new retailer from a date, a new price list)
        entry = _plan_entry(call)
        when = call.data["at"]
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt_util.get_default_time_zone())
        if when <= dt_util.now():
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="switch_in_past")
        _hub().async_schedule(entry.entry_id, when)

    async def _cancel_switch(call: ServiceCall) -> None:
        _hub().async_schedule(None, None)

    hass.services.async_register(DOMAIN, SERVICE_SET_ACTIVE_PLAN, _set_active, schema=SET_ACTIVE_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SCHEDULE_PLAN_SWITCH, _schedule_switch,
                                 schema=SET_ACTIVE_SCHEMA.extend({vol.Required("at"): cv.datetime}))
    hass.services.async_register(DOMAIN, SERVICE_CANCEL_PLAN_SWITCH, _cancel_switch, schema=vol.Schema({}))

    async def _backfill(call: ServiceCall) -> ServiceResponse:
        # Count the bill period so far again from Home Assistant's statistics (replaces what was counted for it)
        return await async_backfill(hass, _hub().entry)

    hass.services.async_register(DOMAIN, SERVICE_BACKFILL, _backfill, schema=vol.Schema({}),
                                 supports_response=SupportsResponse.OPTIONAL)
    async def _calibrate(entity: Any, call: ServiceCall) -> None:
        # Only Active Tariff's totals can be set; the other sensors are worked out from the plan
        if not hasattr(entity, "async_calibrate"):
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="not_a_total")
        entity.async_calibrate(call.data[ATTR_VALUE])

    async def _start_bill_period(call: ServiceCall) -> None:
        # A new bill period from today, or from the meter read's date on the bill (counted again from that day)
        hub = active_entry(hass)
        if hub is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_active_tariff")
        today = dt_util.now().date()
        day = call.data.get("date") or today
        if day > today or (today - day).days > HISTORY_DAYS:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="bill_start_out_of_range",
                                         translation_placeholders={"days": str(HISTORY_DAYS)})
        try:
            cycle = BillingCycle.from_options(hub.options)
        except ValueError:
            cycle = BillingCycle(day=int(hub.options.get(CONF_BILLING_DAY, 1) or 1))
        # The next scheduled read's start comes from its own option: kept out of the manual starts, so a new date
        # there leaves no stale start behind
        scheduled = hub.options.get("billing_next_read")
        after = (date.fromisoformat(scheduled) + timedelta(days=1)).isoformat() if scheduled else None
        starts = [d.isoformat() for d in cycle.with_start(day).starts if d.isoformat() != after]
        # Active tariff's billing settings changing reloads the plan entries, which count from the new start
        hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_BILLING_STARTS: starts})

    hass.services.async_register(DOMAIN, SERVICE_START_BILL_PERIOD, _start_bill_period,
                                 schema=vol.Schema({vol.Optional("date"): cv.date}))

    async def _enter_gas_bill(call: ServiceCall) -> ServiceResponse:
        # A gas bill's figures: its days are counted again with its heat value and correction factor (and its meter
        # reads), and the day after it ends starts the next gas bill period
        gas_runtime = getattr(_hub(), "gas", None)
        if gas_runtime is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_gas_tariff")
        if "recorder" in hass.config.components:
            await gas_runtime.async_backfill(async_gas_statistics)
        try:
            return await gas_runtime.async_enter_bill(
                call.data["start"], call.data["end"], call.data["heating_value"], call.data["correction"],
                call.data.get("start_read"), call.data.get("end_read"), call.data.get("next_read"))
        except ValueError as err:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="bad_gas_bill",
                                         translation_placeholders={"detail": str(err)}) from err

    hass.services.async_register(
        DOMAIN, SERVICE_ENTER_GAS_BILL, _enter_gas_bill, supports_response=SupportsResponse.OPTIONAL,
        schema=vol.Schema({
            vol.Required("start"): cv.date, vol.Required("end"): cv.date,
            vol.Required("heating_value"): vol.All(vol.Coerce(float), vol.Range(min=30, max=45)),
            vol.Required("correction"): vol.All(vol.Coerce(float), vol.Range(min=0.8, max=1.2)),
            vol.Optional("start_read"): vol.Coerce(float), vol.Optional("end_read"): vol.Coerce(float),
            vol.Optional("next_read"): cv.date,
        }))

    async def _record_gas_reading(call: ServiceCall) -> ServiceResponse:
        # A meter reading by hand (no gas meter sensor): the gas since the last one spread over the days between
        gas_runtime = getattr(_hub(), "gas", None)
        if gas_runtime is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_gas_tariff")
        try:
            return gas_runtime.record_reading(call.data["reading"], call.data.get("date") or dt_util.now().date(),
                                              call.data.get("correct_only", False))
        except ValueError as err:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="bad_gas_reading",
                                         translation_placeholders={"detail": str(err)}) from err

    hass.services.async_register(
        DOMAIN, SERVICE_RECORD_GAS_READING, _record_gas_reading, supports_response=SupportsResponse.OPTIONAL,
        schema=vol.Schema({vol.Required("reading"): vol.All(vol.Coerce(float), vol.Range(min=0)),
                           vol.Optional("date"): cv.date, vol.Optional("correct_only", default=False): cv.boolean}))

    def _water() -> Any:
        water_runtime = getattr(_hub(), "water", None)
        if water_runtime is None:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="no_water_tariff")
        return water_runtime

    async def _record_water_reading(call: ServiceCall) -> ServiceResponse:
        # A water meter reading by hand (no water meter sensor; maintainer 2026-12-19), as gas's
        try:
            return _water().record_reading(call.data["reading"], call.data.get("date") or dt_util.now().date(),
                                           call.data.get("correct_only", False))
        except ValueError as err:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="bad_water_reading",
                                         translation_placeholders={"detail": str(err)}) from err

    hass.services.async_register(
        DOMAIN, SERVICE_RECORD_WATER_READING, _record_water_reading, supports_response=SupportsResponse.OPTIONAL,
        schema=vol.Schema({vol.Required("reading"): vol.All(vol.Coerce(float), vol.Range(min=0)),
                           vol.Optional("date"): cv.date, vol.Optional("correct_only", default=False): cv.boolean}))

    def _enter_water(water_runtime: Any, data: dict[str, Any]) -> dict[str, Any]:
        from .water_bills import kl_of  # noqa: PLC0415

        reads = data.get("start_read"), data.get("end_read")
        try:
            kl = kl_of(data.get("usage_kl"), *reads)
            return water_runtime.enter_bill(data["start"], data["end"], kl, data.get("next_read"),
                                            reads if None not in reads else None)
        except ValueError as err:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="bad_water_bill",
                                         translation_placeholders={"detail": str(err)}) from err

    async def _enter_water_bill(call: ServiceCall) -> ServiceResponse:
        # A water bill's period and kL (or its meter reads): its days carry the bill's kL, priced on the plan in use,
        # and the day after it ends starts the next water bill period
        return _enter_water(_water(), dict(call.data))

    hass.services.async_register(
        DOMAIN, SERVICE_ENTER_WATER_BILL, _enter_water_bill, supports_response=SupportsResponse.OPTIONAL,
        schema=vol.Schema({
            vol.Required("start"): cv.date, vol.Required("end"): cv.date,
            vol.Optional("usage_kl"): vol.All(vol.Coerce(float), vol.Range(min=0, max=100000)),
            vol.Optional("start_read"): vol.All(vol.Coerce(float), vol.Range(min=0)),
            vol.Optional("end_read"): vol.All(vol.Coerce(float), vol.Range(min=0)),
            vol.Optional("next_read"): cv.date,
        }))

    async def _read_water_bill(call: ServiceCall) -> ServiceResponse:
        # A water bill (photo or PDF) read by the user's AI Task entity: its figures (nothing personal), the link that
        # pre-fills the water request form, and with `enter` the bill entered as Enter water bill would
        from .water_bills import async_read_bill, figures, request_link  # noqa: PLC0415

        water_runtime = _water()
        read = await async_read_bill(hass, call.data["bill"], call.data.get("entity_id"))
        plan_runtime = water_runtime.plan_runtime
        settings = plan_runtime.settings() if plan_runtime else {}
        data = figures(read, settings.get("sewered"))
        out: dict[str, Any] = {
            "read": {k: v.isoformat() if isinstance(v, date) else v for k, v in read.items()},
            "request_link": request_link(plan_runtime.plan if plan_runtime else None, data,
                                         read.get("meter_mm") or settings.get("meter_mm"), settings.get("sewered"),
                                         read.get("provider")),
        }
        if call.data.get("enter"):
            if "start" not in read or "end" not in read:
                raise ServiceValidationError(translation_domain=DOMAIN, translation_key="bad_water_bill",
                                             translation_placeholders={"detail": "the bill's period couldn't be read"})
            out["entered"] = _enter_water(water_runtime, read)
        return out

    hass.services.async_register(
        DOMAIN, SERVICE_READ_WATER_BILL, _read_water_bill, supports_response=SupportsResponse.ONLY,
        schema=vol.Schema({
            vol.Required("bill"): dict, vol.Optional("entity_id"): cv.entity_id,
            vol.Optional("enter", default=False): cv.boolean,
        }))

    # Set one of Active Tariff's totals (to match a bill)
    service.async_register_platform_entity_service(
        hass, DOMAIN, SERVICE_CALIBRATE, entity_domain=SENSOR_DOMAIN,
        schema={vol.Required(ATTR_VALUE): vol.Coerce(float)}, func=_calibrate,
    )
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Version 1 entries metered their own energy sensors; version 2 plan entries take them from Active tariff.

    The plan entry gets its kind and entity slug; its energy sensors stay in its options until Active tariff is
    created, which takes them from there (the first entry's, if several had them).
    """
    if entry.version == 1:
        plan = entry.options.get(CONF_PLAN, {})
        data = {**entry.data, CONF_KIND: KIND_PLAN, CONF_SLUG: wizard.entity_slug(plan)}
        hass.config_entries.async_update_entry(entry, data=data, version=2)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: TariffConfigEntry) -> bool:
    if entry.data.get(CONF_KIND) == KIND_ACTIVE:
        return await _async_setup_active(hass, entry)
    return await _async_setup_plan(hass, entry)


async def _async_setup_gas_plan(hass: HomeAssistant, entry: TariffConfigEntry, resolver: Any) -> bool:
    """A gas plan: its prices and bills come from the Gas Tariff's counts (on Active Tariff)."""
    entry.runtime_data = GasPlanRuntime(hass, entry, resolver)
    await hass.config_entries.async_forward_entry_setups(entry, GAS_PLAN_PLATFORMS)
    hub = active_entry(hass)
    if hub is None:
        # The first plan is gas: Active Tariff comes with it, holding the Gas Tariff
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT},
            data={**{k: v for k, v in entry.options.items() if k.startswith("gas_")},
                  CONF_GAS_ACTIVE_ENTRY: entry.entry_id}))
    elif not hub.options.get(CONF_GAS_ACTIVE_ENTRY):
        # The first gas plan with Active Tariff already there: it's the gas plan in use (Active Tariff reloads with
        # its Gas Tariff)
        hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_GAS_ACTIVE_ENTRY: entry.entry_id})
    elif (gas := getattr(getattr(hub, "runtime_data", None), "gas", None)) is not None:
        gas.async_changed()  # the plan in use (or one compared) is back
    return True


async def _async_setup_water_plan(hass: HomeAssistant, entry: TariffConfigEntry, resolver: Any) -> bool:
    """A water plan: its prices and bills come from the Water Tariff's counts and settings (on Active Tariff)."""
    entry.runtime_data = WaterPlanRuntime(hass, entry, resolver)
    await hass.config_entries.async_forward_entry_setups(entry, GAS_PLAN_PLATFORMS)  # sensors and the update check
    hub = active_entry(hass)
    if hub is None:
        # The first plan is water: Active Tariff comes with it, holding the Water Tariff
        hass.async_create_task(hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT},
            data={**{k: v for k, v in entry.options.items() if k.startswith("water_")},
                  CONF_WATER_ACTIVE_ENTRY: entry.entry_id}))
    elif not hub.options.get(CONF_WATER_ACTIVE_ENTRY):
        # The first water plan with Active Tariff already there: it's the water plan in use (Active Tariff reloads
        # with its Water Tariff)
        hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_WATER_ACTIVE_ENTRY: entry.entry_id})
    elif (water := getattr(getattr(hub, "runtime_data", None), "water", None)) is not None:
        water.async_changed()  # the plan in use is back
    return True


async def _async_setup_plan(hass: HomeAssistant, entry: TariffConfigEntry) -> bool:
    """Load the plan, count the grid energy toward its caps and add its entities."""
    try:
        # Validation and the resolver read time zone and holiday data from disk, so they run off the event loop.
        resolver = await hass.async_add_executor_job(check_plan, entry.options[CONF_PLAN])
    except PlanError as err:
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="invalid_plan",
            translation_placeholders={"detail": err.detail},
        ) from err
    if is_gas_plan(entry.options[CONF_PLAN]):
        return await _async_setup_gas_plan(hass, entry, resolver)
    if is_water_plan(entry.options[CONF_PLAN]):
        return await _async_setup_water_plan(hass, entry, resolver)

    hub = active_entry(hass)
    settings: dict[str, Any] = hub.options if hub else entry.options  # before Active tariff exists: v1 sensors
    sources = {STREAM_IMPORT: settings.get(CONF_IMPORT_SENSOR), STREAM_EXPORT: settings.get(CONF_EXPORT_SENSOR)}
    try:
        billing = BillingCycle.from_options(settings)
    except ValueError:  # an unfinished cycle (no start date): monthly on its day
        billing = BillingCycle(day=int(settings.get(CONF_BILLING_DAY, 1) or 1))
    load_sensors = {slot: settings.get(key) for slot, key in CONF_CL_SENSORS.items()}
    runtime = TariffRuntime(hass, entry, resolver, sources, billing, load_sensors, entry.options.get(CONF_CL_SLOTS))
    await runtime.async_start()
    entry.runtime_data = runtime

    @callback
    def _on_stop(_event: Event) -> None:
        hass.async_create_task(runtime.async_stop())

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_stop))
    _remove_retired_entities(hass, entry, runtime)
    await hass.config_entries.async_forward_entry_setups(entry, PLAN_PLATFORMS)
    await hass.async_add_executor_job(
        write_plan_files, hass.config.config_dir, {f"{entry.data[CONF_SLUG]}.json": dict(entry.options[CONF_PLAN])}
    )

    if hub is None:
        # The first plan: create Active tariff, with this plan in use (and any v1 energy sensors it had)
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN,
                context={"source": SOURCE_IMPORT},
                data={
                    CONF_ACTIVE_ENTRY: entry.entry_id,
                    # What the first plan was set up with (or, from version 1, its own sensors)
                    **{key: entry.options.get(key) for key in (
                        CONF_IMPORT_SENSOR, CONF_EXPORT_SENSOR, *CONF_CL_SENSORS.values(), CONF_BILLING_MODE,
                        CONF_BILLING_EVERY, CONF_BILLING_ANCHOR, CONF_POSTCODE)},
                    CONF_BILLING_DAY: entry.options.get(CONF_BILLING_DAY, 1),
                },
            )
        )
    elif isinstance(active := getattr(hub, "runtime_data", None), ActiveRuntime):
        if not active.electricity:
            # The first electricity plan on a gas-only Active Tariff: it reloads with its Electricity Tariff device,
            # this plan in use
            hass.config_entries.async_update_entry(
                hub, options={**hub.options, CONF_ACTIVE_ENTRY: hub.options.get(CONF_ACTIVE_ENTRY) or entry.entry_id})
            hass.async_create_task(hass.config_entries.async_reload(hub.entry_id))
        elif entry.options[CONF_PLAN].get("demand") and not active.demand_at_start:
            # The first plan with a demand charge: Active tariff's demand totals come with it
            hass.async_create_task(hass.config_entries.async_reload(hub.entry_id))
        elif active.active_entry_id == entry.entry_id:
            # The plan in use (re)loaded, perhaps after Active tariff started: follow it now
            active.async_follow()
    return True


def _remove_retired_entities(hass: HomeAssistant, entry: ConfigEntry, runtime: TariffRuntime) -> None:
    """Drop entities this version no longer makes (v1 meters, period and bill sensors; removed capped periods),
    and move the price sensors to the plan's entity IDs."""
    registry = er.async_get(hass)
    slug = entry.data[CONF_SLUG]
    keep = {f"{entry.entry_id}_{s}_price" for s in (STREAM_IMPORT, STREAM_EXPORT)}
    keep |= {f"{entry.entry_id}_controlled_load_{slot}_{kind}" for slot in runtime.loads
             for kind in ("price", "supply_charge")}
    keep |= {f"{entry.entry_id}_supply_charge"}
    keep |= {f"{entry.entry_id}_plan_update"}
    keep |= {
        f"{entry.entry_id}_{s}_{p.id}_used" for s in (STREAM_IMPORT, STREAM_EXPORT) for p in runtime.capped_periods(s)
    }
    keep |= {f"{entry.entry_id}_demand_{c.id}_peak" for c in runtime.demand_charges()}
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.unique_id not in keep:
            registry.async_remove(item.entity_id)
            continue
        if item.unique_id.endswith("_price"):
            stream = item.unique_id.removeprefix(f"{entry.entry_id}_").removesuffix("_price")
            wanted = f"sensor.{slug}_{stream}_price"
            if item.entity_id != wanted and registry.async_get(wanted) is None:
                registry.async_update_entity(item.entity_id, new_entity_id=wanted)


async def _async_setup_active(hass: HomeAssistant, entry: TariffConfigEntry) -> bool:
    runtime = ActiveRuntime(hass, entry)
    entry.runtime_data = runtime
    await runtime.async_start()
    if entry.options.get(CONF_GAS_SENSOR) or entry.options.get(CONF_GAS_ACTIVE_ENTRY):
        # The Gas Tariff: its own device on Active Tariff (maintainer 2026-12-11: one entry, a device per fuel)
        runtime.gas = GasRuntime(hass, entry)
        await runtime.gas.async_start()
        runtime.gas_at_start = {k: v for k, v in entry.options.items() if k.startswith("gas_")}
    if entry.options.get(CONF_WATER_SENSOR) or entry.options.get(CONF_WATER_ACTIVE_ENTRY):
        # The Water Tariff: its own device on Active Tariff, as gas's
        runtime.water = WaterRuntime(hass, entry)
        await runtime.water.async_start()
    runtime.water_at_start = {k: v for k, v in entry.options.items() if k.startswith("water_")}

    @callback
    def _on_stop(_event: Event) -> None:
        hass.async_create_task(runtime.async_stop())

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _on_stop))
    entry.async_on_unload(entry.add_update_listener(_async_active_updated))
    await hass.config_entries.async_forward_entry_setups(entry, ACTIVE_PLATFORMS)
    if entry.data.get(DATA_BACKFILL):
        # Just set up with the first plan: start with the bill period so far, from the statistics
        hass.config_entries.async_update_entry(entry, data={k: v for k, v in entry.data.items() if k != DATA_BACKFILL})
        hass.async_create_task(async_backfill_quietly(hass, entry))
    return True


async def _async_active_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Active tariff's options changed. A new plan in use needs nothing more (the runtime follows it); new
    energy sensors or billing day reload every plan entry, which counts them."""
    runtime: ActiveRuntime = entry.runtime_data
    gas_now = {k: v for k, v in entry.options.items() if k.startswith("gas_")}
    water_now = {k: v for k, v in entry.options.items() if k.startswith("water_")}
    if water_now != getattr(runtime, "water_at_start", {}):
        # Water settings or its plan in use changed: Active Tariff reloads with its Water Tariff
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        return
    if gas_now != getattr(runtime, "gas_at_start", {}):
        # Gas settings, its plan in use or bills changed: Active Tariff reloads with its Gas Tariff
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        return
    settings = runtime.current_settings()
    if settings != runtime.settings:
        runtime.settings = settings
        for plan in plan_entries(hass):
            if plan.state is ConfigEntryState.LOADED:
                hass.async_create_task(hass.config_entries.async_reload(plan.entry_id))
    runtime.async_schedule_switch()  # a switch set, changed or cancelled in the options
    if runtime.load_slots_set() != runtime.loads_at_start:
        # A controlled-load sensor set or cleared: Active tariff's own controlled-load entities come or go
        hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
        return
    runtime.async_follow()


async def async_unload_entry(hass: HomeAssistant, entry: TariffConfigEntry) -> bool:
    kind = entry.data.get(CONF_KIND, KIND_PLAN)
    gas_plan = kind == KIND_PLAN and isinstance(getattr(entry, "runtime_data", None), (GasPlanRuntime, WaterPlanRuntime))
    platforms = ACTIVE_PLATFORMS if kind == KIND_ACTIVE else GAS_PLAN_PLATFORMS if gas_plan else PLAN_PLATFORMS
    unloaded = await hass.config_entries.async_unload_platforms(entry, platforms)
    if unloaded and gas_plan:
        return unloaded
    if unloaded:
        if kind == KIND_ACTIVE and entry.runtime_data.gas is not None:
            await entry.runtime_data.gas.async_stop()
        if kind == KIND_ACTIVE and entry.runtime_data.water is not None:
            await entry.runtime_data.water.async_stop()
        await entry.runtime_data.async_stop()
        if kind == KIND_PLAN and (hub := active_entry(hass)) and hub.state is ConfigEntryState.LOADED:
            hub.runtime_data.async_follow()  # its sensors go unavailable until the plan is back
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """A plan removed: delete its plan file; if it was in use, Active tariff shows no plan (never picks another).
    Active tariff removed: its totals go with it."""
    if entry.data.get(CONF_KIND) == KIND_ACTIVE:
        return
    if slug := entry.data.get(CONF_SLUG):
        await hass.async_add_executor_job(write_plan_files, hass.config.config_dir, {f"{slug}.json": None})
    hub = active_entry(hass)
    if hub and hub.options.get(CONF_SWITCH_TO) == entry.entry_id:
        # A switch was scheduled to this plan: it can't happen now
        if hub.state is ConfigEntryState.LOADED:
            hub.runtime_data.async_switch_missing()
        else:
            hass.config_entries.async_update_entry(
                hub, options={**hub.options, CONF_SWITCH_TO: None, CONF_SWITCH_AT: None})
    if hub and hub.options.get(CONF_WATER_ACTIVE_ENTRY) == entry.entry_id:
        # The water plan in use removed: the Water Tariff shows no plan (never picks another)
        hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_WATER_ACTIVE_ENTRY: None})
    if hub and hub.options.get(CONF_GAS_ACTIVE_ENTRY) == entry.entry_id:
        # The gas plan in use removed: the Gas Tariff shows no plan (never picks another)
        hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_GAS_ACTIVE_ENTRY: None})
    if hub and hub.options.get(CONF_ACTIVE_ENTRY) == entry.entry_id:
        if hub.state is ConfigEntryState.LOADED:
            hub.runtime_data.async_set_active(None)
        else:
            hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_ACTIVE_ENTRY: None})


__all__ = ["ACTIVE_UNIQUE_ID", "TariffConfigEntry", "active_entry"]
