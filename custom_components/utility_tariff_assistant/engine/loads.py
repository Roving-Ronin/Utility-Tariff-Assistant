"""Controlled loads: which of the household's controlled-load meters (1 or 2) each of a plan's loads is.

Plans name their controlled loads every which way (`controlled_load_1`, `single_rate_controlled_load`,
`general_controlled_load_2_usage`, `controlled_load_night`), and some list only a CL2. Active tariff has two fixed
slots, each with an energy sensor; a plan's loads are matched to them by the number in their name, else in order.
A plan entry can override the match. Pure.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

SLOTS = (1, 2)
_NUMBERED = re.compile(r"(?:\bcl|controlled[\s_-]*load)[\s_-]*([12])(?![0-9])", re.IGNORECASE)


def slot_number(*texts: str | None) -> int | None:
    """The controlled-load number a load's id or name gives ("controlled_load_2", "CL1"), if any."""
    for text in texts:
        if text and (match := _NUMBERED.search(text.replace("_", " "))):
            return int(match.group(1))
    return None


def default_slots(loads: Iterable[tuple[str, str | None]]) -> dict[str, int]:
    """Slot (1 or 2; 0 = not metered) for each `(id, name)`: the number in its id or name, else the first free
    slot in order. Loads past the two slots, or claiming a slot already taken, get the next free one or 0."""
    loads = list(loads)
    out: dict[str, int] = {}
    taken: set[int] = set()
    for load_id, name in loads:  # numbered loads first, so an unnumbered one can't take their slot
        number = slot_number(load_id, name)
        if number is not None and number not in taken:
            out[load_id] = number
            taken.add(number)
    for load_id, _name in loads:
        if load_id in out:
            continue
        free = next((s for s in SLOTS if s not in taken), 0)
        out[load_id] = free
        if free:
            taken.add(free)
    return out


def load_slots(loads: Iterable[tuple[str, str | None]], override: Mapping[str, int] | None = None) -> dict[int, str]:
    """Slot -> load id: the automatic match, with the entry's override (for loads it still has) on top. A slot
    claimed twice keeps the first load in plan order."""
    loads = list(loads)
    chosen = default_slots(loads)
    ids = {load_id for load_id, _ in loads}
    for load_id, slot in (override or {}).items():
        if load_id in ids and slot in (0, *SLOTS):
            chosen[load_id] = slot
    out: dict[int, str] = {}
    for load_id, _ in loads:
        slot = chosen.get(load_id, 0)
        if slot and slot not in out:
            out[slot] = load_id
    return out
