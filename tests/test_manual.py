"""Discord suggestion: pause while you play in the emulator yourself
(farmbot/manual.py, bot.manual_pause), and carry on once you've left it alone."""
from pathlib import Path

import pytest

from farmbot import friendly, manual
from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.game import Stopped, TakenOver
from conftest import blank_screen

MUMU, OTHER = 7, 9
CLICK, KEY_A, ALT = 0x01, 0x41, 0x12


class FakeWindows:
    def __init__(self):
        self.pid, self.held, self.tapped = MUMU, set(), set()
        self.paths = {MUMU: Path("C:/MuMu/MuMuNxDevice.exe"), OTHER: Path("C:/x/notepad.exe")}

    def front(self):
        return self.pid

    def path(self, pid):
        return self.paths.get(pid)

    def keys(self):
        tapped, self.tapped = self.tapped, set()
        return frozenset(self.held), frozenset(tapped)


@pytest.fixture
def seen():
    clock = [100.0]
    windows = FakeWindows()
    asked = []
    watcher = manual.Watcher(lambda: asked.append(1) or {MUMU}, windows, lambda: clock[0],
                             aside=lambda work: work())
    watcher.asked, watcher.now, watcher.win = asked, clock, windows
    return watcher


@pytest.mark.parametrize("key", [CLICK, KEY_A])
def test_a_click_or_a_key_in_the_emulator_counts(seen, key):
    seen.look()
    assert seen.left(180) == 0
    seen.win.held = {key}
    seen.look()
    assert seen.left(180) == 180
    seen.now[0] += 100
    seen.look()  # (still held: not pressed again)
    assert seen.left(180) == 80
    seen.now[0] += 100
    assert seen.left(180) == 0


def test_clicks_in_other_windows_dont(seen):
    seen.win.pid, seen.win.held = OTHER, {CLICK}
    seen.look()
    assert seen.last is None and not seen.asked  # (not an emulator's program: its tools aren't even asked)


def test_another_farms_emulator_isnt_this_ones(seen):
    seen.win.pid, seen.win.held = 8, {CLICK}
    seen.win.paths[8] = seen.win.paths[MUMU]
    seen.look()
    seen.look()
    assert seen.last is None and len(seen.asked) == 1  # asked once, not at every look
    seen.now[0] += manual.ASK_AGAIN
    seen.look()
    assert len(seen.asked) == 2


def test_a_tap_over_between_two_looks_counts_but_not_one_from_before(seen):
    seen.win.tapped = {CLICK, KEY_A}  # made in the window that was in front before
    seen.look()
    assert seen.last is None
    seen.win.tapped = {CLICK}  # a touchpad's: never seen held
    seen.look()
    assert seen.last is not None


@pytest.mark.parametrize("ours", [True, False])
def test_a_click_while_the_emulators_tool_is_still_answering_counts(ours):
    clock, windows, asked = [100.0], FakeWindows(), []
    watcher = manual.Watcher(lambda: {MUMU} if ours else {8}, windows, lambda: clock[0], aside=asked.append)
    watcher.look()
    windows.held = {CLICK}
    watcher.look()
    windows.held = set()
    clock[0] += 1.5  # MuMu's takes that long: live on Ava, 23 Dec, the click was over by then and was missed
    watcher.look()
    assert watcher.last is None and len(asked) == 1
    asked[0]()
    watcher.look()
    assert watcher.last == (100.0 if ours else None)


def test_alt_tab_onto_the_emulator_isnt_playing_but_the_click_that_opens_it_is(seen):
    seen.win.held = {ALT}
    seen.look()
    assert seen.last is None
    seen.win.pid = OTHER
    seen.look()
    seen.win.pid, seen.win.held = MUMU, {CLICK}
    seen.look()
    assert seen.last is not None


def test_with_a_set_address_any_emulator_counts():
    windows = FakeWindows()
    watcher = manual.Watcher(lambda: manual.player_pids(Config().device.__class__(mode="manual")), windows, lambda: 0.0,
                             aside=lambda work: work())
    windows.held = {CLICK}
    watcher.look()
    assert watcher.last is not None


def test_nothing_is_tapped_while_you_play(make_game):
    game, device = make_game(lambda d: blank_screen())
    game.hands_off = lambda: True
    for act in (lambda: game.tap(5, 5), lambda: game.tap_many([(5, 5)]), lambda: game.tap_once(5, 5),
                lambda: game.swipe(1, 1, 9, 9), lambda: game.wait(1)):
        with pytest.raises(TakenOver):
            act()
    assert not device.taps
    game.stop_event.set()  # Stop still stops
    with pytest.raises(Stopped) as raised:
        game.wait(1)
    assert not isinstance(raised.value, TakenOver)


class You:
    """A watcher whose clicks the test makes."""

    def __init__(self, clock):
        self.clock, self.last, self.stopped = clock, None, False

    def left(self, seconds):
        return 0.0 if self.last is None else max(0.0, self.last + seconds - self.clock())

    def clear(self):
        self.last = None

    def stop(self):
        self.stopped = True


def _bot(make_game, monkeypatch, on=True):
    game, _ = make_game(lambda d: blank_screen())
    cfg = Config()
    cfg.bot.manual_pause, cfg.bot.manual_wait = on, 3
    bot = Bot(game, cfg)
    you = You(game.clock)
    monkeypatch.setattr(manual, "watch", lambda c, d: you)
    monkeypatch.setattr(bot, "pause_reason", lambda: None)
    monkeypatch.setattr(bot, "recover", lambda: pytest.fail("the game must not be restarted"))
    said = []
    bot._on_status = said.append
    return bot, you, said


def test_a_battle_is_dropped_and_a_new_round_begins_three_minutes_later(make_game, monkeypatch):
    bot, you, said = _bot(make_game, monkeypatch)
    rounds = []

    def cycle():
        rounds.append(bot.game.clock())
        if len(rounds) == 1:
            bot.game.during_wait = lambda: None  # (mid-battle)
            you.last = bot.game.clock()
            bot.game.wait(5)
            pytest.fail("the round went on")
        assert bot.game.during_wait is None
        bot.game.wait(1)
        bot.game.stop_event.set()
        return False

    monkeypatch.setattr(bot, "cycle", cycle)
    bot.run()
    assert len(rounds) == 2 and rounds[1] - rounds[0] >= 180 and bot.errors == 0
    assert any(s.startswith("You're playing in the emulator") for s in said)
    assert you.stopped and bot.game.hands_off is None


def test_pause_then_resume_carries_on_at_once(make_game, monkeypatch):
    bot, you, said = _bot(make_game, monkeypatch)
    bot._watch_for_you(True)
    began = you.last = bot.game.clock()
    rests = []

    def rest(seconds):
        rests.append(seconds)
        (bot.pause_event.set if len(rests) == 1 else bot.pause_event.clear)()  # (Pause, then Resume)

    monkeypatch.setattr(bot.game, "rest", rest)
    bot._wait_for_you()
    assert len(rests) == 2 and bot.game.clock() - began < 5 and not bot.game.hands_off()


def test_off_nothing_watches(make_game, monkeypatch):
    bot, you, _ = _bot(make_game, monkeypatch, on=False)
    monkeypatch.setattr(manual, "watch", lambda c, d: pytest.fail("watched"))
    monkeypatch.setattr(bot, "cycle", lambda: bot.game.stop_event.set())
    bot.run()
    assert Config().bot.manual_pause is False


def test_the_window_says_so():
    status = friendly.describe_status("You're playing in the emulator: farming again 3 min after your last click")
    assert status.state == "paused" and "3 min" in status.detail


def test_without_adb_it_isnt_used():
    from farmbot.window import WindowDevice

    assert manual.watch(Config().device, WindowDevice()) is None
