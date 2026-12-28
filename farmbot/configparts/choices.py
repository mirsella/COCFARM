"""What a setting may be: its choices, ranges, and the form of names and addresses."""

from __future__ import annotations

import re

SIDES = ("nw", "ne", "sw", "se")
EMULATORS = ("bluestacks", "ldplayer", "mumu")  # device.mode values COCFARM finds, sets up and starts by itself

COMMANDERS = ("off", "suggest", "plan", "full")  # ai.commander
COMMANDER_BY = ("scorer", "ollama")  # ai.commander_by

OTHER_DEVICE = ("reload", "wait", "pause")  # bot.other_device: what to do when you play elsewhere

WALL_RESOURCES = ("gold", "elixir", "both")
UPGRADE_FIRST = ("defense", "resource", "army", "none")
# "walls": where the walls take their turn (they have their own settings: walls.*, builder.walls*).
# "equipment": hero equipment (ore, at once). An older file without it gets it last.
UPGRADE_ORDER = ("pets", "hero", "research", "equipment", "building", "walls")
BUILDER_UPGRADE_ORDER = ("research", "hero", "building", "walls")
MODES = ("home", "builder", "auto")  # auto: one village until its storages are full, then the other
THEMES = ("auto", "light", "dark")
BREAK_BY = ("attacks", "minutes")  # what schedule.breaks come after
# Settings set as a range, "<name>_min" to "<name>_max": the first never more than the second.
RANGES = ("schedule.break_every", "schedule.break_minutes", "schedule.break_play", "clan.donate_every",
          "bot.collect_minutes", "builder.cart_every")
BUILDER_CORNERS = ("auto", "left", "top", "right")
BUILDER_HEROES = ("any", "machine", "copter")
SPELL_PLACEMENTS = ("together", "spread")
LIGHTNING_TARGETS = ("auto", "strongest", "air_defense", "air_sweeper", "wizard_tower", "monolith", "eagle_artillery",
                     "inferno_tower", "scattershot", "revenge_tower", "super_wizard_tower", "multi_gear_tower",
                     "firespitter")
MOST_DARK_LIGHTNING = 8  # on one drill, at most (attack.dark_lightning)
TROOP_PLACEMENTS = ("spread", "loot", "layout")
SPELL_CHOICES = ("auto", "bat", "earthquake", "all")
QUAKE_SPELLS = ("auto", "earthquake", "all")  # the choices that cast Earthquakes
SPELL_SPOTS = ("middle", "random")
HERO_WALKS = ("off", "queen", "champion")
REWARD_PICKS = ("left", "middle", "right", "recommended")
WALK_FOXES = {"off": 0.0, "1-4": 3.0, "5-9": 3.5, "10": 4.0}  # the Spirit Fox's level: s it hides her each time
QUAKE_AIMS = ("path", "spots", "ring")
PUSH_LEADS = ("quakes", "heroes")
HERO_SIDES = ("round", "troops")
TOTEM_TIMINGS = ("after", "before")
WARDEN_MODES = ("auto", "ground", "air", "off")
HEROES = ("king", "queen", "warden", "champion", "prince", "duke")  # the home village's, in the bar's order
FUNNELS = ("troops", "heroes", "off")
STAR_FOCUS = ("side", "corner", "spread")
WAR_TARGETS = ("mirror", "bottom", "gain")
WAR_STRATEGIES = ("off", "auto")  # or an attack setup's name
SETUP_NAME_MOST = 40  # (setups.MAX_NAME)
DISTRICT_ORDERS = ("destroyed", "stars")

RESOURCES = ("gold", "elixir", "dark")

PACKAGE_RE = re.compile(r"[A-Za-z]\w*(\.\w+)+")
SERIAL_RE = re.compile(r"[A-Za-z0-9._:-]*")  # (blank: the one found)
REPO_RE = re.compile(r"[\w.-]+/[\w.-]+")
# A Discord webhook, also posting into a forum thread (?thread_id=...) or
# in Slack's or GitHub's format (/slack, /github).
WEBHOOK_RE = re.compile(r"https://(ptb\.|canary\.)?discord(app)?\.com/api/webhooks/\d+/[\w-]+"
                        r"(/(slack|github))?(\?[\w=&%-]*)?")
TELEGRAM_TOKEN_RE = re.compile(r"\d+:[\w-]+")


def web_address(text: str) -> bool:
    """True for an http(s) address, its http:// left out or not (localhost:11434)."""
    from urllib.parse import urlparse

    text = text.strip()
    try:
        parsed = urlparse(text if "://" in text else "http://" + text)
        parsed.port  # (raises on a port that isn't a number)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


OBSTACLE_KINDS = ("remove_trees", "remove_bushes", "remove_trunks", "remove_mushrooms",
                  "remove_stones", "remove_gem_boxes")
