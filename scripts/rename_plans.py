#!/usr/bin/env python3
"""Rename library files to the short plan part (maintainer 2026-12-02): the plan's name without the retailer, state
or network, which the file name already has. 'CovaU-CovaUBasicsResidentialTOUCL1-NSW-EssentialEnergy-20260701.json'
becomes 'CovaU-BasicsResidentialTOUCL1-NSW-EssentialEnergy-20260701.json'; a second plan with the same name
gets its plan ID after a dash ('CovaU-BasicsResidentialTOUCL1-COV1118748SRE1-NSW-...'). A file name is never handed
to another plan: a name in use or in plans/retired.json is skipped (the plan ID form, else the file stays).

Only importer-made plans (source EME) move, never a file on scripts/keep_plans.json. Each old path goes in
plans/retired.json with `renamed` and `replaced_by`, so Home Assistant entries pinned to it follow it (silently,
when the prices are the same), and its weekly check result moves with it. Run again: nothing left to move.

    python scripts/rename_plans.py --dry-run
    python scripts/rename_plans.py && python scripts/build_index.py
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import PLANS_DIR, dump_json, every_plan_file, load_json, plan_relpath, slug  # noqa: E402
import import_eme_plans as importer  # noqa: E402
import prune_plans  # noqa: E402


def wanted_slug(plan: dict[str, Any]) -> str:
    """The plan part the importer gives a new file now (before any plan ID is added for a clash)."""
    if option := slug(plan.get("feed_in_option")):
        suffix = f"FITOption{option}"
        return importer.file_slug(plan, without_option=True)[:importer.SLUG_LENGTH - len(suffix)] + suffix
    return importer.file_slug(plan)[:importer.SLUG_LENGTH] or "Plan"


def plan_moves(plans_dir: Path = PLANS_DIR, keep: set[str] | None = None,
               retired: set[str] | None = None) -> dict[str, str]:
    """Old path -> new path (from the repo root) for every file whose name should change."""
    root = plans_dir.parent
    keep = prune_plans.load_keep() if keep is None else keep
    plans = {f.relative_to(root).as_posix(): json.loads(f.read_text(encoding="utf-8")) for f in every_plan_file(plans_dir)}
    movable = {rel: p for rel, p in plans.items()
               if (p.get("source") or {}).get("type") == "EME" and rel not in keep and p.get("plan_id")}
    wanted: dict[str, list[str]] = {}
    for rel, plan in movable.items():
        target = (Path(plans_dir.name) / plan_relpath(plan, wanted_slug(plan))).as_posix()
        wanted.setdefault(target, []).append(rel)
    # A file name is never given to another plan: not one in use, nor one in plans/retired.json, whose entries
    # Home Assistant follows (the 2026-12-02 run gave siblings each other's names, 55 of them)
    retired = set(retired_paths(plans_dir)) if retired is None else retired
    used = set(plans) | retired
    moves: dict[str, str] = {}
    given: set[str] = set()
    for target, rels in sorted(wanted.items()):
        # The plain name goes to the file that has it already, else the one without a plan ID in its name
        rels.sort(key=lambda r: (r != target, slug(movable[r]["plan_id"]) in Path(r).name, len(r), r))
        for rel in rels:
            plan = movable[rel]
            with_id = (Path(plans_dir.name) / plan_relpath(plan, importer.with_plan_id(plan, wanted_slug(plan)))).as_posix()
            new = next((n for n in (target, with_id) if n == rel or (n not in used and n not in given)), rel)
            given.add(new)
            if new != rel:
                moves[rel] = new
    return moves


def retired_paths(plans_dir: Path = PLANS_DIR) -> dict[str, Any]:
    path = plans_dir / "retired.json"
    return dict((load_json(path) if path.exists() else {}).get("plans") or {})


def apply_moves(moves: dict[str, str], plans_dir: Path = PLANS_DIR, today: str | None = None) -> None:
    """Move the files, list the old paths in plans/retired.json and carry their weekly check results."""
    root = plans_dir.parent
    today = today or datetime.now(UTC).date().isoformat()
    contents = {old: (root / old).read_bytes() for old in moves}
    for old in moves:
        (root / old).unlink()
    for old, new in moves.items():
        (root / new).parent.mkdir(parents=True, exist_ok=True)
        (root / new).write_bytes(contents[old])
    retired_path = plans_dir / "retired.json"
    data = load_json(retired_path) if retired_path.exists() else {"format": "uta_retired_plans", "version": 1}
    entries = dict(data.get("plans") or {})
    for entry in entries.values():  # a retired plan replaced by a file that moved: follow it
        if entry.get("replaced_by") in moves:
            entry["replaced_by"] = moves[entry["replaced_by"]]
    entries.update({old: {"renamed": today, "replaced_by": new} for old, new in moves.items()})
    data.update({
        "format": "uta_retired_plans", "version": 1,
        "updated_at": datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "plans": dict(sorted(entries.items())),
    })
    retired_path.write_text(dump_json(data), encoding="utf-8")
    checks = plans_dir / "checks.json"
    if checks.exists():
        data = load_json(checks)
        rows = data.get("plans") or {}
        data["plans"] = dict(sorted({moves.get(k, k): v for k, v in rows.items()}.items()))
        checks.write_text(dump_json(data), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="list the moves, change nothing")
    args = parser.parse_args()
    moves = plan_moves()
    for old, new in sorted(moves.items()):
        print(f"{old} -> {Path(new).name}")
    print(f"{len(moves)} files {'would move' if args.dry_run else 'moved'}")
    if moves and not args.dry_run:
        apply_moves(moves)
    return 0


if __name__ == "__main__":
    sys.exit(main())
