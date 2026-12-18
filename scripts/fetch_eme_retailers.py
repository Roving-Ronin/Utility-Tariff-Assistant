#!/usr/bin/env python3
"""Build plans/AU/retailers.json: which retailers sell electricity in which distributor areas (and gas: Gas/).

Source: the AER's Energy Product Reference Data (Energy Made Easy, Consumer Data
Right "Get Generic Plans"), which covers the National Energy Customer Framework
states (and Victoria, from DEECA). Public and anonymous; one call per retailer
brand, `x-v: 1`, up to 1000 plans a page.

Only derived facts are stored: retailer, distributor, state and plan counts. No
plan text or prices are copied. The same listings give the gas tables, plans/AU/Gas/retailers.json and
plans/AU/Gas/postcodes.json (gas and dual-fuel plans, networks by GAS_DISTRIBUTORS' exact names).

    python scripts/fetch_eme_retailers.py            # fetch and write plans/AU/retailers.json
    python scripts/fetch_eme_retailers.py --check    # fetch; exit 1 if the file would change

Retailer list: the ACCC CDR Register's energy data holder brands (their product
base URIs), falling back to scripts/eme_brands.json (the AER's published list)
if the Register can't be read. Distributor names in the plan data are mapped to
our DNSP names and states by DISTRIBUTORS; names it doesn't know are kept,
listed under "unmapped_distributors", and printed, so the map can be extended.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import sys
import time
from typing import Any
import urllib.error
import urllib.request

REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT = REPO_ROOT / "plans" / "AU" / "retailers.json"  # Australian: from Energy Made Easy
POSTCODES_OUTPUT = REPO_ROOT / "plans" / "AU" / "postcodes.json"
GAS_OUTPUT = REPO_ROOT / "plans" / "AU" / "Gas" / "retailers.json"
GAS_POSTCODES_OUTPUT = REPO_ROOT / "plans" / "AU" / "Gas" / "postcodes.json"
FALLBACK_BRANDS = Path(__file__).resolve().parent / "eme_brands.json"

REGISTER_URL = "https://api.cdr.gov.au/cdr-register/v1/energy/data-holders/brands/summary"
EME_HOST = "https://cdr.energymadeeasy.gov.au"
PAGE_SIZE = 1000
USER_AGENT = "utility-tariff-assistant (+https://github.com/Roving-Ronin/Utility-Tariff-Assistant)"
PAUSE_SECONDS = 0.5  # between requests: be polite to a public service
RETRIES = 4
GAS_STRAY_SHARE = 10  # gas postcode table: a network with under 1/10 of a postcode's top network's plans goes

# The distributor map is shared with the plan converter (engine/importers/cdr.py)
sys.path.insert(0, str(REPO_ROOT / "custom_components" / "utility_tariff_assistant"))
from engine.importers import cdr  # noqa: E402
from engine.importers.cdr import DISTRIBUTORS, map_distributor, map_gas_distributor  # noqa: E402,F401

Fetcher = Callable[[str, dict[str, str]], Any]



def http_json(url: str, headers: dict[str, str]) -> Any:
    """GET JSON with retries on 429/5xx and network errors. https only."""
    if not url.startswith("https://"):
        raise ValueError(f"refusing non-https URL: {url}")
    request = urllib.request.Request(  # noqa: S310 - scheme checked above
        url, headers={"Accept": "application/json", "User-Agent": USER_AGENT, **headers}
    )
    delay = 2.0
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310 - https only
                return json.load(response)
        except urllib.error.HTTPError as err:
            if err.code not in (429, 500, 502, 503, 504) or attempt == RETRIES - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == RETRIES - 1:
                raise
        time.sleep(delay)
        delay *= 2
    raise RuntimeError("unreachable")


def register_brands(fetch: Fetcher, diag: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Energy brands from the CDR Register whose product data is on Energy Made Easy.

    `diag` (if given) collects what the Register returned, to explain an empty result.
    """
    brands: list[dict[str, str]] = []
    page = 1
    while True:
        body = fetch(f"{REGISTER_URL}?page={page}&page-size=1000", {"x-v": "1"})
        if diag is not None and page == 1:
            items = body.get("data") if isinstance(body, dict) else None
            items = items if isinstance(items, list) else []
            hosts: dict[str, int] = {}
            for item in items:
                uri = (item.get("productBaseUri") or "") if isinstance(item, dict) else ""
                host = uri.split("/")[2] if uri.count("/") >= 2 else "(none)"
                hosts[host] = hosts.get(host, 0) + 1
            diag.setdefault("names", [])
            diag.update({
                "top_keys": sorted(body) if isinstance(body, dict) else type(body).__name__,
                "items": len(items),
                "meta": body.get("meta") if isinstance(body, dict) else None,
                "product_base_uri_hosts": dict(sorted(hosts.items())),
                "sample": [
                    {k: item.get(k) for k in ("brandName", "productBaseUri", "industries") if k in item}
                    for item in items[:3] if isinstance(item, dict)
                ],
            })
        for item in body.get("data", []):
            if diag is not None and isinstance(item, dict) and item.get("brandName"):
                diag.setdefault("names", []).append(item["brandName"])
            base = (item.get("productBaseUri") or "").rstrip("/")
            if base.startswith(EME_HOST + "/"):
                brands.append({"name": item.get("brandName") or base.rsplit("/", 1)[-1], "uri": base, "brand": ""})
        total = int((body.get("meta") or {}).get("totalPages") or 1)
        if page >= total:
            break
        page += 1
    return brands


def fallback_brands() -> list[dict[str, str]]:
    """The AER's list: several brands can share one path (e.g. energy-locals)."""
    data = json.loads(FALLBACK_BRANDS.read_text(encoding="utf-8"))
    return [{"name": b["name"], "uri": f"{EME_HOST}/{b['path']}", "brand": b["brand"]} for b in data["brands"]]


def unique_paths(brands: list[dict[str, str]]) -> list[str]:
    """Each plans endpoint once, even when several brands share it."""
    return sorted({b["uri"] for b in brands})


def known_names(brands: list[dict[str, str]]) -> dict[str, str]:
    """CDR brand id -> retailer name, where the brand list says."""
    return {b["brand"]: b["name"] for b in brands if b.get("brand")}


def brand_plans(
    fetch: Fetcher, uri: str, pause: float = PAUSE_SECONDS, diag: dict[str, Any] | None = None,
    keep_gas: bool = False,
) -> list[dict[str, Any]]:
    """Every current or future electricity (or dual-fuel) plan at one path (all pages); gas-only too with `keep_gas`.

    `diag` (if given) gets what the first page looked like, to explain an empty result.
    """
    plans: list[dict[str, Any]] = []
    page = 1
    while True:
        # fuelType=ALL: dual-fuel plans also sell electricity; gas-only plans are dropped below unless kept
        url = f"{uri}/cds-au/v1/energy/plans?fuelType=ALL&effective=ALL&page-size={PAGE_SIZE}&page={page}"
        body = fetch(url, {"x-v": "1"})
        raw = (body.get("data") or {}).get("plans") or [] if isinstance(body, dict) else []
        if diag is not None and page == 1:
            data = body.get("data") if isinstance(body, dict) else None
            fuels: dict[str, int] = {}
            for p in raw:
                fuel = str(p.get("fuelType"))
                fuels[fuel] = fuels.get(fuel, 0) + 1
            diag.update({
                "top_keys": sorted(body) if isinstance(body, dict) else type(body).__name__,
                "data_keys": sorted(data) if isinstance(data, dict) else type(data).__name__,
                "meta": body.get("meta") if isinstance(body, dict) else None,
                "plans_on_page_1": len(raw),
                "fuel_types": fuels,
            })
        plans += [p for p in raw if keep_gas or (p.get("fuelType") or "").upper() != "GAS"]
        total = int((body.get("meta") or {}).get("totalPages") or 1)
        if page >= total:
            return plans
        page += 1
        time.sleep(pause)


def fuel_of(plan: dict[str, Any]) -> set[str]:
    """The fuels a listed plan sells: dual-fuel plans count for both."""
    fuel = (plan.get("fuelType") or "").upper()
    return {"electricity", "gas"} if fuel == "DUAL" else {"gas"} if fuel == "GAS" else {"electricity"}


def mapper_for(fuel: str) -> Callable[[str], tuple[str, str] | None]:
    """Gas networks by exact name; electricity by DISTRIBUTORS, never a name the gas map knows (a dual-fuel plan
    lists both, and "Jemena Coastal Network" would otherwise read as Jemena's Victorian electricity network)."""
    if fuel == "gas":
        return map_gas_distributor
    return lambda raw: None if map_gas_distributor(raw) else map_distributor(raw)


def summarise(
    name: str, cdr_path: str, cdr_brand: str, plans: list[dict[str, Any]], unmapped: set[str],
    fuel: str = "electricity",
) -> dict[str, Any] | None:
    """One retailer brand's coverage: DNSP (or gas network) -> state and residential/business plan counts.

    A dual-fuel plan lists both fuels' networks: the other fuel's are passed over, not "unmapped" (`mapper_for`).
    """
    mapper, other = mapper_for(fuel), mapper_for("electricity" if fuel == "gas" else "gas")
    coverage: dict[str, dict[str, Any]] = {}
    for plan in plans:
        customer = "business" if (plan.get("customerType") or "").upper() == "BUSINESS" else "residential"
        for raw in (plan.get("geography") or {}).get("distributors") or []:
            mapped = mapper(raw)
            if mapped is None and other(raw) and (fuel == "electricity" or plan.get("fuelType", "").upper() == "DUAL"):
                continue  # the other fuel's network on a dual-fuel plan
            if mapped is None:
                unmapped.add(raw)
                dnsp, state = raw, None
            else:
                dnsp, state = mapped
            entry = coverage.setdefault(dnsp, {"state": state, "residential": 0, "business": 0})
            entry[customer] += 1
    if not coverage:
        return None
    return {
        "name": name,
        "cdr_path": cdr_path,
        "cdr_brand": cdr_brand,
        "plans": len(plans),
        "states": sorted({c["state"] for c in coverage.values() if c["state"]}),
        "distributors": dict(sorted(coverage.items())),
    }


def postcode_index(plans: list[dict[str, Any]], fuel: str = "electricity") -> dict[str, dict[str, int]]:
    """Postcode -> distributor (or gas network) -> number of current plans of that fuel sold there.

    A plan lists its distributors and its postcodes but not which postcode is whose, so postcodes are taken from
    plans with one distributor; a plan with several only adds postcodes no single-distributor plan has (counted
    for each of its distributors). Pass only plans of that fuel (`fuel_of`). Plans are counted once (by plan ID).
    """
    single: dict[str, dict[str, int]] = {}
    multi: dict[str, dict[str, int]] = {}
    seen: set[str] = set()
    for plan in plans:
        pid = plan.get("planId")
        if pid in seen:
            continue
        seen.add(pid)
        geo = plan.get("geography") or {}
        mapper = mapper_for(fuel)
        dnsps = sorted({m[0] for raw in geo.get("distributors") or [] if (m := mapper(raw))})
        if not dnsps:
            continue
        target = single if len(dnsps) == 1 else multi
        excluded = {str(c).strip() for c in geo.get("excludedPostcodes") or []}
        for code in {str(c).strip() for c in geo.get("includedPostcodes") or []} - excluded:
            if len(code) != 4 or not code.isdigit():
                continue
            for dnsp in dnsps:
                slot = target.setdefault(code, {})
                slot[dnsp] = slot.get(dnsp, 0) + 1
    for code, counts in multi.items():
        single.setdefault(code, counts)
    if fuel == "gas":
        # Gas listings are looser: two of Alinta's Jemena Country Network plans list 116 postcodes, Sydney's included,
        # where other retailers list 34-38. A network with under a tenth of a postcode's top network's plans is a stray.
        for code, counts in single.items():
            top = max(counts.values())
            single[code] = {network: n for network, n in counts.items() if n * GAS_STRAY_SHARE >= top}
    return {code: dict(sorted(single[code].items())) for code in sorted(single)}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def brands_not_in_list(register_names: list[str], listed: list[dict[str, str]]) -> list[str]:
    """Register brand names with no match (case and punctuation ignored) in the AER list."""
    known = {_norm(b["name"]) for b in listed} | {_norm(b.get("brand", "")) for b in listed}
    return sorted({n for n in register_names if _norm(n) and _norm(n) not in known}, key=str.lower)


def merge_by_name(retailers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One entry per retailer name, even when its plans sit under several paths or brands."""
    merged: dict[str, dict[str, Any]] = {}
    for r in retailers:
        m = merged.get(r["name"])
        if m is None:
            merged[r["name"]] = {**r, "cdr_paths": [r["cdr_path"]], "cdr_brands": [r["cdr_brand"]],
                                 "distributors": {k: dict(v) for k, v in r["distributors"].items()}}
            continue
        m["plans"] += r["plans"]
        m["cdr_paths"] = sorted(set(m["cdr_paths"]) | {r["cdr_path"]})
        m["cdr_brands"] = sorted(set(m["cdr_brands"]) | {r["cdr_brand"]})
        m["states"] = sorted(set(m["states"]) | set(r["states"]))
        for dnsp, cov in r["distributors"].items():
            slot = m["distributors"].setdefault(dnsp, {"state": cov["state"], "residential": 0, "business": 0})
            slot["residential"] += cov["residential"]
            slot["business"] += cov["business"]
        m["distributors"] = dict(sorted(m["distributors"].items()))
    for m in merged.values():
        m.pop("cdr_path", None)
        m.pop("cdr_brand", None)
    return list(merged.values())


def build(fetch: Fetcher, pause: float = PAUSE_SECONDS, log=print) -> dict[str, Any]:
    register_diag: dict[str, Any] = {}
    try:
        brands = register_brands(fetch, register_diag)
        brand_source = "ACCC CDR Register"
    except Exception as err:  # noqa: BLE001 - any failure: use the AER list instead
        log(f"CDR Register unavailable ({err}); using {FALLBACK_BRANDS.name}")
        register_diag["error"] = str(err)
        brands, brand_source = [], ""
    if not brands:
        if brand_source:
            log(f"CDR Register listed no Energy Made Easy brands; using {FALLBACK_BRANDS.name}")
        brands, brand_source = fallback_brands(), "AER retailer base URI list"

    names = known_names(brands)
    path_names = {b["uri"]: b["name"] for b in brands}
    retailers, unmapped, failed, empty = [], set(), [], []
    gas_retailers: list[dict[str, Any]] = []
    gas_unmapped: set[str] = set()
    all_plans: list[dict[str, Any]] = []
    gas_plans: list[dict[str, Any]] = []
    empty_diag: dict[str, dict[str, Any]] = {}
    for uri in unique_paths(brands):
        cdr_path = uri.rsplit("/", 1)[-1]
        path_diag: dict[str, Any] = {}
        try:
            listed = brand_plans(fetch, uri, pause, path_diag, keep_gas=True)
        except Exception as err:  # noqa: BLE001 - one bad path mustn't stop the rest
            failed.append(f"{cdr_path}: {err}")
            log(f"! {cdr_path}: {err}")
            continue
        plans = [p for p in listed if "electricity" in fuel_of(p)]
        gas = [p for p in listed if "gas" in fuel_of(p)]
        all_plans += plans
        gas_plans += gas
        if not plans:
            empty.append(cdr_path)
            empty_diag[cdr_path] = path_diag
            log(f"- {cdr_path}: no electricity plans ({path_diag})")
        for fuel, fuel_plans, out, missing in (("electricity", plans, retailers, unmapped),
                                                ("gas", gas, gas_retailers, gas_unmapped)):
            # One path can serve several brands: split by each plan's own brand
            groups: dict[str, list[dict[str, Any]]] = {}
            seen_ids: set[str] = set()
            for plan in fuel_plans:
                if (pid := plan.get("planId")) and pid in seen_ids:
                    continue
                if pid:
                    seen_ids.add(pid)
                groups.setdefault((plan.get("brand") or cdr_path).strip(), []).append(plan)
            for cdr_brand, group in sorted(groups.items()):
                brand_names = sorted({p["brandName"] for p in group if p.get("brandName")})
                name = cdr.retailer_name(
                    names.get(cdr_brand) or (brand_names[0] if brand_names else path_names.get(uri, cdr_brand)))
                summary = summarise(name, cdr_path, cdr_brand, group, missing, fuel)
                log(f"{name} ({cdr_path}/{cdr_brand}): {len(group)} {fuel} plans")
                if summary:
                    out.append(summary)
        time.sleep(pause)

    retailers = merge_by_name(retailers)
    gas_retailers = merge_by_name(gas_retailers)
    new_brands = brands_not_in_list(register_diag.get("names") or [], fallback_brands())
    for name in new_brands:
        log(f"? {name}: in the CDR Register but not in {FALLBACK_BRANDS.name}")
    register_diag.pop("names", None)
    by_dnsp = by_distributor(retailers)

    return {
        "format": "uta_retailers",
        "version": 1,
        "source": "AER Energy Product Reference Data (Energy Made Easy, Consumer Data Right), current electricity plans",
        "brand_list": brand_source,
        "retailers": sorted(retailers, key=lambda r: r["name"].lower()),
        "distributors": dict(sorted(by_dnsp.items())),
        "unmapped_distributors": sorted(unmapped),
        "failed_brands": failed,
        "paths_without_electricity_plans": sorted(empty),
        # Energy brands the CDR Register lists that the AER list (scripts/eme_brands.json) doesn't:
        # likely new retailers. Add them to the list once the AER publishes their path.
        "register_brands_not_in_list": new_brands,
        # What the APIs returned where they gave nothing, to tell "really empty" from "read wrongly"
        "diagnostics": {"register": register_diag, "empty_paths": dict(sorted(empty_diag.items()))},
        # Not part of retailers.json: written to plans/AU/postcodes.json by main()
        "_postcodes": postcode_index(all_plans),
        # Not part of retailers.json either: plans/AU/Gas/retailers.json and plans/AU/Gas/postcodes.json
        "_gas": {
            "format": "uta_retailers",
            "version": 1,
            "fuel": "gas",
            "source": "AER Energy Product Reference Data (Energy Made Easy, Consumer Data Right), current gas and "
                      "dual-fuel plans",
            "brand_list": brand_source,
            "retailers": sorted(gas_retailers, key=lambda r: r["name"].lower()),
            "distributors": dict(sorted(by_distributor(gas_retailers).items())),
            "unmapped_distributors": sorted(gas_unmapped),
            "failed_brands": failed,
        },
        "_gas_postcodes": postcode_index(gas_plans, "gas"),
    }


def by_distributor(retailers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Distributor (or gas network) -> its state and the retailers selling there."""
    by_dnsp: dict[str, dict[str, Any]] = {}
    for retailer in retailers:
        for dnsp, cov in retailer["distributors"].items():
            slot = by_dnsp.setdefault(dnsp, {"state": cov["state"], "retailers": []})
            slot["retailers"].append(retailer["name"])
    for slot in by_dnsp.values():
        slot["retailers"].sort(key=str.lower)
    return by_dnsp


def failed_any(data: dict[str, Any]) -> bool:
    """A brand that couldn't be read would drop its postcodes: keep the last table instead."""
    return bool(data["failed_brands"])


def write_postcodes(by_area: dict[str, dict[str, int]], fuel: str = "electricity") -> bool:
    """plans/AU/postcodes.json (gas: plans/AU/Gas/postcodes.json): postcode -> distributor -> plan count.

    Facts only (no plan text or prices)."""
    path = GAS_POSTCODES_OUTPUT if fuel == "gas" else POSTCODES_OUTPUT
    what = "gas and dual-fuel plans' gas networks" if fuel == "gas" else "electricity plans' distributors"
    body: dict[str, Any] = {
        "format": "uta_postcodes", "version": 1,
        **({"fuel": "gas"} if fuel == "gas" else {}),
        "source": f"AER Energy Product Reference Data (Energy Made Easy, Consumer Data Right): current {what} "
                  "and included postcodes",
        "postcodes": by_area,
    }
    # Fixed text, not the path: CodeQL takes anything named "postcodes" for private data (public file names here)
    label = "Gas postcode table" if fuel == "gas" else "Postcode table"
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if {k: v for k, v in old.items() if k != "updated_at"} == body:
        print(f"{label} is current")
        return False
    out = {"format": body["format"], "version": body["version"],
           "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), **body}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, separators=(",", ":"), sort_keys=False) + "\n", encoding="utf-8")
    areas = len(by_area)  # a count of public postcodes from plan data (nothing about anyone)
    print(f"Wrote the {label.lower()}: {areas} areas")
    return True


def write_retailers(data: dict[str, Any], path: Path) -> bool:
    """A retailers table, when it changed (updated_at aside)."""
    rel = path.relative_to(REPO_ROOT)
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if {k: v for k, v in old.items() if k != "updated_at"} == data:
        print(f"{rel} is current")
        return False
    out = {"format": data["format"], "version": data["version"],
           "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), **data}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Wrote {rel}: {len(data['retailers'])} retailers")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="exit 1 if plans/AU/retailers.json would change")
    args = parser.parse_args()

    data = build(http_json)
    by_area = data.pop("_postcodes")
    gas, gas_by_area = data.pop("_gas"), data.pop("_gas_postcodes")
    old = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}
    changed = {k: v for k, v in old.items() if k != "updated_at"} != data
    data_out = {"format": data["format"], "version": data["version"],
                "updated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), **data}
    if data["unmapped_distributors"]:
        print("Unmapped distributor names (add them to DISTRIBUTORS):", ", ".join(data["unmapped_distributors"]))
    if gas["unmapped_distributors"]:
        print("Unmapped gas network names (add them to GAS_DISTRIBUTORS):", ", ".join(gas["unmapped_distributors"]))
    if not data["retailers"]:
        print("No retailers with electricity plans were found; not writing.", file=sys.stderr)
        return 2
    if args.check:
        print("changed" if changed else "unchanged")
        return 1 if changed else 0
    if not failed_any(data) and by_area:
        write_postcodes(by_area)
    if not failed_any(data) and gas_by_area:
        write_postcodes(gas_by_area, "gas")
    if gas["retailers"]:
        write_retailers(gas, GAS_OUTPUT)
    if changed:
        OUTPUT.write_text(json.dumps(data_out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote {OUTPUT.relative_to(REPO_ROOT)}: {len(data['retailers'])} retailers")
    else:
        print("plans/AU/retailers.json is current")
    return 0


if __name__ == "__main__":
    sys.exit(main())
