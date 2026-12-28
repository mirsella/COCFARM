"""The troop bar during a battle: read, scrolled, and what came into it."""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Sequence

import numpy as np

from farmbot import armybar, diag, hud, text
from farmbot.armybar import Card
from farmbot.config import Config
from farmbot.game import Game, T
from farmbot.geometry import Rect

log = logging.getLogger("farmbot.tasks.attack")  # (its lines keep the name they had in attack.py)


def _cards_like(game: Game, spells: list[Card], name: str) -> list[Card] | None:
    """The cards of ``spells`` that show the picture ``name`` (None: there's no such picture)."""
    if not game.vision.library.has(name):
        return None
    [(_, picture)] = game.vision.library.get(name)[:1]
    screen = game.refresh()
    return [c for c in spells if armybar.card_is(screen, c, picture)]


def read_count(game: Game, card: Card, cfg: Config) -> int | None:
    """The "xN" on a troop or spell card, or ``None`` if it cannot be read."""
    width = card.right - card.left
    region = Rect(card.left + int(width * 0.45), card.top - 6, int(width * 0.55), 28)
    # A silver event header can surround the whole count in one connected
    # white piece. Skip it before stripping the "x", or x30 reads as 330.
    pieces = [m for m in text.segment(game._current(), region) if m.shape[1] < region.w * 0.8]
    if len(pieces) < 2:
        return None
    font = game.vision.font(cfg.bar.count_font)
    digits = []
    for mask in pieces[1:]:  # the first piece is the "x"
        char, score = font.classify(mask)
        if score < 0.45 or not char.isdigit():
            return None
        digits.append(char)
    count = int("".join(digits))
    return count if 0 < count <= 400 else None


BAR_SAME = 0.6  # the middle of the bar still matches this well where it was: it didn't scroll


def _bar_strip(game: Game, cfg: Config) -> np.ndarray:
    """The lower half of the troop bar in grey: the cards' level badges and
    pictures, which stay put when a card is selected, placed or hurt."""
    import cv2

    w, h = game.size
    band = Rect.from_list(cfg.bar.band).resolve(w, h)
    lower = game.refresh()[band.y + band.h // 2:band.y + band.h]
    return cv2.cvtColor(lower, cv2.COLOR_BGR2GRAY)


def bar_scrolled(before: np.ndarray, after: np.ndarray) -> bool:
    """True if the bar's cards slid sideways between the two strips (not just
    changed: a placed hero's card shows its health, a spent one greys out)."""
    import cv2

    if before.shape != after.shape or float(np.abs(before.astype(np.int16) - after).mean()) < 1:
        return False  # nothing changed at all
    w = before.shape[1]
    middle = before[:, int(w * 0.3):int(w * 0.7)]
    found = cv2.matchTemplate(after, middle, cv2.TM_CCOEFF_NORMED)
    _, score, _, (x, _) = cv2.minMaxLoc(found)
    return not (score >= BAR_SAME and abs(x - int(w * 0.3)) <= 10)


def scroll_bar(game: Game, cfg: Config, forward: bool = True) -> bool:
    """Swipe the troop bar on to the next cards (or back). True if it moved:
    a big army doesn't fit on the screen, and the bar scrolls."""
    w, h = game.size
    band = Rect.from_list(cfg.bar.band).resolve(w, h)
    y = band.y + band.h // 2
    before = _bar_strip(game, cfg)
    if forward:
        game.swipe(int(w * 0.85), y, int(w * 0.25), y, 400)
    else:
        game.swipe(int(w * 0.17), y, int(w * 0.93), y, 400)
    game.wait(0.8)
    moved = bar_scrolled(before, _bar_strip(game, cfg))
    if moved:
        game.bar_looks = ()  # (the cards kept from before are elsewhere now)
        try:  # (where the bar is: swipes on from its start)
            game.bar_page = max(0, getattr(game, "bar_page", 0) + (1 if forward else -1))
        except AttributeError:  # (a stand-in game that takes no new attributes)
            pass
    return moved


BAR_ROOM = 1.5  # card widths of room right of the last card: the bar can't scroll
BAR_GAP = 0.6  # of a card: more between cards (or before the first) is one not found
BAR_SPAN = 1189


def bar_inset(game: Game) -> int:
    """Where the troop bar's first card starts on this screen."""
    return max(0, (game.size[0] - BAR_SPAN) // 2)


def bar_fits(game: Game, cfg: Config) -> bool:
    """The whole army is on show: its cards end well before the bar's right
    end (empty slots after them), so there is nothing to scroll to and no
    test swipe is needed."""
    cards = sorted(armybar.find_cards(game.refresh(), cfg.bar), key=lambda c: c.left)
    inset = bar_inset(game) if hud.on_phone(game) else 0
    if not cards or cards[0].left > inset + BAR_GAP * cfg.bar.card_width:
        return False
    # a gap in the row: a card not found, so maybe more past the edge too
    if any(b.left - a.right > BAR_GAP * cfg.bar.card_width for a, b in zip(cards, cards[1:])):
        return False
    return cards[-1].right < game.size[0] - inset - BAR_ROOM * cfg.bar.card_width


PLACED_HEALTH = 0.5  # a hero/siege card with this much green bar on it is out already


def _out_already(screen, card: Card) -> bool:
    """A hero or siege machine placed on an earlier screenful: once the bar
    scrolls on, its card can still show at the edge. Tapping it again would
    fire its ability early. (An unplaced siege card shows a little green of
    its own, well under a placed unit's bar.)"""
    health = armybar.hero_health(screen, card)
    return health is not None and health >= PLACED_HEALTH


GREY_CARD = 60  # mean colour under which a card is grey: nothing to send from it (12 Dec: 1-10 grey, 101-160 lit)
SAME_HERO = 0.75  # a hero's card, once out, matches its own picture this well, lit or grey (0.91-0.99; others 0.57 at most)
HERO_PLAIN = 8.0  # a picture this even (its brightness's spread) tells no one apart
HERO_MOVED = 14  # px round a card its picture is looked for: a card picked is raised


def keep_hero_art(game: Game, screen: np.ndarray, out: list[Card]) -> None:
    """Before the bar scrolls on: the pictures on the cards of the heroes
    that are ``out`` (they change once a hero is out, lit or grey the same),
    to know them by on the next screenful."""
    kept = [_grey_art(screen, c) for c in out if c.kind == "single"]
    game.hero_art = [*getattr(game, "hero_art", []), *(a for a in kept if a.size and float(a.std()) >= HERO_PLAIN)]


def _grey_art(screen: np.ndarray, card: Card, pad: int = 0) -> np.ndarray:
    import cv2

    art = armybar.card_art(screen, card, pad)
    return cv2.cvtColor(art, cv2.COLOR_BGR2GRAY) if art.size else art


def _hero_seen_out(game: Game, screen: np.ndarray, card: Card) -> bool:
    """``card`` is a hero's who went out on an earlier screenful, by the
    picture kept then (:func:`keep_hero_art`), however hurt they are. (A
    placed Dragon Duke's card is taken for a troop's: 12 Dec.)"""
    import cv2

    known = getattr(game, "hero_art", [])
    if not known or card.kind not in ("single", "troop"):
        return False
    area = _grey_art(screen, card, HERO_MOVED)
    return any(area.shape[0] >= a.shape[0] and area.shape[1] >= a.shape[1]
               and float(cv2.matchTemplate(area, a, cv2.TM_CCOEFF_NORMED).max()) >= SAME_HERO for a in known)


def nothing_to_send(game: Game, screen: np.ndarray, card: Card) -> bool:
    """A hero's or siege machine's card with no one left on it: out already,
    hurt or fallen too, or grey (7 Dec: tapped up to 12 times, about 30 s,
    while the spells waited; or a hurt hero's ability went off)."""
    if card.kind in ("single", "siege") and (card.saturation < GREY_CARD or _out_already(screen, card)):
        return True
    return _hero_seen_out(game, screen, card)


def _placed_on_show(game: Game, cfg: Config) -> list[Card]:
    """The heroes and siege machines out on the field whose cards are on
    show: by their health bar, or (one hurt) by their picture, unless grey
    (their ability used, or fallen)."""
    screen = game.refresh()
    cards = armybar.find_cards(screen, cfg.bar)
    out = [c for c in cards if c.kind in ("single", "siege") and _out_already(screen, c)]
    hurt = [replace(c, kind="single") for c in cards
            if c not in out and c.saturation >= GREY_CARD and _hero_seen_out(game, screen, c)]
    return sorted(out + hurt, key=lambda c: c.left)


def _bar_cards(game: Game, cfg: Config) -> list[Card]:
    acfg = cfg.attack
    cards = armybar.find_cards(game.refresh(), cfg.bar)
    # The silver event card's hue straddles the troop/spell threshold.
    # Trust the portrait before assigning spell roles or deployment points.
    cards = [replace(c, kind="troop") if c.kind == "spell" and _bonus_troop(game, c) else c for c in cards]
    if not acfg.use_siege and any(c.kind == "siege" for c in cards):
        log.info("Leaving the siege machine out (turn on Use siege machines to deploy it)",
                 extra=diag.links(("Use siege machines", "attack.use_siege")))
        cards = [c for c in cards if c.kind != "siege"]
    # (Any siege machine carries the castle's troops out with it: 26 Dec, live.)
    if getattr(game, "castle_awaited", False) and any(c.kind in ("castle", "siege") for c in cards):
        log.info("Leaving the Clan Castle troops, and the siege machine that would carry them, in the bar: "
                 "a war attack waits for them")
        cards = [c for c in cards if c.kind not in ("castle", "siege")]
    return cards


BAR_ROWS_ABOVE = 32  # px over the cards read with them (the heroes' health bars), moved with them
BAR_LOOKS = 4  # the last screens without a popup kept, to read the bar from as it was before one
BAR_LOOKS_AGE = 8.0  # s: an older one says nothing about the bar now
BAR_DIMMED = 0.85  # of the brightest one's bar: a screen darker than this has a popup fading in
SAME_PLACE = 40  # px: a card this near one of its kind seen before is that one (a slot is ~95 wide; read 19 px off, 21 Dec)
CARD_MOVED = 8  # px a card's left edge may differ between two looks and still be the same place


def _keep_look(game: Game) -> None:
    """Remember the screenshot just looked at, no popup on it (``_bar_before``)."""
    raw = getattr(game, "raw", None)
    if raw is not None:
        game.bar_looks = (*getattr(game, "bar_looks", ()), (game.clock(), raw))[-BAR_LOOKS:]


NOTHING_LEFT = [(Card(-1000, -999, 0, 0, "single", 0.0), True)]  # a bar seen with every card used up


def _bar_before(game: Game, cfg: Config) -> list[tuple[Card, bool]] | None:
    """The bar as it was before the popup, from the last looks without one. With
    every card used up it reads empty: that is ``NOTHING_LEFT``, and a card after
    the popup is new (live, 21 Dec: the reward's troops stayed on the bar). None:
    too few looks to tell that from a bar the popup had begun to darken."""
    looks = [raw for at, raw in getattr(game, "bar_looks", ()) if game.clock() - at <= BAR_LOOKS_AGE]
    light = [float(raw[int(raw.shape[0] * 0.85):].mean()) for raw in looks]
    looks = [raw for raw, bright in zip(looks, light) if bright >= BAR_DIMMED * max(light)]
    game.bar_known = ()
    if len(looks) < 2:
        return None
    bars = [bar for raw in reversed(looks) if (bar := _bar_on(game, cfg, raw))]
    game.bar_known = tuple({(c.left, c.kind) for bar in bars[1:] for c, spent in bar if not spent})
    return bars[0] if bars else NOTHING_LEFT


def _bar_on(game: Game, cfg: Config, raw: np.ndarray | None) -> list[tuple[Card, bool]] | None:
    """The bar on an earlier screenshot (``raw``, as the device took it), cards where
    they really are: what a reward's new card is told from when the popup hides the
    bar. None if there is no such screenshot or no card shows on it (the popup was up)."""
    if raw is None:
        return None
    shift, game.bar_shift = game.bar_shift, ()
    now = game.raw
    try:
        game.raw = raw
        screen = game._rescale()
        return [(c, armybar.is_spent(screen, c, cfg.bar)) for c in armybar.find_cards(screen, cfg.bar)] or None
    finally:
        game.raw, game.bar_shift = now, shift
        game._rescale()


def _raw_bar(game: Game, cfg: Config) -> list[tuple[Card, bool]]:
    """The bar's cards where they really are (no shift applied), each with
    whether it is spent (grey, no units left)."""
    shift, game.bar_shift = game.bar_shift, ()
    try:
        screen = game.refresh()
        return [(c, armybar.is_spent(screen, c, cfg.bar)) for c in armybar.find_cards(screen, cfg.bar)]
    finally:
        game.bar_shift = shift
        game.screen = None


def came_in(before: list[tuple[Card, bool]], after: list[tuple[Card, bool]],
            known: Sequence[tuple[int, str]] = ()) -> tuple[int, int] | None:
    """Where a reward's troop or spell card came into the bar between two looks
    (each card with whether it is spent): its place among ``after``'s cards and how
    far the cards right of it moved (px; 0 when the bar kept its length: the game
    can drop an empty troop card as the new one comes in). ``known``: the places and
    kinds of cards seen in other looks before the popup (one look can miss a card). None: no new card, or no
    card seen before to tell one from (every card would look new: the popup darkens the bar)."""
    if not before:
        return None
    had = [(c.left, c.kind) for c, spent in before if not spent] + list(known)
    i = next((k for k, (c, spent) in enumerate(after) if not spent and c.kind in ("troop", "spell")
              and not any(abs(c.left - left) <= SAME_PLACE and c.kind == kind for left, kind in had)), None)
    if i is None:
        return None
    moved = 0
    if len(after) == len(before) + 1 and i < len(before) and before is not NOTHING_LEFT:
        moved = after[i + 1][0].left - before[i][0].left
    return i, moved


def _shifted(game: Game, x: int, since: int) -> int:
    """``x`` on the bar after the moves made since ``since`` (bar_shift's index)."""
    for start, by in game.bar_shift[since:]:
        if x >= start:
            x += by
    return x


def _card_came_in(game: Game, before: list[tuple[Card, bool]], after: list[tuple[Card, bool]],
                  new: tuple[int, int]) -> None:
    """A reward's card seen come into the bar: the cards right of it followed from now on."""
    i, moved = new
    card = after[i][0]
    if moved:
        game.bar_shift += ((before[i][0].left - CARD_MOVED, moved),)
    game.bar_top = min(c.top for c, _ in after) - BAR_ROWS_ABOVE
    game.reward_cards = [*getattr(game, "reward_cards", []), (card.left, card.kind, len(game.bar_shift))]
    log.info("Reward popup: a %s card came into the bar at x=%d; the cards right of it moved %d px and are followed",
             card.kind, card.left, moved)


def _card_pictures(game: Game, name: str) -> list[np.ndarray]:
    return [art for _, art in game.vision.library.get(name)] if game.vision.library.has(name) else []


def _bonus_troop(game: Game, card: Card) -> bool:
    return any(armybar.card_is(game.screen, card, art) for art in _card_pictures(game, T.BONUS_COOKIE))


def _army_troops(game: Game, cards: list[Card]) -> list[Card]:
    """The trained army for planning. The event adds a free card beside
    the regular troops; it still deploys, but doesn't decide how they fight."""
    troops = [c for c in cards if c.kind == "troop"]
    if len(troops) > 1:
        troops = [c for c in troops if not _bonus_troop(game, c)]
    return troops
