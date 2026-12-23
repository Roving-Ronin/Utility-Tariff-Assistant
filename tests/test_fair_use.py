"""Fair use notes (scripts/fair_use.py, plans/AU/fair_use.json; maintainer 2026-12-23)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import fair_use  # noqa: E402

TABLE = [{"retailer": "OVO Energy", "plans": "Free 4", "free_period_only": True,
          "url": "https://example.com/fair-use/", "note": "more than 24 kWh a day routinely can end the plan"}]


def plan(name="The Free 4 Plan", free=True, notes="Converted from Energy Made Easy. Feed-in is called 'FiT'."):
    periods = [{"id": "peak", "rate": 0.4, "default": True}, {"id": "free", "rate": 0.0 if free else 0.2}]
    return {"retailer": "OVO Energy", "plan": name, "import": {"periods": periods}, "notes": notes}


def test_adds_the_note_once():
    p = plan()
    assert fair_use.apply(p, TABLE)
    assert p["notes"].endswith("Fair use (OVO Energy's policy, https://example.com/fair-use/): more than 24 kWh a day "
                               "routinely can end the plan.")
    assert p["notes"].startswith("Converted from Energy Made Easy.")
    assert not fair_use.apply(p, TABLE)  # already there


def test_replaces_an_older_note_and_keeps_notes_after_it():
    p = plan(notes="Converted. Fair use (OVO Energy's policy, https://old.example.com/a.b): old wording. New meters: x.")
    assert fair_use.apply(p, TABLE)
    assert "old wording" not in p["notes"] and "https://old.example.com" not in p["notes"]
    assert "New meters: x." in p["notes"] and p["notes"].count("Fair use (") == 1


def test_only_plans_it_covers():
    assert not fair_use.apply(plan(name="The One Plan"), TABLE)  # another plan
    assert not fair_use.apply(plan(free=False), TABLE)  # no free period
    other = {**plan(), "retailer": "AGL"}
    assert not fair_use.apply(other, TABLE)
    gas = {**plan(), "fuel": "gas"}
    assert not fair_use.apply(gas, TABLE)


def test_removes_a_note_that_no_longer_applies():
    p = plan(notes="Fair use (OVO Energy's policy, https://example.com/fair-use/): gone.")
    assert fair_use.apply(p, [])
    assert "notes" not in p


def test_the_table_loads_and_its_notes_have_no_full_stop(tmp_path):
    assert fair_use.load()  # the library's own table
    bad = {"format": "uta_fair_use", "version": 1, "retailers": [{**TABLE[0], "note": "one. two"}]}
    path = tmp_path / "fair_use.json"
    path.write_text(json.dumps(bad))
    with pytest.raises(ValueError):
        fair_use.load(path)
