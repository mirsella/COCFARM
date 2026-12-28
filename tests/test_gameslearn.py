"""What Clan Games challenges really took (farmbot/gameslearn.py), and how it picks the next one."""

import json
from datetime import datetime, timezone

import numpy as np
import pytest

from farmbot import gameslearn
from farmbot.gameslearn import DONE, STUCK, TIMED_OUT, TRASHED, Learned
from farmbot.game import T
from farmbot.tasks import clan_games

from conftest import fixture

ART = np.zeros((4, 4, 3), np.uint8)
NOW = 1_800_000_000.0
DAY = 86400


def tile(name, kind, points=200, text="Earn 3 stars"):
    return clan_games.Tile((0, 0), points, ART, name=name, text=text, kind=kind)


def row(key, result=DONE, minutes=10.0, town_hall=15, need=None, **more):
    return {"key": key, "result": result, "minutes": minutes, "town_hall": town_hall, "need": need, **more}


def learned(tmp_path, *rows, now=lambda: NOW):
    book = Learned(tmp_path / gameslearn.FILE, now=now)
    for r in rows:
        book.add(r)
    return book


# -- the file ----------------------------------------------------------------------
def test_results_survive_a_restart_and_a_new_month(tmp_path):
    learned(tmp_path, *[row("gold grab", minutes=6)] * 3)
    later = Learned(tmp_path / gameslearn.FILE, now=lambda: NOW + 31 * DAY)  # (a new run, next month's games)
    assert len(later.of("gold grab", 15)) == 3
    assert later.minutes("gold grab", 15, None, 30)[0] < 30


def test_a_missing_file_only_means_nothing_is_known(tmp_path):
    book = Learned(tmp_path / "nowhere" / gameslearn.FILE)
    assert book.rows == [] and book.minutes("gold grab", 15, None, 7) == (7, 0.0) and book.odds("gold grab", 15) == 1
    book.add(row("gold grab"))  # (its folder is made)
    assert len(Learned(book.path).rows) == 1


@pytest.mark.parametrize("junk", [b"", b"\x00\xff\xfe garbage", b"[1, 2]\n3\nnull\n", b'{"key": 5, "result": "done"}\n'])
def test_a_broken_file_is_read_around_and_still_added_to(tmp_path, junk):
    path = tmp_path / gameslearn.FILE
    good = json.dumps(row("gold grab")).encode()
    path.write_bytes(good + b"\n" + junk + b"\n" + good[:20])  # (cut off mid-line by a crash)
    book = Learned(path)
    assert len(book.rows) == 1
    book.add(row("star collector"))
    assert [r["key"] for r in Learned(path).rows] == ["gold grab", "star collector"]


def test_a_file_that_cant_be_written_never_stops_the_farm(tmp_path):
    path = tmp_path / gameslearn.FILE
    path.mkdir()  # (a folder in its place)
    book = Learned(path)
    book.add(row("gold grab"))
    assert len(book.rows) == 1  # known for this run at least


def test_odd_values_in_a_row_are_left_out(tmp_path):
    book = learned(tmp_path, row("gold grab", minutes="long"), row("gold grab", minutes=None), row("gold grab", minutes=-3))
    assert book.minutes("gold grab", 15, 5, 7) == (7, 0.0)


def test_two_farms_share_the_file(tmp_path):
    one, two = learned(tmp_path), learned(tmp_path)
    one.add(row("gold grab"))
    two.add(row("star collector"))
    one.refresh()
    assert [r["key"] for r in one.rows] == ["gold grab", "star collector"]


def test_every_farm_uses_the_main_folders_file(tmp_path):
    assert gameslearn.path_for(tmp_path) == tmp_path / gameslearn.FILE
    assert gameslearn.path_for(tmp_path / "instances" / "2") == tmp_path / gameslearn.FILE
    assert gameslearn.path_for(None) is None


def test_an_update_keeps_what_was_learned():
    from farmbot import update

    assert {gameslearn.FILE, gameslearn.UNKNOWN} <= set(update.KEEP)


# -- the ranking -------------------------------------------------------------------
def test_the_guess_stands_until_three_results_then_blends(tmp_path):
    book = learned(tmp_path, row("gold grab", minutes=40), row("gold grab", minutes=40))
    assert book.minutes("gold grab", 15, None, 10) == (10, 0.0)
    book.add(row("gold grab", minutes=40))
    three, known = book.minutes("gold grab", 15, None, 10)
    assert 10 < three < 40 and 0 < known < 1
    for _ in range(6):
        book.add(row("gold grab", minutes=40))
    assert three < book.minutes("gold grab", 15, None, 10)[0] < 40


def test_town_halls_are_kept_apart(tmp_path):
    book = learned(tmp_path, *[row("gold grab", minutes=40, town_hall=9)] * 3)
    assert book.minutes("gold grab", 15, None, 10) == (10, 0.0)
    assert book.minutes("gold grab", 9, None, 10)[0] > 10


def test_twice_the_amount_takes_twice_as_long(tmp_path):
    book = learned(tmp_path, *[row("gold grab", minutes=10, need=400_000)] * 3)
    small, big = (book.minutes("gold grab", 15, need, 10)[0] for need in (400_000, 800_000))
    assert small == pytest.approx(10) and big > 13


def test_what_was_learned_changes_the_pick(tmp_path):
    quick, slow = tile("Star Collector", "stars"), tile("Gold Grab", "loot", text="Loot 400000 total Gold")
    memory = clan_games.Memory(learned=learned(tmp_path), town_hall=15)
    assert clan_games.per_minute(slow, memory) > clan_games.per_minute(quick, memory)  # (as guessed)
    for _ in range(4):
        memory.learned.add(row("gold grab", minutes=60))
        memory.learned.add(row("star collector", minutes=4))
    assert clan_games.per_minute(slow, memory) < clan_games.per_minute(quick, memory)


def test_failures_rank_lower_but_never_ban(tmp_path):
    clock = [NOW]
    book = learned(tmp_path, now=lambda: clock[0])
    book.add(row("speedy stars", STUCK))
    once = book.odds("speedy stars", 15)
    assert 0.6 < once < 1  # one bad run
    for _ in range(30):
        book.add(row("speedy stars", TIMED_OUT))
    assert book.odds("speedy stars", 15) == gameslearn.LEAST_ODDS > 0
    clock[0] += 20 * DAY
    assert book.odds("speedy stars", 15) > 0.9  # old failures fade: it's tried again
    assert learned(tmp_path / "b", row("gold grab", TRASHED)).odds("gold grab", 15) == 1  # (not its fault)


def test_ones_never_played_can_be_tried_first(tmp_path):
    memory = clan_games.Memory(learned=learned(tmp_path, row("star collector", minutes=6)), town_hall=15, explore=2.0)
    known, new = tile("Star Collector", "stars"), tile("Speedy Stars", "stars")
    memory.explore = 1.0
    plain = clan_games.per_minute(new, memory)
    memory.explore = 2.0
    assert clan_games.per_minute(new, memory) == pytest.approx(2 * plain)
    before = clan_games.per_minute(known, memory)
    memory.explore = 1.0
    assert clan_games.per_minute(known, memory) == before


# -- a challenge's row -------------------------------------------------------------
def test_an_attempt_is_timed_over_a_restart_without_its_breaks(tmp_path):
    clock = [NOW]
    ends = datetime(2026, 12, 28, 8, tzinfo=timezone.utc)
    book = learned(tmp_path, now=lambda: clock[0])
    memory = clan_games.Memory(learned=book, town_hall=15, army_name="Dragons", score=500, now=lambda: clock[0])
    memory.new_going(("Gold Grab", "loot"), 150)
    memory.began(tile("Gold Qab", "loot", 150, "Loot 400000 total Gold"))
    clock[0] += 240
    memory.battle()
    memory.save(tmp_path / "Ava.clan_games.json", ends)
    again = clan_games.Memory.load(tmp_path / "Ava.clan_games.json", ends)
    again.learned, again.now = book, memory.now
    clock[0] += 5 * 3600  # (the farm was stopped: 10 minutes of it count at most)
    again.battle()
    clock[0] += 60
    again.ended(DONE)
    (kept,) = Learned(book.path).rows
    assert kept["key"] == "gold grab" and kept["battles"] == 2 and kept["minutes"] == 15.0  # 4 + 10 + 1
    assert (kept["points"], kept["need"], kept["town_hall"], kept["army"], kept["result"]) == (150, 400000, 15, "Dragons", DONE)
    assert again.attempt is None


def test_a_challenge_gone_with_no_new_points_timed_out(tmp_path):
    for score, said, result in ((500, False, TIMED_OUT), (650, False, DONE), (500, True, DONE), (None, False, DONE)):
        book = learned(tmp_path / f"{score}{said}")
        memory = clan_games.Memory(learned=book, score=500)
        memory.new_going(("Gold Grab", "loot"), 150)
        memory.began(tile("Gold Grab", "loot"))
        memory.completed = said
        clan_games._over(memory, None if score is None else (score, 10000))
        assert book.rows[-1]["result"] == result and memory.going is None


def test_an_unknown_challenge_is_kept_once(tmp_path):
    book = learned(tmp_path)
    art = np.full((40, 40, 3), 90, np.uint8)
    book.keep_unknown("Mystery: Move?", "Do the thing", 250, art)
    book.keep_unknown("Mystery: Move?", "Do the thing", 250, art)
    folder = tmp_path / gameslearn.UNKNOWN
    assert sorted(p.name for p in folder.iterdir()) == ["mystery_move_250.json", "mystery_move_250.png"]
    assert json.loads((folder / "mystery_move_250.json").read_text("utf-8"))["text"] == "Do the thing"


# -- telling them apart ------------------------------------------------------------
@pytest.mark.parametrize("name, text, key, kind, need, builder", [  # as read live on 23 December
    ("Gold Qab", "Loot 400000 botal Gold Prorn Mdbiplayer", "gold grab", "loot", 400000, False),
    ("Gold CHaIIeNge", "ab loasb 200000 Gdd From a single Battle.", "gold challenge", "loot", 200000, False),
    ("ElixiR CHaIIeNge", "Loot at lea 200000 EExir From a Wltiplayor Battie.", "elixir challenge", "loot", 200000, False),
    ("Speedy StaRs", "Cdiect 3 x Sbars Frun Stars in First; GO secorxis", "speedy stars", "stars", 3, False),
    ("SuddeN Stans", "3 x Sbars from Only Sts in the First GO secmds cmlrt.", "sudden stars", "builder", 3, True),
    ("Builden Battle DestRuct0R", "G*hor 400% From Bu&r RaU;Ies.", "builder battle destructor", "builder", 400, True),
    ("CRUSHiNg tye CRUSHeRS", "Ax Cru+ta Builder Battles.", "crushing the crushers", "builder", 4, True),
    ("Bombs Away!", "thstroy 2x Air in Builder", "bombs away", "builder", 2, True),
    ("UNguaRdiNg tHe Posts", "Destroy 2x Guard Post in Babbles.", "unguarding the posts", "builder", 2, True),
    ("BReakiN9 Glass", "mstroy 2x Sbar in Buihcy", "breaking glass", "builder", 2, True),
    ("FiRe All BaRReIs!", "Destroy 2K Mulbi Mortar in Battles.", "fire all barrels", "builder", 2, True),
    ("HeR0 Level HuNteR", "Knock out 100 levels worut of Heroes in", "hero level hunter", "destroy", 100, False),
    ("QueeN Level HuNteR", "Knock IO lovds worth 09 Queen in Multiplayer B*ties.", "queen level hunter", "destroy", 10,
     False),
    ("M0RtaR MauliNg", "Destroy 15x in", "mortar mauling", "destroy", 15, False),
    ("DestR0Y Bomb ToweRs", "2x Bornb Tower in Wlbiplayor", "destroy bomb towers", "destroy", 2, False),
    ("DestR0Y INfeRNO ToweRs", "Destroy 12x hferno Tower in", "destroy inferno towers", "destroy", 12, False),
    ("Gold Stonage Raid", "Gx Gold Storage Wltiplayor", "gold storage raid", "destroy", 6, False),
    ("Lond of DestRucti0N", "a 300% desbmction From Bties.", "lord of destruction", "destroy", 300, False),
    ("DestR0Y AiR SweepeRs", "2x Air in MUbiplayer", "destroy air sweepers", "destroy", 2, False),
    ("BuildeR BasHeR", "thsbroy Tx Hubs in Mdbiplay", "builder basher", "destroy", 7, False),
    ("QueeN SupReme", "Eun a sbar in 3K rndtVlayor btbs using", "queen supreme", "unit", 3, False),
    ("BuildiNg Bneakdow", "150K Eilildtngs in Battles.", "building breakdown", "destroy", 150, False),
    ("ElixiR Pump EliMiNati0N", "Destroy 5x Elixir Collector", "elixir pump elimination", "destroy", 5, False),
])
def test_decembers_challenges_are_told(name, text, key, kind, need, builder):
    assert clan_games.key_of(name) == key
    assert clan_games.classify(name, text, None, builder) == kind
    assert clan_games.need_of(text) == need
    assert clan_games.single(name, text) == (key in ("gold challenge", "elixir challenge"))
    if key != "gold challenge":
        assert clan_games.battles_for(tile(name, kind, text=text)) <= 6


def test_loot_in_the_hundred_thousands_reads_as_progress():
    assert clan_games._fraction(["250,000/500,000"]) == (250000, 500000)


@pytest.mark.parametrize("shot, need", [("gold_challenge", 200000), ("elixir_pump", 5), ("speedy_stars", 3),
                                        ("building_breakdown", 150)])
def test_a_number_that_didnt_read_is_looked_at_again(monkeypatch, shot, need):
    from conftest import REPO_TEMPLATES
    from farmbot.vision import TemplateLibrary, Vision

    redact = pytest.importorskip("farmbot.redact")
    screen = fixture(f"clan_games/bob_{shot}.webp")
    if not redact.read_text(np.full((40, 200, 3), 255, np.uint8), 2.0) and redact.read_text(screen, 1.0) is None:
        pytest.skip("no OCR here")
    button = Vision(TemplateLibrary(REPO_TEMPLATES), default_threshold=0.85).find(screen, T.CG_START)
    monkeypatch.setattr(clan_games, "_open_tile", lambda game, t: button)
    monkeypatch.setattr(clan_games, "_where_now", lambda game, t: t)  # (its window alone: there is no board)
    t = clan_games.Tile((0, 0), 150, ART)
    clan_games.tell(type("Game", (), {"screen": screen})(), t, None)
    assert t.kind and clan_games.need_of(t.text) == need


def test_the_town_hall_comes_from_the_kept_village(make_game, monkeypatch):
    from types import SimpleNamespace

    from farmbot import townhall
    from test_clan_games import _games_bot

    bot, _, _ = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    monkeypatch.setattr(townhall, "load", lambda path: SimpleNamespace(town_hall=13))
    memory = clan_games.Memory(learned=Learned())
    memory.began(tile("Gold Grab", "loot"))
    bot._games_player(memory)  # (reading the village is off: none this session)
    memory.ended(DONE)
    assert memory.learned.rows[0]["town_hall"] == 13 and memory.learned.rows[0]["army"] == "as set in the game"
    bot.village = SimpleNamespace(town_hall=14)
    bot._games_player(memory)
    assert memory.town_hall == 14
    bot.config.attack.army = [{"id": 4000008, "count": 10}, {"id": 26000002, "count": 3}]
    bot._games_player(memory)
    assert memory.army_name == "4000008x10, 26000002x3"


def test_a_name_the_bot_doesnt_know_is_learned_as_one(tmp_path):
    """It reads a little differently each time: still the same challenge."""
    book = learned(tmp_path, row("wizard wallop wham"))
    assert clan_games.key_of("WizaRd WaIIop WHaN", book) == "wizard wallop wham"
    assert clan_games.key_of("Something Else", book) == "something else"
    assert clan_games.key_of("FiRe All BaRReIs!") == "fire all barrels"  # read live


def test_short_progress_reads_by_its_digits(monkeypatch):
    """"1/2" is too short for the OCR (23 December); "Completed!" isn't a number."""
    from conftest import REPO_TEMPLATES
    from farmbot.vision import TemplateLibrary, Vision

    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: [])
    vision = Vision(TemplateLibrary(REPO_TEMPLATES), default_threshold=0.85)

    def note(shot):
        screen = fixture(f"clan_games/{shot}.webp")
        title, (x, y, w, h) = vision.find(screen, T.CG_NOTE), clan_games.NOTE_BAR
        return screen[title.y + y:title.y + y + h, title.x + x:title.x + x + w]

    assert clan_games.note_says(note("bob_note_1_of_2"), vision) == (1, 2)
    assert clan_games.note_says(note("village_note_done"), vision) == ""  # (the OCR's to read)
    game = type("Game", (), {})
    for shot, score in (("board_gold_grab", (1900, 10000)), ("board_after_done", (1100, 10000)), ("bob_board", (0, 10000))):
        g = game()
        g.screen, g.vision = fixture(f"clan_games/{shot}.webp"), vision
        title = vision.find(g.screen, T.CG_TITLE)
        monkeypatch.setattr(clan_games, "_title", lambda g, title=title: title)
        assert clan_games.read_score(g) == score


def test_a_heros_challenge_is_taken_when_that_hero_fights(monkeypatch):
    champion = tile("ReigNiNg CyaMPiON", "unit", 500, "Eun a sbar in 3k rndtVlayor bths using")  # read live
    queen = tile("QueeNs GaMbit", "unit", 300, "Earn a star using the Archer Queen")
    stars = tile("Star Collector", "stars", 100)
    assert clan_games.hero_in(champion.name, champion.text) == "champion"
    assert clan_games.hero_in(queen.name, queen.text) == "queen"
    assert clan_games.hero_in("Battle Blimp Boogie", "Earn a star using a Battle Blimp") is None
    monkeypatch.setattr(clan_games, "tell", lambda *a: None)
    monkeypatch.setattr(clan_games, "_close_popup", lambda game: None)
    monkeypatch.setitem(clan_games._scroll, "page", 0)
    memory = clan_games.Memory()
    pick = lambda: clan_games._choose(None, [champion, queen, stars], True, memory, {})  # noqa: E731
    assert pick() is stars and clan_games.cant_do(queen, True, memory)  # (no battle seen yet)
    memory.heroes = ("king", "queen")
    assert pick() is queen and clan_games.cant_do(champion, True, memory)
    memory.heroes = ("champion", "king")
    assert pick() is champion


def test_the_battles_bar_tells_which_heroes_went_out():
    """Before they go out and after: their cards' art changes."""
    from types import SimpleNamespace

    from conftest import REPO_TEMPLATES
    from farmbot import armybar
    from test_walk import _bar
    from farmbot.tasks import attack
    from farmbot.vision import TemplateLibrary, Vision

    game = SimpleNamespace(vision=Vision(TemplateLibrary(REPO_TEMPLATES)), heroes_out=set(), note_wanted=False)
    for bar, wanted, told in (("bar_queen_bob", False, set()), ("bar_queen_bob", True, {"queen"}),
                              ("revive_heroes_lit_bob", True, {"queen", "warden", "champion", "king", "duke"})):
        game.screen, game.note_wanted = fixture(f"{bar}.webp"), wanted
        attack.note_heroes(game, armybar.find_cards(game.screen, _bar()))
        assert game.heroes_out == told


def test_the_heroes_are_kept_over_a_restart(tmp_path):
    ends = datetime(2026, 12, 28, 8, tzinfo=timezone.utc)
    clan_games.Memory(heroes=("king", "queen")).save(tmp_path / "Ava.clan_games.json", ends)
    assert clan_games.Memory.load(tmp_path / "Ava.clan_games.json", ends).heroes == ("king", "queen")


def test_results_kept_as_read_go_to_the_name_added_later(tmp_path):
    book = learned(tmp_path, row("breakin glass"), row("some new one"))  # (kept so before "Breaking Glass" was known)
    again = Learned(book.path, known=clan_games.known_name)
    assert [r["key"] for r in again.rows] == ["breaking glass", "some new one"]
    # (Destroy Bomb Towers was kept as the nearest name known then.)
    book = learned(tmp_path / "2", {**row("destroy tesla towers"), "name": "DestR0Y Bomb ToweRs"})
    assert Learned(book.path, known=clan_games.known_name).rows[0]["key"] == "destroy bomb towers"


@pytest.mark.parametrize("drawn_late", [True, False])
def test_a_challenge_not_seen_going_isnt_given_up_on(tmp_path, monkeypatch, drawn_late):
    """Just after a restart the board was looked at before it was drawn: "timed out" after 5 minutes (23 December)."""
    from types import SimpleNamespace

    from conftest import REPO_TEMPLATES
    from farmbot.vision import TemplateLibrary, Vision
    from test_clan_games import real_game

    vision = Vision(TemplateLibrary(REPO_TEMPLATES), default_threshold=0.85)
    monkeypatch.setattr(clan_games, "_ocr", lambda image, zoom: [])
    looks = [False, drawn_late]
    monkeypatch.setattr(clan_games, "going", lambda game: looks.pop(0) if looks else drawn_late)
    screen = fixture("clan_games/board_active.webp")  # (one going, the others grey)
    game, _ = real_game(vision, lambda d: screen)
    book = learned(tmp_path)
    memory = clan_games.Memory(learned=book, sure=True)
    memory.new_going(("Star Collector", "stars"), 100)
    memory.began(tile("Star Collector", "stars"))
    visit = clan_games.play(game, SimpleNamespace(trade_in=True), builder=False, memory=memory)
    assert visit.going and visit.name == "Star Collector" and not book.rows
    assert memory.going == ("Star Collector", "stars") and memory.attempt is not None
    assert visit.wait == (clan_games.LOOK_EVERY if drawn_late else clan_games.UNSURE_WAIT)


def test_a_going_challenge_read_differently_keeps_its_points(monkeypatch):
    monkeypatch.setattr(clan_games, "read_going", lambda game: ("Bombs Away!", "builder"))
    memory = clan_games.Memory(going=("B0Mbs Away!", "builder"), going_points=300, progress=1)  # (a restart: not sure)
    memory.began(tile("B0Mbs Away!", "builder", 300))
    clan_games._while_going(None, type("Cfg", (), {"stuck_after": "3", "trade_in": True})(), memory, (1, 2), None)
    assert memory.going_points == 300 and memory.sure and memory.attempt is not None
    monkeypatch.setattr(clan_games, "read_going", lambda game: ("Gold Grab", "loot"))
    memory.sure = False
    clan_games._while_going(None, type("Cfg", (), {"stuck_after": "3", "trade_in": True})(), memory, (1, 2), None)
    assert memory.going == ("Gold Grab", "loot") and memory.going_points is None and memory.attempt is None


def test_destruction_in_percent_is_told_whatever_its_name():
    assert clan_games.classify("Mystery", "Gather a total of 200% destruction from Multiplayer Battles.") == "destroy"
    assert clan_games.battles_for(tile("Mystery", "destroy", text="a total of 300% destruction")) == 4


def test_a_hero_is_told_by_the_name_when_the_sentence_doesnt_read():
    """Queen Supreme was skipped with the Queen in the army (23 December)."""
    assert clan_games.hero_in("QueeN SupReme", "Eun a sbar in 3K rndtVlayor btbs using") == "queen"
    assert clan_games.hero_in("Something", "Earn a star using the Barbarian King") == "king"
    assert clan_games.hero_in("Bad Weather Day", "Earn a star using Lightning") is None


def test_a_hero_missed_in_one_battle_is_still_known():
    memory = clan_games.Memory()
    memory.saw_heroes({"king", "queen"})
    memory.saw_heroes({"queen"})
    assert memory.heroes == ("king", "queen")
    memory.saw_heroes({"queen"})  # (twice without: the King isn't used any more)
    assert memory.heroes == ("queen",)


@pytest.mark.parametrize("lost, opens, started", [
    (0, "DestR0Y AiR SweepeRs", True), (1, "DestR0Y AiR SweepeRs", True), (9, "", False),
    (0, "Cold WeatHeR Day", False), (0, "", True)])
def test_only_the_challenge_chosen_is_started(monkeypatch, lost, opens, started):
    """A swipe back to the board's top was lost: the tap opened another challenge, and it was started."""
    from types import SimpleNamespace

    import numpy as np
    from farmbot.game import T

    rng = np.random.default_rng(1)
    sweepers, cold = (rng.integers(0, 255, (60, 60, 3), np.uint8) for _ in range(2))
    at = clan_games.Tile
    pages = {0: [at((1000, 280), 150, sweepers)], 1: [at((1000, 280), 150, cold)]}
    state = {"shown": 1, "lost": lost, "opened": []}

    def show(game, page):
        if clan_games._scroll["page"] != page:
            if state["lost"]:
                state["lost"] -= 1
            else:
                state["shown"] = page
        clan_games._scroll["page"] = page

    def reopen(game):
        state["shown"] = 1 if lost == 9 else 0  # (9: it's gone)
        clan_games._scroll["page"] = 0
        return True

    def open_tile(game, tile):
        state["opened"].append(pages[state["shown"]][0].art is sweepers)
        return SimpleNamespace(name=T.CG_START, point=(0, 0))

    monkeypatch.setitem(clan_games._scroll, "page", 1)
    monkeypatch.setattr(clan_games, "_show_page", show)
    monkeypatch.setattr(clan_games, "open_board", reopen)
    monkeypatch.setattr(clan_games, "close_board", lambda game: None)
    monkeypatch.setattr(clan_games, "_close_popup", lambda game: None)
    monkeypatch.setattr(clan_games, "read_tiles", lambda game, page=0: pages[state["shown"]])
    monkeypatch.setattr(clan_games, "_open_tile", open_tile)
    monkeypatch.setattr(clan_games, "read_popup", lambda *a: (opens, ""))
    monkeypatch.setattr(clan_games, "_green", lambda *a: True)
    taps = []
    game = SimpleNamespace(screen=None, tap_match=taps.append, wait_for=lambda *a, **k: True)
    chosen = at((1000, 280), 150, sweepers, name="DestR0Y AiR SweepeRs", kind="destroy")
    if lost == 9:
        pages[0] = pages[1]
    assert clan_games.start(game, chosen) is started and bool(taps) is started
    assert all(state["opened"])  # (never the other one's window)


def test_the_goal_is_seen_as_the_last_points_land(monkeypatch):
    """10,000 reached with Bombs Away!: the bot looked for a next challenge and fought on (23 December)."""
    from types import SimpleNamespace

    from farmbot.config import ClanGamesConfig

    scores = [(9450, 10000), (10000, 10000)]
    for name, value in (("ready", True), ("open_board", True), ("going", True), ("read_progress", (4, 4)),
                        ("close_board", None)):
        monkeypatch.setattr(clan_games, name, lambda *a, value=value, **k: value)
    monkeypatch.setattr(clan_games, "read_score", lambda game: scores.pop(0))
    monkeypatch.setattr(clan_games, "read_board", lambda game: pytest.fail("looked for another challenge"))
    game = SimpleNamespace(screen=None, wait=lambda *a, **k: None, find_all=lambda *a, **k: [])
    memory = clan_games.Memory(going=("Bombs Away!", "builder"), going_points=600)
    visit = clan_games.play(game, ClanGamesConfig(enabled=True, goal="10000"), True, memory)
    assert visit.capped and memory.score == 10000 and memory.going is None


def test_clan_capitals_raids_are_still_left_alone():
    assert clan_games.classify("Something New", "Win 2 Clan Capital raid battles") is None
    assert clan_games.classify("Weekend Raid", "Use 5 raid attacks") is None


# -- the search for a single battle's loot -----------------------------------------
def test_a_single_battles_loot_sets_the_search_minimum(make_game):
    from test_clan_games import _games_bot
    from farmbot.config import SearchConfig

    bot, _, _ = _games_bot(make_game, datetime(2026, 11, 23, 12, 0))
    wants = SearchConfig(min_gold=100_000, min_elixir=300_000, min_dark=0, match_any=True)
    assert bot._games_wants(wants) is wants
    bot._games_going = ("Gold Challenge", "loot")
    bot._games_memory.began(tile("Gold CHaIIeNge", "loot", text="ab loasb 200000 Gdd From a single Battle."))
    got = bot._games_wants(wants)
    assert (got.min_gold, got.min_elixir, got.match_any) == (230_000, 0, False)
    # Full storages don't end its battle: they'd end it at once, before it brought anything.
    from farmbot.tasks.search import Loot

    bot.config.attack.end_when_full, bot.config.storage.gold = True, 1_000_000
    full = Loot(1_000_000, 0, 0)
    assert bot._room(full, ["gold"]) is None
    bot._games_memory.began(tile("Gold Grab", "loot", text="Loot 400000 total Gold"))
    assert bot._games_wants(wants) is wants  # (any battle's gold counts)
    assert bot._room(full, ["gold"]) is None  # (nor with a full storage: seen 23 December)
    bot._games_going = ("Star Collector", "stars")
    assert bot._room(full, ["gold"]) == {"gold": 0}
