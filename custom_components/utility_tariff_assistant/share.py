"""Build a pre-filled GitHub plan submission link for a plan (the electricity or gas plan form).

Nothing is sent from Home Assistant: the user opens the link, checks the
form on GitHub and submits it from their own account. Only the plan goes in
the link (rates, times, retailer, region); never meter totals, sensor names
or anything else from the entry. No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any
from urllib.parse import urlencode

from .const import CONF_LIBRARY_FILE, CONF_SOURCE, SOURCE_LIBRARY
from .engine.library_paths import current_path

ISSUE_FORM_URL = "https://github.com/Roving-Ronin/Utility-Tariff-Assistant/issues/new"
TEMPLATE = "plan_submission.yml"  # electricity's (its name kept: released versions link to it)
GAS_TEMPLATE = "gas_plan.yml"  # the same field ids (maintainer 2026-12-27: a form per fuel)
# GitHub refuses (414) or truncates very long URLs; stay well under ~8 KB.
MAX_URL_LENGTH = 7500
STATES = ("NSW", "ACT", "VIC", "QLD", "SA", "TAS", "WA", "NT")

# Option labels of the form's "New or correction?" dropdown
KIND_NEW = "New plan"
KIND_CORRECTION = "Correction to a library plan"
# Option labels of the form's "Customer type" dropdown
CUSTOMER_TYPES = {"residential": "Residential", "business": "Business"}


@dataclass(frozen=True)
class ShareLink:
    """The link, and whether the plan JSON fitted in it."""

    url: str
    plan_in_link: bool
    plan_json: str


def plan_title(plan: dict[str, Any]) -> str:
    dnsp = f", {plan['dnsp']}" if plan.get("dnsp") else ""
    prefix = "[Gas]" if plan.get("fuel") == "gas" else "[Plan]"
    return f"{prefix} {plan.get('retailer', '?')} {plan.get('plan', '?')} ({plan.get('region', '?')}{dnsp})"


def build_share_link(
    plan: dict[str, Any], source: dict[str, Any] | None, integration_version: str
) -> ShareLink:
    """A link to the plan submission form with its fields filled in.

    The plan JSON goes in the link when it fits; otherwise the link carries
    everything else and the user pastes the JSON (shown to them) themselves.
    """
    source = source or {}
    from_library = source.get(CONF_SOURCE) == SOURCE_LIBRARY
    plan_text = json.dumps(plan, indent=2, ensure_ascii=False)

    plan_id = plan.get("plan_id") or "unknown"
    fields: dict[str, str] = {
        "template": GAS_TEMPLATE if plan.get("fuel") == "gas" else TEMPLATE,
        "title": plan_title(plan),
        "kind": KIND_CORRECTION if from_library else KIND_NEW,
        "retailer-plan": f"{plan.get('retailer', '')} {plan.get('plan', '')}".strip(),
        "dnsp": plan.get("dnsp") or "",
        "plan-id": f"{plan_id}, from {plan.get('effective_from', '?')}",
        "rates": "See the plan JSON below.",
        "source": _source_text(plan, source, integration_version),
    }
    if plan.get("customer_type") in CUSTOMER_TYPES:
        fields["customer-type"] = CUSTOMER_TYPES[plan["customer_type"]]
    if plan.get("region") in STATES:
        fields["state"] = plan["region"]

    with_plan = _url({**fields, "plan-json": plan_text})
    if len(with_plan) <= MAX_URL_LENGTH:
        return ShareLink(with_plan, True, plan_text)
    fields["rates"] = "Plan JSON too long for the link: pasted below by hand."
    return ShareLink(_url(fields), False, plan_text)


CONFIRM_TEMPLATE = "plan_confirmation.yml"


def confirm_title(plan: dict[str, Any]) -> str:
    return "[Confirm]" + plan_title(plan).split("]", 1)[1]


def build_confirm_link(plan: dict[str, Any], source: dict[str, Any] | None) -> str | None:
    """A link to the "Confirm a plan" form, fully filled in (the plan browser's Confirm this plan), for a plan
    taken from the library: the person presses Submit and the Plan feedback workflow records it. Only the
    library file and plan ID go in the link. None for a plan that didn't come from the library."""
    source = source or {}
    file = source.get(CONF_LIBRARY_FILE)
    if source.get(CONF_SOURCE) != SOURCE_LIBRARY or not isinstance(file, str) or not file.startswith("plans/"):
        return None
    return _url({"template": CONFIRM_TEMPLATE, "title": confirm_title(plan), "plan-file": current_path(file),
                 "plan-id": plan.get("plan_id") or ""})


def _source_text(plan: dict[str, Any], source: dict[str, Any], version: str) -> str:
    parts = [f"Shared from Home Assistant (Utility Tariff Assistant {version})"]
    if source.get(CONF_SOURCE) == SOURCE_LIBRARY and source.get(CONF_LIBRARY_FILE):
        parts.append(f"library file {current_path(str(source[CONF_LIBRARY_FILE]))}")
    if url := (plan.get("source") or {}).get("url"):
        parts.append(str(url))
    return "; ".join(parts)


def _url(fields: dict[str, str]) -> str:
    return f"{ISSUE_FORM_URL}?{urlencode(fields)}"
