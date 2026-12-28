"""Event "Pick a Reward!" popups: the card set for each popup is taken."""

from farmbot.geometry import Rect
from farmbot.tasks import village


class Game:
    """A popup up until a tap lands (``missed``: that many taps the game doesn't take)."""

    def __init__(self, picks, missed=0):
        self.reward_picks, self.rewards_seen, self.taps, self.screen = picks, 0, [], None
        self.up, self.missed, self.now = True, missed, 0.0

    def has(self, name):
        return True

    def find(self, name):
        return Rect(300, 100, 200, 40) if self.up else None

    def tap(self, x, y, jitter=0):
        self.taps.append(x)
        if self.missed:
            self.missed -= 1
        else:
            self.up = False

    def wait(self, seconds):
        self.now += seconds

    def clock(self):
        return self.now

    def show(self, later=True):
        """The next popup up (``later``: a while after the last, as popups come)."""
        self.up = True
        if later:
            self.now += 10.0
        return self

    def refresh(self):
        return None


def test_each_popup_takes_its_own_card(monkeypatch):
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: [(200, 400), (400, 400), (600, 400)])
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    game = Game(("right", "left", "middle"))
    for _ in range(3):
        assert village.pick_reward(game.show())
    assert game.taps == [600, 200, 400]
    assert game.reward_picked
    assert village.pick_reward(game.show()) and game.taps[-1] == 400  # (a fourth: as the final one)


def test_a_missed_tap_keeps_the_popups_own_choice(monkeypatch):
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: [(200, 400), (400, 400), (600, 400)])
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    game = Game(("right", "left", "middle"), missed=2)  # (both taps of the first look missed)
    assert village.pick_reward(game)
    assert game.taps == [600, 600] and game.rewards_seen == 0 and not getattr(game, "reward_picked", False)
    assert village.pick_reward(game)  # (the next look: still the first popup's card)
    assert game.taps[-1] == 600 and game.rewards_seen == 1
    assert village.pick_reward(game.show()) and game.taps[-1] == 200  # (the second: left)


def test_outside_a_battle_the_recommended_card_is_taken(monkeypatch):
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: [(200, 400), (600, 400)])
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    monkeypatch.setattr(village, "recommended_card", lambda screen, cards, y: 0)
    game = Game(None)
    assert village.pick_reward(game) and game.taps == [200]


def test_with_no_thumbs_up_the_right_card_is_taken(monkeypatch):
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: [(200, 400), (600, 400)])
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    monkeypatch.setattr(village, "recommended_card", lambda screen, cards, y: None)
    game = Game(None)
    assert village.pick_reward(game) and game.taps == [600]


def _bar(*cards):
    """A look at the bar: (left, kind, spent) each."""
    from farmbot.armybar import Card
    return [(Card(left, left + 80, 800, 900, kind, 50.0), spent) for left, kind, spent in cards]


def test_a_new_card_is_found_where_it_came_in():
    from farmbot.tasks import attack
    before = _bar((20, "troop", True), (110, "single", False), (200, "spell", False))
    # a troop at the left: every card moved one card along
    assert attack.came_in(before, _bar((20, "troop", False), (110, "troop", True), (200, "single", False),
                                       (290, "spell", False))) == (0, 90)
    # in the place of a spent troop card the game dropped: nothing moved (live, 11 Dec)
    assert attack.came_in(before, _bar((20, "troop", False), (110, "single", False), (200, "spell", False))) == (0, 0)
    # a spell among the spells, at the end
    assert attack.came_in(before, _bar((20, "troop", True), (110, "single", False), (200, "spell", False),
                                       (290, "spell", False))) == (3, 0)
    assert attack.came_in(before, before) is None
    # a hero card coming back to colour is no reward
    assert attack.came_in(_bar((110, "single", True)), _bar((110, "single", False))) is None


def test_taps_on_the_bar_follow_each_card_that_came_in():
    import numpy as np
    from farmbot.game import Game
    game = Game.__new__(Game)
    game.bar_shift, game.bar_top = ((20 - 8, 90), (200 - 8, 90)), 700
    assert game.bar_x(50, 750) == 140  # (moved by the first only)
    assert game.bar_x(250, 750) == 430  # (by both)
    assert game.bar_x(5, 750) == 5 and game.bar_x(250, 600) == 250  # (left of them; above the bar)


def _thumbs(cards, marked, banner_y=167):
    import cv2
    import numpy as np
    screen = np.full((920, 1177, 3), 40, np.uint8)
    top = banner_y + village.REWARD_CARDS[0]
    for i in marked:
        x = cards[i][0]
        cv2.rectangle(screen, (x + 90, top - 15), (x + 125, top + 20), (30, 120, 240), -1)
    return screen


def test_the_recommended_card_has_the_thumbs_up():
    cards = [(274, 482), (592, 482), (910, 482)]
    assert village.recommended_card(_thumbs(cards, [0]), cards, 167) == 0
    assert village.recommended_card(_thumbs(cards, []), cards, 167) is None
    assert village.recommended_card(_thumbs(cards, [0, 2]), cards, 167) == 2  # several: the rightmost
    assert village.recommended_card(_thumbs(cards, [0, 1, 2]), cards, 167) == 2
    assert village.recommended_card(_thumbs(cards, [0, 1]), cards, 167) == 1


def test_recommended_takes_the_thumbs_up_card_else_the_right_one(monkeypatch):
    cards = [(274, 482), (592, 482), (910, 482)]
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: cards)
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    game = Game(("recommended",))
    game.screen = _thumbs(cards, [1], banner_y=100)  # (the fake popup's banner is at y=100)
    assert village.pick_reward(game) and game.taps == [592]
    game.screen = _thumbs(cards, [], banner_y=100)
    assert village.pick_reward(game.show()) and game.taps[-1] == 910


def test_a_popup_still_sliding_in_is_looked_at_again(monkeypatch):
    looks = []
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: [(274, 482), (592, 482), (910, 482)][:len(looks) + 1])
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    game = Game(("left",))
    game.refresh = lambda: looks.append(1)
    assert village.pick_reward(game)
    assert game.taps == [274] and len(looks) >= 2  # (left once all three were in)


def test_a_full_card_is_skipped_and_each_choice_keeps_its_slot(monkeypatch):
    # (11 Dec, live: the left card "Full!", greyed out, not found; the banner's centre at x=300 here)
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    two = [(300, 400), (615, 400)]  # the middle and right slots
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: two)
    game = Game(("middle", "right", "left"))
    assert village.pick_reward(game) and game.taps == [300]  # middle: the middle one, not the second found
    assert village.pick_reward(game.show()) and game.taps[-1] == 615
    assert village.pick_reward(game.show()) and game.taps[-1] == 300  # left full: the nearest other


def test_a_banner_flickering_back_as_a_popup_closes_is_no_new_popup(monkeypatch):
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: [(200, 400), (400, 400), (600, 400)])
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    game = Game(("right", "left", "middle"))
    assert village.pick_reward(game) and game.taps == [600]
    assert not village.pick_reward(game.show(later=False)) and game.taps == [600]  # (at once: the same one closing)
    game.now += village.REWARD_AFTERGLOW
    assert village.pick_reward(game) and game.taps[-1] == 200  # (later: the second, left)


def test_a_card_slow_to_come_in_is_still_followed_and_used(monkeypatch):
    from farmbot.tasks import attack

    class G:
        now, bar_shift, reward_cards, reward_pending, reward_picked = 0.0, (), [], None, True

        def clock(self):
            return self.now

        def wait(self, seconds, exact=False):
            self.now += seconds

    game = G()
    before = _bar((20, "troop", True), (110, "single", False))
    late = _bar((20, "troop", False), (110, "troop", True), (200, "single", False))
    looks = iter([before] * 12 + [late] * 5)  # (in about 5 s: past the 3 s waited)
    monkeypatch.setattr(attack, "_raw_bar", lambda game, cfg: next(looks))
    placed = []
    monkeypatch.setattr(attack, "place_reward_troops", lambda game, cfg: placed.append(game.reward_cards[-1]))
    attack.follow_bar(game, None, before)  # (not in the 3 s waited)
    assert game.reward_pending and not game.reward_cards
    while game.reward_pending:
        game.now += 0.5
        attack.check_late_reward(game, None)
    assert placed == [(20, "troop", 1)] and game.bar_shift == ((12, 90),)


def test_no_card_is_new_when_the_bar_wasnt_read_before():
    # The popup darkens the bar: read under it, no card is found. Every card after
    # the pick then looked new and the first one left was used up: all ten
    # Earthquakes cast on one spot, or the rest of the troops placed at once (live, 12 Dec).
    from farmbot.tasks import attack
    after = _bar((20, "troop", False), (110, "single", False), (200, "spell", False), (290, "spell", False))
    assert attack.came_in([], after) is None
    assert attack.came_in(None, after) is None


def test_a_bar_dark_under_the_popup_is_read_again_before_a_new_card_is_told(monkeypatch):
    from farmbot.tasks import attack

    class G:
        now, bar_shift, bar_top, reward_cards, reward_pending, reward_picked = 0.0, (), None, [], None, True

        def clock(self):
            return self.now

        def wait(self, seconds, exact=False):
            self.now += seconds

    game = G()
    bar = _bar((20, "troop", False), (110, "single", False), (200, "spell", False), (290, "spell", False))
    santa = bar + _bar((380, "spell", False))  # the reward's spell, in the next slot
    # still dark as the popup closes, then the bar as it was, then the reward's card in
    looks = iter([[], [], bar, bar, santa] + [santa] * 20)
    monkeypatch.setattr(attack, "_raw_bar", lambda game, cfg: next(looks))
    attack.follow_bar(game, None, [])
    assert [left for left, _, _ in game.reward_cards] == [380]  # never the Earthquakes at 200, nor the troops


def test_the_bar_is_read_from_the_screen_before_the_popup(monkeypatch):
    import numpy as np
    from farmbot.tasks import attack

    class G:
        bar_shift = ()

        def __init__(self):
            self.raw = "popup"

        def _rescale(self):
            self.screen = self.raw
            return self.screen

    seen = {"popup": [], "before": [card for card, _ in _bar((20, "troop", False), (200, "spell", False))]}
    monkeypatch.setattr(attack.armybar, "find_cards", lambda screen, cfg: seen[screen])
    monkeypatch.setattr(attack.armybar, "is_spent", lambda screen, card, cfg: False)

    class Cfg:
        bar = None

    game = G()
    assert [c.left for c, _ in attack._bar_on(game, Cfg, "before")] == [20, 200]
    assert game.raw == "popup"  # (the screen now is put back)
    assert attack._bar_on(game, Cfg, "popup") is None and attack._bar_on(game, Cfg, None) is None


def test_a_real_popup_hides_the_bars_cards():
    # (a reward popup kept live, 12 Dec: Rock, Elixir, Santa's Surprise over a battle)
    import cv2
    from conftest import fixture
    from farmbot import armybar
    from farmbot.config import Config

    screen = fixture("pick_reward_santa_dim_bar.png")
    assert armybar.find_cards(screen, Config().bar) == []  # (why the bar is read from the screen before it)


def test_a_popup_gone_on_the_second_look_is_not_tapped(monkeypatch):
    # A closing popup's banner seen once more, past the afterglow, its cards already gone:
    # the fallback tap (the right card's place) landed on the base (live, 12 Dec).
    monkeypatch.setattr(village, "reward_cards", lambda screen, x, y: [])
    monkeypatch.setattr(village, "_keep_reward_screen", lambda screen: None)
    game = Game(("middle",))

    def refresh():
        game.up = False  # (gone on the look again)

    game.refresh = refresh
    assert not village.pick_reward(game)
    assert game.taps == [] and not getattr(game, "reward_picked", False)


class _Battle:
    """A battle whose looks at the bar are ``looks`` (name -> cards, brightness); the popup is up on "popup"."""

    def __init__(self, monkeypatch, looks, after):
        import numpy as np
        from farmbot.tasks import attack

        self.now, self.bar_shift, self.bar_top, self.bar_looks = 0.0, (), None, ()
        self.reward_cards, self.reward_pending, self.reward_picked, self.has = [], None, False, lambda name: False
        self.raws = {name: np.full((100, 100, 3), light, np.uint8) for name, (_, light) in looks.items()}
        cards = {id(self.raws[name]): bar for name, (bar, _) in looks.items()}
        monkeypatch.setattr(attack.armybar, "find_cards", lambda screen, cfg: [c for c, _ in cards[id(screen)]])
        monkeypatch.setattr(attack.armybar, "is_spent", lambda screen, card, cfg: False)
        monkeypatch.setattr(attack, "_raw_bar", lambda game, cfg: after)
        monkeypatch.setattr(attack, "place_reward_troops", lambda game, cfg: None)
        monkeypatch.setattr(attack, "pick_reward", self._pick)

    def _pick(self, game):
        self.reward_picked = self.name == "popup"
        return self.reward_picked

    def _rescale(self):
        self.screen = self.raw
        return self.screen

    def clock(self):
        return self.now

    def wait(self, seconds, exact=False):
        self.now += seconds

    def look(self, name):
        from types import SimpleNamespace
        from farmbot.tasks import attack

        self.now += 1.0
        self.name, self.raw = name, self.raws[name]
        return attack.took_reward(self, SimpleNamespace(bar=None))


def test_a_reward_is_told_with_every_card_used_up(monkeypatch):
    # Every card grey: the bar reads empty. The first look after the popup then held the reward's troops
    # already, so nothing looked new and they stayed on the bar (live, 21 Dec, twice).
    game = _Battle(monkeypatch, {"spent": ([], 200), "popup": ([], 80)}, _bar((30, "troop", False)))
    assert not game.look("spent") and not game.look("spent")
    assert game.look("popup")
    assert [left for left, _, _ in game.reward_cards] == [30] and game.bar_shift == ()


def test_the_bar_before_the_popup_is_no_look_darkened_by_it(monkeypatch):
    # The popup fading in, its banner not up yet: the bar reads empty, but the Earthquakes are still there.
    quakes = _bar((20, "single", False), (200, "spell", False))
    game = _Battle(monkeypatch, {"bar": (quakes, 200), "dim": ([], 110), "popup": ([], 80)}, quakes)
    for name in ("bar", "bar", "dim"):
        assert not game.look(name)
    assert game.look("popup") and game.reward_cards == []


def test_a_card_measured_a_little_off_is_no_new_card(monkeypatch):
    # One and the same Earthquake card, read at x=638 before the popup and at x=657 after it (a desert behind the
    # bar): all ten were cast on one spot as the reward's (live, 21 Dec).
    before, after = (_bar((30, "troop", False), (147, "single", False), (x, "spell", False)) for x in (638, 657))
    game = _Battle(monkeypatch, {"bar": (before, 200), "popup": ([], 80)}, after)
    assert not game.look("bar") and not game.look("bar")
    assert game.look("popup") and game.reward_cards == []


def test_a_card_one_look_missed_is_no_new_card(monkeypatch):
    whole = _bar((30, "troop", False), (147, "single", False), (638, "spell", False))
    game = _Battle(monkeypatch, {"bar": (whole, 200), "missed": (whole[:2], 200), "popup": ([], 80)}, whole)
    assert not game.look("bar") and not game.look("missed")  # (the last look before the popup lacks the spell)
    assert game.look("popup") and game.reward_cards == []


def test_one_empty_look_is_not_enough_to_call_the_bar_empty(monkeypatch):
    game = _Battle(monkeypatch, {"dim": ([], 110), "popup": ([], 80)}, _bar((200, "spell", False)))
    assert not game.look("dim")
    assert game.look("popup") and game.reward_cards == []


def test_looks_from_long_ago_say_nothing_about_the_bar(monkeypatch):
    game = _Battle(monkeypatch, {"spent": ([], 200), "popup": ([], 80)}, _bar((30, "troop", False)))
    game.look("spent"), game.look("spent")
    game.now += 60
    assert game.look("popup") and game.reward_cards == []


def _pale_card(count):
    """A bar with one event troop's card (the Ice Minion's pale frame, 21 Dec) on dark ground."""
    import cv2
    import numpy as np

    screen = np.full((920, 1177, 3), 60, np.uint8)
    pale = cv2.cvtColor(np.uint8([[[106, 52, 200]]]), cv2.COLOR_HSV2BGR)[0, 0].tolist()
    cv2.rectangle(screen, (100, 760), (189, 869), pale, -1)
    cv2.rectangle(screen, (112, 785), (178, 850), (90, 90, 90), -1)
    cv2.rectangle(screen, (104, 846), (124, 866), (20, 20, 20), -1)
    cv2.putText(screen, "10", (106, 862), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 2)
    if count:
        cv2.rectangle(screen, (156, 764), (182, 778), (255, 255, 255), -1)
    return screen


def test_an_event_troops_pale_card_is_found():
    from farmbot import armybar
    from farmbot.config import Config

    assert [(c.left, c.kind) for c in armybar.find_cards(_pale_card(True), Config().bar)] in (
        [(99, "troop")], [(100, "troop")])
    assert armybar.find_cards(_pale_card(False), Config().bar) == []  # (pale, but no count: snow or water)


def test_recommended_is_the_default_pick():
    from farmbot.config import Config

    acfg = Config().attack
    assert (acfg.reward_first, acfg.reward_second, acfg.reward_final) == ("recommended",) * 3
