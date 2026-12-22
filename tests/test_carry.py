"""Bringing farms and accounts over from another COCFARM folder (farmbot/carry.py)."""

from farmbot import carry


def old_copy(root):
    old = root / "Downloads" / "COCFARM-windows (2)" / "COCFARM"
    (old / "profiles").mkdir(parents=True)
    (old / "profiles" / "Main.toml").write_text("[bot]\n", encoding="utf-8")
    (old / "profiles" / "Main.png").write_bytes(b"png")
    (old / "instances" / "2").mkdir(parents=True)
    (old / "instances" / "2" / "farmbot.toml").write_text("[device]\n", encoding="utf-8")
    (old / "farmbot.toml").write_text("[profiles]\nactive = \"Main\"\n", encoding="utf-8")
    (old / "attacks.csv").write_text("time,gold\n", encoding="utf-8")
    (old / "templates" / "redact" / "castle_badge").mkdir(parents=True)
    (old / "templates" / "redact" / "castle_badge" / "home.png").write_bytes(b"mine")
    (old / "templates" / "buttons").mkdir()
    (old / "templates" / "buttons" / "battle.png").write_bytes(b"old")
    return old


def new_copy(root):
    here = root / "COCFARM"
    (here / "templates" / "buttons").mkdir(parents=True)
    (here / "templates" / "buttons" / "battle.png").write_bytes(b"new")
    return here


def test_a_new_folder_finds_the_one_installed_apps_points_to(tmp_path):
    old, here = old_copy(tmp_path), new_copy(tmp_path)
    assert carry.other_copy(here, old) == old
    assert carry.other_copy(here, None) is None
    assert carry.other_copy(old, old) is None  # itself
    assert carry.other_copy(here, tmp_path / "gone") is None
    (here / "farmbot.toml").write_text("", encoding="utf-8")
    assert carry.other_copy(here, old) is None  # this folder has its own settings: nothing is offered


def test_settings_accounts_farms_and_own_pictures_are_copied_not_moved(tmp_path):
    old, here = old_copy(tmp_path), new_copy(tmp_path)
    copied = carry.bring(old, here)
    assert copied == ["farmbot.toml", "profiles", "instances", "attacks.csv", "1 picture"]
    assert (here / "profiles" / "Main.toml").is_file() and (here / "profiles" / "Main.png").is_file()
    assert (here / "instances" / "2" / "farmbot.toml").is_file()
    assert (here / "templates" / "redact" / "castle_badge" / "home.png").read_bytes() == b"mine"
    assert (here / "templates" / "buttons" / "battle.png").read_bytes() == b"new"  # the shipped one stays
    assert (old / "profiles" / "Main.toml").is_file() and (old / "farmbot.toml").is_file()  # untouched


def test_nothing_of_this_folders_own_is_replaced(tmp_path):
    old, here = old_copy(tmp_path), new_copy(tmp_path)
    (here / "profiles").mkdir()
    (here / "profiles" / "Other.toml").write_text("", encoding="utf-8")
    copied = carry.bring(old, here)
    assert "profiles" not in copied and not (here / "profiles" / "Main.toml").exists()


def test_saved_setups_and_armies_are_brought_over(tmp_path):
    old, here = old_copy(tmp_path), new_copy(tmp_path)
    (old / "attack_setups.json").write_text("{}", encoding="utf-8")
    (old / "armies.json").write_text("{}", encoding="utf-8")
    copied = carry.bring(old, here)
    assert "attack_setups.json" in copied and "armies.json" in copied
    assert (here / "attack_setups.json").is_file() and (here / "armies.json").is_file()
