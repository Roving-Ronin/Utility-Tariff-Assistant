"""The plan library against the Utility Tariff Engine: the schema and the engine's reading of real plans.

The engine's own tests live in Roving-Ronin/Utility-Tariff-Engine; these check the library's data with it.
"""

from __future__ import annotations

import json

import pytest
from conftest import PLANS, read_json

from engine import SCHEMA_PATH, gas
from engine.model import load_plan

jsonschema = pytest.importorskip("jsonschema")


def library_plans():
    # Plans live in plans/<country>/<Fuel>/<region>/<Retailer>/; files directly in plans/, a country's folder and
    # plans/index/ are generated data
    return sorted(p for p in PLANS.glob("*/*/*/*/*.json") if p.parents[3].name.isupper())  # every fuel


def test_schema_is_valid_draft_2020_12():
    jsonschema.Draft202012Validator.check_schema(json.loads(SCHEMA_PATH.read_text()))


def test_library_plans_match_schema():
    """Every library plan against the schema, with one validator built once (one per plan took ~38 ms each: most
    of the suite, and every import runs it). Failures list each file and its first problem."""
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text()))
    plans = library_plans()
    failures = []
    for path in plans:
        problem = next(iter(validator.iter_errors(read_json(path))), None)
        if problem is not None:
            failures.append(f"{path.relative_to(PLANS)}: {'/'.join(map(str, problem.absolute_path))}: {problem.message}")
    assert plans
    assert not failures, "\n".join(failures)


def test_blocks_from_a_library_gas_plan():
    path = next(p for p in sorted((PLANS / "AU" / "Gas").rglob("*.json"))
                if len(json.loads(p.read_text())["import"]["periods"][0].get("tiers") or []) >= 3)
    plan = load_plan(json.loads(path.read_text()))
    period = plan.stream("import").periods[0]
    blocks = gas.blocks_from_tiers(period.tiers)
    assert blocks[-1].up_to is None and all(b.up_to for b in blocks[:-1])
    assert [b.rate for b in blocks] == [t["rate"] for t in json.loads(path.read_text())["import"]["periods"][0]["tiers"]]
