"""`attack.totem_timing`: the Totem Spells go "after" the first troop card
(as before) or "before" any troops."""
import pytest

from farmbot.config import Config
from farmbot.tasks import attack

from conftest import SimulatedBattle, draw_button
from test_flow import scout_screen


def _kinds(make_game, monkeypatch, timing):
    battle = SimulatedBattle([("troop", 11), ("troop", 1), ("single", 1), ("spell", 3)])
    # (the drawn spell card stands in for the Totems)
    monkeypatch.setattr(attack, "totem_cards", lambda game, spells: list(spells))

    def screens(device):
        screen = scout_screen((1, 1), battle)
        draw_button(screen, "buttons/return_home", 900, 300)
        return screen

    game, _ = make_game(screens, on_tap=battle.tap)
    cfg = Config()
    cfg.attack.spells = "all"
    cfg.attack.totem_timing = timing
    attack.attack(game, cfg)
    assert [c["count"] for c in battle.cards] == [0, 0, 0, 0]
    return [k for k, _ in battle.deployed]


def test_totems_follow_the_first_troops_by_default(make_game, monkeypatch):
    kinds = _kinds(make_game, monkeypatch, "after")
    assert kinds.index("spell") > kinds.index("troop")


def test_totems_go_before_any_troops_when_set(make_game, monkeypatch):
    kinds = _kinds(make_game, monkeypatch, "before")
    assert kinds[:3] == ["spell"] * 3 and kinds[3:] == ["troop"] * 12 + ["single"]


def test_the_setting_is_checked():
    cfg = Config()
    assert cfg.attack.totem_timing == "after"
    cfg.attack.totem_timing = "never"
    with pytest.raises(ValueError):
        cfg.validate()
