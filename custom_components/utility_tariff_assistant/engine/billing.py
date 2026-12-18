"""When bill periods start. Pure.

Retailers don't all bill on a fixed day of the month (the maintainer's bills, 2026-12-02): Amber monthly from the
7th; GloBird every 28 days, so the start date moves; CovaU and Red Energy on the meter read, a day or two either way.
So a cycle is one of:

- ``monthly``: on day ``day`` (1-28) of every month
- ``days``: every ``every`` days from ``anchor``
- ``reads``: only when a bill period is started by hand

and, in any mode, ``starts``: dates a bill period was started by hand (the "New bill period" action), which win
over the schedule from that date until the next scheduled or manual start.

A **next scheduled meter read** (``billing_next_read``; some retailers print it, CovaU's "Next Scheduled Meter Read
Date: 12 Feb 2027", maintainer 2026-12-11) is a start on the day after it, like a bill's read: the period rolls
then without anyone starting it, and the current one is known to end. The meter is read at some time that day, so
that day's use may belong to either bill; entering the bill afterwards settles it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

MODES = ("monthly", "days", "reads")
KEEP_STARTS = 6  # manual starts kept (older ones can't change any period still counted)


def _add_month(day: date, on: int) -> date:
    month = day.month % 12 + 1
    year = day.year + (day.month == 12)
    return date(year, month, on)


@dataclass(frozen=True)
class BillingCycle:
    mode: str = "monthly"
    day: int = 1  # monthly: the day of the month
    every: int = 28  # days: the length
    anchor: date | None = None  # days: a date a period started
    starts: tuple[date, ...] = field(default=())  # started by hand, oldest first

    def __post_init__(self) -> None:
        if self.mode not in MODES:
            raise ValueError(f"unknown billing mode {self.mode!r}")
        if not 1 <= self.day <= 28:
            raise ValueError("billing day must be 1-28")
        if self.mode == "days" and (self.anchor is None or not 7 <= self.every <= 100):
            raise ValueError("a cycle of days needs a start date and 7-100 days")

    # ----- options ----------------------------------------------------------

    @classmethod
    def from_options(cls, options: dict[str, Any]) -> BillingCycle:
        """From Active tariff's options (`billing_mode`, `billing_day`, `billing_every`, `billing_anchor`,
        `billing_starts`); entries from before modes existed have only `billing_day`."""
        anchor = options.get("billing_anchor")
        return cls(
            mode=options.get("billing_mode") or "monthly",
            day=int(options.get("billing_day") or 1),
            every=int(options.get("billing_every") or 28),
            anchor=date.fromisoformat(anchor) if anchor else None,
            starts=tuple(sorted({*(date.fromisoformat(s) for s in options.get("billing_starts") or ()),
                                 *_after_read(options.get("billing_next_read"))})),
        )

    def with_start(self, day: date) -> BillingCycle:
        """This cycle with a bill period started by hand on `day` (the last few kept)."""
        starts = tuple(sorted({*self.starts, day}))[-KEEP_STARTS:]
        return BillingCycle(self.mode, self.day, self.every, self.anchor, starts)

    # ----- periods ----------------------------------------------------------

    def _scheduled(self, day: date) -> date | None:
        """The scheduled start of the period containing `day` (None for meter reads)."""
        if self.mode == "monthly":
            if day.day >= self.day:
                return day.replace(day=self.day)
            previous = day.replace(day=1) - timedelta(days=1)
            return previous.replace(day=self.day)
        if self.mode == "days" and self.anchor is not None:  # always set for days (__post_init__)
            return self.anchor + timedelta(days=((day - self.anchor).days // self.every) * self.every)
        return None

    def start_for(self, day: date) -> date:
        """The first day of the bill period containing `day`.

        Meter-read cycles with nothing started yet count from the 1st of the month, so caps still reset."""
        found = [s for s in self.starts if s <= day]
        scheduled = self._scheduled(day)
        if scheduled is not None:
            found.append(scheduled)
        return max(found) if found else day.replace(day=1)

    def next_start(self, start: date) -> date | None:
        """When the period starting `start` ends: the next scheduled or manual start (None: not known yet)."""
        found = [s for s in self.starts if s > start]
        scheduled = self._scheduled(start)
        if self.mode == "monthly" and scheduled is not None:
            found.append(_add_month(scheduled, self.day))
        elif self.mode == "days" and scheduled is not None:
            found.append(scheduled + timedelta(days=self.every))
        elif self.mode == "reads" and (not self.starts or start < self.starts[0]):
            found.append(_add_month(start.replace(day=1), 1))  # nothing started yet: calendar months
        return min(found) if found else None


def _after_read(read: str | None) -> tuple[date, ...]:
    """The day after a scheduled meter read: its bill period's start."""
    return (date.fromisoformat(read) + timedelta(days=1),) if read else ()


def as_cycle(billing: BillingCycle | int) -> BillingCycle:
    """A cycle from a billing day (the ledgers and meters took one before modes existed)."""
    return billing if isinstance(billing, BillingCycle) else BillingCycle(day=billing)
