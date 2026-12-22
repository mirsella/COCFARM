"""Settings files are copied to backups/ before their first change of a day."""

from datetime import date

from farmbot.config import Config, backup_settings, save_config


def test_first_save_of_a_day_keeps_the_file_as_it_was(tmp_path):
    path = tmp_path / "farmbot.toml"
    cfg = Config()
    save_config(cfg, path)  # (new: nothing to back up)
    assert not (tmp_path / "backups").exists()
    before = path.read_bytes()
    cfg.search.min_gold = 123_456
    save_config(cfg, path)
    [copy] = (tmp_path / "backups").iterdir()
    assert copy.name == f"farmbot.{date.today().isoformat()}.toml" and copy.read_bytes() == before
    cfg.search.min_gold = 7
    save_config(cfg, path)  # same day: the morning's copy stays
    assert copy.read_bytes() == before


def test_only_the_newest_days_are_kept(tmp_path):
    path = tmp_path / "Ava.toml"
    path.write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "backups").mkdir()
    (tmp_path / "backups" / "Max.2026-01-01.toml").write_text("other profile")  # not this file's
    for day in range(1, 6):
        backup_settings(path, date(2026, 11, day), keep=3)
    names = sorted(p.name for p in (tmp_path / "backups").iterdir())
    assert names == ["Ava.2026-11-03.toml", "Ava.2026-11-04.toml", "Ava.2026-11-05.toml", "Max.2026-01-01.toml"]


def test_a_backup_that_fails_never_stops_saving(tmp_path, caplog):
    path = tmp_path / "farmbot.toml"
    path.write_text("", encoding="utf-8")
    (tmp_path / "backups").write_text("a file in the way")
    assert backup_settings(path) is None
    assert "not backed up" in caplog.text
