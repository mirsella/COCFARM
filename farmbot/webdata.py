"""What the browser page (farmbot/web.py) shows of each account: what it
earned, and its village (builders, laboratory, heroes) as last read. Only
plain values, ready to show; no Qt, being asked for on the page's server's
thread."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from farmbot import bob, gamedata, history, townhall, tracker
from farmbot.tasks.search import Loot
from farmbot.tasks.switch_account import simple

KINDS = ("gold", "elixir", "dark")
LATEST = 15  # attacks listed
OLD = 26 * 3600  # seconds: the village data is read once a day while the bot runs


def short(value: int) -> str:
    """1234567 as "1.2M"."""
    sign, size = ("-" if value < 0 else ""), abs(value)
    for least, unit, places in ((1_000_000_000, "B", 2), (1_000_000, "M", 1), (1_000, "k", 0)):
        if size >= least:
            return f"{sign}{size / least:.{places}f}{unit}"
    return f"{sign}{size}"


def earned(rows: list[history.Row], today: date) -> dict:
    """The page's loot of today, of each of the last 7 days, how the battles went and the latest of
    them, from ``rows`` (oldest first)."""
    week = today - timedelta(days=6)
    recent = [r for r in rows if r.time.date() >= week]
    totals, days = history.daily_totals(recent), []
    for day in (week + timedelta(days=i) for i in range(7)):
        attacks, loot = totals.get(day, (0, Loot(0, 0, 0)))
        days.append({"day": f"{day:%a}", "attacks": attacks, **{k: max(getattr(loot, k), 0) for k in KINDS}})
    s, hour = history.summary(recent), history.per_hour(recent)
    return {
        "days": days, "loot": {**days[-1], "best": {k: max(d[k] for d in days) for k in KINDS}},
        "tiles": [("Attacks", f"{len(recent):,}", "in the last 7 days"),
                  ("Gold and elixir an hour", short(hour.gold + hour.elixir) if hour else "",
                   f"and {short(hour.dark)} dark" if hour else "after a few attacks in a row"),
                  ("Won", "" if s.win_rate is None else f"{s.win_rate:.0%}",
                   f"{s.stars:.1f} stars on average" if s.stars is not None else "")],
        "recent": [{"time": f"{r.time:%b %d %H:%M}", "account": r.account,
                    **{k: f"{getattr(r.gained, k):+,}" if r.gained else "" for k in KINDS},
                    "stars": "" if r.stars is None else f"{r.stars}★"} for r in reversed(rows[-LATEST:])]}


def compared(rows: list[history.Row], today: date) -> list[dict]:
    """The accounts side by side over the last 7 days."""
    out = []
    for st in history.by_account([r for r in rows if r.time.date() >= today - timedelta(days=6)]):
        a, hour = st.summary, st.per_hour
        out.append({"account": st.account, "attacks": a.attacks,
                    "won": "" if a.win_rate is None else f"{a.win_rate:.0%}",
                    "stars": "" if a.stars is None else f"{a.stars:.1f}",
                    "damage": "" if a.damage is None else f"{a.damage:.0f}%",
                    "searches": "" if a.searches is None else f"{a.searches:.1f}",
                    "per_hour": short(hour.gold + hour.elixir) if hour else "",
                    "dark_per_hour": short(hour.dark) if hour else ""})
    return out


@lru_cache(64)
def _read(path: str, stamp: int) -> tuple[townhall.Village, dict] | None:
    village, kept = townhall.load(path), townhall.load_export(path)
    return (village, townhall.overview(kept[0])) if village and kept else None


def village(path: Path, now: float) -> dict | None:
    """The account's village, from the export kept at ``path`` (read again only when it changes)."""
    try:
        found = _read(str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    if found is None:
        return None
    v, holds = found
    under = tracker.jobs(v, now)
    groups = []
    for where, slots, title, total in (("home", ("builders",), "Home village builders", v.builders),
                                       ("home", ("lab",), "Laboratory", 0), ("home", ("pets",), "Pet House", 0),
                                       ("builder", ("builders",), "Builder Base builders", v.builder_base_builders),
                                       ("builder", ("lab",), "Star Laboratory", 0)):
        mine = [j for j in under if j.where == where and j.slot in slots]  # (soonest first)
        if mine or total or title == "Laboratory" and v.has(townhall.LABORATORY):
            groups.append({"title": title, "busy": min(len(mine), total) if total else len(mine), "of": total,
                           "jobs": [{"name": j.short, "to": j.level + 1 if j.level else None, "left": tracker.left(j, now), "ends": j.ends,
                                     "done": f"{datetime.fromtimestamp(j.ends):%a %d %b, %H:%M}"} for j in mine]})
    progress = bob.progress(v)
    when = datetime.fromtimestamp(v.timestamp) if v.timestamp else None
    return {"town_hall": v.town_hall, "groups": groups,
            "read": f"{when:%a %d %b, %H:%M}" if when else "", "old": when is None or now - v.timestamp > OLD,
            "heroes": [(name, level) for id_, name in gamedata.HEROES.items()
                       if (level := v.levels.get(id_) or v.bb_levels.get(id_))],
            "bob": None if progress is None else {"done": progress.done, "tasks": [
                ("Gear Ups", progress.gear_ups, bob.GEAR_UPS), ("Best troop level", progress.troop, bob.TROOP_LEVEL),
                ("Best defense level", progress.defense, bob.DEFENSE_LEVEL),
                ("Hero levels", progress.heroes, bob.HERO_TOTAL)]},
            "holds": [(title, holds[title]) for title in ("Buildings", "Troops") if holds.get(title)]}


def in_list(name: str, others: list[str]) -> bool:
    """Account ``name`` is one of ``others``, read off the game's list ("Max." is Max)."""
    return name in others or bool(simple(name)) and simple(name) in map(simple, others)


def people(names: list[str], rows: list[history.Row], farms: list[tuple[int, str, list[str]]],
           village_path: Callable[[str], Path], now: datetime) -> list[dict]:
    """Every account, by name: what it earned, its village, and the farms that play it (``farms``: each
    one's number, its account now, and those it switches between)."""
    by: dict[str, list[history.Row]] = {}
    for row in rows:
        by.setdefault(row.account, []).append(row)
    known = {*names, *(now_on for _, now_on, _ in farms), *by} - {""}
    same = {simple(name) for name in known}  # (the game's list is read off the screen: "Max." is Max)
    listed = {simple(name): name for *_, others in farms for name in others if simple(name) not in same | {""}}
    names = sorted({*known, *listed.values()}, key=str.lower)  # (never played yet: they can be started too)
    return [{"name": name, **earned(by.get(name, []), now.date()), "village": village(village_path(name), now.timestamp()),
             "playing": [n for n, now_on, _ in farms if now_on == name],
             "also": [(n, now_on) for n, now_on, others in farms if now_on != name and in_list(name, others)]}
            for name in names]
