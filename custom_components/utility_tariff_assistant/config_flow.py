"""Config and options flows: import a plan (library, build, paste, file); Active tariff's settings."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import voluptuous as vol
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from . import active_entry
from .active import plan_entries
from .const import (
    CONF_GAS_HEATING_ZONE,
    FUEL_ELECTRICITY,
    FUEL_GAS,
    LIBRARY_FUELS,
    CONF_GAS_ACTIVE_ENTRY,
    CONF_GAS_CORRECTION,
    CONF_GAS_HEATING_VALUE,
    CONF_GAS_SENSOR,
    CONF_WATER_ACTIVE_ENTRY,
    CONF_WATER_BILL_INCLUDES,
    DEFAULT_WATER_BILL_INCLUDES,
    WATER_BILL_INCLUDES,
    CONF_WATER_FIGURES,
    CONF_WATER_FIXED_BILLING,
    CONF_WATER_METER_MM,
    CONF_WATER_SENSOR,
    CONF_WATER_SEWERED,
    CONF_WATER_SKIP,
    FUEL_WATER,
    ACTIVE_TITLE,
    ACTIVE_UNIQUE_ID,
    CONF_ACTIVE_ENTRY,
    CONF_KIND,
    CONF_SLUG,
    KIND_ACTIVE,
    KIND_PLAN,
    BILLING_MODES,
    CONF_BILLING_ANCHOR,
    CONF_BILLING_NEXT_READ,
    CONF_BILLING_DAY,
    CONF_BILLING_EVERY,
    CONF_BILLING_MODE,
    CONF_CL_SENSORS,
    CONF_CL_SLOTS,
    CONF_SWITCH_AT,
    CONF_SWITCH_TO,
    DATA_BACKFILL,
    CONF_EXPORT_SENSOR,
    CONF_IMPORT_SENSOR,
    CONF_LIBRARY_FILE,
    CONF_PLAN,
    CONF_PLAN_JSON,
    CONF_PLAN_PATH,
    CONF_PLAN_SOURCE,
    CONF_POSTCODE,
    CONF_SOURCE,
    DOMAIN,
    BUILT_PLANS_DIR,
    PLAN_BROWSER_URL,
    SOURCE_BUILD,
    SOURCE_FILE,
    SOURCE_LIBRARY,
    SOURCE_PASTE,
    SOURCES,
)
from .plan_source import (
    PlanError,
    async_fetch_heating_zones,
    async_fetch_index_part,
    async_fetch_manifest,
    async_fetch_library_plan,
    async_fetch_plan_ids,
    async_fetch_postcode_networks,
    async_fetch_retailers,
    async_guess_postcode,
    check_plan,
    parse_plan_text,
    read_plan_file,
    write_plan_file,
)
from . import wizard
from .engine import default_slots
from .engine import gas, water
from .gas_runtime import gas_plan_entries, is_gas_plan
from .water_runtime import is_water_plan, water_plan_entries
from .meters import ENERGY_DASHBOARD, async_dashboard_meter, async_detect
from .share import build_confirm_link, build_share_link, plan_title
from .wizard import (
    AFTER_CAP_RATE,
    COUNTRIES,
    CUSTOMER_TYPES,
    DEFAULT_CUSTOMER_TYPE,
    DAY_CHOICES,
    DEFAULT_COUNTRY,
    DEFAULT_REGION,
    DNSPS,
    REGIONS,
    TIER_RESETS,
    Draft,
    DraftPeriod,
)

SOURCE_SELECTOR = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=SOURCES, translation_key=CONF_SOURCE, mode=selector.SelectSelectorMode.LIST
    )
)
ENERGY_SENSOR = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.ENERGY)
)
BILLING_DAY = selector.NumberSelector(
    selector.NumberSelectorConfig(min=1, max=28, step=1, mode=selector.NumberSelectorMode.BOX)
)


BILLING_EVERY = selector.NumberSelector(
    selector.NumberSelectorConfig(min=7, max=100, step=1, mode=selector.NumberSelectorMode.BOX,
                                  unit_of_measurement="days")
)


def plan_load_slots(plan: dict[str, Any]) -> list[int]:
    """The control-load meters (1, 2) a plan's controlled loads match, by the number in their names."""
    loads = [(load["id"], load.get("name")) for load in plan.get("controlled_load") or []]
    return sorted({slot for slot in default_slots(loads).values() if slot})


def meters_schema(defaults: dict[str, Any], slots: Iterable[int] = (1, 2)) -> vol.Schema:
    """Active tariff's grid energy sensors and bill periods, with current values as suggestions. `slots`: the
    control-load sensor pickers to show (setup shows only those the first plan uses; maintainer 2026-12-09)."""

    def suggested(key: str) -> dict[str, Any]:
        value = defaults.get(key)
        return {"suggested_value": value} if value else {}

    return vol.Schema(
        {
            vol.Optional(CONF_IMPORT_SENSOR, description=suggested(CONF_IMPORT_SENSOR)): ENERGY_SENSOR,
            vol.Optional(CONF_EXPORT_SENSOR, description=suggested(CONF_EXPORT_SENSOR)): ENERGY_SENSOR,
            **{vol.Optional(CONF_CL_SENSORS[slot], description=suggested(CONF_CL_SENSORS[slot])): ENERGY_SENSOR
               for slot in slots},
            vol.Required(CONF_BILLING_MODE, default=defaults.get(CONF_BILLING_MODE) or "monthly"): _select(
                list(BILLING_MODES), CONF_BILLING_MODE),
            vol.Required(CONF_BILLING_DAY, default=defaults.get(CONF_BILLING_DAY, 1)): BILLING_DAY,
            vol.Required(CONF_BILLING_EVERY, default=defaults.get(CONF_BILLING_EVERY) or 28): BILLING_EVERY,
            vol.Optional(CONF_BILLING_ANCHOR, description=suggested(CONF_BILLING_ANCHOR)): selector.DateSelector(),
            vol.Optional(CONF_BILLING_NEXT_READ, description=suggested(CONF_BILLING_NEXT_READ)):
                selector.DateSelector(),
        }
    )


def clean_meters(user_input: dict[str, Any]) -> dict[str, Any]:
    """The form's sensors and bill periods as options; raises vol.Invalid("billing_anchor_required") for a cycle
    of days without its start date."""
    mode = user_input.get(CONF_BILLING_MODE) or "monthly"
    anchor = user_input.get(CONF_BILLING_ANCHOR) or None
    if mode == "days" and not anchor:
        raise vol.Invalid("billing_anchor_required")
    return {
        CONF_IMPORT_SENSOR: user_input.get(CONF_IMPORT_SENSOR) or None,
        CONF_EXPORT_SENSOR: user_input.get(CONF_EXPORT_SENSOR) or None,
        **{key: user_input.get(key) or None for key in CONF_CL_SENSORS.values()},
        CONF_BILLING_MODE: mode,
        CONF_BILLING_DAY: int(user_input[CONF_BILLING_DAY]),
        CONF_BILLING_EVERY: int(user_input.get(CONF_BILLING_EVERY) or 28),
        CONF_BILLING_ANCHOR: str(anchor) if anchor else None,
        CONF_BILLING_NEXT_READ: str(user_input[CONF_BILLING_NEXT_READ]) if user_input.get(CONF_BILLING_NEXT_READ) else None,
    }


GAS_METER = selector.EntitySelector(
    # A household gas meter (m³: device class gas) or an energy sensor already in MJ / kWh
    selector.EntitySelectorConfig(domain="sensor", device_class=[SensorDeviceClass.GAS, SensorDeviceClass.ENERGY])
)
HEATING_VALUE = selector.NumberSelector(selector.NumberSelectorConfig(
    min=30, max=45, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="MJ/m³"))
CORRECTION = selector.NumberSelector(selector.NumberSelectorConfig(
    min=0.8, max=1.2, step="any", mode=selector.NumberSelectorMode.BOX))


def heating_zone_options(zones: dict[str, dict[str, Any]]) -> list[selector.SelectOptionDict]:
    """Victoria's household heating value zones by name (AEMO's plant zones left out)."""
    rows = [(str(z.get("name") or k), k) for k, z in zones.items() if z.get("household", True)]
    return [selector.SelectOptionDict(value=k, label=name) for name, k in sorted(rows, key=lambda r: r[0].lower())]


def gas_schema(defaults: dict[str, Any], plans: list[selector.SelectOptionDict] | None = None,
               zones: list[selector.SelectOptionDict] | None = None) -> vol.Schema:
    """The Gas Tariff's meter, heat value and correction factor (until a bill's are entered), and gas's own bill
    periods (`gas_billing_*`, as electricity's). With `plans`: the gas plan in use too (Active Tariff's options)."""

    def suggested(key: str) -> dict[str, Any]:
        value = defaults.get(key)
        return {"suggested_value": value} if value else {}

    fields: dict[Any, Any] = {}
    if plans:
        current = defaults.get(CONF_GAS_ACTIVE_ENTRY)
        fields[vol.Optional(CONF_GAS_ACTIVE_ENTRY, description={"suggested_value": current} if current else {})] = (
            selector.SelectSelector(selector.SelectSelectorConfig(options=plans,
                                                                  mode=selector.SelectSelectorMode.DROPDOWN)))
    fields |= {
        vol.Optional(CONF_GAS_SENSOR, description=suggested(CONF_GAS_SENSOR)): GAS_METER,
        vol.Required(CONF_GAS_HEATING_VALUE, default=defaults.get(CONF_GAS_HEATING_VALUE) or gas.TYPICAL_HEATING_VALUE):
            HEATING_VALUE,
        vol.Required(CONF_GAS_CORRECTION, default=defaults.get(CONF_GAS_CORRECTION) or gas.TYPICAL_CORRECTION):
            CORRECTION,
    }
    if zones:  # Victoria: AEMO's daily values for days no bill covers (the table could be read)
        fields[vol.Optional(CONF_GAS_HEATING_ZONE, description=suggested(CONF_GAS_HEATING_ZONE))] = (
            selector.SelectSelector(selector.SelectSelectorConfig(options=zones,
                                                                  mode=selector.SelectSelectorMode.DROPDOWN)))
    fields |= {
        vol.Required("gas_billing_mode", default=defaults.get("gas_billing_mode") or "reads"): _select(
            list(BILLING_MODES), CONF_BILLING_MODE),
        vol.Required("gas_billing_day", default=defaults.get("gas_billing_day", 1)): BILLING_DAY,
        vol.Required("gas_billing_every", default=defaults.get("gas_billing_every") or 91): BILLING_EVERY,
        vol.Optional("gas_billing_anchor", description=suggested("gas_billing_anchor")): selector.DateSelector(),
        vol.Optional("gas_billing_next_read", description=suggested("gas_billing_next_read")): selector.DateSelector(),
    }
    return vol.Schema(fields)


def clean_gas(user_input: dict[str, Any]) -> dict[str, Any]:
    """The gas form as options; vol.Invalid("billing_anchor_required") for a cycle of days without a start date."""
    mode = user_input.get("gas_billing_mode") or "reads"
    anchor = user_input.get("gas_billing_anchor") or None
    if mode == "days" and not anchor:
        raise vol.Invalid("billing_anchor_required")
    out = {
        CONF_GAS_SENSOR: user_input.get(CONF_GAS_SENSOR) or None,
        CONF_GAS_HEATING_VALUE: float(user_input[CONF_GAS_HEATING_VALUE]),
        CONF_GAS_CORRECTION: float(user_input[CONF_GAS_CORRECTION]),
        CONF_GAS_HEATING_ZONE: user_input.get(CONF_GAS_HEATING_ZONE) or None,
        "gas_billing_mode": mode,
        "gas_billing_day": int(user_input.get("gas_billing_day") or 1),
        "gas_billing_every": int(user_input.get("gas_billing_every") or 91),
        "gas_billing_anchor": str(anchor) if anchor else None,
        "gas_billing_next_read": str(user_input["gas_billing_next_read"])
        if user_input.get("gas_billing_next_read") else None,
    }
    if CONF_GAS_ACTIVE_ENTRY in user_input:
        out[CONF_GAS_ACTIVE_ENTRY] = user_input[CONF_GAS_ACTIVE_ENTRY] or None
    return out


WATER_METER = selector.EntitySelector(
    # A water meter (device class water: L, kL, m³, gal...)
    selector.EntitySelectorConfig(domain="sensor", device_class=[SensorDeviceClass.WATER])
)
WATER_FIGURE_KEYS = ("water_figure_1", "water_figure_2", "water_figure_3")  # property-value charges, in plan order
UNIT_WORDS = {"per_day": "a day", "per_quarter": "a quarter", "per_year": "a year"}


def water_figure_charges(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The plan's charges set by property value (the user's own figure), at most three."""
    return [c for c in (plan or {}).get("charges") or () if c.get("property_value")][:len(WATER_FIGURE_KEYS)]


def water_optional_charges(plan: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The plan's charges only some homes pay (a stormwater area)."""
    return [c for c in (plan or {}).get("charges") or () if c.get("optional")]


def water_has_sewer(plan: dict[str, Any] | None) -> bool:
    plan = plan or {}
    return bool(plan.get("sewered_import") or plan.get("sewerage_usage")
                or any(c.get("kind") == "sewerage" for c in plan.get("charges") or ()))


def water_description(plan: dict[str, Any] | None) -> dict[str, str]:
    """Placeholders for the water form: the plan, and what each property-value field is for."""
    plan = plan or {}
    rows = [f"{n}: {c['name']}, {UNIT_WORDS.get(c.get('unit', 'per_day'), '')} (at least ${c['rate']:,.2f})"
            for n, c in enumerate(water_figure_charges(plan), start=1)]
    return {"plan": f"{plan.get('retailer', '')} - {plan.get('dnsp', '')}".strip(" -") or "-",
            "figures": "; ".join(rows) if rows else "none"}


def water_schema(defaults: dict[str, Any], plan: dict[str, Any] | None,
                 plans: list[selector.SelectOptionDict] | None = None) -> vol.Schema:
    """The Water Tariff's settings for a plan: the meter (optional), the home's meter size (a plan that prices
    sizes), sewer, optional charges that apply, property-value figures, how the notice bills fixed charges, and
    water's own bill periods (`water_billing_*`). With `plans`: the water plan in use too (Active Tariff's options)."""

    def suggested(key: str) -> dict[str, Any]:
        value = defaults.get(key)
        return {"suggested_value": value} if value else {}

    fields: dict[Any, Any] = {}
    if plans:
        current = defaults.get(CONF_WATER_ACTIVE_ENTRY)
        fields[vol.Optional(CONF_WATER_ACTIVE_ENTRY, description={"suggested_value": current} if current else {})] = (
            selector.SelectSelector(selector.SelectSelectorConfig(options=plans,
                                                                  mode=selector.SelectSelectorMode.DROPDOWN)))
    fields[vol.Optional(CONF_WATER_SENSOR, description=suggested(CONF_WATER_SENSOR))] = WATER_METER
    if sizes := water.meter_sizes(plan or {}):
        default = defaults.get(CONF_WATER_METER_MM) or (plan.get("meter_sizes") or {}).get("default", 20)
        fields[vol.Required(CONF_WATER_METER_MM, default=str(default if default in sizes else sizes[0]))] = _select(
            [selector.SelectOptionDict(value=str(mm), label=f"{mm} mm") for mm in sizes])
    if water_has_sewer(plan):
        fields[vol.Required(CONF_WATER_SEWERED, default=defaults.get(CONF_WATER_SEWERED, True) is not False)] = (
            selector.BooleanSelector())
    if optional := water_optional_charges(plan):
        skip = set(defaults.get(CONF_WATER_SKIP) or ())
        fields[vol.Optional("water_optional", default=[c["id"] for c in optional if c["id"] not in skip])] = _select(
            [selector.SelectOptionDict(value=c["id"], label=c["name"]) for c in optional], multiple=True)
    figures = defaults.get(CONF_WATER_FIGURES) or {}
    for key, charge in zip(WATER_FIGURE_KEYS, water_figure_charges(plan), strict=False):
        fields[vol.Required(key, default=float(figures.get(charge["id"], charge["rate"])))] = (
            selector.NumberSelector(selector.NumberSelectorConfig(min=0, max=100000, step="any",
                                                                  mode=selector.NumberSelectorMode.BOX,
                                                                  unit_of_measurement="$")))
    fields |= {
        vol.Required(CONF_WATER_FIXED_BILLING, default=defaults.get(CONF_WATER_FIXED_BILLING) or "daily"): _select(
            list(water.FIXED_BILLING), CONF_WATER_FIXED_BILLING),
        vol.Required(CONF_WATER_BILL_INCLUDES, default=defaults.get(CONF_WATER_BILL_INCLUDES)
                     or DEFAULT_WATER_BILL_INCLUDES): _select(list(WATER_BILL_INCLUDES), CONF_WATER_BILL_INCLUDES),
        vol.Required("water_billing_mode", default=defaults.get("water_billing_mode") or "reads"): _select(
            list(BILLING_MODES), CONF_BILLING_MODE),
        vol.Required("water_billing_day", default=defaults.get("water_billing_day", 1)): BILLING_DAY,
        vol.Required("water_billing_every", default=defaults.get("water_billing_every") or 91): BILLING_EVERY,
        vol.Optional("water_billing_anchor", description=suggested("water_billing_anchor")): selector.DateSelector(),
        vol.Optional("water_billing_next_read", description=suggested("water_billing_next_read")):
            selector.DateSelector(),
    }
    return vol.Schema(fields)


def clean_water(user_input: dict[str, Any], plan: dict[str, Any] | None) -> dict[str, Any]:
    """The water form as options; vol.Invalid("billing_anchor_required") for a cycle of days without a start date."""
    mode = user_input.get("water_billing_mode") or "reads"
    anchor = user_input.get("water_billing_anchor") or None
    if mode == "days" and not anchor:
        raise vol.Invalid("billing_anchor_required")
    chosen = set(user_input.get("water_optional") or ())
    out = {
        CONF_WATER_SENSOR: user_input.get(CONF_WATER_SENSOR) or None,
        CONF_WATER_METER_MM: int(user_input[CONF_WATER_METER_MM]) if user_input.get(CONF_WATER_METER_MM) else None,
        CONF_WATER_SEWERED: user_input.get(CONF_WATER_SEWERED, True) is not False,
        CONF_WATER_SKIP: [c["id"] for c in water_optional_charges(plan) if c["id"] not in chosen],
        CONF_WATER_FIGURES: {c["id"]: float(user_input[key])
                             for key, c in zip(WATER_FIGURE_KEYS, water_figure_charges(plan), strict=False)
                             if user_input.get(key) is not None},
        CONF_WATER_FIXED_BILLING: user_input.get(CONF_WATER_FIXED_BILLING) or "daily",
        CONF_WATER_BILL_INCLUDES: user_input.get(CONF_WATER_BILL_INCLUDES) if user_input.get(CONF_WATER_BILL_INCLUDES)
        in WATER_BILL_INCLUDES else DEFAULT_WATER_BILL_INCLUDES,
        "water_billing_mode": mode,
        "water_billing_day": int(user_input.get("water_billing_day") or 1),
        "water_billing_every": int(user_input.get("water_billing_every") or 91),
        "water_billing_anchor": str(anchor) if anchor else None,
        "water_billing_next_read": str(user_input["water_billing_next_read"])
        if user_input.get("water_billing_next_read") else None,
    }
    if CONF_WATER_ACTIVE_ENTRY in user_input:
        out[CONF_WATER_ACTIVE_ENTRY] = user_input[CONF_WATER_ACTIVE_ENTRY] or None
    return out


async def _dashboard_default(hass: Any, user_input: dict[str, Any] | None, current: dict[str, Any], key: str,
                             kind: str) -> tuple[dict[str, Any], str]:
    """The form's values, with the Energy dashboard's water or gas meter suggested when none is set yet; and where the
    suggestion came from ("—" for none), for the form's description."""
    if user_input is not None:
        return user_input, "—"
    if current.get(key):
        return current, "—"
    if meter := await async_dashboard_meter(hass, kind):
        return {**current, key: meter}, ENERGY_DASHBOARD
    return current, "—"


NONE_DNSP = "__none__"
NO_SWITCH = "__none__"
TOU = "tou"
FLAT = "flat"
DEFAULT_NAMES = {"import": ("Anytime", "Shoulder"), "export": ("Feed-in", "Standard FiT")}

RATE = selector.NumberSelector(
    selector.NumberSelectorConfig(min=-5, max=10, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="$/kWh")
)
KWH = selector.NumberSelector(
    selector.NumberSelectorConfig(min=0, max=100000, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="kWh")
)
TEXT = selector.TextSelector()
CONF_PLAN_ID = "plan_id"  # the library step's optional plan ID search (form only, never stored)
POSTCODE = selector.TextSelector(selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT))
TIME = selector.TimeSelector()


def _select(options: list[str] | list[selector.SelectOptionDict], key: str | None = None, *, custom: bool = False, multiple: bool = False, boxes: bool = False) -> selector.SelectSelector:
    config = selector.SelectSelectorConfig(
        options=options,
        custom_value=custom,
        multiple=multiple,
        mode=selector.SelectSelectorMode.LIST if boxes else selector.SelectSelectorMode.DROPDOWN,
    )
    if key:
        config["translation_key"] = key
    return selector.SelectSelector(config)


def _opts(values: list[str]) -> list[selector.SelectOptionDict]:
    return [selector.SelectOptionDict(value=v, label=v) for v in values]


def postcode_field(current: str | None) -> dict[Any, Any]:
    """An optional postcode, suggested (not defaulted) so it can be cleared."""
    return {vol.Optional(CONF_POSTCODE, description={"suggested_value": current} if current else {}): POSTCODE}


class PlanSteps:
    """Plan source steps shared by the config and options flows.

    Library (country → state → DNSP → retailer → plan), build step by step,
    paste, or a file in the config folder.
    """

    _manifest: list[dict[str, Any]] | None = None  # the index's parts, all of them
    _parts: list[dict[str, Any]]  # parts for the chosen customer type with current plans
    _loaded: dict[str, list[dict[str, Any]]]  # index part file -> its current entries
    _postcode: str | None = None  # the postcode the user confirmed in this flow
    _networks: dict[str, dict[str, int]] | None = None  # the library's postcode table (for `_fuel`)
    _fuel: str = FUEL_ELECTRICITY  # which fuel's library the steps read
    _fixed_fuel: str | None = None  # replacing a plan: its own fuel only (options flow)
    _zones: list[str] | None = None  # gas: the pricing zones at the postcode, merged by `wizard.one_zone`
    _postcode_dnsps: dict[str, str] | None = None  # the distributors at that postcode -> their plans' state
    _id_match: wizard.PlanIdMatch | None = None  # what a plan ID typed on the library step found
    _types: list[str] = []  # the Plan type step's choice (electricity; none = every plan)
    _lib: dict[str, str]
    _entries: list[dict[str, Any]]
    _draft: Draft
    _modes: dict[str, str]

    async def _async_plan_ready(
        self, plan: dict[str, Any], source: dict[str, Any]
    ) -> ConfigFlowResult:
        raise NotImplementedError

    async def _async_check(
        self, plan: dict[str, Any], source: dict[str, Any], step_id: str, schema: vol.Schema
    ) -> ConfigFlowResult:
        try:
            await self.hass.async_add_executor_job(check_plan, plan)
        except PlanError as err:
            return self._plan_form(step_id, schema, err)
        return await self._async_plan_ready(plan, source)

    def _plan_form(
        self, step_id: str, schema: vol.Schema, err: PlanError | None = None, **placeholders: str
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema,
            errors={"base": err.key} if err else None,
            description_placeholders={"detail": err.detail if err else "", **placeholders},
        )

    def _go_to_source(self, source: str):
        return {
            SOURCE_LIBRARY: self.async_step_library,
            SOURCE_BUILD: self.async_step_build,
            SOURCE_PASTE: self.async_step_paste,
            SOURCE_FILE: self.async_step_file,
        }[source]()

    # ----- library: country → state → DNSP → retailer → plan -------------------

    async def _async_use_region(self, region: str) -> ConfigFlowResult | None:
        """Choose the state and load its part of the index (current plans only). An abort when it can't be read."""
        self._lib["region"] = region
        file = wizard.part_file(self._parts, self._lib["country"], region)
        if file is None:
            return self.async_abort(reason="library_no_plans")
        if file not in self._loaded:
            try:
                entries = await async_fetch_index_part(self.hass, file)
            except PlanError as err:
                return self.async_abort(reason="cannot_connect", description_placeholders={"detail": err.detail})
            self._loaded[file] = wizard.current(entries, dt_util.now().date().isoformat())
        self._entries = self._loaded[file]
        return None

    async def _async_load_manifest(self, fuel: str) -> ConfigFlowResult | None:
        """The fuel's index manifest (each fuel has its own). An abort when it can't be read."""
        if self._manifest is None or self._fuel != fuel:
            try:
                self._manifest = await async_fetch_manifest(self.hass, fuel)
            except PlanError as err:
                return self.async_abort(
                    reason="cannot_connect", description_placeholders={"detail": err.detail}
                )
            self._fuel, self._loaded, self._networks = fuel, {}, None
        if not self._manifest:
            return self.async_abort(reason="library_empty")
        return None

    async def async_step_library(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        fuel = (user_input or {}).get("fuel") or self._fixed_fuel or (self._fuel if user_input else FUEL_ELECTRICITY)
        if (abort := await self._async_load_manifest(fuel)) is not None:
            return abort
        self._lib = {}
        # Selector option keys must be lowercase: "au" in the form, "AU" in plans
        values = [c.lower() for c in wizard.part_countries(self._manifest)]
        errors: dict[str, str] = {}
        if user_input is not None:
            if str(user_input.get(CONF_PLAN_ID) or "").strip():
                result = await self._async_find_plan_id(user_input[CONF_PLAN_ID], user_input["customer_type"])
                if isinstance(result, str):
                    errors[CONF_PLAN_ID] = result
                else:
                    return result
            if not errors:
                return await self._async_browse_library(user_input)
        default = wizard.pick_default(values, DEFAULT_COUNTRY.lower())
        fuel_field = {} if self._fixed_fuel else {
            vol.Required("fuel", default=(user_input or {}).get("fuel", self._fuel)): _select(list(LIBRARY_FUELS), "fuel")
        }
        return self.async_show_form(
            step_id="library",
            data_schema=vol.Schema(
                {
                    **fuel_field,
                    vol.Required("customer_type", default=(user_input or {}).get(
                        "customer_type", DEFAULT_CUSTOMER_TYPE)): _select(list(CUSTOMER_TYPES), "customer_type"),
                    vol.Required("country", default=(user_input or {}).get("country", default)): _select(
                        values, "country"),
                    vol.Optional(CONF_PLAN_ID, description={"suggested_value": (user_input or {}).get(
                        CONF_PLAN_ID)}): TEXT,
                }
            ),
            errors=errors,
            description_placeholders={"browser_url": PLAN_BROWSER_URL},
        )

    async def _async_browse_library(self, user_input: dict[str, Any]) -> ConfigFlowResult:
        """No plan ID: on to the postcode (Australia) or state."""
        self._lib["country"] = user_input["country"].upper()
        # Later steps only offer what matches the customer type, and plans that haven't ended
        self._parts = wizard.current_parts(self._manifest or [], user_input["customer_type"],
                                           dt_util.now().date().isoformat())
        if not wizard.part_regions(self._parts, self._lib["country"]):
            return self.async_abort(reason="library_no_plans")
        self._postcode_dnsps = self._zones = None
        if self._lib["country"] == "AU":
            return await self.async_step_library_postcode()
        return await self.async_step_library_region()

    async def _async_find_plan_id(self, text: str, customer_type: str) -> ConfigFlowResult | str:
        """Look up a plan ID: one match goes straight to the plan, several to a choice, none is an error key."""
        try:
            lookup = await async_fetch_plan_ids(self.hass, text, self._fuel)
        except PlanError as err:
            return self.async_abort(reason="cannot_connect", description_placeholders={"detail": err.detail})
        match = wizard.find_plan_id(text, lookup, dt_util.now().date().isoformat(), customer_type)
        if match is None or not (match.exact or match.newer):
            return "plan_id_not_found"
        self._id_match = match
        if len(match.exact) == 1:
            return await self._async_library_file(match.exact[0]["file"])
        if match.exact:
            return await self.async_step_library_plan_id()
        return await self.async_step_library_plan_id_newer()

    async def async_step_library_plan_id(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Several plans with the plan ID typed (distributors, feed-in options)."""
        return await self._async_pick_id_match("library_plan_id", user_input)

    async def async_step_library_plan_id_newer(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The plan ID typed isn't in the library, but newer versions of it are (the bill is older than the plan)."""
        return await self._async_pick_id_match("library_plan_id_newer", user_input)

    async def _async_pick_id_match(self, step_id: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        match = self._id_match
        if match is None:  # only reached from _async_find_plan_id, which sets it
            return await self.async_step_library()
        entries = match.exact or match.newer
        options = [selector.SelectOptionDict(value=e["file"], label=wizard.plan_id_label(e)) for e in entries]
        schema = vol.Schema({vol.Required(CONF_LIBRARY_FILE, default=options[0]["value"]): _select(options)})
        placeholders = {"plan_id": match.plan_id}
        if user_input is None:
            return self._plan_form(step_id, schema, **placeholders)
        return await self._async_library_file(user_input[CONF_LIBRARY_FILE], step_id, schema, placeholders)

    async def _async_library_file(
        self, file: str, step_id: str | None = None, schema: vol.Schema | None = None,
        placeholders: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Fetch and check a library plan, then on to the review. A problem shows on `step_id`'s form, or aborts
        when the plan was chosen without one (a single plan ID match)."""
        try:
            plan = await async_fetch_library_plan(self.hass, file)
            await self.hass.async_add_executor_job(check_plan, plan)
        except PlanError as err:
            if step_id is None or schema is None:
                return self.async_abort(reason="cannot_connect", description_placeholders={"detail": err.detail})
            return self._plan_form(step_id, schema, err, **(placeholders or {}))
        return await self._async_plan_ready(plan, {CONF_SOURCE: SOURCE_LIBRARY, CONF_LIBRARY_FILE: file})

    def _saved_postcode(self) -> str | None:
        hub = active_entry(self.hass)
        return hub.options.get(CONF_POSTCODE) if hub else None

    def _remember_postcode(self, postcode: str) -> None:
        """Keep it on Active tariff, so later plans start there. Before Active tariff exists (the first plan),
        the config flow hands it over with the entry."""
        hub = active_entry(self.hass)
        if hub and hub.options.get(CONF_POSTCODE) != postcode:
            self.hass.config_entries.async_update_entry(hub, options={**hub.options, CONF_POSTCODE: postcode})

    async def async_step_library_postcode(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Your postcode (pre-filled from Active tariff or the Home zone) -> state and distributor. Blank: choose
        the state and distributor yourself."""
        errors: dict[str, str] = {}
        if user_input is not None:
            text = str(user_input.get(CONF_POSTCODE) or "").strip()
            if not text:
                self._postcode = None
                return await self.async_step_library_region()
            postcode = wizard.clean_postcode(text)
            if postcode is None:
                errors[CONF_POSTCODE] = "invalid_postcode"
            else:
                self._postcode = postcode
                self._remember_postcode(postcode)
                if self._networks is None:
                    self._networks = await async_fetch_postcode_networks(self.hass, self._lib["country"], self._fuel)
                found = wizard.postcode_networks(postcode, self._networks, self._parts, self._lib["country"])
                self._zones = None
                if self._fuel == FUEL_GAS and len(found) > 1 and len({region for _, region in found}) == 1:
                    # Gas pricing zones at one postcode (2580: Jemena - Capital Region inside Country): each
                    # retailer's plans from one zone, straight to the retailers
                    if (abort := await self._async_use_region(found[0][1])) is not None:
                        return abort
                    sizes = wizard.zone_sizes(self._networks, [dnsp for dnsp, _ in found])
                    self._zones = zones = sorted(sizes, key=lambda z: (sizes[z], z))  # smallest (most specific) first
                    self._entries = wizard.one_zone(wizard.sold_at(self._entries, postcode), zones, sizes)
                    return await self.async_step_library_retailer()
                if len(found) == 1:
                    dnsp, region = found[0]
                    if (abort := await self._async_use_region(region)) is not None:
                        return abort
                    self._lib["dnsp"] = dnsp
                    return await self.async_step_library_retailer()
                if found:  # a boundary postcode: just those, perhaps in two states (2620: NSW and ACT)
                    self._postcode_dnsps = dict(found)
                    self._lib["region"] = found[0][1]
                    return await self.async_step_library_dnsp()
                region = wizard.state_of(postcode)  # none known: the state's distributors
                if region not in wizard.part_regions(self._parts, self._lib["country"]):
                    return await self.async_step_library_region()  # no plans for that state yet: choose
                if (abort := await self._async_use_region(region)) is not None:
                    return abort
                return await self.async_step_library_dnsp()
        suggestion = self._postcode or self._saved_postcode() or await async_guess_postcode(self.hass)
        return self.async_show_form(
            step_id="library_postcode",
            data_schema=vol.Schema(postcode_field(suggestion)),
            errors=errors,
        )

    async def async_step_library_region(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        country = self._lib["country"]
        if user_input is not None:
            if (abort := await self._async_use_region(user_input["region"])) is not None:
                return abort
            return await self.async_step_library_dnsp()
        values = wizard.part_regions(self._parts, country)
        if not values:
            return self.async_abort(reason="library_no_plans")
        from_postcode = wizard.state_of(self._postcode) if self._postcode else None
        default = wizard.pick_default(values, from_postcode or DEFAULT_REGION.get(country))
        return self.async_show_form(
            step_id="library_region",
            data_schema=vol.Schema({vol.Required("region", default=default): _select(_opts(values))}),
            description_placeholders={"country": country},
        )

    async def async_step_library_dnsp(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            value = user_input["dnsp"]
            self._lib["dnsp"] = "" if value == NONE_DNSP else value
            if self._postcode_dnsps and value in self._postcode_dnsps:
                if (abort := await self._async_use_region(self._postcode_dnsps[value])) is not None:
                    return abort
            return await self.async_step_library_retailer()
        values = (list(self._postcode_dnsps) if self._postcode_dnsps
                  else wizard.dnsps(self._entries, self._lib["country"], self._lib["region"]))
        options = [
            selector.SelectOptionDict(value=v or NONE_DNSP, label=v or "-") for v in values
        ]
        return self.async_show_form(
            step_id="library_dnsp",
            data_schema=vol.Schema(
                {vol.Required("dnsp", default=options[0]["value"]): _select(options)}
            ),
            description_placeholders={
                "region": " / ".join(dict.fromkeys(self._postcode_dnsps.values())) if self._postcode_dnsps
                else self._lib["region"],
                "postcode": self._postcode or "-",
            },
        )

    async def async_step_library_retailer(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._lib["retailer"] = user_input["retailer"]
            self._types = []
            return await self.async_step_library_plan_type()
        sold = wizard.sold_at(self._entries, self._postcode)
        if "dnsp" in self._lib:
            values = wizard.retailers(sold, self._lib["country"], self._lib["region"], self._lib["dnsp"])
        else:  # gas zones merged: no distributor chosen
            values = wizard.retailers_in(sold, self._lib["country"], self._lib["region"])
        network = self._lib.get("dnsp") or " / ".join(self._zones or [])
        if not values:  # nothing sold at this postcode on that network yet
            return self.async_abort(
                reason="library_none_at_postcode",
                description_placeholders={"postcode": self._postcode or "", "dnsp": network},
            )
        return self.async_show_form(
            step_id="library_retailer",
            data_schema=vol.Schema({vol.Required("retailer", default=values[0]): _select(_opts(values))}),
            description_placeholders={"region": self._lib["region"], "dnsp": network or "-"},
        )

    def _retailer_plans(self) -> list[dict[str, Any]]:
        return wizard.filter_entries(wizard.sold_at(self._entries, self._postcode), **self._lib)

    async def async_step_library_plan_type(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Plan type (maintainer 2026-12-18), as the plan browser's filter: Single rate / Time of use / Demand /
        Controlled load, from the index's `plan_types`. Only the types the retailer's plans have; skipped when
        they're all the same kind (gas and water have none)."""
        plans = self._retailer_plans()
        present = wizard.types_present(plans)
        if len({tuple(e.get("plan_types") or ()) for e in plans}) < 2:
            return await self.async_step_library_plan()
        errors: dict[str, str] = {}
        if user_input is not None:
            wanted = [wizard.PLAN_TYPE_KEYS[key] for key in user_input.get("plan_types") or []]
            if wizard.of_types(plans, wanted):
                self._types = wanted
                return await self.async_step_library_plan()
            errors["plan_types"] = "library_no_plan_type"
        return self.async_show_form(
            step_id="library_plan_type",
            data_schema=vol.Schema({vol.Optional("plan_types", default=[]): _select(
                [key for key, name in wizard.PLAN_TYPE_KEYS.items() if name in present], "plan_type", multiple=True, boxes=True)}),
            errors=errors,
            description_placeholders={"retailer": self._lib["retailer"]},
        )

    async def async_step_library_plan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entries = wizard.plans_newest_first(wizard.of_types(self._retailer_plans(), self._types))
        options = [
            selector.SelectOptionDict(value=e["file"], label=wizard.plan_label(e)) for e in entries
        ]
        schema = vol.Schema(
            {vol.Required(CONF_LIBRARY_FILE, default=options[0]["value"]): _select(options)}
        )
        placeholders = {"retailer": self._lib["retailer"]}
        if user_input is None:
            return self._plan_form("library_plan", schema, **placeholders)
        return await self._async_library_file(user_input[CONF_LIBRARY_FILE], "library_plan", schema, placeholders)

    # ----- paste / file ---------------------------------------------------------

    async def async_step_paste(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        schema = vol.Schema(
            {vol.Required(CONF_PLAN_JSON): selector.TextSelector(selector.TextSelectorConfig(multiline=True))}
        )
        if user_input is None:
            return self._plan_form("paste", schema)
        try:
            plan = parse_plan_text(user_input[CONF_PLAN_JSON])
        except PlanError as err:
            return self._plan_form("paste", schema, err)
        return await self._async_check(plan, {CONF_SOURCE: SOURCE_PASTE}, "paste", schema)

    async def async_step_file(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        schema = vol.Schema({vol.Required(CONF_PLAN_PATH): TEXT})
        if user_input is None:
            return self._plan_form("file", schema)
        path = user_input[CONF_PLAN_PATH]
        try:
            plan = await self.hass.async_add_executor_job(
                read_plan_file, self.hass.config.config_dir, path
            )
        except PlanError as err:
            return self._plan_form("file", schema, err)
        return await self._async_check(
            plan, {CONF_SOURCE: SOURCE_FILE, CONF_PLAN_PATH: path}, "file", schema
        )

    # ----- build step by step ---------------------------------------------------

    async def async_step_build(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Country and state (the next step's DNSP list depends on them)."""
        if user_input is not None:
            self._draft = Draft(country=user_input["country"].upper(), region=user_input["region"])
            return await self.async_step_build_network()
        country = DEFAULT_COUNTRY
        return self.async_show_form(
            step_id="build",
            data_schema=vol.Schema(
                {
                    vol.Required("country", default=country.lower()): _select(
                        [c.lower() for c in COUNTRIES], "country"
                    ),
                    vol.Required("region", default=DEFAULT_REGION[country]): _select(
                        _opts(list(REGIONS[country]))
                    ),
                }
            ),
        )

    async def async_step_build_network(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The distributor and customer type first, so the next step can suggest the retailers selling there."""
        draft = self._draft
        if user_input is not None:
            draft.dnsp = user_input.get("dnsp", "")
            draft.customer_type = user_input["customer_type"]
            return await self.async_step_build_details()
        dnsps = list(DNSPS.get((draft.country, draft.region), ()))
        return self.async_show_form(
            step_id="build_network",
            data_schema=vol.Schema(
                {
                    vol.Optional("dnsp", description={"suggested_value": dnsps[0] if dnsps else None}): _select(
                        _opts(dnsps), custom=True
                    ),
                    vol.Required("customer_type", default=DEFAULT_CUSTOMER_TYPE): _select(
                        list(CUSTOMER_TYPES), "customer_type"
                    ),
                }
            ),
            description_placeholders={"region": draft.region},
        )

    async def async_step_build_details(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        draft = self._draft
        if user_input is not None:
            draft.retailer = user_input["retailer"]
            draft.plan = user_input["plan_name"]
            draft.plan_id = user_input.get("plan_id", "")
            draft.effective_from = user_input["effective_from"]
            draft.supply_charge = float(user_input["supply_charge"])
            self._modes = {"import": user_input["import_type"], "export": user_input["export_type"]}
            return await self._async_build_stream("import")
        today = dt_util.now().date().isoformat()
        # Retailers selling on that distributor (Energy Made Easy's coverage); typing any other name still works
        sellers = wizard.retailers_on(await async_fetch_retailers(self.hass, draft.country), draft.dnsp,
                                      draft.customer_type) if draft.dnsp else []
        return self.async_show_form(
            step_id="build_details",
            data_schema=vol.Schema(
                {
                    vol.Required("retailer"): _select(_opts(sellers), custom=True) if sellers else TEXT,
                    vol.Required("plan_name"): TEXT,
                    vol.Optional("plan_id"): TEXT,
                    vol.Required("effective_from", default=today): selector.DateSelector(),
                    vol.Required("supply_charge"): selector.NumberSelector(
                        selector.NumberSelectorConfig(
                            min=0, max=20, step="any", mode=selector.NumberSelectorMode.BOX, unit_of_measurement="$/day"
                        )
                    ),
                    vol.Required("import_type", default=TOU): _select([FLAT, TOU], "rate_type"),
                    vol.Required("export_type", default=FLAT): _select([FLAT, TOU], "rate_type"),
                }
            ),
            description_placeholders={"region": draft.region, "dnsp": draft.dnsp or "-"},
        )

    async def _async_build_stream(self, stream: str) -> ConfigFlowResult:
        step = "flat" if self._modes[stream] == FLAT else "default"
        return await getattr(self, f"async_step_build_{stream}_{step}")()

    def _cap_fields(self, stream: str, with_periods: bool) -> dict[Any, Any]:
        fields: dict[Any, Any] = {vol.Optional("cap_kwh"): KWH}
        if with_periods:
            choices = [selector.SelectOptionDict(value=AFTER_CAP_RATE, label="$")]
            choices += [
                selector.SelectOptionDict(value=pid, label=name)
                for pid, name in self._draft.streams[stream].choices()
            ]
            fields[vol.Optional("after_cap", default=AFTER_CAP_RATE)] = _select(choices)
        fields[vol.Optional("rate_after_cap")] = RATE
        fields[vol.Optional("cap_reset", default="day")] = _select(list(TIER_RESETS), "cap_reset")
        return fields

    @staticmethod
    def _cap_errors(user_input: dict[str, Any]) -> dict[str, str]:
        if not user_input.get("cap_kwh"):
            return {}
        after = user_input.get("after_cap", AFTER_CAP_RATE)
        if after == AFTER_CAP_RATE and user_input.get("rate_after_cap") is None:
            return {"rate_after_cap": "rate_after_cap_required"}
        return {}

    @staticmethod
    def _window_errors(user_input: dict[str, Any]) -> dict[str, str]:
        if user_input["days"] == "custom" and not user_input.get("custom_days"):
            return {"custom_days": "days_required"}
        if str(user_input["start"])[:5] == str(user_input["end"])[:5]:
            return {"end": "times_equal"}
        return {}

    def _period_from(self, user_input: dict[str, Any], default: bool) -> DraftPeriod:
        cap = user_input.get("cap_kwh") or None
        return DraftPeriod(
            name=user_input["name"].strip(),
            rate=float(user_input["rate"]),
            default=default,
            cap_kwh=float(cap) if cap else None,
            after_cap=user_input.get("after_cap", AFTER_CAP_RATE) if cap else None,
            rate_after_cap=user_input.get("rate_after_cap"),
            cap_reset=user_input.get("cap_reset", "day"),
        )

    async def _build_default(self, stream: str, flat: bool, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        """The default period: 'all the time' (flat) or 'all other times' (time of use)."""
        step_id = f"build_{stream}_{'flat' if flat else 'default'}"
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._cap_errors(user_input)
            if not errors:
                self._draft.streams[stream] = wizard.DraftStream()
                self._draft.streams[stream].add(self._period_from(user_input, default=True))
                if flat:
                    return await self._async_after_stream(stream)
                return await getattr(self, f"async_step_build_{stream}_period")()
        name = DEFAULT_NAMES[stream][0 if flat else 1]
        schema = vol.Schema(
            {
                vol.Required("name", default=name): TEXT,
                vol.Required("rate"): RATE,
                **self._cap_fields(stream, with_periods=False),
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    async def _build_period(self, stream: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        """A period with its first time window."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._window_errors(user_input) | self._cap_errors(user_input)
            if not errors:
                period = self._period_from(user_input, default=False)
                period.windows.append(
                    wizard.window(user_input["days"], user_input.get("custom_days"), user_input["start"], user_input["end"])
                )
                self._draft.streams[stream].add(period)
                return await getattr(self, f"async_step_build_{stream}_more")()
        schema = vol.Schema(
            {
                vol.Required("name"): TEXT,
                vol.Required("rate"): RATE,
                **self._window_fields(),
                **self._cap_fields(stream, with_periods=True),
            }
        )
        return self.async_show_form(
            step_id=f"build_{stream}_period",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
        )

    @staticmethod
    def _window_fields() -> dict[Any, Any]:
        return {
            vol.Required("days", default="all"): _select(list(DAY_CHOICES), "days"),
            vol.Optional("custom_days"): _select(list(wizard.DAY_NAMES), "day", multiple=True),
            vol.Required("start"): TIME,
            vol.Required("end"): TIME,
        }

    async def _build_window(self, stream: str, user_input: dict[str, Any] | None) -> ConfigFlowResult:
        """Another time window for the period entered last."""
        period = self._draft.streams[stream].periods[-1]
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = self._window_errors(user_input)
            if not errors:
                period.windows.append(
                    wizard.window(user_input["days"], user_input.get("custom_days"), user_input["start"], user_input["end"])
                )
                return await getattr(self, f"async_step_build_{stream}_more")()
        return self.async_show_form(
            step_id=f"build_{stream}_window",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(self._window_fields()), user_input or {}),
            errors=errors,
            description_placeholders={"period": period.name},
        )

    def _build_more(self, stream: str) -> ConfigFlowResult:
        stream_draft = self._draft.streams[stream]
        last = stream_draft.periods[-1]
        return self.async_show_menu(
            step_id=f"build_{stream}_more",
            menu_options=[f"build_{stream}_window", f"build_{stream}_period", f"build_{stream}_done"],
            description_placeholders={
                "period": last.name,
                "periods": ", ".join(p.name for p in stream_draft.periods),
            },
        )

    async def _async_after_stream(self, stream: str) -> ConfigFlowResult:
        if stream == "import":
            return await self._async_build_stream("export")
        return await self.async_step_build_review()

    # Thin per-stream wrappers: each step id needs its own method and strings.
    async def async_step_build_import_flat(self, user_input=None):
        return await self._build_default("import", True, user_input)

    async def async_step_build_import_default(self, user_input=None):
        return await self._build_default("import", False, user_input)

    async def async_step_build_import_period(self, user_input=None):
        return await self._build_period("import", user_input)

    async def async_step_build_import_window(self, user_input=None):
        return await self._build_window("import", user_input)

    async def async_step_build_import_more(self, user_input=None):
        return self._build_more("import")

    async def async_step_build_import_done(self, user_input=None):
        return await self._async_after_stream("import")

    async def async_step_build_export_flat(self, user_input=None):
        return await self._build_default("export", True, user_input)

    async def async_step_build_export_default(self, user_input=None):
        return await self._build_default("export", False, user_input)

    async def async_step_build_export_period(self, user_input=None):
        return await self._build_period("export", user_input)

    async def async_step_build_export_window(self, user_input=None):
        return await self._build_window("export", user_input)

    async def async_step_build_export_more(self, user_input=None):
        return self._build_more("export")

    async def async_step_build_export_done(self, user_input=None):
        return await self._async_after_stream("export")

    async def async_step_build_review(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the plan; save it to a file and use it, or start again."""
        plan = wizard.assemble_plan(self._draft, dt_util.now().date())
        filename = wizard.plan_filename(plan)
        schema = vol.Schema(
            {vol.Required("action", default="save"): _select(["save", "start_over"], "review_action")}
        )
        placeholders = {"summary": wizard.summary(plan), "file": f"{BUILT_PLANS_DIR}/{filename}"}
        if user_input is None:
            return self._plan_form("build_review", schema, **placeholders)
        if user_input["action"] == "start_over":
            return await self.async_step_build()
        try:
            await self.hass.async_add_executor_job(check_plan, plan)
            path = await self.hass.async_add_executor_job(
                write_plan_file, self.hass.config.config_dir, filename, plan
            )
        except PlanError as err:
            return self._plan_form("build_review", schema, err, **placeholders)
        return await self._async_plan_ready(plan, {CONF_SOURCE: SOURCE_BUILD, CONF_PLAN_PATH: path})


class EnergyTariffConfigFlow(PlanSteps, ConfigFlow, domain=DOMAIN):
    """Import a tariff plan. The first one also creates Active tariff (from `async_step_import`)."""

    VERSION = 2

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return await self._go_to_source(user_input[CONF_SOURCE])
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_SOURCE, default=SOURCE_LIBRARY): SOURCE_SELECTOR}),
        )

    _ready: tuple[dict[str, Any], dict[str, Any]] | None = None

    async def _async_plan_ready(
        self, plan: dict[str, Any], source: dict[str, Any]
    ) -> ConfigFlowResult:
        if is_water_plan(plan):
            hub = active_entry(self.hass)
            if hub is None or not hub.options.get(CONF_WATER_ACTIVE_ENTRY):
                # The first water plan: the home's settings for it (meter size, sewer...) and water's bill periods
                self._ready = (plan, source)
                return await self.async_step_water_meter()
            return self._create_plan_entry(plan, source, {})
        if is_gas_plan(plan):
            hub = active_entry(self.hass)
            if hub is None or not hub.options.get(CONF_GAS_SENSOR):
                # The first gas plan: ask for the gas meter and gas's bill periods (the Gas Tariff device)
                self._ready = (plan, source)
                return await self.async_step_gas_meter()
            return self._create_plan_entry(plan, source, {})
        if active_entry(self.hass) is None:
            # The first plan creates Active tariff: ask for the energy sensors now, so they aren't missed
            self._ready = (plan, source)
            return await self.async_step_meters()
        return self._create_plan_entry(plan, source, {})

    async def async_step_meters(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The grid (and any control load) energy sensors and bill periods, for Active tariff."""
        if self._ready is None:  # not reachable from the UI: only after a plan is chosen
            return self.async_abort(reason="unknown")
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                meters = clean_meters(user_input)
            except vol.Invalid:
                errors[CONF_BILLING_ANCHOR] = "billing_anchor_required"
            else:
                plan, source = self._ready
                return self._create_plan_entry(plan, source, meters)
        slots = plan_load_slots(self._ready[0])
        defaults = user_input
        found_from = "—"
        if defaults is None:
            # Suggest the grid sensors: the Energy dashboard's, else a known system's (maintainer 2026-12-09)
            found = await async_detect(self.hass)
            defaults = found.sensors if found else {}
            found_from = found.source if found else "—"
        return self.async_show_form(
            step_id="meters", data_schema=meters_schema(defaults, slots), errors=errors,
            description_placeholders={"found": found_from},
        )

    async def async_step_gas_meter(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The gas meter, heat value, correction factor and gas bill periods, for the Gas Tariff."""
        if self._ready is None:  # only after a gas plan is chosen
            return self.async_abort(reason="unknown")
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                settings = clean_gas(user_input)
            except vol.Invalid:
                errors["gas_billing_anchor"] = "billing_anchor_required"
            else:
                plan, source = self._ready
                if (hub := active_entry(self.hass)) is not None:
                    # Active Tariff is there (electricity): the gas settings go straight onto it
                    self.hass.config_entries.async_update_entry(hub, options={**hub.options, **settings})
                    return self._create_plan_entry(plan, source, {})
                return self._create_plan_entry(plan, source, settings)  # carried to Active Tariff
        zones = heating_zone_options(await async_fetch_heating_zones(self.hass))
        defaults, found = await self._dashboard_default(user_input, {}, CONF_GAS_SENSOR, "gas")
        return self.async_show_form(step_id="gas_meter", data_schema=gas_schema(defaults, zones=zones),
                                    errors=errors, description_placeholders={"found": found})

    async def _dashboard_default(self, user_input: dict[str, Any] | None, current: dict[str, Any], key: str,
                                 kind: str) -> tuple[dict[str, Any], str]:
        return await _dashboard_default(self.hass, user_input, current, key, kind)

    async def async_step_water_meter(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The home's water settings for the plan chosen, and water's bill periods, for the Water Tariff."""
        if self._ready is None:  # only after a water plan is chosen
            return self.async_abort(reason="unknown")
        plan, source = self._ready
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                settings = clean_water(user_input, plan)
            except vol.Invalid:
                errors["water_billing_anchor"] = "billing_anchor_required"
            else:
                if (hub := active_entry(self.hass)) is not None:
                    # Active Tariff is there: the water settings go straight onto it
                    self.hass.config_entries.async_update_entry(hub, options={**hub.options, **settings})
                    return self._create_plan_entry(plan, source, {})
                return self._create_plan_entry(plan, source, settings)  # carried to Active Tariff
        defaults, found = await self._dashboard_default(user_input, {}, CONF_WATER_SENSOR, "water")
        return self.async_show_form(step_id="water_meter", data_schema=water_schema(defaults, plan), errors=errors,
                                    description_placeholders={**water_description(plan), "found": found})

    def _create_plan_entry(
        self, plan: dict[str, Any], source: dict[str, Any], meters: dict[str, Any]
    ) -> ConfigFlowResult:
        # The first plan also carries what Active tariff starts with (its sensors, bill periods, postcode)
        options: dict[str, Any] = {CONF_PLAN: plan, CONF_PLAN_SOURCE: source, **meters}
        if self._postcode and active_entry(self.hass) is None:
            options[CONF_POSTCODE] = self._postcode
        return self.async_create_entry(
            title=wizard.display_name(plan),
            data={CONF_KIND: KIND_PLAN, CONF_SLUG: wizard.entity_slug(plan)},
            options=options,
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> ConfigFlowResult:
        """Active tariff, created by the first plan entry with that plan in use."""
        await self.async_set_unique_id(ACTIVE_UNIQUE_ID)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title=ACTIVE_TITLE,
            data={CONF_KIND: KIND_ACTIVE, DATA_BACKFILL: True},  # fill in the bill period so far once set up
            options={
                CONF_ACTIVE_ENTRY: import_data.get(CONF_ACTIVE_ENTRY),
                CONF_IMPORT_SENSOR: import_data.get(CONF_IMPORT_SENSOR) or None,
                CONF_EXPORT_SENSOR: import_data.get(CONF_EXPORT_SENSOR) or None,
                **{key: import_data.get(key) or None for key in CONF_CL_SENSORS.values()},
                CONF_BILLING_MODE: import_data.get(CONF_BILLING_MODE) or "monthly",
                CONF_BILLING_DAY: int(import_data.get(CONF_BILLING_DAY) or 1),
                CONF_BILLING_EVERY: int(import_data.get(CONF_BILLING_EVERY) or 28),
                CONF_BILLING_ANCHOR: import_data.get(CONF_BILLING_ANCHOR) or None,
                CONF_POSTCODE: import_data.get(CONF_POSTCODE) or None,
                # The first plan is gas or water: its plan in use and settings (the Gas or Water Tariff device)
                **{key: value for key, value in import_data.items() if key.startswith(("gas_", "water_"))},
            },
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> EnergyTariffOptionsFlow | ActiveTariffOptionsFlow:
        if config_entry.data.get(CONF_KIND) == KIND_ACTIVE:
            return ActiveTariffOptionsFlow()
        return EnergyTariffOptionsFlow()


class ActiveTariffOptionsFlow(OptionsFlow):
    """The plan in use, and the grid energy sensors every plan counts toward its caps."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        # A fuel each (maintainer 2026-12-11): Electricity (the plan in use, grid sensors, bill periods) and Gas;
        # water joins once the library has water plans
        # Until gas is used (a gas plan or meter), straight to electricity, as before; gas comes with the first gas
        # plan (its meter step)
        gas_used = bool(gas_plan_entries(self.hass) or self.config_entry.options.get(CONF_GAS_SENSOR))
        water_used = bool(water_plan_entries(self.hass) or self.config_entry.options.get(CONF_WATER_ACTIVE_ENTRY))
        menu = [step for step, used in (("active", bool(plan_entries(self.hass)) or not (gas_used or water_used)),
                                        ("gas", gas_used), ("water", water_used)) if used]
        if len(menu) == 1:
            return await getattr(self, f"async_step_{menu[0]}")()
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_water(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The Water Tariff: the water plan in use, meter, the home's settings for the plan and bill periods."""
        options = dict(self.config_entry.options)
        current = self.hass.config_entries.async_get_entry(options.get(CONF_WATER_ACTIVE_ENTRY) or "")
        plan = current.options.get(CONF_PLAN) if current else None
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                settings = clean_water({CONF_WATER_ACTIVE_ENTRY: None, **user_input}, plan)
            except vol.Invalid:
                errors["water_billing_anchor"] = "billing_anchor_required"
            else:
                return self.async_create_entry(data={**options, **settings})
        plans = [selector.SelectOptionDict(value=e.entry_id, label=e.title) for e in water_plan_entries(self.hass)]
        defaults, found = await _dashboard_default(self.hass, user_input, options, CONF_WATER_SENSOR, "water")
        return self.async_show_form(step_id="water", data_schema=water_schema(defaults, plan, plans or None),
                                    errors=errors, description_placeholders={**water_description(plan), "found": found})

    async def async_step_gas(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The Gas Tariff: the gas plan in use, meter, heat value, correction factor and bill periods."""
        options = dict(self.config_entry.options)
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                settings = clean_gas({CONF_GAS_ACTIVE_ENTRY: None, **user_input})
            except vol.Invalid:
                errors["gas_billing_anchor"] = "billing_anchor_required"
            else:
                return self.async_create_entry(data={**options, **settings})
        plans = [selector.SelectOptionDict(value=e.entry_id, label=e.title) for e in gas_plan_entries(self.hass)]
        zones = heating_zone_options(await async_fetch_heating_zones(self.hass))
        defaults, found = await _dashboard_default(self.hass, user_input, options, CONF_GAS_SENSOR, "gas")
        return self.async_show_form(step_id="gas", data_schema=gas_schema(defaults, plans or None, zones),
                                    errors=errors, description_placeholders={"found": found})

    async def async_step_active(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = dict(self.config_entry.options)
        plans = plan_entries(self.hass)
        errors: dict[str, str] = {}
        if user_input is not None:
            text = str(user_input.get(CONF_POSTCODE) or "").strip()
            postcode = wizard.clean_postcode(text) if text else None
            if text and postcode is None:
                errors[CONF_POSTCODE] = "invalid_postcode"
            try:
                meters = clean_meters(user_input)
            except vol.Invalid:
                errors[CONF_BILLING_ANCHOR] = "billing_anchor_required"
            switch = self._clean_switch(user_input, errors)
            if not errors:
                return self.async_create_entry(
                    data={**options, CONF_ACTIVE_ENTRY: user_input[CONF_ACTIVE_ENTRY], **meters,
                          CONF_POSTCODE: postcode, **switch}
                )
        choices = [selector.SelectOptionDict(value=e.entry_id, label=e.title) for e in plans]
        current = options.get(CONF_ACTIVE_ENTRY)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_ACTIVE_ENTRY, default=current if any(e.entry_id == current for e in plans) else vol.UNDEFINED
                ): selector.SelectSelector(
                    selector.SelectSelectorConfig(options=choices, mode=selector.SelectSelectorMode.DROPDOWN)
                ),
            }
        ).extend(meters_schema(options).schema).extend(postcode_field(options.get(CONF_POSTCODE)))
        schema = schema.extend(self._switch_fields(plans, options))
        return self.async_show_form(step_id="active", data_schema=schema, errors=errors)

    @staticmethod
    def _switch_fields(plans: list[ConfigEntry], options: dict[str, Any]) -> dict[Any, Any]:
        """A switch to another plan at a set time (a new retailer from a date): the plan and when."""
        choices = [selector.SelectOptionDict(value=NO_SWITCH, label="-")]
        choices += [selector.SelectOptionDict(value=e.entry_id, label=e.title) for e in plans]
        target = options.get(CONF_SWITCH_TO)
        when = dt_util.parse_datetime(options.get(CONF_SWITCH_AT) or "")
        local = dt_util.as_local(when).strftime("%Y-%m-%d %H:%M:%S") if when else None
        return {
            vol.Required(CONF_SWITCH_TO, default=target if any(e.entry_id == target for e in plans) else NO_SWITCH):
                _select(choices),
            vol.Optional(CONF_SWITCH_AT, description={"suggested_value": local} if local else {}):
                selector.DateTimeSelector(),
        }

    @staticmethod
    def _clean_switch(user_input: dict[str, Any], errors: dict[str, str]) -> dict[str, Any]:
        """The form's switch as options (both None: no switch), or an error."""
        target = user_input.get(CONF_SWITCH_TO) or NO_SWITCH
        if target == NO_SWITCH:
            return {CONF_SWITCH_TO: None, CONF_SWITCH_AT: None}
        when = dt_util.parse_datetime(str(user_input.get(CONF_SWITCH_AT) or ""))
        if when is None:
            errors[CONF_SWITCH_AT] = "switch_at_required"
            return {}
        if when.tzinfo is None:
            when = when.replace(tzinfo=dt_util.get_default_time_zone())
        if when <= dt_util.now():
            errors[CONF_SWITCH_AT] = "switch_in_past"
            return {}
        if target == user_input.get(CONF_ACTIVE_ENTRY):
            errors[CONF_SWITCH_TO] = "switch_same_plan"
            return {}
        return {CONF_SWITCH_TO: target, CONF_SWITCH_AT: dt_util.as_utc(when).isoformat()}


class EnergyTariffOptionsFlow(PlanSteps, OptionsFlowWithReload):
    """Replace the plan, share it with the library, or confirm a library plan matches the bill."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        options = self.config_entry.options
        # Water plans are shared through a water request (the plan submission form is for energy plans)
        menu = ["plan", "report"] if is_water_plan(options[CONF_PLAN]) else ["plan", "share"]
        if build_confirm_link(options[CONF_PLAN], options.get(CONF_PLAN_SOURCE)):
            menu.append("confirm")
        if self._plan_loads():
            menu.append("controlled_load")
        return self.async_show_menu(step_id="init", menu_options=menu)

    async def async_step_report(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A water plan: a link that pre-fills the plan browser's water request form with this plan's prices and the
        home's meter size and sewer (to confirm them, or correct them from the bill); nothing is sent from here."""
        from .water_bills import plan_figures, request_link  # noqa: PLC0415

        if user_input is not None:
            return self.async_abort(reason="share_done")
        plan = self.config_entry.options[CONF_PLAN]
        hub = active_entry(self.hass)
        water_runtime = getattr(getattr(hub, "runtime_data", None), "water", None)
        settings = water_runtime.plan_runtime.settings() if water_runtime and water_runtime.plan_runtime else {}
        url = request_link(plan, plan_figures(plan), settings.get("meter_mm"), settings.get("sewered"))
        return self.async_show_form(step_id="report", data_schema=vol.Schema({}),
                                    description_placeholders={"plan": plan_title(plan), "url": url})

    def _plan_loads(self) -> list[tuple[str, str | None]]:
        """The plan's controlled loads, `(id, name)`."""
        return [(load["id"], load.get("name")) for load in self.config_entry.options[CONF_PLAN].get("controlled_load") or []]

    async def async_step_controlled_load(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Which of your controlled-load meters (Active Tariff's controlled load 1 and 2 sensors) each of the plan's
        controlled loads is. Matched by the number in its name until changed here."""
        loads = self._plan_loads()
        options = self.config_entry.options
        if user_input is not None:
            slots = {load_id: int(user_input[load_id]) for load_id, _ in loads}
            taken = [slot for slot in slots.values() if slot]
            if len(taken) != len(set(taken)):
                return self._show_load_slots(loads, slots, {"base": "controlled_load_slot_twice"})
            return self.async_create_entry(data={**options, CONF_CL_SLOTS: slots})
        current = {**default_slots(loads), **(options.get(CONF_CL_SLOTS) or {})}
        return self._show_load_slots(loads, current, {})

    def _show_load_slots(
        self, loads: list[tuple[str, str | None]], current: dict[str, int], errors: dict[str, str]
    ) -> ConfigFlowResult:
        choices = _select(["0", "1", "2"], "controlled_load_slot")
        schema = vol.Schema(
            {vol.Required(load_id, default=str(current.get(load_id, 0))): choices for load_id, _ in loads}
        )
        names = ", ".join(f"{load_id}: {name or load_id}" for load_id, name in loads)
        return self.async_show_form(step_id="controlled_load", data_schema=schema, errors=errors,
                                    description_placeholders={"loads": names})

    async def async_step_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """A link to the fully filled "Confirm a plan" form for this library plan. Nothing is sent from Home
        Assistant: the user submits it from their own GitHub account."""
        if user_input is not None:
            return self.async_abort(reason="confirm_done")
        options = self.config_entry.options
        plan = options[CONF_PLAN]
        link = build_confirm_link(plan, options.get(CONF_PLAN_SOURCE))
        if link is None:
            return self.async_abort(reason="not_from_library")
        return self.async_show_form(
            step_id="confirm",
            data_schema=vol.Schema({}),
            description_placeholders={"plan": plan_title(plan)[len("[Plan] "):], "url": link},
        )

    async def async_step_share(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show a pre-filled link to the plan submission form on GitHub.

        Nothing is sent from Home Assistant: the user opens the link, checks
        the form and submits it from their own GitHub account.
        """
        if user_input is not None:
            return self.async_abort(reason="share_done")
        options = self.config_entry.options
        plan = options[CONF_PLAN]
        integration = await async_get_integration(self.hass, DOMAIN)
        link = build_share_link(plan, options.get(CONF_PLAN_SOURCE), str(integration.version))
        placeholders = {"plan": plan_title(plan), "url": link.url}
        if link.plan_in_link:
            return self.async_show_form(
                step_id="share", data_schema=vol.Schema({}), description_placeholders=placeholders
            )
        # Too long for a link: show the JSON to copy into the form by hand.
        return self.async_show_form(
            step_id="share_paste",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_PLAN_JSON, description={"suggested_value": link.plan_json}
                    ): selector.TextSelector(selector.TextSelectorConfig(multiline=True))
                }
            ),
            description_placeholders=placeholders,
        )

    async def async_step_share_paste(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return self.async_abort(reason="share_done")

    async def async_step_plan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        # A gas plan is replaced by a gas plan, an electricity plan by an electricity one: the library steps read
        # only that fuel's index
        current = self.config_entry.options[CONF_PLAN]
        self._fixed_fuel = FUEL_GAS if is_gas_plan(current) else FUEL_WATER if is_water_plan(current) else FUEL_ELECTRICITY
        if user_input is not None:
            return await self._go_to_source(user_input[CONF_SOURCE])
        current = self.config_entry.options.get(CONF_PLAN_SOURCE, {}).get(CONF_SOURCE, SOURCE_LIBRARY)
        return self.async_show_form(
            step_id="plan",
            data_schema=vol.Schema({vol.Required(CONF_SOURCE, default=current): SOURCE_SELECTOR}),
        )

    async def _async_plan_ready(
        self, plan: dict[str, Any], source: dict[str, Any]
    ) -> ConfigFlowResult:
        current = self.config_entry.options[CONF_PLAN]
        if is_gas_plan(plan) != is_gas_plan(current) or is_water_plan(plan) != is_water_plan(current):
            # A pasted or file plan of the other fuel: its meters, entities and device are another fuel's
            return self.async_abort(reason="wrong_fuel")
        return self.async_create_entry(
            data={**self.config_entry.options, CONF_PLAN: plan, CONF_PLAN_SOURCE: source}
        )
