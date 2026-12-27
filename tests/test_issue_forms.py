"""The issue forms (one per fuel, maintainer 2026-12-27) and what reads them: they parse, the issue validator lists
every form's headings, and the labels and options the Plan feedback workflow looks for are on the forms."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = Path(__file__).resolve().parents[1]
FORMS = ROOT / ".github" / "ISSUE_TEMPLATE"
VALIDATOR = ROOT / ".github" / "workflows" / "issue_validator.yaml"
FEEDBACK = ROOT / ".github" / "workflows" / "plan-feedback.yaml"
sys.path.insert(0, str(ROOT / "scripts"))


def form(name: str) -> dict:
    return yaml.safe_load((FORMS / name).read_text(encoding="utf-8"))


def fields(name: str) -> list[dict]:
    return [b for b in form(name)["body"] if b["type"] != "markdown"]


def labels(name: str) -> list[str]:
    """The headings an issue from the form has (tick boxes show none of their own)."""
    return [b["attributes"]["label"] for b in fields(name) if b["type"] != "checkboxes"]


def ids(name: str) -> set[str]:
    return {b["id"] for b in fields(name) if "id" in b}


def options(name: str, field_id: str) -> list[str]:
    return next(b for b in fields(name) if b["id"] == field_id)["attributes"]["options"]


FORM_FILES = sorted(p.name for p in FORMS.glob("*.yml") if p.name != "config.yml")


@pytest.mark.parametrize("name", FORM_FILES)
def test_every_form_parses(name):
    data = form(name)
    assert data["name"] and data["description"] and data["body"]
    named = [b["id"] for b in fields(name) if "id" in b]
    assert len(set(named)) == len(named)  # ids unique


def test_validator_lists_every_form_and_its_headings():
    copies = re.findall(r"const TEMPLATES = (\{.*?\});\n", VALIDATOR.read_text(encoding="utf-8"))
    assert copies and len(set(copies)) == 1  # every job has the same list
    templates = json.loads(copies[0])
    assert sorted(t["file"] for t in templates.values()) == FORM_FILES
    for template in templates.values():
        assert template["headings"] == labels(template["file"]), template["file"]
        assert set(template["distinctive"]) <= set(template["headings"])


def test_each_fuel_has_its_own_form():
    names = {name: form(name)["name"] for name in FORM_FILES}
    assert "Electricity" in names["plan_submission.yml"]
    assert "Gas" in names["gas_plan.yml"]
    assert "Water" in names["water_rates.yml"]


@pytest.mark.parametrize("name", ["plan_submission.yml", "gas_plan.yml"])
def test_plan_forms_carry_what_plan_feedback_reads(name):
    # The same field ids, so Home Assistant's Share this plan and the plan browser fill either form
    assert ids("plan_submission.yml") <= ids(name) | {"dnsp"}
    assert {"New or correction?", "Source", "Plan ID and effective date"} <= set(labels(name))
    assert {"Correction to a library plan", "No longer available on Energy Made Easy"} <= set(options(name, "kind"))


def test_water_form_takes_a_correction_and_a_link():
    assert "Correction to a library plan" in options("water_rates.yml", "kind")
    assert {"New or correction?", "Library plan", "Price list"} <= set(labels("water_rates.yml"))
    # The plan browser's water Report a problem link fills these
    assert {"kind", "library-plan", "provider", "notes", "state", "price-list"} <= ids("water_rates.yml")


def test_plan_feedback_reads_the_forms_labels():
    text = FEEDBACK.read_text(encoding="utf-8")
    for label in ("New or correction", "Source", "Library plan", "Plan ID and effective date", "Plan file"):
        assert f"field('{label}" in text, label


def test_network_lists_are_drop_downs_written_by_the_script():
    """Pick a network rather than type it (maintainer 2026-12-28); scripts/build_issue_forms.py keeps the lists."""
    import build_issue_forms as bif

    for name in bif.SOURCES:
        network = next(b for b in fields(name) if b["id"] == "dnsp")
        assert network["type"] == "dropdown"
        names = network["attributes"]["options"]
        assert names[-1] == bif.NOT_LISTED and len(names) > 5
        assert names[:-1] == sorted(names[:-1], key=str.casefold)
        text = (FORMS / name).read_text(encoding="utf-8")
        assert bif.with_options(text, names[:-1]) == text  # writing the same list changes nothing


def test_with_options_replaces_only_the_generated_items():
    import build_issue_forms as bif

    text = f"      options:\n        {bif.MARKER}\n        - \"Old\"\n        - \"Gone\"\n    validations:\n"
    new = bif.with_options(text, ["AGN Albury", "Jemena - Capital Region"])
    assert new == (f"      options:\n        {bif.MARKER}\n        - \"AGN Albury\"\n"
                   f"        - \"Jemena - Capital Region\"\n        - \"Not listed\"\n    validations:\n")


DISCUSSION_FORMS = ROOT / ".github" / "DISCUSSION_TEMPLATE"


@pytest.mark.parametrize("name", sorted(p.name for p in DISCUSSION_FORMS.glob("*.yml")))
def test_every_discussion_form_parses(name):
    data = yaml.safe_load((DISCUSSION_FORMS / name).read_text(encoding="utf-8"))
    assert data["body"] and any(b["type"] != "markdown" for b in data["body"])


def test_discussion_q_and_a_forms_list_the_networks():
    """Each fuel's Q&A form (named after its category's slug) has its networks to pick from (maintainer 2026-12-28)."""
    import build_issue_forms as bif

    for name in bif.DISCUSSION_SOURCES:
        text = (DISCUSSION_FORMS / name).read_text(encoding="utf-8")
        network = next(b for b in yaml.safe_load(text)["body"] if b.get("id") == "network")
        names = network["attributes"]["options"]
        assert names[-1] == bif.NOT_LISTED and len(names) > 5
        assert bif.with_options(text, names[:-1]) == text
