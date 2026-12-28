"""Challenges told by their name and words: their kind, what they need, and what they're worth a minute."""

from __future__ import annotations

import difflib
import re
from typing import TYPE_CHECKING, Collection

from farmbot import gameslearn

if TYPE_CHECKING:
    from farmbot.clangamesparts.memory import Memory, Tile

# What each kind of challenge counts for when picking: points times this.
# Stars and loot come with every battle; buildings of one kind may not all
# fall in time.
HOME_HEROES = ("barbarian_king", "archer_queen", "grand_warden", "royal_champion", "minion_prince", "dragon_duke")


FIGHT_FOR = ("stars", "destroy", "walls", "unit")  # challenges a battle fought to its end helps
WORTH = {"stars": 1.0, "loot": 1.0, "unit": 0.9, "builder": 0.9, "destroy": 0.8, "walls": 0.8}
# Walls fall in number only to these: one of them must be in the army (donate picture names).
WALL_BREAKERS = ("wall_breaker", "super_wall_breaker", "earthquake_spell")

# Challenge names, in lower case, and their kinds.
NAMES = {
    "star collector": "stars",
    "gold grab": "loot",
    "elixir embezzlement": "loot",
    "heavy lifting": "loot",
    "dark elixir challenge": "loot",
    "dark elixir heist": "loot",
    "gold challenge": "loot",  # (from a single battle, as the other two "challenges")
    "elixir challenge": "loot",
    "speedy stars": "stars",  # (only those of a battle's first 60 seconds)
    "sudden stars": "builder",  # (the same, in the Builder Base)
    "builder battle destructor": "builder",
    "crushing the crushers": "builder",
    "bombs away": "builder",
    "fire all barrels": "builder",
    "unguarding the posts": "builder",
    "breaking glass": "builder",
    "building breakdown": "destroy",
    "elixir pump elimination": "destroy",
    "hero level hunter": "destroy",  # (the enemy's heroes: they fall with the base)
    "king level hunter": "destroy",
    "queen level hunter": "destroy",
    "warden level hunter": "destroy",
    "champion level hunter": "destroy",
    "prince level hunter": "destroy",
    "bad weather day": "unit",
    "building boom boom": "builder",
    "builder hall blow up": "builder",
    "healing hut havoc": "builder",
    "destroy tesla towers": "destroy",
    "destroy bomb towers": "destroy",
    "destroy inferno towers": "destroy",
    "mortar mauling": "destroy",
    "gold storage raid": "destroy",
    "gold mine mayhem": "destroy",  # (Gold Mines: buildings, not the gold in them)
    "dark elixir plumbers": "destroy",  # (Dark Elixir Drills)
    "destroy air sweepers": "destroy",
    "builder basher": "destroy",  # (Builder's Huts, in home battles)
    "lord of destruction": "destroy",  # (300% in all: every battle adds its own)
    "elixir storage raid": "destroy",
    "destroy air defenses": "destroy",
    "destroy x bows": "destroy",
    "lord of destruction": "destroy",
    "dark spell factory sabotage": "destroy",
    "spell factory sabotage": "destroy",
    "anger management": "unit",
    "getting over it": "unit",
    "lava is love": "unit",
    "rocking along": "unit",
    "icy onslaught": "unit",
    "battle blimp boogie": "unit",
    "queen supreme": "unit",  # (a star in 3 battles using the Archer Queen)
    "reigning champion": "unit",  # (a star using the Royal Champion)  # (with a Battle Blimp: taken only if the army has the unit it shows)
}
# What each loot challenge is for. What a battle won counts even with that
# storage full (seen 23 December: Elixir Challenge done, Gold Grab at
# 378,762/800,000 after a battle, with nothing gained): none is skipped for it.
LOOT_OF = {
    "gold grab": ("gold",),
    "elixir embezzlement": ("elixir",),
    "heavy lifting": ("dark",),
    "dark elixir challenge": ("dark",),
    "dark elixir heist": ("dark",),
    "gold challenge": ("gold",),
    "elixir challenge": ("elixir",),
}
SINGLE = ("gold challenge", "elixir challenge", "dark elixir challenge")  # looted in one battle, not in all
NAME_ALIKE = 0.75  # how alike a read name and a known one must be (OCR reads "Stan Collect0R")
WORD_ALIKE = 0.8  # the same for single words of the sentence
# Words of a challenge the farm can't do: it's never taken, whatever else it says.
# Buildings a "Destroy ..." challenge names (its "Destroy" doesn't always read).
BUILDINGS = ("factory", "defense", "defenses", "tower", "towers", "mortar", "mortars", "cannon", "cannons",
             "inferno", "eagle", "artillery", "scattershot", "xbow", "bow", "bows", "barracks", "laboratory",
             "storage", "storages", "collector", "collectors", "drill", "drills", "mine", "mines", "monolith",
             "sweeper", "trap", "traps", "buildings", "walls", "hall")
NEVER = ("donate", "donations", "war", "capital", "raid", "obstacles", "gems", "ability", "train", "boost")


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", text.lower().replace("0", "o"))).strip()


def _has(words: list[str], word: str, shortest: int = 4) -> bool:
    """``word`` is among ``words``, or one alike as read (words this short
    or longer: a short one is too like others)."""
    return any(w == word or (len(word) >= shortest and difflib.SequenceMatcher(None, w, word).ratio() >= WORD_ALIKE)
               for w in words)


def known_name(name: str) -> str | None:
    """The known challenge name ``name`` (as read) is, if it's one."""
    plain = _plain(name)
    if not plain:
        return None
    best = max(NAMES, key=lambda known: difflib.SequenceMatcher(None, plain, known).ratio())
    return best if difflib.SequenceMatcher(None, plain, best).ratio() >= NAME_ALIKE else None


def _never(name: str, text: str) -> bool:
    """A challenge the farm knows it can't do (donations, war...)."""
    if "raid" in _plain(name).split() and _has(_plain(f"{name} {text}").split(), "storage", 6):
        name = ""  # ("Gold Storage Raid": the storages of the bases attacked, not Clan Capital's raids)
    words = _plain(f"{name} {text}").split()
    return any(_has(words, w, 6) for w in NEVER)  # ("gems" reads alike "golems")


def _asks_unit(words: list[str]) -> bool:
    """"... using at least one <unit>" ("using" reads "usirv" too)."""
    return _has(words, "using") or any(re.fullmatch(r"us[il][a-z]{1,3}", w) for w in words)


def _asks_walls(words: list[str]) -> bool:
    """"Destroy 100x Walls": told exactly, as "halls" is alike."""
    return any(w in ("wall", "walls") for w in words)


def classify(name: str, text: str, unit: str | None = None, builder_card: bool = False) -> str | None:
    """The kind of a challenge from its name and sentence as read (and the
    unit its picture shows, and whether its card is a Builder Base one):
    "stars", "loot", "destroy", "walls", "builder", "unit", or ``None`` for one the
    farm can't do or that isn't understood."""
    words = _plain(f"{name} {text}").split()
    if _never(name, text):
        return None
    if builder_card:
        # Builder Base battles play it, but the troops there aren't changed for one: a certain
        # troop, or walls (Bombers), may never come.
        return None if _asks_unit(words) or _asks_walls(words) else "builder"
    known = known_name(name)
    if known is not None:
        return NAMES[known]
    if unit is not None:
        return "unit"
    if _asks_unit(words):  # ("... using the Royal Champion", "... using a Battle Blimp"): only with that one
        return "unit"
    builder = _has(words, "builder")
    if _asks_walls(words):
        return None if builder else "walls"
    # ("Destroy" reads "thstroy" and "mstroy")
    if _has(words, "destroy") or any(w.endswith("troy") for w in words) or \
            (_has(words, "destruction") and re.search(r"\d\s?%", text)):
        return "builder" if builder else "destroy"
    if builder:
        return "builder" if _has(words, "battles") or _has(words, "stars") else None
    if _has(words, "stars") or _has(words, "star"):
        return "stars"
    if any(_has(words, w) for w in ("loot", "gold", "elixir")):
        return "loot"
    if any(_has(words, w, 6) for w in BUILDINGS):
        return "destroy"
    return None


# What a battle brings, on average, toward a challenge (loot: as this session's battles brought, when known):
# its points over the battles it takes pick it (the score climbs fastest).
PER_BATTLE = {"stars": 1.5, "destroy": 2.0, "walls": 30.0, "unit": 1.0, "builder": 2.0,
              "gold": 600_000, "elixir": 600_000, "dark": 4_000}
# ...where it isn't what its kind brings: by name, else by what's counted ("Destroy 150x Buildings").
PERCENT_PER_BATTLE = 75  # destruction, where a challenge counts it
PER_BATTLE_OF = {"speedy stars": 1.0, "sudden stars": 1.0, "hero level hunter": 150, "king level hunter": 50,
                 "queen level hunter": 50, "warden level hunter": 40, "champion level hunter": 25,
                 "prince level hunter": 40, "builder battle destructor": 100,
                 "building breakdown": 60, "elixir pump elimination": 4, "destroy tesla towers": 3,
                 "mortar mauling": 3, "destroy bomb towers": 1, "gold storage raid": 3, "builder basher": 4,
                 "gold mine mayhem": 5, "dark elixir plumbers": 2,
                 "elixir storage raid": 3, "lord of destruction": PERCENT_PER_BATTLE}
BUILDINGS_PER_BATTLE = {"destroy": 60, "builder": 40}
GUESS_BATTLES = 5.0  # a challenge whose number didn't read
FALL = (("destruction", 75.0), ("buildings", 60.0), ("factory", 0.8), ("barracks", 0.8), ("laboratory", 0.8),
        ("hall", 0.7), ("castle", 0.8), ("eagle", 0.7), ("monolith", 0.7), ("scattershot", 1.4), ("inferno", 2.0),
        ("tesla", 3.0), ("defense", 3.0), ("defenses", 3.0), ("bow", 3.0), ("bows", 3.0), ("mortar", 3.0),
        ("mortars", 3.0), ("tower", 5.0), ("towers", 5.0), ("cannon", 5.0), ("cannons", 5.0),
        ("collector", 5.0), ("collectors", 5.0), ("mine", 5.0), ("mines", 5.0), ("camp", 3.0), ("camps", 3.0),
        ("drill", 2.0), ("drills", 2.0))
FALL_BUILDER = (("destruction", 90.0), ("buildings", 30.0), ("laboratory", 0.8), ("hall", 0.7), ("mortar", 0.8),
                ("mortars", 0.8), ("cannon", 1.5), ("cannons", 1.5), ("stars", 2.5))
SINGLE_BATTLES = 1.5  # one a single good battle does
BATTLE_MINUTES = {"home": 3.0, "builder": 3.7}  # a round of each village (see farmbot.timings)
SAIL_MINUTES = 1.0  # to the Builder Base and back


def need_of(text: str) -> int | None:
    """The number a challenge's sentence asks for ("Loot 500,000 Gold": 500000)."""
    # ("Only Stars earned in the first 60 seconds count": not an amount. "60" also reads "GO")
    text = re.sub(r"(?<![A-Za-z\d])[0-9IlOoSG]{1,3}\s*se[a-z]+", " ", text or "")
    # ("worth of" also reads "worth 09": no amount starts with a 0)
    found = [int(re.sub(r"\D", "", n)) for n in re.findall(r"(?<!\d)[1-9][\d,.]*", text)]
    # ("10x" read "IOX", "1x" "lx", "60x" "GOX", "4x" "Ax", "7x" "Tx": a count before its x,
    # and "10 levels" "IO lovds")
    for count in re.findall(r"(?<![A-Za-z])([0-9IlOoSGAT]{1,3})(?:\s?[xX](?![A-Za-z])|\s+l[eo]v)", text):
        digits = count.translate(str.maketrans("IlOoSGAT", "11005647"))
        if digits.isdigit():
            found.append(int(digits))
    found = [n for n in found if n > 0]
    return max(found) if found else None


def battles_for(tile: "Tile", per_battle: dict | None = None) -> float:
    """About how many battles the challenge takes (1 at least)."""
    rates = {**PER_BATTLE, **(per_battle or {})}
    if single(tile.name, tile.text):
        return SINGLE_BATTLES
    need = need_of(tile.text)
    if need is None or not tile.kind:
        return GUESS_BATTLES
    known = known_name(tile.name)
    if tile.kind == "loot":
        rate = max(rates.get(k, 0) for k in loot_for(tile.name, tile.text))
    elif known in PER_BATTLE_OF:
        rate = PER_BATTLE_OF[known]
    elif tile.kind == "destroy" and re.search(r"\d\s?%", tile.text):
        rate = PERCENT_PER_BATTLE
    elif tile.kind in BUILDINGS_PER_BATTLE and _has(_plain(tile.text).split(), "buildings"):
        rate = BUILDINGS_PER_BATTLE[tile.kind]
    else:
        words = _plain(f"{tile.name} {tile.text}").split()
        falls = {"destroy": FALL, "builder": FALL_BUILDER}.get(tile.kind, ())
        rate = next((many for word, many in falls if _has(words, word)), rates.get(tile.kind, 1.0))
    return max(1.0, need / rate) if rate > 0 else GUESS_BATTLES


def key_of(name: str, learned: gameslearn.Learned | None = None) -> str:
    """What a challenge is learned under: its known name ("Gold Qab" is
    Gold Grab), else the one ``learned`` it's most like (it reads a little
    differently each time), else its name as read."""
    known, plain = known_name(name), _plain(name)
    if known or not plain or learned is None:
        return known or plain
    alike = {row["key"]: difflib.SequenceMatcher(None, plain, row["key"]).ratio() for row in learned.rows}
    best = max(alike, key=alike.get, default=None)
    return best if best is not None and alike[best] >= NAME_ALIKE else plain


def single(name: str, text: str = "") -> bool:
    """A loot challenge one battle must bring ("Loot at least 200000 Gold
    from a single Multiplayer Battle"), not all of them together."""
    return known_name(name) in SINGLE or _has(_plain(text).split(), "single")


def per_minute(tile: "Tile", memory: "Memory | None" = None, per_battle: dict | None = None) -> float:
    """The challenge's points for each minute it takes: guessed from its
    battles until it was done a few times at this Town Hall, then more and
    more as it really went; less for one that often fails."""
    builder = tile.kind == "builder"
    minutes = battles_for(tile, per_battle) * BATTLE_MINUTES["builder" if builder else "home"] + SAIL_MINUTES * builder
    trust, odds = WORTH.get(tile.kind or "", 0.8), 1.0
    if memory is not None and memory.learned is not None:
        key, th = key_of(tile.name, memory.learned), memory.town_hall
        minutes, known = memory.learned.minutes(key, th, need_of(tile.text), minutes,
                                                scales=not single(tile.name, tile.text))
        trust += (1.0 - trust) * known  # (a guess about its kind: less of one the more is known)
        odds = memory.learned.odds(key, th)
        if not memory.learned.tried(key, th):
            odds *= memory.explore
    return (tile.points or 0) * trust * odds / max(minutes, 0.5)


def loot_for(name: str, text: str = "") -> tuple[str, ...]:
    """The storages a loot challenge fills (any one of them helps): by
    its name, else by the words of its sentence, else any of the three."""
    known = known_name(name)
    if known in LOOT_OF:
        return LOOT_OF[known]
    words = _plain(f"{name} {text}").split()
    if _has(words, "dark"):
        return ("dark",)
    if _has(words, "elixir"):
        return ("elixir",)
    if _has(words, "gold"):
        return ("gold",)
    return ("gold", "elixir", "dark")


def unit_named(text: str, units: Collection[str]) -> str | None:
    """The unit a challenge's sentence names ("... using at least one Super
    Yeti": super_yeti), of ``units`` (``templates/donate`` names)."""
    plain = _plain(text)
    named = [u for u in units if re.search(rf"\b{re.escape(u.replace('_', ' '))}s?\b", plain)]
    return max(named, key=len, default=None)  # (the longest: "super yeti", not "yeti")


HERO_WORDS = {"king": "king", "queen": "queen", "warden": "warden", "champion": "champion", "prince": "prince",
              "duke": "duke"}  # (the hero's name in the sentence -> as the battle's bar tells it)


def hero_in(name: str, text: str) -> str | None:
    """The hero of yours a "star using" challenge asks for ("king"...), if it's one."""
    if known_name(name) == "reigning champion":
        return "champion"
    for said in (text, name):  # (the sentence first; its hero may not read: "Queen Supreme" tells it too)
        words = _plain(said).split()
        for word, hero in HERO_WORDS.items():
            if _has(words, word, 5):
                return hero
    return None
