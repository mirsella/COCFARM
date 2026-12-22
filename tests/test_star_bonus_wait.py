"""After a home battle the bot waits a few seconds for the Star Bonus window,
but only when that battle could have completed the bonus."""

import pytest

from farmbot import starbonus
from farmbot.bot import STAR_BONUS_WAIT, Bot


class Game:
    def __init__(self, window_opens):
        self.now, self.waited, self.window_opens = 0.0, 0.0, window_opens

    def has(self, name):
        return True

    def find(self, name):
        return object() if self.window_opens else None

    def clock(self):
        return self.now

    def wait(self, seconds, exact=False):
        self.now += seconds
        self.waited += seconds

    def refresh(self):
        pass


def _bot(before, window_opens=False):
    bot = Bot.__new__(Bot)
    bot.game = Game(window_opens)
    bot._bonus_before = before
    return bot


@pytest.mark.parametrize("before", [starbonus.Stars(5, 5), starbonus.Stars(0, 5), starbonus.Stars(1, 5)],
                         ids=["done", "none-earned", "four-short"])
def test_no_wait_when_the_battle_couldnt_complete_the_bonus(before):
    bot = _bot(before)
    assert bot._star_bonus_window() is False
    assert bot.game.waited == 0


@pytest.mark.parametrize("before", [starbonus.Stars(2, 5), starbonus.Stars(4, 5), None],
                         ids=["three-short", "one-short", "unread"])
def test_the_window_is_waited_for_when_it_can_open(before):
    bot = _bot(before)
    assert bot._star_bonus_window() is False
    assert bot.game.waited >= STAR_BONUS_WAIT


def test_an_open_window_is_seen():
    assert _bot(starbonus.Stars(4, 5), window_opens=True)._star_bonus_window() is True


def test_within_reach():
    assert [starbonus.Stars(e, 5).within_reach for e in range(6)] == [False, False, True, True, True, False]
