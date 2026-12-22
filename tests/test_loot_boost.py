"""A loot boost (a food item): "Loot Available 2x:", the loot in yellow and
already doubled; a base is judged on half of it."""

from farmbot.config import Config
from farmbot.game import Game
from farmbot.tasks import search
from farmbot.tasks.search import Loot

from conftest import fixture


class _Still:
    def __init__(self, screen):
        self.screen = screen

    def screenshot(self):
        return self.screen


def _game(real_vision, name):
    game = Game(_Still(fixture(name)), real_vision, reference_height=920)
    game.refresh()
    regions = Config().regions
    for key, y in (("loot_gold", 92), ("loot_elixir", 134), ("loot_dark", 175)):
        setattr(regions, key, [63, y, 150, 34])  # (the starting profile's)
    return game, regions


def test_yellow_boosted_loot_is_read(real_vision):
    # White, the cupcake's frosting beside the digits read as "15".
    game, regions = _game(real_vision, "loot_2x_yellow.png")
    assert search.read_loot(game, regions) == Loot(1_299_212, 1_590_014, 8_040)
    # Over a dark base the yellow is deeper.
    game, regions = _game(real_vision, "loot_2x_dark.png")
    assert search.read_loot(game, regions) == Loot(1_355_898, 1_502_754, 25_070)
    # Over a red roof, and over dirt (Max's search, 16 Nov 2026).
    game, regions = _game(real_vision, "loot_2x_roof.png")
    assert search.read_loot(game, regions) == Loot(1_482_260, 1_625_080, 16_478)
    game, regions = _game(real_vision, "loot_2x_dirt.png")
    assert search.read_loot(game, regions) == Loot(2_705_286, 3_076_970, 13_336)


def test_the_boost_is_read_off_its_label(real_vision, monkeypatch):
    game, regions = _game(real_vision, "loot_2x_yellow.png")
    from farmbot import wordbuttons

    monkeypatch.setattr(wordbuttons, "read", lambda image: [(None, "'Oue MaN Dave"), (None, "Loot/A�ailable*2k:")])
    assert search.loot_boost(game, regions) == 2
    monkeypatch.setattr(wordbuttons, "read", lambda image: [(None, "Loot Available 3x:")])
    assert search.loot_boost(game, regions) == 3
    monkeypatch.setattr(wordbuttons, "read", lambda image: [])  # unreadable: the usual 2x
    assert search.loot_boost(game, regions) == 2


def test_a_yellow_building_behind_white_loot_is_no_boost(real_vision, monkeypatch):
    # A yellow building behind the white elixir digits read as a "3" in yellow:
    # taken for a 2x boost, every base of the search was judged on half its loot.
    game, regions = _game(real_vision, "walk_champion_yellow_bob.webp")
    from farmbot import wordbuttons

    monkeypatch.setattr(wordbuttons, "read", lambda image: [(None, "Available Loot:")])
    loot = search.read_loot(game, regions)
    assert loot == Loot(308_637, 279_041, 4_096)
    assert search.loot_boost(game, regions, loot.elixir) == 1


def test_the_label_without_a_boost_is_no_boost(real_vision, monkeypatch):
    game, regions = _game(real_vision, "loot_2x_yellow.png")
    from farmbot import wordbuttons

    monkeypatch.setattr(wordbuttons, "read", lambda image: [(None, "Available Loot:")])
    assert search.loot_boost(game, regions) == 1
    # The boosted base's own yellow digits still count as the boost's.
    monkeypatch.setattr(wordbuttons, "read", lambda image: [])
    assert search.loot_boost(game, regions, 1_590_014) == 2
    # A misread boost label ("Loot" first, no "ailable") still gives its number.
    monkeypatch.setattr(wordbuttons, "read", lambda image: [(None, "Loot}A\u00fcaila61e'2x:")])
    assert search.loot_boost(game, regions, 1_590_014) == 2


def test_white_loot_has_no_boost(real_vision, monkeypatch):
    game, regions = _game(real_vision, "ld_loot_line_50.png")
    from farmbot import wordbuttons

    monkeypatch.setattr(wordbuttons, "read", lambda image: (_ for _ in ()).throw(AssertionError("no OCR needed")))
    assert search.loot_boost(game, regions) == 1
    assert search.read_loot(game, regions).gold == 557_005


def test_a_base_is_judged_on_its_loot_divided_by_the_boost():
    assert search.unboosted(Loot(1_299_212, 1_590_014, 8_040), 2) == Loot(649_606, 795_007, 4_020)
    assert search.unboosted(Loot(10, 20, 0), 1) == Loot(10, 20, 0)
