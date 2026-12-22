"""Totem Spells go with the troops, whichever spells are cast (`spells` =
"bat" left them in the bar: 1 Dec), and are told apart from the Bat and
Invisibility Spells by their picture."""
from pathlib import Path
from types import SimpleNamespace

import cv2

from farmbot import armybar
from farmbot.config import Config
from farmbot.game import T
from farmbot.tasks import attack

CARDS = Path(__file__).resolve().parent.parent / "templates" / "cards"


def test_totems_are_cast_when_only_bat_spells_are(monkeypatch):
    bat, totem, other = SimpleNamespace(name="bat"), SimpleNamespace(name="totem"), SimpleNamespace(name="x")
    pictures = {T.BAT_SPELL_CARD: [bat], T.TOTEM_SPELL_CARD: [totem]}
    monkeypatch.setattr(attack, "_cards_like", lambda game, spells, name: [c for c in pictures.get(name, [])
                                                                             if c in spells])
    cfg = Config()
    cfg.attack.spells = "bat"
    assert attack.spells_to_cast(None, [bat, totem, other], cfg) == [bat, totem]
    assert attack.totem_cards(None, [bat, totem, other]) == [totem]


def test_the_totem_picture_is_not_another_spells():
    totem = cv2.imread(str(CARDS / "totem_spell.png"))
    assert totem is not None
    padded = cv2.copyMakeBorder(totem, armybar.ART_SLACK, armybar.ART_SLACK, armybar.ART_SLACK, armybar.ART_SLACK,
                                cv2.BORDER_REPLICATE)
    for name in ("bat_spell", "invisibility_spell"):
        other = cv2.imread(str(CARDS / f"{name}.png"))
        if other.shape[0] > padded.shape[0] or other.shape[1] > padded.shape[1]:
            other = other[:padded.shape[0], :padded.shape[1]]
        assert float(cv2.matchTemplate(padded, other, cv2.TM_CCOEFF_NORMED).max()) < armybar.SAME_CARD, name
