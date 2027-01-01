"""After a battle: chests opened quickly, siege machines left to fight,
Invisibility Spells kept for a hero walk."""
from types import SimpleNamespace

from farmbot.config import Config
from farmbot.game import T
from farmbot.tasks import attack, village
from conftest import blank_screen, draw_button


def test_after_a_chest_the_village_ends_it_at_once(make_game):
    # The village is back: no more waiting for rewards or chests.
    def screens(device):
        screen = blank_screen()
        draw_button(screen, "buttons/battle", 100, 600)
        return screen

    game, device = make_game(screens)
    start = game.clock()
    assert village._after_chest(game) is False
    assert game.clock() - start < 1.0
    assert device.taps == []


def _no_chest_shows(game, monkeypatch):
    has = game.has
    monkeypatch.setattr(game, "has", lambda name: name in (T.CONTINUE, T.EVENT_CHEST) or has(name))
    monkeypatch.setattr(village, "chest_room", lambda g, refresh=False: (g.refresh(), None)[1])


def test_no_chest_is_waited_for_once_the_village_is_back(make_game, monkeypatch):
    # After Return Home the village shows: no chest is coming (one comes before the village).
    def screens(device):
        screen = blank_screen()
        draw_button(screen, "buttons/battle", 100, 600)
        return screen

    game, device = make_game(screens)
    _no_chest_shows(game, monkeypatch)
    start = game.clock()
    assert village.open_event_chests(game) == 0
    assert game.clock() - start < 1.0
    assert device.taps == []


def test_a_chest_is_still_waited_for_before_the_village(make_game, monkeypatch):
    # Still loading (no village yet): looked for a few seconds as before.
    game, device = make_game(lambda d: blank_screen())
    _no_chest_shows(game, monkeypatch)
    start = game.clock()
    assert village.open_event_chests(game) == 0
    assert game.clock() - start >= 4


def test_after_a_chest_each_reward_continue_is_pressed(make_game, monkeypatch):
    # Two more rewards, each with its own Continue, then the village.
    game, _ = make_game(lambda d: blank_screen())
    rewards = [True, True]
    pressed = []
    monkeypatch.setattr(game, "find", lambda name, *a, **k: name == T.BATTLE and not rewards)
    monkeypatch.setattr(game, "click", lambda name, *a, **k: bool(rewards) and pressed.append(rewards.pop()) is None)
    monkeypatch.setattr(village, "chest_room", lambda g, refresh=False: None)
    assert village._after_chest(game) is False
    assert len(pressed) == 2


def test_invisibility_spells_are_left_out_of_the_general_casting(monkeypatch):
    cards = [SimpleNamespace(name="quake"), SimpleNamespace(name="invisible"), SimpleNamespace(name="rage")]
    monkeypatch.setattr(attack, "_cards_like",
                        lambda game, spells, name: [cards[1]] if name == T.INVISIBILITY_SPELL_CARD else [])
    cfg = Config()
    cfg.attack.spells = "all"
    assert attack.spells_to_cast(None, cards, cfg) == [cards[0], cards[2]]


def test_siege_cards_are_not_tapped_again():
    hero, siege = SimpleNamespace(kind="single"), SimpleNamespace(kind="siege")
    assert attack.abilities_to_fire([hero, siege]) == [hero]


def test_a_red_wall_price_is_read(make_game):
    # Short of gold, the game draws the price red; the elixir can still pay.
    import cv2
    import numpy as np

    from farmbot.vision import Match

    entry = Match("w", 600, 300, 1.0, 80, 20)
    r = village._price_rect(entry)

    def screen(device):
        s = np.full((920, 1200, 3), 60, np.uint8)
        cv2.putText(s, "600 000", (r.x + 2, r.y + r.h - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (60, 60, 230), 2)
        return s

    game, _ = make_game(screen)
    game.refresh()
    seen = []
    game.vision.read_number = lambda img, region, font, *a: seen.append(img[region.y:region.y + region.h,
                                                                             region.x:region.x + region.w].copy()) or None
    village.wall_price(game, entry)
    # Read once as it is (nothing white), then with the red digits turned white.
    assert len(seen) == 2
    assert not (seen[0] == 255).all(axis=2).any() and (seen[1] == 255).all(axis=2).any()


def test_a_card_pack_opens_in_a_quick_burst_and_its_card_is_kept(make_game, real_vision):
    taps, pressed = [], []

    def screens(device):
        screen = blank_screen()
        name, x, y = ("battle", 100, 600) if pressed else ("continue/cards", 590, 620) if len(taps) >= 3 else (
            "chest_tap/cards", 600, 70)
        [(_, picture)] = real_vision.library.get(f"buttons/{name}")[:1]
        screen[y:y + picture.shape[0], x:x + picture.shape[1]] = picture
        return screen

    def on_tap(x, y):
        (pressed if len(taps) >= 3 else taps).append((game.clock(), y))

    game, _ = make_game(screens, on_tap=on_tap)
    game.vision, game.device.phone_name = real_vision, "POCO F5"
    assert village.open_event_chests(game) == 1
    assert taps[2][0] - taps[0][0] < 0.5 and [y > 600 for _, y in pressed] == [True]
