"""Into the battle, and what's known of the base before the first troop."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from farmbot.armybar import Card
from farmbot.game import Game, Stopped, T
from farmbot.geometry import Point, Rect

if TYPE_CHECKING:
    from farmbot.config import AttackConfig

log = logging.getLogger("farmbot.tasks.attack")  # (its lines keep the name they had in attack.py)


class BaseRead:
    """What a battle fought for stars knows of its army and the base."""

    def __init__(self, kind: str | None = None, lure: Card | None = None, castle: Point | None = None,
                 air_defenses: list[Point] | None = None, electro_dragons: bool = False):
        self.kind = kind  # "air", "ground" or None (not known)
        self.lure = lure  # the lure troop's card, when there's one and the Clan Castle was found
        self.castle = castle
        self.air_defenses = air_defenses or []
        self.electro_dragons = electro_dragons

    @property
    def toward(self) -> list[Point]:
        """What the push faces: the Clan Castle when lured, else the Air Defenses for an air army."""
        if self.lure is not None and self.castle is not None:
            return [self.castle]
        return self.air_defenses if self.kind == "air" else []


@dataclass
class LootFront:
    """Where troops go toward the loot (see :func:`loot_front`)."""
    sides: list[str]  # the sides nearest the heaps of loot, troops split between them
    stretches: dict[str, list[Point]]  # each usable side's stretch nearest the loot (spare ones too)
    heaps: list[Point]  # where each heap of loot sits, biggest first
    spread: bool = False  # "By the base": the loot is all round it, so troops spread round every side


def confirm_area(title: Match) -> Rect:
    """Where the "Confirm Attack" question's own Attack! is, from its title
    (war and ranked alike): below the title and about as far either side
    as the title is wide, which leaves out the army window's Attack! behind
    it on a wide phone screen."""
    return Rect(title.x - title.w, title.y, 2 * title.w, round(1.3 * title.w))


CONFIRM = Rect(280, 250, 620, 410)  # the "Confirm Attack" question (war and ranked alike)
USED_WAIT = 120  # s more for the base once Confirm Attack is answered, and after a lost connection from then on


def into_battle(game: Game, timeout: float, who: str) -> bool:
    """From a war base's or Ranked Battle's Find a Match to the base on
    screen, as both go: the army's window (its own Attack!), then "Confirm
    Attack" (this is where one of the day's or the war's attacks is spent),
    and an obstructed layout's question if the game asks. True once the
    battle's End Battle shows. ``who``: "War" or "Ranked", for the log.

    From Confirm Attack on, the attack is used: a base that's slow to come,
    a "Connection lost" or a failed look is waited out (``USED_WAIT``),
    since whatever tidies up after giving up ends a battle that shows later."""
    from farmbot.tasks import attack as battle

    deadline = game.clock() + timeout
    used, lost = False, 0
    while game.clock() < deadline:
        game.wait(1.0, exact=True)
        try:
            game.refresh()
        except Stopped:
            raise
        except Exception as exc:  # noqa: BLE001 (looked at again, while there's time)
            if not used or game.clock() >= deadline:
                raise
            log.info("%s: a look at the screen failed (%s): still waiting for the base", who, exc)
            continue
        if lost < battle.TRY_AGAIN_TAPS and battle.reconnect(game, look=False):
            lost += 1
            if used:
                deadline = game.clock() + USED_WAIT
            continue
        if title := game.find(T.WAR_CONFIRM_TITLE):
            # Only its own green Attack!: a tap beside the question closes it.
            if game.click(T.WAR_CONFIRM_ATTACK, region=confirm_area(title)):
                log.debug("%s: confirmed the attack", who)
                if not used:
                    used, deadline = True, game.clock() + USED_WAIT
            continue
        if game.click(T.WAR_ARMY_ATTACK) or (game.has(T.ARMY_ATTACK) and game.click(T.ARMY_ATTACK)):
            log.debug("%s: the army's Attack!", who)
            continue
        if game.has(T.LAYOUT_OBSTRUCTED) and game.find(T.LAYOUT_OBSTRUCTED):
            from farmbot.tasks.village import attack_despite_obstructed_layout

            attack_despite_obstructed_layout(game)
            continue
        if game.find(T.END_BATTLE):
            return True
        if lost and game.find(T.BATTLE):  # (last: the village shows behind a ranked battle's windows)
            log.info("%s: the game came back in the village after the lost connection", who)
            return False
    return False



BATTLE_REFOCUS_SETTLE = 3.0  # back in front, the game takes a moment before it answers a pinch


def mend_slid_pinch(game: Game) -> bool:
    """A zoom-out that only dragged the map (the game thinks a finger is
    still down) leaves every tap of the battle unanswered too: before
    anything is deployed, the game is put in the background and brought
    back (it stays on this base, its timer running) and zoomed out again.
    True if the pinch works again; the bot reopens the game after the
    battle when it doesn't."""
    refocus = getattr(game.device, "refocus_app", None)
    if not game.pinch_pans or refocus is None or not game.package:
        return False
    log.info("Zooming out isn't working: putting the game in the background and back before deploying")
    try:
        refocus(game.package)
    except Exception as exc:  # noqa: BLE001 (the battle goes on as it is)
        log.info("Couldn't put the game in the background and back (%s)", exc)
        return False
    game.wait(BATTLE_REFOCUS_SETTLE)
    game.pinch_pans = False
    game.zoom_out(force=True)
    if game.pinch_pans:
        log.warning("Zooming out still moves the view; deploying as it is")
        return False
    log.info("Zooming out works again")
    return True


def is_dark_run(acfg: AttackConfig, for_stars: bool, war_map: bool = False) -> bool:
    """Whether the battle fought with ``acfg`` is a dark elixir run (see
    tasks/darkrun.py): never one fought for stars (war, ranked, the Star
    Bonus, the Clan Games) or for the league bonus. (The bot asks it before
    a search too: a run with nothing to bring home isn't started.)"""
    return acfg.dark_run and not (for_stars or war_map or acfg.league_bonus)
