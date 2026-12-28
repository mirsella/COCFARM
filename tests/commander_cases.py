"""Hand-made cases for the attack commander's pickers (farmbot/commander.py):
plans, and orders part-way through a battle. Each says which answers a good
player would accept and which are mistakes; anything else is neither.

They are opinions, written by hand from the guides attack_knowledge.json
names, not battles that were fought. ``python tests/compare_commanders.py``
runs every picker over them."""

from farmbot import commander, roles
from farmbot.config import AttackConfig

AS_SET = "as set"
GIANTS, DRAGONS = "TH3-6 War: Giants and Wall Breakers", "TH7-9 War: Mass Dragons"
EDRAGS, QUEEN = "TH10-12 War: Electro Dragon spam", "TH13-15 War: Queen walk and Yetis"
CHAMPION = "TH16-19 War: Champion charge Yetis"


def _past(strategy, waves, *stars):
    return [{"strategy": strategy, "waves": waves, "stars": s, "damage": 40 + 20 * s} for s in stars]


def plan_case(name, th, units, sides, good, bad, spells=None, heroes=(), kind=None, layout="unknown", unknown=0,
              mode="war", past=(), targets=(), near=None):
    """``targets``: the strong defenses seen (name, side, depth); ``near``: side -> how near it they stand (0-1).
    ``sides``: side -> (deploy points, Air Defenses near it or None).
    ``good``: part -> the choices that are fine; ``bad``: the mistakes."""
    army = commander.Army(units=units, spells=spells or {}, heroes=list(heroes), unknown=unknown, kind=kind)
    defenses = sum(v[1] or 0 for v in sides.values()) or None
    base = {"sides": {s: {"points": p, "air_defenses": a, "targets": (near or {}).get(s)}
                      for s, (p, a) in sides.items()}, "footprint": "unknown",
            "targets": [{"name": n, "side": s, "depth": d} for n, s, d in targets],
            "air_defenses": defenses, "ad_layout": layout, "castle_side": "unknown"}
    state = commander.plan_state(mode, th, army, base, list(past))
    return {"name": name, "state": state, "good": good, "bad": bad,
            "menus": commander.plan_menus(state, AttackConfig(), commander.knowledge())}


EVEN = {"nw": (20, None), "ne": (19, None), "sw": (20, None), "se": (19, None)}
AIR_NE = {"nw": (20, 0), "ne": (18, 2), "sw": (20, 1), "se": (19, 0)}
RAGE = {"rage_spell": 3, "healing_spell": 1}

PLANS = [
    plan_case("TH5 Giants, one side cut short", 5, {"giant": 12, "wall_breaker": 6, "archer": 30},
              {"nw": (6, None), "ne": (21, None), "sw": (8, None), "se": (7, None)},
              {"strategy": [GIANTS], "side": ["ne"], "waves": ["tanks_first", "roles"]},
              {"side": ["nw", "se"], "waves": ["reserve"]}, {"healing_spell": 2}),
    plan_case("TH4 Giants and Archers", 4, {"giant": 8, "archer": 30}, EVEN,
              {"strategy": [GIANTS], "waves": ["tanks_first", "roles"]}, {"waves": ["halves"]}),
    plan_case("TH6 Giants with Healers", 6, {"giant": 16, "healer": 2, "wall_breaker": 8, "wizard": 10}, EVEN,
              {"strategy": [GIANTS], "waves": ["tanks_first", "roles"], "spells": ["with_push", "late"]},
              {"waves": ["reserve"]}, {"healing_spell": 2, "rage_spell": 1}),
    plan_case("TH8 Dragons, Air Defenses on one side", 8, {"dragon": 10}, AIR_NE,
              {"strategy": [DRAGONS], "side": ["ne"], "waves": ["all"], "spells": ["with_push", "late"]},
              {"side": ["nw", "se"], "waves": ["reserve"], "spells": ["early"]}, RAGE, kind="air", layout="spread"),
    plan_case("TH9 Dragons and Balloons", 9, {"dragon": 9, "balloon": 10},
              {"nw": (20, 0), "ne": (20, 1), "sw": (14, 3), "se": (19, 0)},
              {"strategy": [DRAGONS], "side": ["sw"], "waves": ["all"]}, {"side": ["nw", "se"], "waves": ["reserve"]},
              RAGE, ["barbarian_king", "archer_queen"], "air", "spread"),
    plan_case("TH7 Dragons, Air Defenses not found", 7, {"dragon": 8},
              {"nw": (22, None), "ne": (9, None), "sw": (10, None), "se": (21, None)},
              {"strategy": [DRAGONS], "side": ["nw", "se"], "waves": ["all"]}, {"side": ["ne"], "waves": ["reserve"]},
              RAGE, ["barbarian_king"], "air"),
    plan_case("TH11 Electro Dragons with Balloons", 11, {"electro_dragon": 8, "balloon": 8}, AIR_NE,
              {"strategy": [EDRAGS], "side": ["ne"], "waves": ["all"]}, {"side": ["nw", "se"], "waves": ["reserve"]},
              RAGE, ["archer_queen", "grand_warden"], "air", "spread"),
    plan_case("TH12 Electro Dragons behind Lava Hounds", 12, {"electro_dragon": 7, "lava_hound": 2, "balloon": 6},
              AIR_NE, {"strategy": [EDRAGS], "side": ["ne"], "waves": ["tanks_first"]},
              {"side": ["nw", "se"], "waves": ["reserve", "halves"]}, RAGE, ["grand_warden"], "air", "spread"),
    plan_case("TH13 Queen, Healers and Yetis", 13, {"yeti": 10, "healer": 5, "bowler": 8}, EVEN,
              {"strategy": [QUEEN], "hero_walk": ["queen"], "waves": ["tanks_first", "all"]},
              {"hero_walk": ["champion"], "waves": ["reserve"]}, {**RAGE, "jump_spell": 1, "freeze_spell": 2},
              ["barbarian_king", "archer_queen", "grand_warden", "royal_champion"], "ground"),
    plan_case("TH14 Queen and Healers, one open side", 14, {"yeti": 12, "healer": 5},
              {"nw": (7, None), "ne": (8, None), "sw": (22, None), "se": (9, None)},
              {"strategy": [QUEEN], "side": ["sw"], "hero_walk": ["queen"]}, {"side": ["nw", "ne"]},
              RAGE, ["archer_queen", "grand_warden"], "ground"),
    plan_case("TH16 Champion and Yetis", 16, {"yeti": 14, "wall_breaker": 6}, EVEN,
              {"strategy": [CHAMPION], "hero_walk": ["champion"]}, {"waves": ["reserve"]},
              {**RAGE, "freeze_spell": 3}, ["barbarian_king", "royal_champion", "grand_warden"], "ground"),
    plan_case("TH17 Champion and Root Riders", 17, {"root_rider": 9, "valkyrie": 6}, EVEN,
              {"strategy": [CHAMPION], "hero_walk": ["champion"]}, {"waves": ["reserve"]},
              RAGE, ["royal_champion", "grand_warden", "minion_prince"], "ground"),
    plan_case("TH17 Dragons with the Champion", 17, {"dragon": 12, "dragon_rider": 3}, AIR_NE,
              {"strategy": [AS_SET], "side": ["ne"], "waves": ["all"]},
              {"strategy": [CHAMPION], "side": ["nw", "se"], "waves": ["reserve"]},
              RAGE, ["royal_champion", "grand_warden"], "air", "spread"),
    plan_case("TH16 Yetis, no Champion brought", 16, {"yeti": 14}, EVEN,
              {"strategy": [AS_SET], "hero_walk": ["off"]}, {}, RAGE, ["barbarian_king"], "ground"),
    plan_case("TH15 Yetis, the Monolith and an Inferno by one side", 15, {"yeti": 14, "bowler": 6}, EVEN,
              {"side": ["se"], "waves": ["all", "tanks_first"]}, {"side": ["nw"]}, RAGE, ["barbarian_king"], "ground",
              targets=[("monolith", "se", "middle"), ("inferno_tower", "se", "middle"), ("scattershot", "nw", "core")],
              near={"nw": 0.25, "ne": 0.45, "sw": 0.45, "se": 0.75}),
    plan_case("TH14 Dragons: the Air Defenses before the Eagle", 14, {"dragon": 13}, AIR_NE,
              {"side": ["ne"], "waves": ["all"]}, {"side": ["se", "nw"]}, RAGE, ["grand_warden"], "air", "spread",
              targets=[("air_defense", "ne", "middle"), ("eagle_artillery", "sw", "middle")],
              near={"nw": 0.5, "ne": 0.3, "sw": 0.7, "se": 0.5}),
    plan_case("TH15, the strong defenses all in the middle", 15, {"yeti": 14},
              {"nw": (8, None), "ne": (22, None), "sw": (9, None), "se": (7, None)},
              {"side": ["ne"]}, {"side": ["se", "nw"]}, RAGE, ["barbarian_king"], "ground",
              targets=[("eagle_artillery", "ne", "core"), ("monolith", "sw", "core")],
              near={"nw": 0.5, "ne": 0.51, "sw": 0.52, "se": 0.5}),
    plan_case("TH9 Hog Riders", 9, {"hog_rider": 26, "wizard": 6}, EVEN,
              {"strategy": [AS_SET], "waves": ["halves", "all"]}, {"waves": ["reserve"]},
              {"healing_spell": 3}, ["barbarian_king", "archer_queen"], "ground"),
    plan_case("no card told apart", 12, {}, {"nw": (20, None), "ne": (8, None), "sw": (9, None), "se": (10, None)},
              {"strategy": [AS_SET], "side": ["nw"], "waves": ["all"]}, {"side": ["ne"]}, unknown=5),
    plan_case("Town Hall not known, Dragons", None, {"dragon": 9}, AIR_NE,
              {"strategy": [DRAGONS, AS_SET], "side": ["ne"], "waves": ["all"]}, {"side": ["nw", "se"]}, RAGE,
              kind="air", layout="spread"),
    plan_case("only one side can be used", 10, {"electro_dragon": 7}, {"se": (12, None)},
              {"strategy": [EDRAGS], "side": ["se"], "waves": ["all"]}, {}, RAGE, kind="air"),
    plan_case("Dragons: halves went badly before", 9, {"dragon": 10}, EVEN,
              {"strategy": [DRAGONS], "waves": ["all"]}, {"waves": ["halves", "reserve"]}, RAGE, kind="air",
              past=[*_past(DRAGONS, "halves", 0, 1, 1), *_past(DRAGONS, "all", 2, 3, 3)]),
    plan_case("Dragons: the settings as set went better", 8, {"dragon": 10}, EVEN,
              {"strategy": [AS_SET]}, {}, RAGE, kind="air",
              past=[*_past("", "all", *[3] * 8), *_past(DRAGONS, "all", *[0] * 8)]),
    plan_case("Giants: roles went better than tanks first", 6, {"giant": 14, "wall_breaker": 6, "archer": 25}, EVEN,
              {"strategy": [GIANTS], "waves": ["roles"]}, {"waves": ["reserve"]}, {"healing_spell": 1},
              past=[*_past(GIANTS, "roles", 3, 3, 3, 2), *_past(GIANTS, "tanks_first", 1, 1, 0, 1)]),
    plan_case("TH11 Earthquakes and ground troops", 11, {"golem": 2, "witch": 8, "bowler": 6}, EVEN,
              {"waves": ["tanks_first", "roles"]}, {"waves": ["halves", "reserve"]},
              {"earthquake_spell": 4, "rage_spell": 2, "jump_spell": 1}, ["barbarian_king", "archer_queen"], "ground"),
    plan_case("TH5 farming with Barbarians and Archers", 5, {"barbarian": 60, "archer": 60}, EVEN,
              {"strategy": ["TH3-6 Farming: Barch"], "waves": ["2"]}, {}, mode="farming"),
    plan_case("TH10 farming, Air Defenses unread", 10, {"electro_dragon": 8, "baby_dragon": 6}, EVEN,
              {"strategy": [AS_SET]}, {}, RAGE, kind="air", mode="farming"),
]

RAGES, HEALS = ("Rage Spell", roles.PUSH), ("Healing Spell", roles.HEAL)
FREEZES, POISONS = ("Freeze Spell", roles.FREEZE), ("Poison Spell", roles.POISON)
ZAPS = ("Lightning Spell", roles.ZAP)


def order_case(name, elapsed, good, bad, due=None, wave=None, heroes=0, spells=(), abilities=(), used=(), damage=None,
               stalled=False, stars=0, castle=False, defense=False, done=(), target=""):
    """``due``: (key, s) of the plan's next step. ``wave``: (number, of, the
    cards). ``abilities``: (hero, health or None), still to use."""
    side, options = "nw", [{"kind": "wait", "key": "wait", "text": "Wait"}]
    ways = [(side, ""), ("ne", " ne"), ("sw", " sw")]
    if wave:
        options += [{"kind": "wave", "key": f"wave{k}", "side": s,
                     "text": f"Send wave {wave[0]} of {wave[1]} ({wave[2]}) from the {commander.SIDE_TEXT[s]} side"}
                    for s, k in ways]
    if heroes:
        options += [{"kind": "heroes", "key": f"heroes{k}", "side": s,
                     "text": f"Bring in the heroes and siege ({heroes}) from the {commander.SIDE_TEXT[s]} side"}
                    for s, k in ways]
    have = {commander.ENTRY, commander.AHEAD, commander.CORE} | ({commander.CASTLE} if castle else set()) | (
        {commander.AIR_DEFENSE} if defense else set()) | ({commander.TARGET} if target else set())
    for i, ((spell, role), _) in enumerate(spells):
        for rank, zone in enumerate(z for z in commander.SPELLS[role][0] if z in have):
            options.append({"kind": "spell", "key": f"spell {i}" + (f" {zone}" if rank else ""), "zone": zone,
                            "role": role, "text": f"Cast 1 {spell} " + (
                                f"on the {target} by the push (estimated)" if zone == commander.TARGET
                                else commander.ZONE_TEXT[zone])})
    for i, (hero, health) in enumerate(abilities):
        shown = "health unknown" if health is None else f"health {health:.0%}"
        options.append({"kind": "ability", "key": f"ability {i}", "health": health,
                        "text": f"Use the {hero}'s ability ({shown})"})
    text = next((o["text"] for o in options if due and o["key"] == due[0]), "")
    cards = [f"wave {wave[0]}: {wave[2]}"] if wave else []
    cards += [f"{heroes} hero/siege card(s)"] if heroes else []
    cards += [f"{s[0]} x{n}" for s, n in spells]
    state = {"mode": "war", "town_hall": 10, "elapsed": float(elapsed), "left": commander.BATTLE - elapsed,
             "damage": damage, "stalled": stalled, "stars": stars, "side": side,
             "heroes": [{"name": h, "health": v, "ready": True} for h, v in abilities]
             + [{"name": h, "health": None, "ready": False} for h in used],
             "heroes_out": bool(abilities or used), "cards": "; ".join(cards), "done": list(done),
             "next": {"key": due[0], "text": text, "due_in": float(due[1])} if due else None}
    assert not due or text, name
    return {"name": name, "state": state, "options": options, "good": good, "bad": bad}


KING, QUEEN_, WARDEN = "Barbarian King", "Archer Queen", "Grand Warden"
TANKS = ("0 s: Send wave 1 of 2 (Giant) from the north-west side",)

ORDERS = [
    order_case("the first wave is due", 0, ["wave"], ["wait", "heroes ne", "heroes sw"], ("wave", 0),
               (1, 2, "Giant"), 2, [(RAGES, 2)][:0]),
    order_case("the tanks are just down, the rest due in 4 s", 1, ["wait"], ["wave ne", "wave sw"], ("wave", 4),
               (2, 2, "Archer, Wizard"), done=TANKS, damage=0),
    order_case("the second wave is due", 6, ["wave"], ["wait", "wave ne", "wave sw"], ("wave", -0.5),
               (2, 2, "Archer, Wizard"), spells=[(RAGES, 2)], done=TANKS, damage=2),
    order_case("the heroes are due", 3, ["heroes"], ["wait", "heroes ne", "heroes sw", "spell 0"], ("heroes", -1),
               heroes=3, spells=[(RAGES, 2)], done=TANKS, damage=1),
    order_case("the first Rage is due", 9, ["spell 0"], ["spell 1", "ability 0"], ("spell 0", 0),
               spells=[(RAGES, 2), (HEALS, 1)], abilities=[(KING, 1.0)], damage=6),
    order_case("nothing is due for a while", 14, ["wait"], ["ability 0", "spell 1"], ("spell 0", 7),
               spells=[(RAGES, 1), (HEALS, 1)], abilities=[(QUEEN_, 0.97)], damage=17),
    order_case("the Queen is at 40%", 40, ["ability 0"], ["wait"], ("spell 0", 8), spells=[(RAGES, 1)],
               abilities=[(QUEEN_, 0.4)], damage=38),
    order_case("the King is hurt and a Heal is left", 32, ["ability 0", "spell 0"], ["wait"], ("spell 0", 6),
               spells=[(HEALS, 1)], abilities=[(KING, 0.45)], damage=30),
    order_case("two heroes: the lower one first", 45, ["ability 1"], ["ability 0", "wait"], ("spell 0", 5),
               spells=[(RAGES, 1)], abilities=[(KING, 0.92), (QUEEN_, 0.38)], damage=41),
    order_case("the push has stopped, a quarter is held back", 34, ["wave"], ["wait"], ("wave", 12),
               (2, 2, "Dragon"), damage=33, stalled=True),
    order_case("the push has stopped, the heroes are held", 30, ["heroes"], ["wait"], ("heroes", 5), heroes=2,
               damage=22, stalled=True),
    order_case("time is running out, Rages are left", 146, ["spell 0", "spell 0 entry", "spell 0 core"], ["wait"],
               ("spell 0", 6), spells=[(RAGES, 2)], damage=64, stars=1),
    order_case("time is running out, an ability is left", 158, ["ability 0"], ["wait"], abilities=[(WARDEN, 1.0)],
               damage=71, stars=2),
    order_case("a wave is still held late", 76, ["wave"], ["wait", "spell 0"], ("wave", 5), (2, 2, "Electro Dragon"),
               spells=[(FREEZES, 1)], damage=35),
    order_case("a Poison is due, the Clan Castle was found", 16, ["spell 0"], ["wait"], ("spell 0", 0),
               spells=[(POISONS, 1)], castle=True, damage=14),
    order_case("a Freeze is due in 12 s", 9, ["wait"], ["spell 0", "spell 0 ahead"], ("spell 0", 12),
               spells=[(FREEZES, 2)], damage=8),
    order_case("a Freeze is due and the Monolith is by the push", 21, ["spell 0"], ["wait", "spell 0 ahead"],
               ("spell 0", 0), spells=[(FREEZES, 3)], damage=24, target="Monolith"),
    order_case("a Freeze is not due yet, though an Inferno Tower is near", 8, ["wait"], ["spell 0 core"],
               ("spell 0", 12), spells=[(FREEZES, 2)], damage=7, target="Inferno Tower"),
    order_case("a Lightning is due", 2, ["spell 0"], ["wait"], ("spell 0", 0), spells=[(ZAPS, 4)], defense=True,
               castle=True, damage=0),
    order_case("the first wave only just went, everything else waits", 2, ["wait"],
               ["spell 0", "spell 1", "ability 0"], ("spell 0", 5), spells=[(RAGES, 3), (HEALS, 1)],
               abilities=[(KING, 1.0)], damage=0),
    order_case("a hero hurt while a wave is due", 15, ["ability 0", "wave"], ["wait"], ("wave", 0),
               (2, 2, "Hog Rider"), abilities=[(KING, 0.5)], damage=16),
    order_case("a hero's health can't be read", 20, ["wait"], [], ("spell 0", 9), spells=[(RAGES, 1)],
               abilities=[(QUEEN_, None)], damage=24),
    order_case("the second Rage is due", 15, ["spell 0"], ["ability 0"], ("spell 0", -1), spells=[(RAGES, 1)],
               abilities=[(WARDEN, 0.98)], damage=22),
    order_case("the Heal is due and the Queen is hurt", 24, ["spell 0", "ability 0"], ["wait"], ("spell 0", 0),
               spells=[(HEALS, 1)], abilities=[(QUEEN_, 0.5)], damage=29),
    order_case("the ability is due by the plan", 52, ["ability 0"], ["wait"], ("ability 0", 0),
               abilities=[(WARDEN, 0.8)], damage=48, stars=1),
    order_case("all is well, a quarter is held for 15 s more", 20, ["wait"], ["wave ne", "wave sw"], ("wave", 15),
               (2, 2, "Dragon"), damage=26),
    order_case("the damage can't be read, a wave is due", 14, ["wave"], ["wait"], ("wave", 0), (2, 2, "Giant, Archer"),
               stars=None),
    order_case("both waves are out, the heroes were refused a side", 9, ["heroes"], ["wait"], ("heroes", -3),
               heroes=1, spells=[(HEALS, 1)], damage=7),
]
