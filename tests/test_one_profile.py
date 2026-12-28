"""One account, one profile, however its name reads this time; two accounts
named alike stay two; and nothing is played with another account's settings
when it can't be told whose village shows. (Reported: up to four profiles
for one plain name.)"""
from __future__ import annotations

import os

import cv2
import numpy as np
import pytest

from farmbot import accounts, identity, instances, screens
from farmbot.config import Config
from farmbot.tasks import switch_account
from farmbot.tasks.switch_account import Card
from test_accounts import SCALE, village


def dim(name: str, light: float, seed: int = 1) -> np.ndarray:
    """The village with its name part way through a fade: thinner letters."""
    return np.clip(village(name, seed).astype(float) * light, 0, 255).astype(np.uint8)


def snowy(name: str, seed: int = 1) -> np.ndarray:
    """The village with a patch of snow just right of the name."""
    screen = village(name, seed)
    end = round((96 + accounts.name_mask(screen).shape[1] + 4) * SCALE)
    cv2.ellipse(screen, (end + 8, round(52 * SCALE)), (9, 6), 0, 0, 360, (250, 250, 250), -1)
    return screen


def bold(name: str, seed: int = 1) -> np.ndarray:
    """The name drawn a little thicker (another screen size)."""
    return cv2.dilate(village(name, seed), np.ones((2, 2), np.uint8))


@pytest.fixture
def profiles(tmp_path):
    return accounts.Profiles(tmp_path / "profiles")


def told(profiles, screen, text, config=None, **kw):
    """The profile for the village on ``screen`` whose name reads ``text``."""
    return accounts.for_account(profiles, config or Config(), accounts.name_mask(screen), lambda m: text, **kw)


def by_card(profiles, screen, card, key, text=None, **kw):
    """Switched to by a card: told, and linked as the bot does."""
    mask = accounts.name_mask(screen) if screen is not None else None
    ids = profiles.supercell_ids
    name, made = accounts.for_card(profiles, Config(), mask, ids.get(key), card,
                                   lambda m: card if text is None else text, key=key, **kw)
    if name:
        ids.link(key, name)
    return name, made


# ---- one account, one profile


@pytest.mark.parametrize("screen", [dim("Chief", 0.82), dim("Chief", 0.79), snowy("Chief"), bold("Chief")],
                         ids=["half faded", "more faded", "snow beside it", "thicker"])
def test_a_name_drawn_differently_but_read_the_same_is_the_same_account(profiles, screen):
    assert told(profiles, village("Chief"), "Chief") == ("Chief", True)
    assert told(profiles, screen, "Chief") == ("Chief", False)
    assert profiles.names() == ["Chief"]


def test_a_profile_made_from_a_half_faded_name_is_found_once_it_shows_whole(profiles):
    assert told(profiles, dim("Chief", 0.79), "Chief") == ("Chief", True)
    for seed in range(3):
        assert told(profiles, village("Chief", seed), "Chief") == ("Chief", False)


def test_a_profile_made_by_its_card_alone_is_found_by_its_name_later(profiles):
    assert by_card(profiles, None, "Chief", "chiefid") == ("Chief", True)  # (the name couldn't be seen then)
    assert told(profiles, village("Chief"), "Chief") == ("Chief", False)
    assert profiles.mask("Chief") is not None  # (known by its picture from now on)


def test_a_supercell_id_read_a_letter_short_makes_no_second_profile(profiles):
    assert by_card(profiles, None, "Chief", "sunnypineappie") == ("Chief", True)
    assert by_card(profiles, None, "Chief", "sunnypinappie") == ("Chief", False)  # a letter missed
    assert by_card(profiles, dim("Chief", 0.79), "Chief", "sunny") == ("Chief", False)  # read in part
    assert profiles.names() == ["Chief"]


def test_a_card_whose_name_reads_with_letters_mixed_up_is_the_same_account(profiles):
    assert told(profiles, village("Alli"), "Alli") == ("Alli", True)
    assert by_card(profiles, dim("Alli", 0.82), "AIli", "alliid", text="Alli") == ("Alli", False)


def test_a_linked_account_seen_another_way_is_learnt(profiles):
    """The card says who it is; the name as drawn this time is kept, so the
    next start knows it without a card."""
    assert by_card(profiles, village("Chief"), "Chief", "chiefid") == ("Chief", True)
    assert by_card(profiles, dim("Chief", 0.79), "Chief", "chiefid") == ("Chief", False)
    assert told(profiles, dim("Chief", 0.79, 2), "") == ("Chief", False)  # (not even read)
    assert told(profiles, village("Chief", 3), "") == ("Chief", False)  # (the first picture still counts)
    profiles.rename("Chief", "Main")
    assert told(profiles, dim("Chief", 0.79, 2), "") == ("Main", False)
    profiles.delete("Main")
    assert [p.name for p in profiles.folder.iterdir() if p.suffix == ".png"] == []


def test_a_renamed_profile_is_still_found_by_the_accounts_name(profiles):
    told(profiles, village("Chief"), "Chief")
    profiles.rename("Chief", "Main")
    assert told(profiles, dim("Chief", 0.79), "Chief") == ("Main", False)
    profiles.delete("Main")
    assert told(profiles, dim("Chief", 0.79), "Chief") == ("Chief", True)  # (gone with it)


@pytest.mark.parametrize("name, file", [("Ava. .", "Ava"), ("A?v:a", "Ava"), ("con", "con_"), ("NUL", "NUL_"),
                                        ("Com1.x", "Com1_.x")])
def test_a_name_windows_cant_use_finds_its_profile_again(profiles, name, file):
    assert told(profiles, village("Kit"), name) == (file, True)
    assert profiles.path(file).is_file() and profiles.names() == [file]
    assert told(profiles, dim("Kit", 0.79), name) == (file, False)


# ---- two accounts stay two


@pytest.mark.parametrize("a, b", [("Max007", "Max008"), ("Ava 1.0", "Ava 2.0"), ("Ava 1.0", "Ava 10"),
                                  ("MaxO1", "Max01"), ("Ava", "Avab"), ("Kit", "Kit 2")])
def test_names_nearly_alike_are_two_accounts(profiles, a, b):
    assert told(profiles, village(a), a) == (a, True)
    assert told(profiles, village(b), b) == (b, True)
    for seed in (4, 5):
        assert told(profiles, village(a, seed), a) == (a, False)
        assert told(profiles, village(b, seed), b) == (b, False)


def test_two_accounts_with_the_very_same_name_are_told_by_their_supercell_ids(profiles):
    assert by_card(profiles, village("Ava"), "Ava", "avaone") == ("Ava", True)
    second, made = by_card(profiles, village("Ava", 2), "Ava", "maxtwo")
    assert made and second == "Ava 2"
    for seed in (3, 4):
        assert by_card(profiles, village("Ava", seed), "Ava", "avaone") == ("Ava", False)
        assert by_card(profiles, village("Ava", seed), "Ava", "maxtwo") == ("Ava 2", False)
    # Without a card: the one this farm played last, never a guess between the two.
    config = Config()
    config.profiles.active = "Ava 2"
    assert told(profiles, village("Ava", 5), "Ava", config) == ("Ava 2", False)
    config.profiles.active = "Kit"
    assert told(profiles, village("Ava", 5), "Ava", config) == (None, False)


def test_supercell_ids_nearly_alike_seen_side_by_side_are_two(profiles):
    assert by_card(profiles, village("Ava"), "Ava", "sunnyfox") == ("Ava", True)
    name, made = by_card(profiles, village("Ava", 2), "Ava", "sunnyfo", beside=("sunnyfox",))
    assert made and name == "Ava 2"


def test_a_switch_that_didnt_happen_makes_no_profile(profiles):
    """Kit's card was tapped, but the village still showing is Ava's."""
    by_card(profiles, village("Ava"), "Ava", "avaone")
    assert accounts.for_card(profiles, Config(), accounts.name_mask(village("Ava", 2)), None, "Kit",
                             lambda m: "Ava", key="kitone") == ("Ava", False)
    assert profiles.names() == ["Ava"]


def test_keys_and_names_compared_as_ocr_misreads_them():
    alike = identity.keys_alike
    assert alike("sunnypineappie", "sunnypineappie") and alike("sunnyfox", "sunnyfo") and alike("5unnyfox", "sunnyfox")
    assert alike("sunny", "sunnypineappie") and alike("pineappie", "sunnypineappie")
    for a, b in (("oo2kitbox", "oo3kitbox"), ("kitboxi", "kitboxii"), ("kitboxi", "kitboxio"), ("kitbox2", "kitbox"),
                 ("kit", "kitboxmain"), ("", ""), ("avaone", "maxtwo"), ("kitbox5", "kitbox8")):
        assert not alike(a, b), (a, b)
    names = identity.names_alike
    assert names("Ava 1", "ava1") == identity.SAME and names("Ava 1.0", "Ava 10") == identity.MARKS
    assert names("AvaI", "Aval") == identity.LOOKS
    assert names("Ava 1", "Ava 2") == names("", "") == names("...", "!!") == identity.OTHER


# ---- copies already there


def test_copies_already_made_are_kept_and_the_one_used_last_goes_on(profiles):
    mask = accounts.name_mask(village("Chief"))
    for i, name in enumerate(("Chief", "Chief 2", "Chief 3")):
        profiles.create(name, Config(), mask)
        os.utime(profiles.path(name), (1000 + (i == 1) * 500,) * 2)
    assert told(profiles, village("Chief", 2), "Chief") == ("Chief 2", False)  # (played last)
    config = Config()
    config.profiles.active = "Chief 3"
    assert told(profiles, village("Chief", 2), "Chief", config) == ("Chief 3", False)  # (this farm's)
    assert by_card(profiles, village("Chief", 2), "Chief", "chiefid") == ("Chief 2", False)
    os.utime(profiles.path("Chief"), (9000, 9000))
    assert by_card(profiles, village("Chief", 2), "Chief", "chiefid") == ("Chief 2", False)  # (its card says so)
    assert profiles.names() == ["Chief", "Chief 2", "Chief 3"]  # nothing deleted
    assert profiles.copies("Chief 2") == ["Chief", "Chief 3"]


def test_accounts_known_apart_are_not_called_copies(profiles):
    by_card(profiles, village("Ava"), "Ava", "avaone")
    by_card(profiles, village("Ava", 2), "Ava", "maxtwo")
    assert profiles.copies("Ava") == []
    told(profiles, village("Kit 1"), "Kit 1")
    told(profiles, village("Kit 2"), "Kit 2")
    assert profiles.copies("Kit 1") == []


# ---- not told: nothing made, nothing used, one line said


def test_a_profile_made_by_hand_with_the_accounts_name_tells_it(profiles):
    """What the message says to do (friendly.RULES, UnknownAccount)."""
    told(profiles, village("Kitten"), "Kitten")
    assert told(profiles, snowy("Kitten"), "Kit.ten") == (None, False)
    profiles.create("Kit.ten", Config())
    assert told(profiles, snowy("Kitten"), "Kit.ten") == ("Kit.ten", False)


def test_a_name_not_told_says_what_was_read_and_which_profiles_it_was_near(profiles, caplog):
    from farmbot import logshare

    told(profiles, village("Kitten"), "Kitten")
    caplog.set_level("INFO")
    # The picture is Kitten's with something beside it, but it reads as another name nearly alike.
    assert told(profiles, snowy("Kitten"), "Kit.ten") == (None, False)
    said = [r.getMessage() for r in caplog.records if "not told" in r.getMessage()]
    assert len(said) == 1 and '"Kit.ten"' in said[0] and '"Kitten"' in said[0]
    assert "Kit" not in logshare.scrub(said[0], words=[])  # (no names in a log that's shared)


def _bot(make_game, monkeypatch, tmp_path, start, cards, screens_of=None):
    """A bot over real profiles: ``cards`` is the game's list (village name,
    Supercell ID); each tap puts that village in the game."""
    from farmbot.bot import Bot

    playing = {"at": start}
    draw = screens_of or {}
    game, device = make_game(lambda d: draw.get(playing["at"], lambda: village(cards[playing["at"]][0]))())
    cfg, profiles = Config(), accounts.Profiles(tmp_path / "profiles")

    def on_account(mask, picture=None, card=None, create=True):
        namer = lambda m: cards[playing["at"]][0]  # noqa: E731
        if card is not None:
            name = accounts.for_card(profiles, cfg, mask, card[0], card[1], namer, card[2], *card[3:])[0]
        else:
            name = accounts.for_account(profiles, cfg, mask, namer, create)[0]
        if name:
            cfg.profiles.active = name
        return name

    monkeypatch.setattr(instances, "switching", lambda root=None: True)
    monkeypatch.setattr(instances, "accounts_playing", {})
    monkeypatch.setattr(instances, "account_taken", lambda name: False)
    monkeypatch.setattr(instances, "claim_account", lambda name: None)
    bot = Bot(game, cfg, on_account=on_account, supercell_ids=profiles.supercell_ids)
    monkeypatch.setattr(screens, "settle", lambda g, steps=None: screens.Screen.HOME)
    monkeypatch.setattr(bot.notifier, "send", lambda *a, **k: None)
    tapped = []

    def switch(g, avoid, seen=None):
        shown = [Card(555, 156 + 160 * i, 597, 143, (key, name, "Town Hall: 12"),
                      beside=tuple(switch_account.same_key(k) for _, k in cards if k != key))
                 for i, (name, key) in enumerate(cards)]
        if seen is not None:
            seen.extend(shown)
        for i, card in enumerate(shown):
            if not avoid(card):
                tapped.append(i)
                playing["at"] = i
                return card
        return None

    monkeypatch.setattr(switch_account, "switch", switch)
    game.refresh()
    return bot, profiles, playing, tapped


def test_a_switch_onto_a_half_faded_name_waits_for_it(make_game, monkeypatch, tmp_path):
    looks = iter([0.79, 0.85, 0.92])  # the first looks after the switch: still fading in
    bot, profiles, playing, _ = _bot(make_game, monkeypatch, tmp_path, 0, [("Ava", "avaone"), ("Chief", "chiefone")],
                                        {1: lambda: dim("Chief", next(looks, 1.0))})
    bot.check_account()
    assert bot._switch_when_full() and bot._account == "Chief"
    assert accounts.likeness(profiles.mask("Chief"), accounts.name_mask(village("Chief", 3))) >= accounts.SAME


def test_two_accounts_with_one_name_both_get_farmed(make_game, monkeypatch, tmp_path):
    """The bot took the second one for the first, back again, and never farmed it."""
    bot, profiles, playing, tapped = _bot(make_game, monkeypatch, tmp_path, 0,
                                             [("Kit", "kitone"), ("Ava", "avaone"), ("Ava", "maxtwo")])
    bot.check_account()
    assert bot._switch_when_full() and bot._account == "Ava"
    assert bot._switch_when_full() and bot._account == "Ava 2"
    assert tapped == [1, 2] and bot._full_accounts == {"Kit", "Ava"}


def test_an_account_not_told_is_not_farmed_with_the_last_ones_settings(make_game, monkeypatch, tmp_path):
    from farmbot.bot import UnknownAccount

    cards = [("Ava", "avaone"), ("Kitten", "kitone")]
    bot, profiles, playing, tapped = _bot(make_game, monkeypatch, tmp_path, 0, cards,
                                                {1: lambda: snowy("Kitten")})
    profiles.create("Kit.ten", Config(), accounts.name_mask(village("Kitten")))
    bot.check_account()
    monkeypatch.setattr(accounts, "for_card", lambda *a, **k: (None, False))  # (can't be told by its card)
    # Its storages aren't known to be full: it's left, and the game goes back to Ava.
    assert not bot._switch_when_full() and tapped[:1] == [1]
    assert playing["at"] == 0 and bot._account == "Ava" and not bot._account_unsure
    # With no way back, it isn't played: the farm stops, saying why.
    playing["at"], bot._account_unsure = 1, True
    bot.game.refresh()
    with pytest.raises(UnknownAccount, match="can't tell"):
        bot.check_account()
    assert bot._account == "Ava" and "Kitten" not in profiles.names()


def test_every_n_attacks_goes_on_past_an_account_not_told(make_game, monkeypatch, tmp_path):
    cards = [("Ava", "avaone"), ("Kitten", "kitone"), ("Max", "maxone")]
    bot, profiles, playing, tapped = _bot(make_game, monkeypatch, tmp_path, 0, cards)
    bot.check_account()
    real = accounts.for_card
    monkeypatch.setattr(accounts, "for_card", lambda *a, **k: (None, False) if a[4] == "Kitten" else real(*a, **k))
    monkeypatch.setattr(instances, "switch_every", lambda: 2)
    monkeypatch.setattr(instances, "switch_every_builder", lambda: 0)
    bot._switch_accounts = 3
    bot._start_turn()
    bot.attacks = 2
    assert bot._switch_after_attacks() and bot._account == "Max" and tapped == [1, 2]


def test_a_copys_card_leads_back_to_the_account_in_play(make_game, monkeypatch, tmp_path):
    """Its card loads "Ava 2", a copy made for it earlier: still Ava, full, and not farmed again as the copy."""
    bot, profiles, _, _ = _bot(make_game, monkeypatch, tmp_path, 0, [("Ava", "avaone")])
    mask = accounts.name_mask(village("Ava"))
    profiles.create("Ava", Config(), mask)
    profiles.create("Ava 2", Config(), mask)
    os.utime(profiles.path("Ava 2"), (1000, 1000))
    profiles.supercell_ids.link("avaone", "Ava 2")
    bot.check_account()
    assert bot._account == "Ava" and not bot._switch_when_full() and bot._account == "Ava"


def test_a_card_never_teaches_a_profile_another_accounts_name(profiles):
    """The last village still shows when Kit's card is looked at: not kept as Kit's name."""
    by_card(profiles, village("Kit"), "Kit", "kitone")
    told(profiles, village("Chief"), "Chief")
    by_card(profiles, dim("Chief", 0.79), "Kit", "kitone", text="Chief")
    assert len(profiles.pictures("Kit")) == 1


def test_a_switch_list_card_knows_the_ones_beside_it_and_a_split_supercell_id(monkeypatch):
    boxes = [(555, 156, 597, 143), (555, 333, 597, 143)]
    lines = [(820, 180, 90, 26, "Fox"), (700, 184, 100, 26, "Sunny"), (750, 220, 33, 18, "Ava"),
             (700, 260, 140, 16, "Town Hall: 12"), (700, 360, 300, 26, "QuietRiver"), (750, 400, 45, 18, "Max"),
             (700, 438, 140, 16, "Town Hall: 15")]
    assert [c.key for c in switch_account.cards_in(boxes, lines)] == ["sunnyfox", "quietriver"]

    class Shown:
        def refresh(self):
            return np.full((920, 1177, 3), 255, np.uint8)

    monkeypatch.setattr(switch_account, "card_boxes", lambda screen: boxes)
    monkeypatch.setattr(accounts, "read_lines", lambda picture, zoom: [(x - 555, *rest) for x, *rest in lines])
    assert [c.beside for c in switch_account.read_cards(Shown())] == [("quietriver",), ("sunnyfox",)]
