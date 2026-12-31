"""The bot inside the app, on the phone itself."""

import re
import shutil
from pathlib import Path

import pytest

from farmbot import onphone, panel, phone, roottool
from farmbot.config import Config, load_config
from farmbot.device import DeviceError
from farmbot.roottool import NoTool
from tests.test_phone import COPIED, FOCUS, GAME, REST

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


class Tool:
    """The app's root tool, told what each request answers (an exception is raised)."""

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def ask(self, what):
        self.asked.append(what)
        answer = self.answers[what.split()[0]]
        if isinstance(answer, list):
            answer = answer.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def here(monkeypatch):
    device = object.__new__(onphone.ThisPhone)
    device.package, device._shoots, device._finger = GAME, True, 0.0
    device._in_front = device._in_front_all = "in_front() { :; }\n"
    device.shell_lines = []
    monkeypatch.setattr(onphone, "root", lambda script, data=b"": device.shell_lines.append(script) or b"")
    return device


def test_a_touch_goes_through_the_tool_only_with_the_game_in_front(here):
    game, other = (FOCUS + REST).encode(), (FOCUS.replace(GAME, "com.other") + REST).encode()
    here._tool = Tool(dump=[game, other, (FOCUS + COPIED + REST).encode(), game], cmd=b"")
    here._touch_game([], "input tap 5 6", False)
    assert here._tool.asked == ["dump input", "cmd input tap 5 6"]
    with pytest.raises(DeviceError, match=re.escape(phone.REFUSED)):
        here._touch_game([], "input tap 5 6", False)
    assert here._tool.asked[2:] == ["dump input"] and not here.shell_lines
    here._touch_game([], "input tap 7 8", False)  # Android's clipboard popup is closed first
    assert here.shell_lines == [phone.CLOSE_COPIED] and here._tool.asked[-1] == "cmd input tap 7 8"
    here._touch_game([], "input tap 1 2; sleep 0.1; input tap 3 4", False)
    assert here.shell_lines[-1].endswith("input tap 1 2; sleep 0.1; input tap 3 4")  # (that needs a shell)


def test_a_touch_that_may_have_landed_isnt_made_twice(here):
    here._tool = Tool(dump=(FOCUS + REST).encode(), cmd=DeviceError("no answer"))
    with pytest.raises(DeviceError):
        here._touch_game([], "input tap 5 6", False)
    assert not here.shell_lines
    with pytest.raises(DeviceError):
        here._send([], ("shell", "input", "keyevent", "3"))
    assert not here.shell_lines
    for why in (NoTool("it doesn't run"), DeviceError("no service input")):  # nothing was touched: the shell does it
        here._tool = Tool(dump=why)
        here._touch_game([], "input tap 5 6", False)
        assert here.shell_lines.pop().endswith("input tap 5 6")
    here._tool = Tool(cmd=DeviceError("no answer"))
    here._send([], ("shell", "wm", "density"))  # a question can be asked again
    assert here.shell_lines == ["wm density"]


@pytest.mark.parametrize("answer", [(FOCUS + REST).encode(), DeviceError("no answer")])
def test_a_finger_during_the_look_stops_the_touch(here, answer):
    here._tool = Tool(cmd=b"")

    def look(asked):
        here._finger += 1
        if isinstance(answer, DeviceError):
            raise answer
        return answer

    here._tool.ask = look
    with pytest.raises(DeviceError, match=re.escape(phone.REFUSED)):
        here._touch_game([], "input tap 5 6", False)
    assert not here.shell_lines


def test_a_touch_isnt_retried_as_if_adb_had_lost_the_phone(here, monkeypatch):
    calls = []

    def fails(command, args):
        calls.append(args)
        raise DeviceError("cmd input tap 5 6: closed")

    monkeypatch.setattr(here, "_call", fails)
    with pytest.raises(DeviceError):
        here.tap(5, 6)
    assert len(calls) == 1


def test_a_root_tool_that_hangs_is_ended_by_root():
    tool = roottool.RootTool(("sh", "-c", 'case "$0" in kill*) eval "$0";; *) exec sleep 60;; esac'))
    process = tool._process
    tool.close()
    assert process.returncode == -9


def test_the_root_tool_is_started_again_then_given_up(tmp_path):
    echo = "while read -r line; do [ \"$line\" = die ] && exit; printf '\\0\\0\\0\\002ok'; done #"
    tool = roottool.RootTool(("sh", "-c", echo))
    try:
        assert tool.ask("shot") == b"ok"
        for _ in range(roottool.LOSSES):
            with pytest.raises(DeviceError):
                tool.ask("die")
        with pytest.raises(NoTool):
            tool.ask("shot")
    finally:
        tool.close()
