"""Local, read-only upgrade forecasts. Only the normal upgrade task may pay."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict
from heapq import heappop, heappush

from farmbot import thplans, tracker
from farmbot.mobile.jobs import BUILDER_BUILDINGS
from farmbot.mobile.times import TIMES
from farmbot.townhall import CLOCK_TOWER  # noqa: F401 - with what's said of its boost here
from farmbot.upgradeparts.builders import builder_limit

SLOTS = {"buildings": "builders", "army": "lab", "pets": "pets"}
BASE = "bb_"  # before the Builder Base's own slots: bb_builders, bb_lab
CLOCK_SPEED = 10  # seconds of a Builder Base upgrade done in one of the Clock Tower's boost
PRIORITIES = {"building": "builders", "research": "lab", "pets": "pets"}


def slot_of(tab: str, builder_base: bool) -> str | None:
    """Who works on what a Build list's ``tab`` offers."""
    slot = SLOTS.get(tab)
    if builder_base and slot:
        return None if slot == "pets" else BASE + slot
    return slot


def whole(job) -> int:
    """The seconds a job takes from start to end, 0 if the game's tables didn't have it yet."""
    minutes = TIMES.get(job.what, ())
    return minutes[job.level] * 60 if job.level < len(minutes) else 0


def clock_seconds(level: int) -> int:
    """How long the boost of a Clock Tower of ``level`` lasts."""
    return (12 + 2 * level) * 60


def boosted(ends: int, read: int, boosts) -> int:
    """When a Builder Base upgrade is done that the export of ``read`` has ending at ``ends``, with the
    Clock Tower's ``boosts``: (from, until) each, the first first."""
    for begins, until in boosts:
        begins = max(begins, read)
        boost, left = until - begins, ends - begins
        if boost > 0 and left > 0:
            ends = max(begins + left // CLOCK_SPEED, ends - boost * (CLOCK_SPEED - 1))
    return ends


def under_way(village, now: int, boosts=()) -> dict[str, list[dict]]:
    """The upgrades the village export has still going at ``now``, by who works on them."""
    going = defaultdict(list)
    for job in tracker.jobs(village, now):
        event = dict(place=job.where, name=job.name, at=job.ends, slot=job.slot)
        if full := whole(job):
            event["full"] = full
        if job.where == "home":
            going[job.slot].append(event)
            continue
        event["at"] = boosted(job.ends, village.timestamp, boosts)
        if event["at"] > now:
            going[BASE + job.slot].append(event)
    return going


def plan(
    village,
    cfg,
    now,
    available,
    prices,
    balance,
    started,
    durations=None,
    pending=(),
    boosts=(),
    base=None,
    base_balance=None,
):
    """Spend the observed balance in time order, without assuming future loot.

    Every worker returns to the queue only after a funded job with a known
    duration. A shortage is a suggestion, never a projected completion.
    ``base``: the Builder Base's settings, whose builders and loot are its own.
    """
    exported = under_way(village, now, boosts)
    events = []
    # A verified payment occupies a worker immediately. Until the next
    # export, estimate its finish only from that exact row's timer.
    recent = defaultdict(list)
    for (slot, name, _, _), paid, seconds in pending:
        if paid < getattr(village, "timestamp", 0):
            continue
        there = slot.startswith(BASE)
        end = paid + seconds if seconds else None
        if end and there:
            end = boosted(end, paid, boosts)
        if end and end <= now:
            continue
        recent[slot].append(end)
        if end:
            events.append(
                dict(
                    place="builder" if there else "home",
                    slot=slot.removeprefix(BASE),
                    name=name,
                    at=end,
                    full=seconds,
                    paid=True,
                )
            )

    def times(slot, total, most, limit):
        """When each of a slot's workers is free: ``now`` for those who are."""
        capacity = min(total or most, most)
        occupied = min(capacity, len(recent[slot]))
        counted = available.get(slot)
        if counted is None and slot.startswith(BASE):
            # Not looked at this run: everybody without an upgrade is free.
            counted = capacity - occupied - len(exported[slot])
        free = min(max(counted or 0, 0), capacity - occupied)
        # A boost may have made a worker free ahead of the old export.
        # Retain the later timers when the live counter takes precedence.
        room = capacity - occupied - free
        active = exported[slot][-room:] if room > 0 else []
        events.extend(active)
        found = [now] * free + [e["at"] for e in active]
        found.extend(end for end in recent[slot][-capacity:] if end)
        # With no known worker total the upgrade task uses the live
        # counter only. Never invent workers to reach the configured limit.
        if limit is not None and (total or limit < 0):
            found = sorted(found)[capacity - builder_limit(capacity, limit) :]
        return found

    builders = getattr(village, "builders", 0)
    slots = {
        "builders": times("builders", builders, 6, cfg.builders),
        "lab": times("lab", 1, 1, None),
        "pets": times("pets", 1, 1, None),
    }
    applied = thplans.applied(cfg, village.town_hall if village else None)
    money = None
    if cfg.enabled and balance is not None:
        money = {
            kind: max(0, amount - max(0, getattr(applied, "reserve_" + kind)))
            for kind, amount in asdict(balance).items()
        }
    _forecast(
        events,
        "home",
        slots,
        [PRIORITIES[k] for k in applied.order if k in PRIORITIES],
        {"builders": applied.buildings, "lab": applied.lab, "pets": applied.pets},
        {"builders": applied.only, "lab": applied.research_only},
        {p for p in prices if p not in started},
        money,
        durations or {},
        now,
    )
    there = getattr(village, "builder_base_builders", 0)
    if base is not None and there:
        slots = {
            BASE + "builders": times(BASE + "builders", there, there, base.upgrade_builders),
            BASE + "lab": times(BASE + "lab", 1, 1, None),
        }
        money = None
        if base.upgrade and base_balance is not None:
            money = {"gold": base_balance.gold, "elixir": base_balance.elixir}
        _forecast(
            events,
            "builder",
            slots,
            [BASE + PRIORITIES[k] for k in base.upgrade_order if k in PRIORITIES],
            {
                BASE + "builders": base.upgrade_buildings,
                BASE + "lab": base.upgrade_lab,
            },
            {BASE + "builders": BUILDER_BUILDINGS},
            {p for p in prices if p not in started},
            money,
            durations or {},
            now,
        )
    else:
        events.extend(event for slot in (BASE + "builders", BASE + "lab") for event in exported[slot])
    return sorted(events, key=lambda event: event["at"])


def _forecast(events, place, slots, order, enabled, picks, prices, money, durations, now):
    """What each worker of a village does next, added to ``events``: an upgrade seen in the list that the
    ``money`` covers by then, else one it's short of. Somebody free with nothing seen for them is just free."""
    offers = {}
    workers = []
    for rank, slot in enumerate(dict.fromkeys([*order, *slots])):
        only = picks.get(slot) or []
        offers[slot] = {
            p
            for p in prices
            if money is not None
            and slot in order
            and enabled[slot]
            and p[0] == slot
            and (not only or p[1] in only)
            and p[2] in money
            and p[3] > 0
        }
        for at in slots[slot]:
            heappush(workers, (at, rank, slot))

    while workers:
        at, rank, slot = heappop(workers)
        if not offers[slot]:
            if at <= now:
                events.append(dict(place=place, slot=slot.removeprefix(BASE), name="", at=at))
            continue
        only = picks.get(slot) or []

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
            place=place,
            slot=slot.removeprefix(BASE),
            name=name,
            at=at,
            resource=kind,
            cost=cost,
            missing=missing,
        )
        if not missing:
            money[kind] -= cost
            duration = durations.get(item)
            if duration and duration > 0:
                event["finish"] = at + duration
                heappush(workers, (at + duration, rank, slot))
        events.append(event)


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
