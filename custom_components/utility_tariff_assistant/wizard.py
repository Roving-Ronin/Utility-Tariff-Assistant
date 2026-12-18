"""Build a plan from the answers of the step-by-step wizard, and filter the library.

Pure Python (no Home Assistant imports), so the plan assembly and the
library filtering can be tested directly. The config flow collects the
answers; `assemble_plan` turns them into an `ha_tariff_plan` dict that the
normal validator then checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
import re
from typing import Any

from .engine.plan_ids import clean_plan_id, plan_family, plan_version
from .engine.plan_names import short_plan_name as engine_short_plan_name
from .engine.plan_types import CONTROLLED_LOAD, DEMAND, PLAN_TYPES, SINGLE_RATE, TIME_OF_USE, types_match
from .engine.postcodes import state_of

COUNTRIES = ("AU",)
DEFAULT_COUNTRY = "AU"
DEFAULT_REGION = {"AU": "NSW"}

REGIONS = {"AU": ("NSW", "ACT", "VIC", "QLD", "SA", "TAS", "WA", "NT")}

TIMEZONES = {
    ("AU", "NSW"): "Australia/Sydney",
    ("AU", "ACT"): "Australia/Sydney",
    ("AU", "VIC"): "Australia/Melbourne",
    ("AU", "QLD"): "Australia/Brisbane",
    ("AU", "SA"): "Australia/Adelaide",
    ("AU", "TAS"): "Australia/Hobart",
    ("AU", "WA"): "Australia/Perth",
    ("AU", "NT"): "Australia/Darwin",
}
CURRENCIES = {"AU": "AUD"}

# Distribution network service providers by state (suggestions; any name can be typed)
DNSPS = {
    ("AU", "NSW"): ("Ausgrid", "Endeavour Energy", "Essential Energy"),
    ("AU", "ACT"): ("Evoenergy",),
    ("AU", "VIC"): ("AusNet Services", "CitiPower", "Jemena", "Powercor", "United Energy"),
    ("AU", "QLD"): ("Energex", "Ergon Energy"),
    ("AU", "SA"): ("SA Power Networks",),
    ("AU", "TAS"): ("TasNetworks",),
    ("AU", "WA"): ("Western Power", "Horizon Power"),
    ("AU", "NT"): ("Power and Water Corporation",),
}

CUSTOMER_TYPES = ("residential", "business")
DEFAULT_CUSTOMER_TYPE = "residential"

DAY_CHOICES = ("all", "weekdays", "weekends", "custom")
DAY_NAMES = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIER_RESETS = ("day", "month", "bill")
AFTER_CAP_RATE = "__rate__"


# ----- wizard answers ----------------------------------------------------------


@dataclass
class DraftPeriod:
    """One period as entered. `windows` is empty for the default period."""

    name: str
    rate: float
    default: bool = False
    windows: list[dict[str, Any]] = field(default_factory=list)
    cap_kwh: float | None = None
    after_cap: str | None = None  # a period id, or AFTER_CAP_RATE
    rate_after_cap: float | None = None
    cap_reset: str = "day"
    id: str = ""


@dataclass
class DraftStream:
    periods: list[DraftPeriod] = field(default_factory=list)

    def add(self, period: DraftPeriod) -> DraftPeriod:
        period.id = unique_id(period.name, {p.id for p in self.periods})
        self.periods.append(period)
        return period

    def choices(self) -> list[tuple[str, str]]:
        """(id, name) of the periods entered so far, for 'after the cap' choices."""
        return [(p.id, p.name) for p in self.periods]


@dataclass
class Draft:
    country: str = DEFAULT_COUNTRY
    region: str = "NSW"
    dnsp: str = ""
    retailer: str = ""
    plan: str = ""
    plan_id: str = ""
    effective_from: str = ""
    supply_charge: float = 0.0
    customer_type: str = DEFAULT_CUSTOMER_TYPE
    streams: dict[str, DraftStream] = field(
        default_factory=lambda: {"import": DraftStream(), "export": DraftStream()}
    )


def slug_id(name: str) -> str:
    """Period id from a name: lowercase letters, digits and underscores."""
    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return slug or "period"


def unique_id(name: str, taken: set[str]) -> str:
    base = slug_id(name)
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}_{n}"
        n += 1
    return candidate


def window(days: str, custom_days: list[str] | None, start: str, end: str) -> dict[str, Any]:
    """A plan window from the wizard's fields. Times may come as HH:MM:SS."""
    value: Any = days
    if days == "custom":
        value = [d for d in DAY_NAMES if d in (custom_days or [])]
    return {"days": value, "start": start[:5], "end": end[:5]}


def _period_dict(period: DraftPeriod) -> dict[str, Any]:
    out: dict[str, Any] = {"id": period.id, "name": period.name}
    if period.cap_kwh:
        follow: dict[str, Any]
        if period.after_cap and period.after_cap != AFTER_CAP_RATE:
            follow = {"use_period": period.after_cap}
        else:
            follow = {"rate": period.rate_after_cap if period.rate_after_cap is not None else 0.0}
        out["tiers"] = [{"up_to_kwh": period.cap_kwh, "rate": period.rate}, follow]
        out["tier_reset"] = period.cap_reset
    else:
        out["rate"] = period.rate
    if period.default:
        out["default"] = True
    else:
        out["windows"] = period.windows
    return out


def assemble_plan(draft: Draft, today: date) -> dict[str, Any]:
    """The ha_tariff_plan dict for the answers. Validate it before use."""
    plan: dict[str, Any] = {
        "format": "ha_tariff_plan",
        "version": 1,
        "country": draft.country,
        "region": draft.region,
        "retailer": draft.retailer.strip(),
        "plan": draft.plan.strip(),
        "effective_from": draft.effective_from or today.isoformat(),
        "effective_to": None,
        "source": {"type": "manual", "url": None, "checked": today.isoformat()},
        "currency": CURRENCIES.get(draft.country, "AUD"),
        "timezone": TIMEZONES.get((draft.country, draft.region), "Australia/Sydney"),
        "holidays": {"treat_as": "none"},
        "supply_charge": {"rate": draft.supply_charge, "unit": "per_day"},
    }
    if draft.dnsp.strip():
        plan["dnsp"] = draft.dnsp.strip()
    if draft.plan_id.strip():
        plan["plan_id"] = draft.plan_id.strip()
    if draft.customer_type in CUSTOMER_TYPES:
        plan["customer_type"] = draft.customer_type
    for key, stream in draft.streams.items():
        # Default period last, like the library files
        ordered = [p for p in stream.periods if not p.default] + [p for p in stream.periods if p.default]
        plan[key] = {"periods": [_period_dict(p) for p in ordered]}
    plan["demand"] = []
    plan["controlled_load"] = []
    plan["notes"] = "Built with the Utility Tariff Assistant wizard."
    return plan


def plan_filename(plan: dict[str, Any]) -> str:
    """Library-style file name: Retailer-PlanSlug-Region-DNSP-YYYYMMDD.json."""

    def camel(text: str) -> str:
        return "".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", text or "") if w) or "Unknown"

    parts = [
        camel(plan.get("retailer", "")),
        camel(plan.get("plan", "")),
        plan.get("region", "XX"),
        camel(plan.get("dnsp", "")) if plan.get("dnsp") else "AnyDNSP",
        str(plan.get("effective_from", "")).replace("-", ""),
    ]
    return "-".join(parts) + ".json"


def summary(plan: dict[str, Any]) -> str:
    """Plain lines describing a plan's periods, for the review step. Data only."""
    lines = [f"{plan['retailer']} {plan['plan']} ({plan['region']}, {plan.get('dnsp', '-')})",
             f"supply {plan['supply_charge']['rate']}/day"]
    for key in ("import", "export"):
        lines.append(f"{key}:")
        for period in plan[key]["periods"]:
            if "tiers" in period:
                first, after = period["tiers"]
                tail = after.get("use_period") or after.get("rate")
                price = f"{first['rate']} up to {first['up_to_kwh']} kWh/{period['tier_reset']}, then {tail}"
            else:
                price = str(period["rate"])
            when = "other times" if period.get("default") else ", ".join(
                f"{w['days'] if isinstance(w['days'], str) else '+'.join(w['days'])} {w['start']}-{w['end']}"
                for w in period["windows"]
            )
            lines.append(f"- {period['name']}: {price} ({when})")
    return "\n".join(lines)


# ----- library filtering ------------------------------------------------------


def _values(entries: list[dict[str, Any]], key: str) -> list[str]:
    return sorted({str(e.get(key) or "") for e in entries})


def current(entries: list[dict[str, Any]], today: str) -> list[dict[str, Any]]:
    """Entries that haven't ended (`effective_to` today or later, or none): ended versions and plans
    withdrawn from Energy Made Easy stay in the library but aren't offered. `today` is an ISO date."""
    return [e for e in entries if not e.get("effective_to") or str(e["effective_to"]) >= today]


def retailers_on(retailers: list[dict[str, Any]], dnsp: str, customer_type: str | None = None) -> list[str]:
    """Retailers selling on `dnsp` (with plans for `customer_type`, when given), by name."""
    counts: dict[str, int] = {}
    for retailer in retailers:
        network = (retailer.get("distributors") or {}).get(dnsp)
        if not isinstance(network, dict) or not retailer.get("name"):
            continue
        count = int(network.get(customer_type) or 0) if customer_type else sum(
            int(network.get(k) or 0) for k in ("residential", "business"))
        if count:
            counts[str(retailer["name"])] = count
    return sorted(counts, key=str.lower)


def sold_at(entries: list[dict[str, Any]], postcode: str | None) -> list[dict[str, Any]]:
    """Entries sold at `postcode`: without it in their `excluded_postcodes` (all of them without a postcode)."""
    if not postcode:
        return entries
    return [e for e in entries if postcode not in (e.get("excluded_postcodes") or ())]


def filter_entries(entries: list[dict[str, Any]], **criteria: str) -> list[dict[str, Any]]:
    """Index entries matching every given field (dnsp "" matches entries without one)."""
    return [e for e in entries if all(str(e.get(k) or "") == v for k, v in criteria.items())]


# The Plan type step's option keys (selector keys are lower case) -> the index's names
PLAN_TYPE_KEYS = {"single_rate": SINGLE_RATE, "time_of_use": TIME_OF_USE, "demand": DEMAND,
                  "controlled_load": CONTROLLED_LOAD}


def types_present(entries: list[dict[str, Any]]) -> list[str]:
    """The plan types these index entries have, in the usual order."""
    found = {t for e in entries for t in e.get("plan_types") or []}
    return [t for t in PLAN_TYPES if t in found]


def of_types(entries: list[dict[str, Any]], wanted: list[str]) -> list[dict[str, Any]]:
    """Index entries of the wanted plan types (as the plan browser's filter); all when none are wanted."""
    return [e for e in entries if types_match(e.get("plan_types") or [], wanted)]


def dnsps(entries: list[dict[str, Any]], country: str, region: str) -> list[str]:
    return _values(filter_entries(entries, country=country, region=region), "dnsp")


def retailers(entries: list[dict[str, Any]], country: str, region: str, dnsp: str) -> list[str]:
    return _values(filter_entries(entries, country=country, region=region, dnsp=dnsp), "retailer")


def retailers_in(entries: list[dict[str, Any]], country: str, region: str) -> list[str]:
    """Retailers with plans in a state, whatever the distributor (gas zones merged by `one_zone`)."""
    return _values(filter_entries(entries, country=country, region=region), "retailer")


def zone_sizes(networks: dict[str, dict[str, int]], zones: list[str]) -> dict[str, int]:
    """How many postcodes each zone covers in the postcode table (Jemena - Capital Region 4, Country ~120)."""
    return {zone: sum(1 for found in networks.values() if zone in found) for zone in zones}


def one_zone(entries: list[dict[str, Any]], zones: list[str], sizes: dict[str, int]) -> list[dict[str, Any]]:
    """Gas, a postcode in two pricing zones (maintainer 2026-12-11: Goulburn 2580 is Jemena - Capital Region, a zone
    inside Jemena's Country Network): the zones' plans, each retailer's from one zone only, the smallest it has plans
    in (multi-zone plans list the postcode under both); a retailer with plans in one zone keeps them. As the plan
    browser's `zoneFilter`. Electricity boundaries are real (2620), so gas only."""
    best: dict[str, str] = {}
    for entry in entries:
        zone, retailer = entry.get("dnsp"), str(entry.get("retailer") or "")
        if zone not in zones:
            continue
        held = best.get(retailer)
        if held is None or (sizes.get(zone, 0), zone) < (sizes.get(held, 0), held):
            best[retailer] = zone
    return [e for e in entries if e.get("dnsp") in zones and best.get(str(e.get("retailer") or "")) == e.get("dnsp")]


def plans_newest_first(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Newest effective date first; plans starting the same day by name."""
    by_name = sorted(entries, key=lambda e: str(e.get("plan") or ""))
    return sorted(by_name, key=lambda e: str(e.get("effective_from") or ""), reverse=True)


def plan_label(entry: dict[str, Any]) -> str:
    """'SolarMax Residential TOU · COV1117612MRE3 · from 2026-07-01' (the plan ID tells same-named variants apart),
    with ' · ends 2028-06-30' when the plan has an end date. The name is the short one (`picker_name`): the state
    and network were picked in the steps before."""
    plan_id = f" · {entry['plan_id']}" if entry.get("plan_id") else ""
    ends = f" · ends {entry['effective_to']}" if entry.get("effective_to") else ""
    return f"{picker_name(entry)}{plan_id} · from {entry.get('effective_from', '?')}{ends}"


def picker_name(entry: dict[str, Any]) -> str:
    """A library plan's name in the pickers: without the state, network or a repeated retailer name, keeping the
    customer type ('SolarMax NSW Essential Residential TOU' -> 'SolarMax Residential TOU')."""
    if not entry.get("plan"):
        return "?"
    name = engine_short_plan_name(entry, keep_customer_type=True)
    if " " not in name or name[:1].islower():
        # The retailer's word was the plan's brand ('Red BCNA', 'Blue NEO', 'Kogan Energy with free FIRST'): keep it
        name = engine_short_plan_name({**entry, "retailer": ""}, keep_customer_type=True)
    return name


@dataclass
class PlanIdMatch:
    """What a typed plan ID found: the plan itself (`exact`), else newer versions of it (`newer`), as index entries
    that haven't ended, newest first."""

    plan_id: str
    exact: list[dict[str, Any]] = field(default_factory=list)
    newer: list[dict[str, Any]] = field(default_factory=list)


def find_plan_id(text: str, lookup: dict[str, list[dict[str, Any]]], today: str,
                 customer_type: str | None = None) -> PlanIdMatch | None:
    """Match a plan ID from a bill or Energy Made Easy against the library's lookup (`plan_source.async_fetch_plan_ids`).

    Exact matches first (one plan ID can be on several distributors, or have feed-in options); when the library
    only has a newer version of it (bill COV1117612MRE2, library MRE3), those. Only plans that haven't ended, and of
    `customer_type` when given (plans that don't say match either). None when the text isn't a plan ID."""
    plan_id = clean_plan_id(text)
    if plan_id is None:
        return None

    def usable(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        keep = current(entries, today)
        if customer_type:
            keep = [e for e in keep if e.get("customer_type") in (None, "", customer_type)]
        return plans_newest_first(keep)

    match = PlanIdMatch(plan_id, exact=usable(lookup.get(plan_id, [])))
    if not match.exact:
        family, version = plan_family(plan_id), plan_version(plan_id)
        newer = [
            e for other, entries in lookup.items()
            if other != plan_id and plan_family(other) == family
            and (version is None or (plan_version(other) or 0) > version)
            for e in entries
        ]
        match.newer = usable(newer)
    return match


def plan_id_label(entry: dict[str, Any]) -> str:
    """'CovaU - SolarMax Residential TOU · Essential Energy NSW · COV1117612MRE3 · from 2026-07-01': a plan found by ID,
    with the retailer and where it's sold (a plan ID can be on several distributors), the name short as in `plan_label`."""
    where = " ".join(str(v) for v in (entry.get("dnsp"), entry.get("region")) if v)
    option = f" (FIT Option {entry['feed_in_option']})" if entry.get("feed_in_option") and "Option" not in str(
        entry.get("plan")) else ""
    parts = [f"{entry.get('retailer', '?')} - {picker_name(entry)}{option}", where, entry.get("plan_id") or "",
             f"from {entry.get('effective_from', '?')}"]
    if entry.get("effective_to"):
        parts.append(f"ends {entry['effective_to']}")
    return " · ".join(p for p in parts if p)


def clean_postcode(text: str) -> str | None:
    """'2580' from ' 2580 ', None for anything that isn't a 4-digit supply postcode (1xxx are PO boxes and
    large mail receivers, never a supply address)."""
    code = text.strip()
    if len(code) != 4 or not code.isdigit() or code.startswith("1"):
        return None
    return code if state_of(code) else None


# ----- the index's parts (plans/index/manifest.json) ---------------------------


def current_parts(parts: list[dict[str, Any]], customer_type: str, today: str) -> list[dict[str, Any]]:
    """Parts for this customer type with plans that haven't ended (some ongoing, or one ending today or later)."""
    return [p for p in parts if p.get("customer_type") == customer_type
            and (p.get("ongoing") or str(p.get("last_end") or "") >= today)]


def part_countries(parts: list[dict[str, Any]]) -> list[str]:
    return _values(parts, "country")


def part_regions(parts: list[dict[str, Any]], country: str) -> list[str]:
    return _values(filter_entries(parts, country=country), "region")


def part_file(parts: list[dict[str, Any]], country: str, region: str) -> str | None:
    return next((p["file"] for p in filter_entries(parts, country=country, region=region) if p.get("file")), None)


def postcode_networks(
    postcode: str, networks: dict[str, dict[str, int]], parts: list[dict[str, Any]], country: str
) -> list[tuple[str, str]]:
    """The library's distributors at a postcode with the state their plans are listed under, most plans first:
    [("Essential Energy", "NSW"), ("Evoenergy", "ACT")] for 2620, whose networks are in two states. `networks`
    is the library's postcode table (postcode -> distributor -> current plan count). Empty (WA isn't on Energy
    Made Easy, or the library has none of that postcode's networks yet): the caller goes by the state."""
    home = state_of(postcode)
    found = networks.get(postcode) or {}
    out = []
    for dnsp in sorted(found, key=lambda d: (-int(found[d] or 0), d)):
        where = sorted({p["region"] for p in filter_entries(parts, country=country) if dnsp in (p.get("dnsps") or ())})
        if where:
            out.append((dnsp, home if home in where else where[0]))
    return out


def pick_default(options: list[str], preferred: str | None) -> str | None:
    if preferred in options:
        return preferred
    return options[0] if options else None


# ----- names in Home Assistant ------------------------------------------

# Words a user already knows about their own supply: customer type, state, network. Left out of plan names so
# they stay short ("CovaU · SolarMax Residential TOU (Essential Energy)" -> "CovaU - SolarMax TOU").
def short_plan_name(plan: dict[str, Any]) -> str:
    """The plan's name without customer type, state, network or a repeated retailer name."""
    return engine_short_plan_name(plan)


def display_name(plan: dict[str, Any]) -> str:
    """'CovaU - SolarMax TOU': what the plan is called in Home Assistant (the entry title; renamable)."""
    retailer = str(plan.get("retailer") or "").strip()
    short = short_plan_name(plan)
    return f"{retailer} - {short}" if retailer else short


def entity_slug(plan: dict[str, Any]) -> str:
    """'uta_covau_solarmaxtou': the start of the plan's entity IDs, fixed when the entry is created."""
    def compact(text: str) -> str:
        return re.sub(r"[^a-z0-9]", "", text.lower())

    retailer = compact(str(plan.get("retailer") or "")) or "plan"
    name = compact(short_plan_name(plan))
    if option := compact(str(plan.get("feed_in_option") or "")):
        # Options of one plan differ only at the end of the name: keep that part
        suffix = f"fit{option}"
        name = compact(re.sub(r"\(\s*fit\s+option\s+\w+\s*\)", "", short_plan_name(plan), flags=re.IGNORECASE))
        return f"uta_{retailer}_{name[:32 - len(suffix)]}{suffix}"
    return f"uta_{retailer}_{name[:32] or 'plan'}"
