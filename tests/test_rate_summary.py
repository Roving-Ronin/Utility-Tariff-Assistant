"""The plan browser list's headline rates (scripts/rate_summary.py)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from rate_summary import summary  # noqa: E402

SOLARMAX = {
    "supply_charge": {"rate": 2.29999, "unit": "per_day"},
    "import": {"periods": [
        {"id": "offpeak", "name": "Off-peak", "rate": 0.165, "windows": [{"days": "all", "start": "00:00", "end": "06:00"}]},
        {"id": "free", "name": "Free", "tiers": [{"up_to_kwh": 50.0, "rate": 0.0}, {"use_period": "shoulder"}],
         "windows": [{"days": "all", "start": "11:00", "end": "14:00"}]},
        {"id": "peak", "name": "Peak", "rate": 0.45331, "windows": [{"days": "all", "start": "15:00", "end": "21:00"}]},
        {"id": "shoulder", "name": "Shoulder", "rate": 0.27478, "default": True},
    ]},
    "export": {"periods": [
        {"id": "super", "name": "Super FiT", "tiers": [{"up_to_kwh": 30.0, "rate": 0.15}, {"use_period": "standard"}],
         "windows": [{"days": "all", "start": "18:00", "end": "21:00"}]},
        {"id": "standard", "name": "Standard FiT", "rate": 0.05, "default": True},
    ]},
}


def test_time_of_use_plan():
    assert summary(SOLARMAX) == {
        "peak": 0.45331, "shoulder": 0.27478, "offpeak": 0.165, "free": ["11:00–14:00"],
        "fit_best": 0.15, "fit_paid": "All day", "supply": 2.29999,
    }


def test_single_rate_goes_under_peak():
    plan = {"supply_charge": {"rate": 1.1, "unit": "per_day"},
            "import": {"periods": [{"id": "anytime", "name": "Anytime", "rate": 0.3, "default": True}]}}
    assert summary(plan) == {"peak": 0.3, "single": True, "supply": 1.1}


def test_seasons_give_a_range_and_unknown_names_go_under_other():
    plan = {"import": {"periods": [
        {"id": "peak_nov_mar", "name": "Peak (Nov – Mar)", "rate": 0.5, "windows": []},
        {"id": "peak_apr_oct", "name": "Peak (Apr – Oct)", "rate": 0.4, "windows": []},
        {"id": "soak", "name": "Solar Soak", "rate": 0.2, "windows": []},
        {"id": "overnight", "name": "Overnight", "rate": 0.15, "default": True},
    ]}}
    assert summary(plan) == {"peak": [0.4, 0.5], "other": 0.2, "offpeak": 0.15}


def test_feed_in_paid_only_some_times():
    paid_window = {"export": {"periods": [
        {"id": "fit", "name": "Feed-in", "rate": 0.1, "windows": [{"days": "all", "start": "16:00", "end": "23:00"}]},
        {"id": "none", "name": "No feed-in", "rate": 0.0, "default": True},
    ]}}
    assert summary(paid_window) == {"fit_best": 0.1, "fit_paid": "16:00–23:00"}
    unpaid_window = {"export": {"periods": [
        {"id": "none", "name": "No feed-in", "rate": 0.0, "windows": [{"days": "all", "start": "11:00", "end": "16:00"}]},
        {"id": "fit", "name": "Feed-in", "rate": 0.05, "default": True},
    ]}}
    assert summary(unpaid_window) == {"fit_best": 0.05, "fit_paid": "Except 11:00–16:00"}


def test_gas_step_one_and_supply():
    plan = {"fuel": "gas", "supply_charge": {"rate": 0.869, "unit": "per_day"}, "import": {"periods": [
        {"id": "usage_jun_sep", "name": "Usage (Jun – Sep)", "tiers": [{"up_to_mj": 50, "rate": 0.03641}, {"rate": 0.03}]},
        {"id": "usage_oct_may", "name": "Usage (Oct – May)", "rate": 0.03333, "default": True},
    ]}}
    assert summary(plan) == {"step1": [0.03333, 0.03641], "supply": 0.869}


def test_water_has_none():
    assert summary({"fuel": "water", "supply_charge": {"rate": 100, "unit": "per_year"}}) == {}
