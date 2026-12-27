#!/usr/bin/env python3
"""Record feedback from the plan browser on a library plan (run by the Plan feedback workflow).

    python scripts/plan_feedback.py confirm plans/AU/Electricity/NSW/X.json --by octocat --issue 42
    python scripts/plan_feedback.py problem plans/AU/Electricity/NSW/X.json --issue 43
    python scripts/plan_feedback.py withdrawn --ids "COV803337MR COV803338MR" --issue 44 --result out.json

confirm: someone on the plan says it matches their bill. Adds them to `confirmations` (once per
GitHub account); at CONFIRMATIONS_NEEDED people it clears `needs_review`, so the plan shows as Confirmed.
problem: a "Report a problem" correction. Sets `needs_review` again, adds the issue to `problems` and
notes it. Confirmations are kept as history, but only those after the latest problem count.
withdrawn: "No longer available on Energy Made Easy" (maintainer 2026-12-04). Each named plan (a library file,
or plan IDs) is looked up in its retailer's current list on Energy Made Easy's data feed: a plan none of whose
IDs' families is listed any more is ended today (`effective_to`, a note), as the weekly import would; one still
listed (or listed in a newer version) is left alone. Only importer-made plans (source EME) can be checked.

The path must be a library plan file (plans/<country>/<Fuel>/<region>/<Retailer>/<name>.json). Prints what happened.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import REPO_ROOT, dump_json  # noqa: E402

# plans/<CC>/<Fuel>/<REGION>/<Retailer>/<name>.json; an older link without the fuel folder is mapped (current_path)
from engine.library_paths import PLAN_PATH, current_path  # noqa: E402
LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
CONFIRMATIONS_NEEDED = 2


def current_confirmations(plan: dict) -> list[dict]:
    """Confirmations since the latest reported problem (issue numbers only go up)."""
    last_problem = max((p.get("issue", 0) for p in plan.get("problems") or []), default=0)
    return [c for c in plan.get("confirmations") or [] if c.get("issue", 0) > last_problem]


class FeedbackError(ValueError):
    pass


def plan_file(relative: str, root: Path = REPO_ROOT) -> Path:
    relative = current_path(relative)  # a link from before the fuel folders (2026-12-10)
    if not PLAN_PATH.match(relative):
        raise FeedbackError(f"not a library plan file: {relative!r}")
    path = (root / relative).resolve()
    if not path.is_file():
        # Renamed (scripts/rename_plans.py)? plans/retired.json names where it went
        retired = root / "plans" / "retired.json"
        entry = (json.loads(retired.read_text(encoding="utf-8")).get("plans") or {}).get(relative) or {} \
            if retired.is_file() else {}
        moved = entry.get("replaced_by") if entry.get("renamed") else None
        moved = current_path(moved) if isinstance(moved, str) else None
        if moved and PLAN_PATH.match(moved):
            path = (root / moved).resolve()
    if not path.is_relative_to((root / "plans").resolve()) or not path.is_file():
        raise FeedbackError(f"no such library plan: {relative}")
    return path


def confirm(path: Path, by: str, issue: int, today: date) -> str:
    if not LOGIN.match(by):
        raise FeedbackError(f"not a GitHub user name: {by!r}")
    plan = json.loads(path.read_text(encoding="utf-8"))
    if any(c.get("by", "").lower() == by.lower() for c in current_confirmations(plan)):
        return f"{by} has already confirmed {path.name}"
    plan.setdefault("confirmations", []).append({"date": today.isoformat(), "by": by, "issue": issue})
    count = len(current_confirmations(plan))
    if count >= CONFIRMATIONS_NEEDED:
        plan["needs_review"] = False
    _write(path, plan)
    state = "Confirmed" if count >= CONFIRMATIONS_NEEDED else f"{CONFIRMATIONS_NEEDED - count} more needed"
    return f"{path.name}: confirmed by {by} ({count} of {CONFIRMATIONS_NEEDED}, {state})"


def problem(path: Path, issue: int, today: date) -> str:
    plan = json.loads(path.read_text(encoding="utf-8"))
    plan["needs_review"] = True
    problems = plan.setdefault("problems", [])
    if not any(p.get("issue") == issue for p in problems):
        problems.append({"date": today.isoformat(), "issue": issue})
    note = f"Problem reported in #{issue} ({today.isoformat()})."
    if note not in (plan.get("notes") or ""):
        plan["notes"] = f"{plan.get('notes') or ''} {note}".strip()
    _write(path, plan)
    return f"{path.name}: back to Needs review (#{issue})"


def _write(path: Path, plan: dict) -> None:
    # Keep the feedback next to needs_review, where people look for it
    feedback = ("confirmations", "problems")
    ordered = {}
    for key, value in plan.items():
        if key in feedback:
            continue
        ordered[key] = value
        if key == "needs_review":
            ordered.update({k: plan[k] for k in feedback if k in plan})
    ordered.update({k: plan[k] for k in feedback if k in plan and k not in ordered})
    path.write_text(dump_json(ordered), encoding="utf-8")


PLAN_ID = re.compile(r"^[A-Z0-9]{6,30}(?:@[A-Z]{2,5})?$")
MAX_IDS = 20


def _library() -> dict[Path, dict]:
    import _common

    # Every fuel: gas plans come from Energy Made Easy too
    return {path: json.loads(path.read_text(encoding="utf-8")) for path in _common.every_plan_file()}


def withdrawn(files: list[Path], ids: list[str], issue: int, today: date, fetch=None,
              library: dict[Path, dict] | None = None) -> dict:
    """End the named plans Energy Made Easy no longer lists. Returns what happened, for the issue's reply:
    {ended, listed, unchecked, unknown, failed} (plan labels; ids not in the library)."""
    import fetch_eme_retailers as eme
    import import_eme_plans as importer
    from engine.importers import cdr
    from engine.plan_ids import clean_plan_id, plan_ids_of

    fetch = fetch or eme.http_json
    library = _library() if library is None else library
    wanted = {clean_plan_id(i) for i in ids}
    found = {path: plan for path, plan in library.items()
             if path.resolve() in {f.resolve() for f in files}
             or wanted & {clean_plan_id(i) for i in plan_ids_of(plan)}}
    known = {clean_plan_id(i) for plan in found.values() for i in plan_ids_of(plan)}
    result = {"ended": [], "listed": [], "unchecked": [], "unknown": sorted(wanted - known), "failed": []}
    lists: dict[str, set[str] | None] = {}  # plans endpoint -> plan ID families it lists (None: couldn't read)

    def families(uri: str) -> set[str] | None:
        if uri not in lists:
            try:
                data = fetch(f"{uri}/cds-au/v1/energy/plans?fuelType=ALL&effective=CURRENT&page-size=1000&page=1",
                             {"x-v": "1"})
                lists[uri] = {importer.family(p["planId"]) for p in (data.get("data") or {}).get("plans") or []
                              if p.get("planId")}
            except Exception:  # noqa: BLE001 - reported on the issue
                lists[uri] = None
        return lists[uri]

    brands = eme.fallback_brands()
    for path, plan in sorted(found.items()):
        label = f"{plan.get('retailer')} {plan.get('plan')} ({plan.get('dnsp') or plan.get('region')}, " \
                f"{plan.get('plan_id')})"
        if plan.get("effective_to") and plan["effective_to"] <= today.isoformat():
            continue  # already ended
        if (plan.get("source") or {}).get("type") != "EME":
            result["unchecked"].append(label)
            continue
        named = [b["uri"] for b in brands
                 if cdr.retailer_name(b["name"]).lower() == cdr.retailer_name(plan.get("retailer")).lower()]
        uris = sorted(set(named)) or eme.unique_paths(brands)
        seen = [families(uri) for uri in uris]
        if any(f is None for f in seen):
            result["failed"].append(label)
            continue
        if any(importer.family(i) in f for f in seen for i in plan_ids_of(plan)):
            result["listed"].append(label)
            continue
        plan["effective_to"] = today.isoformat()
        plan["notes"] = (f"{plan.get('notes') or ''} Not on Energy Made Easy any more (reported in issue "
                         f"#{issue}, checked {today.isoformat()}).").strip()
        path.write_text(dump_json(plan), encoding="utf-8")
        result["ended"].append(label)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=("confirm", "problem", "withdrawn"))
    parser.add_argument("file", nargs="?", default="")
    parser.add_argument("--by", default="")
    parser.add_argument("--issue", type=int, required=True)
    parser.add_argument("--ids", default="", help="withdrawn: plan IDs, separated by spaces")
    parser.add_argument("--result", help="withdrawn: write what happened here (JSON)")
    args = parser.parse_args()
    if args.action == "withdrawn":
        ids = [i for i in args.ids.split() if PLAN_ID.match(i)][:MAX_IDS]
        try:
            files = [plan_file(args.file)] if args.file else []
        except FeedbackError as err:
            print(f"::error::{err}")
            return 1
        if not files and not ids:
            print("::error::no library file or plan ID to check")
            return 1
        result = withdrawn(files, ids, args.issue, date.today())
        print(json.dumps(result, indent=2))
        if args.result:
            Path(args.result).write_text(json.dumps(result), encoding="utf-8")
        return 0
    try:
        path = plan_file(args.file)
        message = confirm(path, args.by, args.issue, date.today()) if args.action == "confirm" else problem(
            path, args.issue, date.today())
    except FeedbackError as err:
        print(f"::error::{err}")
        return 1
    print(message)
    return 0


if __name__ == "__main__":
    sys.exit(main())
