"""The search minimums that suit a Town Hall or the storages, and ones no base meets."""

from __future__ import annotations

# The search minimums a new profile starts with. The first time the home
# storages are read, minimums all still at these are set from what the
# storages hold instead (bigger storages: a higher town hall, richer bases).
SEARCH_DEFAULTS = {"gold": 300_000, "elixir": 300_000, "dark": 0}
SEARCH_SHARES = {"gold": 0.025, "elixir": 0.025, "dark": 0.01}
SEARCH_STEPS = {"gold": 50_000, "elixir": 50_000, "dark": 1_000}  # rounded to these


# Gold and elixir a base should offer, by your Town Hall: about 1 base in 4
# searched offering both (each Next costs gold). From the farms' own searches
# (2026-10/11): of the bases seen, 24% offered 5,000 at Town Hall 2, 21%
# 10,000 at TH3, ~35% 30,000 at TH4, 43% 1M and 57% 800k at TH14, 15% 900k
# at TH18; the Town Halls between follow the curve. Dark elixir stays 0:
# with "Any one is enough" off, a base would need it as well.
SEARCH_BY_TOWN_HALL = {1: 1_000, 2: 5_000, 3: 10_000, 4: 30_000, 5: 60_000, 6: 100_000, 7: 150_000,
                       8: 200_000, 9: 300_000, 10: 400_000, 11: 500_000, 12: 600_000, 13: 750_000,
                       14: 900_000}
# Town Hall 15 and up. Bases there offer a median 1.4M gold+elixir; replaying 194
# scouted (4.2 s a Next) puts the most loot an hour at 1.2M-1.5M each (900k: about 13% less).
SEARCH_TOP = 1_200_000
MAX_TOWN_HALL = 19
# The amounts before 1.5.3: minimums still at one of these were never typed
# in, so they move to the new ones.
_OLD_BY_TOWN_HALL = {1: 1_000, 2: 3_000, 3: 10_000, 4: 25_000, 5: 50_000, 6: 80_000, 7: 120_000,
                     8: 160_000, 9: 200_000, 10: 250_000, 11: 300_000, 12: 350_000, 13: 400_000,
                     14: 450_000, 15: 500_000}


def town_hall_minimums(town_hall: int) -> dict[str, int]:
    """The search minimums that suit ``town_hall``."""
    amount = SEARCH_BY_TOWN_HALL.get(town_hall, SEARCH_TOP if town_hall > 14 else SEARCH_BY_TOWN_HALL[1])
    return {"gold": amount, "elixir": amount, "dark": 0}


# Small storages (a low Town Hall): a share of them is under a step, so the
# minimum is the Town Hall amount that's at most this share of the storage
# (a 16,000 gold storage asks 5,000, a Town Hall 2's) rather than a whole
# step, which no base near that Town Hall offers.
SMALL_STORAGE_SHARE = 0.35


def _storage_minimum(kind: str, held: int) -> int:
    step, share = SEARCH_STEPS[kind], SEARCH_SHARES[kind]
    if kind != "dark" and held * share < step:
        fits = [v for v in SEARCH_BY_TOWN_HALL.values() if v <= min(held * SMALL_STORAGE_SHARE, step)]
        return max(fits, default=SEARCH_BY_TOWN_HALL[1])
    return max(step, round(held * share / step) * step)


def _from_storage(storage: dict[str, int]) -> dict[str, int]:
    if not {"gold", "elixir"} <= set(storage):
        return {}
    return {k: _storage_minimum(k, storage[k]) for k in SEARCH_SHARES if k in storage}


def search_minimums_for(storage: dict[str, int], current: dict[str, int],
                        town_hall: int | None = None, by_hand: bool = False) -> dict[str, int]:
    """The search minimums to set, if the ``current`` ones were never set by
    hand (still the defaults, or what this set before): from the
    ``town_hall`` when it's known, else from what the storages hold
    (``storage``). Only those that change; none when set by hand
    (``by_hand``: typed in the window, whatever the amounts)."""
    if by_hand:
        return {}
    fitted = _from_storage(storage)
    untouched = [SEARCH_DEFAULTS, *(town_hall_minimums(t) for t in range(1, MAX_TOWN_HALL + 1)),
                 *({**SEARCH_DEFAULTS, "gold": v, "elixir": v} for v in _OLD_BY_TOWN_HALL.values())]
    # (the lowest older versions set from small storages: a whole step)
    untouched.append({**SEARCH_DEFAULTS, "gold": SEARCH_STEPS["gold"], "elixir": SEARCH_STEPS["elixir"]})
    if fitted:
        untouched.append({**SEARCH_DEFAULTS, **fitted})
    if current not in untouched:
        return {}
    target = town_hall_minimums(town_hall) if town_hall else fitted
    return {k: v for k, v in target.items() if current.get(k) != v}


# More than any base offers to loot (the richest seen give about half): a
# minimum above it is a typo (an extra zero, say), and every base is skipped.
MOST_LOOT = {"gold": 5_000_000, "elixir": 5_000_000, "dark": 50_000}


def minimums_in_use(minimums: dict[str, int]) -> dict[str, int]:
    """Of all the search ``minimums``, those a base is judged on. One of 0 is
    none at all (counted as met, "any one is enough" would take every base)."""
    return {k: minimums[k] for k in ("gold", "elixir", "dark") if minimums.get(k)}


def unreachable_minimums(minimums: dict[str, int]) -> dict[str, int]:
    """The minimums no base ever meets: resource -> its minimum."""
    return {k: v for k, v in minimums.items() if k in MOST_LOOT and v > MOST_LOOT[k]}


def unreachable_note(resource: str, minimum: int, match_any: bool) -> str:
    """What a minimum no base meets means for the search, in words."""
    name = "dark elixir" if resource == "dark" else resource
    most = f"{MOST_LOOT[resource] / 1_000_000:g}M" if MOST_LOOT[resource] >= 1_000_000 \
        else f"{MOST_LOOT[resource] // 1_000}k"
    effect = "this one is never met" if match_any else "every base will be skipped"
    return f"No base offers {minimum:,} {name} (under {most}): {effect}. An extra zero?"
