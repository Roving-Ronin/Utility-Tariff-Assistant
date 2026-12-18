"""Gas: meter readings to MJ, and block tariffs priced over a bill. Pure.

Household gas meters measure volume (m³). Bills are in MJ (maintainer 2026-12-10, his CovaU bill):

    MJ = (end read - start read) m³ x multiplier x correction factor x heat value
    178 m³ x 1.0000 x 0.9708 x 38.66 MJ/m³ = 6,680.54 MJ

The heat value (MJ/m³) is the gas's energy content, measured by the network; the correction factor (pressure and
temperature at the meter) is per meter. Both are on every bill.

Basic gas meters are read every two or three months, so nobody knows each day's use, and retailers price a block
"per day" over the whole bill (maintainer 2026-12-10): the first block is its limit x the bill's days, priced across
the bill's MJ however the use fell (30 MJ a day over 90 days: the first 2,700 MJ at step 1). A block per month is
its limit x the bill's months; a block per bill is as published. A bill spanning two seasons is priced in two parts,
each season's MJ against its own blocks over its own days.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

# Until a bill's figures are entered and with no published figure for the network: typical Australian values
TYPICAL_HEATING_VALUE = 38.5  # MJ/m³ (natural gas is ~37-39.5; his Jemena Country bill: 38.66)
TYPICAL_CORRECTION = 1.0  # pressure and temperature (his bill, Goulburn: 0.9708; higher towns read lower)

# What a gas meter sensor can report: volume (converted with the heat value) or energy (MJ already, or another unit)
VOLUME_TO_M3 = {"m³": 1.0, "L": 0.001, "ft³": 0.0283168466, "CCF": 2.83168466, "MCF": 28.3168466}
ENERGY_TO_MJ = {"MJ": 1.0, "GJ": 1000.0, "kWh": 3.6, "Wh": 0.0036, "MWh": 3600.0}

DAYS_A_MONTH = 365 / 12


def is_volume(unit: str | None) -> bool:
    return unit in VOLUME_TO_M3


def to_mj(amount: float, unit: str, heating_value: float = TYPICAL_HEATING_VALUE,
          correction: float = TYPICAL_CORRECTION) -> float:
    """MJ from a meter amount: volume x correction x heat value, or energy converted. ValueError for other units."""
    if unit in VOLUME_TO_M3:
        if heating_value <= 0 or correction <= 0:
            raise ValueError("heat value and correction factor must be above 0")
        return amount * VOLUME_TO_M3[unit] * correction * heating_value
    if unit in ENERGY_TO_MJ:
        return amount * ENERGY_TO_MJ[unit]
    raise ValueError(f"unsupported gas unit {unit!r}")


def price_per_m3(price_per_mj: float, heating_value: float = TYPICAL_HEATING_VALUE,
                 correction: float = TYPICAL_CORRECTION) -> float:
    """A $/MJ price as $/m³ of metered gas (for the Energy dashboard with an m³ meter)."""
    return price_per_mj * correction * heating_value


@dataclass(frozen=True)
class Block:
    """One block of a tariff: `up_to` MJ (None: the rest) at `rate` a MJ."""

    up_to: float | None
    rate: float


@dataclass(frozen=True)
class Part:
    """A stretch of a bill on one set of blocks (a season): its MJ, days, blocks and how they reset."""

    mj: float
    days: float
    blocks: Sequence[Block]
    reset: str = "day"  # day, month, bill or year (water: the bill year's steps, limits not scaled)
    already: float = 0.0  # year: what the bill year used before this stretch (it starts that far into the steps)


@dataclass(frozen=True)
class Priced:
    cost: float
    by_block: tuple[tuple[float, float], ...]  # (MJ, cost) per block, in order


def scale(reset: str, days: float) -> float:
    """How many times a block's limit fits a stretch of `days`: per day x days, per month x months, per bill x 1, per
    year x 1 (the year's limits, counted with what it used before: `Part.already`)."""
    if reset == "day":
        return days
    if reset == "month":
        return days / DAYS_A_MONTH
    if reset == "quarter":  # water: a quarter's allowance (Cootamundra-Gundagai: the first 39 kL a quarter)
        return days / (365 / 4)
    if reset in ("bill", "year"):
        return 1.0
    raise ValueError(f"unknown block reset {reset!r}")


def price_part(part: Part) -> Priced:
    """One stretch's cost: its MJ filled into the blocks, each limit scaled to the stretch."""
    if not part.blocks:
        raise ValueError("no blocks")
    times = scale(part.reset, part.days)
    start = max(part.already, 0.0) if part.reset == "year" else 0.0
    left, previous, cost, rows = max(part.mj, 0.0), 0.0, 0.0, []
    for i, block in enumerate(part.blocks):
        last = i == len(part.blocks) - 1 or block.up_to is None
        room = (block.up_to - max(previous, start)) * times if not last else 0.0
        size = left if last else max(min(left, room), 0.0)
        rows.append((size, size * block.rate))
        cost += size * block.rate
        left -= size
        if last:
            break
        previous = block.up_to
    return Priced(cost, tuple(rows))


def price_bill(parts: Sequence[Part]) -> float:
    """A bill's usage cost: each season's stretch priced on its own."""
    return sum(price_part(p).cost for p in parts)


def blocks_from_tiers(tiers: Sequence[object]) -> list[Block]:
    """Blocks from the engine's tiers (`up_to_kwh` holds the plan's unit: MJ for gas; `rate`)."""
    return [Block(getattr(t, "up_to_kwh", None), float(getattr(t, "rate", 0.0) or 0.0)) for t in tiers]


# ----- a bill from daily usage ----------------------------------------------------------------------------------

# A day's blocks: an id telling seasons apart, the blocks and how they reset (from the plan in force that day)
DayBlocks = tuple[str, Sequence[Block], str]


def days_between(first: date, last: date) -> list[date]:
    """Every day from `first` to `last`, both included (none when `last` is before `first`)."""
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def bill_parts(daily_mj: Mapping[date, float], first: date, last: date,
               blocks_on: Callable[[date], DayBlocks]) -> list[Part]:
    """The bill from `first` to `last` as parts, one per run of days on the same blocks (a season). Every day counts
    towards the limits, used or not: a per-day block is its limit x the bill's days."""
    parts: list[Part] = []
    key, blocks, reset, mj, days = None, (), "day", 0.0, 0
    for day in days_between(first, last):
        k, b, r = blocks_on(day)
        if k != key and days:
            parts.append(Part(mj, days, blocks, reset))
            mj, days = 0.0, 0
        key, blocks, reset = k, b, r
        mj += daily_mj.get(day, 0.0)
        days += 1
    if days:
        parts.append(Part(mj, days, blocks, reset))
    return parts


def marginal_rate(part: Part) -> float:
    """The price of the next MJ in a stretch so far: the block its MJ have reached, limits x its days."""
    times = scale(part.reset, part.days)
    used = part.mj + (max(part.already, 0.0) if part.reset == "year" else 0.0)
    for i, block in enumerate(part.blocks):
        # Limits are where each block ends, counted from the start (as the tiers' up_to_mj)
        if block.up_to is None or i == len(part.blocks) - 1 or used < block.up_to * times:
            return block.rate
    return part.blocks[-1].rate if part.blocks else 0.0


def scale_to_reads(daily: Mapping[date, float], first: date, last: date, billed: float) -> dict[date, float]:
    """Days `first`-`last` scaled so they add up to the bill's reads (`billed`, the meter's own figure), keeping
    the shape the sensor saw. Days with nothing counted share it evenly."""
    days = days_between(first, last)
    counted = sum(daily.get(d, 0.0) for d in days)
    if not days or billed < 0:
        return dict(daily)
    out = dict(daily)
    if counted > 0:
        factor = billed / counted
        for d in days:
            out[d] = daily.get(d, 0.0) * factor
    else:
        for d in days:
            out[d] = billed / len(days)
    return out
