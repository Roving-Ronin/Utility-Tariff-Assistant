#!/usr/bin/env python3
"""Add plans to the library from Energy Made Easy (CDR plan data).

For the distributors asked for, lists every retailer's current plans (Get Generic
Plans, x-v 1), fetches the matching ones (Get Generic Plan Detail, x-v 3), converts
them with engine/importers/cdr.py, validates them and writes the ones that pass to
plans/<country>/<Fuel>/<region>/<Retailer>/ with `needs_review: true`. Plans already in the library
(same plan ID and distributor) are left alone: a reviewed plan keeps its period ids,
and with them people's meters. Run scripts/build_index.py afterwards.

    python scripts/import_eme_plans.py --dnsp Ausgrid --dnsp "Endeavour Energy" --dnsp "Essential Energy"
    python scripts/import_eme_plans.py --dnsp Ausgrid --customer business --pricing all --per-retailer 0

Writes a Markdown summary (--summary) for the pull request the Import plans workflow opens.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import date, timedelta
import json
import re
from pathlib import Path
import sys
import time
from typing import Any
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_eme_retailers as eme  # noqa: E402  (http_json, brand list; also puts the engine on sys.path)
from _common import PLANS_DIR, dump_json, plan_files, plan_relpath, slug  # noqa: E402
import fair_use  # noqa: E402  (retailers' fair use policies, as a note: plans/AU/fair_use.json)
from engine import validate_plan  # noqa: E402
from engine.plan_ids import plan_ids_of  # noqa: E402
from engine.plan_names import short_plan_name  # noqa: E402
from engine.model import load_plan  # noqa: E402
from engine.importers.cdr import (  # noqa: E402
    DISTRIBUTORS, GAS_DISTRIBUTORS, CdrImportError, convert, map_distributor, map_gas_distributor,
)
from engine.library_paths import FUEL_FOLDERS  # noqa: E402

PRICING = {
    "tou": ("TIME_OF_USE", "TIME_OF_USE_CONT_LOAD"),
    "single": ("SINGLE_RATE", "SINGLE_RATE_CONT_LOAD"),
    "all": ("TIME_OF_USE", "TIME_OF_USE_CONT_LOAD", "SINGLE_RATE", "SINGLE_RATE_CONT_LOAD"),
}
SLUG_LENGTH = 40
# Plans whose prices follow the wholesale market: EME shows the retailer's estimate (GloBird WHOLESAVE
# "estimate", Flow Power "Variable Prices (estimate)"), so as fixed rates they'd price meters wrongly.
# They wait for a live price source (CLAUDE-TODO: wholesale-priced retailers).
WHOLESALE = re.compile(r"\bestimated?\b|\bwholesale\b|\bwholesave\b|\bspot prices?\b|\bvariable prices\b|\bezi market\b",
                       re.IGNORECASE)
# Retailers whose market offers follow the wholesale market (maintainer, 2026-11-21): EME shows a guide price,
# not what's billed (Flow Power's TOU "estimates" have one price in every period). Their standing offers
# (Default Market Offer, Solar Sharer: plan IDs with S, e.g. AMB1127895SRE1) are fixed prices and are kept.
# By CDR brand, lower case. EziPower and GloBird sell fixed plans too, so only their named plans are skipped
# (Ezi Market, WHOLESAVE: WHOLESALE above).
WHOLESALE_RETAILERS = frozenset({"amber", "amber electric", "flow power", "localvolts"})
OFFER_KIND = re.compile(r"([MS])[RB]E\d*(?:@\w+)?$")


def wholesale_reason(plan_id: str, brand: str, text: str) -> str | None:
    """Why a plan follows wholesale prices (so it can't be priced as fixed rates), or None."""
    if WHOLESALE.search(text):
        return "follows wholesale prices (EME shows an estimate)"
    kind = OFFER_KIND.search(plan_id)
    if brand.strip().lower() in WHOLESALE_RETAILERS and not (kind and kind.group(1) == "S"):
        return f"{brand.strip()} market offers follow wholesale prices (EME shows a guide price)"
    return None


def base_id(plan_id: str) -> str:
    """COV1117612MRE3@EME -> COV1117612MRE3 (the library stores plan ids without the source suffix)."""
    return plan_id.split("@", 1)[0]


@dataclass
class Report:
    fuel: str = "electricity"
    written: list[dict[str, Any]] = field(default_factory=list)
    already: list[str] = field(default_factory=list)  # unchanged plans already in the library
    updated: list[str] = field(default_factory=list)
    new_versions: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    withdrawn: list[str] = field(default_factory=list)
    reviewed_differs: list[str] = field(default_factory=list)
    unconvertible: list[str] = field(default_factory=list)  # library plans ended: their data stopped converting
    merged: list[str] = field(default_factory=list)  # library files retired: their plan is merged into a sibling
    skipped: list[str] = field(default_factory=list)
    invalid: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    other_pricing: int = 0
    wanted_missing: list[str] = field(default_factory=list)  # wanted_plans.json entries not found on EME

    def summary(self, dnsps: list[str], customer: str, pricing: str, max_chars: int | None = None) -> str:
        """The run's Markdown summary; with `max_chars`, lists are cut short to fit (a PR body takes 65,536)."""
        text = self._summary(dnsps, customer, pricing, None)
        cap = 200
        while max_chars is not None and len(text) > max_chars and cap >= 1:
            text = self._summary(dnsps, customer, pricing, cap)
            cap //= 2
        return text

    def _summary(self, dnsps: list[str], customer: str, pricing: str, cap: int | None) -> str:
        def first(items: list[Any]) -> tuple[list[Any], list[str]]:
            if cap is None or len(items) <= cap:
                return items, []
            return items[:cap], [f"- … and {len(items) - cap} more (the run's summary has the full list)"]

        lines = [
            (f"Imported gas plans from Energy Made Easy for **{', '.join(dnsps)}** ({customer})." if self.fuel == "gas"
             else f"Imported from Energy Made Easy for **{', '.join(dnsps)}** ({customer}, {pricing} pricing)."),
            "",
            f"- **{len(self.written)}** new plans, all `needs_review: true`",
            f"- **{len(self.new_versions)}** new versions and **{len(self.replaced)}** replacements of library plans "
            "(previous file ended the day before; period ids kept)",
            f"- **{len(self.updated)}** library plans updated in place (same plan ID, new content, not yet reviewed)",
            f"- **{len(self.withdrawn)}** library plans no longer on Energy Made Easy (ended, not deleted)",
            f"- **{len(self.reviewed_differs)}** reviewed plans that differ from Energy Made Easy (left alone)",
            f"- **{len(self.unconvertible)}** library plans whose Energy Made Easy data no longer converts (ended, so "
            "they aren't offered; offered again when it does)",
            f"- **{len(self.merged)}** library files merged into a sibling priced the same (retired: listed in "
            "`plans/retired.json` with the merged plan as replacement)",
            f"- {len(self.already)} already in the library and unchanged",
            f"- {len(self.skipped)} not converted (the plan format can't express them yet)",
            f"- {len(self.invalid)} converted but failed validation (not added)",
            f"- {self.other_pricing} with other pricing (not asked for)",
        ]
        if self.failed:
            lines.append(f"- {len(self.failed)} couldn't be fetched (nothing was marked withdrawn)")
        if self.wanted_missing:
            lines.append(f"- {len(self.wanted_missing)} wanted plans (`scripts/wanted_plans.json`) not found")
        if self.written:
            lines += ["", "| Retailer | Plan | Distributor | From | Plan ID |", "|---|---|---|---|---|"]
            shown, more = first(sorted(self.written, key=lambda p: (p["dnsp"], p["retailer"], p["plan"])))
            for p in shown:
                lines.append(f"| {p['retailer']} | {p['plan']} | {p['dnsp']} | {p['effective_from']} | {p['plan_id']} |")
            lines += [""] + more if more else []
        for title, items in (
            ("New versions", self.new_versions), ("Replacements (same name, new plan ID)", self.replaced),
            ("Updated in place", self.updated), ("No longer on Energy Made Easy", self.withdrawn),
            ("Reviewed plans that differ: check these", self.reviewed_differs),
            ("Library plans whose data no longer converts (ended)", self.unconvertible),
            ("Merged into a sibling priced the same", self.merged),
            ("Not converted", self.skipped), ("Failed validation", self.invalid), ("Couldn't be fetched", self.failed),
            ("Wanted plans not found on Energy Made Easy (check the names in scripts/wanted_plans.json)",
             self.wanted_missing),
        ):
            if items:
                lines += ["", f"<details><summary>{title} ({len(items)})</summary>", ""]
                shown, more = first(items)
                lines += [f"- {item}" for item in shown] + more
                lines += ["", "</details>"]
        return "\n".join(lines) + "\n"


# ----- the library ----------------------------------------------------------------

PR_BODY_MAX = 60_000  # GitHub refuses a PR body over 65,536 characters (run #5 of a whole state failed so)
MAX_WITHDRAWN = 5  # a run may end at most this many plans, or WITHDRAWN_SHARE of them, whichever is more
WITHDRAWN_SHARE = 0.2
PRICING_KEYS = ("timezone", "holidays", "seasons", "supply_charge", "import", "export", "demand", "controlled_load")
VERSION = re.compile(r"^([A-Z0-9]*\d[A-Z]+)\d+$")  # code + number + letters (MRE) + version


def family(plan_id: str) -> str:
    """The plan ID without its version: COV1117612MRE3 -> COV1117612MRE. Victorian IDs (no version) are their own."""
    match = VERSION.match(base_id(plan_id))
    return match.group(1) if match else base_id(plan_id)


@dataclass
class LibraryPlan:
    path: Path
    plan: dict[str, Any]

    @property
    def reviewed(self) -> bool:
        """Checked by a person, or not made by this importer (hand-made, from a bill or fact sheet):
        never changed automatically; differences are listed instead."""
        return self.plan.get("needs_review") is False or (self.plan.get("source") or {}).get("type") != "EME"


# Put in the notes of a library plan the importer ended because Energy Made Easy's data for it no longer converts
# (incomplete: a $0 demand charge; or something the converter can't read). Such a plan stays in the run's library,
# so when its data converts again it's updated in place and offered again.
UNCONVERTIBLE = "Energy Made Easy's data for this plan can't be converted any more"
#: The note a plan gets when Energy Made Easy stops listing it (here and in plan_feedback.py's withdrawn)
NOT_LISTED = "Not on Energy Made Easy any more"


def reopenable(plan: dict[str, Any]) -> bool:
    """Ended by us, not by its retailer: its data stopped converting, or Energy Made Easy stopped listing it. If it
    comes back, the same file is reopened (not a second copy: Red Energy's plans left for a few days in December
    2026 and came back as 57 duplicates)."""
    notes = plan.get("notes") or ""
    return UNCONVERTIBLE in notes or NOT_LISTED in notes


def library_plans(dnsps: set[str], customer: str, today: date, fuel: str = "electricity",
                  ended_only: bool = False) -> list[LibraryPlan]:
    """Current library plans of this fuel with a plan ID on these distributors, for this customer type (and ones we
    ended, which are reopened if they come back: `reopenable`). With `ended_only`, the others: plans past their own
    end date, which Energy Made Easy can go on listing for a few days (`ended_twin`)."""
    out = []
    for path in plan_files(fuel=FUEL_FOLDERS[fuel]):
        plan = json.loads(path.read_text(encoding="utf-8"))
        ended = bool(plan.get("effective_to") and plan["effective_to"] < today.isoformat() and not reopenable(plan))
        if (plan.get("plan_id") and plan.get("dnsp") in dnsps and ended == ended_only
                and (plan.get("customer_type") or customer) == customer):
            out.append(LibraryPlan(path, plan))
    return out


def ended_twin(plan: dict[str, Any], ended: list[LibraryPlan]) -> LibraryPlan | None:
    """The library file a listed plan already is, though the file has passed its own end date: same plan ID,
    distributor, feed-in option and start date, and the same prices. Energy Made Easy lists some plans for days
    after they end; without this each came back as a second file under its plan ID name (194 in December 2026,
    merged into the originals on 2026-12-23)."""
    for lp in ended:
        if (base_id(lp.plan["plan_id"]) in plan_ids_of(plan) and lp.plan.get("dnsp") == plan["dnsp"]
                and lp.plan.get("feed_in_option") == plan.get("feed_in_option")
                and lp.plan.get("effective_from") == plan["effective_from"]):
            candidate = json.loads(json.dumps(plan))
            keep_ids(lp.plan, candidate)
            if same_pricing(lp.plan, candidate):
                return lp
    return None


def _windows(period: dict[str, Any]) -> str:
    return json.dumps(period.get("windows"), sort_keys=True)


def _overflow(old_period: dict[str, Any], new_period: dict[str, Any], periods: list[dict[str, Any]]) -> None:
    """Energy Made Easy gives the rate past a cap, not the period it's charged as: where the old plan sent that
    kWh to a period ("then Shoulder") whose rate it still is, the new one does too."""
    rates = {p["id"]: p.get("rate") for p in periods if not p.get("tiers")}
    for old_tier, tier in zip(old_period.get("tiers") or [], new_period.get("tiers") or [], strict=False):
        target = old_tier.get("use_period")
        if (target and "rate" in tier and "use_period" not in tier and isinstance(rates.get(target), (int, float))
                and isinstance(tier["rate"], (int, float)) and abs(rates[target] - tier["rate"]) < 1e-9):
            tier.pop("rate")
            tier["use_period"] = target


def _schedule(plan: dict[str, Any], stream: str) -> list[str]:
    """The period each 5 minutes of each weekday in each month falls in: first non-default match wins
    (`Resolver._period`), so the order of periods with overlapping windows matters."""
    periods = load_plan(plan).stream(stream).periods
    out = []
    for month in range(1, 13):
        season = load_plan(plan).season_for_month(month)
        for weekday in range(7):
            for minute in range(0, 1440, 5):
                out.append(next((p.id for p in periods if not p.default
                                 and any(w.covers(weekday, minute, season) for w in p.windows)), "default"))
    return out


def _old_order(old: dict[str, Any], new: dict[str, Any], stream: str) -> None:
    """Put the new plan's periods in the old plan's order (same ids), so an unchanged plan compares the same, but
    only when the order changes no period at any time."""
    new_periods = (new.get(stream) or {}).get("periods") or []
    order = [p["id"] for p in (old.get(stream) or {}).get("periods") or []]
    if sorted(order) != sorted(p["id"] for p in new_periods) or order == [p["id"] for p in new_periods]:
        return
    moved = json.loads(json.dumps(new))
    moved[stream]["periods"] = sorted(new_periods, key=lambda p: order.index(p["id"]))
    try:
        if _schedule(moved, stream) == _schedule(new, stream):
            new[stream]["periods"] = moved[stream]["periods"]
    except (KeyError, TypeError, ValueError):
        return  # not a plan the engine can read yet: leave it as converted


def keep_ids(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """Give the new plan's periods the old plan's ids and names (same name, else same times), so people's meters
    carry on and the library's names stay (maintainer 2026-12-02: EME calls CovaU's shoulder "Off-Peak"). Tier
    references follow, and a rate past a cap becomes the old plan's period again. Returns the names of periods that
    start new meters."""
    fresh = []
    for stream in ("import", "export"):
        old_periods = (old.get(stream) or {}).get("periods") or []
        new_periods = (new.get(stream) or {}).get("periods") or []
        rename: dict[str, str] = {}
        pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        free = list(old_periods)
        for period in new_periods:
            match = (next((o for o in free if o["name"].strip().lower() == period["name"].strip().lower()), None)
                     or next((o for o in free if _windows(o) == _windows(period) and o.get("default") == period.get("default")), None))
            if match:
                free.remove(match)
                rename[period["id"]] = match["id"]
                pairs.append((match, period))
            else:
                fresh.append(f"{stream} {period['name']}")
        taken = set(rename.values())
        for period in new_periods:
            if period["id"] in rename:
                period["id"] = rename[period["id"]]
            elif period["id"] in taken:  # a fresh period whose id an old one now uses
                n = 2
                while f"{period['id']}_{n}" in taken:
                    n += 1
                rename[period["id"]] = period["id"] = f"{period['id']}_{n}"
            taken.add(period["id"])
        for period in new_periods:
            for tier in period.get("tiers") or []:
                if tier.get("use_period") in rename:
                    tier["use_period"] = rename[tier["use_period"]]
        for match, period in pairs:
            period["name"] = match["name"]
            _overflow(match, period, new_periods)
        _old_order(old, new, stream)
    return fresh


# ----- sibling plans ------------------------------------------------------------
# Retailers publish one plan ID per network tariff and/or controlled-load combination, often under one name. Their
# CDR records are identical when only the network tariff differs (CovaU COV1118750SRE1 / COV1118747SRE1, checked
# 2026-12-02): those become one library plan listing every ID (`plan_ids`). Siblings that differ in controlled loads
# or demand charges keep a file each, named by the difference ("Origin Battery Charge (CL1 + CL2)").

SIBLING_KEYS = ("retailer", "plan", "dnsp", "customer_type", "feed_in_option", "effective_from", "effective_to")


def _cl_short(load: dict[str, Any]) -> str:
    name = str(load.get("name") or load.get("id") or "")
    match = re.search(r"controlled\s*load\s*(\d+)", name, re.IGNORECASE)
    return f"CL{match.group(1)}" if match else name


def consolidate(plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge identically priced siblings into one plan (`plan_id` the lowest ID, `plan_ids` all of them, in order);
    name the siblings left by their controlled loads and demand charges where those differ."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for plan in plans:
        groups.setdefault(json.dumps([plan.get(k) for k in SIBLING_KEYS]), []).append(plan)
    out: list[dict[str, Any]] = []
    for group in groups.values():
        merged: list[dict[str, Any]] = []
        for plan in sorted(group, key=lambda p: p["plan_id"]):
            twin = next((m for m in merged if same_pricing(m, plan)
                         and m.get("excluded_postcodes") == plan.get("excluded_postcodes")), None)
            if twin is None:
                merged.append(plan)
            else:
                twin["plan_ids"] = plan_ids_of(twin) + [i for i in plan_ids_of(plan) if i not in plan_ids_of(twin)]
        for plan in merged:
            if len(plan_ids_of(plan)) > 1:
                plan["plan_ids"] = plan_ids_of(plan)
                plan["notes"] = (f"{plan.get('notes') or ''} One plan for {', '.join(plan['plan_ids'])}: Energy Made "
                                 "Easy lists them separately (one per network tariff) with the same prices.").strip()
        if len(merged) > 1:
            loads = [" + ".join(_cl_short(c) for c in p.get("controlled_load") or []) for p in merged]
            demand = [bool(p.get("demand")) for p in merged]
            for plan, cl, has_demand in zip(merged, loads, demand, strict=True):
                parts = []
                if len(set(loads)) > 1 and cl:  # the plain one keeps its own name (maintainer 2026-12-02)
                    parts.append(cl)
                if len(set(demand)) > 1 and has_demand:
                    parts.append("demand")
                if parts:
                    plan["plan"] = f"{plan['plan']} ({', '.join(parts)})"
        out += merged
    return out


def same_pricing(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return all(a.get(k) == b.get(k) for k in PRICING_KEYS)


def day_before(iso: str) -> str:
    return (date.fromisoformat(iso) - timedelta(days=1)).isoformat()


# ----- running ----------------------------------------------------------------------


def wanted(summary: dict[str, Any], dnsps: set[str], customer: str, fuel: str = "electricity") -> list[str]:
    """The asked-for DNSPs (gas: networks) a listed plan is offered on, if it's for this customer type."""
    plan_customer = (summary.get("customerType") or "").lower()
    if plan_customer and plan_customer != customer:
        return []
    mapper = map_gas_distributor if fuel == "gas" else map_distributor
    mapped = [mapper(d) for d in (summary.get("geography") or {}).get("distributors") or []]
    return sorted({m[0] for m in mapped if m and m[0] in dnsps})


WANTED_FILE = Path(__file__).resolve().parent / "wanted_plans.json"
WANTED_PER_ENTRY = 3  # newest matches per wanted plan per DNSP (a name like "Smart Saver" has many offers)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", (text or "").lower()))


def network_postcodes(path: Path | None = None) -> dict[str, set[str]]:
    """Each distributor's postcodes, from the library's postcode table (plans/AU/postcodes.json, written weekly from
    Energy Made Easy); {} when it's missing."""
    path = path or PLANS_DIR / "AU" / "postcodes.json"
    if not path.exists():
        return {}
    out: dict[str, set[str]] = {}
    for postcode, networks in (json.loads(path.read_text(encoding="utf-8")).get("postcodes") or {}).items():
        for network in networks:
            out.setdefault(network, set()).add(postcode)
    return out


def excluded_postcodes(plan: dict[str, Any], included: list[str] | None, networks: dict[str, set[str]]) -> None:
    """Set the plan's `excluded_postcodes`: its distributor's postcodes that Energy Made Easy doesn't list for it
    (AGL's Smart Saver on Essential Energy isn't sold at 2580, 2582, 2620). None when it lists none or misses none."""
    plan.pop("excluded_postcodes", None)
    if not included:
        return
    missing = sorted(networks.get(plan["dnsp"], set()) - set(included))
    if missing:
        plan["excluded_postcodes"] = missing


def load_wanted(path: Path = WANTED_FILE) -> list[dict[str, str]]:
    return json.loads(path.read_text(encoding="utf-8"))["plans"] if path.is_file() else []


def wanted_match(summary: dict[str, Any], dnsp: str, entries: list[dict[str, str]]) -> int | None:
    """Index of the wanted plan a listed plan is (retailer name starts the brand, every word of the plan
    name is in its EME name, same DNSP), or None."""
    brand = re.sub(r"[^a-z0-9]", "", (summary.get("brandName") or summary.get("brand") or "").lower())
    words = _words(summary.get("displayName") or "")
    for i, entry in enumerate(entries):
        if (entry["dnsp"] == dnsp and brand.startswith(re.sub(r"[^a-z0-9]", "", entry["retailer"].lower()))
                and _words(entry["plan"]) <= words):
            return i
    return None


def file_slug(plan: dict[str, Any], without_option: bool = False) -> str:
    """The plan part of a file name: its name without the retailer, state or network, which the file name already
    has ('CovaU Basics Residential TOU + CL1' -> 'BasicsResidentialTOUCL1'; maintainer 2026-12-02)."""
    name = short_plan_name(plan, keep_customer_type=True)
    if without_option:
        name = re.sub(r"\(\s*FIT Option \w+\s*\)", "", name)
    return slug(name)


def with_plan_id(plan: dict[str, Any], plan_slug: str) -> str:
    """Another plan has the name: '<name>-<plan ID>' ('SolarSharerOffer-COV1165745SRE1'; maintainer 2026-12-02)."""
    return f"{plan_slug}-{slug(plan['plan_id'])}"


def target_path(plan: dict[str, Any], taken: set[Path]) -> Path:
    """Where a new plan goes, never over another file."""
    plan_slug = file_slug(plan)[:SLUG_LENGTH] or "Plan"
    if option := slug(plan.get("feed_in_option")):
        # "(FIT Option A)" ends the name: keep it when the name is cut short, or the options would share a slug
        suffix = f"FITOption{option}"
        plan_slug = file_slug(plan, without_option=True)[:SLUG_LENGTH - len(suffix)] + suffix
    path = PLANS_DIR / plan_relpath(plan, plan_slug)
    if path.exists() or path in taken:
        path = PLANS_DIR / plan_relpath(plan, with_plan_id(plan, plan_slug))
    return path


def run(
    fetch, dnsps: list[str], customer: str, pricing: str, per_retailer: int, today: date,
    pause: float = eme.PAUSE_SECONDS, log=print, write: bool = True, wanted_plans: list[dict[str, str]] | None = None,
    fuel: str = "electricity",
) -> Report:
    """Convert what's listed for these distributors, reconcile it with the library, then write.

    Energy Made Easy lists only current plans and keeps no history, so changes are found by comparing
    with the library: same ID with new content, a new version of a plan family, a plan gone from the
    list, or a new ID with the same name as a plan that went. Nothing is written until the end.
    """
    report = Report(fuel=fuel)
    wanted_dnsps = set(dnsps)
    wanted_plans = load_wanted() if wanted_plans is None else wanted_plans
    wanted_found: dict[tuple[int, str], int] = {}  # (wanted entry, DNSP) -> plans taken
    gas = fuel == "gas"
    library = library_plans(wanted_dnsps, customer, today, fuel)
    # A plan with a choice of feed-in is one library plan per option: plan ID + DNSP + option
    # A merged plan is found by any of its IDs
    by_id = {(i, lp.plan["dnsp"], lp.plan.get("feed_in_option")): lp for lp in library for i in plan_ids_of(lp.plan)}
    by_family = {(family(i), lp.plan["dnsp"], lp.plan.get("feed_in_option")): lp
                 for lp in library for i in plan_ids_of(lp.plan)}
    in_library = {(family(i), lp.plan["dnsp"]) for lp in library for i in plan_ids_of(lp.plan)}  # any option
    allowed = PRICING["all"] if gas else PRICING[pricing]  # gas plans are all single rate
    # Each distributor's postcodes, for each plan's excluded_postcodes (gas: no table yet, so none)
    networks = network_postcodes(PLANS_DIR / "AU" / "Gas" / "postcodes.json") if gas else network_postcodes()
    fair_use_table = fair_use.load()
    listed: set[tuple[str, str]] = set()  # (family, DNSP) of everything on the list, converted or not
    unconverted: dict[str, str] = {}  # plan ID -> why its data didn't convert
    incoming: list[dict[str, Any]] = []
    for uri in eme.unique_paths(eme.fallback_brands()):
        path_name = uri.rsplit("/", 1)[-1]
        try:
            listing = fetch(f"{uri}/cds-au/v1/energy/plans?fuelType=ALL&effective=CURRENT&page-size=1000&page=1",
                            {"x-v": "1"})
        except Exception as err:  # noqa: BLE001
            report.failed.append(f"{path_name}: plan list: {err}")
            continue
        summaries = [p for p in (listing.get("data") or {}).get("plans") or []
                     if (p.get("fuelType") or "").upper() in (("GAS", "DUAL") if gas else ("ELECTRICITY", "DUAL"))]
        summaries.sort(key=lambda p: str(p.get("lastUpdated") or ""), reverse=True)  # newest first
        # The limit is per retailer per DNSP, library plans included: a run with the same limit adds nothing
        counts: dict[str, int] = {}
        for summary in summaries:
            for d in wanted(summary, wanted_dnsps, customer, fuel):
                if (family(summary.get("planId", "")), d) in in_library:
                    counts[d] = counts.get(d, 0) + 1
        for summary in summaries:
            plan_id = summary.get("planId", "")
            on = wanted(summary, wanted_dnsps, customer, fuel)
            listed.update((family(plan_id), d) for d in on)
            known = [d for d in on if (family(plan_id), d) in in_library]
            picks = {d: wanted_match(summary, d, wanted_plans) for d in on}
            picks = {d: i for d, i in picks.items() if i is not None}
            for d, i in picks.items():
                if (family(plan_id), d) in in_library:
                    wanted_found[(i, d)] = wanted_found.get((i, d), 0) + 1
            asked = {d for d, i in picks.items() if (family(plan_id), d) not in in_library
                     and (not per_retailer or wanted_found.get((i, d), 0) < WANTED_PER_ENTRY)}
            new = [d for d in on if d not in known and (
                d in asked or not per_retailer or counts.get(d, 0) < per_retailer)]
            if not known and not new:
                continue
            time.sleep(pause)
            try:
                detail = fetch(f"{uri}/cds-au/v1/energy/plans/{quote(plan_id, safe='@')}", {"x-v": "3"})
            except Exception as err:  # noqa: BLE001
                report.failed.append(f"{plan_id}: {err}")
                continue
            contract = (detail.get("data") or {}).get("gasContract" if gas else "electricityContract") or {}
            if (contract.get("pricingModel") or "").upper() not in allowed:
                # Other pricing: only library plans (always re-checked, whatever pricing was asked for) and wanted
                # plans come in; new ones don't
                new = [d for d in new if d in asked]
                if not known and not new:
                    report.other_pricing += 1
                    continue
            data = detail.get("data") or {}
            why = wholesale_reason(plan_id, data.get("brandName") or "",
                                   f"{data.get('displayName') or ''} {data.get('description') or ''}")
            if why:
                report.skipped.append(f"{plan_id}: {data.get('displayName')!r} {why}: not a fixed-rate plan")
                listed.update((family(plan_id), d) for d in on)
                continue
            try:
                conversion = convert(detail, today, fuel=fuel)
            except CdrImportError as err:
                report.skipped.append(f"{plan_id}: {err}")
                unconverted[base_id(plan_id)] = str(err)
                continue
            report.skipped += [reason for reason in conversion.skipped if "unknown distributor" not in reason]
            if not conversion.plans and conversion.skipped:
                unconverted[base_id(plan_id)] = conversion.skipped[0].split("): ", 1)[-1]
            included = ((detail.get("data") or {}).get("geography") or {}).get("includedPostcodes")
            for plan in conversion.plans:
                if plan["dnsp"] not in known + new:
                    continue
                excluded_postcodes(plan, included, networks)
                fair_use.apply(plan, fair_use_table)
                result = validate_plan(plan, today=today)
                if not result.ok:
                    report.invalid.append(f"{plan_id} ({plan['dnsp']}): {'; '.join(result.errors[:3])}")
                    continue
                plan["plan_id"] = base_id(plan["plan_id"])
                incoming.append(plan)
                if plan["dnsp"] in new:
                    counts[plan["dnsp"]] = counts.get(plan["dnsp"], 0) + 1
                if plan["dnsp"] in asked:
                    key = (picks[plan["dnsp"]], plan["dnsp"])
                    wanted_found[key] = wanted_found.get(key, 0) + 1
        log(f"{path_name}: listed")
    report.wanted_missing = [f"{e['retailer']} {e['plan']} ({e['dnsp']})" for i, e in enumerate(wanted_plans)
                             if e["dnsp"] in wanted_dnsps and not wanted_found.get((i, e["dnsp"]))]

    incoming = consolidate(incoming)

    writes: dict[Path, dict[str, Any]] = {}
    taken: set[Path] = set()

    def add(plan: dict[str, Any]) -> Path:
        target = target_path(plan, taken)
        taken.add(target)
        writes[target] = plan
        return target

    def supersede(old: LibraryPlan, new: dict[str, Any], why: str, bucket: list[str], link: bool = False) -> None:
        fresh = keep_ids(old.plan, new)
        end = day_before(new["effective_from"]) if new["effective_from"] > old.plan["effective_from"] else today.isoformat()
        if reopenable(old.plan) and old.plan.get("effective_to"):
            end = min(end, old.plan["effective_to"])  # ended earlier (not listed): a new version doesn't extend it
        old.plan["effective_to"] = end
        writes[old.path] = old.plan
        if fresh:
            new["notes"] = f"{new['notes']} New meters (no matching period in the previous plan): {', '.join(fresh)}."
        target = add(new)
        if link:
            # A new plan ID isn't the same family: tell Home Assistant entries on the old plan where it went
            old.plan["replaced_by"] = str(target.relative_to(PLANS_DIR.parent))
        bucket.append(f"{new['retailer']} {new['plan']} ({new['dnsp']}): {why}, from {new['effective_from']} "
                      f"→ {target.name}" + (f"; new meters: {', '.join(fresh)}" if fresh else ""))

    matched: set[Path] = set()
    unmatched: list[dict[str, Any]] = []
    for plan in incoming:
        option = plan.get("feed_in_option")
        ids = plan_ids_of(plan)
        old = next((lp for i in ids if (lp := by_id.get((i, plan["dnsp"], option))) and lp.path not in matched),
                   None) or by_family.get((family(plan["plan_id"]), plan["dnsp"], option))
        if old is None and option is not None:
            # Converted before options were told apart: that file becomes the first option, the others are new
            earlier = by_id.get((plan["plan_id"], plan["dnsp"], None)) or by_family.get(
                (family(plan["plan_id"]), plan["dnsp"], None))
            if earlier is not None and earlier.path not in matched:
                old = earlier
        if old is None:
            unmatched.append(plan)
            continue
        matched.add(old.path)
        label = f"{plan['retailer']} {plan['plan']} ({plan['dnsp']}, {plan['plan_id']})"
        same_id = base_id(old.plan["plan_id"]) in plan_ids_of(plan)  # a merged plan: any of its IDs
        candidate = json.loads(json.dumps(plan))
        keep_ids(old.plan, candidate)
        revived = reopenable(old.plan)  # ended by us (no longer converting, or not listed): reopened in place
        if (same_id and same_pricing(old.plan, candidate) and old.plan.get("plan") == candidate.get("plan")
                and plan_ids_of(old.plan) == plan_ids_of(candidate) and not revived
                and old.plan.get("excluded_postcodes") == candidate.get("excluded_postcodes")):
            report.already.append(label)
        elif old.reviewed:
            report.reviewed_differs.append(f"{label}: Energy Made Easy now differs from the reviewed plan "
                                           f"{old.path.name}")
        elif same_id and (plan["effective_from"] <= old.plan["effective_from"] or revived
                          or same_pricing(old.plan, candidate)):
            # Same prices with a later date (or only the name changed) is the same plan: no new file
            keep_ids(old.plan, plan)
            plan["effective_from"] = old.plan["effective_from"]
            if same_pricing(old.plan, plan):  # people's confirmations still stand
                for key in ("confirmations", "problems"):
                    if old.plan.get(key):
                        plan[key] = old.plan[key]
            writes[old.path] = plan
            report.updated.append(f"{label}: {old.path.name}")
        else:
            why = "new prices" if same_id else f"new version of {old.plan['plan_id']}"
            supersede(old, plan, why, report.new_versions)

    # Still listed, but its data no longer converts: an incomplete library copy mustn't be offered (it under-prices
    # bills: library demand plans from before demand charges were read). Ended with the reason; offered again when
    # it converts. Reviewed and hand-made plans are only listed.
    for old in library:
        reason = unconverted.get(base_id(old.plan["plan_id"]))
        if old.path in matched or reason is None or (family(old.plan["plan_id"]), old.plan["dnsp"]) not in listed:
            continue
        label = f"{old.plan['retailer']} {old.plan['plan']} ({old.plan['dnsp']}, {old.plan['plan_id']})"
        matched.add(old.path)
        if old.reviewed:
            report.reviewed_differs.append(f"{label}: its Energy Made Easy data no longer converts ({reason})")
            continue
        if UNCONVERTIBLE in (old.plan.get("notes") or "") and old.plan.get("effective_to"):
            continue  # ended on an earlier run, still not converting
        old.plan["effective_to"] = today.isoformat()
        old.plan["notes"] = (f"{old.plan.get('notes') or ''} {UNCONVERTIBLE} ({reason}), so it isn't offered "
                             f"(checked {today.isoformat()}).").strip()
        writes[old.path] = old.plan
        report.unconvertible.append(f"{label}: {reason} ({old.path.name})")

    gone = [lp for lp in library if lp.path not in matched and (family(lp.plan["plan_id"]), lp.plan["dnsp"]) not in listed
            and not (NOT_LISTED in (lp.plan.get("notes") or "") and lp.plan.get("effective_to"))]  # ended already
    if report.failed:
        gone = []  # part of the list is missing: don't end plans that might still be there
    elif len(gone) > max(MAX_WITHDRAWN, WITHDRAWN_SHARE * len(library)):
        # Far more than a real week's changes: an empty or partial list, not retailers withdrawing plans
        report.failed.append(f"{len(gone)} of {len(library)} library plans looked withdrawn: too many to be real, "
                             "so none were ended")
        gone = []
    for old in gone:
        replacement = next((p for p in unmatched if all(
            p.get(k) == old.plan.get(k) for k in ("retailer", "plan", "dnsp", "customer_type"))), None)
        if old.reviewed:
            report.reviewed_differs.append(f"{old.plan['retailer']} {old.plan['plan']} ({old.plan['dnsp']}, "
                                           f"{old.plan['plan_id']}): not on Energy Made Easy any more ({old.path.name})")
            continue
        if replacement is not None:
            unmatched.remove(replacement)
            supersede(old, replacement, f"replaces {old.plan['plan_id']} (same name, new plan ID)", report.replaced,
                      link=True)
            continue
        old.plan["effective_to"] = today.isoformat()
        old.plan["notes"] = (f"{old.plan.get('notes') or ''} {NOT_LISTED} "
                             f"(checked {today.isoformat()}).").strip()
        writes[old.path] = old.plan
        report.withdrawn.append(f"{old.plan['retailer']} {old.plan['plan']} ({old.plan['dnsp']}, "
                                f"{old.plan['plan_id']}): {old.path.name}")

    ended = library_plans(wanted_dnsps, customer, today, fuel, ended_only=True) if unmatched else []
    for plan in unmatched:
        if (twin := ended_twin(plan, ended)) is not None:
            report.already.append(f"{plan['retailer']} {plan['plan']} ({plan['dnsp']}, {plan['plan_id']}): "
                                  f"still listed after it ended ({twin.path.name})")
            continue
        target = add(plan)
        report.written.append({**{k: plan[k] for k in ("retailer", "plan", "dnsp", "effective_from", "plan_id")},
                               "file": str(target.relative_to(PLANS_DIR.parent))})

    # Library files of siblings now merged into another plan: retired (deleted, listed in plans/retired.json with
    # the merged plan as replacement, as pruning does), so the plan isn't listed twice. Reviewed ones are only listed.
    retire: dict[str, dict[str, Any]] = {}
    for path, plan in list(writes.items()):
        ids = set(plan_ids_of(plan))
        if len(ids) < 2:
            continue
        for lp in library:
            if (lp.path == path or lp.path in writes or lp.plan["dnsp"] != plan["dnsp"]
                    or lp.plan.get("feed_in_option") != plan.get("feed_in_option")
                    or not set(plan_ids_of(lp.plan)) <= ids):
                continue
            label = f"{lp.plan['retailer']} {lp.plan['plan']} ({lp.plan['dnsp']}, {lp.plan['plan_id']})"
            matched.add(lp.path)
            if lp.reviewed:
                report.reviewed_differs.append(f"{label}: Energy Made Easy prices it the same as {path.name}, "
                                               "which now covers its plan ID")
                continue
            rel = str(lp.path.relative_to(PLANS_DIR.parent))
            retire[rel] = {"effective_to": today.isoformat(), "replaced_by": str(path.relative_to(PLANS_DIR.parent))}
            report.merged.append(f"{label}: now in {path.name}")
    if write:
        for path, plan in writes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(dump_json(plan), encoding="utf-8")
        if retire:
            retire_files(retire)
    return report


def retire_files(retire: dict[str, dict[str, Any]]) -> None:
    """Delete these library files, list them in plans/retired.json and drop their weekly check results (as
    scripts/prune_plans.py does)."""
    import prune_plans  # noqa: PLC0415  (only when siblings were merged)

    prune_plans.record_retired(retire, PLANS_DIR)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dnsp", action="append", default=[], help="distributor, as in the library (repeat)")
    parser.add_argument("--state", help="gas: every gas network in this state, or ALL for every state (instead of --dnsp)")
    parser.add_argument("--customer", choices=("residential", "business"), default="residential")
    parser.add_argument("--pricing", choices=tuple(PRICING), default="tou")
    parser.add_argument("--per-retailer", type=int, default=3,
                        help="newest plans per retailer per distributor (0: all)")
    parser.add_argument("--summary", type=Path, help="write a Markdown summary here, short enough for a PR")
    parser.add_argument("--summary-full", type=Path, help="write the whole summary here (lists not cut)")
    parser.add_argument("--dry-run", action="store_true", help="convert and report, write no plan files")
    parser.add_argument("--fuel", choices=("electricity", "gas"), default="electricity",
                        help="gas: Energy Made Easy's gas plans, --dnsp naming gas networks (2026-12-10)")
    args = parser.parse_args()

    known_dnsps = ({map_gas_distributor(name)[0] for name in GAS_DISTRIBUTORS} if args.fuel == "gas"
                   else {dnsp for _, dnsp, _ in DISTRIBUTORS})
    if args.state and args.fuel == "gas" and not args.dnsp:
        wanted_state = args.state.upper()  # ALL: every gas network (the weekly gas run, one listing per retailer)
        args.dnsp = sorted({network for name, state in GAS_DISTRIBUTORS.items() if wanted_state in ("ALL", state)
                            for network in [map_gas_distributor(name)[0]]})
    if not args.dnsp:
        parser.error("name a distributor with --dnsp (gas: or a state with --state)")
    unknown = [d for d in args.dnsp if d not in known_dnsps]
    if unknown:
        parser.error(f"unknown distributor(s) {unknown}; use one of: {', '.join(sorted(known_dnsps))}")

    report = run(eme.http_json, args.dnsp, args.customer, args.pricing, args.per_retailer, date.today(),
                 write=not args.dry_run, fuel=args.fuel)
    text = report.summary(args.dnsp, args.customer, args.pricing)
    print(text)
    if args.summary:
        args.summary.write_text(report.summary(args.dnsp, args.customer, args.pricing, max_chars=PR_BODY_MAX),
                                encoding="utf-8")
    if args.summary_full:
        args.summary_full.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
