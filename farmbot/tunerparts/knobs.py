"""What "Learn from my battles" may change: a few attack settings, one at a
time, each only where it does something for this army and these settings.

Every value here is one the window allows for that setting. Left out on
purpose: what only counts in war and ranked battles (``star_spell_delay``,
``star_spell_depth``, ``star_focus``: a farming battle fought for the Star
Bonus isn't sent in from one side, so they do nothing there), and anything
that spends or changes the army (siege machines, super troops, Lightning).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from farmbot import roles
from farmbot.config import SIDES, AttackConfig

FARM, STARS = "farm", "stars"  # a battle for loot; one for the daily Star Bonus
FEW_TROOPS = 8  # fewer troops than this aren't worth splitting into waves


@dataclass(frozen=True)
class Knob:
    """One attack setting, the values worth trying, and when it matters.
    ``applies`` is asked with the settings and the army as last seen (see
    :func:`farmbot.tuner.army_of`)."""

    name: str
    tries: tuple
    applies: Callable[[AttackConfig, dict], bool]
    kinds: tuple[str, ...] = (FARM, STARS)


def _quakes(a: AttackConfig, army: dict) -> bool:
    """Earthquakes open the way in, as ``attack.quakes_ready`` decides."""
    count = army["spells"].get("earthquake_spell", 0)
    return (a.spells == "auto" and a.quake_aim == "path"
            and (army["far_quakes"] or count is None or count >= a.quakes_per_spot))


def _one_side(a: AttackConfig, army: dict) -> bool:
    """The army goes in from one side whatever the sides are set to."""
    return a.hero_walk != "off" or _quakes(a, army)


def _abilities(a: AttackConfig, army: dict) -> bool:
    return a.hero_abilities and bool(army["heroes"])


def _waves(a: AttackConfig, army: dict) -> bool:
    counts = list(army["units"].values())
    return not army["scrolls"] and (None in counts or sum(counts) >= FEW_TROOPS)


# In the order they're tried: what has paid most by hand, or costs least to get wrong, first.
KNOBS = (
    # How long to stay once the loot stops: the time saved against the loot left behind.
    Knob("no_loot_seconds", (25.0, 10.0), lambda a, army: a.end_when_no_loot, (FARM,)),
    # Two opposite sides took more loot a minute than four, by hand, with one army.
    Knob("pair_sides", (True, False), lambda a, army: (a.placement == "spread" and set(a.sides) == set(SIDES)
                                                     and not _one_side(a, army))),
    Knob("hero_ability_delay", (5.0, 20.0), lambda a, army: _abilities(a, army) and a.ability_health == 0),
    Knob("waves", (2, 1), _waves),
    Knob("end_at_loot_share", (0.8, 0.9), lambda a, army: True, (FARM,)),
    Knob("placement", ("layout", "spread"), lambda a, army: not _one_side(a, army)),
    Knob("ability_health", (0.5, 0.0), _abilities),
    Knob("push_lead", ("heroes", "quakes"), lambda a, army: (_quakes(a, army) and a.hero_walk == "off"
                                                            and bool(army["heroes"]))),
    # (with the heroes in first, they are the funnel, whatever it's set to)
    Knob("funnel", ("heroes", "off"), lambda a, army: (_quakes(a, army) and a.push_lead == "quakes"
                                                       and a.hero_walk == "off" and bool(army["heroes"]))),
    Knob("rage_ahead", (True, False), lambda a, army: _quakes(a, army) and not army["scrolls"] and any(
        roles.SPELL_ROLES.get(s) == roles.PUSH for s in army["spells"])),
)
BY_NAME = {k.name: k for k in KNOBS}

# Settings that change nothing in these battles, or only which battles are fought: changing one keeps what was learned.
UNRELATED = {"recipe", "army", "army_name", "reward_first", "reward_second", "reward_final", "super_troops",
             "star_bonus", "star_focus", "star_spell_delay", "star_spell_depth", "star_lure_wait", "star_ground_lead",
             "league_bonus", "league_bonus_damage", "dark_run", "dark_lightning", "dark_leave",
             "end_when_full"}
# ...and in battles for the Star Bonus, which are fought to their end.
FARMING_ONLY = {"end_when_no_loot", "no_loot_seconds", "end_at_loot_share", "end_at_damage", "end_at_stars",
                "battle_timeout", "zap_air_defenses"}
