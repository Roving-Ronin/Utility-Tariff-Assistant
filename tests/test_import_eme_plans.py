"""scripts/import_eme_plans.py with a fake Energy Made Easy (no network)."""

from __future__ import annotations

import copy
from datetime import date
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import import_eme_plans as imp  # noqa: E402
from test_importer_cdr import SOLARMAX  # noqa: E402

from engine import validate_plan  # noqa: E402

TODAY = date(2026, 11, 21)
URI = "https://cdr.energymadeeasy.gov.au/covau"


def listed(plan_id, *, distributors=("Essential Energy",), customer="RESIDENTIAL", updated="2026-09-01"):
    return {"planId": plan_id, "fuelType": "ELECTRICITY", "customerType": customer, "lastUpdated": updated,
            "geography": {"distributors": list(distributors)}}


def detail_for(plan_id, *, distributors=("Essential Energy",), pricing="TIME_OF_USE", name=None):
    detail = copy.deepcopy(SOLARMAX)
    detail["data"]["planId"] = plan_id
    detail["data"]["geography"]["distributors"] = list(distributors)
    detail["data"]["electricityContract"]["pricingModel"] = pricing
    if name:
        detail["data"]["displayName"] = name
    return detail


@pytest.fixture
def library(tmp_path, monkeypatch):
    """An empty library of our own: tests never see (or end) the real plans."""
    plans_dir = tmp_path / "plans"
    monkeypatch.setattr(imp, "PLANS_DIR", plans_dir)
    monkeypatch.setattr(imp, "plan_files", lambda fuel="Electricity": sorted((plans_dir / "AU" / fuel).rglob("*.json")))
    return plans_dir


@pytest.fixture
def eme(monkeypatch, library):
    """A fake EME with one retailer path; set .plans (listing) and .details (by plan ID)."""
    monkeypatch.setattr(imp.eme, "fallback_brands", lambda: [{"name": "CovaU", "uri": URI, "brand": "covau"}])

    class Fake:
        def __init__(self):
            self.plans, self.details, self.fetched = [], {}, []
            self.down = False

        def __call__(self, url, headers):
            if self.down:
                raise OSError("EME is down")
            if url.endswith("page=1"):
                return {"data": {"plans": self.plans}}
            plan_id = url.rsplit("/", 1)[1]
            self.fetched.append(plan_id)
            return self.details[plan_id]

    return Fake()


def run(eme, **kwargs):
    args = {"dnsps": ["Ausgrid", "Essential Energy"], "customer": "residential", "pricing": "tou",
            "per_retailer": 3, "today": TODAY, "pause": 0, "log": lambda _: None, "write": True,
            "wanted_plans": []}
    return imp.run(eme, **{**args, **kwargs})


def plans_in(library):
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(library.rglob("*.json"))}


def offer(eme, plan_id, **kwargs):
    """List a plan and serve its detail; returns the detail to tweak."""
    eme.plans = [p for p in eme.plans if p["planId"] != plan_id] + [listed(plan_id)]
    eme.details[plan_id] = detail = detail_for(plan_id, **kwargs)
    return detail


def set_peak(detail, inc):
    """Change the plan's peak price (GST-inclusive dollars)."""
    for tariff in detail["data"]["electricityContract"]["tariffPeriod"]:
        for rate in tariff.get("timeOfUseRates") or []:
            if rate["type"] == "PEAK":
                rate["rates"] = [{"unitPrice": f"{inc / 1.1:.6f}"}]


def peak(plan):
    return next(p for p in plan["import"]["periods"] if p["name"].lower() == "peak")


def test_new_plans_are_converted_validated_and_written(eme, library):
    offer(eme, "COV2000001MRE1@EME", distributors=("Ausgrid", "Endeavour"), name="Solar Saver")
    eme.plans[-1]["geography"]["distributors"] = ["Ausgrid", "Endeavour Energy"]
    report = run(eme)
    assert [(p["dnsp"], p["plan_id"]) for p in report.written] == [("Ausgrid", "COV2000001MRE1")]
    plan = plans_in(library)["CovaU-SolarSaver-NSW-Ausgrid-20260701.json"]
    assert validate_plan(plan).ok and plan["needs_review"] is True
    assert plan["plan_id"] == "COV2000001MRE1"  # stored without the @EME suffix, like the library


def test_unchanged_plans_are_left_alone(eme, library):
    offer(eme, "COV2@EME")
    run(eme)
    before = plans_in(library)
    report = run(eme, today=date(2026, 11, 28))
    assert report.already and not (report.written or report.updated or report.new_versions or report.withdrawn)
    assert plans_in(library) == before


def test_same_id_new_prices_from_a_later_date_is_a_new_file(eme, library):
    offer(eme, "COV3@EME")
    run(eme)
    detail = offer(eme, "COV3@EME")
    set_peak(detail, 0.5)
    detail["data"]["effectiveFrom"] = "2027-07-01T00:00:00Z"
    report = run(eme, today=date(2027, 7, 2))
    assert len(report.new_versions) == 1 and "new prices" in report.new_versions[0]
    files = plans_in(library)
    assert len(files) == 2
    old, new = (files[name] for name in sorted(files))
    assert old["effective_to"] == "2027-06-30" and new["effective_from"] == "2027-07-01"
    assert peak(new)["rate"] == 0.5
    assert [p["id"] for p in new["import"]["periods"]] == [p["id"] for p in old["import"]["periods"]]


def test_same_id_new_content_same_date_is_updated_in_place(eme, library):
    offer(eme, "COV4@EME")
    run(eme)
    set_peak(eme.details["COV4@EME"], 0.5)
    report = run(eme, today=date(2026, 11, 28))
    assert len(report.updated) == 1
    (plan,) = plans_in(library).values()
    assert peak(plan)["rate"] == 0.5


def test_new_version_of_a_plan_family_keeps_period_ids(eme, library):
    offer(eme, "COV5MRE1@EME")
    run(eme)
    eme.plans, eme.details = [], {}
    detail = offer(eme, "COV5MRE2@EME")
    detail["data"]["effectiveFrom"] = "2027-07-01T00:00:00Z"
    for tariff in detail["data"]["electricityContract"]["tariffPeriod"]:  # the retailer renames a rate
        for rate in tariff.get("timeOfUseRates") or []:
            if rate["type"] == "PEAK":
                rate["displayName"] = "Peak usage"
    report = run(eme, today=date(2027, 7, 2))
    assert len(report.new_versions) == 1 and "new version of COV5MRE1" in report.new_versions[0]
    old, new = sorted(plans_in(library).values(), key=lambda p: p["effective_from"])
    assert old["effective_to"] == "2027-06-30" and new["plan_id"] == "COV5MRE2"
    # "Peak usage" has the same times as "Peak", so it keeps peak's id: the meters carry on
    assert {p["id"] for p in new["import"]["periods"]} == {p["id"] for p in old["import"]["periods"]}
    assert not report.withdrawn


def test_a_later_date_with_the_same_prices_is_the_same_plan(eme, library):
    """CovaU SolarMax: EME moved its start to 1 October and renamed it, prices unchanged: no new file, and the
    library's names, start date and confirmations stay."""
    offer(eme, "COV11MRE1@EME", name="SolarMax TOU")
    run(eme)
    (path,) = library.rglob("*.json")
    plan = json.loads(path.read_text())
    plan["import"]["periods"][0]["name"] = "Our name"
    plan["confirmations"] = [{"date": "2026-11-01", "by": "octocat", "issue": 1}]
    path.write_text(json.dumps(plan))
    detail = offer(eme, "COV11MRE1@EME", name="SolarMax NSW Essential TOU")
    detail["data"]["effectiveFrom"] = "2026-10-01T00:00:00Z"
    report = run(eme, today=date(2026, 12, 2))
    assert not report.new_versions and len(report.updated) == 1
    (path,) = library.rglob("*.json")
    now = json.loads(path.read_text())
    assert now["plan"] == "SolarMax NSW Essential TOU" and now["effective_from"] == plan["effective_from"]
    assert now["import"]["periods"][0]["name"] == "Our name" and now["confirmations"] == plan["confirmations"]


def test_plans_no_longer_listed_are_ended_not_deleted(eme, library):
    offer(eme, "COV6@EME")
    run(eme)
    eme.plans = []
    report = run(eme, today=date(2026, 12, 5))
    assert len(report.withdrawn) == 1
    (plan,) = plans_in(library).values()
    assert plan["effective_to"] == "2026-12-05" and "Not on Energy Made Easy any more" in plan["notes"]


def test_a_plan_that_comes_back_reopens_its_file(eme, library):
    # Red Energy, December 2026: off Energy Made Easy on the 5th, back on the 9th with an end date. The file ended on
    # the 5th is reopened (same file, the note gone, the new end date), not written again beside it.
    offer(eme, "COV61@EME")
    run(eme)
    (name,) = plans_in(library)
    eme.plans, eme.details = [], {}
    run(eme, today=date(2026, 12, 5))
    # Still gone a week later: ended once, not again
    report = run(eme, today=date(2026, 12, 7))
    assert not report.withdrawn and plans_in(library)[name]["effective_to"] == "2026-12-05"
    detail = offer(eme, "COV61@EME")
    detail["data"]["effectiveTo"] = "2026-12-15T00:00:00Z"
    report = run(eme, today=date(2026, 12, 9))
    assert report.updated and not report.written
    files = plans_in(library)
    assert list(files) == [name]
    plan = files[name]
    assert plan["effective_to"] == "2026-12-15" and imp.NOT_LISTED not in plan["notes"]


def test_a_plan_still_listed_after_its_end_date_isnt_written_again(eme, library):
    # December 2026: plans ending on the 15th stayed on Energy Made Easy for a few days. The library file had passed
    # its own end date, so each came back as a second file under its plan ID name (194 of them). Same plan ID, start
    # date and prices: it's the same plan, already in the library.
    detail = offer(eme, "COV62@EME")
    detail["data"]["effectiveTo"] = "2026-12-15T00:00:00Z"
    run(eme, today=date(2026, 12, 10))
    before = plans_in(library)
    report = run(eme, today=date(2026, 12, 16))
    assert not report.written and not report.updated and not report.withdrawn
    assert any("still listed after it ended" in line for line in report.already)
    assert plans_in(library) == before


def test_a_new_id_with_the_same_name_replaces_the_one_that_went(eme, library):
    offer(eme, "COV7@EME", name="Everyday Saver")
    run(eme)
    eme.plans, eme.details = [], {}
    detail = offer(eme, "COV8888@EME", name="Everyday Saver")
    detail["data"]["effectiveFrom"] = "2027-01-01T00:00:00Z"
    report = run(eme, today=date(2027, 1, 2))
    assert len(report.replaced) == 1 and "replaces COV7" in report.replaced[0]
    assert not report.written and not report.withdrawn
    old, new = sorted(plans_in(library).values(), key=lambda p: p["effective_from"])
    assert old["effective_to"] == "2026-12-31" and new["plan_id"] == "COV8888"
    # Home Assistant entries on the old plan follow the link to its replacement
    new_file = next(p for p in library.rglob("*.json") if json.loads(p.read_text())["plan_id"] == "COV8888")
    assert old["replaced_by"] == f"plans/{new_file.relative_to(library).as_posix()}"
    assert validate_plan(old, today=date(2027, 1, 2)).ok


def test_reviewed_and_hand_made_plans_are_never_changed(eme, library):
    offer(eme, "COV9@EME")
    run(eme)
    (path,) = library.rglob("*.json")
    plan = json.loads(path.read_text())
    plan["needs_review"] = False
    path.write_text(json.dumps(plan))
    set_peak(eme.details["COV9@EME"], 0.5)
    report = run(eme, today=date(2026, 11, 28))
    assert len(report.reviewed_differs) == 1 and json.loads(path.read_text()) == plan
    eme.plans = []  # gone from EME: still left alone, and listed
    report = run(eme, today=date(2026, 11, 28))
    assert "not on Energy Made Easy any more" in report.reviewed_differs[0]
    assert json.loads(path.read_text()) == plan


def test_nothing_is_ended_when_part_of_the_list_couldnt_be_read(eme, library):
    offer(eme, "COV10@EME")
    run(eme)
    eme.down = True
    report = run(eme, today=date(2026, 12, 5))
    assert report.failed and not report.withdrawn
    assert all(p["effective_to"] is None for p in plans_in(library).values())


def test_keep_ids_follows_tier_references():
    old = {"import": {"periods": [
        {"id": "free", "name": "Free", "tiers": [{"up_to_kwh": 50, "rate": 0}, {"use_period": "shoulder"}],
         "windows": [{"days": "all", "start": "11:00", "end": "14:00"}]},
        {"id": "shoulder", "name": "Shoulder", "rate": 0.27, "default": True}]}}
    new = {"import": {"periods": [
        {"id": "free_period", "name": "Free period", "tiers": [{"up_to_kwh": 50, "rate": 0},
                                                                {"use_period": "off_peak"}],
         "windows": [{"days": "all", "start": "11:00", "end": "14:00"}]},
        {"id": "off_peak", "name": "Shoulder", "rate": 0.28, "default": True}]}}
    assert imp.keep_ids(old, new) == []
    assert [p["id"] for p in new["import"]["periods"]] == ["free", "shoulder"]
    assert new["import"]["periods"][0]["tiers"][1] == {"use_period": "shoulder"}


def test_keep_ids_keeps_the_library_names_and_overflow_periods():
    """CovaU SolarMax: EME calls the shoulder "Off-Peak" and gives the rate past the free cap, not "then Shoulder"."""
    old = {"import": {"periods": [
        {"id": "offpeak", "name": "Off-peak", "rate": 0.165, "windows": [{"days": "all", "start": "00:00", "end": "06:00"}]},
        {"id": "free", "name": "Free", "tiers": [{"up_to_kwh": 50, "rate": 0.0}, {"use_period": "shoulder"}],
         "windows": [{"days": "all", "start": "11:00", "end": "14:00"}]},
        {"id": "shoulder", "name": "Shoulder", "rate": 0.27478, "default": True}]}}
    new = {"import": {"periods": [
        {"id": "ev_off_peak", "name": "EV Off-Peak", "rate": 0.165,
         "windows": [{"days": "all", "start": "00:00", "end": "06:00"}]},
        {"id": "free_usage", "name": "Free Usage", "tiers": [{"up_to_kwh": 50.0, "rate": 0.0}, {"rate": 0.27478}],
         "windows": [{"days": "all", "start": "11:00", "end": "14:00"}]},
        {"id": "off_peak", "name": "Off-Peak", "rate": 0.27478, "default": True}]}}
    assert imp.keep_ids(old, new) == []
    assert [(p["id"], p["name"]) for p in new["import"]["periods"]] == [
        ("offpeak", "Off-peak"), ("free", "Free"), ("shoulder", "Shoulder")]
    assert new["import"]["periods"][1]["tiers"][1] == {"use_period": "shoulder"}
    assert imp.same_pricing(old, new)  # nothing else changed: no new version


def test_keep_ids_puts_periods_back_in_order_only_when_it_changes_nothing():
    def plan(*periods):
        return {"format": "ha_tariff_plan", "version": 1, "country": "AU", "region": "NSW", "retailer": "R",
                "plan": "P", "timezone": "Australia/Sydney", "currency": "AUD", "effective_from": "2026-07-01",
                "supply_charge": {"rate": 1.0, "unit": "per_day"},
                "export": {"periods": [{"id": "feed_in", "name": "Feed-in", "rate": 0.05, "default": True}]},
                "import": {"periods": [dict(p) for p in periods]}}
    peak = {"id": "peak", "name": "Peak", "rate": 0.4, "windows": [{"days": "all", "start": "15:00", "end": "21:00"}]}
    late = {"id": "late", "name": "Late", "rate": 0.3, "windows": [{"days": "all", "start": "20:00", "end": "22:00"}]}
    night = {"id": "night", "name": "Night", "rate": 0.2, "windows": [{"days": "all", "start": "00:00", "end": "06:00"}]}
    rest = {"id": "rest", "name": "Rest", "rate": 0.25, "default": True}
    new = plan(night, peak, rest)
    imp.keep_ids(plan(peak, night, rest), new)
    assert [p["id"] for p in new["import"]["periods"]] == ["peak", "night", "rest"]  # no overlap: old order
    new = plan(late, peak, rest)
    imp.keep_ids(plan(peak, late, rest), new)
    assert [p["id"] for p in new["import"]["periods"]] == ["late", "peak", "rest"]  # 20:00-21:00 would change


def test_filters_customer_type_pricing_and_count(eme):
    eme.plans = [
        listed("COV3@EME", customer="BUSINESS"),
        listed("COV4@EME", distributors=("Jemena",)),
        listed("COV5@EME", updated="2026-10-01"),
        listed("COV6@EME", updated="2026-09-01"),
        listed("COV7@EME", updated="2026-08-01"),
    ]
    eme.details = {pid: detail_for(pid, name=f"Plan {pid[:4]}") for pid in ("COV5@EME", "COV6@EME", "COV7@EME")}
    eme.details["COV6@EME"]["data"]["electricityContract"]["pricingModel"] = "SINGLE_RATE"
    report = run(eme, per_retailer=1)
    assert eme.fetched == ["COV5@EME"]
    assert [p["plan_id"] for p in report.written] == ["COV5"]


def test_single_rate_plans_count_as_other_pricing(eme):
    offer(eme, "COV8@EME", pricing="SINGLE_RATE")
    report = run(eme)
    assert report.other_pricing == 1 and report.written == []


def test_unconvertible_plans_are_reported(eme):
    detail = offer(eme, "COV9@EME")
    detail["data"]["electricityContract"]["solarFeedInTariff"] = [{
        "scheme": "OTHER", "payerType": "RETAILER", "tariffUType": "singleTariff",
        "singleTariff": {"rates": [{"unitPrice": "0.1", "volume": 10}], "period": "P1D"}}]
    report = run(eme)
    assert report.written == []
    assert "10 kWh limit and no rate after it" in report.skipped[0]
    assert "Not converted (1)" in report.summary(["Essential Energy"], "residential", "tou")


def test_library_plans_whose_data_stops_converting_are_ended_then_revived(eme, library):
    # Imported when it converted; then its data stops converting (a $0 demand charge: incomplete). The incomplete
    # library copy isn't offered any more, and comes back, updated in place, when the data converts again.
    offer(eme, "COV10@EME")
    run(eme)
    (name,) = plans_in(library)
    detail = offer(eme, "COV10@EME")
    detail["data"]["electricityContract"]["tariffPeriod"][0]["demandCharges"] = [{
        "displayName": "Demand", "amount": "0.00", "startTime": "00:00", "endTime": "00:00",
        "chargePeriod": "DAY", "measurementPeriod": "DAY"}]
    report = run(eme, today=date(2026, 11, 28))
    assert len(report.unconvertible) == 1 and "priced at $0" in report.unconvertible[0]
    ended = plans_in(library)[name]
    assert ended["effective_to"] == "2026-11-28" and imp.UNCONVERTIBLE in ended["notes"]
    assert not report.withdrawn and not report.written
    # Still not converting a week later: left as it is
    report = run(eme, today=date(2026, 12, 5))
    assert not report.unconvertible and plans_in(library)[name] == ended
    # Converts again: the same file, offered again
    offer(eme, "COV10@EME")
    report = run(eme, today=date(2026, 12, 12))
    assert report.updated and not report.written
    revived = plans_in(library)[name]
    assert revived.get("effective_to") is None and imp.UNCONVERTIBLE not in revived["notes"]
    assert len(plans_in(library)) == 1


def test_siblings_priced_the_same_become_one_plan_and_old_files_retire(eme, library):
    # CovaU: one plan ID per network tariff, identical records. Imported apart before merging existed...
    for plan_id in ("COV1118750SRE1@EME", "COV1118747SRE1@EME"):
        offer(eme, plan_id, name="Basics")
    imp.consolidate, real = (lambda plans: plans), imp.consolidate
    try:
        run(eme)
    finally:
        imp.consolidate = real
    assert len(plans_in(library)) == 2
    # ...now one plan for both: the lowest ID first, the other file retired with the merged plan as replacement
    report = run(eme, today=date(2026, 11, 28))
    files = plans_in(library)
    (name,) = [n for n in files if n != "retired.json"]
    plan = files[name]
    assert plan["plan_id"] == "COV1118747SRE1" and plan["plan_ids"] == ["COV1118747SRE1", "COV1118750SRE1"]
    assert validate_plan(plan).ok and "One plan for COV1118747SRE1, COV1118750SRE1" in plan["notes"]
    assert len(report.merged) == 1 and not report.withdrawn and not report.written
    (gone, entry), = files["retired.json"]["plans"].items()
    assert entry == {"ended": "2026-11-28", "replaced_by": f"plans/AU/Electricity/NSW/CovaU/{name}"}
    assert not (library.parent / gone).exists()
    # The next run finds it by either ID and changes nothing
    report = run(eme, today=date(2026, 12, 5))
    assert report.already and not (report.merged or report.written or report.updated)


def test_siblings_with_other_controlled_loads_are_named_by_them(eme):
    # Origin: the same name, one with a controlled load and one without
    plain = offer(eme, "COV7000001MRE1@EME", name="Battery Charge")
    with_cl = offer(eme, "COV7000002MRE1@EME", name="Battery Charge")
    with_cl["data"]["electricityContract"]["controlledLoad"] = [{
        "displayName": "Controlled load 2", "rateBlockUType": "singleRate",
        "singleRate": {"displayName": "Controlled load 2", "rates": [{"unitPrice": "0.2157823"}],
                       "dailySupplyCharge": "0.1357264"}}]
    del plain
    report = run(eme)
    assert sorted(p["plan"] for p in report.written) == ["Battery Charge", "Battery Charge (CL2)"]


def test_summary_lists_what_was_added(eme):
    offer(eme, "COV10@EME", name="Everyday Saver")
    text = run(eme).summary(["Essential Energy"], "residential", "tou")
    assert "**1** new plans, all `needs_review: true`" in text
    assert "| CovaU | Everyday Saver | Essential Energy | 2026-07-01 | COV10 |" in text


def test_an_empty_list_doesnt_end_the_library(eme, library):
    # EME answering with nothing (or a fraction) must not look like every retailer withdrawing every plan
    for n in range(8):
        offer(eme, f"COV{n}1@EME", name=f"Plan {n}")
    run(eme, per_retailer=0)
    assert len(plans_in(library)) == 8
    eme.plans = []
    report = run(eme, per_retailer=0, today=date(2026, 12, 5))
    assert not report.withdrawn and "too many to be real" in report.failed[0]
    assert all(p["effective_to"] is None for p in plans_in(library).values())


@pytest.mark.parametrize("name, description", [
    ("WHOLESAVE Resi (Two Rate) estimate-Ausgrid", ""),
    ("Flow Home Battery+Solar+EV: Variable Prices (estimate)", ""),
    ("Smart Saver", "Prices follow the wholesale market every five minutes."),
    ("Ezi Market", ""),
])
def test_wholesale_and_estimate_plans_are_skipped(eme, library, name, description):
    detail = offer(eme, "GLO1220399MRE1@EME", name=name)
    detail["data"]["description"] = description
    report = run(eme)
    assert not report.written and "follows wholesale prices" in report.skipped[0]


def test_ordinary_plan_names_are_not_mistaken_for_wholesale(eme, library):
    detail = offer(eme, "COV1@EME", name="Variable rate Everyday Saver")
    detail["data"]["description"] = "Our variable-rate plan with no exit fees."
    assert len(run(eme).written) == 1


@pytest.mark.parametrize("brand, plan_id, kept", [
    ("Amber", "AMB1100001MRE1@EME", False),  # market offer: wholesale prices
    ("Amber", "AMB1127895SRE1@EME", True),  # standing offer (Solar Sharer, DMO): fixed prices
    ("Flow Power", "FP11198935MRE1@EME", False),
    ("Localvolts", "LOC1000001MRE1@EME", False),
    ("Ezi Power", "SLV1213507MRE1@EME", True),  # Ezi Peak is fixed; only Ezi Market is skipped (by name)
])
def test_wholesale_retailers_keep_only_standing_offers(eme, library, brand, plan_id, kept):
    detail = offer(eme, plan_id)
    detail["data"]["brandName"] = brand
    report = run(eme)
    assert bool(report.written) is kept
    if not kept:
        assert "market offers follow wholesale prices" in report.skipped[0]


def test_the_per_retailer_limit_counts_library_plans(eme, library):
    for n in range(3):
        offer(eme, f"COV{n}1@EME", name=f"Plan {n}")
    assert len(run(eme).written) == 3
    for n in range(3, 5):
        offer(eme, f"COV{n}1@EME", name=f"Plan {n}")
    report = run(eme)
    assert not report.written and len(report.already) == 3  # the same limit adds nothing
    assert len(run(eme, per_retailer=0).written) == 2


WANTED = [{"retailer": "CovaU", "plan": "SolarMax TOU", "dnsp": "Essential Energy"},
          {"retailer": "CovaU", "plan": "Basics", "dnsp": "Energex"}]


def named(eme, plan_id, name, updated="2026-09-01", **kwargs):
    detail = offer(eme, plan_id, name=name, **kwargs)
    eme.plans[-1].update(brandName="CovaU", displayName=name, lastUpdated=updated)
    return detail


def test_wanted_plans_come_in_past_the_limit_and_whatever_their_pricing(eme, library):
    for n in range(3):
        named(eme, f"COV{n}1@EME", f"Everyday {n}", updated="2026-10-01")
    named(eme, "COV1117612MRE3@EME", "SolarMax NSW Essential Residential TOU", pricing="SINGLE_RATE")
    report = run(eme, wanted_plans=WANTED)
    assert "COV1117612MRE3" in {p["plan_id"] for p in report.written}  # past the 3, and not TOU
    assert len(report.written) == 4
    assert report.wanted_missing == []  # the Energex one wasn't asked for (not in the DNSPs)
    assert run(eme, wanted_plans=WANTED).written == []  # already in: nothing new


def test_wanted_plans_not_on_eme_are_listed(eme, library):
    named(eme, "COV21@EME", "Something Else")
    report = run(eme, dnsps=["Essential Energy", "Energex"], wanted_plans=WANTED)
    assert report.wanted_missing == ["CovaU SolarMax TOU (Essential Energy)", "CovaU Basics (Energex)"]
    assert "Wanted plans not found" in report.summary(["Essential Energy"], "residential", "tou")


def test_the_wanted_list_names_known_distributors():
    known = {d for _, d, _ in imp.DISTRIBUTORS}
    assert all(e["dnsp"] in known for e in imp.load_wanted())


def test_summary_fits_a_pull_request():
    report = imp.Report()
    report.skipped = [f"Retailer {i} Plan {i} (ABC{i}MRE1): a reason long enough to take some room" for i in range(3000)]
    full = report.summary(["Ausgrid"], "residential", "tou")
    short = report.summary(["Ausgrid"], "residential", "tou", max_chars=imp.PR_BODY_MAX)
    assert len(full) > imp.PR_BODY_MAX >= len(short)
    assert "Not converted (3000)" in short and "more (the run's summary has the full list)" in short


def test_feed_in_options_are_a_file_each_and_the_earlier_file_becomes_option_a(eme, library):
    from test_importer_cdr import RED_OPTIONS

    offer(eme, "COV7000001MRE1@EME", name="Saver Demand")
    run(eme)
    (earlier,) = plans_in(library)
    detail = offer(eme, "COV7000001MRE1@EME", name="Saver Demand")
    detail["data"]["electricityContract"]["solarFeedInTariff"] = copy.deepcopy(RED_OPTIONS)
    report = run(eme)
    files = plans_in(library)
    assert files[earlier]["plan"] == "Saver Demand (FIT Option A)" and files[earlier]["feed_in_option"] == "A"
    assert report.updated and [p["plan"] for p in report.written] == ["Saver Demand (FIT Option B)"]
    option_b = next(name for name, p in files.items() if p.get("feed_in_option") == "B")
    assert "SaverDemandFITOptionB" in option_b
    # A second run finds both unchanged
    report = run(eme, today=date(2026, 11, 28))
    assert len(report.already) == 2 and not (report.written or report.updated or report.new_versions)


def test_library_plans_are_checked_whatever_the_limit(eme, library):
    # Regression: after feed-in options, library plans weren't recognised when choosing what to fetch, so a
    # library plan past the per-retailer limit was never re-converted (Red Energy's bundled demand plan)
    offer(eme, "COV8000001MRE1@EME", name="Old Plan")
    run(eme, per_retailer=1)
    offer(eme, "COV8000002MRE1@EME", name="Newer Plan")
    eme.plans[-1]["lastUpdated"] = "2026-10-01"  # newest first: this one fills the limit
    set_peak(offer(eme, "COV8000001MRE1@EME", name="Old Plan"), 0.5)
    report = run(eme, per_retailer=1)
    assert any("COV8000001MRE1" in line for line in report.updated)
    assert "COV8000001MRE1@EME" in eme.fetched


def test_a_second_plan_with_the_same_name_keeps_its_feed_in_option_in_the_file_name(eme, library):
    from test_importer_cdr import RED_OPTIONS

    for plan_id, peak_rate in (("COV9000001MRE1@EME", 0.5), ("COV9000002MRE1@EME", 0.6)):  # priced apart: not merged
        detail = offer(eme, plan_id, name="Saver Demand")
        detail["data"]["electricityContract"]["solarFeedInTariff"] = copy.deepcopy(RED_OPTIONS)
        set_peak(detail, peak_rate)
    run(eme, per_retailer=0)
    names = sorted(plans_in(library))
    assert len(names) == 4 and sum(n.split("-")[1].endswith("FITOptionB") for n in names) == 2, names


def test_library_plans_with_other_pricing_are_still_checked(eme, library):
    # A single-rate plan in the library is re-checked by a tou run (the weekly imports ask for tou)
    offer(eme, "COV9100001MRE1@EME", pricing="SINGLE_RATE")
    run(eme, pricing="all")
    set_peak(offer(eme, "COV9100001MRE1@EME", pricing="SINGLE_RATE"), 0.5)
    report = run(eme, pricing="tou")
    assert any("COV9100001MRE1" in line for line in report.updated)
    assert report.other_pricing == 0


def postcode_table(library, networks):
    """The library's postcode table: {postcode: {distributor: plan count}}."""
    table = {}
    for network, codes in networks.items():
        for code in codes:
            table.setdefault(code, {})[network] = 1
    path = library / "AU" / "postcodes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"postcodes": table}), encoding="utf-8")


def library_plan(library, plan_id):
    return next(p for p in plans_in(library).values() if p.get("plan_id") == plan_id)


def test_postcodes_the_plan_isnt_sold_at_are_excluded(eme, library):
    postcode_table(library, {"Essential Energy": ["2580", "2582", "2620", "2650"]})
    offer(eme, "COV3000001MRE1")["data"]["geography"]["includedPostcodes"] = ["2580", "2650"]
    run(eme)
    plan = library_plan(library, "COV3000001MRE1")
    assert plan["excluded_postcodes"] == ["2582", "2620"]
    assert validate_plan(plan).ok

    # sold everywhere now: the exclusion goes, and that's an update
    eme.details["COV3000001MRE1"]["data"]["geography"]["includedPostcodes"] = ["2580", "2582", "2620", "2650"]
    assert run(eme).updated
    assert "excluded_postcodes" not in library_plan(library, "COV3000001MRE1")


def test_no_included_postcodes_excludes_nothing(eme, library):
    postcode_table(library, {"Essential Energy": ["2580", "2582"]})
    offer(eme, "COV3000002MRE1")
    run(eme)
    assert "excluded_postcodes" not in library_plan(library, "COV3000002MRE1")


def test_excluded_postcodes_unit():
    plan = {"dnsp": "Ausgrid"}
    imp.excluded_postcodes(plan, ["2000"], {"Ausgrid": {"2000", "2010"}, "Endeavour Energy": {"2150"}})
    assert plan["excluded_postcodes"] == ["2010"]
    imp.excluded_postcodes(plan, None, {"Ausgrid": {"2000", "2010"}})
    assert "excluded_postcodes" not in plan


def test_gas_plans_go_in_the_gas_folder(eme, library):
    """--fuel gas: gas plans listed, gas networks asked for, written under plans/AU/Gas/ (2026-12-10)."""
    from test_importer_cdr import GAS
    detail = copy.deepcopy(GAS)
    eme.plans = [{"planId": "XYZ1000001MRG1@EME", "fuelType": "GAS", "customerType": "RESIDENTIAL",
                  "lastUpdated": "2026-10-01", "geography": {"distributors": ["Jemena Country Network"]}},
                 listed("COV2000001MRE1@EME")]  # an electricity plan: not this run's
    eme.details = {"XYZ1000001MRG1@EME": detail}
    report = run(eme, dnsps=["Jemena Country Network"], fuel="gas", pricing="tou", per_retailer=0)
    assert [(p["dnsp"], p["plan_id"]) for p in report.written] == [("Jemena Country Network", "XYZ1000001MRG1")]
    [path] = (library / "AU" / "Gas").rglob("*.json")
    assert path.relative_to(library).as_posix() == (
        "AU/Gas/NSW/ExampleEnergy/ExampleEnergy-ResidentialGasSaver-NSW-JemenaCountryNetwork-20261001.json")
    plan = json.loads(path.read_text(encoding="utf-8"))
    assert plan["fuel"] == "gas" and validate_plan(plan).ok
    assert eme.fetched == ["XYZ1000001MRG1@EME"]
