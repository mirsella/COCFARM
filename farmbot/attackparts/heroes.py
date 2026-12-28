"""The heroes in the bar: which is which, the Warden's mode, abilities used again."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import cv2
import numpy as np

from farmbot.attackparts.bar import _army_troops
from farmbot import armybar, plan, roles
from farmbot.armybar import Card
from farmbot.config import Config, HEROES
from farmbot.game import Game, T
from farmbot.geometry import Point

log = logging.getLogger("farmbot.tasks.attack")  # (its lines keep the name they had in attack.py)

WARDEN_PICKS = {"ground": T.WARDEN_GROUND, "air": T.WARDEN_AIR}  # the picker's two Wardens, by the icon on each
WARDEN_PICK_LIKENESS = 0.78  # (30 Nov: each icon 1.00 on its own Warden, 0.72 at most anywhere else;
# 1 Dec: the cloud 0.83 on its Warden, 0.63 elsewhere; the boot 0.91, 0.69 on the cloud's Warden)
WARDEN_PICK_UP = 0.4  # the picker opens above the troop bar: within this share of the screen's height over it


def warden_pick(game: Game, screen: np.ndarray, card: Card, want: str) -> Point | None:
    """Where the picker opened over the Warden's card shows the Warden who
    walks ("ground", a boot on him) or flies ("air", a cloud): the middle of
    the best match of that icon, or None if it isn't there. The match must
    also be more like that icon than the other one there (the bar is low
    enough for the cloud's 0.83 of 1 Dec, so a boot mustn't pass for it)."""
    name = WARDEN_PICKS[want]
    library = game.vision.library
    if not library.has(name):
        return None
    top = max(card.top - int(WARDEN_PICK_UP * screen.shape[0]), 0)
    area = screen[top:card.top]
    other = [p for n, pictures in WARDEN_PICKS.items() if n != want and library.has(pictures)
             for _, p in library.get(pictures)]
    best, at = WARDEN_PICK_LIKENESS, None
    for _, picture in library.get(name):
        if area.shape[0] < picture.shape[0] or area.shape[1] < picture.shape[1]:
            continue
        result = cv2.matchTemplate(area, picture, cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(result)
        if score < best:
            continue
        spot = area[y:y + picture.shape[0], x:x + picture.shape[1]]
        if any(p.shape[:2] == spot.shape[:2]
               and cv2.matchTemplate(spot, p, cv2.TM_CCOEFF_NORMED)[0, 0] >= score for p in other):
            continue  # more like the other Warden's icon
        best, at = score, (x + picture.shape[1] // 2, top + y + picture.shape[0] // 2)
    return at


def kind_told(game: Game, screen: np.ndarray, cards: list[Card], counts: dict[Card, int | None]) -> str | None:
    """"air" or "ground" by the housing space of the troops on ``cards``, told
    by their pictures' names (``plan.kind_by_space``); None if they don't say."""
    from farmbot import commander  # (it reads the attack module)

    troops = [c for c in cards if c.kind == "troop"]
    told = commander.tell_troops(game.vision.library, screen, troops)
    return plan.kind_by_space({name: counts.get(c) for c, name in told.items()}, len(troops) - len(told))


def army_kind(game: Game, cards: list[Card], counts: dict[Card, int | None] | None = None) -> str | None:
    """"air" or "ground": what most of the army's housing space is; where that
    isn't known, what most of the troop cards are, by the pictures the user
    has of each kind's cards; None if not known."""
    units = _army_troops(game, cards)
    kind = kind_told(game, game.screen, units, counts) if counts else None
    if kind is not None:
        return kind
    library = game.vision.library

    def pictures(name: str) -> list:
        return [p for _, p in library.get(name)] if library.has(name) else []

    return plan.army_kind(game.screen, units, pictures(T.AIR_CARDS), pictures(T.GROUND_CARDS), armybar.card_is)


def warden_card(game: Game, singles: list[Card]) -> Card | None:
    """The Grand Warden's card among ``singles`` (by his picture), if known."""
    if not singles or not game.vision.library.has(T.WARDEN_CARD):
        return None
    pictures = [picture for _, picture in game.vision.library.get(T.WARDEN_CARD)]
    screen = game.refresh()
    return next((c for c in singles if any(armybar.card_is(screen, c, p) for p in pictures)), None)


def hero_pictures(game: Game) -> dict[str, list[np.ndarray]]:
    """Each hero's card picture (cards/heroes/<hero>), in grey, by hero."""
    library = game.vision.library
    return {hero: [cv2.cvtColor(p, cv2.COLOR_BGR2GRAY) for _, p in library.get(f"{roles.HERO_DIR}/{hero}")]
            for hero in HEROES if library.has(f"{roles.HERO_DIR}/{hero}")}


def hero_likeness(screen: np.ndarray, card: Card, pictures: list[np.ndarray]) -> float:
    """How much ``card`` looks like a hero's ``pictures``, in grey (0 to 1)."""
    area = cv2.cvtColor(armybar.card_art(screen, card, armybar.ART_SLACK), cv2.COLOR_BGR2GRAY)
    return max((float(cv2.matchTemplate(area, p, cv2.TM_CCOEFF_NORMED).max()) for p in pictures
                if area.shape[0] >= p.shape[0] and area.shape[1] >= p.shape[1]), default=0.0)


def abilities_to_fire(placed: list[Card]) -> list[Card]:
    """The placed cards tapped again for their ability: the heroes. Not the
    siege machines: a second tap releases the troops inside and ends the
    machine's own damage (they come out anyway once it falls). Standalone
    Clan Castle troops have no hero ability either."""
    return [c for c in placed if c.kind == "single"]


ABILITY_USES = 3  # the most uses of one hero's ability in a battle (the user, 12 Dec: a King equipment's)
AGAIN_GAP = 3.0  # seconds after a tap before a lit card is taken for the ability ready again


@dataclass
class Again:
    """A hero whose ability was used: watched for it to come back."""
    card: Card
    page: int  # the bar's page it was tapped on
    art: np.ndarray | None  # its picture then: the same card still under the tap
    tapped_at: float
    uses: int = 1
    took: bool = False  # seen greyed by its ability once: it has one, and it took


def watch_ability(game: Game, card: Card, art: np.ndarray | None = None, page: int | None = None) -> None:
    """Note a hero whose ability was just tapped, for :func:`ability_again`."""
    if art is None and getattr(game, "screen", None) is not None:
        art = armybar.card_art(game.screen, card)
    if art is not None and not getattr(art, "size", 1):
        art = None
    game.recharging = [a for a in getattr(game, "recharging", []) if a.card != card]
    game.recharging.append(Again(card, getattr(game, "bar_page", 0) if page is None else page, art, game.clock()))


def ability_again(game: Game, cfg: Config) -> None:
    """Some equipment brings a hero's ability back in battle (12 Dec, Max:
    the King's Blizzard Axe, 3 uses): the card greys once it's used and
    lights up again when the next is ready. Each watched hero's card seen
    greyed once, then lit (its health bar on it) ``AGAIN_GAP`` or more after
    its last tap, is tapped again, up to ``ABILITY_USES`` in all. An
    ordinary hero's card stays grey after its ability, so it's never tapped
    twice; nor is one never seen grey (no ability that took). The grey is
    waited for after the first use only: it lasts under 10 s and the battle
    is looked at less often than that (the King's third use went untaken
    so). On ``game.screen`` as last looked at; only on the bar's page it
    was tapped on, and only while its picture still shows there (another
    card under the tap could be a siege machine, whose second tap lets its
    troops out)."""
    watched = getattr(game, "recharging", None)
    screen = getattr(game, "screen", None)
    if not watched or screen is None or not cfg.attack.hero_abilities:
        return
    now = game.clock()
    for again in list(watched):
        if getattr(game, "bar_page", 0) != again.page:
            continue
        state = armybar.ability_state(screen, again.card, cfg.bar)
        if state == "down":
            watched.remove(again)  # (fallen)
        elif state == "used":
            again.took = True
        elif state == "ready" and again.took and now - again.tapped_at >= AGAIN_GAP:
            if again.art is not None and not armybar.card_is(screen, again.card, again.art):
                continue
            game.tap(*again.card.center)
            again.uses += 1
            again.tapped_at = now
            log.info("Ability at x=%d again: ready again (use %d of %d at most)",
                     again.card.left, again.uses, ABILITY_USES)
            if again.uses >= ABILITY_USES:
                watched.remove(again)
