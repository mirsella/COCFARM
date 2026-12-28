"""How well does COCFARM find Dark Elixir Drills and Storages? Runs
``darkelixir.find`` on bases labelled by hand and prints, per kind, how many
of its matches are right and how many of the labelled buildings it found,
then how long a base takes, every wrong match, every building missed and
the counts of each base.

    python tests/measure_dark.py <labels.json> [--half test|cut] [--source scouted|visited]

The labels, ``{"<screenshot>": {"source": "scouted"|"visited", "town_hall": 13,
"drill": [[x, y, "full"|"empty"|"?"], ...],
"storage": [[x, y], ...]}}``, name screenshots beside the labels file (or by
absolute path). A label may still have an "outline", which isn't used. The
fixed area the finder searches is a scouted base's: visited ones sit
elsewhere on the screen and are bigger. Pictures are cut from the "cut" half
only, so the "test" half says how it does on bases it has never seen. Not a
test: the screenshots show other players and aren't published."""

import argparse
import json
import math
import multiprocessing
import os
import statistics
import sys
import time
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from farmbot import darkelixir, imagefile  # noqa: E402
from farmbot.vision import TemplateLibrary, Vision  # noqa: E402

RIGHT = 20  # px from a label that still counts as that building
WORKERS = 2  # (more would slow each other, and the times are part of the score)
KEYS = ("source", "town_hall", "drill", "storage")  # all in every label; [] says there is none
OLD_KEYS = ("outline",)  # may be in a label, not used
SOURCES = ("scouted", "visited")
STATES = ("full", "empty", "?")  # what a drill's label ends in

_vision: Vision  # each worker's own, its pictures already loaded


def half(name: str) -> str:
    """Which half a screenshot's file name falls in, always the same one:
    "cut" (pictures may be cut from it) or "test" (never)."""
    return "test" if zlib.crc32(name.encode()) % 2 else "cut"


def judge(found: list[darkelixir.Found], truth: dict) -> dict[str, tuple[int, list, list]]:
    """Per kind: how many matches are right, the wrong ones, and the labels
    missed. The best match picks first; a label counts once."""
    judged = {}
    for kind in (darkelixir.DRILL, darkelixir.STORAGE):
        unused = [(label[0], label[1]) for label in truth.get(kind, [])]
        right, wrong = 0, []
        for match in sorted((f for f in found if f.kind == kind), key=lambda f: -f.score):
            near = min(unused, key=lambda at: math.dist(at, match.at), default=None)
            if near is not None and math.dist(near, match.at) <= RIGHT:
                unused.remove(near)
                right += 1
            else:
                wrong.append(match)
        judged[kind] = (right, wrong, unused)
    return judged


def score(found: list[darkelixir.Found], truth: dict) -> dict[str, tuple[int, int, int]]:
    """Per kind: (right, wrong, missed)."""
    return {kind: (right, len(wrong), len(missed)) for kind, (right, wrong, missed) in judge(found, truth).items()}


def mistakes(labels: dict) -> list[str]:
    """What's wrong with the hand-written labels, "<screenshot>: <what>" each.
    A slip would otherwise count as a base with nothing on it, or drop it."""
    wrong = []
    for name, truth in labels.items():
        said = [f'no "{key}"' for key in KEYS if key not in truth]
        said += [f'unknown "{key}"' for key in truth if key not in KEYS + OLD_KEYS]
        if "source" in truth and truth["source"] not in SOURCES:
            said.append(f'source "{truth["source"]}" is not {" or ".join(SOURCES)}')
        said += [f"drill {drill} doesn't end in {', '.join(STATES)}" for drill in truth.get("drill", [])
                 if not (isinstance(drill, list) and len(drill) == 3 and drill[2] in STATES)]
        wrong += [f"{name}: {what}" for what in said]
    return wrong


def _start(templates: str) -> None:
    global _vision
    cv2.setNumThreads(1)  # the workers would only fight over the same cores
    _vision = Vision(TemplateLibrary(templates))
    for folder in darkelixir.FOLDERS.values():
        if _vision.library.has(folder):
            _vision.library.get(folder)  # or each worker's first base is charged for reading them


def _search(path: str):
    """(matches, seconds, whether pictures were left untried, screen shape)
    for one base, or ``None`` if its screenshot can't be read."""
    screen = imagefile.read(path)
    if screen is None:
        return None
    looks: list[float] = []

    def clock() -> float:
        looks.append(time.monotonic())
        return looks[-1]

    began = time.perf_counter()
    found = darkelixir.find(_vision, screen, clock=clock)
    took = time.perf_counter() - began
    # (find reads the clock once for its deadline, then before each picture)
    return found, took, bool(looks) and looks[-1] > looks[0] + darkelixir.LOOK_FOR, screen.shape


def _why_missed(at: tuple[int, int], inside: np.ndarray) -> str:
    (x, y), (h, w) = at, inside.shape
    return "not recognised" if 0 <= x < w and 0 <= y < h and inside[y, x] else "outside the area"


def _share(part: int, whole: int) -> str:
    return f"{part / whole:.0%} ({part}/{whole})" if whole else "-"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Score the dark elixir finder against labelled bases.")
    parser.add_argument("labels", type=Path)
    parser.add_argument("--half", choices=("test", "cut"))
    parser.add_argument("--source", choices=SOURCES)
    parser.add_argument("--templates", type=Path, default=HERE.parent / "templates")
    args = parser.parse_args(argv)
    labels = json.loads(args.labels.read_text(encoding="utf-8-sig"))
    wrong = mistakes(labels)
    if wrong:
        print("Mistakes in the labels (nothing scored):", *(f"  {line}" for line in wrong), sep="\n")
        return 1
    chosen = [(name, truth) for name, truth in sorted(labels.items())
              if args.half in (None, half(Path(name).name)) and args.source in (None, truth["source"])]
    jobs = [str(args.labels.parent / name) for name, truth in chosen]
    workers = min(WORKERS, os.cpu_count() or 1, len(jobs))
    results = []
    if jobs:
        with ProcessPoolExecutor(workers, multiprocessing.get_context("spawn"), _start, (str(args.templates),)) as pool:
            results = list(pool.map(_search, jobs))

    totals = {kind: [0, 0, 0] for kind in (darkelixir.DRILL, darkelixir.STORAGE)}  # right, wrong, missed
    times, late, wrong_lines, missed_lines, base_lines, unreadable = [], 0, [], [], [], []
    for (name, truth), result in zip(chosen, results):
        if result is None:
            unreadable.append(name)
            continue
        found, took, out_of_time, shape = result
        inside = darkelixir.area(shape)
        times.append(took)
        late += out_of_time
        base_line = f"  {name}  TH{truth['town_hall']}"
        for kind, (right, wrong, missed) in judge(found, truth).items():
            counts = (right, len(wrong), len(missed))
            totals[kind] = [a + b for a, b in zip(totals[kind], counts)]
            base_line += f"  {kind} {right} {len(wrong)} {len(missed)}"
            missed_lines += [f"  {name}  {kind}  {list(at)}  {_why_missed(at, inside)}" for at in missed]
            wrong_lines += [f"  {name}  {kind}  {f.at}  {f.score:.2f}" for f in wrong]
        base_lines.append(base_line)

    print(f"Half: {args.half or 'both'}. Source: {args.source or 'both'}.")
    print(f"{len(times)} of {len(labels)} labelled bases, {workers} workers at once (1 OpenCV thread each)")
    if any(truth["source"] == "visited" for _, truth in chosen):
        print("The fixed area isn't meant for visited bases: they sit elsewhere on the screen and are bigger.")
    print(f"{'':<8} {'precision':<16} found")
    for kind, (right, wrong, missed) in totals.items():
        print(f"{kind:<8} {_share(right, right + wrong):<16} {_share(right, right + missed)}")
    spent = f"median {statistics.median(times):.2f} s, longest {max(times):.2f} s" if times else "median -, longest -"
    print(f"Time a base (one search for both kinds): {spent}")
    print(f"Bases that reached the {darkelixir.LOOK_FOR} s limit: {late} of {len(times)} (pictures left untried)")
    if wrong_lines:
        print("Wrong matches:", *wrong_lines, sep="\n")
    if missed_lines:
        print("Missed:", *missed_lines, sep="\n")
    if base_lines:
        print("By base (right, wrong, missed):", *base_lines, sep="\n")
    if unreadable:
        print("Screenshots that can't be read (not scored):", *(f"  {name}" for name in unreadable), sep="\n")
    return 1 if unreadable else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
