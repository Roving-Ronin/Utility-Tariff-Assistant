"""scripts/rename_plans.py and the importer's file names: the plan part without the retailer, state or network."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import import_eme_plans as importer  # noqa: E402
import rename_plans  # noqa: E402

from engine.plan_names import short_plan_name  # noqa: E402


@pytest.mark.parametrize(("retailer", "name", "expected"), [
    ("CovaU", "CovaU Basics Residential TOU + CL1", "BasicsResidentialTOUCL1"),
    ("CovaU", "SolarMax NSW Essential Residential TOU", "SolarMaxResidentialTOU"),
    ("GEE Energy", "GEE Smart Value TOU CL1", "SmartValueTOUCL1"),
    ("Origin Energy", "Origin Go Variable", "GoVariable"),
    ("Red Energy", "Qantas Red Saver Bundled Demand", "QantasRedSaverBundledDemand"),
    ("CovaU", "CovaU", "CovaU"),  # nothing left: the whole name
    ("ENGIE", "NSW - ENGIE - Perks Elec", "PerksElec"),  # state and retailer dropped, dashes spaced
    ("ENGIE", "SA - ENGIE - Solar Gas", "SolarGas"),
])
def test_file_slug(retailer, name, expected):
    assert importer.file_slug({"retailer": retailer, "plan": name}) == expected


def test_entry_titles_still_drop_the_customer_type():
    plan = {"retailer": "CovaU", "plan": "SolarMax NSW Essential Residential TOU"}
    assert short_plan_name(plan) == "SolarMax TOU"
    assert short_plan_name(plan, keep_customer_type=True) == "SolarMax Residential TOU"


def write_plan(plans_dir: Path, rel: str, **fields) -> None:
    plan = {"country": "AU", "region": "NSW", "retailer": "CovaU", "dnsp": "Essential Energy",
            "effective_from": "2026-07-01", "source": {"type": "EME"}, **fields}
    path = plans_dir.parent / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan), encoding="utf-8")


def test_moves_are_recorded_and_clashes_keep_their_plan_id(tmp_path):
    plans_dir = tmp_path / "plans"
    folder = "plans/AU/Electricity/NSW/CovaU/"
    plain = folder + "CovaU-CovaUBasicsResidentialTOUCL1-NSW-EssentialEnergy-20260701.json"
    second = folder + "CovaU-CovaUBasicsResidentialTOUCL1COV1118748SRE1-NSW-EssentialEnergy-20260701.json"
    done = folder + "CovaU-FreedomResidentialTOU-NSW-EssentialEnergy-20260701.json"
    kept = folder + "CovaU-SolarMaxTOU-NSW-EssentialEnergy-20260701.json"
    hand = folder + "CovaU-CovaUHandMade-NSW-EssentialEnergy-20260701.json"
    write_plan(plans_dir, plain, plan="CovaU Basics Residential TOU + CL1", plan_id="COV1118750SRE1")
    write_plan(plans_dir, second, plan="CovaU Basics Residential TOU + CL1", plan_id="COV1118748SRE1")
    write_plan(plans_dir, done, plan="Freedom Residential TOU", plan_id="COV1")
    write_plan(plans_dir, kept, plan="SolarMax NSW Essential Residential TOU", plan_id="COV1117612MRE3")
    write_plan(plans_dir, hand, plan="CovaU Hand Made", plan_id="COV2", source={"type": "retailer_factsheet"})
    (plans_dir / "retired.json").write_text(json.dumps({"plans": {
        folder + "Gone.json": {"ended": "2026-01-01", "replaced_by": plain}}}), encoding="utf-8")
    (plans_dir / "checks.json").write_text(json.dumps({"plans": {plain: {"status": "matches"}}}), encoding="utf-8")

    moves = rename_plans.plan_moves(plans_dir, keep={kept})
    assert moves == {
        plain: folder + "CovaU-BasicsResidentialTOUCL1-NSW-EssentialEnergy-20260701.json",
        second: folder + "CovaU-BasicsResidentialTOUCL1-COV1118748SRE1-NSW-EssentialEnergy-20260701.json",
    }
    rename_plans.apply_moves(moves, plans_dir, today="2026-12-02")
    assert all((tmp_path / new).is_file() and not (tmp_path / old).exists() for old, new in moves.items())
    retired = json.loads((plans_dir / "retired.json").read_text())["plans"]
    assert retired[plain] == {"renamed": "2026-12-02", "replaced_by": moves[plain]}
    assert retired[folder + "Gone.json"]["replaced_by"] == moves[plain]  # followed to the new name
    assert list(json.loads((plans_dir / "checks.json").read_text())["plans"]) == [moves[plain]]
    assert rename_plans.plan_moves(plans_dir, keep={kept}) == {}  # run again: nothing left


def test_a_plan_id_after_a_dash_passes_the_file_name_check():
    from _common import PLANS_DIR, filename_problems

    plan = {"country": "AU", "region": "NSW", "retailer": "CovaU", "dnsp": "Essential Energy",
            "effective_from": "2026-07-01"}
    folder = PLANS_DIR / "AU" / "Electricity" / "NSW" / "CovaU"
    assert filename_problems(folder / "CovaU-BasicsTOU-COV1118748SRE1-NSW-EssentialEnergy-20260701.json", plan) == []
    assert filename_problems(folder / "CovaU-BasicsTOU-COV1-X-NSW-EssentialEnergy-20260701.json", plan)


def test_a_file_name_is_never_given_to_another_plan(tmp_path):
    """A sibling renamed '... (CL1)' moves off the plain name, but the plain plan doesn't take it: Home Assistant
    entries pinned to that path would find another plan there. A name in plans/retired.json isn't reused either."""
    plans_dir = tmp_path / "plans"
    folder = "plans/AU/Electricity/NSW/CovaU/"
    plain = folder + "CovaU-Basics-NSW-EssentialEnergy-20260701.json"
    with_id = folder + "CovaU-Basics-COV1118748SRE1-NSW-EssentialEnergy-20260701.json"
    old_cl2 = folder + "CovaU-Basics-COV1118749SRE1-NSW-EssentialEnergy-20260701.json"
    write_plan(plans_dir, plain, plan="Basics (CL1)", plan_id="COV1118750SRE1")
    write_plan(plans_dir, with_id, plan="Basics", plan_id="COV1118748SRE1")
    write_plan(plans_dir, old_cl2, plan="Basics (CL2)", plan_id="COV1118749SRE1")
    (plans_dir / "retired.json").write_text(json.dumps({"plans": {
        folder + "CovaU-BasicsCL2-NSW-EssentialEnergy-20260701.json": {"ended": "2026-01-01"}}}), encoding="utf-8")

    assert rename_plans.plan_moves(plans_dir, keep=set()) == {
        plain: folder + "CovaU-BasicsCL1-NSW-EssentialEnergy-20260701.json",
        old_cl2: folder + "CovaU-BasicsCL2-COV1118749SRE1-NSW-EssentialEnergy-20260701.json",
    }
