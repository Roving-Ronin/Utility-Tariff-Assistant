"""Shorter plan names: without the state, network or a repeated retailer name (and, for entry titles, the customer
type). Used for entry titles and entity slugs in Home Assistant and for library file names. Pure."""

from __future__ import annotations

import re
from typing import Any

STATES = ("NSW", "QLD", "VIC", "SA", "ACT", "TAS", "WA", "NT")
CUSTOMER_WORDS = ("Small Business", "Residential", "Resi", "Business")
# Networks as retailers shorten them in plan names ("Endeavour - RESI Time of Use")
NETWORK_SHORT = ("Endeavour", "Essential", "Ergon", "AusNet", "Ausgrid", "Energex", "Evoenergy", "TasNetworks")


def _known_words(customer: bool) -> list[str]:
    from .importers.cdr import DISTRIBUTORS  # pure; imported late to keep this module light

    words = {dnsp for _, dnsp, _ in DISTRIBUTORS} | set(STATES) | set(NETWORK_SHORT)
    if customer:
        words |= set(CUSTOMER_WORDS)
    return sorted(words, key=len, reverse=True)


def short_plan_name(plan: dict[str, Any], keep_customer_type: bool = False) -> str:
    """The plan's name without state, network, a repeated retailer name and (unless kept) the customer type.
    'CovaU SolarMax NSW Essential Residential TOU' -> 'SolarMax TOU' ('SolarMax Residential TOU' keeping it)."""
    name = str(plan.get("plan") or "")
    words = "|".join(re.escape(w) for w in _known_words(not keep_customer_type))
    name = re.sub(rf"(?<![A-Za-z0-9])(?:{words})(?![A-Za-z0-9])", " ", name, flags=re.IGNORECASE)
    name = re.sub(r"(?<=\s)-(?=[A-Za-z])", "", " " + name).strip()  # "ENGIE -Home" -> "ENGIE Home"
    name = re.sub(r"^[\s\-–·,:]+", "", re.sub(r"\s+", " ", name))  # "NSW - ENGIE - Perks" -> "ENGIE - Perks"
    retailer = str(plan.get("retailer") or "").strip()
    for prefix in [p for p in (retailer, retailer.split(" ")[0]) if p]:  # full name first; "GEE" of GEE Energy
        if name.lower().startswith(prefix.lower() + " "):
            name = name[len(prefix) + 1:]
            break
    name = re.sub(r"\(\s*\)", " ", name)  # "()" left by a network in brackets
    name = re.sub(r"\s*-\s*(?=[-)]|$)", " ", name)  # a dash left dangling
    name = re.sub(r"\)\s*-\s*(?=\()", ") ", name)  # "Load)- (electricity)" once the network's gone
    name = re.sub(r"^[\s\-–·,:]+|[\s\-–·,:]+$", "", name)
    name = re.sub(r"\s+", " ", name).strip()
    return name or str(plan.get("plan") or "Plan")
