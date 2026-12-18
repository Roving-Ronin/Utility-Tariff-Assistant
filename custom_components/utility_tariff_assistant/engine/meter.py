"""Per-period energy and cost accounting for one stream.

A Ledger takes readings from a cumulative energy sensor (kWh) and splits
each increase across the plan's periods, pricing it as it goes. It keeps
three buckets that reset on their own clocks, in plan-local time:

- ``day``: local midnight
- ``month``: the 1st of the month (used for ``tier_reset: month``)
- ``cycle``: the bill period (a ``BillingCycle``: monthly on a day, every N days, or on meter reads; used for
  ``tier_reset: bill`` and the bill)

When a bucket resets, its totals are kept as ``previous[kind]``. The last ``HISTORY_DAYS`` days are kept too, so a
bill period found to have started on an earlier day (a meter read entered when the bill arrives) is recounted
from that day.

How an increase is split: the energy between two readings is assumed to
have been used evenly over the time between them. If a period boundary or
a midnight falls inside that time, the energy is shared out in proportion
to the time either side, and each share is priced at the rate in force for
its part. Capped (tiered) rates are split exactly at the cap.

Pure Python: no Home Assistant imports.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .billing import BillingCycle, as_cycle
from .resolver import Resolver

BUCKETS = ("day", "month", "cycle")
TIER_RESET_BUCKET = {"day": "day", "month": "month", "bill": "cycle"}
# A drop smaller than this fraction of the last reading is sensor jitter,
# not a meter reset, and is ignored.
JITTER_FRACTION = 0.01
EPSILON = 1e-9
# Days kept: a bill period started late is recounted from them (a read entered when the bill comes), and a backfill
# from Home Assistant's statistics fills them. A quarter's bill and some (maintainer 2026-12-02: quarterly billing).
HISTORY_DAYS = 100


def bucket_start(kind: str, day: date, billing: BillingCycle | int) -> date:
    """First day of the bucket of `kind` that contains `day`."""
    if kind == "day":
        return day
    if kind == "month":
        return day.replace(day=1)
    if kind == "cycle":
        return as_cycle(billing).start_for(day)
    raise ValueError(f"unknown bucket kind: {kind!r}")


@dataclass
class Bucket:
    """kWh and cost per period id since `start` (a plan-local date)."""

    start: date
    kwh: dict[str, float] = field(default_factory=dict)
    cost: dict[str, float] = field(default_factory=dict)

    @property
    def total_kwh(self) -> float:
        return sum(self.kwh.values())

    @property
    def total_cost(self) -> float:
        return sum(self.cost.values())

    def add(self, period_id: str, kwh: float, cost: float) -> None:
        self.kwh[period_id] = self.kwh.get(period_id, 0.0) + kwh
        self.cost[period_id] = self.cost.get(period_id, 0.0) + cost

    def to_dict(self) -> dict[str, Any]:
        return {"start": self.start.isoformat(), "kwh": dict(self.kwh), "cost": dict(self.cost)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Bucket:
        return cls(
            start=date.fromisoformat(data["start"]),
            kwh={k: float(v) for k, v in data.get("kwh", {}).items()},
            cost={k: float(v) for k, v in data.get("cost", {}).items()},
        )


class Ledger:
    """Energy and cost accounting for one stream of a plan."""

    def __init__(self, resolver: Resolver, stream_key: str, billing: BillingCycle | int = 1, *,
                 billing_day: int | None = None) -> None:
        self.resolver = resolver
        self.stream_key = stream_key
        self.billing = as_cycle(billing_day if billing_day is not None else billing)
        self.billing_day = self.billing.day
        self.buckets: dict[str, Bucket] = {}
        self.history: dict[date, Bucket] = {}  # finished days, the last HISTORY_DAYS
        self.previous: dict[str, Bucket | None] = dict.fromkeys(BUCKETS)
        self.last_reading: float | None = None
        self.last_time: datetime | None = None
        # Everything counted since the ledger began (never reset): the running totals cost sensors build on
        self.total_kwh = 0.0
        self.total_cost = 0.0
        self.since: date | None = None  # the first day counted from (a whole day only if counted from its midnight)

    # ----- buckets ------------------------------------------------------

    def roll(self, moment: datetime) -> bool:
        """Start new buckets for any that `moment` has moved past.

        Returns True if any bucket was reset.
        """
        day = self.resolver.local(moment).date()
        rolled = False
        for kind in BUCKETS:
            start = bucket_start(kind, day, self.billing)
            current = self.buckets.get(kind)
            if current is None:
                self.buckets[kind] = Bucket(start)
            elif start > current.start:
                if kind == "day":
                    self._keep_day(current)
                self.previous[kind] = current
                self.buckets[kind] = Bucket(start)
                if kind == "cycle" and start < day:
                    self._recount_cycle(start)
                rolled = True
        return rolled

    def _keep_day(self, bucket: Bucket) -> None:
        self.history[bucket.start] = Bucket(bucket.start, dict(bucket.kwh), dict(bucket.cost))
        oldest = bucket.start - timedelta(days=HISTORY_DAYS)
        self.history = {d: b for d, b in self.history.items() if d > oldest}

    def _recount_cycle(self, start: date) -> None:
        """A bill period that began before today (started by hand on an earlier day): the days since `start` move
        from the previous period into it, from the kept days (and today's bucket)."""
        new, old = self.buckets["cycle"], self.previous["cycle"]
        days = [b for d, b in self.history.items() if start <= d]
        if "day" in self.buckets:
            days.append(self.buckets["day"])
        for day_bucket in days:
            if day_bucket.start < start or (old is not None and day_bucket.start < old.start):
                continue
            for period_id, kwh in day_bucket.kwh.items():
                cost = day_bucket.cost.get(period_id, 0.0)
                new.add(period_id, kwh, cost)
                if old is not None:
                    old.add(period_id, -kwh, -cost)

    def _bucket_for(self, kind: str, moment: datetime | None) -> Bucket | None:
        """The bucket energy used at `moment` belongs in.

        Usually the current one. If the buckets have already rolled past
        `moment` (a reading arrives just after midnight for energy used just
        before it), it is the previous bucket when that one covers `moment`.
        """
        current = self.buckets.get(kind)
        if current is None or moment is None:
            return current
        start = bucket_start(kind, self.resolver.local(moment).date(), self.billing)
        if start >= current.start:
            return current
        previous = self.previous.get(kind)
        if previous is not None and previous.start == start:
            return previous
        return current

    def bucket_start_time(self, kind: str) -> datetime:
        """Plan-local midnight at which the current `kind` bucket began."""
        return self.resolver.at(self.buckets[kind].start, 0)

    def used_for_tiers(self, moment: datetime | None = None) -> dict[str, float]:
        """kWh counted so far, per period, since each period's tier reset."""
        used: dict[str, float] = {}
        if moment is None:
            plan = self.resolver.versions[-1]
        else:
            plan = self.resolver.plan_for(self.resolver.local(moment).date())
        for period in plan.stream(self.stream_key).periods:
            kind = TIER_RESET_BUCKET.get(period.tier_reset, "day")
            bucket = self._bucket_for(kind, moment)
            used[period.id] = bucket.kwh.get(period.id, 0.0) if bucket else 0.0
        return used

    # ----- readings -----------------------------------------------------

    def add_reading(self, reading: float, moment: datetime) -> bool:
        """Account for a new cumulative reading. Returns True if anything changed.

        The first reading only sets the baseline. A drop of more than
        JITTER_FRACTION is taken as the source meter resetting to zero, so
        the new reading itself is the energy used since.
        """
        moment = moment.astimezone(UTC)
        if self.last_reading is None or self.last_time is None:
            self.last_reading = reading
            self.last_time = moment
            if self.since is None:
                self.since = self.resolver.local(moment).date()
            return self.roll(moment)

        if moment < self.last_time:
            # Out of order; keep the newer baseline.
            return False

        delta = reading - self.last_reading
        if delta < 0:
            if -delta <= abs(self.last_reading) * JITTER_FRACTION:
                return False
            delta = max(reading, 0.0)

        start = self.last_time
        self.last_reading = reading
        self.last_time = moment
        if delta <= EPSILON:
            return self.roll(moment)
        self._spread(delta, start, moment)
        return True

    def _spread(self, kwh: float, start: datetime, end: datetime) -> None:
        """Share `kwh` over [start, end] across period boundaries and price it."""
        points = [start]
        points += [
            b.astimezone(UTC)
            for b in self.resolver.boundaries(self.stream_key, start, end)
            if b.astimezone(UTC) < end
        ]
        points.append(end)
        span = (end - start).total_seconds()
        if span <= 0:
            self._charge(kwh, end)
            return
        for seg_start, seg_end in itertools.pairwise(points):
            share = kwh * (seg_end - seg_start).total_seconds() / span
            if share > EPSILON:
                self._charge(share, seg_start)

    def _charge(self, kwh: float, moment: datetime) -> None:
        """Add `kwh` used at `moment`, splitting at any cap it crosses."""
        self.roll(moment)
        remaining = kwh
        for _ in range(100):
            if remaining <= EPSILON:
                return
            used = self.used_for_tiers(moment)
            result = self.resolver.rate_at(self.stream_key, moment, used)
            period = result.period
            take = remaining
            if period.tiered and result.tier_index is not None:
                cap = period.tiers[result.tier_index].up_to_kwh
                if cap is not None:
                    room = cap - used.get(period.id, 0.0)
                    if room > EPSILON:
                        take = min(remaining, room)
            cost = take * result.rate
            for kind in self.buckets:
                self._bucket_for(kind, moment).add(period.id, take, cost)
            self.total_kwh += take
            self.total_cost += cost
            remaining -= take
        raise RuntimeError("tier split did not converge")

    # ----- replay -------------------------------------------------------

    def replay(self, start: datetime, changes: list[tuple[datetime, datetime, float]]) -> None:
        """Start again from `start` and count `changes`: kWh used in each `(from, to)` stretch, oldest first (Home
        Assistant's hourly statistics for the bill period so far). Each is shared out over its own stretch, so an
        hour that crosses a period boundary is split by time, as any reading is; time with no row counts nothing."""
        self.buckets, self.history = {}, {}
        self.previous = dict.fromkeys(BUCKETS)
        self.last_reading = self.last_time = None
        self.total_kwh = self.total_cost = 0.0
        self.since = None
        self.add_reading(0.0, start)
        total = 0.0
        for begins, ends, kwh in changes:
            self.add_reading(total, begins)  # nothing used between rows
            total += max(kwh, 0.0)  # statistics correct a meter reset themselves: a negative change is a correction
            self.add_reading(total, ends)

    def rebase(self, reading: float, moment: datetime) -> None:
        """Carry on from the live sensor: `reading` at `moment` is the next baseline (nothing is counted for it)."""
        self.last_reading = reading
        self.last_time = moment.astimezone(UTC)
        self.roll(moment)

    def day_totals(self) -> dict[date, tuple[float, float]]:
        """kWh and cost per day: the kept days and today."""
        days = {d: (b.total_kwh, b.total_cost) for d, b in self.history.items()}
        if (today := self.buckets.get("day")) is not None:
            days[today.start] = (today.total_kwh, today.total_cost)
        return days

    # ----- adjustments --------------------------------------------------

    def reset(self, kind: str, moment: datetime) -> None:
        """End the current `kind` bucket now; it becomes `previous[kind]`."""
        day = self.resolver.local(moment).date()
        if kind in self.buckets:
            self.previous[kind] = self.buckets[kind]
        self.buckets[kind] = Bucket(day)

    # ----- persistence --------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "stream": self.stream_key,
            "billing_day": self.billing_day,
            "history": {d.isoformat(): b.to_dict() for d, b in sorted(self.history.items())},
            "last_reading": self.last_reading,
            "last_time": self.last_time.isoformat() if self.last_time else None,
            "buckets": {k: b.to_dict() for k, b in self.buckets.items()},
            "previous": {k: b.to_dict() for k, b in self.previous.items() if b is not None},
            "total_kwh": self.total_kwh,
            "total_cost": self.total_cost,
            "since": self.since.isoformat() if self.since else None,
        }

    def restore(self, data: dict[str, Any]) -> None:
        """Load state saved by `to_dict`. Buckets roll on the next reading."""
        self.last_reading = data.get("last_reading")
        last_time = data.get("last_time")
        self.last_time = datetime.fromisoformat(last_time) if last_time else None
        self.buckets = {
            k: Bucket.from_dict(v) for k, v in data.get("buckets", {}).items() if k in BUCKETS
        }
        # Added after the first release: older saved ledgers start their totals at 0
        self.total_kwh = float(data.get("total_kwh", 0.0))
        self.total_cost = float(data.get("total_cost", 0.0))
        self.previous = dict.fromkeys(BUCKETS)
        for k, v in data.get("previous", {}).items():
            if k in BUCKETS:
                self.previous[k] = Bucket.from_dict(v)
        # Kept days were added with billing cycles: older saved ledgers have none (a late start recounts nothing)
        self.history = {date.fromisoformat(d): Bucket.from_dict(b) for d, b in (data.get("history") or {}).items()}
        since = data.get("since")  # added with plan comparisons: older saves don't know (not "complete")
        self.since = date.fromisoformat(since) if since else None
