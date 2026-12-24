"""Built-in attack strategies: an army to train and how the bot plays it,
one for farming and one for war in each group of Town Hall levels.

A strategy is its army, named in words, and the attack settings that suit
it. One that ``brings`` its army has it made too (:func:`army_for`): sized to
the account's camps and what it has unlocked, kept in ``attack.army`` with
the strategy's name in ``attack.army_name``, and built by the bot (the war
ones' ``recipe`` only while ``army.ENABLED``). Otherwise the army is saved
in the game as a recipe once and named under Army recipe
(``attack.recipe``), which the bot then makes the army. Only the
strategy's settings change: the rest of the Attack tab stays as you have
it. They are listed among the attack setups; a war strategy
can instead be used in war battles alone (``war.strategy``), the farming
battles keeping the Attack tab's settings.

Picked for what the bot plays well, after the Clash of Titans update
(16 Nov 2026, squads and Town Hall 19): armies that go in round the base or
from one side with spells cast after them. The one spell aimed at a building is
an air army's Lightning, on the Air Defenses before the troops go in.
Every strategy plays its troops and spells by role (``attack.unit_roles``,
see :mod:`farmbot.roles`): tanks first, Wall Breakers in groups, ranged
troops last; Rage with the troops, then a Freeze, a Heal and a Poison. The
Electro Dragon is the one air card it knows by picture: its battles push
toward the Air Defenses.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from farmbot import army
from farmbot.config import AttackConfig, _merge

FARM, WAR = "farm", "war"

BARBARIAN, ARCHER, GIANT, WALL_BREAKER, BALLOON, WIZARD, HEALER, DRAGON = (4000000, 4000001, 4000003, 4000004, 4000005,
                                                                           4000006, 4000007, 4000008)
WITCH, YETI, ELECTRO_DRAGON, ROOT_RIDER, BARCH_SQUAD = 4000015, 4000053, 4000059, 4000110, 4000195
HEAL, RAGE, POISON, EARTHQUAKE, INVISIBILITY = 26000001, 26000002, 26000009, 26000010, 26000035


@dataclass(frozen=True)
class Pick:
    """One line of a recipe: as many as fit of the first of ``units`` the
    account has, in at most ``share`` of its row's space and at most
    ``most`` of them (0: as many as fit)."""
    units: tuple[int, ...]
    share: float = 1.0
    most: int = 0
    core: bool = False  # the army is nothing without it: none unlocked, no army


@dataclass(frozen=True)
class Strategy:
    name: str
    levels: range  # the Town Hall levels it's for
    kind: str  # FARM or WAR
    army: str  # its army, in words
    how: str  # how the bot plays it
    settings: dict = field(default_factory=dict)  # [attack] settings it sets; the rest are left as they are
    parts: tuple[str, ...] = ()  # Barch: the rows of the army it brings ("troop", "spell")
    recipe: tuple[Pick, ...] = ()  # the army it brings while army.ENABLED, line by line: each fills what's left

    @property
    def brings(self) -> bool:
        """Whether the bot makes its army."""
        return bool(self.parts or self.recipe and army.ENABLED)

    @property
    def tip(self) -> str:
        """Its army and how to attack with it, for a tooltip."""
        return f"Army: {self.army}\n{self.how}" if self.brings else self.by_hand

    @property
    def by_hand(self) -> str:
        """The tip when the player makes its army."""
        if army.ENABLED:
            return (f"Army: {self.army}\nMake it in the game (Battle, Edit Army). With it saved in the game as a "
                    f"recipe, pick it under Army: the bot makes it your army.\n{self.how}")
        return (f"Army: {self.army}\nSave it in the game as a recipe (Battle, Edit Army) and name it under Army "
                f"recipe: the bot makes it your army.\n{self.how}")


# Farming: Barch round the base (the collectors and storages on its edge), in two
# waves; the loot rules end the battle.
_FARM_BARCH = {"placement": "spread", "waves": 2, "hero_walk": "off", "funnel": "off", "spells": "auto",
               "spell_placement": "spread", "quake_aim": "spots", "unit_roles": True}
BARCH_HOW = ("Round the whole base in two waves, the Barbarians a step ahead of the Archers: they take the "
             "collectors and outer storages. Rage goes round the outer part with them, a Heal once a hero is "
             "hurt, and the loot rules end the battle once the loot stops coming in.")
BARCH_SPELLS = " Rage and Heal Spells, and a Poison Spell if there's room."
# War: the whole army from one side, spells following the push in.
_WAR_SIDE = {"star_focus": "side", "hero_walk": "off", "funnel": "off", "spells": "auto", "quake_aim": "spots",
             "star_spell_delay": 6.0, "star_spell_depth": 0.4, "unit_roles": True}

# The war armies: never a super troop (it costs dark elixir) nor a squad (the village data
# doesn't say who has one). The small troops at the end take the room the big ones leave.
_SMALL = (Pick((WIZARD,)), Pick((ARCHER, BARBARIAN)))
_RAGES = (Pick((RAGE, HEAL)), Pick((POISON,), most=1))
_OPENING = (Pick((EARTHQUAKE,), most=4), Pick((INVISIBILITY,), most=2), *_RAGES)  # (4 Earthquakes open a wall)
_GIANTS = (Pick((WALL_BREAKER,), most=6), Pick((GIANT,), 0.5, core=True), Pick((WIZARD,), 0.2),
           Pick((ARCHER, BARBARIAN)), Pick((HEAL, RAGE)), Pick((POISON,), most=1))
_DRAGONS = (Pick((DRAGON,), core=True), Pick((BALLOON,)), *_SMALL, *_RAGES)
_ELECTROS = (Pick((ELECTRO_DRAGON, DRAGON), core=True), Pick((BALLOON,)), *_SMALL, *_RAGES)
_QUEEN = (Pick((HEALER,), most=4), Pick((WITCH,), 0.2), Pick((YETI,), core=True), *_SMALL, *_OPENING)
_CHAMPION = (Pick((ROOT_RIDER,), 0.4), Pick((YETI,), core=True), *_SMALL, *_OPENING)

STRATEGIES: tuple[Strategy, ...] = (
    Strategy("TH3-6 Farming: Barch", range(3, 7), FARM,
             "Barbarians and Archers, about half and half. No spells needed.",
             BARCH_HOW, _FARM_BARCH, ("troop",)),
    Strategy("TH3-6 War: Giants and Wall Breakers", range(3, 7), WAR,
             "Giants, a few Wall Breakers, Archers and Wizards; Heal or Rage spells.",
             "In from two neighbouring sides; the spells go in after them.",
             {**_WAR_SIDE, "star_focus": "corner"}, recipe=_GIANTS),
    Strategy("TH7-9 Farming: Barch", range(7, 10), FARM,
             "Barbarians and Archers, about half and half; at TH8 and up the Barch Squad too." + BARCH_SPELLS,
             BARCH_HOW, _FARM_BARCH, ("troop", "spell")),
    Strategy("TH7-9 War: Mass Dragons", range(7, 10), WAR,
             "Dragons in every camp; Rage spells, or Lightning (it goes on the Air Defenses first).",
             "The Dragons and heroes from one side; the Rages follow them in.",
             {**_WAR_SIDE, "star_spell_delay": 8.0, "star_spell_depth": 0.35}, recipe=_DRAGONS),
    Strategy("TH10-12 Farming: Barch", range(10, 13), FARM,
             "Barbarians and Archers, about half and half, and the Barch Squad." + BARCH_SPELLS,
             BARCH_HOW, _FARM_BARCH, ("troop", "spell")),
    Strategy("TH10-12 War: Electro Dragon spam", range(10, 13), WAR,
             "Electro Dragons in every camp, the rest Balloons; Rage spells.",
             "From one side toward the Air Defenses (the bot knows the Electro Dragon's card); the Rages "
             "follow the push.",
             _WAR_SIDE, recipe=_ELECTROS),
    Strategy("TH13-15 Farming: Barch", range(13, 16), FARM,
             "Barbarians and Archers, about half and half, and the Barch Squad." + BARCH_SPELLS,
             BARCH_HOW, _FARM_BARCH, ("troop", "spell")),
    Strategy("TH13-15 War: Queen walk and Yetis", range(13, 16), WAR,
             "the Archer Queen with 4-5 Healers; Yetis or Super Yetis, Witches or the Golem Witch Squad; "
             "4 Earthquakes, 2 Invisibility, Rage.",
             "The Queen and her Healers walk round first (Invisibility when she's hurt), Earthquakes open "
             "the walls on the way in, then the army follows from her side.",
             {**_WAR_SIDE, "hero_walk": "queen", "quake_aim": "path", "quakes_per_spot": 4, "walk_time": 60.0},
             recipe=_QUEEN),
    Strategy("TH16-19 Farming: Barch", range(16, 20), FARM,
             "Barbarians and Archers, about half and half, and the Barch Squad." + BARCH_SPELLS,
             BARCH_HOW, _FARM_BARCH, ("troop", "spell")),
    Strategy("TH16-19 War: Champion charge Yetis", range(16, 20), WAR,
             "the Royal Champion; Super Yetis (or Root Riders), the P.E.K.K.A Titan Squad from TH17; "
             "4 Earthquakes, Invisibility, Rage.",
             "The Royal Champion goes in first (her Rocket Spear at once), Earthquakes open the walls on the "
             "way in, then the army follows from her side.",
             {**_WAR_SIDE, "hero_walk": "champion", "walk_spear_early": True, "quake_aim": "path",
              "quakes_per_spot": 4, "walk_time": 45.0}, recipe=_CHAMPION),
)

BY_NAME = {s.name: s for s in STRATEGIES}


def named(name: str) -> Strategy | None:
    """The strategy called ``name``, or None."""
    return BY_NAME.get(name.strip())


def for_level(town_hall: int | None, kind: str) -> Strategy | None:
    """The ``kind`` strategy for a Town Hall level; ``None`` without one."""
    if town_hall is None:
        return None
    return next((s for s in STRATEGIES if s.kind == kind and town_hall in s.levels), None)


def matching(attack: AttackConfig) -> Strategy | None:
    """The strategy whose settings ``attack`` holds just as they are, or None."""
    return next((s for s in STRATEGIES if all(getattr(attack, k) == v for k, v in s.settings.items())), None)


def applied(attack: AttackConfig, strategy: Strategy) -> AttackConfig:
    """``attack`` with ``strategy``'s settings over it (a copy)."""
    attack = replace(attack, sides=list(attack.sides), deploy_lines={k: list(v) for k, v in
                                                                         attack.deploy_lines.items()})
    _merge(attack, dict(strategy.settings), "attack.")
    return attack


USUAL_SPACE = {"troop": 200, "spell": 11}  # until My Army has been read; the bot sizes the army again as it builds it


def army_for(strategy: Strategy, have: army.Have) -> list[army.Entry]:
    """The army ``strategy`` brings (``attack.army`` entries), filling the
    camps and using only what the account ``have``; [] if it brings none.
    Siege machines and heroes aren't in it: they're left as they are."""
    space = USUAL_SPACE if have.space is None else have.space
    if not strategy.parts:
        return _recipe_for(strategy.recipe, have, space) if strategy.brings else []
    counts: dict[int, int] = {}
    if "troop" in strategy.parts:
        room = space.get("troop", 0)
        # (only a squad the village data shows: one the game doesn't offer would leave its room empty)
        size = army.housing(BARCH_SQUAD)
        if BARCH_SQUAD in (have.units or ()) and room >= 2 * size:
            counts[BARCH_SQUAD] = 1
            room -= size
        counts[BARBARIAN], counts[ARCHER] = room // 2, room - room // 2
    if "spell" in strategy.parts:
        room = space.get("spell", 0)
        rage, heal, poison = (have.units is None or unit in have.units for unit in (RAGE, HEAL, POISON))
        pairs = room // 2  # (a Rage or a Heal takes two)
        heals = pairs * 2 // 5 if rage and heal else pairs if heal else 0
        counts[RAGE] = pairs - heals if rage else 0
        counts[HEAL] = heals
        counts[POISON] = room % 2 if poison else 0
    order = (BARBARIAN, ARCHER, BARCH_SQUAD, RAGE, HEAL, POISON)
    return [{"id": unit, "count": counts[unit]} for unit in order if counts.get(unit)]


def _recipe_for(recipe: tuple[Pick, ...], have: army.Have, space: dict) -> list[army.Entry]:
    """``recipe`` filled in line by line, each taking of the room the lines
    before it left; [] when its core troop isn't unlocked (or doesn't fit)."""
    left = {row: space.get(row, 0) for row in ("troop", "spell")}
    counts: dict[int, int] = {}
    for pick in recipe:
        unit = next((u for u in pick.units if have.units is None or u in have.units), None)
        size = army.housing(unit) if unit is not None else None
        if size:
            row = army.kind_of(unit)
            count = min(left[row], int(space.get(row, 0) * pick.share)) // size
            count = min(count, pick.most) if pick.most else count
            if count:
                counts[unit] = counts.get(unit, 0) + count
                left[row] -= count * size
        if pick.core and not counts.get(unit):
            return []
    return [{"id": unit, "count": count} for unit, count in counts.items()]


def bringing(attack: AttackConfig) -> Strategy | None:
    """The strategy whose army ``attack.army`` is, or None."""
    found = named(attack.army_name) if attack.army else None
    return found if found is not None and found.brings else None


def army_in_use(attack: AttackConfig) -> list[army.Entry]:
    """``attack.army`` when the bot builds it: a strategy's always, another
    (read or shared) only while ``army.ENABLED``."""
    return attack.army if army.ENABLED or bringing(attack) is not None else []


def ordered(town_hall: int | None) -> list[Strategy]:
    """Every strategy, the ones for ``town_hall`` first."""
    return sorted(STRATEGIES, key=lambda s: town_hall not in s.levels if town_hall else False)
