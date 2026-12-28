"""The attack history's stars, damage and searches, and the History page's averages."""

from datetime import date, datetime, timedelta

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


TODAY = date(2026, 12, 22)


def months_of_attacks(path) -> None:
    """Two accounts' attacks from July to 22 December 2026, some with things not read, one misread."""
    when, i = datetime(2026, 7, 3, 9), 0
    while when.date() <= TODAY:
        gained = None if i % 11 == 0 else (400_000 + i, 300_000, 2_000 + i)
        r = record(0, stars=i % 4 if i % 5 else None, damage=i % 100 if i % 7 else None, searches=i % 9 or None,
                   gained=gained or (1, 1, 1))
        r.time, r.account = when, "Ava" if i // 6 % 2 else "Max"
        r.after = None if gained is None else r.after
        if i == 20:
            r.after = Loot(r.after.gold, r.after.elixir, -2_000_000)
        history.append(path, r)
        i += 1
        when += timedelta(minutes=9) if i % 6 else timedelta(days=4)


def the_same(book, rows) -> bool:
    """Whether ``book`` adds up to what ``rows`` (every attack, one by one) do."""
    rows = sorted(rows, key=lambda r: r.time)
    whole = history.tally(rows)
    return (book.attacks == len(rows) and book.tally() == whole and book.days() == history.daily_totals(rows)
            and history.standings([book.accounts()]) == history.by_account(rows))


def test_old_attacks_are_added_up_once_and_come_to_the_same(tmp_path, monkeypatch):
    path = tmp_path / "attacks.csv"
    months_of_attacks(path)
    log = path.read_bytes()
    rows = history.read_all(path)
    first = history.book(path, date(2026, 10, 5))  # as it was read in October...
    assert first.since == date(2026, 9, 1) and the_same(first, rows)
    book = history.book(path, TODAY)  # ...and what has grown old since is added to that
    assert book.since == date(2026, 11, 1) and the_same(book, rows)
    assert [r for r in rows if r.time.date() >= book.since] == book.rows and book.past.attacks > 100
    assert path.read_bytes() == log  # the log itself is never changed

    history._BOOKS.clear()
    parsed = []
    parse = history._parse
    monkeypatch.setattr(history, "_parse", lambda header, data: parsed.append(len(data)) or parse(header, data))
    assert the_same(history.book(path, TODAY), rows) and 0 < parsed[0] < len(log) / 2  # only the latest are read


def test_an_attack_logged_since_is_in_the_totals(tmp_path):
    path = tmp_path / "attacks.csv"
    months_of_attacks(path)
    history.book(path, TODAY)
    late = record(0, stars=3)
    late.time = datetime(2026, 12, 22, 20)
    history.append(path, late)
    old = record(5, stars=1)  # (logged after it, though it was made before: two farms' logs put together)
    old.time = datetime(2026, 8, 1, 20)
    history.append(path, old)
    assert the_same(history.book(path, TODAY), history.read_all(path))


def test_totals_that_no_longer_fit_the_log_are_made_again(tmp_path):
    path = tmp_path / "attacks.csv"
    months_of_attacks(path)
    history.book(path, TODAY)
    kept = history.totals_path(path)
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    path.write_text("".join(lines[:3] + lines[9:]), encoding="utf-8", newline="")  # old attacks taken out by hand
    assert the_same(history.book(path, TODAY), history.read_all(path))
    for broken in ("", "{", "[]", '{"format": 1}', kept.read_text(encoding="utf-8").replace('"wins"', '"won"')):
        kept.write_text(broken, encoding="utf-8")
        history._BOOKS.clear()
        assert the_same(history.book(path, TODAY), history.read_all(path)), broken


def test_totals_that_cant_be_kept_are_still_right(tmp_path, monkeypatch):
    path = tmp_path / "attacks.csv"
    months_of_attacks(path)

    def refuse(*_args):
        raise PermissionError("read-only")

    monkeypatch.setattr(history.os, "replace", refuse)
    assert the_same(history.book(path, TODAY), history.read_all(path))
    assert [p.name for p in tmp_path.iterdir()] == ["attacks.csv"]


def test_the_bars_stay_few_however_many_years_there_are():
    now = datetime(2026, 12, 22, 14)
    for years, bars, first, last in ((2, 25, "Dec 2024", "Dec 2026"), (5, 21, "Oct – Dec 2021", "Oct – Dec 2026"),
                                     (10, 11, "2016", "2026"), (30, 31, "1996", "2026")):
        start = date(2026 - years, 12, 22)
        days = {start + timedelta(days=i): (1, Loot(10, 5, 1)) for i in range((TODAY - start).days + 1)}
        found = history.spans([], start, now, days)
        assert (len(found), found[0].name, found[-1].name) == (bars, first, last)
        assert sum(s.attacks for s in found) == len(days) and all(s.attacks for s in found)
        assert history.sum_loot(s.gained for s in found).gold == 10 * len(days)
        months = history.by_month(days, TODAY)
        assert months[0].name == "Dec 2026" and sum(m.attacks for m in months) == len(days)
        assert len(months) == 24 + years - 1 and months[-1].name == str(2026 - years)  # (years before last year)
