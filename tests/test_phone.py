"""Playing on somebody's phone: what a touch would reach, and standing still while they use it."""

import io
import shutil
import struct
import subprocess
import threading
from collections import defaultdict
from datetime import datetime
from types import SimpleNamespace

import numpy as np
import pytest

from farmbot import accounts, panel, phone, screens
from farmbot.config import Config, load_config, save_config
from farmbot.game import GameLeft, GameNotInFront, Stopped
from farmbot.history import AttackRecord
from farmbot.screens import Screen
from farmbot.tasks.search import Loot
from farmbot.touch import TouchScreen, touch_events

GAME = "com.supercell.clashofclans"
FOCUS = f"INPUT MANAGER\n  FocusedWindows:\n    displayId=0, name='3b2 {GAME}/com.supercell.titan.GameApp'\n"
REST = f"      9: name=3b2 {GAME}/com.supercell.titan.GameApp, id=1, displayId=0, inputConfig=0x0, touchableRegion=[0,0][1080,2400], ownerPid=1\n"
HANDLE = "      5: name=2bc io.chaldeaprjkt.gamespace, id=2, displayId=0, inputConfig=NOT_FOCUSABLE, touchableRegion=[96,2323][195,2400], ownerPid=5\n"
COPIED = (
    "      6: name=16e ClipboardOverlay, id=3, displayId=0, inputConfig=NOT_FOCUSABLE | WATCH_OUTSIDE_TOUCH, "
    "touchableRegion=[-33,-33][36,-30]|[-33,-30][229,22]|[-33,22][314,36]|[-15,36][314,264], ownerPid=3\n"
)


def in_front(windows: str, ours: str = panel.WINDOW) -> str:
    """What the shell on the phone says; the app, which reads the same without one, must agree."""
    told = phone.IN_FRONT % {"package": GAME, "small": phone.SMALL_OVERLAY, "ours": ours}
    script = f"dumpsys() {{ cat <<'WINDOWS'\n{windows}WINDOWS\n}}\n{told}in_front"
    said = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout.strip()
    assert phone.in_front(windows, GAME, ours).replace("'", "") == said.replace("'", "")
    return said


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs a shell")
def test_a_popup_over_the_game_is_told_from_a_tiny_handle():
    assert in_front(FOCUS + HANDLE + REST) == "game"
    # The clipboard's popup: its first piece is a sliver, together they cover the Battle button.
    assert in_front(FOCUS + HANDLE + COPIED + REST) == "over 16e ClipboardOverlay"
    assert in_front(FOCUS.replace(GAME, "com.other") + REST).startswith("app ")
    assert in_front("INPUT MANAGER\n") == in_front(FOCUS + HANDLE) == "none"
    # The bot's own controls only count for a touch that would land on them, until they let it through.
    controls = (
        f"      7: name=5d1 {panel.WINDOW}, id=4, displayId=0, inputConfig=NOT_FOCUSABLE, "
        "touchableRegion=[467,8][1116,113], ownerPid=7\n"
    )
    assert in_front(FOCUS + controls + REST) == "game"
    assert in_front(FOCUS + controls + REST, "no window") == f"over 5d1 {panel.WINDOW}"
    assert in_front(FOCUS + controls.replace("NOT_FOCUSABLE", "NOT_FOCUSABLE | NOT_TOUCHABLE") + REST, "no window") == "game"


def test_where_a_command_touches():
    assert panel.points("input tap 10 20") == [(10, 20)]
    assert panel.points("input swipe 1 2 3 4 300") == [(1, 2), (3, 4)]
    assert panel.points("input keyevent 4") == []
    assert panel.points("cat x > /dev/input/event3") is None


def test_a_setting_changed_on_the_phone():
    cfg = Config()
    panel.change(cfg, "clan_games.enabled", "true")
    panel.change(cfg, "bot.full_share", "0.9")
    assert cfg.clan_games.enabled is True and cfg.bot.full_share == 0.9
    assert {s["key"]: s["value"] for s in panel.offered(cfg)}["bot.full_share"] == "0.9"
    with pytest.raises(ValueError):
        panel.change(cfg, "bot.full_share", "7")
    with pytest.raises(ValueError):
        panel.change(cfg, "upgrade.heroes", "true")


@pytest.fixture
def left(monkeypatch):
    """A phone whose notifications were just pulled down over the game."""
    monkeypatch.setattr(phone, "AWAY_LOOK", 0.0)
    monkeypatch.setattr(phone, "AWAY_BRIEF", 0.0)
    monkeypatch.setattr(phone, "BACK_WAIT", 0.0)
    device = phone.PhoneDevice.__new__(phone.PhoneDevice)
    device.panel, device.stop, device._left = None, threading.Event(), threading.Event()
    device.played, device._away, device._stream, device._home = True, 0.0, None, "launcher"
    device._finger, device.battle_shows, device.took = 0.0, None, defaultdict(lambda: [0, 0.0])
    fronts = iter([("app", "NotificationShade"), ("app", "org.mail/.Main"), ("game", "")])
    device._front = lambda: next(fronts)
    device._left.set()
    device._look = phone._small(np.zeros((1080, 2400, 3), np.uint8))
    return device


def test_the_bot_carries_on_where_it_was_once_the_game_is_back(left):
    before = left.clock()
    left._picture = lambda: np.zeros((1080, 2400, 3), np.uint8)
    left._stand_by()
    assert not left._left.is_set() and left._away > 0 and left.clock() - before < 0.1


def test_the_game_came_back_on_another_screen(left):
    left._picture = lambda: np.full((1080, 2400, 3), 200, np.uint8)
    with pytest.raises(GameLeft):
        left._stand_by()


@pytest.mark.parametrize("interrupt", ["player", "away", "refused", "none"])
def test_payment_requires_an_uninterrupted_picture_and_is_sent_once(left, interrupt):
    left._left.clear()
    left.adb_path, left._server, left.serial = "adb", [], "test"
    left._written, left._in_front = 0.0, ""
    left._picture = lambda: np.zeros((1080, 2400, 3), np.uint8)
    sent = []

    def send(command, args):
        sent.append(args)
        if interrupt == "refused":
            raise phone.DeviceError(phone.REFUSED)
        return b""

    left._send = send
    left._screencap()
    if interrupt == "player":
        left._finger_moved()
    elif interrupt == "away":
        left._away += 1
    if interrupt == "none":
        left.tap_once(5, 6)
    with pytest.raises(GameNotInFront):
        left.tap_once(5, 6)
    assert len(sent) == (1 if interrupt in {"none", "refused"} else 0)


def test_a_battle_is_gone_on_with_however_much_it_changed(left, monkeypatch):
    """Live (24 Dec): a touch while a Builder Base battle loaded left the battle to itself, and the game was
    started again."""
    left._picture = lambda: np.full((1080, 2400, 3), 200, np.uint8)
    looks = iter([False, True])  # (the clouds first)
    left.battle_shows = lambda picture: next(looks)
    left._stand_by()
    monkeypatch.setattr(phone, "BATTLE_BACK", 0.0)
    left._left.set()
    left._front = lambda: ("game", "")
    left.battle_shows = lambda picture: False  # somebody ended it, and went home
    with pytest.raises(GameLeft):
        left._stand_by()


@pytest.mark.parametrize("shown, goes_on", [(Screen.BATTLE, True), (Screen.REWARD, True), (Screen.RESULTS, False),
                                            (Screen.HOME, False)])
def test_only_a_battle_still_fought_is_gone_on_with(monkeypatch, shown, goes_on):
    """On the result, the cards still to be tapped are under Return Home, then the village."""
    game = SimpleNamespace(device=SimpleNamespace(battle_shows=None), raw="raw", screen="screen", _has={"a": 1},
                           _rescale=lambda: None)
    monkeypatch.setattr(screens, "_full_check", lambda game: shown)
    with screens.battling(game):
        assert game.device.battle_shows("picture") is goes_on
        assert (game.raw, game.screen, game._has) == ("raw", "screen", {"a": 1})
    assert game.device.battle_shows is None


def test_a_touch_while_the_battle_is_looked_for_is_waited_out_too(left, monkeypatch):
    monkeypatch.setattr(phone, "PLAYER_QUIET", 0.3)
    left._front = lambda: ("game", "")
    left._picture = lambda: np.full((1080, 2400, 3), 200, np.uint8)
    touches = iter([left._finger_moved])
    left.battle_shows = lambda picture: next(touches, lambda: None)() or True
    left._stand_by()
    assert not left._held()


def test_the_bot_waits_until_nobody_touches_the_screen(left, monkeypatch):
    monkeypatch.setattr(phone, "PLAYER_QUIET", 0.3)
    left._left.clear()
    left._front = lambda: ("game", "")
    left._picture = lambda: np.zeros((1080, 2400, 3), np.uint8)
    left._finger_moved()
    threading.Timer(0.2, left._finger_moved).start()  # (still playing: the wait starts over)
    left._stand_by()
    assert 0.5 <= left._away < 2.0
    # A tap on the bot's own controls says what it wants: Resume isn't followed by a wait.
    left._finger_moved()
    left.panel = SimpleNamespace(paused=threading.Event(), open=threading.Event(), used=left._finger + 0.1)
    assert not left._held()


def test_a_touch_on_the_game_that_folds_the_controls_makes_it_wait(left):
    left.panel = panel.Panel.__new__(panel.Panel)
    left.panel.open, left.panel.paused, left.panel.used = threading.Event(), threading.Event(), 0.0
    left.panel._hear({"open": True})
    left._finger = left.panel.used + phone.CONTROLS_LATE + 0.1
    left.panel._hear({"open": False})
    assert left._touching()


def test_the_watch_starts_over_when_the_phone_was_gone(left):
    def gone(*args):
        raise phone.DeviceError("gone")

    left.shell, left._watches = gone, []
    with pytest.raises(phone.DeviceError):
        left.watch()
    assert not left._watches  # (else the next look at the screen wouldn't try again)


def test_a_finger_is_told_from_the_touches_the_bot_writes():
    screen = TouchScreen("/dev/input/event1", 1080, 2400, slots=True, btn_touch=True)
    written = touch_events([(10, 20)], (1080, 2400), screen)
    wide = struct.pack("<qqHHi", 0, 0, 3, 0x30, 9)  # ABS_MT_TOUCH_MAJOR: only a finger has a width
    writing, felt = [True], []
    watch = phone.FingerWatch.__new__(phone.FingerWatch)
    watch._event, watch._writing, watch._on_finger = struct.Struct("<qqHHi"), lambda: writing[0], lambda: felt.append(1)
    watch._hear(io.BytesIO(written))
    assert not felt
    watch._hear(io.BytesIO(written + wide))
    assert len(felt) == 1
    writing[0] = False  # (the bot isn't touching anything now)
    watch._hear(io.BytesIO(written))
    assert len(felt) > 1


def test_closing_the_game_goes_to_the_home_screen_first(left):
    """Else the app the game was opened over comes to the front, and the bot waits for somebody to leave it."""
    ran = []
    left.shell = lambda *args: ran.append(" ".join(args)) or ""
    left._stand_by = lambda: None
    left._front = lambda: ("game", "")
    left.stop_app(GAME)
    assert ran == ["input keyevent KEYCODE_HOME", f"am force-stop {GAME}"]
    ran.clear()
    left._front = lambda: ("app", "org.mail/.Main")
    left.stop_app(GAME)
    assert ran == [f"am force-stop {GAME}"]


def test_the_game_is_closed_whatever_is_in_front(left):
    """Closing it for a break isn't part of a round: a refusal there would end the run."""
    ran = []

    def shell(*args):
        ran.append(" ".join(args))
        if "HOME" in args[-1]:
            raise GameNotInFront("a notification lies over the game")
        return ""

    left.shell = shell
    left._stand_by = lambda: (_ for _ in ()).throw(GameLeft("another screen"))
    left._front = lambda: ("over", "a notification")
    left.stop_app(GAME)
    assert ran[-1] == f"am force-stop {GAME}"


def test_a_phone_that_also_gives_its_wakefulness_as_a_number_is_awake(left):
    left.shell = lambda *args: "  mWakefulness=Awake\n  mWakefulnessChanging=false\nmWakefulness=1\n"
    assert not left._asleep()


def test_a_phone_that_went_to_sleep_is_woken_to_open_the_game(left, monkeypatch):
    """After a break. Behind a lock with a code, its owner is told, and the game waits."""
    ran, told = [], []
    phone_is = {"power": "  mWakefulness=Dozing", "activities": "KeyguardShowing=true"}
    left.shell = lambda *args: phone_is.get(args[-1], "")
    left._send = lambda command, args: ran.append(args[-1]) or b""
    left.adb_path, left._server, left.serial = "adb", (), "x"
    left.panel = type("Panel", (), {"alert": lambda self, *said: told.append(said)})()
    left._stand_by = lambda: None
    fronts = iter([("app", "NotificationShade"), ("game", "")])  # (unlocked, and the game opened by hand)
    left._front = lambda: next(fronts)
    left.start_app(GAME)
    assert len(ran) == 1 and "KEYCODE_WAKEUP" in ran[0] and len(told) == 1

    phone_is["activities"] = ""
    opened = []
    monkeypatch.setattr(phone.AdbDevice, "start_app", lambda self, package: opened.append(package))
    left._front = lambda: ("app", "launcher/.Home")
    left.start_app(GAME)
    assert opened == [GAME] and len(told) == 1


def test_a_phone_that_isnt_there_is_waited_for_until_stop(monkeypatch):
    monkeypatch.setattr(phone, "find_phone", lambda serial: None)
    stop = threading.Event()
    stop.set()
    with pytest.raises(Stopped):
        phone.open_device(Config().device, stop)


class Controls:
    """The controls on the phone, for ``serve``."""

    def __init__(self):
        self.start, self.ready = threading.Event(), threading.Event()
        self.told, self.alerts, self.how = [], [], "start"

    def tell(self, **state):
        self.told.append(state)

    def alert(self, title, text):
        self.alerts.append((title, text))

    def close(self):
        pass


def test_a_run_starts_with_its_controls_and_once_for_each_start(monkeypatch, tmp_path):
    """No controls: the app's own bot may be playing. Start tapped twice is one start."""
    controls, stop, leave = Controls(), threading.Event(), threading.Event()
    runs = []

    def play(cfg, device, stop, run, how):
        runs.append(controls.ready.is_set())
        run["villages"] = [{"name": "Home village", "battles": 2, "gold": 1_200, "elixir": 0, "dark": 0}]
        controls.start.set()  # (the second tap)
        threading.Timer(1.2, lambda: (leave.set(), stop.set())).start()
        return "Stopped: storage full in both villages"

    monkeypatch.setattr(phone, "_play", play)
    device = type("Device", (), {"watch": lambda self: None})()
    threading.Timer(0.7, controls.ready.set).start()
    phone.serve(Config(), tmp_path / "farmbot.toml", device, lambda on_set: controls, stop, leave)
    assert runs == [True] and controls.alerts == [
        ("Done", "Storage full in both villages\nPlayed for 0 min\nHome village: 2 battles, +1,200 gold")]
    kept = controls.told[-1]["run"]
    assert kept["ended"] == "Storage full in both villages" and kept["start"] <= kept["end"]


def test_a_run_without_the_controls_ends_like_any_other(monkeypatch, tmp_path):
    """``phone_panel = false``: no ``serve`` to begin the run's figures."""
    class Farm:
        storage_full = False

        def __init__(self, game, cfg, on_status, **_):
            self.status = on_status
            self.config, self.village = cfg, None

        def run(self):
            self.status("All done")

        session_fields = staticmethod(lambda: [])
        games_score = staticmethod(lambda: (None, None))

    ended = []
    device = SimpleNamespace(panel=None, took={}, hold=None, screen_size=lambda: (2400, 1080),
                             stop_filming=lambda: ended.append("filmed"), close=lambda: ended.append("closed"))
    monkeypatch.setattr(phone, "Bot", Farm)
    monkeypatch.setattr(phone, "Sizes", lambda *_: SimpleNamespace(save=lambda: None))
    monkeypatch.setattr(phone, "make_game", lambda *_: (device, SimpleNamespace()))
    monkeypatch.setattr(phone, "open_device", lambda *_: device)
    monkeypatch.setattr(phone, "_watch_battery", lambda *_: None)
    monkeypatch.setattr(phone.signal, "signal", lambda *_: None)
    cfg = Config()
    cfg.home, cfg.device.phone_panel = tmp_path, False
    phone.run(cfg, tmp_path / "farmbot.toml")
    assert ended == ["filmed", "closed"]


def test_what_a_run_did_counts_both_villages():
    tally, scores = phone.Tally(), iter(((6300, None), (6700, 6300)))
    bot = SimpleNamespace(session_fields=lambda: [("⏱️ Ran for", "42m"), ("🧱 Walls upgraded", "3")],
                          games_score=lambda: next(scores))
    assert tally.did(bot) == {"villages": [], "games": {"score": 6300, "gained": None},  # (kept from before: not read)
                              "other": ["Walls upgraded: 3"]}
    now, nothing = datetime(2026, 12, 24, 9), Loot(0, 0, 0)
    tally.home += [AttackRecord(now, nothing, nothing, Loot(500_000, 0, 10), stars=3, damage=100),
                   AttackRecord(now, nothing, nothing, None, stars=2, damage=70)]  # (its gain wasn't read)
    tally.builder += [Loot(74_000, 0, 0)]
    did = tally.did(bot)
    assert did["villages"] == [
        {"name": "Home village", "battles": 2, "gold": 500_000, "elixir": 0, "dark": 10, "stars": 2.5, "damage": 85},
        {"name": "Builder Base", "battles": 1, "gold": 74_000, "elixir": 0, "dark": 0}]
    assert did["games"] == {"score": 6700, "gained": 400}
    assert phone._in_words({"start": 0, "end": 42 * 60_000, **did}) == [
        "Played for 42 min", "Home village: 2 battles, +500,000 gold, +10 dark", "On average 2.5 stars, 85% damage",
        "Builder Base: 1 battle, +74,000 gold", "Clan Games: 6,700 points (+400)", "Walls upgraded: 3"]
    full = phone._in_words({"start": 0, "end": 0, "villages": [], "games": {"score": 10_000, "gained": 400}, "other": []})
    assert full[1].startswith("Clan Games: 10,000 points (+400). ") and "yours to pick" in full[1]


def test_phone_reports_search_costs_and_leaves_player_spending_out_of_loot():
    tally = phone.Tally()
    bot = SimpleNamespace(session_fields=lambda: [], games_score=lambda: (None, None))
    now, empty = datetime(2026, 12, 28, 16), Loot(0, 0, 0)
    last = AttackRecord(now, empty, Loot(22_570_000, 0, 0), Loot(22_519_600, 1_732_079, 18_444),
                        searches=36, search_cost=50_400, stars=3, damage=100)
    assert last.gained.gold == -50_400 and last.row()[7] == "-50400"
    tally.home += [last, AttackRecord(now, empty, empty, Loot(5000, 0, 0), search_cost=1400),
                   AttackRecord(now, empty, Loot(10_000_000, 0, 0), Loot(5, 500, 0), interrupted=True)]
    tally.builder_done({"gained": Loot(12_000, -50_000, 0)})
    tally.builder_done({"gained": Loot(40_000, 1, 0), "interrupted": True})
    run = tally.did(bot)
    assert run["villages"] == [
        {"name": "Home village", "battles": 3, "gold": 6400, "elixir": 1_732_079, "dark": 18_444,
         "stars": 3, "damage": 100},
        {"name": "Builder Base", "battles": 2, "gold": 12_000, "elixir": 0, "dark": 0}]
    assert run["other"] == ["Search fees: 51,800 gold", "Loot excluded after player input: 2"]


def test_a_setting_changed_on_the_phone_is_kept_where_it_was_read(tmp_path):
    path, cfg = tmp_path / "farmbot.toml", Config()
    save_config(cfg, path)
    accounts.Profiles.beside(path).save("Second", cfg)
    cfg.profiles.active = "Second"
    save_config(cfg, path)
    cfg = accounts.load_active(path)
    phone._use_setting(cfg, path, "bot.full_share", "0.9")
    assert cfg.bot.full_share == accounts.load_active(path).bot.full_share == 0.9
    assert load_config(path).bot.full_share != 0.9  # (the main file's are another account's)
    with pytest.raises(ValueError):
        phone._use_setting(cfg, path, "bot.full_share", "7")
    assert cfg.bot.full_share == 0.9


def test_sizes_that_dont_read_are_measured_again(tmp_path):
    path = tmp_path / "phone_sizes.json"
    path.write_text('{"2400x1080": {"ui_sc', "utf-8")
    game = type("Game", (), {"ui_scale": 0.0})()
    phone.Sizes(path, game, (2400, 1080))
    assert game.ui_scale == 0.0


@pytest.mark.parametrize("how, setting, stopped, busy, closes", [
    ("start", True, False, False, True),
    ("start", False, False, False, False),
    ("queue", False, False, False, True),  # (what its button says)
    ("start", True, True, False, False),  # stopped by hand: the game is the player's
    ("start", True, False, True, False),
])
def test_a_finished_run_closes_the_game_and_the_app_lets_go(monkeypatch, tmp_path, how, setting, stopped, busy, closes):
    controls, stop, leave = Controls(), threading.Event(), threading.Event()
    controls.how = how
    asked = []

    def play(cfg, device, stop, run, how):
        asked.append(how)
        if stopped:
            stop.set()
        return "Stopped: all done"

    def close_game():
        asked.append("closed")
        return not busy

    monkeypatch.setattr(phone, "_play", play)
    controls.start.set()
    if not closes:
        threading.Timer(1.0, leave.set).start()
    cfg = Config()
    cfg.bot.close_when_done = setting
    device = SimpleNamespace(watch=lambda: None, close_game=close_game)
    phone.serve(cfg, tmp_path / "farmbot.toml", device, lambda on_set: controls, stop, leave, start=False, ends=True)
    assert asked == [how] + ["closed"] * (closes or busy)
    assert leave.is_set() is not closes


def test_another_app_over_the_game_doesnt_spoil_a_finished_run():
    device = phone.PhoneDevice.__new__(phone.PhoneDevice)
    device._held = lambda: False

    def go_home():
        raise GameNotInFront("a system dialog")

    device._go_home = go_home
    assert device.close_game() is False
