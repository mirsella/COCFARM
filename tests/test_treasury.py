"""Collecting the Clan Castle's treasury (bot.collect_treasury)."""

from datetime import datetime, timedelta

import cv2

from farmbot.bot import Bot
from farmbot.config import Config
from farmbot.tasks import village

from conftest import blank_screen, draw_button
from conftest import patch as noise


def patch(seed, w, h):
    """A picture of 4 px blocks: unlike fine noise it survives the matcher's half-size first look."""
    return cv2.resize(noise(seed, w // 4 + 1, h // 4 + 1), None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST)[:h, :w]

BADGE = (562, 318, 32)  # where the castle's badge is drawn (left, top, size)


def near(tap, x, y, tolerance=8):
    return abs(tap[0] - x) <= tolerance and abs(tap[1] - y) <= tolerance


def teach(root, badge=True):
    (root / "buttons").mkdir(exist_ok=True)
    cv2.imwrite(str(root / "buttons" / "treasury.png"), patch(41, 70, 80))
    cv2.imwrite(str(root / "buttons" / "treasury_title.png"), patch(42, 158, 28))
    cv2.imwrite(str(root / "buttons" / "treasury_collect.png"), patch(43, 102, 38))
    cv2.imwrite(str(root / "buttons" / "treasury_confirm.png"), patch(46, 245, 38))
    cv2.imwrite(str(root / "buttons" / "treasury_okay.png"), patch(47, 96, 34))
    for name, seed in (("close", 44), ("build", 45)):  # never drawn: nothing left open to close
        if not (root / "buttons" / f"{name}.png").exists():
            cv2.imwrite(str(root / "buttons" / f"{name}.png"), patch(seed, 40, 40))
    if badge:
        (root / "redact" / "castle_badge").mkdir(parents=True)
        cv2.imwrite(str(root / "redact" / "castle_badge" / "home.png"), patch(40, 32, 32))


class Village:
    """The village with the Clan Castle under a badge, a trap right by its
    ground: a tap picks the castle only from ``castle_from`` px below the
    badge's centre, and the treasury window opens and closes."""

    def __init__(self, castle_from=18, collect=True, answers=True):
        self.castle_from, self.collect, self.answers = castle_from, collect, answers
        self.selected = self.window = self.asking = False
        self.collected = 0

    def screen(self, device):
        s = blank_screen()
        x, y, size = BADGE
        if not self.window:
            s[y:y + size, x:x + size] = patch(40, 32, 32)
            draw_button(s, "buttons/battle", 200, 700)
        if self.selected and not self.window:
            s[712:792, 786:856] = patch(41, 70, 80)  # Treasury, under the castle
        if self.window:
            s[193:221, 528:686] = patch(42, 158, 28)
            if self.collect and not self.asking:
                s[608:646, 548:650] = patch(43, 102, 38)
            if self.asking:  # "Collect Resources?" over the window
                s[300:338, 545:790] = patch(46, 245, 38)
                s[550:584, 682:778] = patch(47, 96, 34)
        return s

    def tap(self, x, y):
        bx, by, size = BADGE
        if self.asking:
            if self.answers and near((x, y), 730, 567, 55):
                self.collected += 1
                self.window = self.asking = False
            return
        if self.window:
            if self.collect and near((x, y), 599, 627, 55):
                self.asking = True
            return
        if self.selected and near((x, y), 821, 752, 45):
            self.window = True
            return
        self.selected = abs(x - (bx + size / 2)) < 8 and y - (by + size / 2) >= self.castle_from


def test_the_treasury_is_collected_from_the_castles_ground(template_root, make_game):
    teach(template_root)
    town = Village()
    game, device = make_game(town.screen, on_tap=town.tap)
    assert village.collect_treasury(game)
    assert town.collected == 1
    assert near(device.taps[0], 578 + 6, 334 + 26)  # below the badge, not on it


def test_another_spot_is_tapped_when_a_trap_is_picked(template_root, make_game):
    teach(template_root)
    town = Village(castle_from=30)  # the first spot picks the trap by it
    game, device = make_game(town.screen, on_tap=town.tap)
    assert village.collect_treasury(game)
    assert town.collected == 1


def test_the_treasury_is_left_when_the_castle_cant_be_picked_or_is_empty(template_root, make_game):
    teach(template_root)
    town = Village(castle_from=99)  # nothing near the badge picks it
    game, _ = make_game(town.screen, on_tap=town.tap)
    assert not village.collect_treasury(game)
    empty = Village(collect=False)
    game, _ = make_game(empty.screen, on_tap=empty.tap)
    assert not village.collect_treasury(game) and empty.collected == 0
    stuck = Village(answers=False)  # Okay tapped, but the question stays
    game, device = make_game(stuck.screen, on_tap=stuck.tap)
    assert not village.collect_treasury(game)
    assert any(near(t, 730, 567, 55) for t in device.taps) and stuck.collected == 0


def test_no_badge_picture_no_taps(template_root, make_game):
    teach(template_root, badge=False)
    town = Village()
    game, device = make_game(town.screen, on_tap=town.tap)
    assert not village.collect_treasury(game)
    assert device.taps == []


def test_only_high_treasury_bars_that_fit_trigger_collection():
    from types import SimpleNamespace

    title = SimpleNamespace(x=600, y=100)
    collect = SimpleNamespace(x=590, y=539)
    screen = blank_screen()
    green = (11, 195, 72)
    screen[180:190, 566:966] = green  # full gold
    screen[248:258, 566:885] = green  # just under 80% elixir
    assert not village._treasury_high(screen, title, collect, {"elixir", "dark"})
    assert village._treasury_high(screen, title, collect, {"gold"})
    screen[248:258, 885:886] = green
    assert village._treasury_high(screen, title, collect, {"elixir"})
    assert not village._treasury_high(screen, title, collect, {"dark"})


def test_the_bot_collects_the_treasury_only_when_asked_with_room_and_seldom(template_root, make_game, monkeypatch):
    teach(template_root)
    game, _ = make_game(lambda d: blank_screen())
    cfg = Config()
    assert cfg.bot.collect_treasury is False  # off by default: collected loot can be raided
    clock = [datetime(2026, 11, 14, 12, 0)]
    bot = Bot(game, cfg, now=lambda: clock[0])
    looked = []
    monkeypatch.setattr(village, "collect_treasury", lambda g: looked.append(clock[0]) or True)
    full = [False]
    monkeypatch.setattr(bot, "_all_full", lambda: full[0])
    bot._treasury()
    assert looked == []  # off
    cfg.bot.collect_treasury = True
    full[0] = True
    bot._treasury()
    assert looked == []  # the storages are full: it keeps it, protected
    full[0] = False
    clock[0] += timedelta(minutes=30)
    bot._treasury()
    assert looked == []  # looked at again an hour later
    clock[0] += timedelta(minutes=31)
    bot._treasury()
    assert len(looked) == 1
    clock[0] += timedelta(hours=5)
    bot._treasury()
    assert len(looked) == 1  # not again for 6 hours
    clock[0] += timedelta(hours=1, minutes=1)
    bot._treasury()
    assert len(looked) == 2
    monkeypatch.setattr(village, "collect_treasury", lambda g: looked.append(clock[0]) and False)
    clock[0] += timedelta(hours=6, minutes=1)
    bot._treasury()
    clock[0] += timedelta(hours=1, minutes=1)
    bot._treasury()
    assert len(looked) == 4  # nothing collected: looked at again an hour later, not six


LABEL = cv2.imread("templates/buttons/castle_label/full.png")  # the shipped "Full!" (white letters)


class LabelledVillage(Village):
    """No badge picture: the castle shows "Full!", and so does a full
    storage elsewhere (picking it shows no Treasury)."""

    CASTLE, STORAGE = (560, 300), (300, 420)

    def screen(self, device):
        s = Village.screen(self, device)
        x, y, size = BADGE
        if not self.window:
            s[y:y + size, x:x + size] = 0  # no badge
            for left, top in (self.CASTLE, self.STORAGE):
                s[top:top + LABEL.shape[0], left:left + LABEL.shape[1]] = LABEL
        return s

    def tap(self, x, y):
        if self.window or self.asking or (self.selected and near((x, y), 821, 752, 45)):
            return Village.tap(self, x, y)
        h, w = LABEL.shape[:2]
        cx, cy = self.CASTLE[0] + w / 2, self.CASTLE[1] + h / 2
        self.selected = abs(x - cx) < 10 and 2 * h <= y - cy <= 4 * h  # the castle under its label


def test_the_castle_is_found_by_its_full_label_without_a_badge_picture(template_root, make_game):
    teach(template_root, badge=False)
    (template_root / "buttons" / "castle_label").mkdir(parents=True)
    cv2.imwrite(str(template_root / "buttons" / "castle_label" / "full.png"), LABEL)
    town = LabelledVillage()
    game, device = make_game(town.screen, on_tap=town.tap)
    spots = village.castle_labels(town.screen(None), game.vision.library)
    assert len(spots) == 2  # the castle's and the storage's
    assert village.collect_treasury(game)
    assert town.collected == 1
    assert len([t for t in device.taps if t[1] < 600]) <= 4  # at most two taps by each label


REQUEST = cv2.imread("templates/buttons/castle_label/request.png")


class RequestVillage(LabelledVillage):
    """A full base: "Full!" over three storages, "Request" over the castle."""

    CASTLE, STORAGES = (560, 300), ((300, 420), (420, 200), (800, 420))

    def screen(self, device):
        s = Village.screen(self, device)
        x, y, size = BADGE
        if not self.window:
            s[y:y + size, x:x + size] = 0
            for left, top in self.STORAGES:
                s[top:top + LABEL.shape[0], left:left + LABEL.shape[1]] = LABEL
            left, top = self.CASTLE
            s[top:top + REQUEST.shape[0], left:left + REQUEST.shape[1]] = REQUEST
        return s

    def tap(self, x, y):
        if self.window or self.asking or (self.selected and near((x, y), 821, 752, 45)):
            return Village.tap(self, x, y)
        h, w = REQUEST.shape[:2]
        cx, cy = self.CASTLE[0] + w / 2, self.CASTLE[1] + h / 2
        self.selected = abs(x - cx) < 10 and 2 * h <= y - cy <= 4 * h


def test_request_is_tried_before_the_full_storages(template_root, make_game):
    teach(template_root, badge=False)
    folder = template_root / "buttons" / "castle_label"
    folder.mkdir(parents=True)
    cv2.imwrite(str(folder / "full.png"), LABEL)
    cv2.imwrite(str(folder / "request.png"), REQUEST)
    town = RequestVillage()
    game, device = make_game(town.screen, on_tap=town.tap)
    assert village.collect_treasury(game) and town.collected == 1
    h, w = REQUEST.shape[:2]
    assert near(device.taps[0], 560 + w / 2, 300 + h / 2 + 3 * h, 3)  # straight to the castle, under Request
    assert near(device.taps[1], 821, 752, 45)  # then Treasury
