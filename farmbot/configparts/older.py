"""Settings files from older versions: what was removed, and what moves to its new form."""

from __future__ import annotations

from typing import TYPE_CHECKING

from farmbot.castle import PRESETS
from farmbot.configparts.choices import BUILDER_UPGRADE_ORDER, UPGRADE_ORDER

if TYPE_CHECKING:
    from farmbot.config import AttackConfig, ClanConfig, Config, RegionsConfig

# Settings that existed once and were removed (the game dropped Quick Train;
# dead-base search is out for now; Clan Castle troops come with the siege machine): older farmbot.toml files may still have
# them, so they're skipped quietly.
REMOVED_SETTINGS = {"bot.mobile_learning",  # nothing is tried out on the phone any more: what wins is played
                    "web.token",  # a password in the address: it's a PIN now, set or not (webauth.py)
                    "redline.reveal_tap",  # never used: inside a base, grass by buildings can take a troop
                    "profiles.switch_when_full",  # one switch for every farm now: instances.switching()
                    # Every emulator is set to farmbot.standard: the display, cores and memory aren't choices.
                    "device.set_display", "device.display_width", "device.display_height", "device.display_dpi",
                    "device.set_resources", "device.cpus", "device.memory",
                    "bot.quick_train", "bot.army_recipe", "clan.request_text", "search.dead_base",
                    "search.dead_base_collectors", "attack.use_cc",
                    "search.min_total", "search.dark_weight",
                    "search.min_gold_elixir",  # gold and elixir added up: taken out before 1.16.0
                    # A request is given what fits its room (the window closes when it's full).
                    "clan.max_donations_per_request",
                    # Storages are judged full from what they hold (read in the game), not
                    # the bars' colour; amounts to keep became shares of what they hold.
                    "regions.full_gold", "regions.full_elixir", "regions.full_dark",
                    "search.min_own_gold", "walls.min_gold", "walls.min_elixir", "builder.walls_min_gold",
                    "builder.walls_min_elixir",
                    # Walls: as many as the spare covers, not a set number a round.
                    "walls.max_per_round", "builder.walls_per_round",
                    # Profiles are always on (picked by the account in the game).
                    "profiles.auto",
                    # Walls are always the cheapest (taking the first one shown saved little).
                    "walls.pick",
                    # Recording raids was a tool for working on the raids, not a setting.
                    "capital.record",
                    # The Clan Games' rewards are the player's to pick.
                    "clan_games.rewards"}


# One unit each to donate became lists: older files' choices carry over.
DONATE_MOVED = {"clan.donate_troop": "donate_main", "clan.donate_spell": "donate_spells"}


def _presets_for_new_levels(presets: dict[str, list[str]]) -> dict[str, list[str]]:
    """A Clan Castle level added since the presets were saved gets the level
    below's preset (the default where there's none): missing from a file not
    saved since, or, for Town Hall 19's level 15 (1.9.7), saved empty while
    the level below has one (the window showed it blank and kept it so)."""
    out = {str(level): list(entries) for level, entries in presets.items()}
    for level in sorted(int(k) for k in PRESETS):
        key, below = str(level), out.get(str(level - 1))
        if key not in out:
            out[key] = list(below) if below else list(PRESETS[key])
        elif key in SAVED_BLANK and not out[key] and below:
            out[key] = list(below)
    return out


# Castle levels a version's window saved empty in every file from before them.
SAVED_BLANK = {"15"}


def _siege_out_of_main(clan: ClanConfig) -> None:
    """Siege machines picked among the main troops (before they had their own
    list) move to the siege list; old slugs ("battle_blimp") become names."""
    from farmbot.units import BY_NAME, BY_SLUG

    def is_siege(name: str) -> bool:
        return name in BY_NAME and BY_NAME[name].kind == "siege"

    siege = []
    for name in clan.donate_siege:
        unit = BY_SLUG.get(str(name).strip().lower()) or BY_NAME.get(str(name).strip())
        siege.append(unit.name if unit else name)
    siege += [n for n in clan.donate_main if is_siege(n)]
    clan.donate_main = [n for n in clan.donate_main if not is_siege(n)]
    clan.donate_siege = list(dict.fromkeys(siege))


# Where the starting profile read your resources before 0.6.3: too narrow
# for a number starting with a wide digit ("20 000 000" read as
# 10 000 000). Settings still holding them get the wider ones.
OLD_OWN_REGIONS = {"own_gold": [-195, 25, 130, 32], "own_elixir": [-195, 78, 130, 32],
                   "own_dark": [-160, 130, 95, 32]}
NEW_OWN_REGIONS = {"own_gold": [-215, 25, 150, 32], "own_elixir": [-215, 78, 150, 32],
                   "own_dark": [-180, 130, 115, 32]}


def _widen_own_regions(regions: RegionsConfig) -> None:
    for name, old in OLD_OWN_REGIONS.items():
        if list(getattr(regions, name)) == old:
            setattr(regions, name, list(NEW_OWN_REGIONS[name]))


# Offsets that put troops a tile or more out (before 1.0.1): files still
# holding them get the ones that sit right at the line.
OLD_OFFSETS = {"redline": 12, "zone": 30}


def _closer_offsets(config: Config) -> None:
    for name, old in OLD_OFFSETS.items():
        part = getattr(config, name)
        if part.offset_px == old:
            part.offset_px = type(part).offset_px


def _upgrade_orders(config: Config) -> None:
    """Each kind once, in the order given; any missing (an older file, or a
    hand edit) go after, in the default order. "Heroes first" became a
    place in that order, so builders then go to any kind of building."""
    for obj, name, kinds in ((config.upgrade, "order", UPGRADE_ORDER),
                             (config.builder, "upgrade_order", BUILDER_UPGRADE_ORDER)):
        given = [k for k in dict.fromkeys(getattr(obj, name)) if k in kinds]
        setattr(obj, name, given + [k for k in kinds if k not in given])
    for obj, name in ((config.upgrade, "first"), (config.builder, "upgrade_first")):
        if getattr(obj, name) == "hero":
            setattr(obj, name, "none")


def _two_spell_choices(attack: AttackConfig) -> None:
    """The window offers only Auto and Bat Spells only: settings (or a share
    code) still holding "Bats + quakes" or "All spells" cast them by Auto."""
    if attack.spells in ("earthquake", "all"):
        attack.spells = "auto"
