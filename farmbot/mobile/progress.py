"""Local, read-only upgrade forecasts. Only the normal upgrade task may pay."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from heapq import heappop, heappush

from farmbot import thplans, tracker
from farmbot.mobile.times import TIMES
from farmbot.upgradeparts.builders import builder_limit

SLOTS = {"buildings": "builders", "army": "lab", "pets": "pets"}
PRIORITIES = {"building": "builders", "research": "lab", "pets": "pets"}


def whole(job) -> int:
    """The seconds a job takes from start to end, 0 if the game's tables didn't have it yet."""
    minutes = TIMES.get(job.what, ())
    return minutes[job.level] * 60 if job.level < len(minutes) else 0


def plan(
    village, cfg, now, available, prices, balance, started, durations=None, pending=()
):
    """Spend the observed balance in time order, without assuming future loot.

    Every worker returns to the queue only after a funded job with a known
    duration. A shortage is a suggestion, never a projected completion.
    """
    jobs = tracker.jobs(village, now)
    events = []
    exported = defaultdict(list)
    for job in jobs:
        event = dict(place=job.where, name=job.name, at=job.ends, slot=job.slot)
        if full := whole(job):
            event["full"] = full
        if job.where == "home":
            exported[job.slot].append(event)
        else:
            events.append(event)
    # A verified payment occupies a worker immediately. Until the next
    # export, estimate its finish only from that exact row's timer.
    recent = defaultdict(list)
    for (slot, name, _, _), paid, seconds in pending:
        if paid < getattr(village, "timestamp", 0):
            continue
        end = paid + seconds if seconds else None
        if end and end <= now:
            continue
        recent[slot].append(end)
        if end:
            events.append(
                dict(place="home", slot=slot, name=name, at=end, full=seconds, paid=True)
            )
    slots = {}
    for slot in SLOTS.values():
        total = getattr(village, "builders", 0) if slot == "builders" else 1
        capacity = min(total or 6, 6)
        occupied = min(capacity, len(recent[slot]))
        free = min(max(available.get(slot) or 0, 0), capacity - occupied)
        # A boost may have made a worker free ahead of the old export.
        # Retain the later timers when the live counter takes precedence.
        room = capacity - occupied - free
        active = exported[slot][-room:] if room > 0 else []
        events.extend(active)
        times = [now] * free + [e["at"] for e in active]
        times.extend(end for end in recent[slot][-capacity:] if end)
        if slot == "builders":
            # With no known worker total the upgrade task uses the live
            # counter only. Never invent workers to reach the configured limit.
            limit = (
                builder_limit(capacity, cfg.builders)
                if total or cfg.builders < 0
                else capacity
            )
            times = sorted(times)[capacity - limit :]
        slots[slot] = times
    if not cfg.enabled or balance is None:
        return sorted(events, key=lambda event: event["at"])
    cfg = thplans.applied(cfg, village.town_hall if village else None)
    money = {
        kind: max(0, amount - max(0, getattr(cfg, "reserve_" + kind)))
        for kind, amount in asdict(balance).items()
    }
    order = list(dict.fromkeys(PRIORITIES[k] for k in cfg.order if k in PRIORITIES))
    enabled = {"builders": cfg.buildings, "lab": cfg.lab, "pets": cfg.pets}
    picks = {"builders": cfg.only, "lab": cfg.research_only, "pets": []}
    offers = {}
    workers = []
    for rank, slot in enumerate(order):
        if not enabled[slot]:
            continue
        only = picks[slot]
        offers[slot] = {
            p
            for p in prices
            if p[0] == slot
            and p not in started
            and (not only or p[1] in only)
            and p[2] in money
            and p[3] > 0
        }
        for at in slots[slot]:
            heappush(workers, (at, rank, slot))

    while workers:
        at, rank, slot = heappop(workers)
        if not offers[slot]:
            continue
        only = picks[slot]

        def priority(p):
            _, name, kind, cost = p
            return (
                cost > money[kind],
                only.index(name) if only else 0,
                -cost,
                name,
                kind,
            )

        item = min(offers[slot], key=priority)
        offers[slot].remove(item)
        _, name, kind, cost = item
        missing = max(0, cost - money[kind])
        event = dict(
            place="home",
            slot=slot,
            name=name,
            at=at,
            resource=kind,
            cost=cost,
            missing=missing,
        )
        if not missing:
            money[kind] -= cost
            duration = durations.get(item) if durations else None
            if duration and duration > 0:
                event["finish"] = at + duration
                heappush(workers, (at + duration, rank, slot))
        events.append(event)
    return sorted(events, key=lambda event: event["at"])


def snapshot(village):
    if village is None:
        return {}
    return dict(
        observed=village.timestamp,
        hall=village.town_hall,
        builderHall=village.bb_levels.get(1000034),
        homeLevels=sum(
            level * count
            for copies in village.copies.values()
            for level, count in copies
        ),
        builderLevels=sum(village.bb_levels.values()),
    )
