"""How quick the window is: every page, tab and fold opened, and pages scrolled.

    python tools/gui_bench.py --save before.json            # measure
    python tools/gui_bench.py --compare before.json         # measure, and show both
    python tools/gui_bench.py --profile "Upgrades"          # where the time goes in the actions named so

It opens the real window off screen, in a folder of its own that's thrown
away after: no emulator is looked for, no farm can start, and your settings
aren't read. Settings that show others are switched on, so every fold is there.

For each action (ms):
  click    until the window has answered: the click handled and drawn
  freeze   the longest the window's thread was held, from the click until it's settled
  ready    until everything the click asked for is there and still (a page made in pieces: its last piece)
  frame    the slowest frame once it's moving
The median of ``--runs`` windows, each a process of its own (a page opens for
the first time once). Pages aren't made ahead here, so a first open is the worst case;
"made ahead" then times that work, as it runs while nobody uses the window.
Compare two versions one straight after the other, on a PC that's doing nothing else:
--code runs this same script on another copy of COCFARM.
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLICK, FRAME, FREEZE = 50, 16, 100  # the targets, ms
SWITCHES = ("upgrade.enabled", "upgrade.equipment", "walls.enabled", "clan.donate", "clan_games.enabled",
            "builder.upgrade", "builder.walls", "war.enabled", "capital.raid", "schedule.enabled", "schedule.breaks",
            "human.enabled")


def measure(folder: Path, code: Path, profile: str = "") -> dict[str, dict[str, float]]:
    """One window's numbers: action -> {click, freeze, ready, frame}."""
    sys.path.insert(0, str(code))
    os.chdir(folder)
    from farmbot import claims, instances, onboarding
    from farmbot.config import Config, save_config

    instances.emulators = lambda: []
    instances.choices = lambda cfg=None: []
    onboarding.start_if_new = lambda path: False
    claims.FOLDER = folder / "claims"
    config = Config()
    config.bot.check_updates = False
    for path in SWITCHES:
        section, key = path.split(".")
        assert hasattr(getattr(config, section), key), f"No setting {path}"
        setattr(getattr(config, section), key, True)
    config.clan.donate_by = "same"  # (shows "The army")
    save_config(config, folder / "farmbot.toml")

    from PySide6.QtCore import QAbstractAnimation, QEventLoop, Qt, QTimer
    from PySide6.QtTest import QTest

    from farmbot import gui

    if hasattr(gui, "motion"):  # (an older copy may follow this PC's "Animation effects": measured moving)
        gui.motion.enabled = lambda: True
    window_class = gui.FarmbotWindow
    window_class.IDLE_BEFORE_PAGES = 1e9  # nothing made ahead: each first open is measured
    window_class.scan_emulators = lambda self, *a, **k: None
    window_class.start = lambda self, *a, **k: None
    window_class._whats_new = window_class._after_update = lambda self, *a, **k: None
    app = gui.create_app()
    window = window_class(str(folder / "farmbot.toml"))
    window.resize(1160, 780)
    window.show()

    beats: list[float] = []
    beat = QTimer()
    beat.setTimerType(Qt.PreciseTimer)
    beat.timeout.connect(lambda: beats.append(time.perf_counter()))
    beat.start(1)

    def wait(ms: int) -> None:
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    results: dict[str, dict[str, float]] = {}

    def busy() -> bool:
        """Still making something, or moving?"""
        making = getattr(window, "is_making", None)  # (versions before it made everything within the click)
        return bool(making and making()) or any(a.state() == QAbstractAnimation.Running
                                                for f in seen for a in [f.expandAni])

    seen: list = []  # the folds of the page in view

    def act(name: str, do, settle: int = 120) -> None:
        wait(30)
        profiler = None
        if profile and profile.lower() in name.lower():
            import cProfile

            profiler = cProfile.Profile()
            profiler.enable()
        beats.clear()
        start = time.perf_counter()
        do()
        handled = time.perf_counter()
        app.processEvents()  # its first frame drawn
        answered = time.perf_counter()
        if profiler is not None:
            import pstats

            profiler.disable()
            print(f"\n=== {name}")
            stats = pstats.Stats(profiler)
            stats.sort_stats("tottime").print_stats(12)
            stats.sort_stats("cumulative").print_stats(r"gui(\.py|parts)", 40)
            stats.print_callers(r"setStyleSheet|setParent|nt\.stat|compile")
        ready = answered
        while busy() and ready - start < 10:
            wait(4)
            ready = time.perf_counter()
        wait(settle)
        times = [answered, *(b for b in beats if b > answered)]
        gaps = [b - a for a, b in zip(times, times[1:])] or [0.0]
        results[name] = {"click": (answered - start) * 1000, "freeze": max(answered - start, *gaps) * 1000,
                         "frame": max(gaps) * 1000, "ready": (ready - start) * 1000,
                         "handler": (handled - start) * 1000}

    measured = set()
    wait(1500)
    for page_name in window._page_order:
        item = window.navigationInterface.widget(window._shells[page_name].objectName() if page_name in window._shells
                                                 else window.pages[page_name].objectName())
        if page_name != window.current_page():
            act(f"open {page_name}", lambda item=item: item.click())
        page = window.pages[page_name]
        tabs = list(page.tab_pages) if isinstance(page, gui.TabbedPage) else [None]
        for n, tab in enumerate(tabs):
            place = f"{page_name} / {page.tabs.items[tab].text()}" if tab else page_name
            if n:
                act(f"open {place}", lambda tab=tab: page.tabs.items[tab].click())
            body = page.tab_pages[tab] if tab else page
            seen[:] = body.findChildren(gui.FoldCard)
            done = set()
            while True:  # (a fold may hold others, there once it's open)
                fold = next((f for f in body.findChildren(gui.FoldCard) if id(f) not in done and f.isVisibleTo(body)
                             and not gui._folded_in(f)), None)
                if fold is None:
                    break
                done.add(id(fold))
                measured.add(id(fold))
                title = f"{place} / {gui.card_title(fold)}"
                button = fold.card.expandButton
                body.ensureWidgetVisible(fold.card, 0, 200)
                for step in ("first open", "close", "open again"):
                    act(f"{title}: {step}", button.click)
            bar = body.verticalScrollBar()
            if bar.maximum() > 0:
                slowest = 0.0
                for i in range(41):
                    began = time.perf_counter()
                    bar.setValue(bar.maximum() * i // 40)
                    app.processEvents()
                    slowest = max(slowest, time.perf_counter() - began)
                results[f"scroll {place}"] = {"click": 0.0, "freeze": slowest * 1000, "frame": slowest * 1000,
                                              "ready": 0.0, "handler": 0.0}
    # Everything's made by now: what a change of a setting takes.
    window.show_page("Home village", "attacking")
    wait(300)
    seen[:] = []
    switch = window.bindings["upgrade.enabled"].widgets[0]
    amount = window.bindings["search.min_gold"].widgets[0]
    act("set a switch that shows others: off", lambda: switch.setChecked(False))
    act("set a switch that shows others: on", lambda: switch.setChecked(True))
    act("set a plain switch", window.bindings["human.enabled"].widgets[0].click
        if hasattr(window.bindings["human.enabled"].widgets[0], "click")
        else lambda: window.bindings["human.enabled"].widgets[0].setChecked(False))
    act("type in an amount", lambda: QTest.keyClick(amount, Qt.Key_5))
    act("change the theme", lambda: (window.bindings["bot.theme"].set("light"), window._changed()), settle=400)
    for fold in (f for p in window.pages.values() for f in p.findChildren(gui.FoldCard)):
        if id(fold) not in measured:
            print(f"Not measured (hidden): {gui.card_title(fold)}")

    # A window straight after its start: the first search, then what's made ahead.
    second = window_class(str(folder / "farmbot.toml"))
    window.hide()
    second.resize(1160, 780)
    second.show()
    window = second
    wait(1200)
    act("first search (Ctrl+F, a letter)", lambda: (second.find_setting.open(), QTest.keyClick(second.find_setting.box, Qt.Key_W)))
    wait(1500)
    n = 0
    while (make := second._idle_build()) is not None and n < 200:
        n += 1
        with second._unseen():
            act(f"made ahead {n}", make, settle=20)
    ahead = [results.pop(k) for k in list(results) if k.startswith("made ahead")]
    if ahead:
        results["made ahead: the longest"] = {k: max(r[k] for r in ahead) for k in ahead[0]}
    beat.stop()
    return results


def missed(name: str, row: dict[str, float]) -> list[str]:
    return [k for k, most in (("click", CLICK), ("frame", FRAME), ("freeze", FREEZE)) if row[k] > most]


def report(rows: dict[str, dict[str, float]], before: dict[str, dict[str, float]] | None = None) -> None:
    kinds = {"Pages and tabs, first open": lambda n: n.startswith("open "),
             "Folds, first open": lambda n: n.endswith(": first open"),
             "Folds, close and open again": lambda n: n.endswith((": close", ": open again")),
             "Scrolling": lambda n: n.startswith("scroll "),
             "Settings, search and making ahead": lambda n: n.startswith(("set ", "type ", "change ", "first search",
                                                                          "made ahead"))}
    for title, belongs in kinds.items():
        names = [n for n in rows if belongs(n)]
        if not names:
            continue
        print(f"\n{title}\n{'':64}{'click':>13}{'freeze':>13}{'ready':>13}{'frame':>13}")
        for n in names:
            cells = "".join(f"{(f'{before[n][k]:.0f}>' if before and n in before else '') + f'{rows[n][k]:.0f}':>13}"
                            for k in ("click", "freeze", "ready", "frame"))
            print(f"{n[:63]:64}{cells}  {'! ' + ', '.join(missed(n, rows[n])) if missed(n, rows[n]) else ''}")
        for label, data in (("before", before), ("now", rows)):
            if data:
                have = [data[n] for n in names if n in data]
                print(f"  {label}: worst click {max(r['click'] for r in have):.0f}, freeze "
                      f"{max(r['freeze'] for r in have):.0f}, ready {max(r['ready'] for r in have):.0f}, frame {max(r['frame'] for r in have):.0f}; "
                      f"over target: {sum(bool(missed('', r)) for r in have)} of {len(have)}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--save", type=Path)
    parser.add_argument("--compare", type=Path)
    parser.add_argument("--profile", default="", metavar="WORDS")
    parser.add_argument("--scale", default="1", help="Windows' display scaling: 1, 1.5, 2")
    parser.add_argument("--code", type=Path, default=ROOT, help="the copy of COCFARM to measure")
    parser.add_argument("--one", type=Path, help=argparse.SUPPRESS)  # one window, in this folder
    args = parser.parse_args()
    if args.one:
        rows = measure(args.one, args.code, args.profile)
        (args.one / "result.json").write_text(json.dumps(rows), encoding="utf-8")
        sys.stdout.flush()
        os._exit(0)  # (no window to close down nicely)
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_FONTDIR": "C:/Windows/Fonts",
           "QT_SCALE_FACTOR": args.scale, "PYTHONIOENCODING": "utf-8"}
    runs = []
    for _ in range(1 if args.profile else args.runs):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            command = [sys.executable, str(Path(__file__).resolve()), "--one", folder, "--profile", args.profile,
                       "--code", str(args.code.resolve())]
            done = subprocess.run(command, env=env, cwd=folder, timeout=600)
            result = Path(folder) / "result.json"
            if not result.exists():
                print(f"The window failed (exit code {done.returncode})")
                return 1
            runs.append(json.loads(result.read_text(encoding="utf-8")))
    rows = {name: {k: statistics.median(r[name][k] for r in runs if name in r) for k in runs[0][name]}
            for name in runs[0]}
    before = json.loads(args.compare.read_text(encoding="utf-8")) if args.compare else None
    report(rows, before)
    if args.save:
        args.save.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
