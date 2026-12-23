"""scripts/build_site.py and validate_plans.check_files."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import build_site  # noqa: E402
from _common import PLANS_DIR, load_json, plan_files  # noqa: E402
from validate_plans import check_files  # noqa: E402


def test_site_has_every_library_plan(tmp_path):
    out = tmp_path / "site"
    lib = build_site.build(out)

    every = plan_files() + plan_files(fuel="Gas") + plan_files(fuel="Water")  # every fuel's plans
    assert sorted(p["file"] for p in lib["plans"]) == sorted(f"plans/{p.relative_to(PLANS_DIR).as_posix()}" for p in every)
    for entry in lib["plans"]:
        assert (out / entry["file"]).is_file()
        assert entry["errors"] == []
        assert set(build_site.INDEX_FIELDS) <= set(entry)
        assert isinstance(entry["confirmations"], int)  # real confirmations arrive on main
    for name in ("index.html", "app.js", "style.css", "icon.png", ".nojekyll"):
        assert (out / name).is_file()
    # One file per state, listed in data/library.json: together, every entry
    manifest = json.loads((out / "data" / "library.json").read_text(encoding="utf-8"))
    assert manifest["plans"] == len(lib["plans"]) and manifest["version"] == 2
    split = []
    for part in manifest["parts"]:
        entries = json.loads((out / part["file"]).read_text(encoding="utf-8"))["plans"]
        assert {(e["fuel"], e["country"], e["region"]) for e in entries} == {(part["fuel"], part["country"], part["region"])}
        assert part["plans"] == len(entries)
        split += entries
    assert sorted(split, key=lambda e: e["file"]) == sorted(lib["plans"], key=lambda e: e["file"])


def test_coverage_keeps_derived_facts_only(tmp_path):
    out = tmp_path / "site"
    build_site.build(out)
    for folder in (out / "data", out / "data" / "gas"):
        coverage = json.loads((folder / "coverage.json").read_text(encoding="utf-8"))
        assert set(coverage) == {"updated_at", "source", "retailers", "distributors"}
        postcodes = json.loads((folder / "postcodes.json").read_text(encoding="utf-8"))
        assert set(postcodes) == {"updated_at", "source", "postcodes"}


def test_gas_plans_get_their_own_parts(tmp_path):
    out = tmp_path / "site"
    build_site.build(out)
    manifest = json.loads((out / "data" / "library.json").read_text(encoding="utf-8"))
    gas = [p for p in manifest["parts"] if p["fuel"] == "gas"]
    assert gas and all(p["file"].startswith("data/library/gas/") for p in gas)
    # Electricity keeps the files it had before fuels
    assert all(p["file"].count("/") == 2 for p in manifest["parts"] if p["fuel"] == "electricity")
    entry = json.loads((out / gas[0]["file"]).read_text(encoding="utf-8"))["plans"][0]
    assert entry["plan_types"] == []  # no Plan type filter for gas


def test_errors_and_overlaps_reach_the_site(tmp_path):
    plan = load_json(plan_files()[0])
    broken = dict(plan, effective_from="not a date")
    first, second, bad = tmp_path / "a.json", tmp_path / "b.json", tmp_path / "c.json"
    for path, data in ((first, plan), (second, plan), (bad, broken)):
        path.write_text(json.dumps(data), encoding="utf-8")

    results = check_files([first, second, bad], today=date(2026, 11, 21))
    assert any("overlapping" in w for w in results[0].warnings)
    assert any("overlapping" in w for w in results[1].warnings)
    assert results[2].errors


    entries = build_site.library(results)["plans"]
    assert entries[2]["errors"] == results[2].errors
    assert entries[0]["needs_review"] is plan.get("needs_review", False)


def test_same_name_different_plan_ids_are_different_plans(tmp_path):
    # EME names a retailer's variants (TOU, + controlled load) the same: only the plan ID tells them apart
    plan = load_json(plan_files()[0])
    first, second = tmp_path / "a.json", tmp_path / "b.json"
    first.write_text(json.dumps(dict(plan, plan_id="TAN1128298SRE2")), encoding="utf-8")
    second.write_text(json.dumps(dict(plan, plan_id="TAN1128299SRE2")), encoding="utf-8")
    results = check_files([first, second], today=date(2026, 11, 21))
    assert not any("overlapping" in w for r in results for w in r.warnings)


def test_plan_types_for_the_filter():
    one = {"import": {"periods": [{"id": "anytime", "rate": 0.3, "default": True}]}}
    tou = {"import": {"periods": [{"id": "peak"}, {"id": "off_peak", "default": True}]},
           "demand": [{"id": "demand"}], "controlled_load": [{"id": "cl1"}]}
    assert build_site.plan_types(one) == ["Single Rate"]
    assert build_site.plan_types(tou) == ["Time of Use", "Demand", "Controlled Load"]


def test_eme_checks_reach_the_site(monkeypatch):
    path = plan_files()[0]
    rel = f"plans/{path.relative_to(PLANS_DIR).as_posix()}"
    monkeypatch.setattr(build_site, "eme_checks", lambda: {
        rel: {"status": "differs", "checked": "2026-12-07", "differences": 2}})
    entries = build_site.library(check_files([path]))["plans"]
    assert entries[0]["eme_check"] == {"status": "differs", "checked": "2026-12-07", "differences": 2}
    assert "eme_check" not in build_site.library(check_files(plan_files()[1:2]))["plans"][0]


def test_water_coverage_has_areas_and_price_lists_only(tmp_path):
    """Water: each utility's supply areas and price list from plans/AU/Water/utilities.json, no prices."""
    out = tmp_path / "site"
    build_site.build(out)
    coverage = json.loads((out / "data" / "water" / "coverage.json").read_text(encoding="utf-8"))
    assert set(coverage) == {"checked", "utilities"}
    for utility in coverage["utilities"]:
        assert set(utility) == {"utility", "state", "source", "areas"}
        for area in utility["areas"]:
            assert area["source"]["url"].startswith("https://") and "area" in area
    noosa = next(a for u in coverage["utilities"] for a in u["areas"] if a["area"] == "Noosa")
    assert noosa["source"]["url"].endswith("/noosa")  # an area's own price list
    postcodes = json.loads((out / "data" / "water" / "postcodes.json").read_text(encoding="utf-8"))
    assert postcodes["postcodes"]["2580"] == {"Goulburn": 1}
