"""Keep a run-wide ledger and separate, identified account totals."""

from collections import defaultdict
from dataclasses import asdict

from farmbot.history import sum_loot
from farmbot.tasks.search import Loot


def _sum(rows):
    return dict(excluded=rows.count(None), **asdict(sum_loot(rows)))


def summarize(villages, transfers):
    by_village = {"Home village": defaultdict(list), "Builder Base": defaultdict(list)}
    for village in villages:
        for result in village["results"]:
            by_village[village["name"]][result.get("player")].append(result["credited"])
    for item in transfers:
        name = "Builder Base" if item.get("builder") else "Home village"
        by_village[name][item.get("player")].append(item["credited"])

    totals = []
    for name, changes in by_village.items():
        if not changes:
            continue
        all_rows, accounts = [], {}
        for player, amounts in changes.items():
            rows = [Loot(*amount) if amount is not None else None for amount in amounts]
            all_rows.extend(rows)
            if player:
                accounts[player] = _sum(rows)
        # Unknown accounts still count in History, never on a player's dashboard.
        totals.append(dict(name=name, accounts=accounts, **_sum(all_rows)))
    return totals
