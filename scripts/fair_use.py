#!/usr/bin/env python3
"""Fair use notes (maintainer 2026-12-23): a retailer's fair use policy limits a plan's free usage without a price, and
Energy Made Easy's data doesn't carry it, so `plans/AU/fair_use.json` (hand-kept) names the retailers, the plans it
covers (a name pattern; `free_period_only`: plans with a $0 import period), the policy's link and what it says. Each
matching plan gets one note, "Fair use (<retailer>'s policy, <url>): <what it says>", in place of any older one.

The importer adds it to every plan it writes; this script brings the library's files up to date (notes only, so
reviewed plans too: their prices aren't touched):

    python scripts/fair_use.py            # list the plans that would change
    python scripts/fair_use.py --write    # write them
    python scripts/fair_use.py --check    # exit 1 if any plan's note is missing or out of date (the Plans workflow)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TABLE = ROOT / "plans" / "AU" / "fair_use.json"
PREFIX = "Fair use ("
# A note we wrote: the link in brackets, then one sentence (`load` refuses a note with a full stop of its own)
NOTE = re.compile(r"\s*Fair use \([^)]*\): [^.]*\.")


def load(path: Path = TABLE) -> list[dict[str, Any]]:
    data = json.loads(path.read_text())
    if data.get("format") != "uta_fair_use":
        raise ValueError(f"{path}: not a uta_fair_use file")
    for entry in data["retailers"]:
        if "." in entry["note"] or ")" in entry["url"]:
            raise ValueError(f"{path}: {entry['retailer']}: the note can't have a full stop, nor the link a bracket")
    return data["retailers"]


def has_free_period(plan: dict[str, Any]) -> bool:
    for period in (plan.get("import") or {}).get("periods") or []:
        if period.get("rate") == 0 or any(t.get("rate") == 0 for t in period.get("tiers") or []):
            return True
    return False


def policy_for(plan: dict[str, Any], table: list[dict[str, Any]]) -> dict[str, Any] | None:
    if plan.get("fuel", "electricity") != "electricity":
        return None
    for entry in table:
        if plan.get("retailer") != entry["retailer"]:
            continue
        if entry.get("plans") and not re.search(entry["plans"], plan.get("plan") or "", re.IGNORECASE):
            continue
        if entry.get("free_period_only") and not has_free_period(plan):
            continue
        return entry
    return None


def note_for(entry: dict[str, Any]) -> str:
    return f"{PREFIX}{entry['retailer']}'s policy, {entry['url']}): {entry['note']}."


def apply(plan: dict[str, Any], table: list[dict[str, Any]]) -> bool:
    """Put the plan's fair use note in its notes (replacing an older one; removing one that no longer applies).
    True if the notes changed."""
    old = plan.get("notes") or ""
    entry = policy_for(plan, table)
    text = NOTE.sub("", old).strip()
    if entry:
        text = f"{text} {note_for(entry)}".strip()
    if text == old:
        return False
    if text:
        plan["notes"] = text
    else:
        plan.pop("notes", None)
    return True


def main() -> int:
    sys.path.insert(0, str(ROOT / "scripts"))
    from _common import every_plan_file  # noqa: PLC0415

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write", action="store_true")
    group.add_argument("--check", action="store_true")
    args = parser.parse_args()
    table = load()
    changed = []
    for path in every_plan_file():
        plan = json.loads(path.read_text())
        if apply(plan, table):
            changed.append(path)
            if args.write:
                path.write_text(json.dumps(plan, indent=2, ensure_ascii=False) + "\n")
    for path in changed:
        print(path.relative_to(ROOT))
    print(f"{len(changed)} plans {'written' if args.write else 'to change'}", file=sys.stderr)
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    sys.exit(main())
