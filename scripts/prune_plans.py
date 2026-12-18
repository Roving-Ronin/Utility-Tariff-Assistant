#!/usr/bin/env python3
"""Delete library plans that ended long ago, so the library doesn't grow forever.

A plan that ended more than RETENTION_MONTHS ago (13: a year of bills and the July repricing) is deleted,
whatever its review status: nobody can pick it any more, and everyone on it has their own copy in Home Assistant
(an entry keeps its plan). Kept: files on scripts/keep_plans.json (the tests' reference plans, and any the
maintainer lists). Git history keeps every deleted file.

Each deleted file goes in plans/retired.json with when it ended and the plan that replaced it (following a chain
of retired plans to one still in the library), so Home Assistant can still offer that replacement to an entry on
a deleted plan (`replaced_by` was on the deleted file). Facts only.

    python scripts/prune_plans.py --dry-run   # list what would go
    python scripts/prune_plans.py             # delete, update plans/retired.json and print a summary
    (then run scripts/build_index.py)
"""

from __future__ import annotations

import argparse
from datetime import UTC, date, datetime
from pathlib import Path
import sys
from typing import Any

from _common import PLANS_DIR, REPO_ROOT, dump_json, every_plan_file, load_json

RETENTION_MONTHS = 13
KEEP_FILE = Path(__file__).resolve().parent / "keep_plans.json"


def months_before(day: date, months: int) -> date:
    """The same day `months` months earlier (the month's last day when it has fewer days)."""
    year, month = divmod(day.year * 12 + day.month - 1 - months, 12)
    month += 1
    for d in (day.day, 30, 29, 28):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    raise ValueError(day)


def load_keep() -> set[str]:
    return set(load_json(KEEP_FILE).get("keep") or []) if KEEP_FILE.exists() else set()


def to_prune(today: date, keep: set[str]) -> dict[str, dict[str, Any]]:
    """Library plans (repo path -> plan) that ended before the retention cut-off and aren't kept."""
    cutoff = months_before(today, RETENTION_MONTHS).isoformat()
    out = {}
    for path in every_plan_file():
        rel = path.relative_to(REPO_ROOT).as_posix()
        plan = load_json(path)
        if rel not in keep and plan.get("effective_to") and plan["effective_to"] < cutoff:
            out[rel] = plan
    return out


def retire(pruned: dict[str, dict[str, Any]], previous: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """plans/retired.json's entries: earlier ones plus these, each replacement followed to a plan still there."""
    entries = dict(previous.get("plans") or {})
    for rel, plan in pruned.items():
        entry = {"ended": plan["effective_to"]}
        if isinstance(plan.get("replaced_by"), str):
            entry["replaced_by"] = plan["replaced_by"]
        entries[rel] = entry
    for entry in entries.values():  # a replacement that's retired too: follow it on
        seen = set()
        while (target := entry.get("replaced_by")) in entries and target not in seen:
            seen.add(target)
            if (onward := entries[target].get("replaced_by")) is None:
                entry.pop("replaced_by")
                break
            entry["replaced_by"] = onward
    return dict(sorted(entries.items()))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="list what would be deleted, change nothing")
    parser.add_argument("--summary", type=Path, help="write a Markdown summary here (the pull request's body)")
    args = parser.parse_args()
    today = datetime.now(UTC).date()
    pruned = to_prune(today, load_keep())
    lines = [f"Plans that ended before {months_before(today, RETENTION_MONTHS)} ({RETENTION_MONTHS} months ago) "
             f"are deleted: **{len(pruned)}**. Each is listed in `plans/retired.json` with its replacement; "
             "git history keeps the files. Home Assistant entries on them keep their own copy.", ""]
    lines += [f"- `{rel}` (ended {plan['effective_to']})" for rel, plan in sorted(pruned.items())]
    print("\n".join(lines))
    if args.summary:
        args.summary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if args.dry_run or not pruned:
        return 0
    record_retired(pruned)
    return 0


def record_retired(pruned: dict[str, dict[str, Any]], plans_dir: Path = PLANS_DIR) -> None:
    """Delete these library files (paths from the repo root, each plan with `effective_to` and any `replaced_by`),
    list them in plans/retired.json and drop their weekly check results. Shared with the importer, which retires a
    sibling's file when its plan is merged into another."""
    retired_path = plans_dir / "retired.json"
    previous = load_json(retired_path) if retired_path.exists() else {}
    retired_path.write_text(dump_json({
        "format": "uta_retired_plans",
        "version": 1,
        "updated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "plans": retire(pruned, previous),
    }), encoding="utf-8")
    for rel in pruned:
        (plans_dir.parent / rel).unlink(missing_ok=True)
    checks = plans_dir / "checks.json"  # their weekly Energy Made Easy results go with them
    if checks.exists():
        data = load_json(checks)
        data["plans"] = {k: v for k, v in (data.get("plans") or {}).items() if k not in pruned}
        checks.write_text(dump_json(data), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
