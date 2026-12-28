"""Which picker plans and commands best? Runs the hand-made cases
(commander_cases.py) past COCFARM's own rules, the built-in "auto" strategy
(plans only) and Ollama models already downloaded.

    python tests/compare_commanders.py                    # the rules and "auto"
    python tests/compare_commanders.py qwen3-vl:2b ...    # and these models

Not a test: it needs Ollama, and says how fast *this* PC answers."""

import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]

import commander_cases  # noqa: E402

from farmbot import ai, commander, strategies  # noqa: E402
from farmbot.config import AttackConfig  # noqa: E402

URL = "http://localhost:11434"
PATIENCE = 30.0  # s an answer may take here: longer than in a battle, to measure how long it takes


class Auto:
    """The built-in strategy for the Town Hall, whatever the army."""
    name = '"auto" strategy'
    instant = True

    def plan(self, state, menus, timeout, attack=None):
        chosen = strategies.for_level(state["town_hall"], strategies.FARM if state["mode"] == "farming" else strategies.WAR)
        wants = {"strategy": chosen.name if chosen else "as set"}
        if chosen:
            wants.update(waves="all", hero_walk=chosen.settings["hero_walk"], funnel=chosen.settings["funnel"])
        return {p: [c.key for c in menus[p]].index(w) + 1 for p, w in wants.items() if w in [c.key for c in menus[p]]}


def run(by, live=True):
    """One picker over the cases: its rows, plan parts, times and answers off the lists."""
    plans, orders, parts, wrong, notes = [], [], {}, {"plan": 0, "order": 0}, []
    for case in commander_cases.PLANS:
        began = time.perf_counter()
        try:
            data = by.plan(case["state"], case["menus"], PATIENCE, AttackConfig())
        except ai.AIError as exc:
            data = None
            notes.append(f"{case['name']}: {exc}")
        took = time.perf_counter() - began
        made = commander.read_plan(data, case["menus"], by.name)
        if made is None and not isinstance(by, Auto):
            wrong["plan"] += 1
        picked = vars(made) if made else {
            p: case["menus"][p][data[p] - 1].key for p in data} if isinstance(by, Auto) else {}
        judged = {p: picked.get(p) in case["good"][p] for p in case["good"]
                  if not isinstance(by, Auto) or p not in ("side", "spells")}  # ("auto" doesn't choose those)
        for p, fine in judged.items():
            parts.setdefault(p, []).append(fine)
        mistake = any(picked.get(p) in case["bad"][p] for p in case["bad"])
        plans.append((all(judged.values()), mistake, took))
        if not all(judged.values()) or mistake:
            notes.append(f"plan, {case['name']}: " + ", ".join(
                f"{p} {picked.get(p)!r} (fine: {', '.join(case['good'][p])})" for p, ok in judged.items() if not ok))
    for case in commander_cases.ORDERS if live else ():
        plain = case["options"]
        began = time.perf_counter()
        try:
            data = by.order(case["state"], plain, PATIENCE)
        except ai.AIError as exc:
            data = None
            notes.append(f"{case['name']}: {exc}")
        took = time.perf_counter() - began
        i = commander._picked(data.get("order"), plain) if isinstance(data, dict) else None
        key = plain[i]["key"] if i is not None else None
        wrong["order"] += key is None
        orders.append((key in case["good"], key in case["bad"], took))
        if key not in case["good"]:
            notes.append(f"order, {case['name']}: {key!r} (fine: {', '.join(case['good'])})")
    return plans, orders, parts, wrong, notes


def line(name, plans, orders, parts, wrong):
    def share(rows, i=0):
        return f"{sum(r[i] for r in rows)}/{len(rows)}" if rows else "-"

    def seconds(rows):
        times = sorted(r[2] for r in rows)
        return f"{statistics.median(times):.1f} / {times[-1]:.1f}" if times else "-"

    late = sum(r[2] > commander.PLAN_TIMEOUT for r in plans), sum(r[2] > commander.ORDER_TIMEOUT for r in orders)
    per = " ".join((f"{sum(parts[p])}/{len(parts[p])}" if p in parts else "-").rjust(7) for p in ("strategy", "side", "waves", "hero_walk"))
    print(f"{name:<18} {share(plans):>6} {share(plans, 1):>8} {seconds(plans):>12} | {per} | {share(orders):>6} "
          f"{share(orders, 1):>8} {seconds(orders):>12} | {wrong['plan'] + wrong['order']:>7} {late[0]:>5} {late[1]:>6}")


def main(models):
    print(f"{len(commander_cases.PLANS)} plans, {len(commander_cases.ORDERS)} orders. Times: median / longest, seconds. "
          f"Late: plans over {commander.PLAN_TIMEOUT:.0f} s, orders over {commander.ORDER_TIMEOUT:.0f} s.\n")
    print(f"{'':<18} {'PLANS':>6} {'mistakes':>8} {'time':>12} | {'strat':>7} {'side':>7} {'waves':>7} {'walk':>7} | "
          f"{'ORDERS':>6} {'mistakes':>8} {'time':>12} | {'invalid':>7} {'late':>5} {'late':>6}")
    known, told = commander.knowledge(), []
    for by, live in [(commander.Scorer(known), True), (Auto(), False)] + [
            (commander.Ollama(known, URL, m), True) for m in models]:
        name = getattr(by, "model", "") or {"scorer": "COCFARM's rules"}.get(by.name, by.name)
        if not by.instant:
            began = time.perf_counter()
            try:  # (loaded before it's timed, as commander.warm does before a battle)
                by._ask("Answer with JSON only.", "{\"order\": 1}", {"order": 1}, 120)
            except ai.AIError as exc:
                print(f"{name:<18} not tested: {exc}")
                continue
            told.append(f"{name}: {time.perf_counter() - began:.1f} s to load")
        *found, notes = run(by, live)
        line(name, *found)
        told += [f"{name}: {n}" for n in notes]
    print("\n" + "\n".join(told))


if __name__ == "__main__":
    main(sys.argv[1:])
