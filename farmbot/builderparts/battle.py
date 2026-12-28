"""The builder battle around the troops: the opponent found, the base's middle, the stages and the ending."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from farmbot import human, result, text
from farmbot.builderparts.timings import RESULT_TIMEOUT, SEARCH_POLL, SETTLE_POLL, SURRENDER_TIMEOUT, SURRENDER_WAIT
from farmbot.config import BuilderConfig
from farmbot.game import Game, T, view_change, VIEW_STILL

MAP = np.array([(170, 468), (595, 140), (1020, 455), (600, 770)])


SAFE_SIDES, SAFE_TOP, SAFE_ABOVE_BAR = (200, 230), 100, 40


def base_centre(screen: np.ndarray, layout: Layout | None = None) -> tuple[int, int]:
    """Where the enemy buildings are thickest: bright or warm pixels on the
    dull teal ground, inside the map."""
    hsv = cv2.cvtColor(screen, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    mask = ((v > 150) | ((s > 120) & ((h < 35) | (h > 130)))).astype(np.uint8) * 255
    inside = np.zeros_like(mask)
    if layout is None or layout.pc:
        cv2.fillPoly(inside, [MAP], 255)
        boost = 650
        window = (121, 91)
    else:  # where the map is isn't known: all of it that holds no buttons
        (left, right), top = SAFE_SIDES, SAFE_TOP
        inside[top:layout.bar_top, left:screen.shape[1] - right] = 255
        boost = layout.bar_top - round(140 * layout.map_scale)
        # About the base's size: with the whole screen looked at, a small window settles on any
        # bright corner of it (torches, a fire), and a corner from there can land on its walls.
        window = (round(457 * layout.map_scale) | 1, round(343 * layout.map_scale) | 1)
    mask &= inside
    mask[boost:] = 0  # the Boost buttons
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    density = cv2.blur(mask.astype(np.float32), window)
    y, x = np.unravel_index(int(np.argmax(density)), density.shape)
    return int(x), int(y)


SEARCH_FOR = 60  # seconds the opponent search may take before it's cancelled and started again


def _opponent_found(game: Game, seconds: float | None = None) -> bool:
    """Whether the battle screen shows within ``seconds`` (SEARCH_FOR)."""
    from farmbot.tasks.village import attack_despite_obstructed_layout

    deadline = game.clock() + (SEARCH_FOR if seconds is None else seconds)
    while True:
        game.refresh()
        if banner(game, T.BB_BATTLE_STARTS) or banner(game, T.BB_BATTLE_ENDS):
            return True
        pressed = attack_despite_obstructed_layout(game)
        if game.clock() >= deadline:
            return False
        if pressed:
            continue
        game.wait(SEARCH_POLL)


def _rhythm_wait(game: Game, seconds: float, shortest: float = 0.85) -> None:
    """Wait about ``seconds``: exactly, or with "Battle rhythm varies" a
    little longer or shorter (never under ``shortest`` of it)."""
    varied = human.pause(game.rng, seconds, game.uses("battle_rhythm"), shortest=shortest)
    game.note("battle_rhythm", human.pause_extra(seconds, shortest=shortest), varied - seconds)
    if varied > 0:
        game.wait(varied, exact=True)


def _later(game: Game, seconds: float) -> float:
    """A battle's timing, ``seconds``: each battle its own, around it, with
    "Battle rhythm varies" (it adds no time: the battle plays on)."""
    return seconds * game.rng.uniform(*TIMING_SPREAD) if game.uses("battle_rhythm") else seconds


TIMING_SPREAD = (0.8, 1.25)
BANNER_THRESHOLD = 0.77  # on phones the right banner scores 0.81-0.90 (the base shows through it), the other under 0.70
BANNER_AREA = (80, 260)  # px from the top; px either side of the middle
BANNER_SIZES = np.arange(0.84, 1.33, 0.01)
BANNER_SEARCH_EVERY = 4.0  # seconds (on the same screen: another screen is searched at once)
BANNER_NEW_SCREEN = 0.2  # share of the screen check's thumbnail changed: another screen (see screens.SAME_VILLAGE)


def _banner_memory(game: Game, screen) -> tuple[dict[str, float], dict[str, float]]:
    """``(sizes, searched)`` for this game at this screen size: each banner picture's
    size it showed at, and when each banner's sizes were last all tried (and on what
    screen: its thumbnail). Kept per game
    and screen size: a size learned on another screen (the game's bars changed, or
    another game) mustn't stop the search here."""
    memory = game.__dict__.setdefault("_banner_memory", {})
    return memory.setdefault(screen.shape[:2], ({}, {}))


def banner(game: Game, name: str, threshold: float | None = None) -> bool:
    """``name`` ("Battle starts in" or "Battle ends in") is showing."""
    from farmbot.vision import _resized, _score

    if not game.has(name):
        return False
    threshold = BANNER_THRESHOLD if threshold is None else threshold
    screen = game.screen if game.screen is not None else game.refresh()
    middle = screen.shape[1] // 2
    strip = screen[:BANNER_AREA[0], max(middle - BANNER_AREA[1], 0):middle + BANNER_AREA[1]]
    pictures = game.vision.library.get(name)
    _banner_sizes, _banner_searched = _banner_memory(game, screen)
    for picture, image in pictures:
        known = _banner_sizes.get(picture)
        if known is not None and _score(strip, _resized(image, known)) >= threshold:
            return True
    if any(picture in _banner_sizes for picture, _ in pictures):
        return False
    # Every few seconds on the same screen; at once on another (a builder battle just
    # started after the village was looked at: it isn't missed for those seconds).
    from farmbot.screens import _thumb, changed_share

    thumb = _thumb(screen)
    last = _banner_searched.get(name)
    if last and game.clock() - last[0] < BANNER_SEARCH_EVERY and changed_share(thumb, last[1]) < BANNER_NEW_SCREEN:
        return False
    _banner_searched[name] = (game.clock(), thumb)
    for picture, image in pictures:
        score, size = max((_score(strip, _resized(image, k)), float(k)) for k in BANNER_SIZES)
        if score >= threshold:
            _banner_sizes[picture] = size
            return True
    return False


def stage_reset(game: Game) -> bool:
    """The first base fell and the second began: its "Battle starts in"
    countdown is up. (The cards alone can't tell: between the bases the
    survivors' cards look much like ready ones.)"""
    return banner(game, T.BB_BATTLE_STARTS, BANNER_THRESHOLD)


@dataclass
class BattleResult:
    stages: int  # bases attacked (2 = the first fell and the second was played)
    screen: np.ndarray | None = None  # the result screen (damage, stars, rewards)
    stars: int | None = None  # the stars (0-6) and Overall Damage (%, both bases together: up to 200) as last
    damage: int | None = None  # seen in the battle, a second or so before its end (None: not read)


def end_battle(game: Game) -> bool:
    """Press End Battle (and Okay, if it asks) and wait for the result.
    True once the result's Return Home shows."""
    if not game.has(T.END_BATTLE) or not game.click(T.END_BATTLE):
        return False
    game.wait(SURRENDER_WAIT)
    if game.has(T.SURRENDER_OK):
        game.click_when_visible(T.SURRENDER_OK, timeout=SURRENDER_TIMEOUT)
    return game.wait_for(T.BB_RETURN_HOME, timeout=RESULT_TIMEOUT) is not None


HOME_SETTLE = 5.0  # s at most for the clouds to clear off the village after a battle


def _settle_home(game: Game) -> None:
    """Back from a battle the Battle button shows through the clouds while
    they still clear: wait until two looks agree. A pinch (the zoom-out
    that follows) made while they move lands as a one-finger drag."""
    before = game.refresh()
    deadline = game.clock() + HOME_SETTLE
    while game.clock() < deadline:
        game.wait(SETTLE_POLL, exact=True)
        after = game.refresh()
        if view_change(before, after) < VIEW_STILL:
            return
        before = after


def end_reached(screen: np.ndarray, cfg: BuilderConfig, font: text.Font | None, ui_scale: float = 0.0,
                inset: int = 0) -> str | None:
    """Why the battle should end now, by ``end_at_damage`` or ``end_at_stars``
    (the Overall Damage, both bases together, and the stars so far, bottom
    right); None while neither is reached or can be read."""
    wanted = round(cfg.end_at_damage * 100)
    if wanted and font is not None:
        damage = result.overall_damage(screen, font, ui_scale, inset, most=200)
        if damage is not None and damage >= wanted:
            return "%d%% damage reached (Builder base → Attacking → More battle options → End at this damage: %d%%; 0 turns it " \
                   "off)" % (damage, wanted)
    if cfg.end_at_stars:
        lit = result.battle_stars(screen, ui_scale, inset)
        stars = None if lit is None else result.stars_earned(lit, builder=True)
        if stars is not None and stars >= cfg.end_at_stars:
            return "%d star%s earned (Builder base → Attacking → More battle options → End at this many stars: %d; 0 turns it " \
                   "off)" % (stars, "" if stars == 1 else "s", cfg.end_at_stars)
    return None
