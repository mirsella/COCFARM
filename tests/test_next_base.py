"""Going past a base that isn't wanted: the next one is looked for during the
pause after Next (search.next_delay), and its loot settles meanwhile."""

import random

import pytest

from farmbot import human
from farmbot.config import Config
from farmbot.tasks import search
from farmbot.tasks.search import Loot

from conftest import blank_screen, draw_button, draw_loot
from test_flow import NEXT_AT, next_presses

POOR, GOOD = (120_000, 90_000, 700), (450_000, 380_000, 2_000)
SHOT = 0.13  # s a screenshot takes


def base(loot, shade):
    screen = blank_screen()
    screen[300:600, 0:1600] = shade
    draw_button(screen, "buttons/next", *NEXT_AT)
    if loot:
        draw_loot(screen, *loot)
    return screen


@pytest.fixture
def after_next(make_game):
    """A poor base, then what ``after(s)`` shows s seconds after a tap on Next."""
    def make(after, shot=SHOT):
        tapped = []

        def screens(device):
            if next_presses(device) and tapped_at:
                result.setdefault("looks", []).append(game.clock() - tapped_at[0])
            game.clock.sleep(shot / 2)
            if next_presses(device) > len(tapped):
                tapped.append(tapped_at[0])
            screen = after(game.clock() - tapped[-1]) if tapped else base(POOR, 60)
            game.clock.sleep(shot / 2)
            return screen

        game, device = make_game(screens, on_tap=lambda x, y: tapped_at.insert(0, game.clock()))
        tapped_at = []
        judged = []
        result = {}

        def run():
            found = search.search(game, Config().search, Config().regions,
                                  lambda loot, ok: judged.append((loot, game.clock(), ok)))
            result["after"] = judged[-1][1] - tapped_at[0]
            return found

        return game, device, judged, run, result
    return make


def clouds(until, loot=GOOD):
    return lambda s: base(loot, 200) if s >= until else blank_screen()


def test_the_verdict_comes_as_the_pause_ends(after_next):
    _, device, _, run, result = after_next(clouds(1.4))
    assert run() == Loot(*GOOD)
    delay = Config().search.next_delay
    assert delay <= result["after"] <= delay + SHOT + 0.05  # (the check on a new screenshot, no more)
    assert next_presses(device) == 1


def test_a_base_that_shows_late_in_the_pause_gets_its_whole_settling_time(after_next):
    _, _, _, run, result = after_next(clouds(2.0))
    assert run() == Loot(*GOOD)
    showed = next(at for at in result["looks"] if at + SHOT / 2 >= 2.0) + SHOT
    settled = showed + search.LOOT_SETTLE + SHOT + search.LOOT_AGAIN + SHOT
    assert result["after"] == pytest.approx(settled) and settled < 3.5


def test_clouds_longer_than_the_pause_are_waited_out_as_before(after_next):
    _, _, _, run, result = after_next(clouds(6.0))
    assert run() == Loot(*GOOD)
    assert 6.0 + search.LOOT_SETTLE + search.LOOT_AGAIN <= result["after"] < 7.8


@pytest.mark.parametrize("still_up", [0.3, 0.9, 1.6, 2.8])
def test_the_base_before_is_never_taken_for_the_next(after_next, still_up):
    # It stays up a while after the tap (a slow PC); then the clouds, then the next.
    def after(s):
        return base(POOR, 60) if s < still_up else blank_screen() if s < still_up + 0.7 else base(GOOD, 200)

    _, _, judged, run, _ = after_next(after)
    assert run() == Loot(*GOOD)
    assert [loot for loot, _, _ in judged] == [Loot(*POOR), Loot(*GOOD)]


def test_next_missed_on_one_look_at_the_base_before_is_no_new_base(after_next):
    # Next pressed in isn't found for a moment, on a base that's still up as the pause ends.
    def after(s):
        if s < 0.5 or 2.9 <= s < 3.4:
            return blank_screen()
        return base(POOR, 60) if s < 2.9 else base(GOOD, 200)

    _, _, judged, run, _ = after_next(after)
    assert run() == Loot(*GOOD)
    assert [loot for loot, _, _ in judged] == [Loot(*POOR), Loot(*GOOD)]


def test_the_base_before_half_under_the_clouds_is_no_new_base(after_next):
    # A cloud over it: it looks another base, and its gold reads without its first digit.
    def after(s):
        if s < 2.8:
            return base((20_000, 90_000, 700), 150)
        return blank_screen() if s < 3.4 else base(GOOD, 200)

    _, _, judged, run, _ = after_next(after)
    assert run() == Loot(*GOOD)
    assert [loot for loot, _, _ in judged] == [Loot(*POOR), Loot(*GOOD)]


def test_counters_still_going_as_the_pause_ends_are_waited_for(after_next):
    def after(s):
        if s < 1.0:
            return blank_screen()
        share = min((s - 1.0) / 2.5, 1.0)  # (they count up until 3.5 s after the tap)
        return base(tuple(int(n * share) for n in GOOD), 200)

    _, _, judged, run, result = after_next(after)
    assert run() == Loot(*GOOD)
    assert len(judged) == 2 and result["after"] >= 3.5


def test_a_base_gone_again_as_its_loot_is_checked_is_waited_for(after_next):
    # (a connection lost: the next base up is another one)
    def after(s):
        if s < 1.0 or 2.2 < s < 4.0:
            return blank_screen()
        return base((900_000, 900_000, 9_000), 120) if s < 4.0 else base(GOOD, 200)

    _, _, judged, run, result = after_next(after)
    assert run() == Loot(*GOOD)
    assert len(judged) == 2 and result["after"] >= 4.0 + search.LOOT_SETTLE + search.LOOT_AGAIN


def test_a_slow_pc_is_looked_at_half_the_time_at_most(after_next):
    _, _, _, run, result = after_next(clouds(6.0), shot=0.6)
    assert run() == Loot(*GOOD)
    assert len([at for at in result["looks"] if at < Config().search.next_delay]) == 2


def test_a_slow_pc_is_no_slower_and_no_less_sure(after_next):
    _, _, judged, run, result = after_next(clouds(1.0), shot=1.2)
    assert run() == Loot(*GOOD)
    delay = Config().search.next_delay
    assert len(judged) == 2
    assert result["after"] <= delay + 3 * 1.2 + search.LOOT_SETTLE + search.LOOT_AGAIN + 0.05


def test_the_pause_is_as_long_as_before_with_the_habits_on(after_next):
    game, device, _, run, result = after_next(clouds(1.0))
    game.habits = {"waits"}
    game.tiredness = 1.1
    delays = []
    lingered = game.lingered
    game.lingered = lambda s: delays.append((s, lingered(s))) or delays[-1][1]
    run()
    pause = next(took for s, took in delays if s == Config().search.next_delay)
    assert pause >= Config().search.next_delay + 0.2  # (tired: 0.1 of 2 s more, and it lingers)
    assert pause <= result["after"] <= pause + SHOT + 0.05


def test_a_wait_and_a_lingered_one_are_the_same(make_game):
    game, _ = make_game(lambda d: blank_screen())
    game.habits, game.tiredness = {"waits"}, 1.2
    game.rng = random.Random(3)
    at = game.clock()
    game.wait(2.5)
    waited = game.clock() - at
    game.rng = random.Random(3)
    assert game.lingered(2.5) == pytest.approx(waited)
    rng = random.Random(3)
    assert waited == pytest.approx(human.linger(rng, 2.5) + human.tired(2.5, 1.2))
