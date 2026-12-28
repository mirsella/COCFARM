"""The script that scores the dark elixir finder against labelled bases."""

import json
import subprocess
import sys
import time
from pathlib import Path

import cv2
import measure_dark
import numpy as np
from measure_dark import half, score
from test_darkelixir import DRILL_PICTURE, save, screen_with

from farmbot import darkelixir
from farmbot.darkelixir import Found
from farmbot.game import T

SCRIPT = Path(__file__).parent / "measure_dark.py"


def test_half_is_stable_and_splits():
    assert half("a.png") == half("a.png")
    assert {half(f"{i}.png") for i in range(50)} == {"cut", "test"}


def test_a_picture_in_a_subfolder_is_in_the_half_its_file_name_says(tmp_path):
    """Not the one its path would: labels name some screenshots by path, and pictures are cut by file name."""
    name = next(f"{i}.png" for i in range(50) if half(f"{i}.png") == "cut" and half(f"shots/{i}.png") == "test")
    (tmp_path / "shots").mkdir()
    assert cv2.imwrite(str(tmp_path / "shots" / name), screen_with(drill=(500, 400)))
    labels = {f"shots/{name}": base(drill=[(500, 400)])}
    assert "\n1 of 1 labelled bases" in measure(tmp_path, labels, "--half", "cut").stdout
    assert "\n0 of 1 labelled bases" in measure(tmp_path, labels, "--half", "test").stdout


def test_score_counts_right_wrong_and_missed():
    truth = {"drill": [[100, 100, "full"], [300, 300, "?"]], "storage": [[500, 500]]}
    found = [Found("drill", (105, 98), .9), Found("drill", (104, 99), .8), Found("storage", (700, 100), .7)]
    assert score(found, truth) == {"drill": (1, 1, 1), "storage": (0, 1, 1)}


def test_right_is_the_same_kind_within_20_px_the_best_taking_the_label():
    truth = {"drill": [[100, 100, "full"]], "storage": [[500, 500]]}
    assert score([Found("drill", (120, 100), .9)], truth)["drill"] == (1, 0, 0)
    assert score([Found("drill", (121, 100), .9)], truth)["drill"] == (0, 1, 1)
    assert score([Found("storage", (100, 100), .9)], truth) == {"drill": (0, 0, 1), "storage": (0, 1, 1)}
    # The better match picks first though it comes second in the list: it takes the label
    # at 100 (or 130), the only one in reach of the other. In list order both would be right.
    truth = {"drill": [[100, 100, "full"], [130, 100, "empty"]]}
    found = [Found("drill", (90, 100), .7), Found("drill", (114, 100), .9)]
    assert score(found, truth)["drill"] == (1, 1, 1)


def measure(folder: Path, labels: dict, *options: str) -> subprocess.CompletedProcess:
    """The script run on ``labels``, its pictures (a drill's only) in ``folder``."""
    save(folder / "templates", T.DARK_DRILL, "1", DRILL_PICTURE)
    (folder / "labels.json").write_text(json.dumps(labels), encoding="utf-8")
    return subprocess.run([sys.executable, str(SCRIPT), str(folder / "labels.json"),
                           "--templates", str(folder / "templates"), *options],
                          capture_output=True, text=True, timeout=120, cwd=folder.parent)


def base(drill=(), storage=(), source="scouted") -> dict:
    return {"source": source, "town_hall": 13,
            "drill": [[*at, "full"] for at in drill], "storage": [list(at) for at in storage]}


def test_the_command_line_scores_each_kind_and_lists_the_wrong_matches(tmp_path):
    (tmp_path / "shots").mkdir()
    assert cv2.imwrite(str(tmp_path / "shots" / "a.png"), screen_with(drill=(500, 400)))
    assert cv2.imwrite(str(tmp_path / "b.png"), screen_with(drill=(650, 450)))
    run = measure(tmp_path, {"shots/a.png": base(drill=[(505, 402)]),  # beside the labels file
                             str(tmp_path / "b.png"): base(drill=[(400, 300)])})  # absolute
    assert run.returncode == 0, run.stderr
    lines = run.stdout.splitlines()
    assert lines[0] == "Half: both. Source: both."
    assert lines[1].startswith("2 of 2 labelled bases, 2 workers")
    assert next(x for x in lines if x.startswith("drill")).split()[1:] == ["50%", "(1/2)", "50%", "(1/2)"]
    assert next(x for x in lines if x.startswith("storage")).split()[1:] == ["-", "-"]
    wrong = [x for x in lines if "1.00" in x]
    assert len(wrong) == 1 and "b.png" in wrong[0] and "drill" in wrong[0] and "(650, 450)" in wrong[0]
    missed = lines[lines.index("Missed:") + 1:lines.index("By base (right, wrong, missed):")]
    assert len(missed) == 1 and "b.png" in missed[0] and "[400, 300]" in missed[0] and "not recognised" in missed[0]
    by_base = lines[lines.index("By base (right, wrong, missed):") + 1:]
    assert sorted(x.split(maxsplit=1)[0][-5:] for x in by_base) == ["a.png", "b.png"]
    assert any(x.endswith("a.png  TH13  drill 1 0 0  storage 0 0 0") for x in by_base)
    assert any(x.endswith("b.png  TH13  drill 0 1 1  storage 0 0 0") for x in by_base)
    assert "median" in run.stdout and "longest" in run.stdout
    assert "reached the 3.0 s limit: 0 of 2" in run.stdout


def test_a_missed_building_off_the_area_is_told_apart(tmp_path):
    assert cv2.imwrite(str(tmp_path / "a.png"), screen_with(drill=(60, 700)))
    run = measure(tmp_path, {"a.png": base(drill=[(60, 700), (1400, 400)])})  # one label off the screen too
    assert "a.png  drill  [60, 700]  outside the area" in run.stdout
    assert "a.png  drill  [1400, 400]  outside the area" in run.stdout


def test_a_label_may_still_have_an_outline_which_is_not_used(tmp_path):
    assert cv2.imwrite(str(tmp_path / "a.png"), screen_with(drill=(500, 400)))
    outlined = base(drill=[(500, 400)]) | {"outline": [[0, 0], [5, 0]]}
    run = measure(tmp_path, {"a.png": outlined})
    assert run.returncode == 0, run.stdout
    assert next(x for x in run.stdout.splitlines() if x.startswith("drill")).split()[1:3] == ["100%", "(1/1)"]


def test_visited_bases_are_said_not_to_be_what_the_area_is_for(tmp_path):
    assert cv2.imwrite(str(tmp_path / "a.png"), screen_with())
    assert cv2.imwrite(str(tmp_path / "b.png"), screen_with())
    labels = {"a.png": base(source="visited"), "b.png": base()}
    for options in ((), ("--source", "visited")):  # whenever one is scored, asked for by name or not
        assert "fixed area isn't meant for visited bases" in measure(tmp_path, labels, *options).stdout
    assert "fixed area" not in measure(tmp_path, labels, "--source", "scouted").stdout


def test_an_unreadable_screenshot_is_named_and_fails_the_run(tmp_path):
    assert cv2.imwrite(str(tmp_path / "a.png"), screen_with(drill=(500, 400)))
    (tmp_path / "bad.png").write_bytes(b"not a picture")
    run = measure(tmp_path, {"a.png": base(drill=[(500, 400)]), "bad.png": base(), "gone.png": base()})
    assert run.returncode != 0
    assert "bad.png" in run.stdout and "gone.png" in run.stdout
    assert next(x for x in run.stdout.splitlines() if x.startswith("drill")).split()[1:3] == ["100%", "(1/1)"]


def test_the_half_and_source_choose_the_bases(tmp_path):
    names = [f"{i}.png" for i in range(12)]
    cut = [n for n in names if half(n) == "cut"]
    assert cv2.imwrite(str(tmp_path / "blank.png"), np.zeros((920, 1177, 3), np.uint8))
    labels = {}
    for i, name in enumerate(names):
        (tmp_path / name).write_bytes((tmp_path / "blank.png").read_bytes())
        labels[name] = base(source="visited" if name == cut[0] else "scouted")
    run = measure(tmp_path, labels, "--half", "cut", "--source", "scouted")
    assert run.returncode == 0, run.stderr
    assert run.stdout.startswith(f"Half: cut. Source: scouted.\n{len(cut) - 1} of 12 labelled bases")
    nothing = measure(tmp_path, {}, "--half", "test")
    assert nothing.returncode == 0, nothing.stderr
    assert nothing.stdout.startswith("Half: test. Source: both.\n0 of 0 labelled bases")
    assert next(x for x in nothing.stdout.splitlines() if x.startswith("drill")).split()[1:] == ["-", "-"]


def test_a_base_says_when_the_time_limit_left_pictures_untried(tmp_path, monkeypatch):
    save(tmp_path, T.DARK_DRILL, "1", DRILL_PICTURE)
    assert cv2.imwrite(str(tmp_path / "a.png"), screen_with(drill=(500, 400)))
    measure_dark._start(str(tmp_path))
    found, took, untried = measure_dark._search(str(tmp_path / "a.png"))[:3]
    assert [f.at for f in found] == [(500, 400)] and took > 0 and not untried
    monkeypatch.setattr(darkelixir, "LOOK_FOR", -1.0)  # out of time before the first picture
    found, took, untried = measure_dark._search(str(tmp_path / "a.png"))[:3]
    assert found == [] and untried


def test_running_long_on_the_last_picture_leaves_none_untried(tmp_path, monkeypatch):
    save(tmp_path, T.DARK_DRILL, "1", DRILL_PICTURE)
    assert cv2.imwrite(str(tmp_path / "a.png"), screen_with(drill=(500, 400)))
    measure_dark._start(str(tmp_path))
    real = darkelixir.match_template
    monkeypatch.setattr(darkelixir, "match_template", lambda *args: time.sleep(1.5) or real(*args))
    monkeypatch.setattr(darkelixir, "LOOK_FOR", 1.0)
    found, took, untried = measure_dark._search(str(tmp_path / "a.png"))[:3]
    assert [f.at for f in found] == [(500, 400)] and took > 1.0 and not untried


def test_label_mistakes_are_all_named_and_nothing_is_scored(tmp_path):
    misspelled = base()
    misspelled["drills"] = misspelled.pop("drill")
    unsourced = base()
    del unsourced["source"]
    state = base(drill=[(500, 400)])
    state["drill"][0][2] = "ful"
    stateless = base()
    stateless["drill"] = [[500, 400]]
    labels = {"good.png": base(), "key.png": misspelled, "source.png": base(source="scoutd"),
              "nosource.png": unsourced, "state.png": state, "stateless.png": stateless}
    run = measure(tmp_path, labels, "--source", "scouted")  # checked before any base is left out
    assert run.returncode != 0 and not run.stderr, run.stderr
    said = {name: [x for x in run.stdout.splitlines() if x.strip().startswith(f"{name}:")] for name in labels}
    assert said.pop("good.png") == []
    for name, wrong in [("key.png", ["no \"drill\"", "unknown \"drills\""]), ("source.png", ["scoutd"]),
                        ("nosource.png", ["no \"source\""]),
                        ("state.png", ["ful"]), ("stateless.png", ["[500, 400]"])]:
        assert all(w in " ".join(said[name]) for w in wrong), (name, run.stdout)
    assert "precision" not in run.stdout
