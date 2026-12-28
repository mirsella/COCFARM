"""The bot inside the app, on the phone itself."""

import shutil
from pathlib import Path

from farmbot import onphone, panel
from farmbot.config import Config, load_config

SHIPPED = Path(__file__).parent.parent / "android" / "phone.toml"


def test_an_updated_app_adds_its_new_settings_to_the_players(tmp_path):
    own, shipped = tmp_path / onphone.SETTINGS, tmp_path / onphone.SHIPPED
    text = SHIPPED.read_text("utf-8").replace('goal = "10000"', 'goal = "4000"')
    own.write_text("\n".join(line for line in text.splitlines() if not line.startswith("use_siege = ")), "utf-8")
    shutil.copy(SHIPPED, shipped)

    cfg = onphone._settings(own)
    assert cfg.attack.use_siege and not Config().attack.use_siege
    assert cfg.clan_games.goal == load_config(own).clan_games.goal == "4000"  # the player's own stays
    assert load_config(own).attack.use_siege
    assert "# The army brings siege machines" in own.read_text("utf-8")

    # Only once: turned off by the player, it stays off.
    assert not shipped.exists()
    own.write_text(own.read_text("utf-8").replace("use_siege = true", "use_siege = false"), "utf-8")
    assert not onphone._settings(own).attack.use_siege


def test_daily_mode_is_added_on_update_and_can_be_switched_back_to_storage(tmp_path):
    own, shipped = tmp_path / onphone.SETTINGS, tmp_path / onphone.SHIPPED
    own.write_text('[bot]\nfull_share = 0.75\n', "utf-8")
    shutil.copy(SHIPPED, shipped)
    cfg = onphone._settings(own)
    assert cfg.bot.star_bonus_only and not Config().bot.star_bonus_only
    assert cfg.builder.scout_pekka and cfg.builder.corner == "left"
    panel.change(cfg, "builder.scout_pekka", "false")
    assert not cfg.builder.scout_pekka and cfg.builder.corner == "left"
    assert not {"bot.full_share", "bot.finish_star_bonus"} & {s["key"] for s in panel.offered(cfg)}
    panel.change(cfg, "bot.star_bonus_only", "false")
    assert {s["key"]: s["value"] for s in panel.offered(cfg)}["bot.full_share"] == "0.75"


def test_phone_home_automation_requires_opt_in_and_excludes_other_spending():
    cfg = load_config(SHIPPED)
    assert not cfg.upgrade.enabled and not cfg.bot.treasury_near_full
    assert "bot.farm_for_builders" not in {s["key"] for s in panel.offered(cfg)}
    cfg.upgrade.heroes = cfg.upgrade.town_hall = cfg.upgrade.new_buildings = cfg.upgrade.equipment = True
    panel.change(cfg, "upgrade.enabled", "true")
    u = cfg.upgrade
    assert u.enabled and u.builders == 6 and cfg.bot.farm_for_builders
    assert u.apprentice and u.lab_assistant and u.buildings and u.lab and u.pets
    assert not (u.heroes or u.town_hall or u.new_buildings or u.equipment or cfg.walls.enabled)
    assert u.reserve_gold == u.reserve_elixir == u.reserve_dark == 0
    assert "bot.farm_for_builders" in {s["key"] for s in panel.offered(cfg)}
    panel.change(cfg, "upgrade.buildings", "false")
    assert u.apprentice and "bot.farm_for_builders" not in {s["key"] for s in panel.offered(cfg)}


def test_the_app_ships_nobodys_army():
    assert load_config(SHIPPED).attack.army == []
