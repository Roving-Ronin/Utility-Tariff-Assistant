"""scripts/build_index.py: the library index, split by country, state and customer type."""

from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import build_index  # noqa: E402
from _common import INDEX_DIR, plan_files  # noqa: E402


def entry(file, region, dnsp, customer=None, effective_to=None):
    return {"file": file, "country": "AU", "region": region, "dnsp": dnsp, "customer_type": customer,
            "effective_to": effective_to}


def test_split():
    entries = [
        entry("a", "NSW", "Ausgrid", "residential"),
        entry("b", "NSW", "Essential Energy", "business", effective_to="2026-12-31"),
        entry("c", "NSW", "Endeavour Energy"),  # doesn't say: in both
        entry("d", "ACT", "Evoenergy", "residential", effective_to="2026-06-30"),
    ]
    parts, files = build_index.split(entries)
    assert [p["file"] for p in parts] == [
        "plans/index/AU-ACT-residential.json", "plans/index/AU-NSW-business.json",
        "plans/index/AU-NSW-residential.json"]
    assert [e["file"] for e in files["AU-NSW-residential.json"]] == ["a", "c"]
    assert [e["file"] for e in files["AU-NSW-business.json"]] == ["b", "c"]
    nsw_business = parts[1]
    assert nsw_business == {"country": "AU", "region": "NSW", "customer_type": "business",
                            "file": "plans/index/AU-NSW-business.json", "plans": 2, "ongoing": 1,
                            "last_end": "2026-12-31", "dnsps": ["Endeavour Energy", "Essential Energy"]}
    assert parts[0]["ongoing"] == 0 and parts[0]["last_end"] == "2026-06-30"


def test_committed_index_is_current():
    """The same check as the Plans workflow: the manifest and every part."""
    assert build_index.check(build_index.build_entries()) == []


def test_index_files_are_not_plans():
    assert not any(INDEX_DIR in p.parents for p in plan_files())


def test_plan_id_lookup_files():
    entries = [
        {**entry("plans/AU/Electricity/NSW/CovaU/a.json", "NSW", "Essential Energy"), "plan_id": "COV1118750SRE1"},
        {**entry("plans/AU/Electricity/NSW/CovaU/b.json", "NSW", "Ausgrid"), "plan_id": "COV1118750SRE1"},
        {**entry("plans/AU/Electricity/NSW/AGL/c.json", "NSW", "Essential Energy"), "plan_id": "agl1055776mre5"},
        {**entry("plans/AU/Electricity/WA/X/d.json", "WA", "Western Power"), "plan_id": None},  # no ID: in no lookup
    ]
    files = build_index.id_files(entries)
    assert sorted(files) == ["AGL.json", "COV.json"]
    assert [e["file"] for e in files["COV.json"]["COV1118750SRE1"]] == ["plans/AU/Electricity/NSW/CovaU/a.json",
                                                                        "plans/AU/Electricity/NSW/CovaU/b.json"]
    assert list(files["AGL.json"]) == ["AGL1055776MRE5"]  # stored as typed searches find it


def test_a_merged_plan_is_found_by_every_id():
    merged = {**entry("plans/AU/Electricity/NSW/CovaU/m.json", "NSW", "Essential Energy"), "plan_id": "COV1118747SRE1",
              "plan_ids": ["COV1118747SRE1", "COV1118750SRE1"]}
    files = build_index.id_files([merged])
    assert sorted(files["COV.json"]) == ["COV1118747SRE1", "COV1118750SRE1"]


def test_the_committed_lookup_is_current():
    """Every library plan with a plan ID is in its lookup file (build_index --check covers the rest)."""
    stale = [s for s in build_index.check(build_index.build_entries()) if "/ids/" in s]
    assert stale == []


def test_entries_carry_the_plan_types():
    """Home Assistant's Plan type step reads `plan_types` from the index, as the plan browser derives them."""
    import json  # noqa: PLC0415

    from engine.plan_types import plan_types  # noqa: PLC0415

    for item in build_index.build_entries()[:300]:
        plan = json.loads((INDEX_DIR.parent.parent / item["file"]).read_text(encoding="utf-8"))
        assert item.get("plan_types") == (plan_types(plan) or None)
