"""When a battle ends, and its result screen."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import TYPE_CHECKING

from farmbot import hud
from farmbot import armybar, human, result
from farmbot.config import Config
from farmbot.game import Game, Stopped, T
from farmbot.tasks.search import Loot, loot_value, read_loot

if TYPE_CHECKING:
    import numpy as np

    from farmbot.text import Font

log = logging.getLogger("farmbot.tasks.attack")  # (its lines keep the name they had in attack.py)

LEAGUE_TAPS = 12  # league bonus farming: taps in one go, at least (fewer looks at the card between)
DAMAGE_FONT = "fonts/capital"  # the Overall Damage's digits: the same white outlined ones as the Capital map's %


def league_settings(cfg: Config) -> Config:
    """The settings a league bonus battle is fought with: everything down at
    once, as fast as it goes, round the whole base (heroes too, their
    abilities straight away, the Earthquakes anywhere); no waves, walks,
    funnels or waits that only pay off in a long battle. The battle is left
    on the Overall Damage (see :func:`finish_battle`), not the loot."""
    a = cfg.attack
    fast = replace(a, placement="spread", pair_sides=False, waves=1, troop_speed=9, wave_speed=9, hero_walk="off",
                   funnel="off", quake_aim="spots", spell_placement="spread", hero_ability_delay=0.0, ability_health=0.0,
                   taps_per_batch=max(a.taps_per_batch, LEAGUE_TAPS),
                   end_at_loot_share=0.0,  # (the bonus wants the damage: not left once most of the loot is in)
                   end_at_damage=0.0, end_at_stars=0)  # (nor before its damage, at a lower one or a star)
    return replace(cfg, attack=fast)


def damage_font(game: Game) -> Font | None:
    """The Overall Damage's digits, or None without them."""
    try:
        return game.vision.font(DAMAGE_FONT)
    except (FileNotFoundError, ValueError, AttributeError):
        return None


def loot_left(game: Game, cfg: Config) -> Loot | None:
    """The base's loot still to take, read off the battle screen, or None."""
    return read_loot(game, cfg.regions)


def taken_share(target: Loot, left: Loot, cfg: Config) -> float:
    """Share of the base's reported loot already taken (0-1)."""
    # A base can't hold more of a kind than scouting saw: more read in battle is a misread there or
    # here (30 Nov: dark read 0 scouting, then some in battle, worth 100 each: "took -47%").
    left = Loot(*(min(getattr(left, k), getattr(target, k)) for k in ("gold", "elixir", "dark")))
    total = loot_value(target, cfg.search)
    return 1.0 - loot_value(left, cfg.search) / total if total > 0 else 0.0


def storages_filled(target: Loot, left: Loot, room: dict[str, int]) -> bool:
    """Whether the loot taken (``target``, what scouting reported, less
    what's ``left``) fills the ``room`` left in every storage that counts."""
    return bool(room) and all(getattr(target, k) - getattr(left, k) >= space for k, space in room.items())


def dark_only(loot: Loot) -> Loot:
    """``loot``'s dark elixir alone: what a dark elixir run goes by."""
    return replace(loot, gold=0, elixir=0)


DARK_NO_LOOT = 30.0  # s without dark elixir before a dark elixir run is left, at least: it comes in lots far apart
# (live, 22 Dec: 17 s without any, then 9,400 at once)
GONE_LOOKS = 3  # looks in a row with the dark elixir at 0 that mean all of it is taken


class DarkReadings:
    """The loot left in a dark elixir run's battle, look by look.

    One number cut off (4000 read as 300) would end the battle, or hide
    every right reading after it. So a drop of the dark elixir waits for the
    next look that reads it: lower than before too, it's taken, at the
    higher of the two; back up, it's dropped. ``read_loot`` gives 0 for a
    number it can't make out and for one that isn't there any more: after a
    good reading, ``GONE_LOOKS`` of them in a row are taken for the latter."""

    def __init__(self) -> None:
        self.moved = False  # whether the last look showed loot coming in (of the kind that counts by then)
        self._loot: Loot | None = None  # the least of each kind, the dark elixir as confirmed (0: not yet)
        self._waiting = 0  # a lower dark elixir reading, not confirmed yet
        self._zeros = 0  # looks in a row with it at 0
        self._fell = False

    @property
    def gone(self) -> bool:
        """Whether all the dark elixir is taken."""
        return self._zeros >= GONE_LOOKS

    @property
    def came(self) -> bool:
        """Whether the army has brought any dark elixir."""
        return self._fell or self.gone

    @property
    def read(self) -> bool:
        """Whether the dark elixir is known (else it's 0 in ``loot``)."""
        return self._loot is not None and self._loot.dark > 0

    @property
    def loot(self) -> Loot | None:
        """The loot left, as far as it's sure; None before any was read."""
        return replace(self._loot, dark=0) if self._loot and self.gone else self._loot

    def look(self, loot: Loot | None) -> None:
        """Takes in what a look read (None: gold or elixir unread, which says nothing)."""
        self.moved = False
        if loot is None:
            return
        before, came = self._loot or Loot(loot.gold + 1, loot.elixir, 0), self.came
        # (each kind by itself: gold misread doesn't hide the dark elixir)
        self._loot = Loot(min(loot.gold, before.gold), min(loot.elixir, before.elixir),
                          self._confirmed(loot.dark, before.dark))
        fell = self._loot.dark < before.dark
        self._fell = self._fell or fell
        other = (self._loot.gold, self._loot.elixir) != (before.gold, before.elixir)
        self.moved = fell or self._zeros == GONE_LOOKS or (other and not came)

    def _confirmed(self, now: int, good: int) -> int:
        """The dark elixir left with ``now`` read after ``good`` (0: none yet)."""
        waiting, self._waiting = self._waiting, 0
        if not now:
            self._zeros += 1 if good or waiting else 0
            return waiting or good
        self._zeros = 0
        if good and now >= good:
            return good
        if waiting and now >= waiting:
            return now
        self._waiting = now  # (falling at every look, each one confirms the one before)
        return waiting or good


STAR_DAMAGE = 50  # % damage that earns the first star
STAR_NEAR = 30  # stay_for_star: a battle with less damage than this isn't stayed in for it...
STAR_RISING = 10.0  # ...nor once the damage hasn't gone up for this many s (the army is stuck, or gone)...
STAR_STAY = 40.0  # ...nor for longer than this in all (the bonus is worth about 55 s of farming, 25 Dec)
STAR_JUMP = 30  # an Overall Damage reading this many points above the last one is a misread


class StarStay:
    """stay_for_star: whether a farming battle the loot rules would end is
    about to earn its first star, by its Overall Damage, look by look."""

    def __init__(self, font: Font | None) -> None:
        self.font = font
        self.damage = -1  # the highest read
        self.starred = False
        self._rose_at = 0.0
        self._since: float | None = None  # when it was first stayed in for the star

    def look(self, screen: np.ndarray, now: float) -> None:
        """Takes in what the battle screen shows at ``now``."""
        if self.starred:
            return
        damage = result.overall_damage(screen, self.font) if self.font is not None else None
        if damage is not None and damage > self.damage and (self.damage < 0 or damage - self.damage <= STAR_JUMP):
            self.damage, self._rose_at = damage, now
        self.starred = bool(result.battle_stars(screen)) or self.damage >= STAR_DAMAGE  # (or the Town Hall's)

    def stay(self, now: float) -> bool:
        """Whether to stay in the battle for the star, asked when it would be ended."""
        if self.starred or self.damage < STAR_NEAR or now - self._rose_at > STAR_RISING:
            return False
        if self._since is None:
            self._since = now
            log.info("Staying for the first star: %d%% damage and going up (the loot alone would end the battle here)",
                     self.damage)
        return now - self._since < STAR_STAY


END_SETTINGS = "Attacking → When to end the battle"  # where the rules that end a battle are set, for the log


def end_reason(acfg, *, bonus: bool = False, at_end_damage: bool = False, at_stars: bool = False,
               full: bool = False, enough: bool = False, stalled: bool = False, damage: int | None = None,
               stars: int | None = None, share: float = 0.0, no_loot: float = 0.0, league_damage: bool = False,
               elapsed: float = 0.0, dark: bool = False,
               leave: bool = False) -> tuple[str, tuple[tuple[str, str], ...]]:
    """Why a battle is being ended, for the log: what happened and the
    setting that asked for it (where it is), so a player whose battles end
    sooner than they expect can see which rule did it and change it.
    With it, the settings named, as (title as written, config path): the
    window makes each title a link to its setting (:func:`diag.links`).
    ``dark``: only the dark elixir counted (a dark elixir run). ``leave``: its
    Lightning is down, and the army isn't to go in."""
    where = END_SETTINGS
    if leave:
        return ("the Lightning on the drills is done (Attacking → Leave after the drills; turn it off "
                "to send the army in too)", (("Leave after the drills", "attack.dark_leave"),))
    if bonus:
        return ("%d%% damage, the league bonus is paid in full (%s → League bonus farming, Leave at this damage: "
                "%d%%)" % (damage, where, round(acfg.league_bonus_damage * 100)),
                (("League bonus farming", "attack.league_bonus"),
                 ("Leave at this damage", "attack.league_bonus_damage")))
    if at_end_damage:
        return ("%d%% damage reached (%s → End at this damage: %d%%; 0 turns it off)"
                % (damage, where, round(acfg.end_at_damage * 100)), (("End at this damage", "attack.end_at_damage"),))
    if at_stars:
        return ("%d star%s earned (%s → End at this many stars: %d; 0 turns it off)"
                % (stars, "" if stars == 1 else "s", where, acfg.end_at_stars),
                (("End at this many stars", "attack.end_at_stars"),))
    if full:
        what = "dark elixir storage is" if dark else "storages are"
        return ("the %s full (%s → End when storages are full; turn it off to keep attacking)" % (what, where),
                (("End when storages are full", "attack.end_when_full"),))
    if enough:
        what = "dark elixir" if dark else "loot"
        return ("%d%% of the base's %s taken (%s → Leave once this much loot is taken: "
                "%d%%; 0 turns it off)" % (share * 100, what, where, round(acfg.end_at_loot_share * 100)),
                (("Leave once this much loot is taken", "attack.end_at_loot_share"),))
    if stalled:
        what = ("no loot or damage gained" if league_damage else "no dark elixir gained" if dark
                else "no loot gained")
        varied = "" if round(no_loot) == round(acfg.no_loot_seconds) else ", varied a little each battle"
        if dark and no_loot == DARK_NO_LOOT:
            varied = ", but at least %ds once dark elixir comes in" % DARK_NO_LOOT
        return ("%s for %ds (%s → Leave when the loot stops, with Leave after no loot for: %ds%s; "
                "raise it to stay longer, or turn Leave when the loot stops off)"
                % (what, no_loot, where, acfg.no_loot_seconds, varied),
                (("Leave when the loot stops", "attack.end_when_no_loot"), ("Leave after no loot for", "attack.no_loot_seconds")))
    return "the bot's time limit for a battle (%ds) ran out" % elapsed, ()


def battle_hud(game: Game) -> tuple[float, int]:
    """The UI scale and the HUD's inset, for what's read off a battle's corner (``result``)."""
    return game.ui_scale or 1.0, hud.inset(game, measure_now=False)
STILL_ON_LOOKS = 10  # looks (a second apart) for the battle after an error in it


def _still_on(game: Game) -> bool:
    """Whether the battle is still going after an error in it, looked for a
    few seconds: a screenshot may fail, or a popup cover its End Battle."""
    for look in range(STILL_ON_LOOKS):
        if look:
            game.wait(1.0, exact=True)
        try:
            game.refresh()
            if game.find(T.END_BATTLE):
                return True
            if game.find(T.RETURN_HOME):
                return False
        except Stopped:
            raise
        except Exception as e:  # noqa: BLE001 (looked at again)
            log.debug("Couldn't look at the battle: %s", e)
    return False


def battle_over(game: Game, cfg: Config) -> bool:
    """The battle ended while the army was still going out: the screen last
    looked at shows Return Home, and no card to send from."""
    return bool(game.has(T.RETURN_HOME) and game.find(T.RETURN_HOME)
                and not armybar.find_cards(game._current(), cfg.bar))


def _gone(game: Game) -> bool:
    """Return Home went away within a few seconds of a tap."""
    deadline = game.clock() + 4
    while game.clock() < deadline:
        game.wait(0.5, exact=True)
        game.refresh()
        if not game.find(T.RETURN_HOME):
            return True
    return False


RESULT_READS = 6  # tries at a steady reading of the stars and damage (they count up)


def _steady_result(game: Game, font, shift: result.Shift, fresh: bool) -> result.Result | None:
    """A reading of the stars and damage (``shift`` off their usual spots)
    once two in a row agree; the last one if they never do."""
    last = object()
    for attempt in range(RESULT_READS):
        if attempt or not fresh:
            if attempt:
                game.wait(0.6, exact=True)
            game.refresh()
        now = result.read(game.screen, font, shift)
        if now == last and (now is None or now.damage is not None):
            return now
        last = now
    return last if isinstance(last, result.Result) else None


def read_result(game: Game, war: bool = False) -> result.Result | None:
    """The battle's stars and Total damage off its result screen, once two
    readings agree (kept in ``game.last_result``); None if not read. If the
    usual spots don't read (a war's "New Best" banner pushes the stars down;
    an update can move them), they're read again where the "Total damage:"
    label is. ``war``: a clan war battle's result screen."""
    try:
        font = game.vision.font(T.LOOT_FONT)
    except Exception:  # noqa: BLE001 (no font: the stars alone)
        font = None
    found = _steady_result(game, font, (0, result.WAR_DROP if war else 0), fresh=True)
    if found is None or (font is not None and found.damage is None):
        shift = result.anchor(game.screen)
        if result.moved(shift):
            again = _steady_result(game, font, shift, fresh=False)
            if again is not None and (found is None or again.damage is not None):
                log.info("Result read %d px across, %d px down from its usual place (by its \"Total damage\" label)",
                         *shift)
                found = again
    game.last_result = found
    if found is not None:
        log.info("Result: %d star%s, %s damage", found.stars, "" if found.stars == 1 else "s",
                 "?" if found.damage is None else f"{found.damage}%")
    return found


def look_at_result(game: Game) -> None:
    """A look at the stars and loot before going home ("Look at the
    result"), in either village."""
    seconds = human.result_look(game.rng) if game.uses("result_pause") else 0.0
    game.note("result_pause", human.result_extra(), seconds)
    if seconds:
        game.wait(seconds, exact=True)


def _not_more(loot: Loot, before: Loot) -> bool:
    return loot.gold <= before.gold and loot.elixir <= before.elixir and loot.dark <= before.dark
