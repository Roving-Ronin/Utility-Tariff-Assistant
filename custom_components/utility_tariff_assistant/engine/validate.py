"""Validation for ha_tariff_plan v1 files.

Runs without third-party packages so the integration can use it inside
Home Assistant. The JSON Schema in ../schema describes the same structure
for editors and CI; this module also checks the cross-field rules the
schema cannot express.

Errors block loading or merging a plan. Warnings are reported only.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .model import DAY_NAMES, DAY_SETS, FORMAT, FUELS, MINUTES_PER_DAY, TIER_LIMITS, Window, parse_hhmm

HHMM = re.compile(r"^\d{2}:\d{2}$")
ID_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789_")
SOURCE_TYPES = {"EME", "CDR", "retailer_factsheet", "bill", "manual"}
TREAT_AS = {"none", "saturday", "sunday"}
TIER_RESETS = {"day", "month", "bill"}
DEMAND_UNITS = {"per_kw_per_day", "per_kw_per_month"}
DEMAND_METHODS = {"max", "mean_of_top_n"}
DEMAND_OVER = {"month", "bill", "rolling_12_months"}
TOP_LEVEL_FIELDS = {
    "format", "version", "fuel", "unit", "country", "region", "dnsp", "retailer", "plan", "plan_id", "plan_ids", "excluded_postcodes",
    "customer_type", "feed_in_option", "effective_from", "effective_to", "source", "currency", "timezone",
    "holidays", "seasons", "supply_charge", "import", "export", "demand",
    "controlled_load", "needs_review", "confirmations", "problems", "replaced_by", "notes",
    # water plans only
    "charges", "sewered_import", "sewerage_usage", "meter_sizes",
}
WATER_ONLY_FIELDS = ("charges", "sewered_import", "sewerage_usage", "meter_sizes")
HIGH_RATE_WARNING = 2.0
# Per unit: a price above this is more likely a mistake (water is several dollars a kL)
HIGH_RATE_WARNINGS = {"kWh": HIGH_RATE_WARNING, "MJ": HIGH_RATE_WARNING, "kL": 15.0}
UNIT_OF_LIMIT = {"up_to_kwh": "kWh", "up_to_mj": "MJ", "up_to_kl": "kL"}
# Water's steps can reset each year (Perth: the first 150 kL of the bill year); its access charge per quarter or year
WATER_TIER_RESETS = {"day", "quarter", "year", "bill"}
WATER_CHARGE_KINDS = {"sewerage", "drainage", "other"}
WATER_BILLED_ON = {"water_bill", "rates_notice"}
WATER_SUPPLY_UNITS = {"per_day", "per_quarter", "per_year"}
STALE_DAYS = 365


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def error(self, path: str, message: str) -> None:
        self.errors.append(f"{path}: {message}")

    def warn(self, path: str, message: str) -> None:
        self.warnings.append(f"{path}: {message}")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_date(result: ValidationResult, path: str, value: Any) -> date | None:
    if not isinstance(value, str):
        result.error(path, "must be a YYYY-MM-DD string")
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        result.error(path, f"not a valid date: {value!r}")
        return None


def _check_id(result: ValidationResult, path: str, value: Any) -> bool:
    if not isinstance(value, str) or not value or not set(value) <= ID_CHARS:
        result.error(path, "must be lowercase letters, digits and underscores")
        return False
    return True


def _check_window(
    result: ValidationResult, path: str, data: Any, seasons: dict[str, Any]
) -> Window | None:
    if not isinstance(data, dict):
        result.error(path, "must be an object")
        return None
    unknown = set(data) - {"days", "start", "end", "all_day", "seasons"}
    if unknown:
        result.error(path, f"unknown fields {sorted(unknown)}")

    days = data.get("days")
    if isinstance(days, str):
        if days not in DAY_SETS:
            result.error(f"{path}.days", f"must be all, weekdays, weekends or a list, not {days!r}")
            return None
    elif isinstance(days, list) and days:
        bad = [d for d in days if d not in DAY_NAMES]
        if bad:
            result.error(f"{path}.days", f"unknown day names {bad}")
            return None
        if len(set(days)) != len(days):
            result.error(f"{path}.days", "repeats a day")
    else:
        result.error(f"{path}.days", "is required")
        return None

    for name in data.get("seasons") or ():
        if name not in seasons:
            result.error(f"{path}.seasons", f"season {name!r} is not defined in seasons")

    if data.get("all_day"):
        if data["all_day"] is not True:
            result.error(f"{path}.all_day", "must be true when present")
        if "start" in data or "end" in data:
            result.error(path, "all_day windows must not also have start/end")
            return None
    else:
        if "start" not in data or "end" not in data:
            result.error(path, "needs start and end, or all_day: true")
            return None
        try:
            if not all(isinstance(data[k], str) and HHMM.match(data[k]) for k in ("start", "end")):
                raise ValueError
            start = parse_hhmm(data["start"])
            end = parse_hhmm(data["end"])
        except (ValueError, AttributeError):
            result.error(path, f"start/end must be HH:MM, got {data.get('start')!r}-{data.get('end')!r}")
            return None
        if start == MINUTES_PER_DAY:
            result.error(f"{path}.start", "cannot be 24:00")
            return None
        if start == end % MINUTES_PER_DAY:
            result.error(path, f"{data['start']}-{data['end']} is ambiguous; use all_day: true")
            return None

    try:
        return Window.from_dict(data)
    except (ValueError, KeyError) as err:
        result.error(path, str(err))
        return None


def _check_tiers(result: ValidationResult, path: str, period: dict[str, Any], limit_key: str = "up_to_kwh") -> None:
    tiers = period.get("tiers")
    if not isinstance(tiers, list) or len(tiers) < 2:
        result.error(f"{path}.tiers", "needs at least two tiers (a capped tier and what follows it)")
        return
    previous = 0.0
    for index, tier in enumerate(tiers):
        tpath = f"{path}.tiers[{index}]"
        if not isinstance(tier, dict):
            result.error(tpath, "must be an object")
            continue
        unknown = set(tier) - {limit_key, "rate", "use_period"}
        if unknown:
            result.error(tpath, f"unknown fields {sorted(unknown)}")
        has_rate = "rate" in tier
        has_use = "use_period" in tier
        if has_rate == has_use:
            result.error(tpath, "needs exactly one of rate or use_period")
        if has_rate and not _is_number(tier["rate"]):
            result.error(f"{tpath}.rate", "must be a number")
        last = index == len(tiers) - 1
        if last:
            if limit_key in tier:
                result.error(tpath, f"the last tier must not have {limit_key}; it says what applies after the cap")
        else:
            limit = tier.get(limit_key)
            if not _is_number(limit) or limit <= 0:
                result.error(f"{tpath}.{limit_key}", "required, a number above 0, on every tier but the last")
            elif limit <= previous:
                result.error(f"{tpath}.{limit_key}", "must be larger than the previous tier's")
            else:
                previous = float(limit)
    reset = period.get("tier_reset", "day")
    resets = WATER_TIER_RESETS if limit_key == "up_to_kl" else TIER_RESETS
    if reset not in resets:
        result.error(f"{path}.tier_reset", f"must be one of {sorted(resets)}")


def _check_periods(
    result: ValidationResult,
    path: str,
    periods: Any,
    seasons: dict[str, Any],
    limit_key: str = "up_to_kwh",
) -> None:
    if not isinstance(periods, list) or not periods:
        result.error(path, "needs at least one period")
        return

    ids: dict[str, dict[str, Any]] = {}
    windows: dict[str, list[Window]] = {}
    defaults = []
    for index, period in enumerate(periods):
        ppath = f"{path}[{index}]"
        if not isinstance(period, dict):
            result.error(ppath, "must be an object")
            continue
        unknown = set(period) - {"id", "name", "rate", "tiers", "tier_reset", "windows", "default"}
        if unknown:
            result.error(ppath, f"unknown fields {sorted(unknown)}")
        pid = period.get("id")
        if _check_id(result, f"{ppath}.id", pid):
            if pid in ids:
                result.error(f"{ppath}.id", f"duplicate period id {pid!r}")
            ids[pid] = period
            ppath = f"{path}[{pid}]"
        if not isinstance(period.get("name"), str) or not period.get("name"):
            result.error(f"{ppath}.name", "is required")

        has_rate = "rate" in period
        has_tiers = "tiers" in period
        if has_rate == has_tiers:
            result.error(ppath, "needs exactly one of rate or tiers")
        if has_rate:
            if not _is_number(period["rate"]):
                result.error(f"{ppath}.rate", "must be a number")
            else:
                _rate_warnings(result, f"{ppath}.rate", period["rate"], UNIT_OF_LIMIT[limit_key])
        if has_tiers:
            _check_tiers(result, ppath, period, limit_key)
            for tindex, tier in enumerate(period.get("tiers") or ()):
                if isinstance(tier, dict) and _is_number(tier.get("rate")):
                    _rate_warnings(result, f"{ppath}.tiers[{tindex}].rate", tier["rate"], UNIT_OF_LIMIT[limit_key])

        is_default = period.get("default", False)
        if not isinstance(is_default, bool):
            result.error(f"{ppath}.default", "must be true or false")
        raw_windows = period.get("windows")
        if is_default:
            defaults.append(pid)
            if raw_windows:
                result.error(ppath, "the default period must not have windows; it covers all unclaimed time")
        else:
            if not isinstance(raw_windows, list) or not raw_windows:
                result.error(f"{ppath}.windows", "required on every period except the default")
            else:
                parsed = [
                    _check_window(result, f"{ppath}.windows[{w}]", window, seasons)
                    for w, window in enumerate(raw_windows)
                ]
                if isinstance(pid, str):
                    windows[pid] = [w for w in parsed if w is not None]

    if len(defaults) != 1:
        result.error(path, f"needs exactly one period with default: true, found {len(defaults)}")

    # use_period references and loops.
    for pid, period in ids.items():
        for tindex, tier in enumerate(period.get("tiers") or ()):
            if not isinstance(tier, dict) or "use_period" not in tier:
                continue
            target = tier["use_period"]
            if target not in ids:
                result.error(f"{path}[{pid}].tiers[{tindex}].use_period", f"no period {target!r} in this list")
    for start in ids:
        if _has_loop(start, ids):
            result.error(f"{path}[{start}]", "use_period references loop back to this period")

    _check_overlaps(result, path, windows, seasons)


def _has_loop(start: str, ids: dict[str, dict[str, Any]]) -> bool:
    stack = [(start, frozenset())]
    while stack:
        pid, seen = stack.pop()
        period = ids.get(pid)
        if period is None:
            continue
        for tier in period.get("tiers") or ():
            target = tier.get("use_period") if isinstance(tier, dict) else None
            if target is None:
                continue
            if target == start or target in seen:
                return True
            stack.append((target, seen | {pid}))
    return False


def _check_overlaps(
    result: ValidationResult,
    path: str,
    windows: dict[str, list[Window]],
    seasons: dict[str, Any],
) -> None:
    """Every minute of every day type and season maps to at most one period."""
    season_keys: list[str | None] = []
    for month in range(1, 13):
        name = next((n for n, months in seasons.items() if month in (months or ())), None)
        if name not in season_keys:
            season_keys.append(name)

    reported: set[tuple[str, str]] = set()
    for season in season_keys:
        for weekday in range(7):
            owner: list[str | None] = [None] * MINUTES_PER_DAY
            for pid, plist in windows.items():
                for window in plist:
                    if weekday not in window.days:
                        continue
                    if window.seasons is not None and season not in window.seasons:
                        continue
                    for lo, hi in window.segments():
                        for minute in range(lo, hi):
                            other = owner[minute]
                            if other is not None and other != pid:
                                pair = tuple(sorted((other, pid)))
                                if pair not in reported:
                                    reported.add(pair)
                                    when = (
                                        f"{DAY_NAMES[weekday]} {minute // 60:02d}:{minute % 60:02d}"
                                        + (f" ({season})" if season else "")
                                    )
                                    result.error(path, f"periods {pair[0]!r} and {pair[1]!r} overlap, first at {when}")
                            else:
                                owner[minute] = pid


def _rate_warnings(result: ValidationResult, path: str, rate: float, unit: str = "kWh") -> None:
    high = HIGH_RATE_WARNINGS.get(unit, HIGH_RATE_WARNING)
    if rate > high:
        result.warn(path, f"rate {rate} is above {high} per {unit}; check the units")
    elif rate < 0:
        result.warn(path, f"rate {rate} is negative; correct only if the plan really charges for export")


def _check_supply(result: ValidationResult, path: str, data: Any, units: frozenset[str] | set[str] = frozenset({"per_day"})) -> None:
    if not isinstance(data, dict):
        result.error(path, "must be an object with rate and unit")
        return
    if not _is_number(data.get("rate")) or data["rate"] < 0:
        result.error(f"{path}.rate", "must be a number of 0 or more")
    if data.get("unit") not in units:
        result.error(f"{path}.unit", "must be per_day" if units == {"per_day"} else f"must be one of {sorted(units)}")


def _check_fixed(result: ValidationResult, path: str, charge: Any, rate_and_unit: bool = True) -> None:
    """A water plan's fixed charge: rate and unit as the access charge, `days` for a quarter of a set length,
    where it's billed."""
    if rate_and_unit:
        _check_supply(result, path, charge, WATER_SUPPLY_UNITS)
    if not isinstance(charge, dict):
        return
    days = charge.get("days")
    if days is not None and (charge.get("unit") != "per_quarter" or not isinstance(days, int) or not 84 <= days <= 95):
        result.error(f"{path}.days", "only for per_quarter charges: the quarter's days (84-95)")
    if charge.get("billed_on", "water_bill") not in WATER_BILLED_ON:
        result.error(f"{path}.billed_on", f"must be one of {sorted(WATER_BILLED_ON)}")


def _check_water(result: ValidationResult, data: dict[str, Any], seasons: dict[str, Any]) -> None:
    """Water's own parts: other fixed charges, usage on sewer, meter sizes."""
    ids: set[str] = set()
    charges = data.get("charges", [])
    if not isinstance(charges, list):
        result.error("charges", "must be a list")
        charges = []
    for index, charge in enumerate(charges):
        cpath = f"charges[{index}]"
        if not isinstance(charge, dict):
            result.error(cpath, "must be an object")
            continue
        _check_id(result, f"{cpath}.id", charge.get("id"))
        if charge.get("id") in ids or charge.get("id") == "water_access":
            result.error(f"{cpath}.id", f"{charge.get('id')!r} is used twice")
        ids.add(charge.get("id"))
        if not isinstance(charge.get("name"), str) or not charge["name"].strip():
            result.error(f"{cpath}.name", "is required")
        if charge.get("kind") not in WATER_CHARGE_KINDS:
            result.error(f"{cpath}.kind", f"must be one of {sorted(WATER_CHARGE_KINDS)}")
        for flag in ("optional", "property_value"):
            if flag in charge and not isinstance(charge[flag], bool):
                result.error(f"{cpath}.{flag}", "must be true or false")
        _check_fixed(result, cpath, charge)
        unknown = set(charge) - {"id", "name", "kind", "rate", "unit", "days", "billed_on", "optional", "property_value"}
        if unknown:
            result.error(cpath, f"unknown fields {sorted(unknown)}")
    _check_fixed(result, "supply_charge", data.get("supply_charge"), rate_and_unit=False)
    if "sewered_import" in data:
        if "sewerage_usage" in data:
            result.error("sewered_import", "give sewered_import or sewerage_usage, not both")
        if not isinstance(data["sewered_import"], dict):
            result.error("sewered_import", "must be an object with periods")
        else:
            _check_periods(result, "sewered_import.periods", data["sewered_import"].get("periods"), seasons, "up_to_kl")
    if "sewerage_usage" in data:
        usage = data["sewerage_usage"]
        if not isinstance(usage, dict):
            result.error("sewerage_usage", "must be an object")
        else:
            factor = usage.get("discharge_factor", 1.0)
            if not _is_number(factor) or not 0 < factor <= 1:
                result.error("sewerage_usage.discharge_factor", "must be more than 0 and at most 1")
            if ("rate" in usage) == ("tiers" in usage):
                result.error("sewerage_usage", "needs a rate or tiers")
            if "tiers" in usage:
                _check_tiers(result, "sewerage_usage", usage, "up_to_kl")
            elif not _is_number(usage.get("rate")) or usage["rate"] < 0:
                result.error("sewerage_usage.rate", "must be a number of 0 or more")
    sizes = data.get("meter_sizes")
    if sizes is not None:
        rows = sizes.get("sizes") if isinstance(sizes, dict) else None
        if not isinstance(rows, list) or not rows:
            result.error("meter_sizes.sizes", "must be a non-empty list")
            return
        seen = [row.get("mm") for row in rows if isinstance(row, dict)]
        if seen != sorted(set(seen)) or not all(isinstance(mm, int) and 15 <= mm <= 300 for mm in seen):
            result.error("meter_sizes.sizes", "sizes (mm, 15-300) must be listed smallest first, once each")
        default = sizes.get("default", 20)
        for index, row in enumerate(rows):
            spath = f"meter_sizes.sizes[{index}]"
            if not isinstance(row, dict):
                result.error(spath, "must be an object")
                continue
            if "supply_charge" not in row:
                if row.get("mm") == default:
                    result.error(f"{spath}.supply_charge", "the default size needs its access charge")
            elif not _is_number(row.get("supply_charge")) or row["supply_charge"] < 0:
                result.error(f"{spath}.supply_charge", "must be a number of 0 or more (in the access charge's unit)")
            elif row.get("mm") == default and row["supply_charge"] != (data.get("supply_charge") or {}).get("rate"):
                result.error(f"{spath}.supply_charge", "the default size's must equal supply_charge.rate")
            for cid, rate in (row.get("charges") or {}).items():
                if cid not in ids:
                    result.error(f"{spath}.charges", f"{cid!r} isn't one of the plan's charges")
                elif not _is_number(rate) or rate < 0:
                    result.error(f"{spath}.charges.{cid}", "must be a number of 0 or more")
            if "tiers" in row:
                _check_tiers(result, spath, {**row, "tier_reset": data["import"]["periods"][0].get("tier_reset", "day")}
                             if isinstance(data.get("import"), dict) and data["import"].get("periods") else row, "up_to_kl")
            unknown = set(row) - {"mm", "supply_charge", "charges", "tiers"}
            if unknown:
                result.error(spath, f"unknown fields {sorted(unknown)}")
        if default not in seen:
            result.error("meter_sizes.default", f"{default}mm isn't one of the sizes")


def validate_plan(data: Any, today: date | None = None) -> ValidationResult:
    """Check a plan dict against the format and the cross-field rules."""
    result = ValidationResult()
    if not isinstance(data, dict):
        result.error("$", "plan must be a JSON object")
        return result

    # Top-level fields this version doesn't know are reported, not refused: the library gains information fields
    # (confirmations, problems) that older releases must still load. A change to how prices work bumps `version`,
    # which older releases do refuse. The library's JSON Schema check (CI) still rejects unknown fields.
    unknown = set(data) - TOP_LEVEL_FIELDS
    if unknown:
        result.warn("$", f"unknown fields {sorted(unknown)} (ignored)")
    if data.get("format") != FORMAT:
        result.error("format", f"must be {FORMAT!r}")
    fuel = data.get("fuel", "electricity")
    if fuel not in FUELS:
        result.error("fuel", f"must be one of {sorted(FUELS)}")
        fuel = "electricity"
    version, unit = FUELS[fuel]
    if data.get("version") != version:
        result.error("version", f"must be {version}" + (f" for {fuel} plans" if fuel != "electricity" else ""))
    if fuel != "electricity" and data.get("unit") != unit:
        result.error("unit", f"must be {unit!r} for {fuel} plans")
    limit_key = TIER_LIMITS[unit]

    for key in ("country", "region", "retailer", "plan", "currency", "timezone"):
        if not isinstance(data.get(key), str) or not data.get(key):
            result.error(key, "is required")
    country = data.get("country")
    if isinstance(country, str) and (len(country) != 2 or not country.isupper()):
        result.error("country", "must be a 2-letter ISO code such as AU")
    currency = data.get("currency")
    if isinstance(currency, str) and (len(currency) != 3 or not currency.isupper()):
        result.error("currency", "must be a 3-letter ISO code such as AUD")
    tz = data.get("timezone")
    if isinstance(tz, str) and tz:
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError):
            result.error("timezone", f"unknown time zone {tz!r}")

    ids = data.get("plan_ids")
    if ids is not None:
        # Sibling plans merged because they're priced the same (one per network tariff): every ID, `plan_id` first
        if (not isinstance(ids, list) or len(ids) < 2 or not all(isinstance(i, str) and i for i in ids)
                or len(set(ids)) != len(ids)):
            result.error("plan_ids", "must list two or more different plan IDs")
        elif ids[0] != data.get("plan_id"):
            result.error("plan_ids", "must start with plan_id")

    excluded = data.get("excluded_postcodes")
    if excluded is not None and (not isinstance(excluded, list) or not excluded
                                 or not all(isinstance(p, str) and len(p) == 4 and p.isdigit() for p in excluded)):
        result.error("excluded_postcodes", "must list 4-digit postcodes")

    start = _check_date(result, "effective_from", data.get("effective_from"))
    end = None
    if data.get("effective_to") is not None:
        end = _check_date(result, "effective_to", data["effective_to"])
    if start and end and end < start:
        result.error("effective_to", "is before effective_from")

    source = data.get("source")
    if not isinstance(source, dict):
        result.error("source", "is required")
    else:
        if source.get("type") not in SOURCE_TYPES:
            result.error("source.type", f"must be one of {sorted(SOURCE_TYPES)}")
        checked = _check_date(result, "source.checked", source.get("checked"))
        if checked and today and (today - checked).days > STALE_DAYS:
            result.warn("source.checked", f"last checked {checked}, more than 12 months ago")

    holidays = data.get("holidays") or {}
    if not isinstance(holidays, dict):
        result.error("holidays", "must be an object")
    elif holidays.get("treat_as", "none") not in TREAT_AS:
        result.error("holidays.treat_as", f"must be one of {sorted(TREAT_AS)}")

    seasons = data.get("seasons") or {}
    if not isinstance(seasons, dict):
        result.error("seasons", "must be an object of name -> month list")
        seasons = {}
    month_owner: dict[int, str] = {}
    for name, months in seasons.items():
        if not isinstance(months, list) or not months:
            result.error(f"seasons.{name}", "must be a non-empty list of months")
            continue
        for month in months:
            if not isinstance(month, int) or not 1 <= month <= 12:
                result.error(f"seasons.{name}", f"month {month!r} must be 1-12")
            elif month in month_owner:
                result.error(f"seasons.{name}", f"month {month} is already in season {month_owner[month]!r}")
            else:
                month_owner[month] = name

    _check_supply(result, "supply_charge", data.get("supply_charge"),
                  WATER_SUPPLY_UNITS if fuel == "water" else {"per_day"})
    if fuel == "water":
        _check_water(result, data, seasons)
    else:
        for key in WATER_ONLY_FIELDS:
            if key in data:
                result.error(key, f"only in water plans, not a {fuel} plan")

    # Gas and water: usage only (no feed-in, control loads or demand charges)
    streams = ("import", "export") if fuel == "electricity" else ("import",)
    if fuel != "electricity":
        for key in ("export", "controlled_load", "demand"):
            if data.get(key):
                result.error(key, f"not part of a {fuel} plan")
    for stream in streams:
        block = data.get(stream)
        if not isinstance(block, dict):
            result.error(stream, "is required")
            continue
        _check_periods(result, f"{stream}.periods", block.get("periods"), seasons, limit_key)

    for index, load in enumerate(data.get("controlled_load") or ()):
        lpath = f"controlled_load[{index}]"
        if not isinstance(load, dict):
            result.error(lpath, "must be an object")
            continue
        _check_id(result, f"{lpath}.id", load.get("id"))
        _check_supply(result, f"{lpath}.supply_charge", load.get("supply_charge"))
        _check_periods(result, f"{lpath}.periods", load.get("periods"), seasons)

    for index, charge in enumerate(data.get("demand") or ()):
        dpath = f"demand[{index}]"
        if not isinstance(charge, dict):
            result.error(dpath, "must be an object")
            continue
        _check_id(result, f"{dpath}.id", charge.get("id"))
        if not _is_number(charge.get("rate")) or charge["rate"] < 0:
            result.error(f"{dpath}.rate", "must be a number of 0 or more")
        if charge.get("unit") not in DEMAND_UNITS:
            result.error(f"{dpath}.unit", f"must be one of {sorted(DEMAND_UNITS)}")
        raw_windows = charge.get("windows")
        if not isinstance(raw_windows, list) or not raw_windows:
            result.error(f"{dpath}.windows", "needs at least one window")
        else:
            for w, window in enumerate(raw_windows):
                _check_window(result, f"{dpath}.windows[{w}]", window, seasons)
        measure = charge.get("measure") or {}
        if measure.get("method", "max") not in DEMAND_METHODS:
            result.error(f"{dpath}.measure.method", f"must be one of {sorted(DEMAND_METHODS)}")
        if measure.get("method") == "mean_of_top_n" and not isinstance(measure.get("n"), int):
            result.error(f"{dpath}.measure.n", "required for mean_of_top_n")
        if measure.get("over", "month") not in DEMAND_OVER:
            result.error(f"{dpath}.measure.over", f"must be one of {sorted(DEMAND_OVER)}")
        if measure.get("interval_minutes", 30) not in (5, 15, 30, 60):
            result.error(f"{dpath}.measure.interval_minutes", "must be 5, 15, 30 or 60")

    return result
