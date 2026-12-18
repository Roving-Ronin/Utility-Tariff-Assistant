#!/usr/bin/env python3
"""Check every current library plan against Energy Made Easy, and write plans/checks.json.

For each library plan with a plan ID (outside WA, which isn't on Energy Made Easy) that hasn't ended: is the plan
still listed, and does Energy Made Easy's copy, converted the same way as the importer converts it, price the
same? Prices are compared half hour by half hour (scripts/check_cdr_conversion.compare_plans: a Wednesday and a
Sunday in January and July, import and export, with caps unused and used up) plus the supply charge.

plans/checks.json keeps facts only (status, date, number of differing time ranges), never plan text or prices:

    {"plans": {"plans/AU/Electricity/NSW/....json": {"status": "matches" | "differs" | "not_listed" | "not_converted",
                                         "checked": "2026-12-07", "differences": 3}}}

Nothing in the library changes: the weekly imports update plans that changed, and a reviewed plan that differs
is for the maintainer. "Matches Energy Made Easy" isn't "confirmed": Energy Made Easy can be wrong (CovaU's AEST).

    python scripts/check_eme_plans.py                 # every state
    python scripts/check_eme_plans.py --region NSW    # one state (keeps the others' results)
    python scripts/check_eme_plans.py --region NSW --results nsw.json   # one state's results only, for --merge
    python scripts/check_eme_plans.py --merge nsw.json qld.json         # several states' results into checks.json

At ~1 s a plan, ~22,000 plans would pass GitHub's 6-hour job limit, so the workflow checks each state in its own
job (--results) and merges them in one commit (--merge).
"""

from __future__ import annotations

import argparse
from datetime import UTC, date, datetime
from pathlib import Path
import sys
import time
from typing import Any
from collections.abc import Callable
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch_eme_retailers as eme  # noqa: E402  (http_json, brand list; also puts the engine on sys.path)
from _common import PLANS_DIR, REPO_ROOT, dump_json, every_plan_file, load_json  # noqa: E402
from check_cdr_conversion import compare_plans  # noqa: E402
from engine.plan_ids import plan_ids_of  # noqa: E402
from engine.importers.cdr import convert  # noqa: E402

CHECKS_PATH = PLANS_DIR / "checks.json"
NOT_ON_EME = {"WA"}  # WA's plans come from Synergy and Horizon Power, not Energy Made Easy
STATUSES = ("matches", "differs", "not_listed", "not_converted")


def base_id(plan_id: str) -> str:
    return (plan_id or "").split("@", 1)[0]


def to_check(today: date, region: str | None = None) -> dict[str, dict[str, Any]]:
    """Library plans to check, by repo path: a plan ID, on Energy Made Easy's states, not ended. Every fuel (gas
    2026-12-11)."""
    out = {}
    for path in every_plan_file():
        plan = load_json(path)
        if not plan.get("plan_id") or plan.get("region") in NOT_ON_EME:
            continue
        if region and plan.get("region") != region:
            continue
        if plan.get("effective_to") and plan["effective_to"] < today.isoformat():
            continue
        out[path.relative_to(REPO_ROOT).as_posix()] = plan
    return out


def same_network(converted: list[dict[str, Any]], plan: dict[str, Any]) -> dict[str, Any] | None:
    """Energy Made Easy's copy for this plan's network (and feed-in option, a plan of its own)."""
    return next((c for c in converted if c.get("dnsp") == plan.get("dnsp")
                 and c.get("feed_in_option") == plan.get("feed_in_option")), None)


def run(fetch: Callable[[str, dict[str, str]], Any], today: date, region: str | None = None,
        pause: float = eme.PAUSE_SECONDS, log=print) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """(results by plan path, failures). Plans whose detail couldn't be read get no result (the last one stays)."""
    plans = to_check(today, region)
    if not plans:  # a state with no library plans yet: nothing to look up
        return {}, []
    wanted = {i for p in plans.values() for i in plan_ids_of(p)}  # a merged plan: every ID it stands for
    where: dict[str, tuple[str, str]] = {}  # plan ID -> its brand's endpoint, and the ID as listed ("…@EME")
    failed: list[str] = []
    for uri in eme.unique_paths(eme.fallback_brands()):
        try:
            listing = fetch(f"{uri}/cds-au/v1/energy/plans?fuelType=ALL&effective=CURRENT&page-size=1000&page=1",
                            {"x-v": "1"})
        except Exception as err:  # noqa: BLE001
            failed.append(f"{uri.rsplit('/', 1)[-1]}: plan list: {err}")
            continue
        for summary in (listing.get("data") or {}).get("plans") or []:
            if (pid := base_id(summary.get("planId", ""))) in wanted:
                where.setdefault(pid, (uri, summary["planId"]))
        time.sleep(pause)
    stamp = today.isoformat()
    results: dict[str, dict[str, Any]] = {}
    # By plan ID and fuel: a dual-fuel plan's one ID is converted once for each fuel's library plan
    details: dict[tuple[str, str], list[dict[str, Any]] | None] = {}
    raw: dict[str, Any] = {}
    for path, plan in sorted(plans.items()):
        # Its first ID on the list (a merged plan's siblings are priced the same, so any one checks it)
        pid = next((i for i in plan_ids_of(plan) if i in where), base_id(plan["plan_id"]))
        if pid not in where:
            if not failed:  # "not listed" only when every list was read
                results[path] = {"status": "not_listed", "checked": stamp}
            continue
        fuel = plan.get("fuel") or "electricity"
        if (pid, fuel) not in details and pid in raw:
            details[(pid, fuel)] = convert(raw[pid], today, fuel=fuel).plans if raw[pid] is not None else None
        if (pid, fuel) not in details:
            time.sleep(pause)
            try:
                uri, listed_id = where[pid]  # the detail is asked for by the ID as listed, suffix and all
                detail = fetch(f"{uri}/cds-au/v1/energy/plans/{quote(listed_id, safe='@')}", {"x-v": "3"})
            except Exception as err:  # noqa: BLE001
                failed.append(f"{pid}: {err}")
                raw[pid] = details[(pid, fuel)] = None
                continue
            raw[pid] = detail
            details[(pid, fuel)] = convert(detail, today, fuel=fuel).plans
        converted = details[(pid, fuel)]
        if converted is None:
            continue
        theirs = same_network(converted, plan)
        if theirs is None:
            results[path] = {"status": "not_converted", "checked": stamp}
            continue
        try:
            diffs = compare_plans(plan, theirs, today)
        except Exception as err:  # noqa: BLE001  (a plan the resolver can't read: report it, keep going)
            failed.append(f"{path}: compare: {err}")
            continue
        results[path] = {"status": "differs" if diffs else "matches", "checked": stamp,
                         **({"differences": len(diffs)} if diffs else {})}
        if diffs:
            log(f"DIFFERS {path}: " + "; ".join(diffs[:5]) + (" …" if len(diffs) > 5 else ""))
    return results, failed


def merge(previous: dict[str, Any], results: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """This run's results over the last ones; results for files no longer in the library are dropped."""
    existing = {p.relative_to(REPO_ROOT).as_posix() for p in every_plan_file()}
    merged = {k: v for k, v in (previous.get("plans") or {}).items() if k in existing}
    merged.update(results)
    return dict(sorted(merged.items()))


def write_checks(results: dict[str, dict[str, Any]]) -> None:
    previous = load_json(CHECKS_PATH) if CHECKS_PATH.exists() else {}
    data = {
        "format": "uta_eme_checks",
        "version": 1,
        "updated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "source": "Library plans checked against the AER's Energy Product Reference Data (Energy Made Easy)",
        "plans": merge(previous, results),
    }
    CHECKS_PATH.write_text(dump_json(data), encoding="utf-8")


def report(results: dict[str, dict[str, Any]], failed: list[str]) -> None:
    counts = {s: sum(1 for r in results.values() if r["status"] == s) for s in STATUSES}
    print(f"Checked {len(results)} plan(s): " + ", ".join(f"{n} {s.replace('_', ' ')}" for s, n in counts.items()))
    for line in failed:
        print(f"FAILED {line}")
    if failed:
        print(f"::warning::{len(failed)} plan list(s) or plan(s) couldn't be read; their last results are kept")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--region", help="only this state's plans (others keep their last result)")
    parser.add_argument("--results", type=Path, help="write this run's results here instead of plans/checks.json")
    parser.add_argument("--merge", type=Path, nargs="+", metavar="RESULTS",
                        help="merge --results files into plans/checks.json (no lookups)")
    args = parser.parse_args()
    if args.merge:
        results: dict[str, dict[str, Any]] = {}
        for path in args.merge:
            results.update(load_json(path).get("plans") or {})
        write_checks(results)
        print(f"Merged {len(results)} result(s) from {len(args.merge)} file(s) into plans/checks.json")
        return 0
    today = datetime.now(UTC).date()
    results, failed = run(eme.http_json, today, args.region)
    if args.results:
        args.results.write_text(dump_json({"region": args.region, "plans": results, "failed": failed}),
                                encoding="utf-8")
    else:
        write_checks(results)
    report(results, failed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
