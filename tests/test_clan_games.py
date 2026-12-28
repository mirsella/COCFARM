"""Clan Games (farmbot/tasks/clan_games.py), on screens recorded on 2026-11-22."""

import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from farmbot.game import Game, T
from farmbot.geometry import Rect
from farmbot.tasks import clan_games

from conftest import REPO_TEMPLATES, FakeClock, FakeDevice, fixture


@pytest.fixture(scope="module")
def repo_vision():
    from farmbot.vision import TemplateLibrary, Vision

    return Vision(TemplateLibrary(REPO_TEMPLATES), default_threshold=0.85)


def shot(name: str):
    return fixture(f"clan_games/{name}.webp")


def real_game(vision, screens, on_tap=None) -> tuple[Game, FakeDevice]:
    device = FakeDevice(screens, on_tap)
    clock = FakeClock()
    game = Game(device, vision, sleep=clock.sleep, clock=clock)
    game.rng = random.Random(0)
    return game, device


def showing(vision, name: str) -> Game:
    screen = shot(name)
    return real_game(vision, lambda d: screen)[0]


# -- when ------------------------------------------------------------------
@pytest.mark.parametrize("when, stage, ends", [
    (datetime(2026, 11, 22, 7, 59, tzinfo=timezone.utc), None, None),  # October's reward week ended Nov 4
    (datetime(2026, 11, 22, 8, 0, tzinfo=timezone.utc), "games", datetime(2026, 11, 28, 8, tzinfo=timezone.utc)),
    (datetime(2026, 11, 27, 23, 0, tzinfo=timezone.utc), "games", datetime(2026, 11, 28, 8, tzinfo=timezone.utc)),
    (datetime(2026, 11, 28, 8, 0, tzinfo=timezone.utc), "rewards", datetime(2026, 12, 5, 8, tzinfo=timezone.utc)),
    (datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc), None, None),
    (datetime(2027, 1, 3, 0, 0, tzinfo=timezone.utc), "rewards", datetime(2027, 1, 4, 8, tzinfo=timezone.utc)),
    (datetime(2026, 11, 10), None, None),  # no zone: taken as UTC
])
def test_phase_follows_the_monthly_calendar(when, stage, ends):
    assert clan_games.phase(when) == (stage, ends)


# -- telling challenges ----------------------------------------------------
@pytest.mark.parametrize("name, text, unit, kind", [
    ("StaR Collect0R", "Win 3 stars from Multiplayer Battles", None, "stars"),  # as the OCR read them
    ("BuildiN9 BOOM BOOM", "Win Builder Battles", None, "builder"),
    ("DestR0Y Tesla ToweRs", "Destroy 6 Hidden Teslas in Multiplayer Battles", None, "destroy"),
    ("RockiNg A10Ng", "Deploy 3 Golems", "golem", "unit"),
    ("Gold Grab", "Loot gold", None, "loot"),
    ("HealiNg Hut Havoc", "thstroy lx Hea[ng Hub in Buikier Ba.les.", None, "builder"),  # read live
    ("ICY ONsIaugHt", "Eun a Sbar in a Mdb+layer Battle using ab hast me Golan.", "ice_golem", "unit"),
    ("Gold Qab", "800000 God prom Mdtlayer", None, "loot"),
    ("Stan Collect0R", "Collect a totd 09 IOX Stars from Wltiplay", None, "stars"),
    ("DaRk ElixiR CHaIIeNge", "Loot at least SOOO Dark Elixir From a single Wlbiplayer Battie.", None, "loot"),
    ("Something New", "Donate 40 housing space of troops", "golem", None),  # donations: never
    ("Lava is love", "Donate Lava Hounds", "lava_hound", None),
    ("Something New", "Win 2 Clan War battles", None, None),
    ("Mystery", "Do the thing", None, None),
    ("Mystery", "Use 3 Golems", "golem", "unit"),
    ("ReigNiNg CHaMPi0N", "Earn a star in 3x rndtVlayor using Ch�npion.", None, "unit"),  # read live: a hero's
    ("Queen's Gambit", "Earn 3 stars using the Archer Queen", None, "unit"),  # "using" one: only with it
    ("Battle BliMp Boogie", "Eu�n a Sbar in a Mdb+layer� Battle using ab hast me Batth Rimp.", None, "unit"),
    ("Dank Spell Fact0RY Sabotage", "ax D�k Spdl Factory in Wlbiplayor", None, "destroy"),  # read live
    ("Something New", "4x Mortar in Mdtiplayor", None, "destroy"),  # ("Destroy" didn't read: the building did)
    ("WiNNiNg Stneak", "Wtn S x MdbWayer� Battles in a row.", None, None),
])
def test_classify_from_noisy_reads(name, text, unit, kind):
    assert clan_games.classify(name, text, unit) == kind


# -- the board -------------------------------------------------------------
def test_reads_the_tiles_and_their_points(repo_vision):
    game = showing(repo_vision, "board_free")
    tiles = clan_games.read_tiles(game)
    assert [t.points for t in tiles] == [200, 150, 150, 200, 300, 150, 150, 100]
    units = clan_games._unit_pictures(game)
    found = {clan_games.unit_on(t.art, units) for t in tiles} - {None}
    assert found == {"lava_hound", "rage_spell", "golem", "jump_spell"}
    assert not clan_games.going(game)


def test_a_going_challenge_is_seen_and_the_rest_are_grey(repo_vision):
    game = showing(repo_vision, "board_active")
    assert clan_games.going(game)
    assert clan_games.read_tiles(game) == []  # greyed tiles can't be started


def test_a_greyed_start_is_not_pressed(repo_vision):
    busy = showing(repo_vision, "board_busy")
    match = busy.find(T.CG_START)
    assert match is not None and not clan_games._green(busy.screen, match)
    popup = showing(repo_vision, "popup_star_collector")
    match = popup.find(T.CG_START)
    assert match is not None and clan_games._green(popup.screen, match)


def test_the_army_window_shows_which_units_are_there(repo_vision):
    game = real_game(repo_vision, lambda d: fixture("army_window_2026.webp"))[0]
    game.refresh()
    band = game.find(T.CASTLE_ROW)
    if band is None:
        pytest.skip("the Clan Castle row isn't found on this screen")
    left = band.x - clan_games.ARMY_LEFT
    area = Rect(left, 0, game.size[0] - left, band.y)
    pictures = clan_games._unit_pictures(game)
    there = {n for n, p in pictures.items() if clan_games.in_army(game.screen, area, p)}
    assert {"bat_spell", "bowler", "electro_dragon", "thrower"} <= there
    assert not {"golem", "lava_hound", "jump_spell"} & there


def test_rewards_pick_items_first(repo_vision):
    game = showing(repo_vision, "rewards_tab")
    infos = game.find_all(T.CG_INFO, threshold=clan_games.REWARD_SURE)
    assert any(abs(i.x - 461) < 15 and abs(i.y - 404) < 15 for i in infos)  # tier I's item


# -- a whole look ------------------------------------------------------------
def test_play_starts_the_best_challenge_it_can_do(repo_vision, monkeypatch):
    """Every challenge reads as Star Collector here: the 300-point one is started."""
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["Star Collector", "Win 3 stars"])
    screens = {n: shot(n) for n in ("village_choose", "board_free", "popup_star_collector", "popup_trash")}
    state = {"now": "village_choose"}
    picked = []

    def hit(name, x, y):
        m = repo_vision.find(screens[state["now"]], name)
        return m is not None and abs(m.x - x) <= m.w // 2 + 4 and abs(m.y - y) <= m.h // 2 + 4

    def on_tap(x, y):
        now = state["now"]
        if now == "village_choose":
            state["now"] = "board_free"
        elif now == "board_free":
            if hit(T.CG_CLOSE, x, y):
                state["now"] = "village_choose"
            else:
                picked.append((x, y))
                state["now"] = "popup_star_collector"
        elif now == "popup_star_collector":
            state["now"] = "popup_trash" if hit(T.CG_START, x, y) else "board_free"
        elif now == "popup_trash":
            state["now"] = "village_choose" if hit(T.CG_CLOSE, x, y) else "board_free"

    game, device = real_game(repo_vision, lambda d: screens[state["now"]], on_tap)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False, memory=clan_games.Memory())
    assert visit.started == "Star Collector"
    assert state["now"] == "village_choose"  # the board was closed again
    tiles = clan_games.read_tiles(real_game(repo_vision, lambda d: screens["board_free"])[0])
    best = max(tiles, key=lambda t: t.points)
    assert picked[-1] == best.point or abs(picked[-1][0] - best.point[0]) < 10


def test_play_leaves_a_going_challenge_alone(repo_vision, monkeypatch):
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["Your Score: 120/10000"])
    screens = {n: shot(n) for n in ("village_active", "board_active")}
    state = {"now": "board_active"}
    game, device = real_game(repo_vision, lambda d: screens[state["now"]],
                             lambda x, y: state.update(now="village_active"))
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False)
    assert visit.going and not visit.started and visit.wait == clan_games.LOOK_EVERY
    assert state["now"] == "village_active"


def test_play_stops_at_the_score_cap(repo_vision, monkeypatch):
    monkeypatch.setattr(clan_games, "_glyph_fraction", lambda part, vision: None)  # (the score the OCR reads here)
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["10000/10000"])
    game = showing(repo_vision, "board_free")
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False)
    assert visit.capped


def test_what_a_run_earned_counts_from_the_first_board_read(make_game, monkeypatch):
    game, _ = make_game(lambda d: np.zeros((1080, 1920, 3), np.uint8))
    memory, scores = clan_games.Memory(score=3000), iter((None, (3900, 10000), (4300, 10000)))  # (3000: kept)
    for name, says in (("ready", True), ("open_board", True), ("close_board", None)):
        monkeypatch.setattr(clan_games, name, lambda *_, says=says: says)
    monkeypatch.setattr(clan_games, "read_score", lambda _: next(scores))
    firsts = []
    for _ in range(3):
        clan_games.play(game, SimpleNamespace(trade_in=False, goal="1000"), builder=False, memory=memory)
        firsts.append(memory.first_score)
    assert firsts == [None, 3900, 3900] and memory.score == 4300


def test_the_score_is_read_again_once_a_done_challenges_points_are_in(make_game, monkeypatch):
    game, _ = make_game(lambda d: np.zeros((1080, 1920, 3), np.uint8))
    scores = iter(((7200, 10000), (7800, 10000)))
    for name, says in (("ready", True), ("open_board", True), ("close_board", None), ("going", False)):
        monkeypatch.setattr(clan_games, name, lambda *_, says=says: says)
    monkeypatch.setattr(clan_games, "read_score", lambda _: next(scores))
    monkeypatch.setattr(clan_games, "_from_board", lambda *_: clan_games.Visit())
    monkeypatch.setattr(game, "find_all", lambda *_, **__: [1])  # the others in colour: none is going
    memory = clan_games.Memory(going=("Bombs Away!", "builder"))
    clan_games.play(game, SimpleNamespace(trade_in=False), builder=False, memory=memory)
    assert (memory.first_score, memory.score) == (7200, 7800)


def test_play_stops_at_the_goal(repo_vision, monkeypatch):
    """4,000 is the bonus tier some stop at: past it with "Play up to 4,000", no challenge is taken."""
    monkeypatch.setattr(clan_games, "_glyph_fraction", lambda part, vision: None)  # (the score the OCR reads here)
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["4100/10000"])
    visit = clan_games.play(showing(repo_vision, "board_free"), SimpleNamespace(trade_in=True, goal="4000"),
                            builder=False)
    assert visit.capped
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["3900/10000"])
    visit = clan_games.play(showing(repo_vision, "board_free"), SimpleNamespace(trade_in=False, goal="4000"),
                            builder=False)
    assert not visit.capped
    assert clan_games.goal_of(SimpleNamespace()) == 10000 and clan_games.goal_of(SimpleNamespace(goal="x")) == 10000


def test_the_score_is_counted_when_it_doesnt_read(repo_vision, monkeypatch):
    """The score didn't read: the last one read plus the challenges done since counts toward the goal."""
    monkeypatch.setattr(clan_games, "_glyph_fraction", lambda part, vision: None)  # (the score the OCR reads here)
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: [])
    memory = clan_games.Memory(score=3800)
    visit = clan_games.play(showing(repo_vision, "board_free"), SimpleNamespace(trade_in=False, goal="4000"),
                            builder=False, memory=memory)
    assert not visit.capped and memory.first_score is None
    memory.score += 300  # (a 300-point challenge done)
    visit = clan_games.play(showing(repo_vision, "board_free"), SimpleNamespace(trade_in=False, goal="4000"),
                            builder=False, memory=memory)
    assert visit.capped


def test_settings_round_trip():
    from farmbot import config, form

    cfg = config.Config()
    assert not cfg.clan_games.enabled and cfg.clan_games.trade_in and cfg.clan_games.rewards
    names = {f.path for f in form.FIELDS}
    assert {"clan_games.enabled", "clan_games.trade_in", "clan_games.rewards"} <= names


def test_play_trades_in_a_challenge_it_cant_do(repo_vision, monkeypatch):
    """Every challenge reads as a donation here: the lowest is started and trashed."""
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["Helping Hand", "Donate 40 housing space"])
    names = ("village_choose", "board_free", "popup_star_collector", "popup_trash", "trash_confirm", "board_busy")
    screens = {n: shot(n) for n in names}
    state = {"now": "village_choose"}
    picked = []

    def hit(name, x, y):
        m = repo_vision.find(screens[state["now"]], name)
        return m is not None and abs(m.x - x) <= m.w // 2 + 4 and abs(m.y - y) <= m.h // 2 + 4

    def on_tap(x, y):
        now = state["now"]
        if now == "village_choose":
            state["now"] = "board_free"
        elif now in ("board_free", "board_busy"):
            if hit(T.CG_CLOSE, x, y):
                state["now"] = "village_choose"
            elif now == "board_free":
                picked.append((x, y))
                state["now"] = "popup_star_collector"
        elif now == "popup_star_collector":
            state["now"] = "popup_trash" if hit(T.CG_START, x, y) else "board_free"
        elif now == "popup_trash":
            state["now"] = "trash_confirm" if hit(T.CG_TRASH, x, y) else "board_free"
        elif now == "trash_confirm":
            state["now"] = "board_busy" if hit(T.OKAY, x, y) else now

    game, _ = real_game(repo_vision, lambda d: screens[state["now"]], on_tap)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False)
    assert visit.traded and visit.wait == clan_games.TRASH_WAIT
    assert state["now"] == "village_choose"
    lowest = min(clan_games.read_tiles(real_game(repo_vision, lambda d: screens["board_free"])[0]),
                 key=lambda t: t.points)
    assert abs(picked[-1][0] - lowest.point[0]) < 10 and abs(picked[-1][1] - lowest.point[1]) < 10

    state["now"] = "village_choose"
    game, device = real_game(repo_vision, lambda d: screens[state["now"]], on_tap)
    visit = clan_games.play(game, SimpleNamespace(trade_in=False), builder=False)
    assert not visit.traded and not visit.started  # trading in is off: nothing is trashed


def test_ocr_reading_nothing_trades_nothing_in(repo_vision, monkeypatch):
    """No challenge read (OCR down): none is thrown away, it may be doable."""
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: [])
    screens = {n: shot(n) for n in ("board_free", "popup_star_collector", "village_choose")}
    state = {"now": "board_free"}
    trashed = []

    def on_tap(x, y):
        now = state["now"]
        m = repo_vision.find(screens[now], T.CG_CLOSE)
        if m is not None and abs(m.x - x) < m.w and abs(m.y - y) < m.h:
            state["now"] = "village_choose"
        elif now == "board_free":
            state["now"] = "popup_star_collector"
        elif now == "popup_star_collector":
            start = repo_vision.find(screens[now], T.CG_START)
            if start is not None and abs(start.x - x) < start.w and abs(start.y - y) < start.h:
                trashed.append((x, y))
            state["now"] = "board_free"

    game, _ = real_game(repo_vision, lambda d: screens[state["now"]], on_tap)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False)
    assert not visit.traded and not trashed and visit.wait == clan_games.LOOK_AGAIN


# -- in the bot's round ------------------------------------------------------
def _games_bot(make_game, when, enabled=True):
    from farmbot.bot import Bot
    from farmbot.config import Config

    from conftest import blank_screen

    cfg = Config()
    cfg.clan_games.enabled = enabled
    clock = {"now": when}
    game, device = make_game(lambda d: blank_screen())
    return Bot(game, cfg, now=lambda: clock["now"]), device, clock


def test_the_round_plays_the_games_only_while_they_run(make_game, monkeypatch):
    calls = []
    monkeypatch.setattr(clan_games, "play", lambda game, cfg, builder, memory, full=(), per_battle=None, **_: calls.append(1) or clan_games.Visit(
        going=True, wait=clan_games.LOOK_EVERY))
    monkeypatch.setattr(clan_games, "collect_rewards", lambda game: calls.append("rewards") or None)

    bot, device, _ = _games_bot(make_game, datetime(2026, 11, 23, 12, 0), enabled=False)
    bot._clan_games()
    assert calls == [] and device.taps == []  # off

    bot, _, _ = _games_bot(make_game, datetime(2026, 11, 12, 12, 0))
    bot._clan_games()
    assert calls == []  # no games

    bot, _, clock = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))  # naive local time, as the bot has it
    bot._clan_games()
    assert calls == [1] and bot._games_after == datetime(2026, 11, 23, 13, 0)
    clock["now"] = datetime(2026, 11, 23, 12, 30)
    bot._clan_games()
    assert calls == [1]  # an hour between looks (the caravan's "Choose" isn't showing)
    clock["now"] = datetime(2026, 11, 23, 13, 1)
    bot._clan_games()
    assert calls == [1, 1]


def test_the_round_doesnt_follow_choose_after_a_trade_in(make_game, monkeypatch):
    calls = []
    monkeypatch.setattr(clan_games, "play", lambda game, cfg, builder, memory, full=(), per_battle=None, **_: calls.append(1) or clan_games.Visit(
        traded=True, wait=clan_games.TRASH_WAIT))
    bot, _, clock = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    monkeypatch.setattr(bot.game, "has", lambda name: True)
    monkeypatch.setattr(bot.game, "find", lambda name, *a, **k: object() if name == T.CG_CHOOSE else None)
    bot._clan_games()
    clock["now"] = datetime(2026, 11, 23, 12, 5)
    bot._clan_games()
    assert calls == [1]  # "Choose" shows, but the 10 minutes after a trash aren't over
    bot._games_choose = True  # a challenge was going: "Choose" means it's done
    bot._clan_games()
    assert calls == [1, 1]


def test_the_board_is_scrolled_to_its_end_for_the_rest(repo_vision, monkeypatch):
    """13 challenges don't fit: the last five are further down. (Recorded with
    one going, so all grey: the medal is looked for in grey too here.)"""
    views = {0: shot("board_top_busy"), 1: shot("board_bottom_busy")}
    state = {"page": 0, "swipes": []}

    def swipe(x1, y1, x2, y2, *rest):
        inside = 190 < y1 < 660  # it starts on the tiles, below the tabs (a swipe from above scrolls nothing)
        state["swipes"].append((y1, y2))
        if inside:
            state["page"] = 1 if y2 < y1 else 0

    game, device = real_game(repo_vision, lambda d: views[state["page"]])
    device.swipe = swipe
    plain = game.find_all
    monkeypatch.setattr(game, "find_all", lambda name, threshold=None, region=None: plain(
        name, 0.7 if name == T.CG_MEDAL else threshold, region))
    clan_games._scroll.update(page=0, swipe=None)
    tiles = clan_games.read_board(game)
    assert [(t.page, t.points) for t in tiles] == [
        (0, 200), (0, 150), (0, 150), (0, 150), (0, 150), (0, 100), (0, 150),  # (the first is the one going)
        (1, 150), (1, 150), (1, 300), (1, 800), (1, 300)]
    assert state["page"] == 1  # left at its end: the challenges there are opened first
    swipes = len(state["swipes"])
    eight_hundred = next(t for t in tiles if t.points == 800)
    clan_games._open_tile(game, eight_hundred)
    assert len(state["swipes"]) == swipes and device.taps[-1] == eight_hundred.point  # no scrolling to tap it
    clan_games._open_tile(game, tiles[1])
    assert state["page"] == 0 and device.taps[-1] == tiles[1].point  # scrolled back up for one at the top


def test_reads_how_far_the_going_challenge_is(repo_vision):
    from farmbot import redact

    if not redact.read_text(shot("board_active")[:60, :200], 1.0) and redact.read_text(shot("board_active"), 1.0) is None:
        pytest.skip("Windows OCR isn't available")
    assert clan_games.read_progress(showing(repo_vision, "board_active")) == (0, 3)  # Star Collector
    assert clan_games.read_progress(showing(repo_vision, "board_top_busy")) == (0, 6)  # Destroy Tesla Towers
    assert clan_games.read_progress(showing(repo_vision, "board_progress")) == (8, 10)  # the bar's yellow behind
    assert clan_games.read_score(showing(repo_vision, "board_after_done")) == (1100, 10000)  # (its bar filling)
    assert clan_games.read_progress(showing(repo_vision, "board_free")) is None  # none going


def test_the_going_challenge_is_told_from_its_window(repo_vision, monkeypatch):
    """After a restart the bot doesn't know what's going: it opens it (its Trash shows) to see."""
    read = []
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: read.append(image.shape) or ["Star Collector", "3 stars"])
    screens = {n: shot(n) for n in ("board_active", "popup_trash", "village_active")}
    state = {"now": "board_active"}

    def hit(name, x, y):
        m = repo_vision.find(screens[state["now"]], name)
        return m is not None and abs(m.x - x) <= m.w // 2 + 4 and abs(m.y - y) <= m.h // 2 + 4

    def on_tap(x, y):
        if hit(T.CG_CLOSE, x, y):
            state["now"] = "village_active"
        elif state["now"] == "board_active":
            state["now"] = "popup_trash"
        elif state["now"] == "popup_trash":
            state["now"] = "board_active"  # (the Challenges tab: the window closes)

    game, _ = real_game(repo_vision, lambda d: screens[state["now"]], on_tap)
    memory = clan_games.Memory()
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False, memory=memory)
    assert visit.going and visit.kind == "stars" and memory.going == ("Star Collector", "stars")
    assert state["now"] == "village_active"
    state["now"] = "board_active"
    looks = len(read)
    clan_games.play(game, SimpleNamespace(trade_in=True), builder=False, memory=memory)
    assert len(read) - looks <= 4  # remembered: only the score and progress (two tries each) are read again


def test_the_name_over_a_trash_is_read(repo_vision):
    from farmbot import redact

    screen = shot("popup_trash")
    if redact.read_text(screen, 1.0) is None:
        pytest.skip("Windows OCR isn't available")
    game = showing(repo_vision, "popup_trash")
    button = game.find(T.CG_TRASH)
    name, _ = clan_games.read_popup(game.screen, button.point, trash=True)
    assert clan_games.known_name(name) == "star collector"


def test_battles_fight_on_only_for_challenges_they_help(make_game):
    bot, _, clock = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    assert not bot._fight_for_games()  # nothing going
    bot._games_going = ("Star Collector", "stars")
    assert bot._fight_for_games()
    bot._games_going = ("Gold Grab", "loot")
    assert not bot._fight_for_games()  # loot: leaving early once it's in is right
    bot._games_going = ("Destroy Tesla Towers", "destroy")
    bot.config.clan_games.fight_on = False
    assert not bot._fight_for_games()  # switched off
    bot.config.clan_games.fight_on = True
    clock["now"] = datetime(2026, 11, 29, 12, 0)
    assert not bot._fight_for_games()  # the games are over


def test_the_round_remembers_what_is_going(make_game, monkeypatch):
    monkeypatch.setattr(clan_games, "play", lambda game, cfg, builder, memory, full=(), per_battle=None, **_: clan_games.Visit(
        started="Star Collector", kind="stars", name="Star Collector", wait=clan_games.LOOK_EVERY))
    bot, _, _ = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    bot._clan_games()
    assert bot._games_going == ("Star Collector", "stars") and bot._fight_for_games()


def test_a_going_challenge_whose_stopwatch_isnt_found_is_kept_while_the_others_are_grey(make_game, monkeypatch, tmp_path):
    """On the phone, Dark Elixir Heist's stopwatch wasn't found once: the bot forgot the challenge."""
    monkeypatch.chdir(tmp_path)
    game, _ = make_game(lambda d: np.zeros((720, 1280, 3), np.uint8))
    for name, says in (("ready", True), ("open_board", True), ("close_board", None), ("read_score", (6300, 10000)),
                       ("going", False)):
        monkeypatch.setattr(clan_games, name, lambda *a, says=says: says)
    monkeypatch.setattr(game, "find_all", lambda name, *a, **k: [])  # no other in colour: none can be started
    game.refresh()
    memory = clan_games.Memory(going=("Dark Elixir Heist", "loot"), going_points=300, sure=True, progress=2161)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False, memory=memory)
    assert visit.going and visit.name == "Dark Elixir Heist"
    assert memory.going == ("Dark Elixir Heist", "loot") and memory.going_points == 300 and memory.progress == 2161
    assert list((tmp_path / clan_games.BOARD_SCREENS).glob("*.png"))  # kept, to see why


def test_a_missed_read_does_not_forget_or_confirm_a_previous_challenge(monkeypatch):
    memory = clan_games.Memory(going=("Star Collector", "stars"), going_points=800, progress=4)
    monkeypatch.setattr(clan_games, "read_going", lambda game: None)
    visit = clan_games._while_going(None, SimpleNamespace(trade_in=False), memory, None, None, ())
    assert not visit.kind and not memory.sure
    assert (memory.going == ("Star Collector", "stars") and memory.going_points == 800 and memory.progress == 4)


def _expired_board():
    # On a phone the red frame measures 138 x 181. The X sits over the
    # picture, above the old progress bar.
    screen = np.full((920, 1600, 3), 225, np.uint8)
    red = (30, 20, 230)
    cv2.rectangle(screen, (690, 140), (827, 320), red, -1)
    cv2.rectangle(screen, (700, 150), (817, 267), (220, 200, 190), -1)
    cv2.rectangle(screen, (696, 285), (821, 312), (65, 65, 65), -1)
    cv2.drawMarker(screen, (759, 209), red, cv2.MARKER_TILTED_CROSS, 40, 10)
    return screen


def test_expiry_needs_both_the_frame_and_the_cross():
    board = _expired_board()
    assert clan_games._expired_tile(board).point == (759, 209)
    board[160:260, 710:810] = 220
    assert clan_games._expired_tile(board) is None
    cv2.line(board, (739, 189), (779, 229), (30, 20, 230), 8)
    assert clan_games._expired_tile(board) is None
    board = _expired_board()
    board[:, :702] = 220
    assert clan_games._expired_tile(board) is None


def test_expired_challenge_is_trashed_without_gems_or_a_cooldown(repo_vision, monkeypatch):
    expired = _expired_board()
    popup = expired.copy()
    popup[320:420, 890:1190] = (40, 215, 120)  # Add Time (gems)
    trash = repo_vision.library.get(T.CG_TRASH)[0][1]
    h, w = trash.shape[:2]
    popup[366:366 + h, 1231:1231 + w] = trash
    free = np.full_like(expired, 225)
    medal = repo_vision.library.get(T.CG_MEDAL)[0][1]
    mh, mw = medal.shape[:2]
    free[285:285 + mh, 799:799 + mw] = medal
    after_trash = iter([popup, free])

    def screen(device):
        if len(device.taps) == 2:
            return next(after_trash, free)
        return popup if device.taps else expired

    game, device = real_game(repo_vision, screen)
    monkeypatch.setattr(clan_games, "open_board", lambda game: game.refresh() is not None)
    monkeypatch.setattr(clan_games, "close_board", lambda game: None)
    monkeypatch.setattr(clan_games, "_title", lambda game: object())
    monkeypatch.setattr(clan_games, "read_score", lambda game: (9650, 10000))
    monkeypatch.setattr(clan_games, "going", lambda game: pytest.fail("the expired tile takes precedence"))
    memory = clan_games.Memory(going=("Star Collector", "stars"), going_points=800, progress=4, idle=2)
    restored = []

    def choose(game, cfg, builder, memory, full, per_battle, finished, visit, home):
        assert game.screen is free and restored == [True] and not finished
        assert memory.going is memory.going_points is memory.progress is None
        assert memory.idle == 0 and memory.score == 9650
        return clan_games.Visit(started="Gold Grab")

    monkeypatch.setattr(clan_games, "_from_board", choose)
    visit = clan_games.play(
        game,
        SimpleNamespace(trade_in=True),
        False,
        memory,
        ended=lambda: restored.append(memory.army_due),
    )
    assert visit.started == "Gold Grab" and not visit.going
    (x, y), (tx, ty) = device.taps
    assert abs(x - 759) < 10 and abs(y - 209) < 10
    assert 1231 < tx < 1231 + w and 366 < ty < 366 + h


@pytest.mark.parametrize("trade_in, button", [(False, None), (True, T.CG_START), (True, T.CG_TRASH)])
def test_expired_challenge_never_keeps_battles_going(make_game, monkeypatch, trade_in, button):
    board = _expired_board()
    board[320:420, 890:1190] = (40, 215, 120)  # Only the paid button is visible.
    game, device = make_game(lambda d: board)
    game.refresh()
    for name, result in (("ready", True), ("open_board", True), ("close_board", None), ("read_score", (9650, 10000))):
        monkeypatch.setattr(clan_games, name, lambda *_, result=result: result)

    def open_tile(game, tile):
        assert trade_in
        return SimpleNamespace(name=button, point=(1020, 360), score=0.9, w=90, h=38)

    monkeypatch.setattr(clan_games, "_open_tile", open_tile)
    memory = clan_games.Memory(going=("Star Collector", "stars"), going_points=800, sure=True, progress=4)
    visit = clan_games.play(game, SimpleNamespace(trade_in=trade_in), False, memory)
    assert not (visit.going or visit.started or visit.traded or device.taps)
    assert not memory.sure
    assert memory.going is memory.going_points is memory.progress is None
    assert memory.score == 9650


@pytest.mark.parametrize("active,second_read", [(False, (10000, 10000)), (True, (9950, 10000)), (True, None)])
def test_medals_reaching_the_goal_prevent_starting_another_challenge(make_game, monkeypatch, active, second_read):
    game, _ = make_game(lambda d: np.zeros((920, 1600, 3), np.uint8))
    for name, result in (("ready", True), ("open_board", True), ("close_board", None), ("read_progress", (1, 1))):
        monkeypatch.setattr(clan_games, name, lambda *_, result=result: result)
    monkeypatch.setattr(clan_games, "going", lambda game: active and game.clock() < clan_games.MEDALS_WAIT)
    scores = iter(((9950, 10000), second_read))
    monkeypatch.setattr(clan_games, "read_score", lambda game: next(scores))
    monkeypatch.setattr(game, "find_all", lambda *_: [1])
    monkeypatch.setattr(clan_games, "_from_board", lambda *_: pytest.fail("already at goal"))
    memory = clan_games.Memory(score=9950, going=("Gold Grab", "loot"), going_points=150)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), False, memory)
    assert visit.capped and memory.score == 10000 and memory.first_score == 9950


@pytest.mark.parametrize("previous", [9500, None])
def test_already_awarded_points_are_not_counted_twice_on_a_failed_reread(make_game, monkeypatch, previous):
    game, _ = make_game(lambda d: np.zeros((920, 1600, 3), np.uint8))
    for name in ("ready", "open_board", "close_board"):
        monkeypatch.setattr(clan_games, name, lambda *_: True)
    monkeypatch.setattr(clan_games, "going", lambda game: game.clock() < clan_games.MEDALS_WAIT)
    monkeypatch.setattr(clan_games, "read_progress", lambda game: (1, 1))
    scores = iter(((9800, 10000), None))
    monkeypatch.setattr(clan_games, "read_score", lambda game: next(scores))
    monkeypatch.setattr(clan_games, "_from_board", lambda *_: clan_games.Visit())
    memory = clan_games.Memory(score=previous, going=("Gold Grab", "loot"), going_points=300)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), False, memory)
    assert not visit.capped and memory.score == 9800


def test_a_done_challenges_medals_are_let_land_before_the_board_is_read(repo_vision, monkeypatch):
    """Star Collector done (recorded 2026-11-22): opening the board sends its medals
    flying to the score, over the next tiles; once they're in, all 8 read."""
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: [])
    flying, landed = shot("board_done"), shot("board_after_done")
    game, _ = real_game(repo_vision, lambda d: flying if game.clock() < 2.0 else landed)
    seen = []
    monkeypatch.setattr(clan_games, "_choose", lambda game, tiles, *a: seen.extend(tiles))
    memory = clan_games.Memory(going=("Star Collector", "stars"))
    clan_games.play(game, SimpleNamespace(trade_in=False), builder=False, memory=memory)
    assert [t.points for t in seen] == [200, 150, 150, 150, 150, 100, 150, 150]
    assert memory.going is None


def test_the_board_waits_for_the_note_while_fighting_on(make_game, monkeypatch):
    """Fighting on, the board is looked at once the note says "Completed!", or after a few battles with no note."""
    calls, notes = [], []
    monkeypatch.setattr(clan_games, "play", lambda game, cfg, builder, memory, full=(), per_battle=None, **_: calls.append(1) or clan_games.Visit(
        going=True, kind="stars", name="Star Collector", wait=clan_games.LOOK_EVERY))
    monkeypatch.setattr(clan_games, "note_says", lambda part, vision=None: notes.pop(0))
    bot, _, clock = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    bot.config.clan_games.stuck_after = "0"  # (a stuck challenge: its own test)
    real_note = bot._games_note

    def games_note():  # what attack.finish_battle caught after Return Home: a note's bar, or None
        bot.game.games_note = None if notes[0] is None else np.zeros((4, 4, 3), np.uint8)
        if notes[0] is None:
            notes.pop(0)
        real_note()

    bot._games_note = games_note
    bot._clan_games()
    assert calls == [1]
    notes[:] = [(3, 10)]
    bot._games_note()
    clock["now"] = datetime(2026, 11, 23, 12, 5)
    bot._clan_games()
    assert calls == [1]  # progress noted: not done yet
    notes[:] = ["done"]
    bot._games_note()
    bot._clan_games()
    assert calls == [1, 1]  # completed: looked at for its points
    notes[:] = [None] * GAMES_QUIET()
    for _ in range(GAMES_QUIET() - 1):
        bot._games_note()
        bot._clan_games()
    assert calls == [1, 1]
    bot._games_note()
    bot._clan_games()
    assert calls == [1, 1, 1]  # no note for a few battles: looked at anyway
    bot.config.clan_games.fight_on = False
    bot._games_quiet = 99
    bot._clan_games()
    assert calls == [1, 1, 1]  # not fighting on: hourly (or when a note says it's done)


def GAMES_QUIET():
    from farmbot import bot

    return bot.GAMES_QUIET


def test_the_note_after_a_battle_is_read(repo_vision, monkeypatch):
    from farmbot import redact

    if redact.read_text(shot("village_note_done"), 1.0) is None:
        pytest.skip("Windows OCR isn't available")
    assert clan_games.read_note(showing(repo_vision, "village_note_done")) == "done"
    assert clan_games.read_note(showing(repo_vision, "village_after_battle"), wait=1) is None


@pytest.mark.parametrize("read, done", [(["C0Mp1ete�!"], True), (["Completed!"], True), (["3/10"], False),
                                        ([], False)])
def test_completed_as_read(read, done):
    assert clan_games._completed(read) is done


# -- full storages -------------------------------------------------------------
@pytest.mark.parametrize("name, text, needs", [
    ("Gold GRab", "", ("gold",)),
    ("Dank ElixiR CHaIIeNge", "", ("dark",)),
    ("Heavy Lifting", "", ("dark",)),
    ("Elixir Embezzlement", "", ("elixir",)),
    ("Loot Grab", "Loot 500,000 Gold from Multiplayer Battles", ("gold",)),
    ("Loot Grab", "Loot 2,000 Dark Elixir", ("dark",)),
    ("Plunder", "Loot resources", ("gold", "elixir", "dark")),
])
def test_loot_challenges_know_their_storage(name, text, needs):
    assert clan_games.loot_for(name, text) == needs


def test_the_stopwatch_is_seen_behind_a_sack_of_gold(repo_vision):
    """Its hand turns, and Gold Grab's sack reaches over it (0.72 against a picture taken on another tile)."""
    assert clan_games.going(showing(repo_vision, "board_gold_grab"))
    for name in ("board_free", "board_after_done", "village_choose", "village_active", "strip_folded"):
        assert not clan_games.going(showing(repo_vision, name)), name


def test_what_is_known_is_kept_for_these_games(tmp_path):
    tile = clan_games.Tile((0, 0), 300, (np.arange(144 * 144 * 3) % 251).astype(np.uint8).reshape(144, 144, 3),
                           name="Gold Grab", text="Loot gold", kind="loot")
    memory = clan_games.Memory(going=("Star Collector", "stars"), going_points=800, score=2700)
    memory.keep(tile)
    path = clan_games.memory_path(tmp_path / "Ava.village.json")
    assert path.name == "Ava.clan_games.json"
    ends = datetime(2026, 11, 28, 8, tzinfo=timezone.utc)
    memory.save(path, ends)
    again = clan_games.Memory.load(path, ends)
    same = clan_games.Tile((5, 5), 300, tile.art.copy())
    assert again.recall(same) and same.name == "Gold Grab" and same.kind == "loot"
    assert again.going == ("Star Collector", "stars") and again.going_points == 800 and again.score == 2700
    later = clan_games.Memory.load(path, datetime(2026, 12, 28, 8, tzinfo=timezone.utc))
    # Next month's games: the challenges are still told apart, but the score and the one going are over.
    assert later.recall(clan_games.Tile((5, 5), 300, tile.art.copy()))
    assert later.going is None and later.score is None and later.attempt is None
    assert not clan_games.Memory.load(tmp_path / "none.json", ends).known


def test_a_going_challenge_kept_from_before_is_looked_at_once(repo_vision, monkeypatch):
    """The file said Star Collector, but Dark Elixir Heist was started after: its window tells."""
    reads = []
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: reads.append(1) or ["Dark Elixir Heist", "Loot 4000"])
    screens = {n: shot(n) for n in ("board_active", "popup_trash", "village_active")}
    state = {"now": "board_active"}

    def hit(name, x, y):
        m = repo_vision.find(screens[state["now"]], name)
        return m is not None and abs(m.x - x) <= m.w // 2 + 4 and abs(m.y - y) <= m.h // 2 + 4

    def on_tap(x, y):
        if hit(T.CG_CLOSE, x, y):
            state["now"] = "village_active"
        elif state["now"] == "board_active":
            state["now"] = "popup_trash"
        elif state["now"] == "popup_trash":
            state["now"] = "board_active"

    game, _ = real_game(repo_vision, lambda d: screens[state["now"]], on_tap)
    memory = clan_games.Memory(going=("Star Collector", "stars"), going_points=800)  # (as loaded: not sure)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False, memory=memory)
    assert visit.name == "Dark Elixir Heist" and visit.kind == "loot" and memory.sure
    assert memory.going_points is None  # not Star Collector's 800


def test_what_the_farm_cant_do():
    art = np.zeros((4, 4, 3), np.uint8)
    memory = clan_games.Memory(army={"golem": True})
    cant = lambda kind, unit=None, builder=False: clan_games.cant_do(  # noqa: E731
        clan_games.Tile((0, 0), 100, art, unit=unit, name="x", kind=kind), builder, memory)
    assert cant(None) and cant("builder") and not cant("builder", builder=True)
    assert cant("unit", "lava_hound") and cant("unit") and not cant("unit", "golem")
    assert not cant("stars") and not cant("loot") and not cant("destroy")


def test_one_it_cant_do_is_cleared_out_after_a_challenge_is_done(repo_vision, monkeypatch):
    """Star Collector just done: Winning Streak (can't be done) is traded in before the next is started."""
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: [])
    names = ("village_choose", "board_free", "popup_star_collector", "popup_trash", "trash_confirm", "board_busy")
    screens = {n: shot(n) for n in names}
    state = {"now": "board_free"}
    trashed, started = [], []

    def hit(name, x, y):
        m = repo_vision.find(screens[state["now"]], name)
        return m is not None and abs(m.x - x) <= m.w // 2 + 4 and abs(m.y - y) <= m.h // 2 + 4

    def on_tap(x, y):
        now = state["now"]
        if now in ("board_free", "board_busy"):
            if hit(T.CG_CLOSE, x, y):
                state["now"] = "village_choose"
            elif now == "board_free":
                started.append((x, y))
                state["now"] = "popup_star_collector"
        elif now == "village_choose":
            state["now"] = "board_free"
        elif now == "popup_star_collector":
            state["now"] = "popup_trash" if hit(T.CG_START, x, y) else "board_free"
        elif now == "popup_trash":
            state["now"] = "trash_confirm" if hit(T.CG_TRASH, x, y) else "board_free"
        elif now == "trash_confirm" and hit(T.OKAY, x, y):
            trashed.append(1)
            state["now"] = "board_busy"

    def choose(game, tiles, builder, memory, pictures, full=(), per_battle=None, **_):
        for i, t in enumerate(tiles):
            t.name, t.kind = ("Star Collector", "stars") if i == 0 else ("Winning Streak", None)
        tiles[1].points = 800
        return tiles[0]

    monkeypatch.setattr(clan_games, "_choose", choose)
    game, _ = real_game(repo_vision, lambda d: screens[state["now"]], on_tap)
    memory = clan_games.Memory(going=("Star Collector", "stars"), sure=True)  # (going at the last look: done now)
    tiles = clan_games.read_tiles(real_game(repo_vision, lambda d: screens["board_free"])[0])
    visit = clan_games.play(game, SimpleNamespace(trade_in=True, clear_out=True), builder=False, memory=memory)
    assert visit.traded and trashed == [1] and visit.wait == clan_games.TRASH_WAIT
    assert abs(started[-1][0] - tiles[1].point[0]) < 10 and abs(started[-1][1] - tiles[1].point[1]) < 10

    state["now"], trashed[:] = "board_free", []
    memory = clan_games.Memory(going=("Star Collector", "stars"), sure=True)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True, clear_out=False), builder=False, memory=memory)
    assert visit.started == "Star Collector" and not trashed  # clearing out is off: the next one starts

    def plenty(game, tiles, builder, memory, pictures, full=(), per_battle=None, **_):
        for i, t in enumerate(tiles):
            t.name, t.kind = ("Star Collector", "stars") if i < 4 else ("Winning Streak", None)
        return tiles[0]

    monkeypatch.setattr(clan_games, "_choose", plenty)
    state["now"], trashed[:] = "board_free", []
    memory = clan_games.Memory(going=("Star Collector", "stars"), sure=True)
    visit = clan_games.play(game, SimpleNamespace(trade_in=True, clear_out=True), builder=False, memory=memory)
    assert visit.started and not trashed  # three others it can do: no 10 minutes lost to a clear-out


def test_a_remembered_challenge_is_told_by_the_rules_as_they_are():
    """Kept as "stars" by an older bot: Reigning Champion is one using the Royal Champion now."""
    art = (np.arange(144 * 144 * 3) % 251).astype(np.uint8).reshape(144, 144, 3)
    memory = clan_games.Memory(known=[(clan_games._signature(art), 500, "ReigNiNg CHaMPi0N",
                                       "Earn a star in 3x rndtVlayor using Ch�npion.", "stars")])
    tile = clan_games.Tile((0, 0), 500, art.copy())
    assert memory.recall(tile) and tile.kind == "unit"


# -- Builder Base challenges ---------------------------------------------------
@pytest.mark.parametrize("board, cards", [("board_free", "BhhhhhhB"), ("board_after_done", "BhhhhBBB"),
                                          ("board_done", "BhhhhBB")])
def test_builder_base_cards_are_told_by_their_dark_frame(repo_vision, board, cards):
    """A Builder Base challenge's card is dark teal (with stars), a home one's light blue."""
    tiles = clan_games.read_tiles(showing(repo_vision, board))
    assert "".join("B" if t.builder else "h" for t in tiles) == cards


def test_a_builder_base_card_is_a_builder_challenge_whatever_it_says():
    assert clan_games.classify("Building Boom Boom", "Destroy 5 buildings", builder_card=True) == "builder"
    assert clan_games.classify("Star Collector", "Earn 10 stars in battles", builder_card=True) == "builder"
    assert clan_games.classify("Gem Gobbler", "Spend gems", builder_card=True) is None  # (never)
    assert clan_games.classify("Star Collector", "Earn 10 stars in battles") == "stars"


def test_a_builder_challenge_going_sends_the_bot_to_builder_battles(make_game, monkeypatch):
    """Mode "home" too: its battles are Builder Base ones, until the note says it's done."""
    seen, notes = [], []
    monkeypatch.setattr(clan_games, "play", lambda game, cfg, builder, memory, full=(), per_battle=None, **_: seen.append(builder) or
                        clan_games.Visit(started="Builder Hall Blow Up", kind="builder", name="Builder Hall Blow Up",
                                         wait=clan_games.LOOK_EVERY))
    monkeypatch.setattr(clan_games, "note_says", lambda part, vision=None: notes.pop(0))
    bot, _, clock = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    bot.config.bot.mode = "home"
    assert bot.playing() == "home"
    bot._clan_games()
    assert seen == [True] and bot.playing() == "builder"
    notes[:] = [(1, 3)]
    bot.game.games_note = np.zeros((4, 4, 3), np.uint8)
    bot._games_note()
    assert bot.playing() == "builder"
    notes[:] = ["done"]
    bot.game.games_note = np.zeros((4, 4, 3), np.uint8)
    bot._games_note()
    assert bot.playing() == "home"  # home for the board's look (its points)
    bot._games_after = datetime(2026, 11, 23, 13, 0)
    bot._no_boat = True
    assert bot.playing() == "home"  # no boat: it can't be played


# -- a stuck challenge -----------------------------------------------------------
def test_a_challenge_stuck_for_a_few_battles_is_traded_in(repo_vision, monkeypatch):
    """No progress in 3 of its battles: trashed for a new one (unless it went on, its note missed)."""
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["Star Collector", "Earn 10 stars"])
    monkeypatch.setattr(clan_games, "read_progress", lambda game: progress[0])
    progress = [(4, 10)]
    screens = {n: shot(n) for n in ("board_active", "popup_trash", "trash_confirm", "board_busy", "village_active")}
    state = {"now": "board_active"}
    trashed = []

    def hit(name, x, y):
        m = repo_vision.find(screens[state["now"]], name)
        return m is not None and abs(m.x - x) <= m.w // 2 + 4 and abs(m.y - y) <= m.h // 2 + 4

    def on_tap(x, y):
        now = state["now"]
        if hit(T.CG_CLOSE, x, y):
            state["now"] = "village_active"
        elif now == "board_active":
            state["now"] = "popup_trash"
        elif now == "popup_trash":
            state["now"] = "trash_confirm" if hit(T.CG_TRASH, x, y) else "board_active"
        elif now == "trash_confirm" and hit(T.OKAY, x, y):
            trashed.append(1)
            state["now"] = "board_busy"

    game, _ = real_game(repo_vision, lambda d: screens[state["now"]], on_tap)
    cfg = SimpleNamespace(trade_in=True, stuck_after="3")
    memory = clan_games.Memory(going=("Star Collector", "stars"), sure=True, progress=3, idle=3)
    visit = clan_games.play(game, cfg, builder=False, memory=memory)
    assert visit.going and not trashed and memory.idle == 0 and memory.progress == 4  # it went on after all
    memory.idle = 2
    state["now"] = "board_active"
    assert clan_games.play(game, cfg, builder=False, memory=memory).going and not trashed  # not yet
    memory.idle = 3
    state["now"] = "board_active"
    assert clan_games.play(game, SimpleNamespace(trade_in=True, stuck_after="0"), builder=False,
                           memory=memory).going and not trashed  # "Never"
    state["now"] = "board_active"
    visit = clan_games.play(game, cfg, builder=False, memory=memory)
    assert visit.traded and trashed == [1] and memory.going is None and memory.idle == 0


def test_a_challenge_whose_progress_is_new_or_unread_isnt_trashed(monkeypatch):
    """Notes missed: the first count read says it went on; one that doesn't read is kept twice as long."""
    trashed = []
    monkeypatch.setattr(clan_games, "trash_going", lambda game: trashed.append(1) or True)
    monkeypatch.setattr(clan_games, "read_going", lambda game: ("Lord of Destruction", "destroy"))
    cfg = SimpleNamespace(trade_in=True, stuck_after="5")

    def look(idle, done):
        memory = clan_games.Memory(going=("Lord of Destruction", "destroy"), sure=True, progress=None, idle=idle)
        return clan_games._while_going(None, cfg, memory, done, None, ()), memory

    visit, memory = look(5, (240, 300))
    assert visit.going and not trashed and memory.idle == 0 and memory.progress == 240
    assert look(5, None)[0].going and look(9, None)[0].going and not trashed
    assert look(10, None)[0].traded and trashed == [1]
    assert look(5, (0, 300))[0].traded  # read, and nothing done


def test_a_builder_challenge_that_doesnt_read_is_fought_for_until_its_traded(make_game, monkeypatch):
    """Else its battles stop at half the count that trades it in, and it stays for good."""
    monkeypatch.setattr(clan_games, "read_going", lambda game: ("Boom", "builder"))
    bot, _, clock = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    bot.config.clan_games.stuck_after = "3"
    memory = bot._games_memory
    memory.going, memory.sure, memory.idle = ("Boom", "builder"), True, 3
    assert clan_games._while_going(None, bot.config.clan_games, memory, None, None, ()).going
    bot._games_going, bot._games_after = memory.going, clock["now"] + timedelta(hours=1)
    assert bot._games_building() and not bot._games_stuck()
    memory.idle = 6
    assert bot._games_stuck()


def test_its_battles_with_no_progress_are_counted(make_game, monkeypatch):
    """No note, or one no further: counted (its own village's battles only); then the board is looked at."""
    notes, calls = [], []
    monkeypatch.setattr(clan_games, "note_says", lambda part, vision=None: notes.pop(0))
    monkeypatch.setattr(clan_games, "play", lambda *args, **kwargs: calls.append(1) or
                        clan_games.Visit(going=True, kind="destroy", name="Destroy X-Bows", wait=clan_games.LOOK_EVERY))
    bot, _, clock = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    bot._clan_games()
    memory = bot._games_memory

    def battle(note, village="home"):
        bot.game.games_note = None if note is None else np.zeros((4, 4, 3), np.uint8)
        if note is not None:
            notes.append(note)
        bot._games_note(village)

    battle((2, 12))
    assert memory.idle == 0 and memory.progress == 2
    battle(None)
    battle((2, 12))  # (a note, no further)
    battle(None, "builder")  # (not its battle)
    assert memory.idle == 2 and not bot._games_stuck()
    battle((3, 12))
    assert memory.idle == 0
    for _ in range(3):
        battle(None)
    assert bot._games_stuck()
    clock["now"] = datetime(2026, 11, 23, 12, 5)
    bot._clan_games()
    assert calls == [1, 1]  # looked at now, not in an hour
    bot.config.clan_games.stuck_after = "0"
    assert not bot._games_stuck()


def test_a_note_reads_without_the_edge_of_its_title(repo_vision, monkeypatch):
    """Seen live: the title's lower edge at the top of the cut kept "Completed!" from being read."""
    bar = np.zeros((36, 242, 3), np.uint8)
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["Completed!"] if len(image) <= 30 else [])
    monkeypatch.setattr(clan_games, "_read_fraction", lambda image, vision=None: None)
    assert clan_games.note_says(bar, repo_vision) == "done"
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: [])
    assert clan_games.note_says(bar, repo_vision) == ""


@pytest.mark.parametrize("text, says", [("1/2", (1, 2)), ("72/300", (72, 300)), ("9/2", ""), ("12", ""),
                                        ("5 3/9", "")])  # (a digit that didn't show)
def test_a_count_the_text_reader_sees_nothing_in_is_read_by_its_digits(repo_vision, monkeypatch, text, says):
    """A phone's text reader reads nothing in a note's "1/2"."""
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: [])
    fonts = Path(__file__).resolve().parents[1] / "templates" / "fonts"
    bar, x = np.full((36, 242, 3), (150, 70, 40), np.uint8), 100
    for char in text:
        if char == " ":
            x += 13
            continue
        picture = fonts / ("request/slash_1.png" if char == "/" else f"capital_count/{char}_1.png")
        glyph = cv2.imread(str(picture), cv2.IMREAD_GRAYSCALE)
        glyph = cv2.resize(glyph, (round(glyph.shape[1] * 13 / glyph.shape[0]), 13), interpolation=cv2.INTER_NEAREST)
        bar[12:25, x:x + glyph.shape[1]][glyph > 0] = 255
        x += glyph.shape[1] + 2
    assert clan_games.note_says(bar, repo_vision) == says


def test_a_note_that_doesnt_read_has_the_board_looked_at(make_game, monkeypatch, tmp_path):
    """It may have said "Completed!" (seen live: two battles more for a challenge that was done)."""
    calls = []
    monkeypatch.setattr("farmbot.botparts.clan_games.NOTE_SCREENS", tmp_path / "notes")
    monkeypatch.setattr(clan_games, "note_says", lambda game, part: "")
    monkeypatch.setattr(clan_games, "play", lambda game, cfg, builder, memory, full=(), per_battle=None, **_: calls.append(1) or
                        clan_games.Visit(going=True, kind="destroy", name="Destroy X-Bows", wait=clan_games.LOOK_EVERY))
    bot, _, _ = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    bot._clan_games()
    bot.game.games_note = np.zeros((4, 4, 3), np.uint8)
    bot._games_note("home")
    bot._clan_games()
    assert calls == [1, 1]
    assert len(list((tmp_path / "notes").iterdir())) == 1  # kept, to see why it didn't read


# -- picking the quickest points ---------------------------------------------------
def test_the_points_for_the_battles_a_challenge_takes_pick_it():
    art = np.zeros((4, 4, 3), np.uint8)
    tile = lambda points, kind, name, text: clan_games.Tile((0, 0), points, art, name=name, text=text, kind=kind)  # noqa: E731
    assert clan_games.need_of("Loot 500,000 Gold from multiplayer battles") == 500000
    assert clan_games.need_of("Earn a star") is None
    grab = tile(150, "loot", "Gold Grab", "Loot 500,000 Gold")
    stars = tile(200, "stars", "Star Collector", "Earn 10 stars")
    assert clan_games.battles_for(grab) == 1.0 and clan_games.battles_for(stars) == pytest.approx(10 / 1.5)
    assert clan_games.battles_for(grab, {"gold": 100_000}) == 5.0  # (as this session's battles brought)
    assert clan_games.battles_for(tile(100, "stars", "?", "")) == clan_games.GUESS_BATTLES


def test_loot_per_battle_comes_from_this_sessions_home_battles(make_game):
    from farmbot.tasks.search import Loot

    bot, _, _ = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    bot.attacks, bot._builder_attacks, bot.gained = 4, 2, Loot(1_000_000, 0, 6_000)
    assert bot._loot_per_battle() == {}  # (too few home battles yet)
    bot.attacks = 6
    assert bot._loot_per_battle() == {"gold": 250_000, "dark": 1_500}


def test_a_count_misread_before_its_x_still_reads():
    assert clan_games.need_of("Cdlecb a tobd IOX Sbars From Wlbiplayor") == 10  # read live
    assert clan_games.need_of("thstroy GOX B\ufffdldtngs in mailder Battles.") == 60
    assert clan_games.need_of("Destroy lx Buil&'t\ufffd Hatl in Babbles.") == 1
    assert clan_games.need_of("Destroy X\ufffdBow in Mdbiplayer\ufffd") is None


# -- walls, a Builder Base troop, buildings that hold loot, a board that moves (26 December) ----
@pytest.mark.parametrize("name, text, unit, builder, kind", [
    ("Gold MiNe MaYHeM", "mstroy sx Wine in Mdbiplaycr• Babbles.", None, False, "destroy"),  # read live: taken for loot
    ("DaRk ElixiR PluMbeRs", "thstroy Gx Dar•k Elixir Oril in MdbVlayer•", None, False, "destroy"),
    ("Something New", "mstroy 5x Gold Mine in Mdtiplayer", None, False, "destroy"),  # (a name it doesn't know)
    ("Gold Grab", "Loot 800000 Gold from Multiplayer Battles", None, False, "loot"),
    ("Something New", "Destroy 100x Walls in Multiplayer Battles.", None, False, "walls"),
    ("Something New", "mstroy 100x Wall in Mdtiplayer", None, False, "walls"),
    ("Something New", "Destroy 60x Walls in Builder Battles.", None, True, None),
    ("Something New", "Earn a Star in a Multiplayer Battle using a Wall Wrecker.", None, False, "unit"),
    ("Something New", "Destroy 3x Town Hall in Multiplayer Battles.", None, False, "destroy"),
    ("Something New", "Win a Builder Battle using at least one Boxer Giant.", None, True, None),
    ("Something New", "Earn a Sbar in a Buildor Battle usirv at hast me Bomber.", None, True, None),
    ("Double CaNNON Tnouble", "00Gbroy Ax Doublc Cannon in Builder Babbles.", None, True, "builder"),  # read live
    ("BuildeR Battle DestRuct0R", "Gather 400% destructim From Buildor", None, True, "builder"),
])
def test_what_a_challenge_needs_is_told(name, text, unit, builder, kind):
    assert clan_games.classify(name, text, unit, builder) == kind


def test_walls_are_taken_only_with_something_that_breaks_them():
    art = np.zeros((4, 4, 3), np.uint8)
    walls = clan_games.Tile((0, 0), 100, art, name="x", kind="walls")
    cant = lambda **army: clan_games.cant_do(walls, True, clan_games.Memory(army=army))  # noqa: E731
    assert clan_games.cant_do(walls, True, None) and cant() and cant(golem=True, wall_breaker=False)
    assert not cant(wall_breaker=True) and not cant(super_wall_breaker=True) and not cant(earthquake_spell=True)


@pytest.mark.parametrize("breaker, chosen", [("earthquake_spell", "walls"), (None, "stars")])
def test_the_army_is_looked_at_before_walls_are_chosen(repo_vision, monkeypatch, breaker, chosen):
    art = np.zeros((4, 4, 3), np.uint8)
    tiles = [clan_games.Tile((0, 0), 900, art, name="Something New", text="Destroy 40x Walls", kind="walls"),
             clan_games.Tile((9, 0), 100, art, name="Star Collector", text="Earn 9 stars", kind="stars")]
    monkeypatch.setattr(clan_games, "tell", lambda *a: None)
    monkeypatch.setattr(clan_games, "army_units", lambda game, wanted, pictures: {u: u == breaker for u in wanted})
    game = showing(repo_vision, "board_free")
    assert clan_games._choose(game, tiles, False, clan_games.Memory(), {}).kind == chosen


def _moving_board(vision, monkeypatch):
    """A board read while a challenge that's over still held its first place: every one
    is a place further on by the time it's opened. Each opens under its own name."""
    screen = shot("board_free")
    there = clan_games.read_tiles(real_game(vision, lambda d: screen)[0])
    game, device = real_game(vision, lambda d: screen)
    names = {t.point: f"Challenge {chr(65 + i) * 5}" for i, t in enumerate(there)}

    def opened(game, tile):
        device.taps.append(tile.point)
        return SimpleNamespace(point=tile.point, name=T.CG_START)

    monkeypatch.setattr(clan_games, "_open_tile", opened)
    monkeypatch.setattr(clan_games, "read_popup", lambda screen, button, trash=False: (names[button], "Earn 5x Stars"))
    clan_games._scroll.update(page=0, swipe=None)
    stale = [clan_games.replace(t, point=there[i + 1].point) for i, t in enumerate(there[:-1])]
    return game, there, stale, names


def test_a_board_that_moved_gives_no_challenge_its_neighbours_name(repo_vision, monkeypatch):
    game, there, stale, names = _moving_board(repo_vision, monkeypatch)
    memory = clan_games.Memory()
    for tile, now in zip(stale, there):
        clan_games.tell(game, tile, memory)
        assert tile.name == names[now.point] and tile.point == now.point


def test_a_wrong_name_kept_for_a_challenge_is_forgotten(repo_vision, monkeypatch):
    """Kept by an older version: its window says another name, so it's asked again at the next look."""
    game, there, _, names = _moving_board(repo_vision, monkeypatch)
    memory, tile = clan_games.Memory(), clan_games.replace(there[0], name="Star Collector", text="", kind="stars")
    memory.keep(tile)
    assert not clan_games.start(game, tile, memory)
    fresh = clan_games.replace(there[0])
    assert not memory.recall(fresh)


def test_a_phones_board_is_told_like_the_pcs():
    """Challenges as read on a phone's board on 2026-12-22."""
    lord = "Gather a total of 300% destruction From Multiplayer Battles."
    assert clan_games.classify("LoRdof Destruction", lord) == "destroy"
    art = np.zeros((4, 4, 3), np.uint8)
    battles = lambda kind, text: clan_games.battles_for(clan_games.Tile((0, 0), 600, art, text=text, kind=kind))  # noqa: E731
    assert battles("destroy", lord) == 4.0  # percent, not buildings
    assert battles("destroy", "Destroy 300x Buildings in Multiplayer Battles.") == 5.0
    assert battles("destroy", "Destroy 2x Spell Factory in Multiplayer Battles.") == 2.5  # one on each base


def test_the_sentence_names_the_unit():
    text = "Earn a Star in 5x Multiplayer Battles using at least one Super Yeti."
    assert clan_games.unit_named(text, ["yeti", "super_yeti", "golem"]) == "super_yeti"
    assert clan_games.unit_named("Win 3 stars", ["yeti"]) is None


def test_a_heros_challenge_is_not_taken_for_a_troops():
    """Seen live: "using Barbarian King" was skipped, the army having no Barbarian."""
    tile = clan_games.Tile((0, 0), 500, np.zeros((144, 144, 3), np.uint8), kind="unit",
                           text="Earn a star in 3x multiplayer battles using Barbarian King.")
    clan_games._name_unit(tile, {"barbarian": None, "minion": None})
    assert tile.unit == "barbarian_king"


def test_heroes_in_the_army_are_told_by_their_level():
    levels = {"barbarian_king": 74, "archer_queen": 69, "grand_warden": 50, "royal_champion": 29, "minion_prince": 29}
    shown = ["MY ArmY", "4/4", "29", "69", "74", "53"]
    assert clan_games.heroes_shown(shown, levels) == {"barbarian_king", "archer_queen"}  # (one 29 of two: whose?)
    assert "minion_prince" in clan_games.heroes_shown(shown + ["29"], levels)


def _drawn_board(size: float = 1.0) -> np.ndarray:
    """Two tiles drawn at ``size``: a home one, then a Builder Base one."""
    import cv2

    from farmbot.vision import TemplateLibrary

    _, medal = TemplateLibrary(REPO_TEMPLATES).get("clan_games/medal")[0]
    screen = np.full((700, 1177, 3), 225, np.uint8)
    noise = np.random.default_rng(1)
    for x, frame in ((400, (235, 190, 150)), (700, (105, 75, 5))):
        cv2.rectangle(screen, (x - 74, 226), (x + 74, 374), frame, -1)
        blobs = noise.integers(0, 255, (9, 9, 3), np.uint8)
        screen[234:366, x - 66:x + 66] = cv2.resize(blobs, (132, 132), interpolation=cv2.INTER_CUBIC)
        h, w = medal.shape[:2]
        mx, my = x + 55, 300 + 97
        screen[my - h // 2:my - h // 2 + h, mx - w // 2:mx - w // 2 + w] = medal[..., :3]
    return cv2.resize(screen, None, fx=size, fy=size, interpolation=cv2.INTER_AREA) if size != 1.0 else screen


@pytest.mark.parametrize("size", [1.0, 0.92])
def test_tiles_are_read_in_their_place_at_the_size_theyre_drawn(repo_vision, size):
    """A phone draws the board's tiles at 0.92 of the pictures' size."""
    screen = _drawn_board(size)
    game = real_game(repo_vision, lambda d: screen)[0]
    game.screen = screen
    from farmbot.vision import Match

    medals = [Match("clan_games/medal", round((x + 55) * size), round(397 * size), 1.0, round(22 * size),
                    round(28 * size)) for x in (400, 700)]
    game.find_all = lambda name, **_: medals
    tiles = clan_games.read_tiles(game)
    assert [t.builder for t in tiles] == [False, True]
    for tile, x in zip(tiles, (400, 700)):
        assert abs(tile.point[0] - x * size) <= 2 and abs(tile.point[1] - 300 * size) <= 2
        assert abs(tile.art.shape[0] - 144) <= 3  # its picture is kept at the pictures' size


def test_a_covered_tile_is_never_tapped(repo_vision, monkeypatch):
    """Another challenge's window lay over the tile, its Start where the tap
    went: it started the wrong challenge (seen live)."""
    board = _drawn_board()
    game = real_game(repo_vision, lambda d: board)[0]
    art = clan_games._picture(board, (400, 300), 1.0)
    tile = clan_games.Tile((400, 300), 600, art)
    covered = board.copy()
    covered[150:420, 250:480] = (40, 200, 60)
    monkeypatch.setattr(clan_games, "_popup_button", lambda game: None)  # (the window wasn't seen)
    taps, showing_now = [], {"screen": covered}
    monkeypatch.setattr(game, "refresh", lambda: setattr(game, "screen", showing_now["screen"]))
    monkeypatch.setattr(game, "tap", lambda *at: taps.append(at))
    assert clan_games._open_tile(game, tile) is None and not taps
    showing_now["screen"] = board
    clan_games._open_tile(game, tile)
    assert taps[0] == (400, 300)


def test_start_isnt_pressed_in_another_challenges_window(repo_vision, monkeypatch):
    game = real_game(repo_vision, lambda d: _drawn_board())[0]
    game.screen = _drawn_board()
    text = "Destroy 300x Buildings in Multiplayer Battles."
    tile = clan_games.Tile((400, 300), 600, np.zeros((1, 1, 3), np.uint8), name="Building Breakdown", text=text)
    button = SimpleNamespace(name="clan_games/start", point=(500, 400), x=500, y=400, w=80, h=36)
    window = {"says": ("Fire All Barrels!", "Destroy 4x Multi Mortar in Builder Battles.")}
    monkeypatch.setattr(clan_games, "_where_now", lambda game, tile: tile)
    monkeypatch.setattr(clan_games, "_open_tile", lambda game, tile: button)
    monkeypatch.setattr(clan_games, "_close_popup", lambda game: None)
    monkeypatch.setattr(clan_games, "_green", lambda screen, match: True)
    monkeypatch.setattr(clan_games, "read_popup", lambda *_: window["says"])
    monkeypatch.setattr(game, "wait_for", lambda *_, **__: object())
    pressed = []
    monkeypatch.setattr(game, "tap_match", pressed.append)
    assert clan_games.start(game, tile) is False and not pressed
    window["says"] = ("Building BreakdowN", text)
    assert clan_games.start(game, tile) is True and pressed == [button]


# -- challenges that ride along with the farming (extra_battles off) -------------
def _riding_bot(make_game, monkeypatch, loot, stars=0):
    from farmbot import starbonus
    from farmbot.tasks.search import Loot

    bot, _, clock = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    cfg = bot.config
    cfg.bot.mode, cfg.bot.stop_when_any, cfg.bot.full_share, cfg.bot.finish_star_bonus = "auto", True, 0.9, True
    cfg.clan_games.extra_battles = False
    cfg.storage.gold = cfg.storage.elixir = cfg.storage.builder_gold = cfg.storage.builder_elixir = 1000
    left = {"home": stars, "builder": stars}
    monkeypatch.setattr(starbonus, "left", lambda game, where: left[where])
    return bot, Loot(*loot, 0), left, clock


def test_a_village_is_done_with_one_storage_nearly_full_and_its_star_bonus_earned(make_game, monkeypatch):
    bot, loot, left, _ = _riding_bot(make_game, monkeypatch, (910, 100), stars=2)
    both = ["gold", "elixir"]
    assert not bot._farmed("home", both, loot)  # two stars to earn
    left["home"] = None
    assert not bot._farmed("home", both, loot)  # couldn't be read: not taken as earned
    left["home"] = 0
    assert bot._farmed("home", both, loot)
    bot.config.bot.stop_when_any = False
    assert not bot._farmed("home", both, loot)


def test_a_full_storage_ends_it_whatever_challenge_is_going(make_game, monkeypatch):
    bot, loot, _, _ = _riding_bot(make_game, monkeypatch, (910, 100))
    bot._games_going = ("Star Collector", "stars")
    assert bot._farmed("home", ["gold", "elixir"], loot)


def test_told_to_continue_full_storages_dont_stop_it(make_game, monkeypatch):
    """Each village's Star Bonus is earned, then it stays in the second one."""
    bot, loot, left, clock = _riding_bot(make_game, monkeypatch, (1000, 1000), stars=2)
    both, bot.past_full = ["gold", "elixir"], True
    assert not bot._farmed("home", both, loot)
    left["home"] = 0
    assert bot._farmed("home", both, loot)
    bot._no_boat = True
    assert not bot._farmed("home", both, loot)  # nowhere else to go
    bot._no_boat = False
    bot._extra_paused["builder"] = clock["now"] + timedelta(hours=1)
    assert not bot._farmed("home", both, loot)  # not played for a while, after failing
    bot._extra_paused.clear()
    assert bot._room(loot, both) is None  # its battles don't end on them either
    bot.past_full = False
    assert bot._room(loot, both) == {"gold": 0, "elixir": 0}
    bot.past_full = True
    bot.full_villages.add("home")
    left["builder"] = 0
    assert not bot._farmed("builder", both, loot)


def test_extra_battles_for_the_games_are_fought_with_full_storages(make_game, monkeypatch):
    """26 Dec: a run stopped for full storages with a challenge at 4 of 5."""
    bot, loot, _, _ = _riding_bot(make_game, monkeypatch, (1000, 1000))
    both, cfg = ["gold", "elixir"], bot.config
    cfg.clan_games.extra_battles, cfg.device.mode = True, "phone"
    bot._games_going, bot.auto_village = ("Elixir Pump Elimination", "destroy"), "builder"

    def fought_for():
        assert (bot.playing() == "home") == (not bot._farmed("home", both, loot)) == (bot._room(loot, both) is None)
        return bot.playing() == "home"

    assert fought_for() and bot._farmed("builder", both, loot) and bot._farmed("home", both, loot, games=False)
    cfg.device.mode = "bluestacks"  # (no switch for it there)
    assert not fought_for()
    cfg.device.mode, bot._games_memory.idle = "phone", 12  # it gets nowhere, and couldn't be traded in
    assert not fought_for()
    bot._games_memory.idle, cfg.search.maintain_only = 0, True  # no battles in the home village
    assert not fought_for()
    cfg.search.maintain_only, bot._games_going = False, None  # its goal reached, or none it can do
    assert not fought_for()
    bot._games_going, bot._games_quiet = ("Gem Heist", "builder"), 5  # the look at the board falls due meanwhile
    assert not bot._farmed("builder", both, loot)


@pytest.mark.parametrize("mode", ["auto", "home"])
def test_full_storages_dont_end_the_run_before_the_next_challenge_can_start(make_game, monkeypatch, mode):
    bot, _, _, clock = _riding_bot(make_game, monkeypatch, (1000, 1000))
    bot.config.device.mode, bot.config.bot.mode = "phone", mode
    bot.full_villages, bot.auto_village, bot._games_kept = {"builder"}, "home", True
    visits = [clan_games.Visit(traded=True, wait=clan_games.TRASH_WAIT), clan_games.Visit()]

    def play(*a, **_):
        clock["now"] += timedelta(seconds=75)  # (the board is read before the trade-in)
        return visits.pop(0)

    monkeypatch.setattr(clan_games, "play", play)
    bot._clan_games()
    bot.config.clan_games.extra_battles = True
    clock["now"] += timedelta(minutes=10)
    bot._clan_games()
    assert len(visits) == 1  # the next can't start yet
    clock["now"] += timedelta(seconds=40)  # it can by now, but the look comes next round
    bot._stop_storage_full(["gold"])
    assert bot.resting_full and not bot.storage_full
    bot._clan_games()  # it starts none
    bot._stop_storage_full(["gold"])
    assert bot.storage_full


def test_a_home_challenge_started_from_the_builder_base_is_fought_for_at_home(make_game, monkeypatch):
    """Sailing back to a full Builder Base first would end the run, the home village being full too."""
    bot, _, _, _ = _riding_bot(make_game, monkeypatch, (1000, 1000))
    bot.config.clan_games.extra_battles, bot.auto_village = True, "builder"
    bot.config.device.mode = "phone"
    bot.full_villages.add("home")
    looks = []

    def look():
        looks.append(1)
        bot._games_going, bot._games_after = ("Star Collector", "stars"), datetime(2026, 11, 24)

    def settle(game):
        raise LookupError("a round in the home village")

    monkeypatch.setattr(bot, "_games_look", look)
    monkeypatch.setattr(bot, "ensure_game_running", lambda: None)
    monkeypatch.setattr(bot, "builder_cycle", lambda: "builder")
    monkeypatch.setattr("farmbot.bot.screens.settle", settle)
    with pytest.raises(LookupError):
        bot.cycle()
    assert looks == [1]
    bot._games_going = ("Gem Heist", "builder")
    assert bot.cycle() == "builder" and looks == [1]


def test_told_to_continue_a_village_isnt_left_before_its_challenge_is_done(make_game, monkeypatch):
    """24 Dec: a Builder Base challenge was started, sailed over for, and left at once, its Star Bonus earned."""
    bot, loot, _, _ = _riding_bot(make_game, monkeypatch, (1000, 1000))
    both, bot.past_full = ["gold", "elixir"], True
    bot._games_going = ("Clock Towers", "builder")
    assert not bot._farmed("builder", both, loot) and bot._farmed("home", both, loot)
    bot._games_going = ("Star Collector", "stars")
    assert not bot._farmed("home", both, loot) and bot._farmed("builder", both, loot)
    bot._games_going = None
    assert bot._farmed("home", both, loot)


def test_a_done_challenge_doesnt_get_a_done_village_another_one(make_game, monkeypatch):
    offered = []
    monkeypatch.setattr(clan_games, "play", lambda *a, home, **_: offered.append(home) or clan_games.Visit())
    bot, _, left, _ = _riding_bot(make_game, monkeypatch, (0, 0), stars=2)
    bot.past_full = True
    for stars in (2, 0):
        left["home"] = stars
        bot._games_going, bot._games_after = ("Star Collector", "stars"), None  # (done by now)
        bot._clan_games()
    assert offered == [True, False]


def test_the_last_look_at_the_games_doesnt_hide_why_it_stopped(make_game, monkeypatch):
    bot, _, _ = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    said, bot._on_status = [], lambda text: said.append(text)
    bot.config.clan_games.swap_at_end = True

    def cycle():
        bot.storage_full = True
        bot.status("Stopped: storage full (gold)")

    monkeypatch.setattr(bot, "cycle", cycle)
    monkeypatch.setattr(bot, "_games_at_end", lambda: bot.status("Clan Games"))
    bot.run()
    assert said[-3:] == ["Stopped: storage full (gold)", "Clan Games", "Stopped: storage full (gold)"]


def test_no_builder_battles_for_a_challenge_once_that_village_is_done(make_game, monkeypatch):
    bot, _, _, _ = _riding_bot(make_game, monkeypatch, (0, 0))
    bot._games_going, bot._games_after = ("Builder Hall Blow Up", "builder"), datetime(2026, 11, 23, 13, 0)
    assert bot._games_building()
    bot.full_villages.add("builder")
    assert not bot._games_building()
    bot.config.clan_games.extra_battles = True
    assert bot._games_building()


def test_a_challenge_for_a_village_thats_done_is_traded_in_after_a_few_battles_in_the_other(make_game, monkeypatch):
    """26 Dec: one started for a Builder Base that turned out full stayed on, with only home battles after it."""
    trashed = []
    monkeypatch.setattr(clan_games, "ready", lambda game: True)
    monkeypatch.setattr(clan_games, "open_board", lambda game: True)
    monkeypatch.setattr(clan_games, "close_board", lambda game: None)
    monkeypatch.setattr(clan_games, "read_score", lambda game: (7800, 10000))
    monkeypatch.setattr(clan_games, "read_progress", lambda game: (1, 4))
    monkeypatch.setattr(clan_games, "going", lambda game: True)
    monkeypatch.setattr(clan_games, "trash_going", lambda game: trashed.append(1) or True)
    bot, _, _, _ = _riding_bot(make_game, monkeypatch, (0, 0))
    monkeypatch.setattr(bot.game, "find_all", lambda *a, **_: [])
    memory = bot._games_memory
    bot._games_kept = True

    def look(done, extra=False, quiet=5):
        memory.going = bot._games_going = ("Gem Heist", "builder")
        memory.sure, bot._games_after = True, datetime(2026, 11, 23, 13, 0)
        bot.full_villages, bot._games_quiet = set(done), quiet
        bot.config.clan_games.extra_battles = extra
        bot._clan_games()
        return len(trashed)

    assert look([]) == look(["home"]) == look(["builder"], extra=True) == look(["builder"], quiet=4) == 0
    assert look(["home", "builder"]) == 0  # the run ends: the next one may go on with it
    assert look(["builder"]) == 1 and bot._games_going is None


def _told_board(monkeypatch, *told):
    """A board whose challenges are told already: (name, kind, points, text)."""
    tiles = [clan_games.Tile((0, 0), points, np.zeros((2, 2, 3), np.uint8), name=name, text=text, kind=kind)
             for name, kind, points, text in told]
    done = []
    monkeypatch.setattr(clan_games, "tell", lambda *a: None)
    monkeypatch.setattr(clan_games, "_close_popup", lambda game: None)
    monkeypatch.setattr(clan_games, "read_board", lambda game: tiles)
    monkeypatch.setattr(clan_games, "_unit_pictures", lambda game: {})
    monkeypatch.setattr(clan_games, "ready", lambda game: True)
    monkeypatch.setattr(clan_games, "open_board", lambda game: True)
    monkeypatch.setattr(clan_games, "close_board", lambda game: None)
    monkeypatch.setattr(clan_games, "going", lambda game: False)
    monkeypatch.setattr(clan_games, "start", lambda game, tile, memory=None: done.append(("start", tile.name)) or True)
    monkeypatch.setattr(clan_games, "trash", lambda game: done.append(("trash",)) or True)
    return tiles, done


STARS = ("Star Collector", "stars", 400, "Win 6 stars in Multiplayer Battles.")
BUILDER = ("Builder Hall Blow Up", "builder", 600, "Destroy 3 Builder Halls in Builder Battles.")
DONATE = ("Helping Hand", None, 300, "Donate 40 housing space")


def test_only_challenges_for_the_villages_still_farmed_are_started(monkeypatch):
    tiles, _ = _told_board(monkeypatch, STARS, BUILDER, DONATE)

    def chosen(**villages):
        tile = clan_games._choose(None, tiles, villages["builder"], None, {}, home=villages["home"])
        return tile and tile.name

    assert chosen(builder=False, home=True) == "Star Collector"
    assert chosen(builder=True, home=False) == "Builder Hall Blow Up"
    assert chosen(builder=False, home=False) is None


def test_one_for_a_village_thats_done_is_kept_not_traded_in(monkeypatch):
    cfg = SimpleNamespace(trade_in=True, clear_out=False)
    tiles, done = _told_board(monkeypatch, STARS, BUILDER)
    visit = clan_games._from_board(None, cfg, False, clan_games.Memory(), (), None, False, clan_games.Visit(), home=False)
    assert not visit.traded and not visit.started and not done


def test_a_poor_board_is_traded_in_once_then_its_best_is_taken(monkeypatch):
    cfg = SimpleNamespace(trade_in=True, clear_out=False, least_rate=500.0)
    _, done = _told_board(monkeypatch, STARS, DONATE)
    memory = clan_games.Memory()
    visit = clan_games._from_board(None, cfg, False, memory, (), None, False, clan_games.Visit())
    assert visit.traded and done == [("start", "Helping Hand"), ("trash",)]  # (the one it can't do goes)
    done.clear()
    visit = clan_games._from_board(None, cfg, False, memory, (), None, False, clan_games.Visit())
    assert visit.started == "Star Collector" and done == [("start", "Star Collector")] and not memory.poor


def test_one_it_can_never_do_is_swapped_out_as_the_bot_stops(monkeypatch):
    _, done = _told_board(monkeypatch, STARS, BUILDER, DONATE)
    assert clan_games.swap_out(None, None) and done == [("start", "Helping Hand"), ("trash",)]
    done.clear()
    monkeypatch.setattr(clan_games, "going", lambda game: True)
    assert not clan_games.swap_out(None, None) and not done  # one going: its progress is kept
    _, done = _told_board(monkeypatch, STARS, BUILDER)
    assert not clan_games.swap_out(None, None) and not done


OWN = [{"id": 4000059, "count": 10}, {"id": 26000000, "count": 11}]


def _own_army_bot(make_game, monkeypatch, tmp_path, going=None, results=(), when=datetime(2026, 11, 23, 12, 0)):
    """A bot with an army of the player's own set, and what was built. ``going``: the challenge at the start."""
    from farmbot.tasks import army_build

    built, results = [], list(results)

    def build(game, wanted, fit=None, force=False):
        assert force
        built.append(wanted)
        return (results.pop(0) if results else True), None

    monkeypatch.setattr(army_build, "build_army", build)
    bot, _, clock = _games_bot(make_game, when)
    bot.config.attack.army = OWN
    bot._village_path = lambda name: tmp_path / "Ava.village.json"
    bot._games_kept, bot._games_memory.going = True, going
    return bot, built, clock


def _looks(monkeypatch, bot, clock, *steps):
    """A look at the board for each step, an hour or so apart."""
    steps = list(steps)
    monkeypatch.setattr(clan_games, "play", lambda *a, memory=None, ended=None, **k: steps.pop(0)(a[3], ended))
    while steps:
        bot._clan_games()
        clock["now"] += timedelta(minutes=61)


def _start(name, kind):
    def step(memory, ended):
        memory.new_going((name, kind), 100)
        return clan_games.Visit(started=name, kind=kind, name=name, wait=clan_games.LOOK_EVERY)
    return step


def _on(memory, ended):
    return clan_games.Visit(going=True, name=memory.going[0], kind=memory.going[1], wait=clan_games.LOOK_EVERY)


def test_an_army_in_a_computers_settings_is_left_alone(make_game, monkeypatch, tmp_path):
    """The army feature is off there (farmbot/army.py): one set long ago mustn't replace today's."""
    from farmbot import army

    bot, built, _ = _own_army_bot(make_game, monkeypatch, tmp_path)
    monkeypatch.setattr(army, "ENABLED", False)
    bot._own_army()
    assert built == []
    bot.config.device.mode = "phone"
    bot._own_army()
    assert built == [OWN]


def test_the_players_own_army_is_put_back_each_time_a_challenge_ends(make_game, monkeypatch, tmp_path):
    bot, built, clock = _own_army_bot(make_game, monkeypatch, tmp_path)
    seen = []

    def done_then(name, kind):
        def step(memory, ended):
            memory.new_going(None)
            memory.army["super_yeti"] = True
            ended()  # (before the next is chosen: it's judged by the player's own army)
            seen.append((len(built), dict(memory.army)))
            return _start(name, kind)(memory, ended)
        return step

    _looks(monkeypatch, bot, clock, _start("Shock Proof", "unit"), _on, _on)
    assert built == [OWN]  # (when it's first set)
    _looks(monkeypatch, bot, clock, done_then("Star Collector", "stars"), _on)
    assert built == [OWN] * 2 and seen == [(2, {})]
    _looks(monkeypatch, bot, clock, done_then("Rocking Along", "unit"), _on)
    assert built == [OWN] * 3

    def trashed(memory, ended):
        memory.new_going(None)
        return clan_games.Visit(traded=True, wait=clan_games.TRASH_WAIT)

    _looks(monkeypatch, bot, clock, trashed)
    assert built == [OWN] * 4


def test_phone_restore_marker_survives_upgrade_without_replacing_the_players_army(make_game, monkeypatch, tmp_path):
    import json
    from farmbot import armydata

    bot, built, clock = _own_army_bot(make_game, monkeypatch, tmp_path)
    path = tmp_path / "Ava.army.json"
    path.write_text(json.dumps({"own": [[e["id"], e["count"]] for e in OWN]}))
    bot._own_army()
    assert not built
    original = [{"id": 4000008, "count": 5}]
    armydata.about_to_change(path, original, clock["now"].date())
    bot._own_army()
    assert not built
    bot._challenge_over()
    bot._own_army()
    assert built == [OWN]
    assert armydata.own(path) == original


def test_the_own_army_waits_for_a_unit_challenge_and_survives_a_restart(make_game, monkeypatch, tmp_path):
    bot, built, clock = _own_army_bot(make_game, monkeypatch, tmp_path, going=("Shock Proof", "unit"))
    _looks(monkeypatch, bot, clock, _on)
    assert built == []  # (its unit would be taken out)
    _own_army_bot(make_game, monkeypatch, tmp_path)[0]._own_army()
    again, built, clock = _own_army_bot(make_game, monkeypatch, tmp_path)
    _looks(monkeypatch, again, clock, _start("Star Collector", "stars"))
    assert built == []  # (on already, before the restart: an army changed by hand since is left alone)


def test_an_own_army_that_fails_is_tried_a_few_times_after_each_challenge(make_game, monkeypatch, tmp_path):
    from farmbot.botparts.clan_games import OWN_ARMY_TRIES

    bot, built, clock = _own_army_bot(make_game, monkeypatch, tmp_path, results=[None] * OWN_ARMY_TRIES)
    for _ in range(OWN_ARMY_TRIES + 2):
        bot._own_army()
    assert len(built) == OWN_ARMY_TRIES
    bot._games_memory.going = ("Star Collector", "stars")
    bot._games_memory.new_going(None)
    bot._own_army()
    bot._own_army()
    assert len(built) == OWN_ARMY_TRIES + 1


def test_the_own_army_goes_back_when_the_games_end_with_a_challenge_going(make_game, monkeypatch, tmp_path):
    bot, built, _ = _own_army_bot(make_game, monkeypatch, tmp_path)
    bot._own_army()
    kept = clan_games.memory_path(tmp_path / "Ava.village.json")
    memory = clan_games.Memory(going=("Shock Proof", "unit"))
    memory.save(kept, datetime(2026, 11, 28, 9, 0))
    monkeypatch.setattr(clan_games, "collect_rewards", lambda game: [])
    after, built, _ = _own_army_bot(make_game, monkeypatch, tmp_path, when=datetime(2026, 12, 1, 12, 0))
    after._clan_games()
    after._own_army()
    assert built == [OWN]


def test_no_own_army_set_leaves_the_army_alone(make_game, monkeypatch, tmp_path):
    bot, built, clock = _own_army_bot(make_game, monkeypatch, tmp_path, going=("Shock Proof", "unit"))
    bot.config.attack.army = []
    _looks(monkeypatch, bot, clock, lambda memory, ended: memory.new_going(None) or ended() or clan_games.Visit())
    assert built == []


def test_a_done_challenge_puts_the_army_back_before_the_board_is_read_again(repo_vision, monkeypatch):
    """The board is closed for it, then opened again for the next one."""
    order = []
    monkeypatch.setattr(clan_games, "open_board", lambda game: order.append("open") or True)
    monkeypatch.setattr(clan_games, "close_board", lambda game: order.append("close"))
    monkeypatch.setattr(clan_games, "going", lambda game: False)
    monkeypatch.setattr(clan_games, "_from_board", lambda *a, **k: order.append("choose") or clan_games.Visit())
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: ["120/10000"])
    memory = clan_games.Memory(going=("Shock Proof", "unit"))
    clan_games.play(showing(repo_vision, "board_free"), SimpleNamespace(trade_in=True), builder=False, memory=memory,
                    ended=lambda: order.append(("army", memory.army_due)))
    assert order == ["open", "close", ("army", True), "open", "choose", "close"]
