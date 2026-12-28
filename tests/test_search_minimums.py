"""The search's loot minimums, and the bases whose loot can't be read."""

import json

from farmbot import playmodes, sharing
from farmbot.config import Config, SearchConfig, load_config
from farmbot.tasks import search
from farmbot.tasks.search import Loot, is_worth_attacking


def test_any_one_enough_a_minimum_of_0_isnt_one():
    any_one = SearchConfig(min_gold=1_200_000, min_elixir=1_200_000, min_dark=0, match_any=True)
    assert not is_worth_attacking(Loot(9, 9, 9), any_one)
    assert is_worth_attacking(Loot(1_200_000, 0, 0), any_one)


def test_settings_that_still_have_gold_and_elixir_added_up_open_without_it(tmp_path):
    """It was in the versions between 1.15.0 and 1.16.0: files, modes and share codes may name it."""
    path = tmp_path / "farmbot.toml"
    path.write_text("[search]\nmin_gold = 700000\nmin_gold_elixir = 2000000\n", encoding="utf-8")
    assert load_config(path).search.min_gold == 700_000
    mode = playmodes.starting(Config())["Farm"]
    mode["search"].update(min_gold=600_000, min_gold_elixir=2_000_000)
    saved = tmp_path / "Ava.modes.json"
    saved.write_text(json.dumps({"active": "Farm", "modes": {"Farm": mode}, "given": []}), encoding="utf-8")
    store = playmodes.load(saved)
    assert store.whole and playmodes.apply(Config(), store.modes["Farm"]).search.min_gold == 600_000
    code = sharing.Shared("all", "", {"search": {"min_gold": 800_000, "min_gold_elixir": 1_000_000}})
    assert sharing.applied(Config(), code).search.min_gold == 800_000


def test_the_log_names_a_full_storage_instead_of_a_huge_minimum():
    from farmbot.tasks.search import NEVER, asked

    said = asked(SearchConfig(min_gold=360_000, min_elixir=NEVER * 9 // 10, min_dark=4500))
    assert said == "gold 360,000, elixir not looked for, dark 4,500"


# -- bases whose loot can't be read --------------------------------------------------
def _unreadable(make_game, tmp_path, monkeypatch, bases):
    from test_flow import NEXT_AT, blank_screen, draw_button, next_presses, scout_screen

    def screens(device):
        loot = bases[min(next_presses(device), len(bases) - 1)]
        if loot is not None:
            return scout_screen(loot)
        screen = blank_screen()
        draw_button(screen, "buttons/next", *NEXT_AT)
        return screen

    monkeypatch.setattr(search, "UNREAD_SCREENS", tmp_path / "unread")
    return make_game(screens)[0]


def test_a_base_whose_loot_cant_be_read_is_kept_to_look_at(make_game, tmp_path, monkeypatch):
    good = (450_000, 380_000, 2_000)
    game = _unreadable(make_game, tmp_path, monkeypatch, [good])
    search.search(game, Config().search, Config().regions)
    assert not (tmp_path / "unread").exists()  # (read: nothing kept)
    game = _unreadable(make_game, tmp_path, monkeypatch, [None, good])
    assert search.search(game, Config().search, Config().regions).gold == 450_000
    assert len(list((tmp_path / "unread").glob("*.png"))) == 1


def test_only_the_last_few_unread_bases_are_kept(make_game, tmp_path, monkeypatch):
    from farmbot.tasks.village import SCREENS_KEPT

    folder = tmp_path / "unread"
    folder.mkdir()
    for n in range(SCREENS_KEPT):
        (folder / f"20260101-0000{n:02d}.png").write_bytes(b"old")
    game = _unreadable(make_game, tmp_path, monkeypatch, [None, (450_000, 380_000, 2_000)])
    search.search(game, Config().search, Config().regions)
    kept = sorted(p.name for p in folder.glob("*.png"))
    assert len(kept) == SCREENS_KEPT and "20260101-000000.png" not in kept
