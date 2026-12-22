"""The attack history's stars, damage and searches, and the History page's averages."""

from datetime import datetime

from farmbot import history
from farmbot.history import AttackRecord
from farmbot.tasks.search import Loot

OLD_HEADER = ("time,target_gold,target_elixir,target_dark,gold_before,elixir_before,dark_before,"
              "gained_gold,gained_elixir,gained_dark\r\n")


def record(minute: int, stars=None, damage=None, searches=None, gained=(100, 200, 3)) -> AttackRecord:
    before = Loot(1000, 1000, 10)
    after = Loot(before.gold + gained[0], before.elixir + gained[1], before.dark + gained[2])
    return AttackRecord(datetime(2026, 11, 20, 10, minute), Loot(500_000, 400_000, 2_000), before, after,
                        searches=searches, stars=stars, damage=damage)


def test_new_columns_round_trip(tmp_path):
    path = tmp_path / "attacks.csv"
    history.append(path, record(0, stars=2, damage=74, searches=12))
    history.append(path, record(5))  # nothing read: the cells stay empty
    rows = history.read_all(path)
    assert (rows[0].stars, rows[0].damage, rows[0].searches) == (2, 74, 12)
    assert (rows[1].stars, rows[1].damage, rows[1].searches) == (None, None, None)
    assert rows[0].gained == Loot(100, 200, 3)


def test_old_file_gets_the_new_header_and_keeps_its_lines(tmp_path):
    path = tmp_path / "attacks.csv"
    old_line = "2026-10-13T20:18:27,2046576,2024365,29146,4661392,4294478,20528,1,2,3\r\n"
    path.write_bytes((OLD_HEADER + old_line).encode())
    history.append(path, record(0, stars=3, damage=100, searches=4))
    text = path.read_bytes().decode()
    assert text.splitlines()[0] == ",".join(history.COLUMNS)
    assert old_line in text
    old, new = history.read_all(path)
    assert old.gained == Loot(1, 2, 3) and old.stars is None
    assert (new.stars, new.damage, new.searches) == (3, 100, 4)


def test_someone_elses_csv_is_left_alone(tmp_path):
    path = tmp_path / "attacks.csv"
    path.write_text("a,b,c\n1,2,3\n", encoding="utf-8")
    history.append(path, record(0))
    assert path.read_text(encoding="utf-8").startswith("a,b,c\n")


def test_summary_counts_wins_and_averages_only_what_was_read():
    rows = [history.Row(r.time, r.target, r.gained, r.searches, r.stars, r.damage) for r in (
        record(0, stars=2, damage=70, searches=10, gained=(100, 100, 0)),
        record(5, stars=0, damage=30, searches=20, gained=(300, 100, 2)),
        record(9),  # logged before stars were: counted as an attack, not a win or a loss
    )]
    s = history.summary(rows)
    assert (s.attacks, s.wins, s.losses) == (3, 1, 1)
    assert s.stars == 1.0 and s.damage == 50.0
    assert s.searches == 15.0 and s.total_searches == 30
    assert s.gained == Loot(167, 133, 2)


def test_summary_of_nothing():
    s = history.summary([])
    assert (s.attacks, s.wins, s.losses, s.total_searches) == (0, 0, 0, 0)
    assert s.stars is s.damage is s.gained is s.searches is None


def test_each_account_is_set_beside_the_others(tmp_path):
    path = tmp_path / "attacks.csv"
    for minute, who, stars in ((0, "Ava", 3), (5, "Ava", 1), (10, "Max", 0), (15, "", 2)):
        attack = record(minute, stars=stars, damage=stars * 30, searches=2)
        attack.account = who
        history.append(path, attack)
    rows = history.read_all(path)
    assert [r.account for r in rows] == ["Ava", "Ava", "Max", ""]
    standings = history.by_account(rows)  # (the one with no account: whose it was isn't known)
    assert [(s.account, s.summary.attacks) for s in standings] == [("Ava", 2), ("Max", 1)]
    ava = standings[0].summary
    assert ava.stars == 2 and ava.wins == 2 and ava.losses == 0
