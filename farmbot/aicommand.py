"""Settings changed by a sentence: the local AI model (Ollama, ``farmbot/ai.py``)
turns "only bases with 600k gold, a break every hour" into changes to
settings, which are checked here and shown for the player to approve.

Nothing is applied or saved here: the window shows what would change and
sets it only once approved, and the settings are saved by Save as always.
The model sees the settings' names, kinds, ranges, choices and current
values, never personal ones: alerts (webhook, Telegram), the device, the
AI's own settings and file paths are left out, and changes to them refused.

A small model reads a short list far better than a long one, so it is shown
only the settings whose words fit the sentence (:func:`shortlist`), and can
only answer with those (:func:`schema`). What a rule can do is done by one
here, not asked of it: a number nobody said is refused (:func:`numbers`),
both ends of a range are set, and the switch a setting needs is turned on
(:func:`complete`). Clock times, breaks and a few plain orders are read
without it (:func:`sure`), which also works with no model at all. A sentence
that asks for several things is asked about a part at a time: a small model
answered the first and left the rest.
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field, replace
from typing import Any

from farmbot import ai
from farmbot.form import BY_PATH, _parse

log = logging.getLogger(__name__)

# Settings never offered nor changed (personal, or where files and the device are).
BLOCKED = ("notify.", "device.", "ai.", "web.", "profiles.", "bot.templates", "bot.history", "bot.error_screens",
           "bot.theme", "bot.check_updates")
# The kinds a sentence can set (lists of names, armies and plans are picked on their pages).
KINDS = ("amount", "int", "float", "percent", "bool", "text", "hours", "sides", "resources")
ANSWER_TIMEOUT = 180
MAX_CHANGES = 12
COMMAND_CONTEXT = 16384  # tokens: every setting fits, with room for the answer
SHORT_CONTEXT = 4096  # ...the short list does in this (more takes memory a small graphics card hasn't got)

SYSTEM = (
    "You change the settings of COCFARM, a bot that farms Clash of Clans, as the player asks. You are given "
    "every setting you may change: its id, what it is, its kind, its range or choices, and its value now. "
    "Answer with JSON only: {\"wants\": [each thing the player asks for, in a few words], \"changes\": "
    "[{\"setting\": id, \"value\": new value}], \"note\": one short sentence}. Every thing wanted needs its "
    "change, and nothing else is changed: most sentences want one thing. Values: "
    "amount: a whole number (600k = 600000, 1.2m = 1200000); percent: 0-100; bool: true or false; text: one of "
    "its choices (the part before =); hours: the list of hours 0-23 it plays in (6pm to 9pm = [18, 19, 20]); "
    "sides and resources: a list of its choices. If the player asks a question, or for something no setting "
    "here does, answer with no changes and say so in the note. A setting in the builder base is changed only if "
    "the player says builder base. A lowest/highest pair is a range picked from at random. "
    "Examples: \"a break every hour for 10 minutes\": schedule.breaks true, schedule.break_by minutes, "
    "schedule.break_play_min 60, schedule.break_play_max 60, schedule.break_minutes_min 10, "
    "schedule.break_minutes_max 10. \"don't buy walls\": walls.enabled false. \"tell me a joke\": no changes.")

# What a setting is, for the model, where its title in the window doesn't tell it apart from another (or is read
# with the page round it).
ABOUT = {
    "bot.mode": "Which village to farm (auto: switches villages by itself when the storages are full)", "bot.auto_first": "With Auto switch: the village it starts with",
    "bot.language": "Language of COCFARM's window",
    "search.maintain_only": "Attack bases (off: only looks after the village, no attacks)",
    "search.min_gold": "Attack only bases with at least this much gold",
    "search.min_elixir": "Attack only bases with at least this much elixir",
    "search.min_dark": "Attack only bases with at least this much dark elixir",
    "search.match_any": "One of the minimums (gold, elixir or dark) is enough, not all of them",
    "search.max_searches": "Give up a search after this many bases",
    "search.lower_after": "Lower the minimums after this many bases searched",
    "search.lower_by": "...by this much each time",
    "attack.sides": "Sides of the base troops are deployed from",
    "attack.placement": "Where troops go", "attack.waves": "Troops in this many waves",
    "attack.end_at_damage": "End the battle at this much damage (0: off)",
    "attack.end_at_stars": "End the battle at this many stars (0: off)",
    "attack.end_when_no_loot": "Leave the battle when no more loot comes in",
    "attack.no_loot_seconds": "Leave the battle after this many seconds without loot",
    "attack.end_at_loot_share": "Leave the battle once this share of the base's loot is taken",
    "attack.hero_ability_delay": "Use hero abilities this many seconds after the heroes go down",
    "attack.ability_health": "Use a hero's ability when their health drops to this",
    "attack.unit_roles": "Tanks (Giants, Golems) go in first, then the damage troops",
    "attack.push_lead": "In an attack for stars, who goes in first",
    "attack.super_troops": "Activate (boost) super troops",
    "attack.zap_air_defenses": "Drop Lightning Spells on the Air Defenses",
    "attack.lightning_target": "Which kind of defense the Lightning Spells go for",
    "bot.collect_resources": "Empty the collectors and mines",
    "bot.collect_gold": "Collect from the gold mines", "bot.collect_elixir": "Collect from the elixir collectors",
    "bot.collect_dark": "Collect from the dark elixir drills", "bot.collect_ice": "Collect from the ice collectors",
    "bot.collect_every": "Empty the collectors every this many attacks",
    "bot.collect_minutes_min": "Empty the collectors every this many minutes",
    "bot.collect_minutes_max": "Empty the collectors every this many minutes",
    "bot.remove_obstacles": "Remove obstacles in the home village (the switch for all kinds)",
    "bot.remove_trees": "...trees", "bot.remove_bushes": "...bushes", "bot.remove_trunks": "...trunks",
    "bot.remove_mushrooms": "...mushrooms", "bot.remove_stones": "...stones", "bot.remove_gem_boxes": "...gem boxes",
    "storage.gold": "How much gold the home storages can hold (their size)",
    "storage.elixir": "How much elixir the home storages can hold (their size)",
    "storage.dark": "How much dark elixir the home storages can hold (their size)",
    "storage.read": "Read the home storages' size once a day",
    "upgrade.enabled": "Upgrade the home village by itself (the switch for all upgrades)",
    "upgrade.pets": "Upgrade pets", "upgrade.heroes": "Upgrade heroes", "upgrade.lab": "Upgrade troops in the lab",
    "upgrade.equipment": "Upgrade hero equipment", "upgrade.buildings": "Upgrade buildings",
    "upgrade.first": "Which kind of building is upgraded first",
    "upgrade.builders": "How many builders upgrades may use (0: all but one, -1: none, else that many: as many as there are for every one)",
    "upgrade.pause_when_idle": "Close the game while every builder is busy",
    "upgrade.wake_up": "Start again once an upgrade is done",
    "upgrade.start_gold": "Start upgrading once there is this much gold",
    "upgrade.start_elixir": "Start upgrading once there is this much elixir",
    "upgrade.start_dark": "Start upgrading once there is this much dark elixir",
    "upgrade.town_hall": "Upgrade the Town Hall too (off: never the Town Hall)",
    "bot.collect_loot_cart": "Home village: pick up the loot cart",
    "builder.second_base": "Builder base: attack the second base too (off: only the first one)",
    "walls.enabled": "Upgrade walls in the home village with spare loot",
    "walls.use": "What home village walls are paid with",
    "walls.keep_gold": "Walls: keep this share of the gold", "walls.keep_elixir": "Walls: keep this share of the elixir",
    "walls.only_when_full": "Walls: only when a storage is full",
    "clan.donate": "Donate troops to clan mates who ask",
    "clan.donate_every_min": "Look for donation requests every this many minutes",
    "clan.donate_every_max": "Look for donation requests every this many minutes",
    "clan.donate_by": "What to donate", "clan.donate_fill": "Fill the rest of a request with other troops",
    "clan.request_troops": "Ask the clan for Clan Castle troops",
    "clan.request_every_minutes": "Ask the clan again after this many minutes",
    "clan_games.goal": "Clan Games: points to play up to",
    "builder.corner": "Builder base: corner the attack goes in from",
    "builder.end_at_damage": "Builder base: end the battle at this much damage (0: off)",
    "builder.end_at_stars": "Builder base: end the battle at this many stars (0: off)",
    "builder.collect_minutes": "Builder base: empty the mines every this many minutes",
    "builder.cart_every_min": "Builder base: collect the elixir cart every this many battles",
    "builder.cart_every_max": "Builder base: collect the elixir cart every this many battles",
    "storage.builder_read": "Builder base: read the storages' size once a day",
    "storage.builder_gold": "Builder base: how much gold the storages can hold (their size)",
    "storage.builder_elixir": "Builder base: how much elixir the storages can hold (their size)",
    "builder.upgrade": "Builder base: upgrade by itself (the switch for all upgrades there)",
    "builder.upgrade_lab": "Builder base: upgrade troops in the lab",
    "builder.upgrade_heroes": "Builder base: upgrade heroes",
    "builder.upgrade_buildings": "Builder base: upgrade buildings",
    "builder.upgrade_first": "Builder base: which kind of building is upgraded first",
    "builder.upgrade_builders": "Builder base: how many builders upgrades may use",
    "builder.walls": "Builder base: upgrade walls with spare loot",
    "builder.walls_use": "Builder base: what walls are paid with",
    "builder.walls_keep_gold": "Builder base walls: keep this share of the gold",
    "builder.walls_keep_elixir": "Builder base walls: keep this share of the elixir",
    "war.enabled": "Make your clan war attacks", "war.target": "Clan war: which base to attack",
    "war.max_stars": "Clan war: attack only bases with at most this many stars taken",
    "war.donate": "Fill your clan's war bases with troops",
    "schedule.enabled": "Only play at certain hours", "schedule.active_hours": "The hours of the day it plays in",
    "schedule.breaks": "Take breaks (the switch)", "schedule.break_by": "Breaks come after attacks, or minutes of play",
    "schedule.break_every_min": "Break after this many attacks",
    "schedule.break_every_max": "Break after this many attacks",
    "schedule.break_play_min": "Break after this many minutes of play",
    "schedule.break_play_max": "Break after this many minutes of play",
    "schedule.break_minutes_min": "How many minutes a break lasts",
    "schedule.break_minutes_max": "How many minutes a break lasts",
    "schedule.day_off_every": "A day off about every this many days",
    "schedule.daily_attacks_min": "Attacks in a day at most (0: no limit)",
    "schedule.daily_attacks_max": "Attacks in a day at most (0: no limit)",
    "bot.other_device": "What to do when you open the game on your phone or another device",
    "bot.other_device_wait": "Opened on another device: wait this many minutes",
    "bot.manual_pause": "Pause while you play in the emulator yourself",
    "bot.manual_wait": "...and carry on after this many minutes",
    "bot.stop_when_full": "Stop the bot once these storages are full",
    "bot.stop_at_gold": "Stop the bot once you have this much gold",
    "bot.stop_at_elixir": "Stop the bot once you have this much elixir",
    "bot.stop_at_dark": "Stop the bot once you have this much dark elixir",
    "human.enabled": "Play like a person (the switch for all of it)",
}
# Switches the window shows the other way round ("Attack bases" is search.maintain_only off).
BACKWARDS = {"search.maintain_only"}
SIDES_TOLD = {"nw": "top left", "ne": "top right", "sw": "bottom left", "se": "bottom right"}
SHORTLIST = 36  # settings shown to the model at most, when the sentence's words tell which
MOST_CHOICES = 10  # more than this: only their short names are listed
# Words players use for what a setting calls something else.
ALSO = {
    "loot": "gold elixir dark", "minimum": "least", "min": "least", "rest": "break", "pause": "break", "stop": "leave end",
    "clock": "hours", "pm": "hours", "am": "hours", "morning": "hours", "night": "hours", "noon": "hours",
    "evening": "hours", "between": "hours", "buy": "upgrade", "level": "upgrade", "hit": "attack", "fight": "attack",
    "drop": "deploy", "side": "sides", "top": "sides", "bottom": "sides", "left": "sides", "right": "sides",
    "empty": "collect", "pick": "collect", "gather": "collect", "mines": "collectors", "drills": "collectors",
    "ask": "request", "give": "donate", "phone": "device", "human": "person", "health": "ability", "hp": "health",
    "day": "daily", "daily": "day", "weekend": "raid", "capital": "raid", "zap": "lightning", "siege": "machines",
    "half": "keep", "hour": "minutes", "hours": "minutes", "village": "mode", "switch": "auto", "tanks": "roles",
    "boost": "super", "queen": "walk", "champion": "walk", "defences": "defenses", "copter": "hero", "machine": "hero",
    "attacking": "attack attacks", "pausing": "break", "obstacles": "remove", "points": "goal", "home": "village",
}
# (words that tell nothing)
IDLE = set("a an the of to in on at for and or my me i it is be with when if then than that this please only just "
           "want do does dont don't not no by from as up out so can you your per each every all any once after "
           "until least most bot use turn set make have has are".split())
# (with or without its question mark; "can you stop attacking?" is an order)
QUESTION = re.compile(r"\s*(?:(?:why|what|how|when|where|who|which|is|are|does|did|should|will)\b.*\?\s*$"
                      r"|(?:why|what|how|where|who) (?:is|are|do|does|did|can|should|much|many|long)\b)", re.I)


@dataclass
class Setting:
    path: str
    title: str
    kind: str
    current: Any = None
    low: float | None = None
    high: float | None = None
    choices: dict[str, str] | None = None  # (text: value -> what it's called)
    help: str = ""  # what it does, in a sentence
    needs: str = ""  # the switch it does nothing without (its path)
    backwards: bool = False  # a switch the window shows the other way round (``current`` is the setting's own)

    def told(self, value: Any) -> Any:
        """``value`` as the window shows it, or what it shows as the setting's own."""
        return not value if self.backwards and isinstance(value, bool) else value


@dataclass
class Proposal:
    changes: dict[str, Any] = field(default_factory=dict)  # path -> the value as the window shows it
    note: str = ""
    refused: list[str] = field(default_factory=list)  # what was asked but can't be set, and why
    values: dict[str, Any] = field(default_factory=dict)  # what the model said, unchanged ones too


HELP_LENGTH = 110


def first_sentence(text: str) -> str:
    """A setting's explanation cut to its first sentence (and HELP_LENGTH):
    enough to tell settings apart, short enough for a small model."""
    text = " ".join(text.split())
    for end in (". ", ": ", "; "):
        if end in text:
            text = text.split(end, 1)[0]
            break
    text = text.rstrip(".")
    return text if len(text) <= HELP_LENGTH else text[:HELP_LENGTH - 1].rsplit(" ", 1)[0] + "…"


def allowed(path: str) -> bool:
    """Whether the AI may change the setting at ``path``: a known one of a
    plain kind, outside the blocked sections."""
    return not path.startswith(BLOCKED) and path in BY_PATH and BY_PATH[path].kind in KINDS


def _titled(s: Setting) -> str:
    """Its title, and which of a lowest/highest pair it is."""
    return s.title + {"_min": " (lowest)", "_max": " (highest)"}.get(s.path[-4:], "")


def line(s: Setting) -> str:
    """A setting in a line for the model."""
    what = s.kind
    if s.choices:
        named = SIDES_TOLD if s.kind == "sides" else s.choices
        what += ", choices: " + ("; ".join(f"{k}={v}" for k, v in named.items()) if len(named) <= MOST_CHOICES
                                 else " ".join(named))
    elif s.low is not None:
        what += f", {s.low:g} to {s.high:g}"
    title = _titled(replace(s, title=ABOUT.get(s.path, s.title)))
    about = f" - {s.help}" if s.help and s.path not in ABOUT else ""
    return f"{s.path}: {title}{about} ({what}) now {json.dumps(s.told(s.current), default=str)}"


def _words(text: str) -> set[str]:
    """The words of ``text`` that tell something, each without its ending (attacks, attacking: attack)."""
    found = set()
    for w in re.findall(r"[^\W\d_]+(?:'t)?", text.lower()):
        if w not in IDLE and len(w) > 1:
            found.add(re.sub(r"(ing|ies|es|s|ed)$", "", w) if len(w) > 4 else w)
    return found


def _fit(sentence: str, offered: list[Setting]) -> tuple[list[float], list[bool]]:
    """How well each setting's words fit ``sentence`` (a rare word counts for
    more than one half the settings share), and whether it has one of the
    sentence's own words, not only one that means the same."""
    asked = _words(_plain(sentence))
    also = set().union(*(_words(ALSO[w]) for w in re.findall(r"[a-z']+", sentence.lower()) if w in ALSO), set()) - asked
    texts = [_words(" ".join([ABOUT.get(s.path, ""), s.title, s.help, re.sub(r"[._]", " ", s.path),
                              " ".join((s.choices or {}).values()) if len(s.choices or {}) <= MOST_CHOICES else ""]))
             for s in offered]
    rarity = {w: math.log(len(offered) / n) for w in asked | also if (n := sum(w in t for t in texts))}
    builder = "builder base" in sentence.lower() or "builders base" in sentence.lower()
    return ([sum(rarity.get(w, 0) for w in t & asked) + 0.6 * sum(rarity.get(w, 0) for w in t & also)
             + (2.0 if builder else -1.0) * s.path.startswith(("builder.", "storage.builder"))
             for s, t in zip(offered, texts)], [bool(t & asked) for t in texts])


LEAST_FIT = 0.3  # of the best fitting setting (of 70 sentences: the right ones 0.4 and up, half the wrong ones below)
_ENGLISH = re.compile(r"\b(the|my|when|and|with|if|only|after|every|until|for|turn|set|at|to|of|in)\b")


# What must be said for a setting a small model picks for anything near it.
_ONLY_SAID = {
    "search.match_any": r"\b(either|any|one of|just one|all|both|or(?! (?:more|higher|better|above|over|less)))\b",
    "upgrade.wait_for_town_hall": r"\bwait",
}


def _elsewhere(sentence: str, s: Setting) -> bool:
    """Whether ``sentence`` names the one village and ``s`` is the other's."""
    said = sentence.lower()
    builder, home = "builder" in said, bool(re.search(r"\b(home|main) (village|base)", said))
    theirs = s.path.startswith(("builder.", "storage.builder"))
    return home and not builder and theirs or builder and not home and s.path in ("upgrade.enabled", "upgrade.first")


def _named(sentence: str, s: Setting) -> bool:
    """Whether ``sentence`` has a word of the setting's name or choices (its
    help speaks of much that it isn't about)."""
    said = _words(_plain(sentence)).union(*(_words(ALSO[w]) for w in re.findall(r"[a-z']+", sentence.lower()) if w in ALSO))
    choices = s.choices or {}
    return bool(said & _words(" ".join([ABOUT.get(s.path, ""), s.title, re.sub(r"[._]", " ", s.path),
                                        *(choices.values() if len(choices) <= MOST_CHOICES else ())])))


def unasked(texts: list[str], paths: list[str], settings: list[Setting]) -> set[str]:
    """Which of ``paths`` no text of ``texts`` (the sentence and its parts)
    speaks of: a small model likes to change something more."""
    if not _ENGLISH.search(texts[0].lower()):
        return set()  # (another language: its words say nothing about the fit)
    offered = [s for s in settings if allowed(s.path)]
    best: dict[str, float] = {}
    for text in texts:
        scores, own = _fit(text, offered)
        top = max(scores, default=0)
        if top <= 0 or not any(own):
            return set()
        for s, score in zip(offered, scores):
            best[s.path] = max(best.get(s.path, 0), score / top)
    extra = {s.path for s in offered if s.path in paths and (
        best[s.path] < LEAST_FIT or _elsewhere(texts[0], s) or not _named(texts[0], s)
        or not re.search(_ONLY_SAID.get(s.path, ""), texts[0].lower()))}
    needed = {s.needs for s in offered if s.path in paths and s.path not in extra}
    return extra - needed


def shortlist(sentence: str, settings: list[Setting], most: int = SHORTLIST) -> list[Setting]:
    """The settings whose words fit ``sentence`` best, in their own order;
    all of them when its words say nothing (another language, say)."""
    offered = [s for s in settings if allowed(s.path)]
    scores, own = _fit(sentence, offered)
    ranked = sorted((i for i, score in enumerate(scores) if score > 0), key=lambda i: -scores[i])[:most]
    if not ranked or not any(own[i] for i in ranked):
        return offered
    keep = {offered[i].path for i in ranked}
    pairs = {p[:-3] + end for p in keep if p[-4:] in ("_min", "_max") for end in ("min", "max")}
    needed = {s.needs for s in offered if s.path in keep}
    return [s for s in offered if s.path in keep | pairs | needed]


def schema(settings: list[Setting], said: set[float] | None = None) -> dict:
    """What the answer may be: only these settings, each with its own kind
    of value, and of the numbers only those ``said`` (None: any)."""
    alike: dict[str, tuple[dict, list[str]]] = {}
    for s in settings:
        value: dict = {"type": "number"}
        if s.kind == "bool":
            value = {"type": "boolean"}
        elif s.kind in ("sides", "resources"):
            value = {"type": "array", "items": {"type": "string", "enum": list(s.choices or {})}}
        elif s.kind == "hours":
            value = {"type": "array", "items": {"type": "integer", "minimum": 0, "maximum": 23}}
        elif s.choices:
            value = {"type": "string", "enum": [str(k) for k in s.choices]}
        elif said is not None:
            fits = sorted(n for n in said if (s.low is None or n >= s.low) and (s.high is None or n <= s.high))
            if not fits:
                continue  # (no number that was said can be its)
            value = {"type": "number", "enum": [int(n) if n == int(n) else n for n in fits]}
        alike.setdefault(json.dumps(value), (value, []))[1].append(s.path)
    changes = [{"type": "object", "required": ["setting", "value"], "properties": {
        "setting": {"type": "string", "enum": paths}, "value": value}} for value, paths in alike.values()]
    # (what is wanted comes first: asked for the changes at once, a small model gave half of them)
    return {"type": "object", "required": ["wants", "changes", "note"], "properties": {
        "wants": {"type": "array", "maxItems": MAX_CHANGES, "items": {"type": "string"}},
        "changes": {"type": "array", "maxItems": MAX_CHANGES if changes else 0,
                    "items": {"anyOf": changes or [{"type": "object"}]}},
        "note": {"type": "string"}}}


SPELLED = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
           "hundred": 100, "half": 50, "quarter": 25, "third": 33, "once": 1, "twice": 2, "both": 2}


# Words that can mean 0 (a small model gives it to settings nobody spoke of).
_NONE = re.compile(r"\b(no|not|none|nothing|never|without|zero|off|\w+n'?t|ignore|skip|remove|forget|whatever|any|away|"
                   r"immediately|instantly|once|directly|straight)\b")


def numbers(sentence: str) -> set[float] | None:
    """Every number ``sentence`` can mean: "1.2m", "two", "half an hour" (30).
    None: it isn't in English, so numbers may be spelled in ways not known."""
    text = sentence.lower()
    found = {0.0} if _NONE.search(text) or not _ENGLISH.search(text) else set()
    for digits, unit in re.findall(r"(\d[\d.,]*)\s*(k|m|mil|million|thousand)?\b", text):
        plain = digits.rstrip(".,")
        for read in {plain.replace(",", ""), plain.replace(".", "").replace(",", ".")}:
            try:
                found.add(float(read) * {"k": 1e3, "thousand": 1e3, "": 1}.get(unit, 1e6))
            except ValueError:
                continue
    words = re.findall(r"[a-z]+", text)
    found |= {float(SPELLED[w]) for w in words if w in SPELLED}
    if not text.isascii():
        return None
    if "quarter of an hour" in text:
        found.add(15.0)
    if re.search(r"\bevery single\b|\beach\b", text):
        found.add(1.0)
    if re.search(r"\b(hour|hourly)", text):
        found |= {60.0} | {n * 60 for n in found} | ({30.0, 90.0} if "half" in words else set())
    if re.search(r"\bminute", text):
        found |= {n * 60 for n in found}  # (for a setting in seconds)
    return found


_COUNT = r"(\d+|" + "|".join(SPELLED) + r"|half an|an?)"
_RANGE = _COUNT + r"(?:\s*(?:-|to|or|and)\s*" + _COUNT + r")?"
_TIME = r"(\d{1,2})(?::(\d\d))?\s*(am|pm|a\.m\.|p\.m\.)?|(noon|midday|midnight)"
_HOURS = re.compile(rf"\b(?:{_TIME})\s*(?:-|to|and|until|till)\s*(?:{_TIME})(?!\s*(?:min|sec|attack|battle|%|\w))")
_PERIOD = re.compile(rf"\b(?:every|each|after(?: every)?)\s+(?:{_RANGE}\s*)?(attack|battle|minute|min|hour|hr)s?\b")
_LASTS = re.compile(rf"\b(?:for|breaks? of|rests? of|rest|pause)\s+(?:about |between |around )?{_RANGE}\s*(minute|min|hour|hr)s?\b"
                    rf"|\b{_RANGE}[\s-]*(minute|min|hour|hr)s?\s+(?:break|rest|pause)")
_FULL = re.compile(r"(?:stop|quit)(?: the bot| playing| farming)? (?:when|once|if|as soon as) (?:the |my )?"
                   r"((?:(?:dark elixir|gold|elixir|dark)(?:,? and |, )?)+)(?: storages?)?(?: is| are) full")
_A_DAY = re.compile(r"(?:do |make |i want |play )?(between |around |about )?"
                    r"(\d+)(?:\s*(?:-|to|and)\s*(\d+))? attacks (?:a|per|each|every) day")
_ORDERS = (  # (a whole part of the sentence, nothing more: "stop attacking at night" is not one of them)
    (r"(?:stop|no|no more|don't|do not) attack(?:s|ing)?(?: bases)?(?: for now)?", {"search.maintain_only": False}),
    (r"(?:just|only) (?:look after|take care of|mind) (?:the|my) village", {"search.maintain_only": False}),
    (r"(?:switch between|play|farm|do|alternate between) (?:both|the two|my two)(?: of my| my)? villages(?: automatically)?",
     {"bot.mode": "auto"}),
    (r"(?:do|make|play|use) (?:all |both )?(?:of )?(?:my |the )?(?:clan )?wars?(?: attacks?)?", {"war.enabled": True}),
)
# The settings a rule answers for together: what the model says of the rest of them is dropped.
_BREAKS = ("schedule.breaks", "schedule.break_")


def _count(said: str | None) -> float:
    said = said or "a"
    return float(said) if said.isdigit() else {"a": 1.0, "an": 1.0, "half an": 0.5}.get(said) or float(SPELLED[said])


def _clock(hour: str | None, half: str | None, word: str | None, other_half: str | None) -> int | None:
    """An hour of the day ("6", "pm": 18), None if there is no such one."""
    if word:
        return 0 if word == "midnight" else 12
    n, half = int(hour or 0), (half or other_half or "")[:1]
    if half and not 1 <= n <= 12:
        return None
    return n % 12 + 12 * (half == "p") if half else n if n <= 24 else None


def _play_hours(text: str) -> list[int] | None:
    """The hours of "between 6pm and 11pm" (or all but them, when it says not then)."""
    m = _HOURS.search(text)
    if not m:
        return None
    h1, m1, half1, word1, h2, m2, half2, word2 = m.groups()
    if not (half1 or half2 or m1 or m2 or word1 or word2):
        return None  # ("between 5 and 10": of what?)
    start, end = _clock(h1, half1, word1, half2), _clock(h2, half2, word2, half1)
    if half2 and not half1 and h1 and h2 and start is not None and end is not None and int(h1) % 12 > int(h2) % 12:
        start = (start + 12) % 24  # ("9 to 5pm" begins in the morning)
    if start is None or end is None or start % 24 == end % 24:
        return None
    if int(m2 or 0):
        end += 1  # (until 11:30: that hour too)
    hours = {h % 24 for h in range(start, end if end > start else end + 24)}
    if re.search(r"\b(not|don't|never|except|sleep|offline|stop|pause|rest|off)\b", text[:m.start()]):
        hours = set(range(24)) - hours
    return sorted(hours)


def _breaks(text: str) -> dict[str, Any] | None:
    """The settings of "rest 5 to 15 minutes after every 20 attacks"."""
    if not re.search(r"\b(breaks?|rest|pause)\b", text) or re.search(r"\b(no|not|don't|never|without|stop)\b", text):
        return None
    minutes = lambda n, unit: _count(n) * (60 if unit.startswith("h") else 1)  # noqa: E731
    every = _PERIOD.search(text)
    lasts = _LASTS.search(text[:every.start()] + " " + text[every.end():] if every else text)
    if not every:
        return None
    found: dict[str, Any] = {"schedule.breaks": True}
    low, high, unit = every.groups()
    timed = unit[0] in "mh"
    found["schedule.break_by"] = "minutes" if timed else "attacks"
    pairs = [("break_play" if timed else "break_every", low, high or low, unit if timed else "min")]
    if lasts:
        low, high, unit = lasts.groups()[:3] if lasts.group(3) else lasts.groups()[3:]
        pairs.append(("break_minutes", low, high or low, unit))
    for name, low, high, unit in pairs:
        ends = sorted((minutes(low, unit), minutes(high, unit)))
        found |= {f"schedule.{name}_{end}": int(n) for end, n in zip(("min", "max"), ends)}
    return found


def _plain(sentence: str) -> str:
    """``sentence`` in small letters, with the apostrophes players leave out ("dont play at 1am" is not "play")."""
    text = " ".join(sentence.lower().replace("\u2019", "'").split())
    text = re.sub(r"\b(do|does|did|is|are|was|should|would|could|ca|wo)nt\b", r"\1n't", text)
    text = re.sub(r"\b(?:an |one )?hour and a half\b", "90 minutes", text)
    return re.sub(r"\b(\d+|two|three|four) and a half hours\b",
                  lambda m: f"{int(float(SPELLED.get(m[1], 0) or m[1]) * 60 + 30)} minutes", text)


def _parts(sentence: str) -> list[str]:
    """The things ``sentence`` asks for, each on its own ("5 and 10" and "gold and elixir" stay together)."""
    cut = re.split(r"[,;]| but | then | and (?!(?:\d|gold|elixir|dark|noon|midnight)\b|\d)", _plain(sentence))
    parts: list[str] = []
    for part in (re.sub(r"^(?:please|and|but|then|i want you to|i want to|can you)\s+|\s+please$", "", p.strip(" .!"))
                 for p in cut):
        if parts and part and not _words(part):
            parts[-1] += f", {part}"  # ("..., not all of them": says something of what is before it)
        elif part:
            parts.append(part)
    return parts


def _sure_part(part: str) -> dict[str, Any] | None:
    """What one of :func:`_parts` asks for, None when it takes the model."""
    for said, does in _ORDERS:
        if re.fullmatch(said, part):
            return does
    if full := _FULL.fullmatch(part):
        said = full.group(1).replace("dark elixir", "dark")
        return {"bot.stop_when_full": [r for r in ("gold", "elixir", "dark") if r in said]}
    if breaks := _breaks(part):
        return breaks
    if a_day := _A_DAY.fullmatch(part):
        low, high = int(a_day[2]), int(a_day[3] or a_day[2])
        return {"schedule.daily_attacks_min": min(low, high), "schedule.daily_attacks_max": max(low, high)}
    if re.search(r"\b(play|farm|run|active|online|sleep|offline)\b", part) and (hours := _play_hours(part)) is not None:
        return {"schedule.enabled": True, "schedule.active_hours": hours}
    return None


def sure(sentence: str) -> tuple[dict[str, Any], bool]:
    """What ``sentence`` asks for that needs no model (settings as the model
    would give them), and whether that is all of it."""
    each = [_sure_part(part) for part in _parts(sentence)]
    found: dict[str, Any] = {}
    for does in filter(None, each):
        found |= does
    return found, bool(found) and None not in each


def left_over(sentence: str, out: Proposal, settings: list[Setting] = ()) -> list[str]:
    """What of ``sentence`` its answer seems to have missed, to ask about once more."""
    found = [f"{r} was refused" for r in out.refused]
    used = {float(n) for v in out.values.values() for n in re.findall(r"\d+(?:\.\d+)?", str(v).replace(",", ""))}
    for said in re.findall(r"\d[\d.,]*\s*(?:k|m|mil|million|thousand|am|pm)?\b", sentence.lower()):
        if not said.strip().endswith(("am", "pm")) and not ((numbers(said) or set()) - {0.0}) & used:
            if not any(n * 60 in used for n in numbers(said) or ()):
                found.append(f"nothing was set to {said.strip()}")
    if not found and out.values and not out.changes:
        now = {s.path: s for s in settings}
        found += [f"{p} is {json.dumps(s.told(v))} already, so that changes nothing" for p, v in out.values.items()
                  if (s := now.get(p)) is not None and s.kind == "bool"]
    if not found and not out.values:
        found.append("nothing was changed")
    return found  # (never "is that all?": a small model then makes something up)


def _ranges(sentence: str) -> dict[float, float]:
    """The ranges said, "8 to 12" and "between 50 and 80": the low end, and its high one."""
    found = {}
    for low, high in re.findall(r"(\d[\d.,]*\s*(?:k|m|mil)?)\s*(?:-|to|and)\s*(\d[\d.,]*\s*(?:k|m|mil)?)\b", sentence.lower()):
        a, b = max(numbers(low) or {0.0}), max(numbers(high) or {0.0})
        if 0 < a < b:
            found[a] = b
    return found


def complete(out: Proposal, settings: list[Setting], sentence: str = "") -> None:
    """What goes with the changes without saying: the other end of a range
    (the one ``sentence`` gives), and the switch they do nothing without."""
    by_path = {s.path: s for s in settings if allowed(s.path)}
    ranges = _ranges(sentence)
    for path, value in list(out.values.items()):
        if path[-4:] not in ("_min", "_max") or path[:-4] + "_min" not in by_path or path[:-4] + "_max" not in by_path:
            continue
        ends = next(((a, b) for a, b in ranges.items() if float(str(value).replace(",", "")) in (a, b)), None)
        for end, n in zip(("_min", "_max"), ends or ()):
            twin = by_path[path[:-4] + end]
            out.values[twin.path] = shown = _value(twin, int(n))
            out.changes.pop(twin.path, None)
            if shown != _same(twin):
                out.changes[twin.path] = shown
    for path, value in list(out.changes.items()):
        for end, other in (("_min", "_max"), ("_max", "_min")):
            twin = by_path.get(path[:-4] + other) if path.endswith(end) else None
            if twin is None or twin.path in out.changes:
                continue
            low, high = (value, twin.current) if end == "_min" else (twin.current, value)
            try:
                crossed = float(str(low).replace(",", "")) > float(str(high).replace(",", ""))
            except ValueError:
                continue
            if (crossed or twin.path not in out.values) and _same(twin) != value:
                out.changes[twin.path] = value  # (one number said: the range is that number)
    # (minutes of play mean nothing while breaks come after attacks, nor a wait while another device's game is taken)
    for path, chooser, wanted in (("schedule.break_play_min", "schedule.break_by", "minutes"),
                                  ("schedule.break_every_min", "schedule.break_by", "attacks"),
                                  ("bot.other_device_wait", "bot.other_device", "wait")):
        kind = by_path.get(chooser)
        if path in out.values and kind is not None and chooser not in out.values and kind.current != wanted:
            out.changes[chooser] = wanted
    for path, value in list(out.changes.items()):
        needs, seen = by_path[path].needs if path in by_path else "", set()
        while needs and needs in by_path and needs not in seen and value is not False:
            seen.add(needs)
            if needs not in out.changes and not by_path[needs].current:
                out.changes[needs] = True
            needs = by_path[needs].needs


def prompt(settings: list[Setting]) -> str:
    """The settings for the model, one a line. A setting's explanation only
    where its title alone doesn't tell it apart (two "Every"s): the list is
    read whole each time it changes, a few seconds per thousand words."""
    offered = [s for s in settings if allowed(s.path)]
    seen: dict[str, int] = {}
    for s in offered:
        seen[s.title] = seen.get(s.title, 0) + 1
    return "Settings:\n" + "\n".join(line(s if seen[s.title] > 1 else replace(s, help=""))
                                     for s in offered)


def label(s: Setting, settings: list[Setting]) -> str:
    """A setting's name for the player: its title, which of a pair it is,
    and its explanation where the title is shared ("Every (lowest): Minutes
    of play")."""
    name = _titled(s)
    if s.help and sum(o.title == s.title for o in settings) > 1:
        name += f" - {s.help}"
    return name


def _value(s: Setting, value: Any) -> Any:
    """The model's value as the window shows it, checked; ValueError if
    it can't be one."""
    if s.kind == "text":
        if not s.choices or str(value) not in s.choices:
            raise ValueError(f"not one of its choices ({', '.join(s.choices or ())})")
        return str(value)
    if s.kind == "bool":
        if isinstance(value, str) and value.strip().lower() in ("true", "false", "on", "off"):
            value = value.strip().lower() in ("true", "on")
        if not isinstance(value, bool):
            raise ValueError("not on or off")
        return value
    if s.kind in ("hours", "sides", "resources"):
        if not isinstance(value, list):
            raise ValueError("not a list")
        if s.choices and any(str(v) not in s.choices for v in value):
            raise ValueError(f"only {', '.join(s.choices)}")
        _parse(BY_PATH[s.path], value)
        return [int(v) for v in value] if s.kind == "hours" else [str(v) for v in value]
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("not a number")
    parsed = _parse(BY_PATH[s.path], value if s.kind == "amount" else str(value))  # (its range)
    return f"{parsed:,}" if s.kind == "amount" else str(value)


def _known(out: Proposal, found: dict[str, Any], settings: list[Setting], sentence: str = "") -> Proposal:
    """``out`` with what :func:`sure` ``found`` in place of what the model said of it."""
    if "schedule.breaks" in found:
        for path in [p for p in out.values if p.startswith(_BREAKS)]:
            out.values.pop(path)
            out.changes.pop(path, None)
    for s in settings:
        if s.path in found and allowed(s.path):
            try:
                shown = s.told(_value(s, found[s.path]))
            except (ValueError, TypeError) as exc:
                out.refused.append(f"{s.title}: {found[s.path]!r} {exc}")
                continue
            out.values[s.path] = shown
            out.changes.pop(s.path, None)
            if shown != _same(s):
                out.changes[s.path] = shown
    complete(out, settings, sentence)
    return out


def read_answer(text: str, settings: list[Setting], sentence: str = "") -> Proposal:
    """The model's answer, checked against the settings offered and the
    numbers of the ``sentence`` it answers ("": not checked)."""
    data = ai.json_object(text)
    if data is None:
        raise ai.AIError("The model's answer wasn't understood: try saying it another way")
    by_path = {s.path: s for s in settings if allowed(s.path)}
    out = Proposal(note=str(data.get("note") or "").strip())
    known = _offered(sentence) if sentence else None
    changes = data.get("changes") or []
    if isinstance(changes, dict):  # ({"search.min_gold": 600000}: taken too)
        changes = [{"setting": k, "value": v} for k, v in changes.items()]
    for change in changes[:MAX_CHANGES] if isinstance(changes, list) else []:
        if not isinstance(change, dict):
            continue
        path, value = str(change.get("setting", "")), change.get("value")
        s = by_path.get(path)
        if s is None:
            out.refused.append(f"{path}: not a setting that can be changed this way")
            continue
        try:
            shown = s.told(_value(s, value))
            if known is not None and s.kind in ("amount", "int", "float", "percent") and not s.choices:
                if float(str(shown).replace(",", "")) not in known:
                    raise ValueError("isn't a number you gave")
        except (ValueError, TypeError) as exc:
            out.refused.append(f"{s.title}: {value!r} {exc}")
            continue
        out.values[path] = shown
        if shown != _same(s):
            out.changes[path] = shown
    return _known(out, sure(sentence)[0], settings, sentence)


def _same(s: Setting) -> Any:
    """The current value as :func:`_value` gives a new one (an unchanged one isn't proposed)."""
    try:
        return _value(s, s.current)
    except (ValueError, TypeError):
        return object()


def ask(base: str, model: str, sentence: str, settings: list[Setting]) -> Proposal:
    """What the model would change for ``sentence`` (checked, not applied)."""
    if QUESTION.match(sentence):
        return Proposal(note="That's a question: this only changes settings. \"What went wrong?\" explains "
                             "the log.")
    found, all_of_it = sure(sentence)
    if all_of_it:
        return _known(Proposal(), found, settings)
    model = ai.pick_model(base, model)
    log.info("Asking %s (Ollama) to change the settings: %s", model, sentence)
    parts = _parts(sentence) or [sentence]
    changes: dict[str, Any] = {}
    notes, failed = [], None
    for part in [p for p in parts if _sure_part(p) is None][:MOST_PARTS]:
        try:
            data = _ask_part(base, model, sentence, part if len(parts) > 1 else "", settings)
        except ai.AIError as exc:
            failed = exc
            continue
        for change in data["changes"]:
            changes.setdefault(str(change.get("setting", "")), change.get("value"))
        notes.append(str(data.get("note") or "").strip())
    if failed is not None and not changes:
        raise failed
    extra = unasked([sentence, *parts], list(changes), settings)
    answer = {"changes": [{"setting": k, "value": v} for k, v in changes.items() if k not in extra],
              "note": " ".join(filter(None, notes))}
    out = read_answer(json.dumps(answer), settings, sentence)
    out.refused += [f"{s.title}: doesn't seem to be what you asked for" for s in settings
                    if s.path in extra and s.path not in out.changes]
    return out


MOST_PARTS = 5  # asked about one after another


def _ask_part(base: str, model: str, sentence: str, part: str, settings: list[Setting]) -> dict:
    """The model's answer for ``part`` of ``sentence`` ("": all of it), asked
    once more when it seems to have missed something."""
    about = part or sentence
    if "builder" in sentence.lower() and "home" not in about and "builder" not in about:
        about = f"builder base {about}"  # (said once for the whole sentence)
    shown = shortlist(about, settings)
    if part and len(shown) > 2 * SHORTLIST:
        shown = shortlist(sentence, settings)  # (its own words tell nothing)
    question = f"{prompt(shown)}\n\nThe player says: {sentence}"
    if part:
        question += f"\nAnswer now only for this part of it, the rest is done already: {part}"
    fits = sentence.isascii() and len(SYSTEM) + len(question) < 3 * (SHORT_CONTEXT - 700)  # (3 letters a token, at worst)
    limits, context = schema(shown, _offered(sentence)), SHORT_CONTEXT if fits else COMMAND_CONTEXT

    def answer(text: str) -> dict:
        said = ai.json_object(ai.chat(base, model, [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
                                      ANSWER_TIMEOUT, json_answer=limits, context=context, temperature=0.0))
        if said is None:
            raise ai.AIError("The model's answer wasn't understood: try saying it another way")
        changes = said.get("changes") or []
        if isinstance(changes, dict):  # ({"search.min_gold": 600000}: taken too)
            changes = [{"setting": k, "value": v} for k, v in changes.items()]
        return {**said, "changes": [c for c in changes if isinstance(c, dict)] if isinstance(changes, list) else []}

    first = answer(question)
    missed = left_over(about, read_answer(json.dumps(first), shown, about), shown)
    if not missed:
        return first
    log.info("Asking once more: %s", "; ".join(missed))
    try:
        again = answer(f"{question}\n(An answer before this one missed something: {'; '.join(missed)}.)")
    except ai.AIError as exc:
        log.info("No second answer (%s): the first is kept", exc)
        return first
    return again if len(left_over(about, read_answer(json.dumps(again), shown, about), shown)) < len(missed) else first


def _offered(sentence: str) -> set[float] | None:
    """The numbers a setting may be given for ``sentence`` (None: any, when it asks for "as fast as possible")."""
    if re.search(r"\bas possible\b|\bmax(imum)?\b|\bfull(est)?\b|\bfast|\bslow", sentence.lower()):
        return None
    return numbers(sentence)
