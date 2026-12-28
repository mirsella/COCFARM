"""Optional: a commander that plans home village attacks and directs them.

It gives orders; the battle code (``farmbot/tasks/attack.py``) does every
tap. Each order is one of a numbered list made here from what is possible at
that moment, never a coordinate. Two pickers choose from the same lists:

- "scorer" (the default): Clash only, no model: what suits the army
  (``attack_knowledge.json``), what was measured on the base, and how
  similar battles went (star_battles.csv). It answers at once, needs no
  Ollama and runs on a phone.
- "ollama": the model set under ``ai`` (:mod:`farmbot.ai`). Words and
  numbers only are sent: no pictures and no names.

``ai.commander``: "off", "suggest" (the plan is only written to the log),
"plan" (the battle follows the plan's own schedule) or "full" (an order is
asked for at every checkpoint too). A farming battle is planned at most, and
one plan serves several.

A battle never waits on a picker: it is asked off the bot's thread with a
hard time limit, a late answer is dropped, and the plan's own next step goes
on time instead. After ``MOST_FAILURES`` the normal battle code finishes.
The settings are never changed: a plan is a copy of them for one battle.

Every battle is written to commander.jsonl beside the attack history (state,
orders, result; with the commander off, how it was fought and how it went),
so a model made for this can be trained on it later.
"""

from __future__ import annotations

import csv
import json
import logging
import math
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import cv2
import numpy as np

from farmbot import ai, plan as sides_plan, roles, starlog, strategies
from farmbot.roles import identify as tell  # (each card's unit, by its picture)

if TYPE_CHECKING:
    from farmbot.armybar import Card
    from farmbot.config import Config
    from farmbot.game import Game
    from farmbot.geometry import Point

log = logging.getLogger(__name__)

CARDS = "cards/commander"  # card pictures only the commander goes by (the battle code plays on as without them)
KNOWLEDGE = Path(__file__).with_name("attack_knowledge.json")
NAME = "commander.jsonl"
LOG_MOST = 20_000_000  # bytes of commander.jsonl before it's set aside as commander.old.jsonl

WAR, RANKED, FARMING = "war", "ranked", "farming"
UNKNOWN = "unknown"

PREPARE = 30.0  # s from the base showing to the battle's own clock starting
PLAN_TIMEOUT = 12.0  # s a plan may take at most...
PLAN_SPARE = 8.0  # ...leaving this much of PREPARE for the taps
PLAN_LEAST = 3.0  # less than this left: not asked at all
ORDER_TIMEOUT = 3.0  # s an order may take
MOST_FAILURES = 3  # answers wrong, late or missing before the normal code finishes the battle
CHECK = 2.0  # s between checkpoints
BATTLE = 180.0  # s a battle lasts (its clock isn't read: counted from the first units down)
TROOPS_BY = 80.0  # s into the battle by which every troop and hero is sent, whatever is ordered
COMMAND_END = 150.0  # s into the battle after which nothing more is held back
SLACK = 12.0  # s past its time a step of the plan may be put off by orders to wait
RECOUNT = 1.2  # s after a cast before the card's count is read again (it changes a moment later)
MOST_MISSED = 3  # times a card's count is put right: more, and it's the reading that's wrong
STALLED = 12.0  # s without more damage: the push has stopped
FARM_REUSE = 10  # farming battles fought with one plan
PAST_MOST = 5  # similar battles told to a model

KEEP_SHARE = {"halves": 0.5, "reserve": 0.25}  # of each card, held for the second wave
WAVE_GAP = {"tanks_first": 5.0, "roles": 5.0, "halves": 14.0, "reserve": 35.0}  # s between one wave and the next
WAVE_TEXT = {
    "all": "the whole army together",
    "tanks_first": "tanks first, the rest 5 s behind them",
    "roles": "tanks, then close fighters and Wall Breakers, then ranged troops, 5 s apart",
    "halves": "half of every card, the other half 14 s later",
    "reserve": "three quarters now, a quarter kept 35 s for what is left standing",
}
RAGE_AHEAD = "ahead"  # Rage as attack.rage_ahead casts it, the other spells at their usual time
SPELL_SHIFT = {"early": -3.0, "with_push": 0.0, "late": 7.0, RAGE_AHEAD: 0.0}  # s on every spell's usual time
SPELL_TEXT = {
    "early": "a little early, as the troops reach the first buildings",
    "with_push": "with the push, as it breaks in",
    "late": "later, once the troops are past the outer ring",
    RAGE_AHEAD: "Rage ahead of the troops: one on the way in just before them, each next one deeper",
}
SIDE_TEXT = {"nw": "north-west", "ne": "north-east", "sw": "south-west", "se": "south-east"}

ENTRY, AHEAD, CORE, CASTLE, AIR_DEFENSE, TARGET = "entry", "ahead", "core", "castle", "air defense", "target"
PICKED = "picked"
ZONE_TEXT = {ENTRY: "at the entry", AHEAD: "ahead of the push (estimated)", CORE: "on the core",
             CASTLE: "on the Clan Castle", AIR_DEFENSE: "on the nearest Air Defense",
             TARGET: "on the most dangerous defense by the push",
             PICKED: "at the corner of the defense the player picked"}
# Each kind of spell: where it may go, best first; s after the troops are down; s between two of a card.
SPELLS: dict[str | None, tuple[tuple[str, ...], float, float]] = {
    roles.PUSH: ((AHEAD, ENTRY, CORE), 5.0, 9.0),
    roles.JUMP: ((ENTRY, AHEAD), 1.0, 8.0),
    roles.CLONE: ((ENTRY, AHEAD), 5.0, 3.0),
    roles.SKELETON: ((AHEAD, CORE), 5.0, 3.0),
    roles.HEAL: ((AHEAD, ENTRY), 14.0, 7.0),
    roles.HEROIC: ((AHEAD, ENTRY), 18.0, 7.0),
    roles.FREEZE: ((TARGET, CORE, AHEAD, CASTLE), 20.0, 6.0),  # (never at the entry: the army stands there)
    roles.ICE: ((TARGET, CORE, AHEAD, CASTLE), 26.0, 8.0),
    roles.POISON: ((CASTLE, CORE, AHEAD), 15.0, 4.0),
    # (An Air Defense last: 150 battles live, 24 Dec: 7 points less damage there than on the core.)
    roles.ZAP: ((CASTLE, CORE, AIR_DEFENSE), 1.0, 3.0),
    None: ((AHEAD, CORE), 12.0, 6.0),
}


# -- the strong defenses ------------------------------------------------------
# The defenses worth going for: their pictures (``templates/buildings/<folder>``) and how alike a match must be.
# Each picture (m1, m2...) is the average of many of the building that look alike (as the Air Defense's, buildings.py),
# cut from some 650 bases. On 100 bases kept aside, marked by eye: Inferno Towers 273 of 280 (12 single cuts found
# 245), Scattershots 136 of 156 (45 pictures: 102; it turns, so it takes the most), Monoliths 45 of 46 (41), Eagles
# 70 of 73 (70), nothing else. scattershot: what nothing else resembles; scattershot_average: what other buildings
# come nearer to; scattershot_th16: the red and dark blue ones, and the newest (m8-m13: striped barrels, light blue).
# monolith_low: the lowest level (silver trim, no gold): on 185 bases kept aside 15 of 16, not 13 (and the later levels
# 90 of 90). A Wizard Tower reaches 0.63 against it, other towers 0.5. inferno_tower's m12: the lowest level (small, a
# pool of fire at its foot), 4 of 5 there, not 1; inferno_tower_dark: a low one with no fire in it (a Wizard Tower: 0.61).
# On 50 newer bases (25 Dec): Monoliths 36 of 37, Eagles 40 of 40, Inferno Towers 144 of 148 (and once some other
# thing), Scattershots 81 of 99 (70 before m8-m13; all the gain on bases whose misses began the search for more).
# The newest kinds stand on ten of those: Firespitters 19 of 20, Revenge Towers 5 of 6 (averages since 25 Dec; single
# cuts found 9 and 0; on a third of the bases kept out of a first cut, 129 of 135 and 20 of 21), Super Wizard Towers
# 13 of 14, nothing else.
# A Multi-Gear Tower is still three single cuts (21 Dec), and none of the four there was found: its two ways to fight
# look different, it turns, and the kept bases show only five to average. (Numbers missing from a folder: pictures that
# found one thing more than the others at most on 420 bases, dropped to keep the look as quick.)
TARGETS = {
    "monolith": (("monolith", 0.61), ("monolith_low", 0.65)),
    "eagle_artillery": (("eagle_artillery", 0.53),),
    "inferno_tower": (("inferno_tower", 0.55), ("inferno_tower_dark", 0.65)),
    "scattershot": (("scattershot", 0.56), ("scattershot_average", 0.62), ("scattershot_th16", 0.6)),
    "revenge_tower": (("revenge_tower", 0.66),),
    "super_wizard_tower": (("super_wizard_tower", 0.65),),
    "multi_gear_tower": (("multi_gear_tower", 0.55),),
    "firespitter": (("firespitter", 0.68),),
}
TARGET_TEXT = {"monolith": "Monolith", "eagle_artillery": "Eagle Artillery", "inferno_tower": "Inferno Tower",
               "scattershot": "Scattershot", "revenge_tower": "Revenge Tower",
               "super_wizard_tower": "Super Wizard Tower", "multi_gear_tower": "Multi-Gear Tower",
               "firespitter": "Firespitter", "air_defense": "Air Defense", "air_sweeper": "Air Sweeper",
               "wizard_tower": "Wizard Tower"}
LOOK_FOR = 4.0  # s at most spent looking for them (the preparation is 30 s in all), the most dangerous first
SAME_SPOT = 20  # px: two pictures of one kind of defense this near each other matched the same one
# How much each hurts: the Monolith takes a share of a troop's health and an Inferno Tower burns one thing ever
# harder, so big troops fear them; a Scattershot, the Eagle, a Firespitter and the Super Wizard Tower's chained
# lightning hit a whole crowd, so many small ones do. The Revenge Tower grows as the base falls: early for anyone.
DANGER = {"big": {"monolith": 3.0, "inferno_tower": 2.5, "revenge_tower": 2.4, "eagle_artillery": 2.0,
                  "multi_gear_tower": 1.8, "scattershot": 1.5, "firespitter": 1.4, "super_wizard_tower": 1.2},
          "small": {"scattershot": 3.0, "super_wizard_tower": 2.9, "eagle_artillery": 2.5, "revenge_tower": 2.4,
                    "firespitter": 2.3, "inferno_tower": 2.0, "multi_gear_tower": 1.2, "monolith": 1.0}}
BIG_TROOP = 15  # housing space from which a troop is a big one (Yeti, Dragon, Golem, P.E.K.K.A)
AIR_DEFENSE_DANGER = 3.5  # to an air army: nothing else is made to shoot it down
NEAR_PUSH = 0.16  # of the screen's width: a defense this near where the push is taken to be can be frozen for it
FROZEN_FOR = 7.0  # s before the same defense is frozen again
STILL_THERE = 0.4  # likeness of a defense's spot to how it looked before the battle: below, it's taken for destroyed
PATCH = 14  # px either way of a defense's middle that is compared


@dataclass
class Target:
    """A strong defense seen on the base."""
    name: str
    at: Point
    danger: float
    patch: Any = None  # how it looked before the battle


def troop_size(army: Army) -> str:
    """"big" or "small": what most of the army's housing space is spent on."""
    from farmbot import units

    space = {units.slug(u.name): u.housing for u in units.TROOPS}
    taken = {n: space.get(n, 0) * (c or 1) for n, c in army.units.items()}
    big = sum(v for n, v in taken.items() if space.get(n, 0) >= BIG_TROOP and n != "healer")
    return "big" if big * 2 >= sum(taken.values()) and big else "small"


def flies(army: Army) -> bool:
    """Most of the housing space of the troops told by name flies (at least half the cards told)."""
    air, ground = sides_plan.spaces(army.units)
    return army.unknown <= len(army.units) and air > ground


def told_by_name(game, screen, read, army: Army) -> None:
    """``army`` found to fly, or to walk, though its cards didn't say so:
    noted, and for one that flies the base's Air Defenses looked for."""
    from farmbot import buildings
    from farmbot.game import T

    # (not told for sure: one that looks to fly is still taken to, a miss there being the dearer one)
    kind = sides_plan.kind_by_space(army.units, army.unknown) or ("air" if flies(army) else None)
    if read is None or kind is None or kind == read.kind:
        return
    read.kind = army.kind = kind
    read.air_defenses = buildings.find(game.vision, screen, T.AIR_DEFENSE,
                                       buildings.AIR_DEFENSE_LIKENESS) if kind == "air" else []


def dangers(army: Army) -> dict[str, float]:
    """How much each strong defense matters to ``army``."""
    return {**DANGER[troop_size(army)], **({"air_defense": AIR_DEFENSE_DANGER} if army.kind == "air" else {})}


def outline(edges: dict, center: Point | None) -> np.ndarray | None:
    """The base's outline on the screen, from its ``edges``. None: they aren't known."""
    around = [p for points in edges.values() for p in points]
    if len(around) < 3:
        return None
    if center is not None:
        # (a side can be cut short: live, 21 Dec, an Eagle was left outside. The field is as wide the other way.)
        around += [(2 * center[0] - x, 2 * center[1] - y) for x, y in around]
    return cv2.convexHull(np.array(around, np.float32))


def within(hull: np.ndarray, at: Point) -> bool:
    """``at`` is on the base (off it: a rock, a tree)."""
    return cv2.pointPolygonTest(hull, (float(at[0]), float(at[1])), False) >= 0


def find_targets(vision, screen, edges: dict, center: Point | None, army: Army, air_defenses: list) -> list[Target]:
    """The strong defenses on the base, the most dangerous to ``army`` first.
    One that isn't found may still be there: only what's seen is said."""
    from farmbot.vision import _half, match_template, picture_pool

    hull = outline(edges, center)
    if screen is None or hull is None:
        return []
    x, y, w, h = cv2.boundingRect(hull)
    left, top = max(x, 0), max(y, 0)
    field_ = screen[top:max(y + h, 0), left:max(x + w, 0)]
    worth, library = dangers(army), vision.library
    found: list[tuple[str, Point]] = []
    until = time.monotonic() + LOOK_FOR
    looks = [(name, tname, picture, likeness) for name in sorted(TARGETS, key=lambda n: -worth[n])
             for folder, likeness in TARGETS[name] if library.has(f"buildings/{folder}")
             for tname, picture in library.get(f"buildings/{folder}")]

    def look(one) -> list | None:
        _, tname, picture, likeness = one
        if time.monotonic() > until:
            return None
        if field_.shape[0] < picture.shape[0] or field_.shape[1] < picture.shape[1]:
            return []
        return match_template(field_, picture, likeness, None, tname)  # (every kept screen is one size: the pictures')

    if field_.size:
        _half(field_)  # (once, for all of them)
    # Side by side, begun in this order: out of time, it's the least dangerous that weren't looked for.
    seen: dict[str, list] = {}
    late = None
    for (name, *_), matches in zip(looks, picture_pool().map(look, looks)):
        if matches is None:
            late = late or name
        else:
            seen.setdefault(name, []).extend(matches)
    if late:
        log.info("Commander: no time to look for every strong defense (%s and on)", TARGET_TEXT[late])
    for name, matches in seen.items():
        for match in sorted(matches, key=lambda m: -m.score):
            p = (match.x + left, match.y + top)
            if within(hull, p) and not any(n == name and math.dist(p, q) < SAME_SPOT for n, q in found):
                found.append((name, p))
    found += [("air_defense", p) for p in air_defenses if "air_defense" in worth]
    return sorted((Target(n, p, worth[n], _patch(screen, p)) for n, p in found), key=lambda t: -t.danger)


def _patch(screen, at: Point):
    x, y = at
    if not (PATCH <= x < screen.shape[1] - PATCH and PATCH <= y < screen.shape[0] - PATCH):
        return None
    return screen[y - PATCH:y + PATCH, x - PATCH:x + PATCH].copy()


def standing(screen, target: Target) -> bool:
    """``target`` still looks as it did before the battle (smoke or a spell over it counts as gone)."""
    now = _patch(screen, target.at) if screen is not None else None
    if now is None or target.patch is None:
        return False
    return float(cv2.matchTemplate(now, target.patch, cv2.TM_CCOEFF_NORMED).max()) >= STILL_THERE


def targets_by_side(targets: list[Target], edges: dict, usable: list[str], center: Point | None) -> dict[str, float]:
    """For each side, how near it the strong defenses stand, weighed by their
    danger: 0 (all far off) to 1. Air Defenses count on their own (``base_facts``)."""
    heavy = [t for t in targets if t.name != "air_defense"]
    if not heavy or not usable or center is None:
        return {}
    middles = {s: sides_plan.middle(edges[s]) for s in usable}
    reach = 2 * max(math.dist(m, center) for m in middles.values()) or 1.0
    total = sum(t.danger for t in heavy)
    return {s: round(sum(t.danger * max(0.0, 1 - math.dist(m, t.at) / reach) for t in heavy) / total, 2)
            for s, m in middles.items()}


def target_facts(targets: list[Target], edges: dict, usable: list[str], center: Point | None) -> list[dict]:
    """Each strong defense in words: which side it's nearest, and how deep."""
    out = []
    for t in targets:
        side = sides_plan.nearest_side(edges, usable, t.at) if usable else UNKNOWN
        depth = UNKNOWN
        if usable and center is not None:
            way = math.dist(sides_plan.nearest_point(edges, side, t.at), center) or 1.0
            share = math.dist(t.at, center) / way
            depth = "core" if share < 0.35 else "middle" if share < 0.7 else "outer ring"
        out.append({"name": t.name, "side": side, "depth": depth})
    return out


# -- what suits an army ------------------------------------------------------
def knowledge(path: Path | None = None) -> list[dict]:
    """The armies of ``attack_knowledge.json`` ([] if it isn't there)."""
    try:
        found = json.loads((path or KNOWLEDGE).read_text(encoding="utf-8")).get("armies", [])
        return [a for a in found if isinstance(a, dict)]
    except (OSError, ValueError, AttributeError) as exc:
        log.info("Commander: no attack knowledge (%s)", exc)
        return []


@dataclass
class Army:
    """What is known of the army on the bar: a unit's count is None when unread."""
    units: dict[str, int | None] = field(default_factory=dict)
    spells: dict[str, int | None] = field(default_factory=dict)
    heroes: list[str] = field(default_factory=list)
    unknown: int = 0  # troop cards no picture tells
    kind: str | None = None  # "air", "ground" or None

    def has(self, name: str) -> bool:
        return name in self.units or name in self.heroes or name in self.spells


def playable(entry: dict, army: Army) -> bool:
    """Every unit the army of ``entry`` can't do without is seen in ``army``
    (one of each group). A card not told apart counts for nothing."""
    needs = entry.get("needs") or []
    return bool(needs) and all(any(army.has(u) for u in group) for group in needs)


def suits(army: Army, town_hall: int | None, mode: str, known: list[dict]) -> list[dict]:
    """The entries of ``known`` for this army, Town Hall and kind of battle."""
    want = FARMING if mode == FARMING else WAR
    return [e for e in known if e.get("mode") == want and playable(e, army)
            and (town_hall is None or e["town_halls"][0] <= town_hall <= e["town_halls"][1])]


HERO_SLUGS = {"king": "barbarian_king", "queen": "archer_queen", "warden": "grand_warden",
              "champion": "royal_champion", "prince": "minion_prince", "duke": "dragon_duke"}


def _troop_pictures(library) -> dict[str, list]:
    """Every troop there's a card picture of, by its name: the units' own
    folder, and the air and ground ones (named after their troop too)."""
    from farmbot.game import T

    found = {n: p for n, p in roles.pictures(library).items() if not n.endswith("_spell")}
    for folder in (T.AIR_CARDS, T.GROUND_CARDS, CARDS):
        for name, picture in (library.get(folder) if library.has(folder) else []):
            slug = Path(str(name)).stem.rstrip("0123456789").rstrip("_")
            found.setdefault(slug, []).append(picture)
    return found


def tell_troops(library, screen, cards: list[Card]) -> dict[Card, str]:
    """The unit on each troop and spell card a picture clearly matches."""
    spells = {n: p for n, p in roles.pictures(library).items() if n.endswith("_spell")}
    return tell(screen, cards, {**_troop_pictures(library), **spells})


def tell_heroes(game: Game, screen, cards: list[Card]) -> dict[Card, str]:
    """Which hero (``config.HEROES``) each card is, where a picture tells."""
    from farmbot import armybar
    from farmbot.tasks import attack, walk

    library = game.vision.library
    singles = [c for c in cards if c.kind == "single"]
    found = {c: h for h, c in attack.name_heroes(screen, singles, attack.hero_pictures(game)).items()}
    for hero, picture in walk.PICTURES.items():  # (another look of the two who can walk)
        if library.has(picture) and hero not in found.values():
            card = next((c for c in singles if c not in found
                         and any(armybar.card_is(screen, c, p) for _, p in library.get(picture))), None)
            if card is not None:
                found[card] = hero
    return found


def read_army(game: Game, screen, cards: list[Card], counts: dict[Card, int | None], cfg: Config,
              kind: str | None = None) -> Army:
    """The army on ``screen``, by its cards' pictures (nothing is tapped)."""
    from farmbot import army as army_settings, units

    troops = [c for c in cards if c.kind == "troop"]
    told = tell_troops(game.vision.library, screen, cards)
    army = Army(kind=kind)
    for card in cards:
        name = told.get(card)
        if card.kind == "troop":
            if name:
                army.units[name] = counts.get(card)
            else:
                army.unknown += 1
        elif card.kind == "spell":
            army.spells[name or "unknown_spell"] = counts.get(card)
    if army.unknown and army_settings.ENABLED and cfg.attack.army:
        # (the army set in COCFARM, made in the game by the bot: it says what the cards don't)
        for entry in cfg.attack.army:
            if army_settings.kind_of(entry["id"]) == "troop":
                army.units.setdefault(units.slug(army_settings.name_of(entry["id"])), entry["count"])
        army.unknown = max(0, len(troops) - len(army.units))
    heroes = set(tell_heroes(game, screen, cards).values())
    army.heroes = [slug for hero, slug in HERO_SLUGS.items() if hero in heroes]
    return army


# -- the plan ----------------------------------------------------------------
@dataclass
class Choice:
    """One line of a numbered list."""
    key: str
    text: str
    info: dict = field(default_factory=dict)


@dataclass
class Plan:
    strategy: str = ""
    side: str = ""  # "" when the army isn't sent in from one side
    waves: str = "all"
    hero_walk: str = "off"
    funnel: str = "off"
    spells: str = "with_push"
    why: str = ""
    by: str = "scorer"

    def line(self) -> str:
        """The plan in a line, for the log."""
        side = f" from the {SIDE_TEXT.get(self.side, self.side)} side" if self.side else ""
        return (f"{self.strategy}{side}; waves: {WAVE_TEXT.get(self.waves, self.waves)}; hero walk {self.hero_walk}; "
                f"funnel {self.funnel}; spells {self.spells.replace('_', ' ')}. {self.why}".strip())


PLAN_PARTS = ("strategy", "side", "waves", "hero_walk", "funnel", "spells")


def base_facts(edges: dict, origins: dict, center: Point | None, outline: list, width: int,
               air_defenses: list, castle: Point | None, targets: list[Target] | tuple = ()) -> dict:
    """What was measured on the base, in words and numbers."""
    usable = [s for s in sides_plan.RING if edges.get(s) and origins.get(s) in sides_plan.TRUSTED]
    facing = dict.fromkeys(usable, 0)
    for place in air_defenses if usable else []:
        facing[sides_plan.nearest_side(edges, usable, place)] += 1
    near = targets_by_side(list(targets), edges, usable, center)
    return {
        "sides": {s: {"points": len(edges[s]), "air_defenses": facing[s] if air_defenses else None,
                      "targets": near.get(s)} for s in usable},
        "targets": target_facts(list(targets), edges, usable, center),
        "footprint": starlog.footprint(outline, width) or UNKNOWN,
        "air_defenses": len(air_defenses) or None,
        "ad_layout": starlog.ad_layout(air_defenses, center, outline) or UNKNOWN,
        "castle_side": sides_plan.nearest_side(edges, usable, castle) if castle and usable else UNKNOWN,
    }


def plan_menus(state: dict, attack, known: list[dict]) -> dict[str, list[Choice]]:
    """The numbered lists a plan is picked from: only what this army, this
    base and the bot can do. ``state``: see :func:`plan_state`."""
    army = Army(**state["army"])
    mode = state["mode"]
    fits = suits(army, state["town_hall"], mode, known)
    now = strategies.matching(attack)
    menus = {"strategy": [Choice("as set", f"as set in COCFARM{f' ({now.name})' if now else ''}")]}
    for entry in fits:
        named = [s for s in strategies.STRATEGIES if s.name == entry.get("strategy")]
        if mode == FARMING:
            named = [s for s in (strategies.for_level(state["town_hall"], strategies.FARM),) if s]
        for s in named:
            if s is not now:
                menus["strategy"].append(Choice(s.name, f"{s.name}: {s.how}", {"entry": entry["name"]}))
    if mode == FARMING:
        menus["side"] = [Choice("", "round the base, as farming is set")]
        menus["waves"] = [Choice(str(n), f"{n} wave{'s' if n > 1 else ''}") for n in (1, 2, 3)]
    else:
        told = lambda n: "Air Defenses near it unknown" if n is None else f"{n} Air Defense(s) near it"  # noqa: E731
        strong = lambda s: ", ".join(TARGET_TEXT[t["name"]] for t in state["base"].get("targets") or []  # noqa: E731
                                     if t["side"] == s and t["name"] != "air_defense")
        menus["side"] = [Choice(s, f"{SIDE_TEXT[s]}: {v['points']} deploy points, {told(v['air_defenses'])}"
                                   + (f", nearest to: {strong(s)}" if strong(s) else ""))
                         for s, v in state["base"]["sides"].items()] or [Choice("", "no side was found on the base")]
        ranks = {roles.troop_rank(u) if u in roles.TROOP_ROLES else roles.MELEE for u in army.units}
        kinds = len(army.units) + army.unknown
        layouts = ["all"]
        if roles.TANK in ranks and kinds > 1:
            layouts.append("tanks_first")
        if roles.TANK in ranks and roles.RANGED in ranks and kinds > 2:
            layouts.append("roles")
        if any((n or 0) >= 4 for n in army.units.values()):  # (a count that isn't read can't be split)
            layouts += ["halves", "reserve"]
        menus["waves"] = [Choice(k, WAVE_TEXT[k]) for k in layouts]
    walks = [Choice("off", "none")]
    if "archer_queen" in army.heroes and "healer" in army.units:
        walks.append(Choice("queen", "the Archer Queen goes first, her Healers behind her"))
    if "royal_champion" in army.heroes:
        walks.append(Choice("champion", "the Royal Champion goes first"))
    menus["hero_walk"] = walks
    quakes = army.spells.get("earthquake_spell", 0)
    opens = "earthquake_spell" in army.spells and (quakes is None or quakes >= attack.quakes_per_spot)
    menus["funnel"] = [Choice("off", "none")]
    if opens and mode != FARMING:  # (the bot opens a funnel only where Earthquakes open the walls)
        menus["funnel"].append(Choice("troops", "two troops at each end of the way in"))
        if army.heroes:
            menus["funnel"].append(Choice("heroes", "the heroes, either side of the way in"))
    rages = any(roles.SPELL_ROLES.get(s) == roles.PUSH for s in army.spells)
    menus["spells"] = [Choice(k, t) for k, t in SPELL_TEXT.items() if k != RAGE_AHEAD or rages] \
        if army.spells and mode != FARMING else [Choice("with_push", "as set" if army.spells else "no spells")]
    return menus


def plan_state(mode: str, town_hall: int | None, army: Army, base: dict, past: list[dict]) -> dict:
    """Everything a plan is made from (plain values: it is logged as it is)."""
    return {"mode": mode, "town_hall": town_hall, "army": dict(vars(army)), "base": base, "past": past}


def _counted(units: dict) -> str:
    return ", ".join(f"{n.replace('_', ' ')} x{c if c is not None else ' unknown'}" for n, c in units.items())


def _known(value: Any) -> str:
    return UNKNOWN if value is None or value == "" else str(value)


def plan_text(state: dict, menus: dict[str, list[Choice]], known: list[dict]) -> str:
    """The question for a model: the state, what suits the army, the lists."""
    army, base = state["army"], state["base"]
    lines = [f"Battle: {state['mode']}. Town Hall: {_known(state['town_hall'])}.",
             f"Troops: {_counted(army['units']) or 'none told apart'}"
             + (f"; {army['unknown']} card(s) unknown" if army["unknown"] else "") + ".",
             f"Army kind: {_known(army['kind'])}. Spells: {_counted(army['spells']) or 'none'}. "
             f"Heroes: {', '.join(h.replace('_', ' ') for h in army['heroes']) or UNKNOWN}.",
             f"Base: outline {base['footprint']}; Air Defenses found: {_known(base['air_defenses'])}, "
             f"placed: {base['ad_layout']}; Clan Castle nearest side: {SIDE_TEXT.get(base['castle_side'], UNKNOWN)}."]
    if base.get("targets"):
        lines.append("Strong defenses seen (others may be there), the most dangerous to this army first: " + "; ".join(
            f"{TARGET_TEXT[t['name']]} ({t['depth']}, {SIDE_TEXT.get(t['side'], UNKNOWN)})" for t in base["targets"])
            + ". Come in from a side near the worst of them, so they fall early.")
    for e in suits(Army(**army), state["town_hall"], state["mode"], known):
        lines.append(f"About {e['name']}: works when: {e['works']} Fails when: {e['fails']} Entry: {e['entry']} "
                     f"Waves: {e['waves']} Spells: {e['spells']} Heroes: {e['heroes']}")
    if state["past"]:
        lines.append("Similar battles before: " + "; ".join(
            f"{p['strategy'] or 'as set'}, waves {p['waves'] or UNKNOWN}: {p['stars']} stars, {_known(p['damage'])}%"
            for p in state["past"][-PAST_MOST:]))
    for part in PLAN_PARTS:
        lines.append(f"{part}:")
        lines += [f"  {i}. {c.text}" for i, c in enumerate(menus[part], 1)]
    return "\n".join(lines)


PLAN_SYSTEM = (
    "You plan a Clash of Clans attack for the most stars. Pick one number from each list, using the army, the base "
    "and what is said about the army. \"unknown\" means it could not be read: don't guess it. Answer with JSON only: "
    "{\"strategy\": number, \"side\": number, \"waves\": number, \"hero_walk\": number, \"funnel\": number, "
    "\"spells\": number, \"why\": one short sentence}.")
ORDER_SYSTEM = (
    "You direct a Clash of Clans battle that is under way. You are given how it stands and the orders possible now, "
    "numbered. Troops can't be followed on the field: only the time, damage, stars, cards and the heroes' health are "
    "known. Follow the plan's next step when it is due, unless something is more urgent: a hero low on health (their "
    "ability, or a Heal), damage that has stopped (send troops), or time running out (send everything). Wait when "
    "nothing is due. Answer with JSON only: {\"order\": number, \"why\": a few words}.")


def _picked(answer: Any, menu: list) -> int | None:
    """``answer`` as a place in ``menu`` (from 0), or None if it isn't one of its numbers."""
    if isinstance(answer, str) and answer.strip().isdigit():
        answer = int(answer)
    if isinstance(answer, bool) or not isinstance(answer, (int, float)) or answer != int(answer):
        return None
    return int(answer) - 1 if 1 <= answer <= len(menu) else None


def read_plan(data: dict | None, menus: dict[str, list[Choice]], by: str) -> Plan | None:
    """A picker's answer as a plan; None if any number isn't on its list."""
    if not isinstance(data, dict):
        return None
    picked = {}
    for part in PLAN_PARTS:
        i = _picked(data.get(part), menus[part])
        if i is None and len(menus[part]) == 1:
            i = 0  # (nothing to choose: left out, most likely)
        if i is None:
            return None
        picked[part] = menus[part][i].key
    return Plan(**picked, why=" ".join(str(data.get("why") or "").split())[:160], by=by)


# -- the pickers -------------------------------------------------------------
def _prefers(known: list[dict], state: dict) -> dict:
    """The first matching army entry ({} without one)."""
    found = suits(Army(**state["army"]), state["town_hall"], state["mode"], known)
    return found[0] if found else {}


def worth(battle: dict) -> float | None:
    """How well a battle went, in stars: half by its stars, half by its damage
    (100%: 3). Damage tells good plans from bad ones in fewer battles: over 225
    of one army, a better way to fight stood out by 0.44 of its spread in
    damage and 0.33 in stars. None: its stars weren't read."""
    stars, damage = battle.get("stars"), battle.get("damage")
    if not isinstance(stars, int):
        return None
    return float(stars) if damage is None else 0.5 * stars + 0.5 * 3 * damage / 100


def _went(past: list[dict], part: str, key: str) -> float:
    """How much better or worse than usual similar battles with ``key`` went,
    in stars; a few battles count for little."""
    told = [(p.get(part), w) for p in past if (w := worth(p)) is not None]
    mine = [w for k, w in told if k == key]
    if not mine:
        return 0.0
    return (sum(mine) / len(mine) - sum(w for _, w in told) / len(told)) * len(mine) / (len(mine) + 4)


def score_plan(state: dict, menus: dict[str, list[Choice]], known: list[dict], attack=None) -> dict:
    """The scorer's plan, as a model would answer: a number for each list."""
    entry, base, past = _prefers(known, state), state["base"], state["past"]
    prefer = entry.get("prefer", {})
    by_name = {e["name"]: e for e in known}
    why = []

    def strategy(c: Choice) -> float:
        if c.key == "as set":
            return 1.0 + _went(past, "strategy", "")
        e = by_name.get(c.info.get("entry"), {})
        value = 1.5 + _went(past, "strategy", c.key)
        for name, wanted in e.get("good_on", {}).items():
            value += 0.4 * (base.get(name) == wanted)
        for name, bad in e.get("bad_on", {}).items():
            value -= 0.4 * (base.get(name) == bad)
        return value

    most = max((v["points"] for v in base["sides"].values()), default=1) or 1
    defenses = base["air_defenses"] or 0

    def side(c: Choice) -> float:
        v = base["sides"].get(c.key)
        if v is None:
            return 0.0
        value, strong = v["points"] / most, 1.5
        if v["air_defenses"] and defenses and (state["army"]["kind"] == "air" or prefer.get("side") == "air_defenses"):
            value += 2.0 * v["air_defenses"] / defenses
            strong = 0.7  # (an air army: the Air Defenses before anything else)
        # (the worst defenses early, while the army is whole; in the middle of the base they're as near from anywhere)
        value += strong * (v.get("targets") or 0.0)
        return value

    offered = [c.key for c in menus["waves"]]

    def waves(c: Choice) -> float:
        if state["mode"] == FARMING:
            return float(c.key == (str(attack.waves) if attack is not None and not prefer else prefer.get("waves")))
        wanted = prefer.get("waves")
        if wanted == "roles" and wanted not in offered:
            wanted = "tanks_first"  # (only two kinds of troop: still the tanks before the rest)
        value = 1.0 * (c.key == wanted) + _went(past, "waves", c.key)
        if not prefer:
            value += 0.5 * (c.key == "tanks_first") + 0.3 * (c.key == "all")
        return value

    timing = prefer.get("spells", "with_push")
    if attack is not None and attack.rage_ahead and state["mode"] != FARMING:
        timing = RAGE_AHEAD  # (the player's own setting, over what the guides say)

    def spells(c: Choice) -> float:
        return 1.0 * (c.key == timing) + 0.1 * (c.key == "with_push") + _went(past, "spells", c.key)

    out = {}
    for part, score in (("strategy", strategy), ("side", side), ("waves", waves), ("spells", spells)):
        out[part] = max(range(len(menus[part])), key=lambda i, p=part, f=score: f(menus[p][i]))
    chosen = menus["strategy"][out["strategy"]].key
    settings = strategies.BY_NAME[chosen].settings if chosen in strategies.BY_NAME else vars(attack) if attack else {}
    walk, walks = settings.get("hero_walk", "off"), [c.key for c in menus["hero_walk"]]
    if walk not in walks:  # (her card isn't there: the other one who can walk, if she's offered)
        walk = next((k for k in walks if k != "off"), "off")
    for part, wanted in (("hero_walk", walk), ("funnel", settings.get("funnel", "off"))):
        out[part] = next((i for i, c in enumerate(menus[part]) if c.key == wanted), 0)
    if entry:
        why.append(f"{entry['name']}: {entry['entry'].rstrip('.')}")
    worst = next(iter(base.get("targets") or []), None)
    if worst:
        why.append(f"first target {TARGET_TEXT[worst['name']]} ({worst['depth']})")
    if out["side"] < len(menus["side"]) and menus["side"][out["side"]].key:
        why.append(menus["side"][out["side"]].text)
    return {**{k: v + 1 for k, v in out.items()}, "why": "; ".join(why)[:160]}


def score_orders(state: dict, options: list[dict]) -> list[float]:
    """How good each of ``options`` is right now, by the scorer's rules."""
    left, elapsed = state["left"], state["elapsed"]
    due = state["next"]["due_in"] if state["next"] else None
    hurt = min((h["health"] for h in state["heroes"] if h["health"] is not None), default=1.0)
    stalled = state["stalled"]
    late = elapsed >= TROOPS_BY - 10
    out = []
    for o in options:
        kind = o["kind"]
        planned = bool(state["next"]) and o["key"] == state["next"]["key"]
        value = 0.0
        if kind == "wait":
            value = 1.0
        elif planned and due is not None and due <= 0:
            value = 3.0
        if kind == "wave":
            value = max(value, 6.0 if late else 4.0 if stalled else 0.0) - (0.5 if o["side"] != state["side"] else 0.0)
        elif kind == "heroes":
            value = max(value, 5.5 if late else 3.5 if stalled else 0.0) - (0.5 if o["side"] != state["side"] else 0.0)
        elif kind == "ability":
            health = o.get("health")
            if health is not None:
                value = 8.0 if health <= 0.35 else 5.0 if health <= 0.55 else min(value, 2.0) if health > 0.9 else value
            if left <= 25:
                value = max(value, 4.0)
        elif kind == "spell":
            role, zone = o["role"], o["zone"]
            zones = SPELLS.get(role, SPELLS[None])[0]
            if role in roles.HURT and state["heroes_out"]:
                value = max(value, 4.5 if hurt <= roles.HEAL_HURT else 0.0)
            if left <= 40:
                value = max(value, 3.2)  # (a spell kept to the end is a spell not cast)
            if value > 0:
                rank = zones.index(zone) if zone in zones else len(zones)
                value -= 0.2 * rank
        out.append(value)
    return out


class Scorer:
    """Picks by the rules above: at once, on the bot's own thread."""
    name = "scorer"
    instant = True

    def __init__(self, known: list[dict]):
        self.known = known

    def plan(self, state: dict, menus: dict, timeout: float, attack=None) -> dict:
        return score_plan(state, menus, self.known, attack)

    def order(self, state: dict, options: list[dict], timeout: float) -> dict:
        scores = score_orders(state, options)
        best = max(range(len(options)), key=scores.__getitem__)
        return {"order": best + 1, "why": ""}


class Ollama:
    """Asks the model of the ``ai`` settings (:func:`farmbot.ai.chat`)."""
    name = "ollama"
    instant = False
    CONTEXT = 4096

    def __init__(self, known: list[dict], base: str, model: str):
        self.known, self.base, self.model = known, base, model

    def _ask(self, system: str, text: str, lists: dict[str, int], timeout: float) -> dict:
        """``lists``: each number asked for, and how long its list is (Ollama lets the model write no other)."""
        limits = {"type": "object", "required": [*lists, "why"], "properties": {
            **{name: {"type": "integer", "enum": list(range(1, n + 1))} for name, n in lists.items()},
            "why": {"type": "string"}}}
        self.model = ai.pick_model(self.base, self.model, in_battle=True)
        answer = ai.chat(self.base, self.model, [{"role": "system", "content": system},
                                                 {"role": "user", "content": text}],
                         timeout, json_answer=limits, context=self.CONTEXT, temperature=0.0)
        found = ai.json_object(answer)
        if found is None:
            raise ai.AIError("the model's answer wasn't JSON")
        return found

    def plan(self, state: dict, menus: dict, timeout: float, attack=None) -> dict:
        return self._ask(PLAN_SYSTEM, plan_text(state, menus, self.known),
                         {name: len(menu) for name, menu in menus.items()}, timeout)

    def order(self, state: dict, options: list[dict], timeout: float) -> dict:
        return self._ask(ORDER_SYSTEM, order_text(state, options), {"order": len(options)}, timeout)


def picker(cfg: Config, known: list[dict]) -> Scorer | Ollama:
    """Who picks: Ollama only when it's chosen and "Use your Ollama" is on."""
    if cfg.ai.commander_by == "ollama" and cfg.ai.enabled:
        return Ollama(known, cfg.ai.ollama_url, cfg.ai.model)
    return Scorer(known)


def start_thread(work: Callable[[], None]) -> None:
    """Runs ``work`` off the bot's thread (a test puts its own in place)."""
    threading.Thread(target=work, name="commander", daemon=True).start()


class Asker:
    """One question at a time, off the bot's thread, never past its time."""

    def __init__(self, game: Game):
        self.game = game
        self.asked = 0

    def ask(self, work: Callable[[], dict], timeout: float) -> tuple[dict | None, str, float]:
        """``work``'s answer, or None and what went wrong; and the seconds it
        took. An answer that comes later is dropped."""
        self.asked += 1
        mine, box, began = self.asked, {}, self.game.clock()

        def run() -> None:
            try:
                answer, wrong = work(), ""
            except Exception as exc:  # noqa: BLE001 - whatever goes wrong, the plan's own step goes on time
                answer, wrong = None, f"missing: {exc}"
            if self.asked != mine or box.get("over"):
                log.debug("Commander: an answer came too late and was dropped")
                return
            box["answer"] = (answer, wrong)

        start_thread(run)
        while "answer" not in box:
            if self.game.clock() - began >= timeout:
                box["over"] = True
                return None, f"late: nothing after {timeout:.0f} s", self.game.clock() - began
            self.game.wait(0.05, exact=True)
        answer, wrong = box["answer"]
        return answer, wrong, self.game.clock() - began


# -- the battle --------------------------------------------------------------
@dataclass
class Step:
    """One step of the plan: ``at`` s after the first wave is down."""
    kind: str  # wave | heroes | spell
    at: float
    card: Card | None = None


@dataclass
class Field:
    """What the battle code hands over for the held-back part of a deploy.
    ``view``: the edges, the troops' edges, the centre, the deploy points and
    the fixed ones as they are now (a view zoomed out again changes them)."""
    troops: list[Card]
    singles: list[Card]
    spells: list[Card]
    counts: dict[Card, int | None]
    found: dict[Card, str]
    view: Callable[[], tuple]
    out: list[Card] = field(default_factory=list)  # heroes out already, their ability still to use
    castle: Point | None = None
    air_defense: Point | None = None
    zap_at: Callable[[], Point | None] = lambda: None  # where Lightning goes, when a target is picked for it
    first: Callable[[], None] = lambda: None  # straight after the first wave (Totems, Earthquakes)
    rescue: Callable | None = None
    other_front: Callable[[], bool] = lambda: False  # every hero refused first: the push from another side


@dataclass
class Left:
    """What the normal battle code still has to do."""
    troops: list[Card]
    singles: list[Card]
    spells: list[Card]
    out: list[Card]
    placed: int = 0
    landed: bool = False
    ended: bool = False
    heroes_at: float | None = None


def order_text(state: dict, options: list[dict]) -> str:
    """The question for a model at a checkpoint."""
    heroes = "; ".join(f"{h['name']}: health {'unknown' if h['health'] is None else format(h['health'], '.0%')}, "
                       f"ability {'ready' if h['ready'] else 'used'}" for h in state["heroes"])
    due = state["next"]
    lines = [f"{state['mode'].capitalize()} battle. {state['elapsed']:.0f} s since the first troops, about "
             f"{state['left']:.0f} s left (counted, not read).",
             f"Damage: {_known(state['damage'])}{'%' if state['damage'] is not None else ''}"
             f"{' (not rising)' if state['stalled'] else ''}. Stars: {_known(state['stars'])}.",
             f"Entry side: {SIDE_TEXT.get(state['side'], UNKNOWN)}.",
             f"Heroes on the field: {heroes or 'none'}.",
             f"Cards left: {state['cards'] or 'none'}.",
             f"Done: {'; '.join(state['done'][-8:]) or 'nothing yet'}.",
             "The plan's next step: " + (f"{due['text']}, " + ("due now" if due["due_in"] <= 0 else
                                                               f"in {due['due_in']:.0f} s") if due else "none") + ".",
             "Orders possible now:"]
    return "\n".join(lines + [f"{i}. {o['text']}" for i, o in enumerate(options, 1)])


class Commander:
    """One battle's plan and orders."""

    def __init__(self, game: Game, cfg: Config, mode: str, by: Scorer | Ollama, live: bool):
        self.game, self.cfg, self.mode, self.by, self.live = game, cfg, mode, by, live
        self.asker = Asker(game)
        self.failures = 0
        self.plan = Plan()
        self.town_hall: int | None = None
        self.read = None  # the attack's BaseRead, when it was made for the plan
        self.began: float | None = None  # the first units down, by the game's clock
        self.done: list[str] = []
        self.battle = getattr(game, "commander_battle", "")
        self.targets: list[Target] = []  # the strong defenses seen before the battle
        self.frozen: dict[Point, float] = {}  # when each was last frozen

    # .. asking ..
    def failed(self, why: str) -> None:
        self.failures += 1
        log.info("Commander: %s (%d of %d); the plan's own step goes on", why, self.failures, MOST_FAILURES)

    def given_up(self) -> bool:
        return self.failures >= MOST_FAILURES

    def make_plan(self, state: dict, menus: dict, attack, known: list[dict], timeout: float) -> Plan:
        """The picker's plan, or the scorer's when it's wrong, late or missing."""
        spare = read_plan(score_plan(state, menus, known, attack), menus, "scorer")
        found, wrong, took, data = None, "", 0.0, None
        if self.by.instant:
            found = spare
        elif timeout < PLAN_LEAST:
            wrong = "late: no time left to ask for a plan"
        else:
            data, wrong, took = self.asker.ask(lambda: self.by.plan(state, menus, timeout, attack), timeout)
            found = read_plan(data, menus, self.by.name) if data is not None else None
            wrong = wrong or ("" if found else "wrong: not all of the plan's numbers are on its lists")
        if wrong:
            self.failed(f"no plan from the model ({wrong})")
        self.plan = found or spare
        write(self.cfg, {"what": "plan", "battle": self.battle, "by": self.by.name, "state": state,
                         "options": {k: [c.key for c in v] for k, v in menus.items()}, "answer": data,
                         "wrong": wrong, "seconds": round(took, 2), "used": vars(self.plan)})
        return self.plan

    # .. the held-back deploy ..
    def command(self, field_: Field) -> Left:
        """Send the army in waves, with its heroes, spells and abilities, by
        the plan's schedule or by orders, until nothing is left to order.
        Whatever is left (given up, or out of time) goes back to the normal
        battle code, which deploys it all at once."""
        from farmbot.game import Stopped

        self.f = field_
        self.waves = [[(c, 0) for c in field_.troops]]
        self.names: dict[Card, str] = {}
        self.uncounted: set[Card] = set()  # spell cards cast from since their count was last read
        self.missed: dict[Card, int] = {}
        self.cast_at = -math.inf
        self.last_cast: dict[Card, float] = {}
        self.raged: set[Card] = set()  # Rage cards one of which went ahead of the troops
        self.sent = 0
        self.tries = 0
        self.troops_at: float | None = None
        self.heroes_at: float | None = None
        self.placed_at: dict[Card, float] = {}
        self.refused: set[str] = set()
        self.heroes_left = list(field_.singles)
        self.hero_tries = 0
        self.placed = 0
        self.last_damage: tuple[int | None, float] = (None, self.game.clock())
        self.start = self.game.clock()
        now = self.game.clock()
        for card in field_.out:
            self.placed_at[card] = now
        ended = False
        try:
            self.names = self._hero_names()
            # (the battle code tells few troops apart: with every picture, the tanks are known as the plan knew them)
            field_.found = {**tell_troops(self.game.vision.library, self.game.screen, field_.troops), **field_.found}
            self.waves = split_waves(self.plan.waves, field_.troops, field_.counts, field_.found)
            # (its clock starts with the troops: without any, heroes and spells waited for it until the battle's end)
            troops = any(self.waves)
            if not troops:
                log.info("Commander: no troops are left to send; the normal battle code sends the rest")
            while troops and not self.given_up():
                if self._over():
                    ended = True
                    break
                self._recount()
                state, options = self._look()
                if len(options) < 2 and self._just_cast():
                    self.game.wait(RECOUNT, exact=True)  # (the last spell: seen to have gone before it's left)
                    continue
                if len(options) < 2:  # (only "wait": nothing left to order)
                    break
                if (self.sent < len(self.waves) or self.heroes_left) and not self._sides():
                    log.info("Commander: no side is left to send troops from; the normal battle code goes on")
                    break
                if self.elapsed() >= COMMAND_END:
                    log.info("Commander: time is running short; the rest goes now")
                    break
                order = self._must(state, options)
                if order is not None:
                    self._note(state, options, order, "forced")
                else:
                    order = self._choose(state, options)
                if order is not None and order["kind"] != "wait":
                    if not self._carry_out(order):
                        break
                else:
                    self.game.wait(CHECK, exact=True)
        except Stopped:
            raise
        except Exception as exc:  # noqa: BLE001 - a fault here never leaves troops on the bar
            log.warning("Commander: %s; the normal battle code finishes this one", exc, exc_info=True)
            self.failures = max(self.failures, MOST_FAILURES)
        f = self.f
        left = Left([c for c in f.troops if self._holds(c)], list(self.heroes_left),
                    [c for c in f.spells if f.counts.get(c) != 0], list(f.out), self.placed,
                    self.troops_at is not None or bool(self.placed), ended, self.heroes_at)
        if ended:
            left.troops, left.singles, left.spells, left.out = [], [], [], []
        elif self.given_up():
            log.info("Commander: %d failures; the normal battle code finishes this one", self.failures)
        return left

    def elapsed(self) -> float:
        """s since the first units went down (0 before that)."""
        return 0.0 if self.began is None else self.game.clock() - self.began

    def _holds(self, card: Card) -> bool:
        return any(c is card for wave in self.waves[self.sent:] for c, _ in wave)

    def _over(self) -> bool:
        """The battle has ended (its result shows); popups and later spells
        are seen to on the way, as the normal code does."""
        from farmbot.game import T
        from farmbot.tasks import attack

        game = self.game
        game.check_in_front()
        game.refresh()
        if attack.took_reward(game, self.cfg):
            attack.place_reward_troops(game, self.cfg)
            game.refresh()
        if game.has(T.RETURN_HOME) and game.find(T.RETURN_HOME):
            log.info("Commander: the battle is over")
            return True
        attack.slow_down(game, self.cfg)
        attack.cast_due(game, self.cfg)
        attack.ability_again(game, self.cfg)
        return False

    def _just_cast(self) -> bool:
        return self.game.clock() - self.cast_at < RECOUNT

    def _recount(self) -> None:
        """A spell the game didn't take is still on its card (live, 21 Dec: a
        Freeze counted as cast stayed on the bar): its count is read again a
        moment after each cast, and put right."""
        from farmbot.tasks import attack

        if self._just_cast():
            return
        for card in list(self.uncounted):
            self.uncounted.discard(card)
            left, kept = attack.read_count(self.game, card, self.cfg), self.f.counts.get(card)
            if left and kept is not None and left > kept and self.missed.get(card, 0) < MOST_MISSED:
                log.info("Commander: %s didn't go down; %d left on its card", self._name(card), left)
                self.missed[card] = self.missed.get(card, 0) + 1
                self.cast[card] = max(0, self.cast.get(card, 0) - (left - kept))
                self.f.counts[card] = left

    # .. what is possible ..
    def steps(self) -> list[Step]:
        """What is left of the plan, soonest first."""
        f, out = self.f, []
        gap = WAVE_GAP.get(self.plan.waves, 0.0)
        for i in range(self.sent, len(self.waves)):
            out.append(Step("wave", i * gap))
        if self.heroes_left:
            # (they open the way for a ground army; heroes out already did: the siege machine left would only hold the
            # army back, live 24 Dec: 6 s more, the heroes at 20 to 40% before it came)
            leads = getattr(self.read, "kind", None) == "ground" and not f.out
            # (behind the last wave otherwise: live, 21 Dec, they fought alone between the Lava Hounds and the Balloons)
            out.append(Step("heroes", -1.0 if leads else max(0, len(self.waves) - 1) * gap + 0.5))
        shift = SPELL_SHIFT.get(self.plan.spells, 0.0)
        for card in f.spells:
            count = f.counts.get(card)
            if count == 0:
                continue
            _, at, apart = SPELLS.get(self._role(card), SPELLS[None])
            out.append(Step("spell", max(1.0, at + shift) + apart * self.cast.get(card, 0), card))
        return sorted(out, key=lambda s: s.at)

    @property
    def cast(self) -> dict[Card, int]:
        return self.__dict__.setdefault("_cast", {})

    def _role(self, card: Card) -> str | None:
        return roles.spell_role(card, self.f.found)

    def _name(self, card: Card) -> str:
        name = self.f.found.get(card)
        return name.replace("_", " ").title() if name else f"{'Spell' if card.kind == 'spell' else 'Troop'} (unknown)"

    def _due_in(self, step: Step) -> float:
        """s until ``step`` is due (below 0: past it). The first wave is the clock's start."""
        if step.kind == "heroes" and step.at < 0:
            return self.start - self.game.clock()
        if self.troops_at is None:
            if step.kind == "wave" and (self.sent == 0):
                lead = 0.0
                if self.heroes_at is not None:  # (heroes that led: the troops follow them)
                    lead = self.heroes_at + self.cfg.attack.star_ground_lead - self.game.clock()
                return max(0.0, lead) if lead > 0 else 0.0
            return step.at + 5.0
        due = self.troops_at + step.at
        if step.kind == "spell" and step.card in self.last_cast:
            # (behind time, after a reward popup say: still one after another, not all at once)
            due = max(due, self.last_cast[step.card] + SPELLS.get(self._role(step.card), SPELLS[None])[2])
        return due - self.game.clock()

    def _target(self) -> Target | None:
        """The most dangerous defense still standing near where the push is taken to be."""
        now, screen = self.game.clock(), self.game.screen
        if not self.targets or screen is None:
            return None
        push, near = self.spot(AHEAD, roles.FREEZE), NEAR_PUSH * screen.shape[1]
        return next((t for t in self.targets if math.dist(t.at, push) <= near
                     and now - self.frozen.get(t.at, -math.inf) >= FROZEN_FOR and standing(screen, t)), None)

    def _zones(self, card: Card) -> list[str]:
        if self._role(card) == roles.ZAP and self.f.zap_at():
            return [PICKED]
        have = {ENTRY, AHEAD, CORE} | ({CASTLE} if self.f.castle else set()) | (
            {AIR_DEFENSE} if self.f.air_defense else set()) | ({TARGET} if self._target() else set())
        return [z for z in SPELLS.get(self._role(card), SPELLS[None])[0] if z in have] or [CORE]

    def _sides(self) -> list[str]:
        """The sides troops can still be sent from: the plan's, then its two neighbours."""
        edges = self.f.view()[0]
        origins = getattr(self.game, "deploy_origins", None) or {}
        side = self.plan.side
        ring = sides_plan.RING
        near = [ring[(ring.index(side) + d) % 4] for d in (1, -1)] if side in ring else []
        return [s for s in [side, *near] if edges.get(s) and s not in self.refused
                and (s == side or origins.get(s) in sides_plan.TRUSTED)]

    def _options(self) -> list[dict]:
        """Every order possible right now, "wait" first."""
        f, screen = self.f, self.game.screen
        out = [{"kind": "wait", "key": "wait", "text": "Wait"}]
        sides = self._sides()
        if self.sent < len(self.waves):
            what = ", ".join(self._name(c) for c, _ in self.waves[self.sent])
            for s in sides:
                out.append({"kind": "wave", "key": "wave" if s == self.plan.side else f"wave {s}", "side": s,
                            "text": f"Send wave {self.sent + 1} of {len(self.waves)} ({what}) from the "
                                    f"{SIDE_TEXT[s]} side"})
        if self.heroes_left:
            for s in sides:
                out.append({"kind": "heroes", "key": "heroes" if s == self.plan.side else f"heroes {s}", "side": s,
                            "text": f"Bring in the heroes and siege ({len(self.heroes_left)}) from the "
                                    f"{SIDE_TEXT[s]} side"})
        if self.troops_at is not None:
            for i, card in enumerate(f.spells):
                if f.counts.get(card) == 0:
                    continue
                for rank, zone in enumerate(self._zones(card)):
                    key = f"spell {i}" if rank == 0 else f"spell {i} {zone}"
                    out.append({"kind": "spell", "key": key, "card": card, "zone": zone, "role": self._role(card),
                                "text": f"Cast 1 {self._name(card)} " + (
                                    f"on the {TARGET_TEXT[self._target().name]} by the push (estimated)"
                                    if zone == TARGET else ZONE_TEXT[zone])})
        if self.cfg.attack.hero_abilities and screen is not None:
            for card, health in self._abilities():
                shown = "health unknown" if health is None else f"health {health:.0%}"
                out.append({"kind": "ability", "key": f"ability {card.left}", "card": card, "health": health,
                            "text": f"Use the {self._hero(card)}'s ability ({shown})"})
        return out

    def _hero(self, card: Card) -> str:
        return self.names.get(card, "hero")

    def _hero_names(self) -> dict[Card, str]:
        from farmbot.tasks import attack

        named = tell_heroes(self.game, self.game.screen, [*self.f.singles, *self.f.out])
        return {c: attack.HERO_TITLES.get(h, h) for c, h in named.items()}

    def _abilities(self) -> list[tuple[Card, float | None]]:
        from farmbot import armybar

        return [(c, armybar.hero_health(self.game.screen, c)) for c in self.f.out if c.kind == "single"]

    def _look(self) -> tuple[dict, list[dict]]:
        """How the battle stands, and the orders possible."""
        from farmbot import result
        from farmbot.tasks import attack

        game, now = self.game, self.game.clock()
        font = attack.damage_font(game)
        damage = result.overall_damage(game.screen, font) if font is not None else None
        lit = result.battle_stars(game.screen)
        if damage is not None and damage != self.last_damage[0]:
            self.last_damage = (damage, now)
        stalled = (damage is not None and self.troops_at is not None and self.elapsed() > 20
                   and now - max(self.last_damage[1], self.troops_at) >= STALLED)
        options = self._options()
        steps = self.steps()
        after = None
        if steps:
            step = min(steps, key=self._due_in)
            key = {"wave": "wave", "heroes": "heroes"}.get(step.kind) or f"spell {self.f.spells.index(step.card)}"
            text = next((o["text"] for o in options if o["key"] == key), None) or {
                "wave": "send the next wave", "heroes": "bring in the heroes"}.get(step.kind) or \
                f"cast {self._name(step.card)}"
            after = {"key": key, "text": text, "due_in": round(self._due_in(step), 1)}
        ability = self._ability_due(now)
        if ability is not None and (after is None or after["due_in"] > 0):
            after = {"key": f"ability {ability.left}", "text": f"use the {self._hero(ability)}'s ability", "due_in": 0.0}
        cards = [f"wave {i + 1}: " + ", ".join(self._name(c) for c, _ in w)
                 for i, w in enumerate(self.waves) if i >= self.sent]
        cards += [f"{len(self.heroes_left)} hero/siege card(s)"] if self.heroes_left else []
        cards += [f"{self._name(c)} x{_known(self.f.counts.get(c))}" for c in self.f.spells if self.f.counts.get(c) != 0]
        fired = [c for c in self.placed_at if c.kind == "single" and c not in self.f.out]
        state = {"mode": self.mode, "town_hall": self.town_hall, "elapsed": round(self.elapsed(), 1),
                 "left": round(max(0.0, BATTLE - self.elapsed()), 1), "damage": damage, "stalled": stalled,
                 "stars": None if lit is None else result.stars_earned(lit), "side": self.plan.side,
                 "heroes": [{"name": self._hero(c), "health": h, "ready": True} for c, h in self._abilities()]
                 + [{"name": self._hero(c), "health": None, "ready": False} for c in fired],
                 "heroes_out": bool(self.placed_at), "cards": "; ".join(cards), "done": list(self.done), "next": after}
        return state, options

    def _ability_due(self, now: float) -> Card | None:
        """A hero whose ability the settings would use by now."""
        acfg = self.cfg.attack
        if not acfg.hero_abilities:
            return None
        wait = acfg.ability_max_wait if acfg.ability_health > 0 else acfg.hero_ability_delay
        return next((c for c in self.f.out if c.kind == "single" and now - self.placed_at.get(c, now) >= wait), None)

    # .. choosing ..
    def _must(self, state: dict, options: list[dict]) -> dict | None:
        """What goes without asking: a hero about to fall uses their ability,
        and nothing is held past its time."""
        by_key = {o["key"]: o for o in options}
        limit = max(0.3, self.cfg.attack.ability_health)
        low = [o for o in options if o["kind"] == "ability" and o["health"] is not None and o["health"] <= limit]
        if low:
            return min(low, key=lambda o: o["health"])
        if self.elapsed() >= TROOPS_BY:
            for kind in ("wave", "heroes"):
                held = next((o for o in options if o["kind"] == kind), None)
                if held:
                    log.info("Commander: %.0f s in; nothing more is held back", self.elapsed())
                    return held
        if self.troops_at is None and self.sent == 0 and self.game.clock() - self.start >= SLACK:
            return next((o for o in options if o["kind"] == "wave"), None)
        due = state["next"]
        if due and due["due_in"] <= -SLACK:
            return by_key.get(due["key"])
        return None

    def _choose(self, state: dict, options: list[dict]) -> dict | None:
        """The order picked, or the plan's own step (None: wait) without a good answer."""
        due = state["next"]
        own = next((o for o in options if due and due["due_in"] <= 0 and o["key"] == due["key"]), None)
        if not self.live:
            if own is not None:
                self._note(state, options, own, "schedule")
            return own
        plain = [{k: v for k, v in o.items() if k != "card"} for o in options]
        if self.by.instant:
            data, wrong, took = self.by.order(state, plain, 0.0), "", 0.0
        else:
            data, wrong, took = self.asker.ask(lambda: self.by.order(state, plain, ORDER_TIMEOUT), ORDER_TIMEOUT)
        i = _picked(data.get("order"), options) if isinstance(data, dict) else None
        order = options[i] if i is not None else None
        if order is None and not wrong:
            wrong = "wrong: not one of the orders possible"
        elif order is not None and not self.by.instant:
            # (the battle went on while it was asked: only what can still be done)
            self.game.refresh()
            order = next((o for o in self._options() if o["key"] == order["key"]), None)
            if order is None:
                wrong = "late: that can't be done any more"
        if wrong:
            self.failed(f"no order from the model ({wrong})")
            order = own
        self._note(state, options, order, self.by.name, data, wrong, took)
        return order

    def _note(self, state: dict, options: list[dict], order: dict | None, by: str, answer: Any = None,
              wrong: str = "", took: float = 0.0) -> None:
        """An order in the log: ``by`` a picker, the plan's "schedule", or "forced" (what goes without asking)."""
        write(self.cfg, {"what": "order", "battle": self.battle, "by": by, "state": state,
                         "options": [o["key"] for o in options], "texts": [o["text"] for o in options],
                         "answer": answer, "wrong": wrong, "seconds": round(took, 2),
                         "used": order["key"] if order else "wait"})

    # .. doing ..
    def _points(self, side: str):
        """Deploy points along ``side``, and the fixed ones for when it's refused."""
        from farmbot.tasks import attack

        edges, troop_edges, _, points, fixed = self.f.view()
        if side == self.plan.side:
            return points, fixed
        return attack.cycle_points(edges, [side], self.game.rng, False), fixed

    def _carry_out(self, order: dict) -> bool:
        """Do ``order``. False: the game keeps refusing it, so the normal
        code (with every way it has round a refusal) takes over."""
        log.info("Commander: %s", order["text"])
        note = f"{self.elapsed():.0f} s: {order['text']}"
        fine = {"wave": self._send, "heroes": self._heroes, "spell": self._spell, "ability": self._ability}[
            order["kind"]](order)
        if fine:
            self.done.append(note)
        return self.tries < 2

    def _start_clock(self) -> None:
        if self.began is None:
            self.began = self.game.clock()

    def _send(self, order: dict) -> bool:
        from farmbot.tasks import attack

        game, f = self.game, self.f
        points, fixed = self._points(order["side"])
        rages = self._rages()
        if self.troops_at is None:
            self._rage_first(rages, order["side"])
        self._start_clock()
        went_all = True
        for card, keep in list(self.waves[self.sent]):
            aim = roles.grouped(points) if roles.is_breaker(card, f.found) else points
            rescue = f.rescue if order["side"] == self.plan.side else None
            went = attack.deploy_card(game, card, aim, self.cfg, fixed, f.counts.get(card), rescue=rescue, keep=keep)
            if went is None or went is False:
                went_all = False
                continue
            self.waves[self.sent] = [w for w in self.waves[self.sent] if w[0] is not card]
            f.counts[card] = (attack.read_count(game, card, self.cfg) or keep) if keep else 0
            if rescue is not None:
                points, fixed = self._points(order["side"])
        if not went_all:
            self.tries += 1
            if order["side"] != self.plan.side:
                self.refused.add(order["side"])
            return False
        self.tries = 0
        self.sent += 1
        self._landed(points, order["side"])
        if self.troops_at is None:
            self.troops_at = game.clock()
            edges, troop_edges, center, _, _ = f.view()
            for card in rages:
                if f.counts.get(card) != 0:
                    attack.rage_after(game, card, f.counts.get(card), self.troops_at, edges, troop_edges, center,
                                      [self.plan.side])
            f.spells = [c for c in f.spells if c not in rages]  # (they go by themselves when due: attack.cast_due)
            f.first()
        return True

    def _rages(self) -> list[Card]:
        """The cards cast ahead of the troops, if the plan says so."""
        if self.plan.spells != RAGE_AHEAD:
            return []
        return [c for c in self.f.spells if self._role(c) == roles.PUSH and self.f.counts.get(c) != 0]

    def _rage_first(self, rages: list[Card], side: str) -> None:
        """One of each on the way in, just before the first troops (once)."""
        from farmbot.tasks import attack

        _, troop_edges, center, _, _ = self.f.view()
        for card in [c for c in rages if c not in self.raged]:
            self.raged.add(card)
            at = sides_plan.push_spot(troop_edges, center, [side], attack.RAGE_BEFORE)
            log.info("Commander: %s before the troops, on %s", self._name(card), at)
            attack.cast_one(self.game, card, at, self.cfg)
            if self.f.counts.get(card):
                self.f.counts[card] -= 1

    def _landed(self, points, side: str) -> None:
        """The side most troops really went out on, when the game refused the
        one they were sent to: the spells and the rest follow them there
        (live, 21 Dec: the army went in from the south-west, the Rages north-east)."""
        from farmbot.tasks import attack

        if side != self.plan.side or not isinstance(points, attack.DeployPoints):
            return
        heart = points.heart()
        went = heart[0] if heart else points.busiest()
        if went and went != side:
            log.info("Commander: the troops went in from the %s side; the rest follows them", SIDE_TEXT[went])
            self.refused.add(side)
            self.plan = replace(self.plan, side=went)

    def _heroes(self, order: dict) -> bool:
        from farmbot.tasks import attack

        points, fixed = self._points(order["side"])
        self._start_clock()
        own = attack.warden_points(self.game, self.heroes_left, points)
        if self.cfg.attack.hero_side == "troops" and self.troops_at is not None:
            own = attack.troop_side_points(self.heroes_left, points, own)
        out = attack.place_singles(self.game, self.heroes_left, points, self.cfg, fixed, own)
        now = self.game.clock()
        for card in out:
            self.placed_at[card] = now
        self.f.out += out
        self.placed += len(out)
        if out and self.heroes_at is None:
            self.heroes_at = now
        self.heroes_left = [c for c in self.heroes_left if c not in out]
        if not out and order["side"] == self.plan.side and self.troops_at is None and not self.f.out \
                and any(c.kind == "single" for c in self.heroes_left) and self.f.other_front():
            if self.plan.side != order["side"]:
                self.refused.add(order["side"])
            return False  # (sent again from the new side, before the troops and the Rage)
        self.hero_tries += 1
        if self.heroes_left and self.hero_tries >= 2:
            self.tries = 2  # (refused every way: the normal code has a last go at them)
        return bool(out)

    def spot(self, zone: str, role: str | None) -> Point:
        """Where ``zone`` is on this base now (the only place a point is made)."""
        _, troop_edges, center, _, _ = self.f.view()
        if zone == PICKED and (picked := self.f.zap_at()):
            return picked
        if zone == CASTLE and self.f.castle:
            return self.f.castle
        if zone == TARGET:
            target = self._target()
            if target is None:  # (gone since the order was listed)
                return self.spot(CORE, role)
            self.frozen[target.at] = self.game.clock()
            return target.at
        if zone == AIR_DEFENSE and self.f.air_defense:
            return self.f.air_defense
        since = 0.0 if self.troops_at is None else self.game.clock() - self.troops_at
        depth = {ENTRY: 0.2, CORE: 0.95}.get(zone)
        if depth is None:  # (how far troops have got isn't seen: they're taken to go in steadily)
            depth = min(self.cfg.attack.star_spell_depth - 0.05 + 0.007 * since, 0.75)
            if role in roles.FROZEN:
                depth = min(depth + roles.AHEAD, 0.9)
        return sides_plan.push_spot(troop_edges, center, [self.plan.side], depth)

    def _spell(self, order: dict) -> bool:
        from farmbot.tasks import attack

        game, f, card = self.game, self.f, order["card"]
        at, count = self.spot(order["zone"], order["role"]), f.counts.get(card)
        if count is None:  # (not read: the whole card at once, as the normal code casts it)
            attack.cast_together(game, card, at, None, self.cfg)
            f.counts[card] = 0
        else:
            attack.cast_one(game, card, at, self.cfg)
            f.counts[card] = count - 1
            self.uncounted.add(card)
        self.cast_at = self.last_cast[card] = game.clock()
        self.cast[card] = self.cast.get(card, 0) + 1
        return True

    def _ability(self, order: dict) -> bool:
        from farmbot.tasks import attack

        card = order["card"]
        self.game.tap(*card.center)
        attack.watch_ability(self.game, card)
        self.f.out = [c for c in self.f.out if c is not card]
        self.placed_at.setdefault(card, self.game.clock())
        return True


def split_waves(layout: str, troops: list[Card], counts: dict[Card, int | None],
                found: dict[Card, str]) -> list[list[tuple[Card, int]]]:
    """``troops`` in waves: each wave's cards, and how many of each stay on
    the card for a later one. The last wave always empties every card."""
    if not troops:
        return []
    rank = {c: roles.troop_rank(found.get(c)) for c in troops}
    if layout in KEEP_SHARE:
        share = KEEP_SHARE[layout]
        kept = {c: math.floor((counts.get(c) or 0) * share) for c in troops}
        return [w for w in ([(c, kept[c]) for c in troops], [(c, 0) for c in troops if kept[c]]) if w]
    groups = {"tanks_first": [(roles.TANK,), (roles.MELEE, roles.BREAKER, roles.RANGED)],
              "roles": [(roles.TANK,), (roles.MELEE, roles.BREAKER), (roles.RANGED,)]}.get(layout)
    if groups is None:
        return [[(c, 0) for c in troops]]
    return [w for w in ([(c, 0) for c in troops if rank[c] in g] for g in groups) if w]


# -- from the battle code ----------------------------------------------------
def mode_of(for_stars: bool, push: bool, war_map: bool) -> str:
    """Which kind of battle ``attack.attack`` was asked for."""
    return FARMING if not (for_stars and push) else WAR if war_map else RANKED


def wanted(cfg: Config, mode: str) -> str:
    """How far the commander goes in a ``mode`` battle: "off", "suggest",
    "plan" or "full" (a farming battle: "plan" at most)."""
    how = cfg.ai.commander
    if how == "off" or not getattr(cfg.ai, f"commander_{mode}") or cfg.attack.league_bonus and mode == FARMING:
        return "off"
    return "plan" if how == "full" and mode == FARMING else how


def warm(cfg: Config, mode: str) -> None:
    """Have the model loaded before the battle's clock matters (nothing with
    the scorer, or the commander off)."""
    if wanted(cfg, mode) == "off":
        return
    by = picker(cfg, [])
    if by.instant:
        return

    def work() -> None:
        try:
            by._ask("Answer with JSON only.", "{\"order\": 1}", {"order": 1}, 60)
        except Exception as exc:  # noqa: BLE001 - the battle finds out by itself
            log.info("Commander: the model isn't answering yet: %s", exc)

    start_thread(work)


def begin(game: Game, cfg: Config, mode: str, edges: dict, center: Point | None, started: float) -> Commander | None:
    """The commander for the base on screen, its plan made; ``None`` when it
    only suggests, or anything goes wrong (the battle is fought as usual)."""
    how = wanted(cfg, mode)
    if how == "off":
        return None
    try:
        return _begin(game, cfg, mode, how, edges, center, started)
    except Exception as exc:  # noqa: BLE001 - a plan is never worth a battle
        from farmbot.game import Stopped

        if isinstance(exc, Stopped):
            raise
        log.warning("Commander: no plan (%s); the battle is fought as usual", exc, exc_info=True)
        return None


def _begin(game, cfg, mode, how, edges, center, started) -> Commander | None:
    from farmbot import buildings
    from farmbot.game import T
    from farmbot.tasks import attack

    known = knowledge()
    by = picker(cfg, known)
    head = Commander(game, cfg, mode, by, live=how == "full")
    head.town_hall = getattr(game, "town_hall", None)
    if mode != FARMING:
        head.read = attack.read_army_and_base(game, cfg)
    cards = attack._bar_cards(game, cfg)
    screen = game.screen
    counts = {c: attack.read_count(game, c, cfg) for c in cards if c.kind in ("troop", "spell")}
    if head.read is not None and head.read.kind is None:
        # (told by the troops alone: two kinds of troop beside five heroes and siege machines weren't "most cards")
        head.read.kind = attack.army_kind(game, cards, counts)
        if head.read.kind == "air":
            head.read.air_defenses = buildings.find(game.vision, screen, T.AIR_DEFENSE,
                                                    buildings.AIR_DEFENSE_LIKENESS)
    army = read_army(game, screen, cards, counts, cfg, head.read.kind if head.read else None)
    told_by_name(game, screen, head.read, army)
    defenses = head.read.air_defenses if head.read else []
    if mode != FARMING:
        head.targets = find_targets(game.vision, screen, edges, center, army, defenses)
    base = base_facts(edges, game.deploy_origins or {}, center, list(game.deploy_outline or []), game.size[0],
                      defenses, head.read.castle if head.read else None, head.targets)
    if base["targets"]:
        log.info("Commander: strong defenses, the worst for this army first: %s", "; ".join(
            f"{TARGET_TEXT[t['name']]} ({t['depth']}, {SIDE_TEXT.get(t['side'], UNKNOWN)})" for t in base["targets"]))
    state = plan_state(mode, head.town_hall, army, base,
                       [] if mode == FARMING else similar(cfg, army, head.town_hall))
    menus = plan_menus(state, cfg.attack, known)
    if how == "suggest":
        _suggest(head, state, menus, known)
        return None
    old = getattr(game, "farm_plan", None)
    key = (head.town_hall, sorted(army.units), sorted(army.spells), repr(cfg.attack), by.name)
    if mode == FARMING and old and old["key"] == key and old["left"] > 0:
        old["left"] -= 1
        head.plan = old["plan"]
    else:
        timeout = PLAN_TIMEOUT if mode == FARMING else min(PLAN_TIMEOUT, PREPARE - PLAN_SPARE
                                                           - (game.clock() - started))
        head.make_plan(state, menus, cfg.attack, known, timeout)
        if mode == FARMING:
            game.farm_plan = {"key": key, "plan": head.plan, "left": FARM_REUSE - 1}
    log.info("Commander (%s): %s", head.plan.by, head.plan.line())
    say_walk(cfg.attack, head.plan, menus)
    head.cfg = planned(cfg, head.plan, mode)
    game.commanding = True  # (a walking Queen's Healers are known by the commander's picture too: tasks/walk.py)
    return head


def say_walk(attack, plan: Plan, menus: dict[str, list[Choice]]) -> None:
    """In the log when the walk set can't be done: its hero isn't in the army (or the Queen has no Healers)."""
    from farmbot.tasks.walk import NAMES

    chosen = strategies.named(plan.strategy)
    wanted = chosen.settings.get("hero_walk", "off") if chosen else attack.hero_walk
    if wanted == "off" or wanted in [c.key for c in menus["hero_walk"]]:
        return
    log.info("Commander: %s walk: %s: %s", NAMES[wanted],
             "she and her Healers aren't both on the bar" if wanted == "queen" else "her card isn't on the bar",
             "no walk, the army goes in as usual" if plan.hero_walk == "off" else
             f"the {NAMES[plan.hero_walk]} walks instead")


def _suggest(head: Commander, state: dict, menus: dict, known: list[dict]) -> None:
    """The plan in the log only: nothing waits for it."""
    cfg, attack = head.cfg, head.cfg.attack

    def work() -> None:
        data, wrong = None, ""
        try:
            data = head.by.plan(state, menus, PLAN_TIMEOUT * 5, attack)
            found = read_plan(data, menus, head.by.name)
            wrong = "" if found else "wrong: not all of the plan's numbers are on its lists"
        except Exception as exc:  # noqa: BLE001 - only a suggestion
            found, wrong = None, f"missing: {exc}"
        log.info("Commander suggests: %s", found.line() if found else f"nothing ({wrong})")
        write(cfg, {"what": "suggestion", "battle": head.battle, "by": head.by.name, "state": state,
                    "options": {k: [c.key for c in v] for k, v in menus.items()}, "answer": data, "wrong": wrong})

    work() if head.by.instant else start_thread(work)


def planned(cfg: Config, plan: Plan, mode: str) -> Config:
    """A copy of ``cfg`` for this battle, with the plan over it."""
    chosen = strategies.named(plan.strategy)
    attack = strategies.applied(cfg.attack, chosen) if chosen else replace(
        cfg.attack, sides=list(cfg.attack.sides), deploy_lines={k: list(v) for k, v in cfg.attack.deploy_lines.items()})
    if attack.hero_walk not in ("off", plan.hero_walk):
        attack.walk_fox = "off"  # (the fox set is the other hero's)
    attack.hero_walk, attack.funnel = plan.hero_walk, plan.funnel
    if plan.hero_walk != "off":
        # (live, 21 Dec: with the heroes leading, the Queen went out beside them and never walked)
        attack.push_lead = "quakes"
    if mode == FARMING:
        attack.waves = int(plan.waves) if plan.waves.isdigit() else attack.waves
    else:
        attack.unit_roles, attack.waves = True, 1
        if plan.side:
            attack.star_focus = "side"
        attack.star_spell_delay = max(0.0, attack.star_spell_delay + SPELL_SHIFT.get(plan.spells, 0.0))
    return replace(cfg, attack=attack)


# -- battles before, and the log ---------------------------------------------
def similar(cfg: Config, army: Army, town_hall: int | None) -> list[dict]:
    """The star battles fought before with an army like this one, at about
    this Town Hall, oldest first."""
    target = starlog.path(cfg)
    if target is None or not target.is_file():
        return []
    mine, out = set(army.units), []
    try:
        with target.open(newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                theirs = set(filter(None, (r.get("units") or "").split("+")))
                level = r.get("town_hall") or ""
                if not (r.get("stars") or "").isdigit() or not mine or not theirs:
                    continue
                if len(mine & theirs) * 2 < len(mine | theirs):
                    continue
                if town_hall and level.isdigit() and abs(int(level) - town_hall) > 1:
                    continue
                damage = r.get("damage") or ""
                out.append({"strategy": r.get("strategy") or "", "waves": r.get("waves") or "", "spells": r.get("spell_timing") or "with_push",
                            "stars": int(r["stars"]), "damage": int(damage) if damage.isdigit() else None})
    except (OSError, ValueError, csv.Error) as exc:
        log.info("Commander: the battles before can't be read (%s)", exc)
    return out


def path(cfg: Config) -> Path | None:
    """commander.jsonl, beside the attack history (None without one)."""
    return Path(cfg.bot.history).with_name(NAME) if cfg.bot.history else None


_WRITING = threading.Lock()  # (a suggestion is written from its own thread)


def write(cfg: Config, line: dict) -> None:
    """One line in commander.jsonl. Never fails the battle."""
    try:
        target = path(cfg)
        if target is None:
            return
        with _WRITING:
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists() and target.stat().st_size > LOG_MOST:
                target.replace(target.with_name("commander.old.jsonl"))
            with target.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), **line},
                                   ensure_ascii=False, default=str) + "\n")
    except Exception as exc:  # noqa: BLE001 - a record is never worth a battle
        log.debug("Commander: couldn't write %s: %s", NAME, exc)


FOUGHT_WITH = ("placement", "waves", "sides", "star_focus", "hero_walk", "funnel", "push_lead", "quake_aim", "spells",
               "spell_placement", "lightning_target", "star_spell_delay", "star_spell_depth", "rage_ahead", "unit_roles", "hero_side",
               "hero_ability_delay", "ability_health")


def new_battle(game: Game, village: Any = None) -> None:
    """Before anything is looked at: this battle's name in the log, and the
    account's Town Hall when its village export came along."""
    game.commanding = False
    game.commander_battle = datetime.now().isoformat(timespec="milliseconds")
    game.commander_bar = None
    if village is not None:
        game.town_hall = getattr(village, "town_hall", None)


def note_bar(game: Game, cards: list, counts: dict) -> None:
    """Keep the bar as first seen, to tell the army by once the battle is
    over (telling it now would take time the battle doesn't have)."""
    game.commander_bar = (game.screen, list(cards), dict(counts))


def finish(game: Game, cfg: Config, mode: str, head: Commander | None, before: Any, taken: float | None) -> None:
    """Write how the battle was fought and how it went (with the commander
    off too). ``before``: the last result read before it, so an old one
    isn't taken for this battle's."""
    try:
        screen, cards, counts = getattr(game, "commander_bar", None) or (None, [], {})
        game.commander_bar = None
        kind = head.read.kind if head and head.read else None
        army = read_army(game, screen, cards, counts, cfg, kind) if screen is not None else Army()
        star_plan = getattr(game, "star_plan", None) or {}
        star_plan.update(units=sorted(army.units), town_hall=getattr(game, "town_hall", None))
        if head is not None:
            star_plan["commander"] = vars(head.plan)
        found = getattr(game, "last_result", None)
        found = None if found is before else found
        write(cfg, {
            "what": "result", "battle": getattr(game, "commander_battle", ""), "mode": mode,
            "town_hall": getattr(game, "town_hall", None), "army": vars(army),
            "commander": vars(head.plan) if head else None, "failures": head.failures if head else 0,
            "done": head.done if head else [],
            "settings": {k: getattr((head.cfg if head else cfg).attack, k) for k in FOUGHT_WITH},
            "push": star_plan.get("push") or [], "base": {
                "footprint": starlog.footprint(getattr(game, "deploy_outline", None) or [], game.size[0]),
                "origins": dict(getattr(game, "deploy_origins", None) or {})},
            "stars": found.stars if found else None, "damage": found.damage if found else None,
            "loot_taken": None if taken is None else round(taken, 3)})
    except Exception as exc:  # noqa: BLE001 - a record is never worth a battle
        log.debug("Commander: the battle wasn't written: %s", exc)
