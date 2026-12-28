"""What to upgrade next: recommendations from the village data.

COCFARM keeps no table of the game's levels (each update changes them), so
these come only from what's certain about the account:

- builders or the Laboratory with nothing to do (by the village export's
  timers);
- copies of a building behind the others: the highest copy shows what this
  Town Hall allows, so the lower ones can go up to it;
- what the game's own Build list showed could still be upgraded, when the
  bot last read it through at this Town Hall (``farmbot/upgradable.py``),
  most useful first for an account that farms: the army's buildings and the
  heroes, then storages, then defenses, then collectors and traps;
- nothing left but the Town Hall: time to upgrade it.

Only advice: nothing here upgrades anything. "Pick these for the bot"
(Home village → Upgrades) hands the buildings named to ``upgrade.only``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from farmbot import townhall, upgradable
from farmbot.tasks.row_names import PICKABLE, RESEARCHABLE

WALLS = {1000010, 1000033}  # (walls: their own setting, and too many to list)
MAX_TIPS = 8
STALE_DAYS = 2  # village data older than this: the tips may be out of date

# The buildings (and heroes) most worth a builder for an account that farms:
# a bigger, stronger army and faster research first, then room for loot,
# then the defenses (the strongest first), then the rest.
PRIORITY: tuple[str, ...] = (
    "Laboratory", "Army Camp", "Clan Castle", "Barbarian King", "Archer Queen", "Grand Warden", "Royal Champion",
    "Minion Prince", "Dragon Duke", "Hero Hall", "Pet House", "Blacksmith", "Barracks", "Dark Barracks",
    "Spell Factory", "Dark Spell Factory", "Workshop", "Helper Hut", "Gold Storage", "Elixir Storage",
    "Dark Elixir Storage", "Eagle Artillery", "Scattershot", "Monolith", "Inferno Tower", "Spell Tower",
    "X-Bow", "Firespitter", "Multi-Archer Tower", "Ricochet Cannon", "Multi-Gear Tower", "Revenge Tower",
    "Air Defense", "Wizard Tower", "Super Wizard Tower", "Bomb Tower", "Archer Tower", "Cannon", "Mortar",
    "Air Sweeper", "Hidden Tesla", "Spiky Tower", "Firecracker Tower", "Builder's Hut", "Dark Elixir Drill",
    "Gold Mine", "Elixir Collector", "Crafting Station", "Squad Barracks", "Giga Bomb", "Seeking Air Mine",
    "Tornado Trap", "Giant Bomb", "Air Bomb", "Skeleton Trap", "Bomb", "Spring Trap")
_RANK = {name: i for i, name in enumerate(PRIORITY)}

_BUILDER_JOBS = upgradable.BUILDER_JOBS
_RESEARCH = upgradable.RESEARCH


@dataclass
class Tip:
    title: str  # e.g. "2 builders have nothing to do"
    why: str  # one line on what it's based on
    picks: tuple[str, ...] = ()  # buildings it names (as upgrade.only takes them)
    research: tuple[str, ...] = ()  # research it names (as upgrade.research_only takes them)


@dataclass
class Advice:
    tips: list[Tip] = field(default_factory=list)
    note: str = ""  # about the data: its age, a list not read yet

    @property
    def picks(self) -> list[str]:
        """Every tip's buildings, in order, once each."""
        return list(dict.fromkeys(n for t in self.tips for n in t.picks))

    @property
    def research(self) -> list[str]:
        """Every tip's research, in order, once each."""
        return list(dict.fromkeys(n for t in self.tips for n in t.research))


def rank(name: str) -> int:
    """Where ``name`` stands in PRIORITY (lower comes first; one not in it last)."""
    return _RANK.get(name, len(PRIORITY))


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def builders_busy(village: townhall.Village, now: float) -> int:
    """Builders' jobs under way (buildings, traps, heroes), by the export."""
    return sum(1 for i, ends in village.finishing.items() if i in _BUILDER_JOBS for t in ends if t > now)


def builder_free_in(village: townhall.Village | None, now: float) -> float | None:
    """Seconds until the first builder's job under way ends (a building,
    trap or hero, by the export), or None: none under way."""
    if village is None:
        return None
    ends = [t for i, times in village.finishing.items() if i in _BUILDER_JOBS for t in times if t > now]
    return min(ends) - now if ends else None


def researching(village: townhall.Village, now: float) -> bool:
    """Whether the Laboratory (or another research) is busy at ``now``."""
    return any(t > now for i, ends in village.finishing.items() if i in _RESEARCH for t in ends)


def behind(village: townhall.Village, now: float) -> list[tuple[str, int, int, int]]:
    """Copies of a pickable building below its highest copy, not counting
    those under way: (name, how many behind, their level, the highest),
    the most useful first."""
    out = []
    for i, copies in village.copies.items():
        name = _BUILDER_JOBS.get(i)
        if i in WALLS or name not in PICKABLE or len(copies) < 2:
            continue
        top = copies[0][0]
        lower = [(level, n) for level, n in copies[1:] if level > 0]
        # (one under way from below the top: on its way up; from the top, or still being built: never behind)
        count = sum(n for _, n in lower) - sum(1 for level, t in village.rising.get(i, ()) if t > now and 0 < level < top)
        if count > 0:
            out.append((name, count, min(level for level, _ in lower), top))
    out.sort(key=lambda b: (rank(b[0]), -b[1]))
    return out


def recommend(village: townhall.Village | None, survey_path: str | Path | None, now: float,
              today: date | None = None, research_wanted: tuple[str, ...] = ()) -> Advice:
    """What to upgrade next (see the module's notes); ``research_wanted``: the
    research the player picked for the bot (upgrade.research_only), first."""
    if village is None:
        return Advice(note="No village data yet: the bot reads it from the game (Settings → More Settings → "
                           "Data Export) once a day while it plays.")
    today = today or date.today()
    advice = Advice()
    if village.read_on:
        try:
            age = (today - date.fromisoformat(village.read_on)).days
        except ValueError:
            age = 0
        if age > STALE_DAYS:
            advice.note = (f"From village data read {age} days ago: some may be done already. The bot reads it "
                           "again once a day while it plays.")
    left = upgradable.left_to_start(survey_path, village, "buildings", None, now)
    left_research = upgradable.left_to_start(survey_path, village, "research", None, now)

    # Nothing left but the Town Hall.
    if left is not None and not (left - {"Town Hall", "Wall"}) and "Town Hall" in left:
        advice.tips.append(Tip(f"Upgrade the Town Hall to {village.town_hall + 1}",
                               f"Everything else at Town Hall {village.town_hall} is done (the walls aside)."))
    _idle_builders(advice, village, now, left)
    _idle_lab(advice, village, now, left_research, research_wanted)
    _behind_tip(advice, village, now)
    _rest_of_build_list(advice, left)
    return advice


def _idle_builders(advice: Advice, village: townhall.Village, now: float, left: set[str] | None) -> None:
    """Builders with nothing to do: a tip naming the Build list's next ones."""
    idle = village.builders - builders_busy(village, now) if village.builders else 0
    if idle > 0:
        waiting = sorted(left - {"Wall"}, key=rank) if left is not None else []
        names = [n for n in waiting if n in PICKABLE][:3]
        advice.tips.append(Tip(
            f"{_plural(idle, 'builder')} {'has' if idle == 1 else 'have'} nothing to do",
            "Next, by the Build list: " + ", ".join(waiting[:3]) + "." if waiting else
            f"{village.builders} builders, {builders_busy(village, now)} at work by the village data.",
            picks=tuple(names)))


def _idle_lab(advice: Advice, village: townhall.Village, now: float, left_research: set[str] | None,
              research_wanted: tuple[str, ...]) -> None:
    """The Laboratory with nothing to do: a tip naming research to start, the player's picks first."""
    if village.has(townhall.LABORATORY) and not researching(village, now):
        options = sorted(left_research or (), key=lambda n: (n not in research_wanted, n))
        names = tuple(n for n in options if n in RESEARCHABLE)[:3]
        advice.tips.append(Tip("The Laboratory has nothing to research",
                               "Next: " + ", ".join(names) + "." if names else
                               "No research under way by the village data.", research=names))


def _behind_tip(advice: Advice, village: townhall.Village, now: float) -> None:
    """Copies behind the others (one tip: the highest copy shows what this Town Hall allows)."""
    late = behind(village, now)
    if late:
        shown = late[:6]
        more = len(late) - len(shown)
        advice.tips.append(Tip(
            "Catch up to your highest level: " + ", ".join(name if n == 1 else _plural(n, name, _many(name)) for name, n, _, _ in shown)
            + (f" and {more} more" if more else ""),
            "Some copies are below your highest one, and your highest shows what your Town Hall allows: "
            + ", ".join(f"{name} {low} → {top}" for name, _, low, top in shown) + ".",
            picks=tuple(name for name, *_ in late)))


def _rest_of_build_list(advice: Advice, left: set[str] | None) -> None:
    """The rest the Build list showed, most useful first; or a note that it isn't read yet."""
    named = {n for t in advice.tips for n in t.picks}
    if left is not None:
        rest = [n for n in sorted(left, key=rank) if n in PICKABLE and n not in named and n in _RANK]
        if rest and len(advice.tips) < MAX_TIPS:
            top = rest[:4]
            advice.tips.append(Tip("Worth a builder next: " + ", ".join(top),
                                   "Still upgradable by the Build list, most useful first for farming: army "
                                   "and heroes, storages, then defenses.", picks=tuple(top)))
    elif not advice.note:
        advice.note = ("The bot hasn't read the Build list through at this Town Hall yet: with upgrades on, it "
                       "does once a day, and more tips show here then.")


def _many(name: str) -> str:
    return name[:-1] + "ies" if name.endswith("y") and not name.endswith(("ay", "ey", "oy")) else name + "s"
