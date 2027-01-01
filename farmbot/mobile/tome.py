"""The Grand Warden's Eternal Tome, kept for the Town Hall's weapon.

His Tome makes the army immune for a few seconds. On the timer it went 13 to 15 s before the Town Hall woke
in two of the five battles filmed on 1 January. Here it waits until the Town Hall has woken with dragons
round it; the other heroes' abilities keep to the timer.
"""

import logging

import cv2
import numpy as np

from farmbot import armybar, human, scout

log = logging.getLogger(__name__)

AROUND = 55  # px either way of the Town Hall that are compared
AWAKE = 26  # mean change there: asleep 6 to 18, awake 30 and more
LOOKS = 3  # in a row: a spell or a falling wall changes it for a look or two
REACH = (
    240,
    180,
)  # px round it in which the dragons count as there (half the width, half the height)
DRAGONS = 400  # px as blue as a dragon's lightning, and not blue before the battle
STRUCK = 120  # px of flight: Lightning this near the Town Hall may have hit it, which wakes it
HURT = 0.5  # the Warden's own health at which it goes anyway
LATEST = 35.0  # s after the heroes went out at which it goes anyway
LOOK_EVERY = 0.4


def _blue(screen):
    hue, saturation, value = cv2.split(cv2.cvtColor(screen, cv2.COLOR_BGR2HSV))
    return ((hue >= 86) & (hue <= 104) & (saturation > 110) & (value > 190)).astype(
        np.uint8
    )


class Hall:
    """The Town Hall asleep, and what has become of it."""

    def __init__(self, calm, at, scale=1.0):
        """``calm``: the screen before the battle."""
        self.at, self.scale = at, scale
        self.asleep, self.was_blue = [], 0
        self._sleeps(calm)
        self.changed = self.same = 0  # looks in a row
        self.woke = None  # the clock when it did

    def settle(self, screen, struck):
        """After the Lightning on ``struck``. The countdown covers some Town Halls before the battle, smoke after
        the Lightning, and the view may be a few px off by then: only what differs from both has changed."""
        if all(scout._distance(self.at, spot) > STRUCK * self.scale for spot in struck):
            self._sleeps(screen)

    def _sleeps(self, screen):
        self.asleep.append(self._cut(screen, AROUND, AROUND).copy())
        blue = cv2.dilate(_blue(self._cut(screen, *REACH)), np.ones((9, 9), np.uint8))
        self.was_blue = np.maximum(self.was_blue, blue)

    def _cut(self, screen, across, down):
        x, y = self.at
        across, down = round(across * self.scale), round(down * self.scale)
        return screen[max(0, y - down) : y + down, max(0, x - across) : x + across]

    def look(self, screen, now):
        """Whether it's awake, on a new ``screen``. A spell that hid it for a while didn't wake it."""
        here = self._cut(screen, AROUND, AROUND)
        change = min(cv2.absdiff(here, asleep).mean() for asleep in self.asleep)
        self.changed, self.same = (self.changed + 1, 0) if change >= AWAKE else (0, self.same + 1)
        if self.same >= LOOKS:
            self.woke = None
        if self.woke is None and self.changed >= LOOKS:
            self.woke = now
            log.info("The Town Hall is awake")
        return self.changed >= LOOKS

    def dragons(self, screen):
        """Whether dragons fight round it."""
        new = _blue(self._cut(screen, *REACH)) & (1 - self.was_blue)
        return int(new.sum()) >= DRAGONS * self.scale**2


def watch(calm, at, scale):
    """The Town Hall at ``at``, or None: the abilities then go on the timer."""
    try:
        return Hall(calm, at, scale)
    except Exception:  # noqa: BLE001
        log.warning("The Town Hall can't be watched: the Tome goes on the timer", exc_info=True)
        return None


def _reason(screen, hall, now, health):
    """Why his Tome should go on this ``screen``, or None."""
    if hall.look(screen, now) and hall.dragons(screen):
        return "the Town Hall is awake, dragons round it"
    return f"his health is at {health:.0%}" if health is not None and health <= HURT else None


def fire(game, cfg, cards, warden, hall, since):
    """Fires the heroes' abilities, the Warden's when it's needed. ``since``: when the heroes went out.
    Returns the clock at which the Warden's went."""
    from farmbot.mobile import battles
    from farmbot.tasks import attack

    others = [card for card in cards if card != warden]
    varies = cfg.human.uses("battle_rhythm")
    times = human.ability_times(
        game.rng, len(others), cfg.attack.hero_ability_delay, varies
    )
    due = list(zip(human.order(game.rng, others, varies), times))
    fired, seen, missing = None, False, 0
    while due or fired is None:
        screen = game.refresh()
        now = game.clock()
        late = now - since >= LATEST
        if attack.took_reward(game, cfg) and not late and not (due and now - since >= due[0][1]):
            continue  # (a popup that stays: the abilities still go at their time)
        if attack.battle_over(game, cfg):
            break
        if any(game.has(button) and game.find(button) for button in (attack.T.TRY_AGAIN, attack.T.RELOAD)):
            break  # (the connection is lost: finish_battle deals with it)
        attack.cast_due(game, cfg)
        attack.ability_again(game, cfg)
        battles.look(game)
        while due and now - since >= due[0][1]:
            card = due.pop(0)[0]
            game.tap(*card.center)
            attack.watch_ability(game, card)
            game.wait(0.2)
        if fired is None:
            try:
                health = armybar.hero_health(screen, warden)
                why = _reason(screen, hall, now, health)
            except Exception as failure:  # noqa: BLE001
                log.warning("The Town Hall can't be watched: the Tome goes on the timer: %r", failure)
                health, why = None, "on the timer" if now - since >= cfg.attack.hero_ability_delay else None
            seen = seen or health is not None
            missing = missing + 1 if seen and health is None else 0
            if not why and missing >= LOOKS:
                why = "his health no longer shows"
            if not why and late:
                why = "time's up"
            if why:
                game.tap(*warden.center)
                attack.watch_ability(game, warden)
                fired = now
                log.info("Warden's Tome %.0f s after the heroes: %s", now - since, why)
        if due or fired is None:
            game.wait(LOOK_EVERY, exact=True)
    return fired
