"""A dark elixir run: Lightning on the Dark Elixir Drills, one at a time."""

import contextlib
import logging
import math

import numpy as np
import pytest

from farmbot import armybar, buildings, commander, darkelixir, lootspots, redline, roles
from farmbot.armybar import Card
from farmbot.config import Config
from farmbot.darkelixir import DRILL, STORAGE, Found
from farmbot.device import DeviceError, GameNotInstalled, GaveUp
from farmbot.game import GameNotInFront, Stopped, T
from farmbot.tasks import attack, darkrun
from farmbot.tasks.search import Loot

from conftest import blank_screen, draw_button
from test_plan import CountingBattle, sides_of
from test_redline import base_screen

A, B = (900, 300), (1100, 400)  # two drills on open map
UNDER_BUTTONS = (563, 680)  # where the boost buttons are
ZAPS = Card(800, 890, 765, 870, "spell", 100.0)
RAGES = Card(400, 490, 765, 870, "spell", 100.0)


@pytest.fixture
def battle(make_game, monkeypatch):
    """A battle whose bar and loot are said by the test. ``battle(dark,
    count)``: the dark elixir at each reading (an int; None: the loot isn't
    read; a ``Loot`` as it is) and the Lightnings brought. The spots cast on
    are in ``battle.casts``, the seconds waited before each reading in
    ``battle.read_at``."""
    def start(dark=(), count=9, card=ZAPS, screens=lambda d: blank_screen()):
        game, device = make_game(screens)
        readings = iter(dark)
        start.casts, start.read_at, start.device = [], [], device

        def loot(game, cfg):
            start.read_at.append(game.clock())
            value = next(readings, "none left")
            if value == "none left":
                pytest.fail("one reading too many")  # (no Exception: zap doesn't take it for a failure of its own)
            return Loot(500_000, 500_000, value) if isinstance(value, int) else value

        def cast(game, used, spot, cfg):
            assert used == ZAPS
            start.casts.append(spot)

        def burst(game, used, spot, count, cfg):
            assert used == ZAPS
            start.casts += [spot] * count

        monkeypatch.setattr(attack, "cast_burst", burst)
        monkeypatch.setattr(darkrun, "_lightning_card", lambda game, cfg: card)
        monkeypatch.setattr(armybar, "is_spent", lambda screen, card, cfg: False)  # (nothing is drawn on the bar)
        monkeypatch.setattr(attack, "read_count", lambda game, used, cfg: count)
        monkeypatch.setattr(attack, "loot_left", loot)
        monkeypatch.setattr(attack, "cast_one", cast)
        return game
    return start


def one():
    """Lightning one at a time, with a look at what each brought."""
    cfg = Config()
    cfg.attack.dark_lightning = 0
    return cfg


# dark = the base's dark elixir at each reading, the first before any Lightning
@pytest.mark.parametrize("dark, count, drills, casts", [
    ([3000, 2600, 2200, 2200], 9, [A], [A, A, A]),                   # hit until it stops giving
    ([3000, 3000, 2500, 2500], 9, [A, B], [A, B, B]),                # nothing in A: on to B
    ([9000, 8000, 7000, 6000, 5000, 4000], 9, [A], [A, A, A, A]),    # never more than 4 on one
    ([3000, 2600, 2200], 2, [A, B], [A, A]),                         # the card runs out
    ([3000, None, 3000], 9, [A, B], [A, B]),                         # not read: no drop
    ([3000, 3400, 3400], 9, [A, B], [A, B]),                         # more than before is a misread
    ([3000, 3400, 3200], 9, [A, B], [A, B]),                         # ...and never what the next is compared with
    ([3000, 0, 3000], 9, [A, B], [A, B]),                            # dark elixir alone not read comes as 0
    ([None, 3000, 2600, 2600], 9, [A, B], [A, B, B]),                # not read at first: the next one is the start
    ([9000, 8000, 7101, 6601, 6601], 9, [A, B], [A, A, B, B]),       # under 90% of the last: its last one
    ([9000, 8000, 7100, 7100], 9, [A], [A, A, A]),                   # 90% of it: as good as the same
    ([9000, 8000, 7500, 6500, 6500], 9, [A, B], [A, A, B, B]),       # each drill by its own Lightnings
    ([3000, 2801, 2801], 9, [A, B], [A, B]),                         # under 200: little in it
    ([3000, 2800, 2600, 2600], 9, [A], [A, A, A]),                   # 200 goes on
    # A drop of more than a quarter is read once more, on a new screen:
    ([4000, 300, 3600, 3200, 3200], 9, [A], [A, A, A]),              # cut off: the higher one counts
    ([4000, 3600, 360, 3200, 3200], 9, [A], [A, A, A]),              # ...at any Lightning
    ([4000, 2800, 2800, 2800], 9, [A], [A, A]),                      # the same again: that's what it brought
    ([4000, 2800, 2750, 2750], 9, [A], [A, A]),
    ([4000, 3000, 2900], 9, [A], [A, A]),                            # a quarter: once is enough
    ([4000, 300, None, 3600, 3600], 9, [A, B], [A, B, B]),           # the second one not read: neither counts
    ([4000, 300, 0, 3600, 3600], 9, [A, B], [A, B, B]),
    ([4000, 300, 4400, 3600, 3600], 9, [A, B], [A, B, B]),           # ...nor one higher than before
])
def test_lightning_goes_on_while_the_dark_elixir_drops(battle, dark, count, drills, casts):
    game = battle(dark, count)
    assert darkrun.zap(game, one(), drills).cast == len(casts)
    assert battle.casts == casts


def test_each_reading_is_of_a_new_screen_once_the_bolts_have_landed(battle, monkeypatch):
    game = battle([3000, 2600, 2600])
    fresh = []
    loot, refresh = attack.loot_left, game.refresh
    monkeypatch.setattr(game, "refresh", lambda: fresh.append(1) or refresh())

    def read(game, cfg):
        assert fresh, "the loot read off an old screen"
        fresh.clear()
        return loot(game, cfg)

    monkeypatch.setattr(attack, "loot_left", read)
    assert darkrun.zap(game, one(), [A]).cast == 2
    first, second, third = battle.read_at
    assert second - first >= darkrun.STRIKE_WAIT - 0.01 and third - second >= darkrun.STRIKE_WAIT - 0.01


def test_a_count_not_read_goes_by_the_card_greying_out(battle, monkeypatch):
    game = battle([3000, 2600, 2200], count=None)
    monkeypatch.setattr(armybar, "is_spent", lambda screen, card, cfg: len(battle.casts) == 2)
    assert darkrun.zap(game, one(), [A, B]).cast == 2
    assert battle.casts == [A, A]


def test_a_count_read_too_high_stops_at_the_grey_card(battle, monkeypatch):
    game = battle([3000, 2600, 2200], count=9)
    monkeypatch.setattr(armybar, "is_spent", lambda screen, card, cfg: len(battle.casts) == 2)
    assert darkrun.zap(game, one(), [A, B]).cast == 2
    assert battle.casts == [A, A]


@pytest.mark.parametrize("dark, says", [
    ([3000, 2600, 2600], "2 Lightning(s) on the drill at (900, 300), 400 dark elixir: empty"),
    ([3000, 3000], "1 Lightning(s) on the drill at (900, 300), 0 dark elixir: empty"),
    ([3000, 2850], "1 Lightning(s) on the drill at (900, 300), 150 dark elixir: little in it"),
    ([9000, 8000, 7300], "2 Lightning(s) on the drill at (900, 300), 1700 dark elixir: destroyed or used up"),
    ([4000, 300, 3600, 3600], "2 Lightning(s) on the drill at (900, 300), 400 dark elixir: empty"),
    ([4000, 300, None], "1 Lightning(s) on the drill at (900, 300), dark elixir not read"),
    ([9000, 8000, 7000, 6000, 5000],
     "4 Lightning(s) on the drill at (900, 300), 4000 dark elixir: the most one drill gets"),
    ([3000, None], "1 Lightning(s) on the drill at (900, 300), dark elixir not read"),
    ([3000, 0], "1 Lightning(s) on the drill at (900, 300), dark elixir not read"),
    ([3000, 3400], "1 Lightning(s) on the drill at (900, 300), dark elixir not read"),  # (it never goes up)
    ([None, 3000], "1 Lightning(s) on the drill at (900, 300), dark elixir not read"),  # nothing to compare with
    ([3000, 2600, None], "2 Lightning(s) on the drill at (900, 300), 400 dark elixir, then not read"),
])
def test_the_log_tells_an_empty_drill_from_a_reading_that_failed(battle, caplog, dark, says):
    caplog.set_level(logging.INFO)
    darkrun.zap(battle(dark), one(), [A])
    assert [r.getMessage() for r in caplog.records if "on the drill" in r.getMessage()] == [f"Dark elixir run: {says}"]


def test_the_log_says_when_the_lightning_ran_out(battle, caplog):
    caplog.set_level(logging.INFO)
    darkrun.zap(battle([5000, 4000], count=1), one(), [A, B])
    assert "1 Lightning(s) on the drill at (900, 300), 1000 dark elixir: no Lightning left" in caplog.text


# Live, 22 December: what each Lightning brought, all three on one drill (the third destroyed it). Then four
# Lightnings and a second drill, which gives 500 (made up: it was never hit).
@pytest.mark.parametrize("base, brought, casts, why", [
    (24_856, (1_946, 1_948, 1_462), [A, A, A, B], "5356 dark elixir: destroyed or used up"),
    (10_801, (56, 56, 38), [A, B, B, B], "56 dark elixir: little in it"),
    (9_673, (1_080, 1_080, 720), [A, A, A, B], "2880 dark elixir: destroyed or used up"),
])
def test_the_live_battles_with_a_fourth_lightning_and_a_second_drill(battle, monkeypatch, caplog, base, brought,
                                                                     casts, why):
    caplog.set_level(logging.INFO)
    game = battle(count=4)
    monkeypatch.setattr(attack, "loot_left", lambda game, cfg: Loot(
        1, 1, base - sum(brought[:battle.casts.count(A)]) - 500 * battle.casts.count(B)))
    assert darkrun.zap(game, one(), [A, B]).cast == 4
    assert battle.casts == casts and why in caplog.text


@pytest.mark.parametrize("each, count, drills, shared", [
    (4, 11, 3, [4, 4, 3]),
    (4, 13, 3, [4, 4, 4]),  # (what's over is kept)
    (4, 11, 1, [4]),
    (3, 11, 3, [3, 3, 3]),
    (3, 7, 3, [3, 3, 1]),  # the surest drills first
    (3, 2, 2, [2, 0]),
    (1, 11, 3, [1, 1, 1]),
    (8, 11, 3, [8, 3, 0]),
    (4, 0, 2, [0, 0]),
])
def test_how_the_lightnings_are_shared(each, count, drills, shared):
    assert darkrun.shares(count, drills, each) == shared


def test_three_on_each_drill_unless_set_otherwise(battle):
    assert Config().attack.dark_lightning == 3
    game = battle([9000, 8000], 11)
    assert darkrun.zap(game, Config(), [A, B]).cast == 6 and battle.casts == [A] * 3 + [B] * 3


@pytest.mark.parametrize("each, fine", [(-1, False), (0, True), (8, True), (9, False)])
def test_the_lightnings_a_drill_can_be_given(each, fine):
    cfg = Config()
    cfg.attack.dark_lightning = each
    with contextlib.nullcontext() if fine else pytest.raises(ValueError, match="dark_lightning"):
        cfg.validate()


def fast(how=4, **settings):
    cfg = Config()
    cfg.human.enabled = False
    cfg.attack.dark_lightning = how
    for name, value in settings.items():
        setattr(cfg.attack, name, value)
    return cfg


@pytest.mark.parametrize("how, count, drills, casts", [
    (4, 11, [A, B], [A] * 4 + [B] * 4),
    (3, 11, [A, B], [A] * 3 + [B] * 3),
    (4, 5, [A, B], [A] * 4 + [B]),
    (6, 11, [A, B], [A] * 6 + [B] * 5),
    (4, 6, [UNDER_BUTTONS, A], [A] * 4),  # (shared over the drills it can aim at)
    (3, None, [A, B], [A, B] * 3),  # count not read: in rounds
    (4, None, [A, B], [A, B] * 4),
])
def test_fast_lightnings_go_down_without_a_look_between(battle, caplog, how, count, drills, casts):
    caplog.set_level(logging.INFO)
    game = battle([9000, 8000], count)  # (read before the first and after the last, no more)
    began = game.clock()
    done = darkrun.zap(game, fast(how), drills)
    assert battle.casts == casts and done.cast == len(casts) and done.whole
    assert darkrun.STRIKE_WAIT <= battle.read_at[1] - began < darkrun.STRIKE_WAIT + 1  # the bolts waited for once
    assert "1000 dark elixir" in caplog.text


@pytest.mark.parametrize("count", [None, 11])
def test_fast_lightnings_stop_at_the_grey_card(battle, monkeypatch, count):
    game = battle([9000, 8000], count)
    monkeypatch.setattr(armybar, "is_spent", lambda screen, card, cfg: len(battle.casts) >= 3)
    done = darkrun.zap(game, fast(4), [A, B])
    assert battle.casts == ([A, B, A] if count is None else [A] * 4) and not done.left


def test_each_look_at_the_card_is_on_a_new_screen(battle, monkeypatch):
    game = battle([9000, 8000], None)
    fresh = []
    refresh, burst = game.refresh, attack.cast_burst
    monkeypatch.setattr(game, "refresh", lambda: fresh.append(1) or refresh())
    monkeypatch.setattr(attack, "cast_burst", lambda *args: (burst(*args), fresh.clear()))
    monkeypatch.setattr(armybar, "is_spent", lambda *args: False if fresh else pytest.fail("an old screen"))
    assert darkrun.zap(game, fast(3), [A]).cast == 3


@pytest.mark.parametrize("dark", [[None, 8000], [9000, None], [9000, 9500]])
def test_fast_lightnings_go_on_with_the_dark_elixir_not_read(battle, caplog, dark):
    caplog.set_level(logging.INFO)
    assert darkrun.zap(battle(dark), fast(3), [A]).cast == 3
    assert "3 Lightning(s) on 1 drill(s), dark elixir not read" in caplog.text


def test_a_burst_taps_the_card_once_and_never_more_than_asked(make_game):
    game, device = make_game(lambda d: blank_screen())
    game.refresh()
    attack.cast_burst(game, ZAPS, A, 4, fast())
    assert len(device.taps) == 5 and math.dist(device.taps[0], ZAPS.center) < 60
    assert all(math.dist(p, A) < 8 for p in device.taps[1:])


def test_stop_ends_it_between_two_lightnings(battle, monkeypatch):
    game = battle([3000, 2600, 2200])
    cast = attack.cast_one
    monkeypatch.setattr(attack, "cast_one", lambda *args: (cast(*args), game.stop_event.set()))
    with pytest.raises(Stopped):
        darkrun.zap(game, one(), [A])
    assert battle.casts == [A]


def fails(*args, **kw):
    raise ValueError("broken")


@pytest.mark.parametrize("where, name", [(darkrun, "aimable"), (darkrun, "_lightning_card"), (attack, "read_count"),
                                         (attack, "loot_left"), (armybar, "is_spent")])
def test_a_failure_before_the_first_lightning_casts_nothing(battle, monkeypatch, caplog, where, name):
    game = battle([3000])
    monkeypatch.setattr(where, name, fails)
    monkeypatch.setattr(attack, "scroll_bar", lambda *args, **kw: False)
    assert darkrun.zap(game, one(), [A]) == darkrun.Zapped()
    assert battle.casts == [] and "broken" in caplog.text


@pytest.mark.parametrize("used_up", [False, True])
def test_a_failure_after_a_lightning_still_says_which_card(battle, monkeypatch, caplog, used_up):
    game = battle([3000, 2600])
    read = attack.loot_left
    monkeypatch.setattr(attack, "loot_left", lambda *args: read(*args) if len(battle.casts) < 2 else fails())
    monkeypatch.setattr(armybar, "is_spent", lambda *args: used_up and len(battle.casts) == 2)
    monkeypatch.setattr(attack, "scroll_bar", lambda *args, **kw: False)
    assert darkrun.zap(game, one(), [A]) == darkrun.Zapped(2, ZAPS, 0, not used_up)
    assert "broken" in caplog.text


def test_a_card_that_cant_be_looked_at_counts_as_not_used_up(battle, monkeypatch):
    game = battle([3000, 2600])
    monkeypatch.setattr(armybar, "is_spent", lambda *args: fails() if battle.casts else False)
    monkeypatch.setattr(attack, "scroll_bar", fails)  # (nor does putting the bar back stop the attack)
    assert darkrun.zap(game, one(), [A]) == darkrun.Zapped(1, ZAPS, 0, True)


@pytest.mark.parametrize("error", [Stopped(), DeviceError("gone"), GaveUp("gone"), GameNotInFront("crashed"),
                                   GameNotInstalled("gone")])
def test_stop_a_crash_and_a_lost_emulator_end_the_attack_as_ever(battle, monkeypatch, error):
    def ends(*args):
        raise error

    game = battle([3000])
    monkeypatch.setattr(attack, "cast_one", ends)
    monkeypatch.setattr(attack, "scroll_bar", lambda *args, **kw: pytest.fail("the bar was swiped"))
    with pytest.raises(type(error)):
        darkrun.zap(game, one(), [A])


def test_a_drill_under_a_button_is_never_aimed_at(battle, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    game = battle([3000])
    monkeypatch.setattr(darkrun, "_lightning_card", lambda game, cfg: pytest.fail("no use for the card"))
    assert darkrun.zap(game, one(), [UNDER_BUTTONS]).cast == 0
    assert battle.casts == [] and battle.device.taps == []
    assert "button" in caplog.text
    game = battle([3000, 3000])
    assert darkrun.zap(game, one(), [UNDER_BUTTONS, A]).cast == 1
    assert battle.casts == [A]


@pytest.mark.parametrize("at, fine", [
    (A, True),
    ((100, 100), False),  # the loot
    (UNDER_BUTTONS, False),
    ((563, 657), False),  # just over the buttons' box: a tap lands a few px off
    ((1900, 600), False),  # the speed button
    ((1000, 735), False),  # so near the troop bar that a spell is moved off it
    ((20, 400), False),  # the screen's edge
])
def test_where_a_lightning_may_go(battle, at, fine):
    game = battle()
    game.refresh()
    assert darkrun.aimable(at, game, Config()) is fine


def test_nothing_at_or_under_the_battle_buttons_is_aimed_at(battle):
    def screens(device):
        screen = blank_screen()
        draw_button(screen, "buttons/end_battle", 40, 500)
        return screen

    game, cfg = battle(screens=screens), one()
    game.refresh()
    top = attack.button_row_top(game)
    assert not darkrun.aimable((1000, top), game, cfg)
    assert not darkrun.aimable((1000, top + 60), game, cfg)
    assert darkrun.aimable((1000, top - 20), game, cfg)


def scouted(width, end, following):
    """A base being scouted, the buttons where they are on real screens this
    wide (``end``, ``following``: End Battle's and Next's pictures; None: not found)."""
    screen = np.full((920, width, 3), blank_screen()[0, 0], np.uint8)
    for name, at in (("buttons/end_battle", end), ("buttons/next", following)):
        if at:
            draw_button(screen, name, *at)
    return lambda device: screen


# As measured, 22 December. (To the pixel: 1177 wide, Next at (1039, 671); the drawn ones aren't found at odd sizes.)
NARROW, WIDE = (1178, (30, 718), (1040, 672)), (2000, (160, 680), (1730, 628))


@pytest.mark.parametrize("shown, at, fine", [
    (NARROW, (685, 711), True),  # live: a drill between Boost Heroes and Next, with nothing over it
    (NARROW, (800, 700), True),
    (NARROW, (900, 650), True),
    (NARROW, (285, 670), True),  # above the row
    (NARROW, (100, 712), False),  # End Battle (17-170, from y 708)
    (NARROW, (176, 712), False),  # between it and Boost Army
    (NARROW, (285, 712), False),  # Boost Army (183-387)
    (NARROW, (500, 712), False),  # Boost Heroes (405-610)
    (NARROW, (625, 712), False),  # just beside it
    (NARROW, (500, 696), False),  # just above it
    (NARROW, (1000, 700), False),  # Next (954-1168, from y 660)
    (NARROW, (940, 700), False),  # just beside it
    (NARROW, (980, 648), False),  # just above it
    (NARROW, (1100, 600), False),  # the speed button
    (NARROW, (685, 725), False),  # so near the troop bar that a spell is moved off it
    (NARROW, (685, 850), False),  # on it
    (NARROW, (100, 100), False),  # the loot
    (WIDE, (1000, 700), True),
    (WIDE, (1500, 700), True),
    (WIDE, (225, 690), False),  # End Battle (145-306, from y 666)
    (WIDE, (660, 690), False),  # Boost Heroes (552-764)
    (WIDE, (780, 690), False),  # just beside it
    (WIDE, (1650, 690), False),  # Next (1640-1864, from y 616)
    (WIDE, (1620, 690), False),  # just beside it
])
def test_only_the_buttons_themselves_are_kept_clear_of(battle, shown, at, fine):
    game = battle(screens=scouted(*shown))
    game.refresh()
    assert darkrun.aimable(at, game, Config()) is fine


def test_the_buttons_pictures_are_as_wide_as_when_the_buttons_were_measured(real_vision):
    widths = {button: {name: picture.shape[1] for name, picture in real_vision.library.get(button)}
              for button in (T.END_BATTLE, T.NEXT)}
    assert [sorted(w.values()) for w in widths.values()] == [[130, 130, 135], [100]], (
        f"The pictures of End Battle or Next changed (their widths now: {widths}). darkrun.ROW_RIGHT and "
        "darkrun.NEXT_LEFT count from the left edge of these pictures as they were. Measure both again on a base "
        "being scouted (a screen 920 px high, one narrow and one wide): ROW_RIGHT from the left edge of the End "
        "Battle match to the right end of Boost Heroes, NEXT_LEFT from the left end of the Next button to the left "
        "edge of its match. Then put the new widths here.")


@pytest.mark.parametrize("end, following", [(None, None), (NARROW[1], None), (None, NARROW[2])])
def test_with_a_button_not_found_the_whole_row_is_kept_clear_of(battle, end, following):
    game = battle(screens=scouted(NARROW[0], end, following))
    game.refresh()
    assert not darkrun.aimable((685, 711), game, Config())
    assert darkrun.aimable((685, 600), game, Config())


def test_a_box_of_your_own_is_kept_clear_of_too(battle):
    game, cfg = battle(screens=scouted(*NARROW)), one()
    game.refresh()
    cfg.zone.exclude.append([600, -240, 200, 60])
    assert not darkrun.aimable((685, 711), game, cfg)
    assert darkrun.aimable((850, 711), game, cfg)


def test_no_lightning_in_the_army_says_so_and_casts_nothing(battle, caplog):
    caplog.set_level(logging.INFO)
    game = battle([3000], card=None)
    assert darkrun.zap(game, one(), [A, B]).cast == 0
    assert battle.casts == [] and battle.device.taps == []
    assert "no Lightning" in caplog.text


@pytest.fixture
def bar(make_game, monkeypatch):
    """A troop bar in screenfuls: ``bar(pages)``, each the spell cards on it
    by name. The swipes are in ``bar.swipes``."""
    def start(*pages, fits=False):
        game, _ = make_game(lambda d: blank_screen())
        game.bar_page = 0
        start.swipes = []

        def scroll(game, cfg, forward=True):
            page = game.bar_page + (1 if forward else -1)
            start.swipes.append("on" if forward else "back")
            if not 0 <= page < len(pages):
                return False
            game.bar_page = page
            return True

        monkeypatch.setattr(attack, "bar_fits", lambda game, cfg: fits)
        monkeypatch.setattr(attack, "scroll_bar", scroll)
        monkeypatch.setattr(attack, "_bar_cards", lambda game, cfg: list(pages[game.bar_page]))
        monkeypatch.setattr(roles, "identify", lambda screen, cards, known: {
            c: name for c, name in pages[game.bar_page].items() if c in cards and name})
        monkeypatch.setattr(armybar, "is_spent", lambda screen, card, cfg: False)
        monkeypatch.setattr(attack, "read_count", lambda game, card, cfg: 9)
        monkeypatch.setattr(attack, "loot_left", lambda game, cfg: Loot(1, 1, 3000))
        monkeypatch.setattr(attack, "cast_one", lambda game, card, spot, cfg: start.swipes.append((card, spot)))
        return game
    return start


def test_lightning_past_the_edge_of_the_bar_is_found_and_the_bar_put_back(bar):
    game = bar({RAGES: "rage_spell"}, {ZAPS: "lightning_spell"})
    assert darkrun.zap(game, one(), [A]).cast == 1
    assert bar.swipes == ["on", (ZAPS, A), "back"]
    assert game.bar_page == 0


def test_a_bar_without_lightning_is_put_back_too(bar):
    game = bar({RAGES: "rage_spell"}, {RAGES: "rage_spell"})
    assert darkrun.zap(game, one(), [A]).cast == 0
    assert bar.swipes == ["on", "on", "back"]
    assert game.bar_page == 0


def test_a_failure_puts_the_bar_back_too(bar, monkeypatch):
    game = bar({RAGES: "rage_spell"}, {ZAPS: "lightning_spell"})
    monkeypatch.setattr(attack, "loot_left", lambda game, cfg: fails() if len(bar.swipes) > 1 else Loot(1, 1, 3000))
    assert darkrun.zap(game, one(), [A]) == darkrun.Zapped(1, ZAPS, 1, True)
    assert bar.swipes == ["on", (ZAPS, A), "back", "back"]  # (the last one shows it's at its start)
    assert game.bar_page == 0


def test_a_swipe_that_failed_half_way_is_put_back(bar, monkeypatch):
    # It moved, but that wasn't seen: the bar isn't where ``bar_page`` says.
    game = bar({RAGES: "rage_spell"}, {ZAPS: "lightning_spell"})
    at = [0]

    def scroll(game, cfg, forward=True):
        if forward:
            at[0] = 1
            fails()
        moved, at[0] = at[0] > 0, 0
        return moved

    monkeypatch.setattr(attack, "scroll_bar", scroll)
    assert darkrun.zap(game, one(), [A]) == darkrun.Zapped() and at == [0]


@pytest.mark.parametrize("name, casts", [("lightning_spell", 1), ("rage_spell", 0), (None, 0)])
def test_a_bar_all_on_show_isnt_swiped(bar, name, casts):
    game = bar({ZAPS: name}, fits=True)
    assert darkrun.zap(game, one(), [A]).cast == casts
    assert bar.swipes == [(ZAPS, A)] * casts


def test_no_drills_touches_neither_the_bar_nor_the_map(battle, monkeypatch):
    game = battle()
    monkeypatch.setattr(darkrun, "_lightning_card", lambda game, cfg: pytest.fail("the bar was looked at"))
    monkeypatch.setattr(attack, "scroll_bar", lambda *args, **kw: pytest.fail("the bar was swiped"))
    assert darkrun.zap(game, one(), []).cast == 0
    assert battle.casts == [] and battle.device.taps == []


def test_is_lightning_goes_by_the_cards_name():
    names = {ZAPS: "lightning_spell", RAGES: "rage_spell"}
    assert darkrun.is_lightning(ZAPS, names)
    assert not darkrun.is_lightning(RAGES, names)
    assert not darkrun.is_lightning(ZAPS, {})


def test_a_finder_that_fails_finds_nothing(make_game, monkeypatch, caplog):
    def fails(vision, screen):
        raise ValueError("broken picture")

    game, _ = make_game(lambda d: blank_screen())
    monkeypatch.setattr(darkelixir, "find", fails)
    assert darkrun.look(game) == ([], None)
    assert "broken picture" in caplog.text


def test_stop_is_not_taken_for_a_finder_that_failed(make_game, monkeypatch):
    def stopped(vision, screen):
        raise Stopped

    game, _ = make_game(lambda d: blank_screen())
    monkeypatch.setattr(darkelixir, "find", stopped)
    with pytest.raises(Stopped):
        darkrun.look(game)


def test_look_gives_the_drills_surest_first_and_the_storage(make_game, monkeypatch):
    shown = np.full_like(blank_screen(), 90)
    game, _ = make_game(lambda d: shown)
    game.screen = blank_screen()  # (an old one)

    def find(vision, screen):
        assert vision is game.vision and (screen == 90).all()
        return [Found(DRILL, B, 0.9), Found(STORAGE, (1000, 350), 0.8), Found(DRILL, A, 0.6)]

    monkeypatch.setattr(darkelixir, "find", find)
    assert darkrun.look(game) == ([B, A], (1000, 350))
    monkeypatch.setattr(darkelixir, "find", lambda vision, screen: [])
    assert darkrun.look(game) == ([], None)


# -- in attack() ---------------------------------------------------------------------------
ARCHERS, GIANTS = ("troop", 24, "archer"), ("troop", 4, "giant")
LIGHTNING, RAGE, QUAKES = ("spell", 5, "lightning_spell"), ("spell", 2, "rage_spell"), ("spell", 4, "earthquake_spell")
BY_NE, BY_SW = (1060, 250), (560, 480)  # inside the base, by its top-right and its bottom-left side
DRILL_AT = (950, 420)


class Raid:
    """An attack fought through the real ``attack()`` on a drawn base: the
    ``pages`` of its troop bar are cards of (kind, count, unit), and what
    the finder sees and what an emulator would answer are said here. What
    happened, in order, is in ``events`` ("look", "zap", "swipe on") and
    ``drops`` (the unit and where its taps went)."""

    def __init__(self, make_game, monkeypatch, *pages, found=(), dark=True, zap=None, spells="auto", ends=True,
                 stand_ins=True, **settings):
        self.pages = [CountingBattle([card[:2] for card in page]) for page in pages]
        self.names = [[card[2] for card in page] for page in pages]
        self.events, self.drops, self.fronts, self.pictures = [], [], [], 0
        self.found = [list(found)]  # (what each look sees; the last one again and again)
        self.unnamed = set()  # units no picture tells apart
        self.line = redline.detect(base_screen(), Config().redline)

        def tap(x, y):
            at = self.game.bar_page
            sim, before = self.pages[at], len(self.pages[at].deployed)
            sim.tap(x, y)
            if len(sim.deployed) > before:
                name = self.names[at][sim.selected]
                self.drops.append((name, (x, y)))
                if not self.events or self.events[-1] != name:
                    self.events.append(name)

        def screen(device):
            shown = base_screen()
            self.pages[getattr(self.game, "bar_page", 0)].draw(shown)
            if ends:
                draw_button(shown, "buttons/return_home", 1400, 300)
            return shown

        def look(vision, shot):
            self.events.append("look")
            seen = self.found[0] if len(self.found) == 1 else self.found.pop(0)
            if isinstance(seen[0] if seen else None, Exception):
                raise seen[0]
            return seen

        def scroll(game, cfg, forward=True):
            on = game.bar_page + (1 if forward else -1)
            if not 0 <= on < len(self.pages):
                return False
            self.events.append("swipe on" if forward else "swipe back")
            game.bar_page = on
            return True

        def at(card):
            return next((i for i, c in enumerate(self.pages[self.game.bar_page].cards)
                         if abs(c["left"] - card.left) < 20), None)

        def name_of(card):
            i = at(card)
            name = None if i is None else self.names[self.game.bar_page][i]
            return None if name in self.unnamed else name

        def pictures(library):
            self.pictures += 1
            return {"giant": [np.zeros((4, 4, 3), np.uint8)]}

        front = attack.loot_front

        def loot_front(game, cfg, edges, target=None, layout=False, toward=None):
            self.fronts.append((toward, layout))
            return front(game, cfg, edges, target, layout, toward=toward)

        monkeypatch.setattr(darkelixir, "find", look)
        monkeypatch.setattr(attack, "scroll_bar", scroll)
        monkeypatch.setattr(attack, "loot_front", loot_front)
        monkeypatch.setattr(attack, "read_count", lambda game, card, cfg: (
            None if at(card) is None else self.pages[game.bar_page].cards[at(card)]["count"] or None))
        monkeypatch.setattr(attack, "quake_cards", lambda game, cards: [
            c for c in cards if name_of(c) == "earthquake_spell"])
        monkeypatch.setattr(roles, "pictures", pictures)
        monkeypatch.setattr(roles, "identify", lambda shot, cards, known: {
            c: name_of(c) for c in cards if name_of(c) and c.kind in ("troop", "spell")} if known else {})
        if stand_ins:
            monkeypatch.setattr(darkrun, "zap", lambda game, cfg, drills: self.events.append(("zap", drills)) or (
                zap(game) if zap else darkrun.Zapped()))
        self.game, self.device = make_game(screen, on_tap=tap)
        self.cfg = Config()
        self.cfg.human.enabled = False
        self.cfg.attack.dark_run, self.cfg.attack.spells = dark, spells
        self.cfg.attack.dark_lightning = 0
        for name, value in settings.items():
            setattr(self.cfg.attack, name, value)

    def fight(self, **kind):
        attack.attack(self.game, self.cfg, **kind)
        return self

    def of(self, name):
        return [at for n, at in self.drops if n == name]

    def left(self, name):
        return sum(c["count"] for sim, names in zip(self.pages, self.names)
                   for c, n in zip(sim.cards, names) if n == name)

    def sides(self, name="archer"):
        return sides_of(self.of(name), self.line)


@pytest.fixture
def raid(make_game, monkeypatch, tmp_path):
    monkeypatch.setattr(attack, "RESULT_SCREENS", tmp_path / "results")
    monkeypatch.setattr(attack, "LOOT_SCREENS", tmp_path / "loot_bases")
    return lambda *pages, **said: Raid(make_game, monkeypatch, *pages, **said)


def drill(at=DRILL_AT):
    return Found(DRILL, at, 0.9)


def storage(at=BY_NE):
    return Found(STORAGE, at, 0.8)


@pytest.mark.parametrize("layout", [False, True])
def test_troops_go_in_from_the_side_nearest_the_storage(make_game, monkeypatch, layout):
    monkeypatch.setattr(lootspots, "find", lambda *args: pytest.fail("the loot was looked for"))
    monkeypatch.setattr(buildings, "find", lambda *args: pytest.fail("the loot was looked for"))
    game, _ = make_game(lambda d: blank_screen())
    game.refresh()
    edges = {"nw": [(200 + 20 * i, 400 - 10 * i) for i in range(20)], "se": [(1500, 700), (1600, 600)],
             "ne": [(1500, 100), (1600, 200)], "sw": [(300, 700), (400, 750)]}
    game.deploy_origins = dict.fromkeys(edges, "red line")
    pick = attack.loot_front(game, Config(), edges, layout=layout, toward=(300, 300))
    assert pick.sides == ["nw"] and pick.heaps == [(300, 300)] and not pick.spread
    assert set(pick.stretches) == set(edges)  # (the others are spares)
    assert set(pick.stretches["nw"]) < set(edges["nw"])  # the stretch nearest it
    game.deploy_origins = dict.fromkeys(edges, "fixed line")
    assert attack.loot_front(game, Config(), edges, toward=(300, 300)) is None  # no side to go by: spread


@pytest.mark.parametrize("placement", ["spread", "loot", "layout"])
@pytest.mark.parametrize("at, side", [(BY_NE, "ne"), (BY_SW, "sw")])
def test_the_army_goes_at_the_storage_whatever_the_placement(raid, placement, at, side):
    r = raid([ARCHERS], found=[storage(at)], placement=placement).fight()
    assert r.fronts == [(at, placement == "layout")]
    assert r.left("archer") == 0 and r.sides() == {side}


@pytest.mark.parametrize("found", [[drill()], [], [ValueError("broken picture")]])
@pytest.mark.parametrize("placement", ["spread", "layout"])
def test_no_storage_found_goes_toward_the_loot_as_today(raid, found, placement):
    r = raid([ARCHERS], found=found, placement=placement).fight()
    assert r.fronts == [(None, placement == "layout")]
    assert r.left("archer") == 0 and len(r.sides()) == 4  # (no loot drawn on this base either: spread)


def test_the_drills_are_zapped_before_any_troop(raid):
    r = raid([ARCHERS, RAGE], found=[drill(), storage(), drill((900, 300))]).fight()
    assert r.events[:3] == ["look", ("zap", [DRILL_AT, (900, 300)]), "archer"]


def test_a_dark_run_from_the_drills_to_the_storage(raid, monkeypatch, caplog):
    # Nothing of the run itself faked: only the finder, and the numbers on the screen.
    caplog.set_level(logging.INFO)
    r = raid([ARCHERS, LIGHTNING, RAGE], found=[drill(), storage()], stand_ins=False)
    monkeypatch.setattr(attack, "loot_left", lambda game, cfg: Loot(
        500_000, 500_000, 3000 - 400 * min(len(r.of("lightning_spell")), 2)))
    r.fight()
    assert len(r.of("lightning_spell")) == 3 and r.left("lightning_spell") == 2
    assert all(math.dist(p, DRILL_AT) < 8 for p in r.of("lightning_spell"))
    assert r.events[:3] == ["look", "lightning_spell", "archer"]  # (all of them before anything else)
    assert r.left("archer") == r.left("rage_spell") == 0 and r.sides() == {"ne"}
    assert "2 left" in caplog.text


@pytest.mark.parametrize("casts", [0, 1, 2])
@pytest.mark.parametrize("spells", ["auto", "all"])
def test_a_run_that_fails_at_the_drills_goes_on_with_the_army(raid, monkeypatch, caplog, spells, casts):
    caplog.set_level(logging.INFO)
    r = raid([ARCHERS, LIGHTNING, RAGE], found=[drill(), storage()], stand_ins=False, spells=spells)
    monkeypatch.setattr(attack, "loot_left", lambda game, cfg: fails() if len(r.of("lightning_spell")) == casts
                        else Loot(1, 1, 3000 - 400 * len(r.of("lightning_spell"))))
    monkeypatch.setattr(attack, "finish_battle", lambda *args, **kw: None)
    r.fight()
    assert "broken" in caplog.text
    assert r.left("archer") == r.left("rage_spell") == 0 and r.sides() == {"ne"}
    assert r.left("lightning_spell") == 5 - casts and f"Lightning stays in the bar ({5 - casts} left)" in caplog.text


@pytest.mark.parametrize("still", [False, True])
def test_cards_that_cant_be_named_hold_back_no_troop(raid, monkeypatch, caplog, still):
    # (With "Spells to cast" on all, the pictures are looked at for a dark elixir run alone.)
    caplog.set_level(logging.INFO)
    r = raid([ARCHERS, LIGHTNING, RAGE], found=[drill(), storage()], stand_ins=False, spells="all")
    named = roles.identify
    monkeypatch.setattr(attack, "loot_left", lambda game, cfg: Loot(1, 1, 3000))  # (one Lightning, and nothing)
    monkeypatch.setattr(attack, "finish_battle", lambda *args, **kw: None)
    monkeypatch.setattr(roles, "identify", lambda *args: fails() if still or r.of("lightning_spell") else named(*args))
    r.fight()
    assert "broken" in caplog.text and r.left("archer") == r.left("rage_spell") == 0
    if not still:  # (the card the run cast from is known by its place)
        assert r.left("lightning_spell") == 4


@pytest.mark.parametrize("unit_roles", [False, True])
@pytest.mark.parametrize("spells", ["auto", "bat", "earthquake", "all"])
def test_lightning_left_over_stays_in_the_bar(raid, caplog, spells, unit_roles):
    caplog.set_level(logging.INFO)
    r = raid([ARCHERS, LIGHTNING, ("spell", 1, "lightning_spell")], [GIANTS, LIGHTNING, RAGE], found=[storage()],
             spells=spells, unit_roles=unit_roles).fight()
    assert r.of("lightning_spell") == [] and r.left("lightning_spell") == 11
    assert not [s for s in r.game.later_spells if s.role == roles.ZAP]  # (nor waiting for its time)
    assert r.left("archer") == r.left("giant") == 0
    assert "6 left" in caplog.text and "5 left" in caplog.text  # each screenful's


@pytest.mark.parametrize("spells, cast", [("auto", 2), ("all", 2), ("bat", 0)])
def test_other_spells_are_cast_as_the_settings_say(raid, spells, cast):
    r = raid([ARCHERS, LIGHTNING, RAGE], found=[storage()], spells=spells).fight()
    assert len(r.of("rage_spell")) == cast


@pytest.mark.parametrize("dark", [False, True])
def test_telling_the_lightning_apart_switches_no_roles_on(raid, dark):
    # The giants would go first, and the Heal wait for a hurt hero, if roles were on.
    r = raid([ARCHERS, GIANTS, ("spell", 2, "healing_spell")], found=[storage()], dark=dark, spells="all").fight()
    assert [e for e in r.events if e in ("archer", "giant", "healing_spell")] == ["archer", "giant", "healing_spell"]
    assert r.game.unit_pictures == {}


NEW_SPELL = ("spell", 2, "event_spell")  # one there's no picture of


@pytest.fixture
def selected(raid, monkeypatch):
    """A dark run with the real ``zap``: 2 Lightnings go on its one drill.
    From then on the card at ``x`` shows selected, and the units in
    ``unnamed`` are told apart no more."""
    def fight(*pages, x, unnamed=()):
        r = raid(*pages, found=[drill(), storage()], stand_ins=False)
        r.unnamed = {"event_spell"}
        real = darkrun.zap

        def zap(game, cfg, drills):
            done = real(game, cfg, drills)
            assert done.cast == 2
            r.unnamed |= set(unnamed)
            monkeypatch.setattr(armybar, "is_selected", lambda screen, card: abs(card.left - x) < 20)
            return done

        monkeypatch.setattr(darkrun, "zap", zap)
        monkeypatch.setattr(attack, "loot_left", lambda game, cfg: Loot(
            500_000, 500_000, 3000 - 400 * min(len(r.of("lightning_spell")), 1)))
        return r.fight()
    return fight


FIRST, SECOND, THIRD = 400, 504, 608  # where the drawn bar's cards are


def test_a_lightning_still_selected_and_not_told_apart_is_held_back_too(selected):
    # Raised in its white frame, its picture sits a little off: it may not match well enough.
    r = selected([ARCHERS, LIGHTNING, RAGE], x=SECOND, unnamed=["lightning_spell"])
    assert r.left("lightning_spell") == 3 and r.left("rage_spell") == 0


def test_with_the_lightning_used_up_the_card_selected_next_is_cast(selected, caplog):
    # (The game selects another card once one runs empty.)
    caplog.set_level(logging.INFO)
    r = selected([ARCHERS, ("spell", 2, "lightning_spell"), NEW_SPELL], x=THIRD)
    assert r.left("lightning_spell") == 0 and r.left("event_spell") == 0
    assert "Lightning stays in the bar" not in caplog.text


def test_another_spell_selected_is_cast_with_lightning_left(selected):
    r = selected([ARCHERS, LIGHTNING, NEW_SPELL], x=THIRD)
    assert r.left("lightning_spell") == 3 and r.left("event_spell") == 0


def test_a_spell_where_the_lightning_was_on_another_screenful_is_cast(selected):
    r = selected([ARCHERS, NEW_SPELL], [GIANTS, LIGHTNING], x=SECOND)
    assert r.left("lightning_spell") == 3 and r.left("event_spell") == 0


@pytest.mark.parametrize("count, grey, left", [(9, False, True), (2, True, False), (None, True, False),
                                               (9, True, False), (2, False, True)])
def test_what_zap_says_of_its_card(battle, monkeypatch, count, grey, left):
    # (By the card itself, whatever its count was read as.)
    game = battle([3000, 2600, 2600], count=count)
    monkeypatch.setattr(armybar, "is_spent", lambda screen, card, cfg: grey and len(battle.casts) == 2)
    assert darkrun.zap(game, one(), [A]) == darkrun.Zapped(2, ZAPS, 0, left)


def test_zap_says_which_screenful_its_card_was_on(bar):
    game = bar({RAGES: "rage_spell"}, {ZAPS: "lightning_spell"})
    assert darkrun.zap(game, one(), [A]) == darkrun.Zapped(1, ZAPS, 1, True)


def test_earthquakes_past_the_edge_are_found_with_a_card_selected(raid, monkeypatch):
    # As below: the bar looks as if it ended at the Lightning, once that's selected.
    r = raid([ARCHERS, LIGHTNING], [QUAKES], found=[storage()], zap=lambda game: darkrun.Zapped(1))
    monkeypatch.setattr(attack, "bar_fits", lambda game, cfg: any(e[0] == "zap" for e in r.events))
    r.fight()
    assert [e for e in r.events if e in ("archer", "earthquake_spell")] == ["earthquake_spell", "archer"]


def test_a_selected_card_that_isnt_found_doesnt_hide_the_rest_of_the_bar(raid, monkeypatch):
    # The Lightning last on show, selected and so not found: the bar looked as if it ended before it.
    r = raid([ARCHERS, LIGHTNING], [GIANTS], found=[storage()], zap=lambda game: darkrun.Zapped(1))
    monkeypatch.setattr(attack, "bar_fits", lambda game, cfg: any(e[0] == "zap" for e in r.events))
    r.fight()
    assert r.left("giant") == 0


def test_earthquakes_go_after_the_drills_and_open_the_way_to_the_storage(raid):
    r = raid([ARCHERS, LIGHTNING, QUAKES], found=[drill(), storage()]).fight()
    assert r.events[:4] == ["look", ("zap", [DRILL_AT]), "earthquake_spell", "archer"]
    assert r.sides() == {"ne"} and r.left("lightning_spell") == 5


def test_a_dark_run_keeps_its_waves(raid):
    r = raid([ARCHERS, GIANTS], found=[storage()], waves=2).fight()
    assert [e for e in r.events if e in ("archer", "giant")] == ["archer", "giant"] * 2
    assert r.left("archer") == r.left("giant") == 0


def test_a_view_zoomed_out_late_has_the_storage_looked_for_again(raid, monkeypatch):
    r = raid([ARCHERS, LIGHTNING], found=[drill(), storage(BY_SW)])
    r.found = [[drill(), storage(BY_SW)], [drill(), storage(BY_NE)]]
    zoomed = []
    real, inside = attack.deploy_edges, {s: [(950, 20), (1000, 30)] for s in ("nw", "ne", "sw", "se")}

    def edges(game, cfg, war_map=False):
        points, center = real(game, cfg, war_map)
        return (points if zoomed else inside), center  # (off the field: every tap is refused)

    monkeypatch.setattr(attack, "deploy_edges", edges)
    monkeypatch.setattr(attack, "view_change", lambda was, now: 1.0)
    monkeypatch.setattr(r.game, "zoom_out", lambda force=False: zoomed.append(1) or True if force else True)
    r.fight()
    assert [at for at, _ in r.fronts] == [BY_SW, BY_NE]
    assert r.events.count("look") == 2 and r.events.count(("zap", [DRILL_AT])) == 1  # no second round
    assert r.left("archer") == 0 and r.sides() == {"ne"} and r.left("lightning_spell") == 5


@pytest.mark.parametrize("kind", [{"for_stars": True}, {"for_stars": True, "push": False},
                                  {"for_stars": True, "war_map": True}, {"war_map": True}, {}])
def test_battles_for_stars_war_and_league_bonus_never_zap(raid, caplog, kind):
    caplog.set_level(logging.INFO)
    r = raid([ARCHERS, LIGHTNING], found=[drill(), storage()], league_bonus=not kind).fight(**kind)
    assert "look" not in r.events and not [e for e in r.events if e[0] == "zap"]
    assert all(toward is None for toward, _ in r.fronts)
    assert len(r.of("lightning_spell")) == 5 or "Later: lightning in" in caplog.text  # (played as ever)


@pytest.mark.parametrize("dark", [False, True])
def test_the_commander_does_not_plan_a_dark_run(raid, monkeypatch, dark):
    asked = []
    monkeypatch.setattr(commander, "begin", lambda *args: asked.append(1))
    raid([ARCHERS], found=[storage()], dark=dark).fight()
    assert asked == ([] if dark else [1])


@pytest.mark.parametrize("kind, dark", [({}, True), ({"for_stars": True}, False), ({"war_map": True}, False)])
def test_only_a_dark_run_ends_by_the_dark_elixir(raid, monkeypatch, kind, dark):
    asked = []
    monkeypatch.setattr(attack, "finish_battle", lambda *args, dark=False, war_map=False: asked.append(dark))
    raid([ARCHERS], found=[storage()]).fight(**kind)
    assert asked == [dark]


# What the bot read in a live battle on 22 December: s from the first look, gold, elixir, dark elixir.
WATCHED = [(0, 276_534, 258_027, 2_651), (2.1, 276_534, 255_064, 2_651), (8.6, 276_534, 251_828, 2_651),
           (12.3, 271_287, 251_828, 2_651), (21.3, 263_015, 251_828, 2_651), (27.8, 246_715, 251_828, 2_651),
           (30.3, 242_039, 251_828, 2_651), (39.1, 241_274, 251_828, 2_651), (46.7, 197_540, 227_581, 651),
           (49.1, 196_515, 227_581, 651)]


def test_dark_elixir_taken_before_the_first_look_does_not_cut_the_battle_short(raid, monkeypatch, caplog):
    # The army had taken 8,000 before the first look, so no dark elixir was seen coming in, and the other loot kept
    # the battle going. That's as it should be: 47 s on it took 2,000 more, and passed 90%. Counting the 8,000 as
    # the army's first (so that only dark elixir counts) was tried, and left 15 s in, at 75%.
    caplog.set_level(logging.INFO)
    r = raid([ARCHERS, LIGHTNING], found=[drill(), storage()], stand_ins=False, ends=False)
    since, finish = [], attack.finish_battle

    def loot(game, cfg):
        if not since:
            return Loot(315_941, 281_617, 10_651 if r.of("lightning_spell") else 10_801)
        return Loot(*[seen for at, *seen in WATCHED if at <= game.clock() - since[0] + 0.01][-1])

    monkeypatch.setattr(attack, "loot_left", loot)
    monkeypatch.setattr(attack, "finish_battle", lambda game, *args, **kw: (
        since.append(game.clock()), finish(game, *args, **kw))[1])
    monkeypatch.setattr(attack, "_wait_for_result", lambda *args: attack.HOME)
    r.fight(target=Loot(315_941, 281_617, 10_801))
    assert "Ending battle: 93% of the base's dark elixir taken" in caplog.text
    assert r.game.clock() - since[0] > 46


def test_leaving_after_the_drills_keeps_the_army(raid, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    r = raid([ARCHERS, LIGHTNING, RAGE], found=[drill(), storage()], stand_ins=False, ends=False,
             dark_lightning=4, dark_leave=True)
    monkeypatch.setattr(attack, "loot_left", lambda game, cfg: Loot(1, 1, 3000 - 400 * len(r.of("lightning_spell"))))
    monkeypatch.setattr(attack, "_wait_for_result", lambda *args: attack.HOME)
    r.fight()
    assert len(r.of("lightning_spell")) == 4 and r.left("lightning_spell") == 1
    assert r.left("archer") == 24 and r.left("rage_spell") == 2 and len(r.drops) == 4
    assert "Ending battle: the Lightning on the drills is done" in caplog.text


@pytest.mark.parametrize("zapped, leaves", [
    (darkrun.Zapped(3, whole=True), True),
    (darkrun.Zapped(0, whole=True), False),  # no drill, or no Lightning
    (darkrun.Zapped(1), False),  # it broke partway
])
@pytest.mark.parametrize("on", [False, True])
def test_the_army_stays_only_once_the_drills_are_done(raid, monkeypatch, zapped, leaves, on):
    asked = []
    monkeypatch.setattr(attack, "finish_battle", lambda *args, **kw: asked.append(kw.get("leave", False)))
    r = raid([ARCHERS, LIGHTNING], found=[drill(), storage()], zap=lambda game: zapped, dark_leave=on).fight()
    assert asked == [on and leaves] and r.left("archer") == (24 if on and leaves else 0)


def test_off_by_default_and_then_the_finder_is_never_called(raid, monkeypatch):
    assert Config().attack.dark_run is False
    monkeypatch.setattr(commander, "finish", lambda *args: None)  # (its record of the battle loads the pictures)
    r = raid([ARCHERS, LIGHTNING], found=[drill(), storage()], dark=False, spells="all").fight()
    assert "look" not in r.events and not [e for e in r.events if e[0] == "zap"]
    assert r.fronts == [] and r.pictures == 0
    assert r.left("lightning_spell") == 0 and len(r.sides()) == 4


def test_stop_during_the_look_or_the_lightnings_ends_the_attack(raid):
    def stopped(game):
        raise Stopped

    for said in ({"found": [Stopped()]}, {"found": [drill()], "zap": stopped}):
        r = raid([ARCHERS], **said)
        with pytest.raises(Stopped):
            r.fight()
        assert r.drops == []
