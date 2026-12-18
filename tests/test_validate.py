from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path

import pytest
from conftest import PLANS, REPO_ROOT, minimal_plan, read_json

from engine import validate_plan

SCHEMA = REPO_ROOT / "custom_components" / "utility_tariff_assistant" / "schema" / "tariff-plan.schema.json"


def errors_of(plan) -> str:
    return " | ".join(validate_plan(plan).errors)


def with_import(*periods):
    return minimal_plan(**{"import": {"periods": list(periods)}})


DEFAULT = {"id": "anytime", "name": "Anytime", "rate": 0.30, "default": True}


def window(start, end, days="all"):
    return {"days": days, "start": start, "end": end}


def test_seed_plan_is_valid(solarmax_data):
    result = validate_plan(solarmax_data, today=date(2026, 11, 4))
    assert result.ok, result.errors
    assert result.warnings == []


def test_minimal_plan_is_valid():
    assert validate_plan(minimal_plan()).ok


def test_overlap_is_reported_with_first_minute():
    plan = with_import(
        {"id": "a", "name": "A", "rate": 0.1, "windows": [window("10:00", "12:00")]},
        {"id": "b", "name": "B", "rate": 0.2, "windows": [window("11:30", "13:00")]},
        DEFAULT,
    )
    assert "periods 'a' and 'b' overlap, first at mon 11:30" in errors_of(plan)


def test_wrapping_windows_overlap_after_midnight():
    plan = with_import(
        {"id": "a", "name": "A", "rate": 0.1, "windows": [window("22:00", "02:00")]},
        {"id": "b", "name": "B", "rate": 0.2, "windows": [window("01:00", "03:00")]},
        DEFAULT,
    )
    assert "first at mon 01:00" in errors_of(plan)


def test_same_times_on_different_days_do_not_overlap():
    plan = with_import(
        {"id": "a", "name": "A", "rate": 0.1, "windows": [window("10:00", "12:00", "weekdays")]},
        {"id": "b", "name": "B", "rate": 0.2, "windows": [window("10:00", "12:00", "weekends")]},
        DEFAULT,
    )
    assert validate_plan(plan).ok


@pytest.mark.parametrize(
    ("periods", "message"),
    [
        ([{"id": "a", "name": "A", "rate": 0.1, "windows": [window("10:00", "12:00")]}], "found 0"),
        ([DEFAULT, dict(DEFAULT, id="other")], "found 2"),
        ([dict(DEFAULT, windows=[window("10:00", "12:00")])], "must not have windows"),
        ([{"id": "a", "name": "A", "rate": 0.1}, DEFAULT], "required on every period except the default"),
        ([{"id": "a", "name": "A", "rate": 0.1, "windows": [window("00:00", "00:00")]}, DEFAULT], "use all_day"),
        ([{"id": "a", "name": "A", "rate": 0.1, "windows": [window("00:00", "24:00")]}, DEFAULT], "use all_day"),
        ([{"id": "a", "name": "A", "rate": 0.1, "windows": [window("9:00", "12:00")]}, DEFAULT], "must be HH:MM"),
        ([{"id": "a", "name": "A", "rate": 0.1, "windows": [window("10:00", "25:00")]}, DEFAULT], "must be HH:MM"),
        ([{"id": "A", "name": "A", "rate": 0.1, "windows": [window("10:00", "12:00")]}, DEFAULT], "lowercase"),
        ([{"id": "a", "name": "A", "windows": [window("10:00", "12:00")]}, DEFAULT], "exactly one of rate or tiers"),
        ([dict(DEFAULT, rate=0.1, tiers=[{"up_to_kwh": 1, "rate": 0}, {"rate": 1}])], "exactly one of rate or tiers"),
    ],
)
def test_period_rules(periods, message):
    assert message in errors_of(with_import(*periods))


@pytest.mark.parametrize(
    ("tiers", "message"),
    [
        ([{"up_to_kwh": 10, "rate": 0}], "at least two tiers"),
        ([{"up_to_kwh": 10, "rate": 0}, {"up_to_kwh": 20, "rate": 1}], "last tier must not have up_to_kwh"),
        ([{"rate": 0}, {"rate": 1}], "required, a number above 0"),
        ([{"up_to_kwh": 20, "rate": 0}, {"up_to_kwh": 10, "rate": 1}, {"rate": 2}], "larger than the previous"),
        ([{"up_to_kwh": 10, "rate": 0, "use_period": "anytime"}, {"rate": 1}], "exactly one of rate or use_period"),
        ([{"up_to_kwh": 10, "rate": 0}, {"use_period": "missing"}], "no period 'missing'"),
    ],
)
def test_tier_rules(tiers, message):
    capped = {"id": "free", "name": "Free", "tiers": tiers, "windows": [window("11:00", "14:00")]}
    assert message in errors_of(with_import(capped, DEFAULT))


def test_use_period_loop():
    a = {"id": "a", "name": "A", "tiers": [{"up_to_kwh": 1, "rate": 0}, {"use_period": "b"}], "windows": [window("10:00", "11:00")]}
    b = {"id": "b", "name": "B", "tiers": [{"up_to_kwh": 1, "rate": 0}, {"use_period": "a"}], "windows": [window("12:00", "13:00")]}
    assert "loop" in errors_of(with_import(a, b, DEFAULT))


def test_seasons_rules():
    plan = with_import(
        {"id": "a", "name": "A", "rate": 0.1, "windows": [dict(window("10:00", "12:00"), seasons=["winter"])]},
        DEFAULT,
    )
    plan["seasons"] = {"summer": [12, 1, 2], "shoulder": [2, 3]}
    errors = errors_of(plan)
    assert "season 'winter' is not defined" in errors
    assert "month 2 is already in season 'summer'" in errors


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("timezone", "Australia/Gotham", "unknown time zone"),
        ("country", "Australia", "2-letter ISO"),
        ("effective_to", "2026-01-01", "before effective_from"),
        ("effective_from", "202x-10-03", "not a valid date"),
        ("format", "energy_manager_custom_tariff", "must be 'ha_tariff_plan'"),
        ("plan_ids", ["X1"], "two or more different plan IDs"),
        ("plan_ids", ["X1", "X1"], "two or more different plan IDs"),
        ("plan_ids", ["X2", "X1"], "must start with plan_id"),
        ("excluded_postcodes", ["258"], "4-digit postcodes"),
        ("excluded_postcodes", "2580", "4-digit postcodes"),
    ],
)
def test_top_level_rules(field, value, message):
    assert message in errors_of(minimal_plan(**{field: value}))


def test_merged_plan_ids_are_valid():
    assert not errors_of(minimal_plan(plan_id="X1", plan_ids=["X1", "X2"]))


def test_excluded_postcodes_are_valid():
    assert not errors_of(minimal_plan(excluded_postcodes=["2580", "2620"]))


def test_warnings_do_not_fail():
    plan = minimal_plan()
    plan["import"]["periods"][0]["rate"] = 2.5
    plan["export"]["periods"][0]["rate"] = -0.02
    result = validate_plan(plan, today=date(2028, 1, 1))
    assert result.ok
    text = " | ".join(result.warnings)
    assert "above 2.0" in text and "negative" in text and "more than 12 months" in text


def test_demand_rules():
    plan = minimal_plan(
        demand=[
            {
                "id": "peak_demand",
                "name": "Peak demand",
                "rate": 0.23452,
                "unit": "per_kw_per_day",
                "windows": [window("14:00", "20:00", "weekdays")],
                "measure": {"interval_minutes": 30, "method": "max", "over": "month"},
            }
        ]
    )
    assert validate_plan(plan).ok
    bad = copy.deepcopy(plan)
    bad["demand"][0]["measure"] = {"method": "mean_of_top_n", "interval_minutes": 7}
    errors = errors_of(bad)
    assert "required for mean_of_top_n" in errors and "must be 5, 15, 30 or 60" in errors


# ----- JSON Schema agreement ------------------------------------------------

jsonschema = pytest.importorskip("jsonschema")


def library_plans() -> list[Path]:
    # Plans live in plans/<country>/<region>/<Retailer>/; files directly in plans/, a country's folder and
    # plans/index/ are generated data
    return sorted(p for p in PLANS.glob("*/*/*/*/*.json") if p.parents[3].name.isupper())  # every fuel


def test_schema_is_valid_draft_2020_12():
    jsonschema.Draft202012Validator.check_schema(json.loads(SCHEMA.read_text()))


def test_library_plans_match_schema():
    """Every library plan against the schema, with one validator built once (one per plan took ~38 ms each: most
    of the suite, and every import runs it). Failures list each file and its first problem."""
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text()))
    plans = library_plans()
    failures = []
    for path in plans:
        problem = next(iter(validator.iter_errors(read_json(path))), None)
        if problem is not None:
            failures.append(f"{path.relative_to(PLANS)}: {'/'.join(map(str, problem.absolute_path))}: {problem.message}")
    assert plans
    assert not failures, "\n".join(failures)


def test_unknown_top_level_fields_are_reported_not_refused():
    # Older releases must still load library plans that gain information fields (confirmations, problems)
    result = validate_plan(minimal_plan(colour="blue"))
    assert result.ok
    assert any("unknown fields ['colour'] (ignored)" in w for w in result.warnings)
    period = minimal_plan()
    period["import"]["periods"][0]["colour"] = "blue"  # inside a plan, unknown fields still fail
    assert not validate_plan(period).ok


def test_gas_plans():
    """Version 2: fuel gas, unit MJ, blocks in up_to_mj, usage only (2026-12-10)."""
    plan = {**minimal_plan(), "version": 2, "fuel": "gas", "unit": "MJ"}
    plan.pop("export")
    plan["import"] = {"periods": [{"id": "usage", "name": "Usage", "default": True, "tier_reset": "day",
                                   "tiers": [{"up_to_mj": 20.7, "rate": 0.054}, {"rate": 0.034}]}]}
    assert validate_plan(plan).ok
    assert "version: must be 2 for gas plans" in validate_plan({**plan, "version": 1}).errors
    assert any("unit" in e for e in validate_plan({**plan, "unit": "kWh"}).errors)
    assert any("export" in e for e in validate_plan({**plan, "export": {"periods": [{"id": "x", "name": "X", "rate": 0.1,
                                                                                     "default": True}]}}).errors)
    kwh = {**plan, "import": {"periods": [{"id": "usage", "name": "Usage", "default": True,
                                           "tiers": [{"up_to_kwh": 20.7, "rate": 0.054}, {"rate": 0.034}]}]}}
    assert not validate_plan(kwh).ok  # gas blocks are in MJ
    assert not validate_plan({**plan, "fuel": "water"}).ok


def water_plan() -> dict:
    plan = {**minimal_plan(), "version": 3, "fuel": "water", "unit": "kL",
            "supply_charge": {"rate": 258.27, "unit": "per_year"}}
    plan.pop("export")
    plan["import"] = {"periods": [{"id": "usage", "name": "Usage", "default": True, "tier_reset": "day",
                                   "tiers": [{"up_to_kl": 0.548, "rate": 2.94}, {"rate": 5.91}]}]}
    return plan


def test_water_plans():
    """Version 3: fuel water, unit kL, steps in up_to_kl, usage only, the access charge per day, quarter or year
    (2026-12-11)."""
    plan = water_plan()
    assert validate_plan(plan).ok
    assert validate_plan({**plan, "supply_charge": {"rate": 26.65, "unit": "per_quarter"}}).ok
    assert "version: must be 3 for water plans" in validate_plan({**plan, "version": 2}).errors
    assert any("unit" in e for e in validate_plan({**plan, "unit": "MJ"}).errors)
    assert any("export" in e for e in validate_plan({**plan, "export": {"periods": [{"id": "x", "name": "X", "rate": 0.1,
                                                                                     "default": True}]}}).errors)
    mj = {**plan, "import": {"periods": [{"id": "usage", "name": "Usage", "default": True,
                                          "tiers": [{"up_to_mj": 0.548, "rate": 2.94}, {"rate": 5.91}]}]}}
    assert not validate_plan(mj).ok  # water steps are in kL
    # Perth: steps over the bill year
    yearly = copy.deepcopy(plan)
    yearly["import"]["periods"][0]["tier_reset"] = "year"
    assert validate_plan(yearly).ok
    # ... water only; and a quarterly or yearly fixed charge is water's
    gas = {**minimal_plan(), "version": 2, "fuel": "gas", "unit": "MJ", "import": copy.deepcopy(plan["import"])}
    gas.pop("export")
    gas["import"]["periods"][0]["tiers"] = [{"up_to_mj": 20, "rate": 0.05}, {"rate": 0.03}]
    gas["import"]["periods"][0]["tier_reset"] = "year"
    assert not validate_plan(gas).ok
    assert not validate_plan({**minimal_plan(), "supply_charge": {"rate": 300, "unit": "per_year"}}).ok
    # Water costs several dollars a kL: no units warning below 15
    assert not validate_plan(plan).warnings
    dear = copy.deepcopy(plan)
    dear["import"]["periods"][0]["tiers"][1]["rate"] = 59.1
    assert any("per kL" in w for w in validate_plan(dear).warnings)


def test_water_schema():
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text()))
    plan = water_plan()
    assert not list(validator.iter_errors(plan))
    assert list(validator.iter_errors({**plan, "version": 1}))
    assert list(validator.iter_errors({**minimal_plan(), "supply_charge": {"rate": 300, "unit": "per_year"}}))
    yearly = copy.deepcopy(plan)
    yearly["import"]["periods"][0]["tier_reset"] = "year"
    assert not list(validator.iter_errors(yearly))
