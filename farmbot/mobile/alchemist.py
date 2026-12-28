"""Use the unlocked Home Alchemist. Never hire, level up, or skip cooldowns."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

import cv2
import numpy as np

from farmbot import wordbuttons
from farmbot.game import T
from farmbot.geometry import Rect
from farmbot.tasks import search
from farmbot.tasks.search import Loot

log = logging.getLogger(__name__)
HELPER = 93000002
KINDS = ("gold", "elixir", "dark")
# Maximum input in regular resources, bonus percentage. One dark = 150 regular.
LEVELS = {
    1: (1_500_000, 1),
    2: (2_250_000, 2),
    3: (3_000_000, 4),
    4: (4_500_000, 5),
    5: (6_000_000, 7),
    6: (7_500_000, 9),
    7: (10_500_000, 10),
}


def unit(kind):
    return 150 if kind == "dark" else 1


@dataclass(frozen=True)
class Exchange:
    source: str
    target: str
    limit: int
    room: int
    bonus: int

    def valid(self, debit, credit):
        if not (0 < debit <= self.limit and 0 < credit <= self.room):
            return False
        expected = debit * unit(self.source) * (100 + self.bonus)
        return abs(expected - credit * unit(self.target) * 100) < 100 * unit(
            self.target
        )

    def change(self, debit, credit):
        return [
            -debit if k == self.source else credit if k == self.target else 0
            for k in KINDS
        ]


def choose(balance: Loot | None, capacities, level, cfg):
    """Equalize fill percentages without overshooting or spending a reserve."""
    if (
        balance is None
        or level not in LEVELS
        or any(capacities.get(k, 0) <= 0 for k in KINDS)
    ):
        return None
    if min(balance.gold, balance.elixir, balance.dark) < 0:
        return None
    fill = {k: getattr(balance, k) / capacities[k] for k in KINDS}
    source, _, target = sorted(KINDS, key=fill.get, reverse=True)
    maximum, bonus = LEVELS[level]
    rate = unit(source) * (100 + bonus) / (100 * unit(target))
    per_unit = 1 / capacities[source] + rate / capacities[target]
    room = capacities[target] - getattr(balance, target)
    limit = min(
        maximum // unit(source),
        getattr(balance, source) - max(0, getattr(cfg, "reserve_" + source)),
        int((fill[source] - fill[target]) / per_unit),
        int(room / rate),
    )
    if limit <= 0 or int(limit * rate) <= 0:
        return None
    return Exchange(source, target, limit, room, bonus)


def _words(image):
    return [
        (box.center, re.sub(r"\s+", "", text.lower()))
        for box, text in wordbuttons.read(image)
    ]


def _icon(patch):
    """The middle of a resource reel, excluding the neighbors above and below."""
    h, s, v = cv2.split(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV))
    candidates = {
        "gold": (h >= 12) & (h <= 34) & (s > 140) & (v > 145),
        "elixir": (h >= 135) & (h <= 169) & (s > 130) & (v > 125),
        "dark": (h >= 118) & (h <= 172) & (s > 22) & (v < 125),
    }
    matches = [k for k, mask in candidates.items() if mask.mean() > 0.30]
    return matches[0] if len(matches) == 1 else None


@dataclass(frozen=True)
class Window:
    """Positions relative to the measured title row and close button."""

    cx: int
    top: int
    scale: float

    def point(self, x, y):
        return round(self.cx + (x - 600) * self.scale), round(
            self.top + (y - 51) * self.scale
        )

    def area(self, x, y, w, h):
        return Rect(*self.point(x, y), round(w * self.scale), round(h * self.scale))

    def crop(self, game, *area):
        r = self.area(*area)
        return game.screen[r.y : r.y + r.h, r.x : r.x + r.w]


def _window(game):
    w, h = game.size
    close = game.find(T.CLOSE, region=Rect(w // 2, 0, w // 2, h // 3))
    if not close:
        return None
    win = Window(w // 2, close.y, (close.x - w // 2) / 453)
    if win.scale < 0.55 or win.point(1070, 620)[1] >= h:
        return None
    return win


def _inspect(game, level):
    """Identify both selectors and Convert independently of the adjacent gem upgrade."""
    win = _window(game)
    if not win:
        return None
    words = _words(game.screen)
    if not any(
        win.area(390, 15, 420, 63).contains(p) and text == f"alchemistlevel{level}"
        for p, text in words
    ):
        return None
    if any("availablein" in text or "locked" in text for _, text in words):
        return None
    if not any(
        text == "convert" and win.area(952, 475, 74, 34).contains(p)
        for p, text in words
    ):
        return None
    arrow = win.crop(game, 801, 311, 26, 19)
    if not _green(arrow):
        return None
    pair = tuple(_icon(win.crop(game, x - 24, 298, 48, 48)) for x in (677, 954))
    if None in pair or pair[0] == pair[1]:
        return None
    return win, pair, words


def _green(image):
    h, s, v = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
    return ((h >= 32) & (h <= 68) & (s > 80) & (v > 110)).mean() > 0.30


def _quote(game, win, words):
    amounts = []
    for x in (677, 954):
        box = win.area(x - 93, 399, 186, 32)
        printed = [
            int(text)
            for p, text in words
            if box.contains(p) and re.fullmatch(r"[0-9]{1,8}", text)
        ]
        amount = game.read_number(box, T.LOOT_FONT)
        if not amount or printed != [amount]:
            return None
        amounts.append(amount)
    return tuple(amounts)


def _free_button(game, win):
    if not game.has(T.GEM) or not _green(win.crop(game, 925, 477, 125, 29)):
        return False
    return not game.find_any_size(
        T.GEM,
        (0.7, 0.85, 1.0, 1.15, 1.3, 1.5),
        0.72,
        region=win.area(910, 452, 152, 74),
        learn=False,
    )


def _convert(game, level, exchange, active):
    """One bounded traversal. Re-read after every swipe and twice before payment."""
    previous = None
    adjusted = False
    for _ in range(9):
        game.wait(0.7)
        game.refresh()
        view = _inspect(game, level)
        if not view or not active():
            return None
        win, pair, words = view
        if pair != (exchange.source, exchange.target):
            if previous or adjusted:
                return None
            x = 677 if pair[0] != exchange.source else 954
            game.swipe(*win.point(x, 355), *win.point(x, 288), 350)
            continue
        amounts = _quote(game, win, words)
        if not amounts:
            return None
        debit, credit = amounts
        if not adjusted and debit > exchange.limit and not previous:
            # Only drag from a verified white knob at the maximum. Allow for
            # game rounding, then check the new amounts rather than trusting a swipe.
            if (win.crop(game, 877, 481, 17, 18).min(axis=2) > 185).mean() < 0.75:
                return None
            x = 592 + round(293 * 0.97 * exchange.limit / debit)
            game.swipe(*win.point(885, 491), *win.point(x, 491), 600)
            adjusted = True
            continue
        if not exchange.valid(debit, credit) or not _free_button(game, win):
            return None
        if previous is None:
            previous = win, amounts
            continue
        if previous != (win, amounts) or not active():
            return None
        game.tap_once(*win.point(988, 491))
        return amounts
    return None


def _open(game, active):
    w, h = game.size
    if not game.has(T.HELPER_HUT) or not game.find(T.BUILD):
        return False
    huts = game.find_any_size(
        T.HELPER_HUT,
        (1.0, 0.9, 1.15, 1.3, 0.78, 1.5),
        0.82,
        region=Rect(w // 8, h // 8, w * 3 // 4, h * 3 // 4),
    )
    if len(huts) != 1 or not active():
        return False
    game.tap_match(huts[0])
    game.wait(0.8)
    words = _words(game.refresh())
    for label in ("alchemist", "helpers"):
        buttons = [p for p, text in words if text == label and p[1] > h * 0.68]
        if len(buttons) == 1 and active():
            game.tap(*buttons[0])
            if label == "alchemist":
                return True
            game.wait(0.8)
            words = _words(game.refresh())
            break
    # Some layouts open the shared helper window on the last used tab.
    # Only switch tabs beneath a recognized helper title, never on a shop.
    win = _window(game)
    if not win or not active():
        return False
    titles = [text for p, text in words if win.area(260, 15, 680, 63).contains(p)]
    if any(text.startswith("alchemistlevel") for text in titles):
        return True
    if any(
        text.startswith(("builder'sapprenticelevel", "labassistantlevel"))
        for text in titles
    ):
        game.tap(*win.point(431, 570))
        return True
    return False


def visit(bot):
    """One Home visit per run, after ordinary payments, with no extra farming."""
    game, village = bot.game, bot.village
    session = game.mobile
    session.sync()
    if (
        not village
        or not session.key
        or session.key in session.checked_helpers
        or session.unverified
    ):
        return
    level, cooldown = village.helpers.get(HELPER, (0, 0))
    if level not in LEVELS or (
        cooldown
        and (not village.timestamp or village.timestamp + cooldown > time.time())
    ):
        return
    session.checked_helpers.add(session.key)
    bot._no_battle()
    bot._centred()
    player, touch = session.key, game.device.player_touch
    cfg = bot.config.upgrade

    def active():
        return (
            cfg.enabled
            and cfg.alchemist
            and touch == game.device.player_touch
            and player == session.current_player()
        )

    balance = bot._settled_resources()
    # The normal HUD parser substitutes zero for an unreadable third bar.
    # Only use a zero that was actually printed.
    if (
        balance
        and balance.dark == 0
        and search._own(game, bot.config.regions, "own_dark") != 0
    ):
        log.info("Alchemist: dark elixir balance unreadable; skipping")
        return
    exchange = choose(balance, bot._storage_sizes(), level, session.spending(cfg))
    if not exchange or not active():
        log.info("Alchemist: no verified room for a balanced exchange")
        return
    try:
        try:
            quote = (
                _convert(game, level, exchange, active) if _open(game, active) else None
            )
            if not quote:
                log.info("Alchemist: no verified free conversion; skipping")
                return
            game.wait(1.5)
        finally:
            if touch == game.device.player_touch:
                game.refresh()
                if game.click(
                    T.CLOSE,
                    region=Rect(
                        game.size[0] // 2, 0, game.size[0] // 2, game.size[1] // 3
                    ),
                ):
                    game.wait(0.7)
                game.deselect(always=True)
        after = bot._settled_resources()
        delta = exchange.change(*quote)
        confirmed = (
            after
            and active()
            and game.find(T.BUILD)
            and (after.dark or search._own(game, bot.config.regions, "own_dark") == 0)
            and all(
                getattr(after, k) == getattr(balance, k) + d
                for k, d in zip(KINDS, delta)
            )
        )
    except Exception:
        # A failed device call may already have delivered the payment tap.
        session.uncertain_payment("Alchemist")
        raise
    session.balance = after if confirmed else None
    session.transfers.append(
        dict(source="Alchemist", player=player, credited=delta if confirmed else None)
    )
    if confirmed:
        log.info(
            "Alchemist: %d %s → %d %s",
            quote[0],
            exchange.source,
            quote[1],
            exchange.target,
        )
    else:
        session.uncertain_payment("Alchemist")
        log.warning(
            "Alchemist: conversion not verified in storage; excluded from totals, no retry"
        )
