"""What happened in each Home village battle, kept on the phone: pictures from the base to the result, the plan,
and the battle's own times. The app shows them in its history.

Each battle has a folder in ``battles``, named by its start in milliseconds: ``battle.json`` and its pictures.
A record is never worth a battle: what fails here is logged, and the battle goes on.
"""

import functools
import json
import logging
import shutil
import time
from pathlib import Path

import cv2

from farmbot import result
from farmbot.mobile.guards import PACKED

log = logging.getLogger(__name__)

FOLDER = "battles"
FILE = "battle.json"
KEPT = 40  # battles, of 1 to 3 MB each
EVERY = 5.0  # s between two pictures (most of the battle plays at 4x), twice that from the LATER one on
LATER = 14
MOST = 26  # pictures of one battle
WIDTH = 1000  # px
EARLY = 3.0  # s before the Town Hall woke: a Tome that went sooner went too early
OVER = 5.0  # s at the end: the result's own screens cover the Town Hall, which doesn't wake it
GOLD, RED, BLUE, GREEN = (74, 196, 255), (60, 60, 255), (255, 200, 60), (90, 220, 90)


def _safe(step):
    @functools.wraps(step)
    def safe(game, *args, **more):
        if getattr(game, "mobile", None) is None:
            return None
        try:
            return step(game, *args, **more)
        except Exception:  # noqa: BLE001
            log.warning("Battle record: %s failed", step.__name__, exc_info=True)
            return None

    return safe


def _going(game):
    return getattr(game, "battle", None)


class Battle:
    def __init__(self, folder, mode, clock):
        self.start, self.clock = int(time.time() * 1000), clock
        self.began = self.pictured = clock()
        self.folder = folder / str(self.start)
        self.folder.mkdir(parents=True)
        self.facts = dict(start=self.start, mode=mode, pictures=[])
        self.hall = None  # the Town Hall, watched for when it wakes
        self.short = dict(start=self.start, mode=mode, stars=None, damage=None)  # for the run's own list

    def picture(self, screen, name, **more):
        """Keeps ``screen``. ``name``: what it shows."""
        height = round(screen.shape[0] * WIDTH / screen.shape[1])
        file = f"{len(self.facts['pictures']):02d}.jpg"
        small = cv2.resize(screen, (WIDTH, height), interpolation=cv2.INTER_AREA)
        done, data = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 72])
        if not done:
            raise OSError("the picture couldn't be written")
        (self.folder / file).write_bytes(data.tobytes())
        self.pictured = self.clock()
        self.facts["pictures"].append(
            dict(file=file, shows=name, at=self.at(self.pictured), **more)
        )

    def at(self, clock):
        """``clock`` in seconds from the battle's start."""
        return None if clock is None else round(clock - self.began, 1)

    def write(self):
        new = self.folder / (FILE + ".new")
        new.write_text(json.dumps(self.facts), encoding="utf-8")
        new.replace(self.folder / FILE)


def _tidy(folder):
    """Only the last ``KEPT`` battles stay."""
    kept = sorted(
        (p for p in folder.iterdir() if p.is_dir() and p.name.isdigit()),
        key=lambda p: int(p.name),
    )
    for old in kept[:-KEPT]:
        shutil.rmtree(old)


@_safe
def begin(game, mode):
    """The base is on screen, nothing sent yet."""
    folder = Path(game.mobile.bot.config.home) / FOLDER
    game.battle = None
    battle = Battle(folder, mode, game.clock)
    game.battle = battle
    battle.picture(game.screen, "Base")
    battle.write()
    game.mobile.battles.append(battle.short)
    _tidy(folder)


@_safe
def plan(game, side, hall, entry, flanks, air, guards):
    """How the army goes in, drawn on the base."""
    battle = _going(game)
    if battle is None:
        return
    drawn = game.screen.copy()
    for at in air:
        cv2.circle(drawn, tuple(map(int, at)), 30, BLUE, 4)
    for _, at in guards:
        cv2.circle(drawn, tuple(map(int, at)), 26, RED, 4)
    for at in flanks:
        cv2.circle(drawn, tuple(map(int, at)), 12, GREEN, -1)
    cv2.circle(drawn, tuple(map(int, hall)), 40, GOLD, 5)
    cv2.arrowedLine(
        drawn, tuple(map(int, entry)), tuple(map(int, hall)), GREEN, 6, tipLength=0.08
    )
    battle.facts.update(
        side=side,
        hall=list(map(int, hall)),
        entry=list(map(int, entry)),
        guards=[kind for kind, _ in guards],
    )
    battle.picture(drawn, "Plan")
    battle.write()


@_safe
def note(game, **facts):
    battle = _going(game)
    if battle is not None:
        battle.facts.update(facts)


@_safe
def look(game):
    """A picture of the battle, once it's time for one, with the damage so far."""
    battle = _going(game)
    if battle is None or game.screen is None:
        return
    if battle.hall:
        battle.hall.look(game.screen, game.clock())
    taken = len(battle.facts["pictures"])
    wait = EVERY if taken < LATER else 2 * EVERY
    if taken >= MOST or game.clock() - battle.pictured < wait:
        return
    from farmbot.attackparts.ending import battle_hud, damage_font

    font = damage_font(game)
    damage = (
        result.overall_damage(game.screen, font, *battle_hud(game))
        if font is not None
        else None
    )
    battle.picture(game.screen, "Battle", damage=damage)
    battle.write()


@_safe
def abilities(game, since, tome, hall):
    """When the heroes went out and the Warden's Tome went. ``hall`` is watched on."""
    battle = _going(game)
    if battle is not None:
        battle.hall = hall
        battle.facts.update(heroes=battle.at(since), tome=battle.at(tome))


@_safe
def end(game):
    """The result is on screen, read into ``game.last_result``."""
    battle, game.battle = _going(game), None
    if battle is None:
        return
    found = game.last_result
    facts = battle.facts
    facts.update(
        seconds=battle.at(game.clock()),
        stars=found.stars if found else None,
        damage=found.damage if found else None,
    )
    woke = battle.at(battle.hall.woke) if battle.hall else None
    facts["woke"] = woke if woke is not None and woke < facts["seconds"] - OVER else None
    facts["why"] = why(facts)
    battle.picture(game.screen, "Result")
    battle.write()
    battle.short.update(stars=facts["stars"], damage=facts["damage"])
    log.info(
        "Battle record %s: %s",
        battle.start,
        json.dumps({k: v for k, v in facts.items() if k != "pictures"}),
    )


def why(facts):
    """What kept the battle from three stars, as far as it's known."""
    stars, damage = facts.get("stars"), facts.get("damage")
    if stars is None or stars >= 3:
        return []
    said = []
    # (A star each for the Town Hall, for half the base and for all of it.)
    if stars == 0 or stars == 1 and damage is not None and damage >= 50:
        said.append("The Town Hall stood.")
    elif stars == 2:
        said.append("The Town Hall fell, but not the whole base.")
    if len(facts.get("guards", ())) >= PACKED:
        said.append(f"{len(facts['guards'])} strong defenses surrounded the Town Hall.")
    left = facts.get("air_left")
    if left:
        said.append(
            "1 Air Defense survived the Lightning."
            if left == 1
            else f"{left} Air Defenses survived the Lightning."
        )
    tome, woke = facts.get("tome"), facts.get("woke")
    if tome is not None and woke is not None and woke - tome > EARLY:
        said.append("The Warden's Tome went before the Town Hall woke.")
    return said
