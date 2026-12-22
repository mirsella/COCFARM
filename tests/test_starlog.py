"""The star battles' log (farmbot/starlog.py): one line per ranked or war battle."""

import csv
from types import SimpleNamespace

from farmbot import starlog
from farmbot.config import Config
from farmbot.result import Result

OUTLINE = [(200, 300), (430, 120), (660, 300), (430, 480)]  # a diamond 460 wide on an 860 screen


def _game(**plan):
    return SimpleNamespace(size=(860, 672), last_result=Result(2, 87),
                           star_plan={"times": {"start": 10.0, "battle": 34.5, "end": 120.0}, **plan})


def test_a_battle_is_written_with_its_plan_and_result(tmp_path):
    game = _game(push=["ne"], kind="air", air_defenses=[(430, 300), (440, 290)], center=(430, 300),
                 outline=OUTLINE, origins={"nw": "red line", "ne": "red line", "sw": "fixed line"},
                 castle=(400, 300), lure=False, base_screen="20261114-210000.png")
    starlog.record(game, Config(), "ranked")
    starlog.record(game, Config(), "war", note="base 7")
    with (tmp_path / starlog.NAME).open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert [r["mode"] for r in rows] == ["ranked", "war"]
    first = rows[0]
    assert (first["stars"], first["damage"], first["push"], first["army"]) == ("2", "87", "ne", "air")
    assert (first["air_defenses"], first["ad_layout"], first["footprint"]) == ("2", "core", "compact")
    assert first["red_line_sides"] == "2" and first["castle"] == "yes" and first["lure"] == ""
    assert (first["deploy_s"], first["battle_s"]) == ("24.5", "85.5")
    assert rows[1]["note"] == "base 7"


def test_what_isnt_known_is_left_blank():
    game = SimpleNamespace(size=(860, 672), last_result=None, star_plan={})
    line = starlog.row(game, "ranked")
    assert line["stars"] == "" and line["damage"] == "" and line["push"] == "spread"
    assert line["footprint"] == "" and line["ad_layout"] == "" and line["deploy_s"] == ""


def test_base_sorts():
    assert starlog.footprint([(50, 0), (800, 0)], 860) == "wide"
    assert starlog.footprint(OUTLINE, 860) == "compact"
    assert starlog.ad_layout([(220, 300), (640, 300)], (430, 300), OUTLINE) == "spread"


def test_a_log_that_cant_be_written_never_fails_the_battle(monkeypatch, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("")
    monkeypatch.setattr(starlog, "path", lambda cfg: blocked / "sub" / starlog.NAME)  # (a file where a folder goes)
    assert starlog.record(_game(), Config(), "ranked") is None
