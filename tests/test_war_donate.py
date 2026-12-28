"""Filling the clan's war bases on preparation day (real MuMu screenshots of the war map)."""

import pytest

from farmbot.config import Config, WarConfig
from farmbot.form import apply_form, form_values, validate
from farmbot.game import Game, T
from farmbot.tasks import donate, war, war_donate
from farmbot.tasks.war_donate import Fill
from farmbot.vision import TemplateLibrary, Vision

from conftest import REPO_TEMPLATES, FakeClock, FakeDevice, fixture

PICTURES = donate._pictures(str(REPO_TEMPLATES / "donate"))


def _still(name):
    screen, clock = fixture(name), FakeClock()
    device = FakeDevice(lambda d: screen)
    game = Game(device, Vision(TemplateLibrary(REPO_TEMPLATES), default_threshold=0.85), sleep=clock.sleep, clock=clock)
    game.refresh()
    return game, device


# -- a base's panel
@pytest.mark.parametrize("name, fill, units", [
    ("war_donate_empty.png", Fill(0, 60), {}),
    ("war_donate_partial.png", Fill(15, 55), {"Ice Golem": 1}),
    ("war_donate_last.png", Fill(0, 45), {}),
    ("war_donate_full_1.png", Fill(55, 55), {"Barbarian": 1, "Miner": 1, "Ice Golem": 2, "Furnace": 1}),
    ("war_donate_full_2.png", Fill(60, 60), {"Minion": 1, "Baby Dragon": 1, "Ice Golem": 2, "Furnace": 1}),
])
def test_what_a_war_base_holds_is_read(name, fill, units):
    game, _ = _still(name)
    assert war_donate.read_fill(game, game.screen) == fill
    assert war_donate.inside(game, game.screen, PICTURES) == units
    assert fill.full == (fill.given == fill.room)


def test_the_accounts_own_base_has_no_donate_button():
    assert war_donate.donate_button(_still("war_donate_empty.png")[0]) is not None
    assert war_donate.donate_button(_still("war_donate_own.png")[0]) is None  # Request


def test_preparation_day_is_told_from_battle_day():
    assert _still("war_donate_empty.png")[0].find(T.WAR_PREPARATION_DAY) is not None
    assert _still("war_enemy_map.png")[0].find(T.WAR_PREPARATION_DAY) is None


def test_an_account_not_in_the_war_is_told_apart(gave):
    # In the clan but not in its war: every Donate is grey, an empty base's too.
    game, device = _still("war_donate_spectator.png")
    assert game.find(T.WAR_PREPARATION_DAY) is not None and game.find(T.WAR_SPECTATOR) is not None
    assert war_donate.read_fill(game, game.screen) == Fill(0, 60)
    assert war_donate.give(game, WarConfig(), 3, PICTURES) == 0
    assert gave == [] and device.taps == []
    for name in ("war_donate_empty.png", "war_donate_window.png"):
        game, _ = _still(name)
        assert game.find(T.WAR_SPECTATOR) is None
        assert war_donate.can_donate(game.screen, war_donate.donate_button(game))


# -- the donate window over the war map
def test_the_war_windows_cards_are_read():
    game, _ = _still("war_donate_window.png")
    dy = donate._title_on(game, game.screen, war_donate.WAR)
    cards = donate.read_cards(game.screen, war_donate.WAR.troop_rows, PICTURES, dy, war_donate.WAR)
    assert len(cards) == 16 and all(c.name and c.available for c in cards)
    game, _ = _still("war_donate_window_golems.png")
    cards = donate.read_cards(game.screen, war_donate.WAR.troop_rows, PICTURES, dy, war_donate.WAR)
    assert {"Ice Golem", "Furnace"} <= {c.name for c in cards if c.available}
    assert not donate.pays_with_gems(game.screen, cards)
    game, _ = _still("war_donate_full_1.png")  # full: every card grey
    cards = donate.read_cards(game.screen, war_donate.WAR.troop_rows, PICTURES, dy, war_donate.WAR)
    assert cards and not any(c.available for c in cards)


def test_a_unit_given_shows_in_the_war_windows_counter():
    none, one = fixture("war_donate_window.png"), fixture("war_donate_window_golems.png")
    assert donate.went_through(none, one, 0, war_donate.WAR)  # 0/60 -> 1/60
    assert not donate.went_through(one, one, 0, war_donate.WAR)


# -- what to give
MIX = [("Ice Golem", 1), ("Furnace", 1), ("Ice Golem", 1), ("Archer", None)]  # what it starts with


def test_the_army_less_what_the_base_has():
    assert war_donate.still_wanted(MIX, {}) == MIX
    assert war_donate.still_wanted(MIX, {"Ice Golem": 1, "Dragon": 1}) == MIX[1:]
    assert war_donate.still_wanted(MIX, {"Furnace": 1}) == [MIX[0], *MIX[2:]]
    assert war_donate.still_wanted(MIX, {"Ice Golem": 3, "Furnace": 1, "Archer": 5}) == [("Archer", None)]
    assert war_donate.still_wanted([("Ice Golem", 3)], {"Ice Golem": 1}) == [("Ice Golem", 2)]


def test_the_army_by_castle_size():
    cfg = WarConfig()
    assert war_donate.army_for(cfg, 55) == MIX
    cfg.donate_army = ["Dragon", "1 Rage Spell"]
    assert war_donate.army_for(cfg, 55) == [("Dragon", None)]  # war castles take no spells
    cfg.donate_by, cfg.donate_presets = "room", {"45": ["3 Ice Golem"], "50": []}
    assert war_donate.army_for(cfg, 45) == [("Ice Golem", 3)]
    assert war_donate.army_for(cfg, 50) == []
    assert war_donate.army_for(cfg, 55) == war_donate.army_for(cfg, None) == [("Dragon", None)]


@pytest.fixture
def gave(monkeypatch):
    """What each base would be given, in order, instead of giving it."""
    asked = []

    def give(game, rows, main, fill, pictures, limit, counts, win):
        assert not fill  # (never the biggest that fits: Archers)
        asked.append((main[0], counts[main[0]]))
        return 1

    monkeypatch.setattr(donate, "_give", give)
    monkeypatch.setattr(donate, "wait_for_cards", lambda game, win: 0)
    monkeypatch.setattr(war_donate, "_open_window", lambda game: True)
    monkeypatch.setattr(war_donate, "_nothing_fits", lambda game, pictures, dy, name: False)
    return asked


def test_units_are_given_in_the_order_picked(gave):
    game, _ = _still("war_donate_empty.png")
    assert war_donate.give(game, WarConfig(), 1, PICTURES) == 4 and gave == MIX


def test_a_partly_filled_base_gets_only_whats_missing(gave):
    game, _ = _still("war_donate_partial.png")
    assert war_donate.give(game, WarConfig(), 1, PICTURES) == 3 and gave == MIX[1:]


def test_a_base_with_the_army_already_is_left(gave):
    game, _ = _still("war_donate_partial.png")
    assert war_donate.give(game, WarConfig(donate_army=["1 Ice Golem"]), 1, PICTURES) == 0 and gave == []


def test_the_row_goes_back_for_a_card_it_was_left_past(monkeypatch):
    back = []
    monkeypatch.setattr(donate, "_flick_along", lambda *a, **k: back.append(k["back"]))
    game, _ = _still("war_donate_window_golems.png")  # (two pages along)
    assert not war_donate._nothing_fits(game, PICTURES, 0, "Furnace") and back == []
    assert not war_donate._nothing_fits(game, PICTURES, 0, "Archer") and back == [True]
    game, _ = _still("war_donate_full_1.png")
    assert war_donate._nothing_fits(game, PICTURES, 0, "Archer")  # all grey: full


@pytest.mark.parametrize("name", ["war_donate_own.png", "war_donate_full_1.png", "war_donate_full_2.png"])
def test_a_full_base_and_your_own_are_passed_over(gave, name):
    game, device = _still(name)
    assert war_donate.give(game, WarConfig(), 1, PICTURES) == 0
    assert gave == [] and device.taps == []


# -- the whole clan
class Clan:
    """The war map's panels, stepped through (``closes``: bases whose panel closes once)."""

    def __init__(self, monkeypatch, bases, at, preparation=True, closes=(), spectator=False):
        self.bases, self.at, self.open, self.closes, self.given, self.left = bases, at, False, set(closes), [], 0
        clan = self

        class Shown:
            screen = None

            class vision:
                class library:
                    root = REPO_TEMPLATES

            def find(self, name, **_):
                return {T.WAR_PREPARATION_DAY: preparation, T.WAR_SPECTATOR: spectator}.get(name) or None

            def refresh(self):
                pass

            def tap(self, x, y):
                clan.open = False

            def wait(self, *a, **k):
                pass

        def open_panel(game):
            clan.open = True
            return "any"

        def step(game, to):
            new = clan.at + (1 if to == war.NEXT else -1)
            if not 1 <= new <= clan.bases:
                return False
            clan.at = new
            return True

        def give(game, cfg, base, pictures, dry_run):
            assert clan.at == base and clan.open
            clan.given.append(base)
            if base in clan.closes:
                clan.closes.remove(base)
                clan.open = False
            return 2

        monkeypatch.setattr(war, "open_war", lambda game, any_day: True)
        monkeypatch.setattr(war, "open_panel", open_panel)
        monkeypatch.setattr(war, "panel_open", lambda game: clan.open)
        monkeypatch.setattr(war, "step", step)
        monkeypatch.setattr(war, "leave", lambda game: setattr(clan, "left", clan.left + 1))
        monkeypatch.setattr(war_donate, "show_home_map", lambda game: None)
        monkeypatch.setattr(war_donate, "give", give)
        self.game = Shown()


def test_every_base_is_given_to_from_the_first_down(monkeypatch):
    clan = Clan(monkeypatch, bases=5, at=3)
    assert war_donate.donate_to_all(clan.game, WarConfig()) == 10
    assert clan.given == [1, 2, 3, 4, 5] and clan.left == 1


def test_a_panel_that_closes_doesnt_stop_the_rest(monkeypatch):
    clan = Clan(monkeypatch, bases=4, at=4, closes=(2, 4))
    war_donate.donate_to_all(clan.game, WarConfig())
    assert clan.given == [1, 2, 3, 4]


@pytest.mark.parametrize("why, said", [
    ({"preparation": False}, war_donate.NotPreparationDay),
    ({"preparation": False, "spectator": True}, war_donate.NotPreparationDay),
    ({"spectator": True}, war_donate.NotInWar)])
def test_nothing_is_given_on_another_day_or_to_a_war_only_watched(monkeypatch, why, said):
    clan = Clan(monkeypatch, bases=4, at=1, **why)
    with pytest.raises(said):
        war_donate.donate_to_all(clan.game, WarConfig())
    assert clan.given == [] and clan.left == 1


# -- the settings
def test_the_settings_are_kept_and_checked():
    cfg = Config()
    form = form_values(cfg)
    assert form["war.donate"] is False and form["war.donate_army"] == ["1 Ice Golem", "1 Furnace", "1 Ice Golem", "Archer"]
    assert set(form["war.donate_presets"]) == {"10", "15", "20", "25", "30", "35", "40", "45", "50", "55", "60"}
    form |= {"war.donate": True, "war.donate_by": "room", "war.donate_army": ["Dragon"],
             "war.donate_presets": {"55": "2 Ice Golem, Archer"}}
    apply_form(cfg, form)
    assert cfg.war.donate and cfg.war.donate_by == "room" and cfg.war.donate_army == ["Dragon"]
    assert cfg.war.donate_presets == {"55": ["2 Ice Golem", "Archer"]}
    assert "war.donate_army" in validate({"war.donate_army": ["2 Ice Gollem"]})[1]
    assert "war.donate_by" in validate({"war.donate_by": "level"})[1]
