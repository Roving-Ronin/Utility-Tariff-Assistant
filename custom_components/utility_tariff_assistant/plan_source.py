"""Loading and checking plan files from the library, a path or pasted text."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    BUILT_PLANS_DIR,
    LIBRARY_BASE_URL,
    LIBRARY_FUELS,
    LIBRARY_HEATING_VALUES,
    FUEL_ELECTRICITY,
    LIBRARY_MANIFESTS,
    LIBRARY_PLAN_IDS_BY_FUEL,
    LIBRARY_POSTCODES_BY_FUEL,
    LIBRARY_METERS,
    LIBRARY_RETAILERS,
    LIBRARY_RETIRED,
    POSTCODE_POINTS_FILE,
)
from .engine import Resolver, load_plan, validate_plan
from .engine import postcodes
from .engine.plan_ids import plan_id_key

TIMEOUT = aiohttp.ClientTimeout(total=20)


class PlanError(Exception):
    """A plan could not be fetched, read or validated. `key` is a flow error key."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(detail or key)
        self.key = key
        self.detail = detail


async def _fetch_json(hass: HomeAssistant, path: str) -> Any:
    session = async_get_clientsession(hass)
    try:
        async with session.get(LIBRARY_BASE_URL + path, timeout=TIMEOUT) as resp:
            resp.raise_for_status()
            return json.loads(await resp.text())
    except (aiohttp.ClientError, TimeoutError) as err:
        raise PlanError("cannot_connect", str(err)) from err
    except json.JSONDecodeError as err:
        raise PlanError("invalid_json", str(err)) from err


async def async_fetch_manifest(hass: HomeAssistant, fuel: str = FUEL_ELECTRICITY) -> list[dict[str, Any]]:
    """The library index's parts for a fuel: one per country, state and customer type, with its distributors."""
    manifest = await _fetch_json(hass, LIBRARY_MANIFESTS[fuel])
    parts = manifest.get("parts") if isinstance(manifest, dict) else None
    if not isinstance(parts, list):
        raise PlanError("invalid_json", "index manifest has no parts")
    return [p for p in parts if isinstance(p, dict)]


async def async_fetch_index_part(hass: HomeAssistant, file: str) -> list[dict[str, Any]]:
    """One part of the library index (a state's plans for one customer type), by its manifest `file` path."""
    if not file.startswith("plans/index/") or ".." in file:
        raise PlanError("invalid_json", "not an index part")
    part = await _fetch_json(hass, file)
    plans = part.get("plans") if isinstance(part, dict) else None
    if not isinstance(plans, list):
        raise PlanError("invalid_json", "index part has no plan list")
    return plans


async def async_fetch_plan_ids(hass: HomeAssistant, plan_id: str, fuel: str = FUEL_ELECTRICITY) -> dict[str, list[dict[str, Any]]]:
    """The library's plan IDs that share a lookup key with `plan_id` (plan ID -> its index entries). {} when the
    library has no plan IDs starting that way (the file doesn't exist): only that file is downloaded."""
    key = plan_id_key(plan_id)
    if key is None or fuel not in LIBRARY_PLAN_IDS_BY_FUEL:  # water plans have no plan IDs
        return {}
    session = async_get_clientsession(hass)
    try:
        async with session.get(LIBRARY_BASE_URL + LIBRARY_PLAN_IDS_BY_FUEL[fuel].format(key=key), timeout=TIMEOUT) as resp:
            if resp.status == 404:
                return {}
            resp.raise_for_status()
            table = json.loads(await resp.text())
    except (aiohttp.ClientError, TimeoutError) as err:
        raise PlanError("cannot_connect", str(err)) from err
    except json.JSONDecodeError as err:
        raise PlanError("invalid_json", str(err)) from err
    rows = table.get("plans") if isinstance(table, dict) else None
    if not isinstance(rows, dict):
        raise PlanError("invalid_json", "plan ID lookup has no plan list")
    return {k: [e for e in v if isinstance(e, dict)] for k, v in rows.items() if isinstance(v, list)}


async def async_fetch_retired(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """Plans deleted from the library (file -> {"ended", "replaced_by"}), or {} when it can't be read."""
    try:
        table = await _fetch_json(hass, LIBRARY_RETIRED)
    except PlanError:
        return {}
    rows = table.get("plans") if isinstance(table, dict) else None
    return rows if isinstance(rows, dict) else {}


async def async_fetch_postcode_networks(
    hass: HomeAssistant, country: str = "AU", fuel: str = FUEL_ELECTRICITY
) -> dict[str, dict[str, int]]:
    """The library's postcode table for a country (postcode -> distributor -> current plan count), or {} when it
    can't be read: the flow then asks for the state instead. The whole table is fetched, so no postcode is sent."""
    try:
        table = await _fetch_json(hass, LIBRARY_POSTCODES_BY_FUEL[fuel].format(country=country))
    except PlanError:
        return {}
    if not isinstance(table, dict) or table.get("format") not in ("uta_postcodes", "eta_postcodes"):  # eta_: before the rename (2026-12-15)
        return {}
    rows = table.get("postcodes")
    return rows if isinstance(rows, dict) else {}


async def async_fetch_retailers(hass: HomeAssistant, country: str = "AU") -> list[dict[str, Any]]:
    """The library's retailer coverage for a country (each retailer's distributors and plan counts, facts from
    Energy Made Easy), or [] when it can't be read: Build a plan then asks for the retailer as text."""
    try:
        table = await _fetch_json(hass, LIBRARY_RETAILERS.format(country=country))
    except PlanError:
        return []
    if not isinstance(table, dict) or table.get("format") not in ("uta_retailers", "eta_retailers"):  # eta_: before the rename (2026-12-15)
        return []
    rows = table.get("retailers")
    return rows if isinstance(rows, list) else []


async def async_fetch_known_meters(hass: HomeAssistant) -> list[dict[str, Any]]:
    """The library's known systems' grid energy sensors (`plans/meters.json`), or [] when it can't be read."""
    try:
        table = await _fetch_json(hass, LIBRARY_METERS)
    except PlanError:
        return []
    if not isinstance(table, dict) or table.get("format") not in ("uta_known_meters", "eta_known_meters"):  # eta_: before the rename (2026-12-15)
        return []
    rows = table.get("systems")
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


async def async_fetch_heating_zones(hass: HomeAssistant) -> dict[str, dict[str, Any]]:
    """Victoria's gas heating value zones (zone number -> {"name", "household", "values": {date: MJ/m³}}) from the
    library's AEMO table, or {} when it can't be read: then bills, the setup's figures or typical values are used."""
    try:
        table = await _fetch_json(hass, LIBRARY_HEATING_VALUES)
    except PlanError:
        return {}
    if not isinstance(table, dict) or table.get("format") not in ("uta_heating_values", "eta_heating_values"):  # eta_: before the rename (2026-12-15)
        return {}
    zones = ((table.get("states") or {}).get("VIC") or {}).get("zones")
    return {str(k): v for k, v in zones.items() if isinstance(v, dict)} if isinstance(zones, dict) else {}


def _find_postcode(lat: float, lon: float) -> postcodes.Match | None:
    """Read the shipped table and look the point up (in the executor; not kept: it's only for setup)."""
    table = json.loads((Path(__file__).parent / POSTCODE_POINTS_FILE).read_text(encoding="utf-8"))
    return postcodes.find(table, lat, lon)


# A Home zone further than this from every postcode inside whose outline it isn't is no guess at all
# (never set: Home Assistant's default is Amsterdam)
GUESS_MAX_KM = 10.0


async def async_guess_postcode(hass: HomeAssistant) -> str | None:
    """The postcode Home Assistant's Home zone looks to be in, from the shipped ABS table: a suggestion the
    user confirms. Offline: the location never leaves Home Assistant. None outside Australia or when unsure."""
    if hass.config.country not in (None, "AU"):
        return None
    try:
        match = await hass.async_add_executor_job(_find_postcode, hass.config.latitude, hass.config.longitude)
    except (OSError, ValueError):
        return None
    if match is None or not (match.inside or match.km <= GUESS_MAX_KM):
        return None
    return match.postcode


# The library's own fields: who confirmed a plan, problems reported, the plan that replaced a withdrawn one
LIBRARY_ONLY_FIELDS = ("confirmations", "problems", "replaced_by", "excluded_postcodes")


async def async_fetch_library_plan(hass: HomeAssistant, file: str, keep_feedback: bool = False) -> dict[str, Any]:
    """A plan file from the library, by its index `file` path, without the library's own fields (unless asked)."""
    if not file.startswith("plans/") or ".." in file:
        raise PlanError("invalid_plan", "not a library path")
    plan = await _fetch_json(hass, file)
    if isinstance(plan, dict) and not keep_feedback:
        for key in LIBRARY_ONLY_FIELDS:  # the library's, not the entry's
            plan.pop(key, None)
    return plan


def parse_plan_text(text: str) -> dict[str, Any]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as err:
        raise PlanError("invalid_json", str(err)) from err
    if not isinstance(data, dict):
        raise PlanError("invalid_json", "top level must be an object")
    return data


def read_plan_file(config_dir: str, path: str) -> dict[str, Any]:
    """Read a plan file inside the config directory. Blocking: run in an executor."""
    base = Path(config_dir).resolve()
    target = (base / path).resolve()
    if base not in target.parents and target != base:
        raise PlanError("file_outside_config")
    try:
        text = target.read_text(encoding="utf-8")
    except OSError as err:
        raise PlanError("file_not_found", str(err)) from err
    return parse_plan_text(text)


def write_plan_file(config_dir: str, filename: str, plan: dict[str, Any]) -> str:
    """Save a plan under the config folder; returns its path relative to it. Blocking.

    An existing file of the same name is kept: the new one gets a -2, -3...
    suffix, so a built plan never overwrites another.
    """
    folder = Path(config_dir) / BUILT_PLANS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    stem, suffix = filename.rsplit(".", 1) if "." in filename else (filename, "json")
    target = folder / f"{stem}.{suffix}"
    n = 2
    while target.exists():
        target = folder / f"{stem}-{n}.{suffix}"
        n += 1
    try:
        target.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    except OSError as err:
        raise PlanError("file_write_failed", str(err)) from err
    return str(target.relative_to(Path(config_dir)))


def check_plan(data: dict[str, Any]) -> Resolver:
    """Validate a plan and build its resolver.

    Blocking (time zone and holiday data are read from disk): run in an
    executor.
    """
    result = validate_plan(data)
    if not result.ok:
        raise PlanError("invalid_plan", "; ".join(result.errors[:3]))
    if data.get("fuel", FUEL_ELECTRICITY) not in LIBRARY_FUELS:
        raise PlanError("invalid_plan", f"{data['fuel']} plans can't be used in Home Assistant yet")
    resolver = Resolver(load_plan(data))
    prewarm_holidays(resolver)
    return resolver


def prewarm_holidays(resolver: Resolver, year: int | None = None) -> None:
    """Load holiday calendars for `year` and the next. Blocking."""
    from datetime import date  # noqa: PLC0415

    year = year or date.today().year
    for plan in resolver.versions:
        for y in (year, year + 1):
            resolver.is_holiday(plan, date(y, 1, 1))
