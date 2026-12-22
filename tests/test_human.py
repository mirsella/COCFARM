import random

from farmbot import human


def rng(seed=0):
    return random.Random(seed)


def test_off_gives_the_plain_values_back():
    r = rng()
    assert human.pause(r, 1.5, on=False) == 1.5
    assert human.pauses(r, 6, 0.05, on=False) == 0.05
    assert human.batch(r, 6, on=False) == 6
    assert human.share(r, 9, 3, on=False) == 3
    assert human.walk(r, [1, 2, 3], on=False) == [1, 2, 3]
    assert human.order(r, [1, 2, 3], on=False) == [1, 2, 3]
    assert human.ability_times(r, 3, 5.0, on=False) == [5.0, 5.0, 5.0]
    assert human.threshold(r, 0.5, on=False) == 0.5
    assert human.reaction(r, on=False) == 0.0


def test_pauses_vary_but_stay_in_bounds():
    r = rng(1)
    values = [human.pause(r, 2.0) for _ in range(2000)]
    assert all(2.0 * human.SHORTEST <= v <= 2.0 * human.LONGEST for v in values)
    assert len(set(round(v, 3) for v in values)) > 500  # not a metronome
    assert 1.8 < sum(values) / len(values) < 2.6  # around the usual length
    assert all(v >= 2.0 for v in (human.pause(r, 2.0, shortest=1.0) for _ in range(200)))
    gaps = human.pauses(r, 5, 0.05)
    assert isinstance(gaps, list) and len(gaps) == 5


def test_taps_land_within_the_jitter_mostly_near_the_point():
    r = rng(2)
    offsets = [human.offset(r, 6) for _ in range(3000)]
    assert all(abs(dx) <= 6 and abs(dy) <= 6 for dx, dy in offsets)
    near = sum(abs(dx) <= 3 and abs(dy) <= 3 for dx, dy in offsets)
    assert near > len(offsets) * 0.5
    assert human.offset(r, 0) == (0, 0)


def test_batches_and_shares_vary_and_add_up():
    r = rng(3)
    sizes = {human.batch(r, 6) for _ in range(300)}
    assert min(sizes) >= 2 and max(sizes) <= 8 and len(sizes) > 2
    for seed in range(50):
        r, left, waves, total = rng(seed), 37, 4, 0
        while waves:
            n = human.share(r, left, waves)
            assert 1 <= n <= left
            left, waves, total = left - n, waves - 1, total + n
            if waves == 1:
                assert human.share(r, left, 1) == left
        assert total <= 37


def test_walk_keeps_the_points_and_their_order_along_the_side():
    pts = [1, 2, 3, 4, 5]
    seen = set()
    for seed in range(40):
        walked = human.walk(rng(seed), pts)
        assert sorted(walked) == pts
        doubled = pts + pts
        rev = list(reversed(pts)) * 2
        assert any(doubled[i:i + 5] == walked or rev[i:i + 5] == walked for i in range(5))
        seen.add(tuple(walked))
    assert len(seen) > 4


def test_heroes_get_their_own_ability_times_and_thresholds():
    r = rng(4)
    times = human.ability_times(r, 4, 6.0)
    assert times == sorted(times) and len(set(times)) == 4
    assert all(6.0 * 0.7 <= t <= 6.0 * 1.35 for t in times)
    limits = [human.threshold(r, 0.5) for _ in range(200)]
    assert all(0.42 <= x <= 0.58 for x in limits) and len(set(limits)) > 50
    assert 0 < human.reaction(r) <= 0.45 * human.LONGEST


def test_waits_outside_battle_run_a_touch_long_never_short():
    r = rng(5)
    for seconds in (0.1, 0.5, 2.0, 60.0):
        values = [human.linger(r, seconds) for _ in range(1000)]
        most = min(seconds, human.LINGER_UPTO) * 3 * human.LINGER_SPREAD + human.LINGER_LOOK_SECONDS[1]
        assert all(seconds <= v <= seconds + most for v in values)
        assert len(set(values)) > 900
    assert human.linger(r, 2.0, on=False) == 2.0


def test_a_swipe_keeps_its_distance_and_never_speeds_up():
    r = rng(6)
    for _ in range(300):
        x1, y1, x2, y2, ms = human.swipe(r, 500, 600, 500, 300, 400)
        assert (x2 - x1, y2 - y1) == (0, -300)
        assert abs(x1 - 500) <= human.SWIPE_SHIFT and abs(y1 - 600) <= human.SWIPE_SHIFT
        assert 400 <= ms <= 480
    assert human.swipe(r, 1, 2, 3, 4, 5, on=False) == (1, 2, 3, 4, 5)


def _game(make_game, on):
    game, device = make_game(lambda d: None)
    waits, swipes = [], []
    game._sleep = waits.append
    device.swipe = lambda *a: swipes.append(a)
    game.rng = rng(7)
    game.habits = {"tap_spread", "tap_hold", "waits", "swipes"} if on else set()
    return game, device, waits, swipes


def test_the_game_taps_around_a_point_and_lingers_when_human_like(make_game):
    game, device, waits, swipes = _game(make_game, True)
    for _ in range(200):
        game.tap(400, 300)
    taps = device.taps
    assert len(set(taps)) > 5
    assert all(abs(x - 400) <= human.TAP_JITTER and abs(y - 300) <= human.TAP_JITTER for x, y in taps)
    game.wait(1.0)
    game.wait(1.0, exact=True)
    assert waits[0] >= 1.0 and waits[1] == 1.0
    game.swipe(500, 600, 500, 300, 400)
    (x1, y1, x2, y2, ms), = swipes
    assert (x2 - x1, y2 - y1) == (0, -300) and ms >= 400


def test_the_game_is_exact_with_human_like_off(make_game):
    game, device, waits, swipes = _game(make_game, False)
    for _ in range(20):
        game.tap(400, 300)
    assert set(device.taps) == {(400, 300)}
    game.wait(1.0)
    game.swipe(500, 600, 500, 300, 400)
    assert waits == [1.0] and swipes == [(500, 600, 500, 300, 400)]
