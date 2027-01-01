"""Android Build list observations and the independent checks required to pay."""

from __future__ import annotations

import logging
import re
import time

from farmbot import gamedata, hud, redact

log = logging.getLogger(__name__)

# What the Builder Base's builders may upgrade, what they should first: the army's buildings, the loot's,
# the defenses, the traps. Its heroes, walls and hall are the player's, as in the home village.
BUILDER_BUILDINGS = (
    "Star Laboratory", "Builder Barracks", "Reinforcement Camp", "Army Camp", "Healing Hut", "Clock Tower",
    "Gold Storage", "Elixir Storage", "Gold Mine", "Elixir Collector", "Gem Mine",
    "X-Bow", "Roaster", "Giant Cannon", "Mega Tesla", "Lava Launcher", "Guard Post", "Archer Tower", "Air Bombs",
    "Crusher", "Hidden Tesla", "Multi Mortar", "Double Cannon", "Firecrackers", "Cannon", "O.T.T.O's Outpost",
    "Mega Mine", "Mine", "Push Trap", "Spring Trap",
)
# The balance may take a moment to show what was paid.
DEBIT_LOOKS = 4
DEBIT_WAIT = 0.7  # s between them


def duration(text: str) -> int | None:
    """Parse the English timer, rejecting partial numbers and reordered units."""
    text = text.lower()
    if re.search(r"\d\s+(\d|[silo]\d?\s*[dhms])", text):
        return None  # Two numbers without a unit between them aren't one timer.
    plain = "".join(text.split())
    # The game's 0, 5 and 1 are often read as letters: "3Om Os", "Sd", "16h 5Im".
    # Seconds come last, so an "s" in front of another unit is always a 5.
    plain = re.sub(r"(?<=[\dsildhm])o(?=[dhms])", "0", plain)
    plain = re.sub(r"s(?=[\dil]?[dhm])", "5", plain)
    plain = re.sub(r"[il](?=\d?[dhm])", "1", plain)
    match = re.fullmatch(
        r"(?:(\d{1,2})d)?(?:(\d{1,2})h)?(?:(\d{1,2})m)?(?:(\d{1,2})s)?", plain
    )
    if not match:
        return None
    days, hours, minutes, seconds = map(int, match.groups("0"))
    if hours >= 24 or minutes >= 60 or seconds >= 60:
        return None
    total = ((days * 24 + hours) * 60 + minutes) * 60 + seconds
    return total if 0 < total <= 31 * 86400 else None


def durations(screen, rows):
    """One narrow OCR pass on the current frame. The clock sits one icon
    height above the price, even when the device has a camera inset."""
    if not rows:
        return {}
    left = max(0, min(r.x - round(6.5 * r.h) for r in rows))
    right = max(r.x - round(0.55 * r.h) for r in rows)
    if right <= left:
        return {}
    try:
        lines = redact.read_text(screen[:, left:right], 2.0) or []
    except (OSError, ValueError, RuntimeError) as exc:
        log.warning("Plan: timers unreadable; leaving finish dates unknown: %s", exc)
        return {}
    timers = [(box.y + box.h / 2, duration(value)) for box, value in lines]
    found = {}
    for row in rows:
        matches = [t for y, t in timers if 0.75 * row.h < row.y - y < 1.5 * row.h]
        if len(matches) == 1 and matches[0]:
            found[row] = matches[0]
        else:
            log.debug("Plan: no unique timer above price at y=%d", row.y)
    return found


# The "Upgrade time" box right of an upgrade window's Confirm, from the middle
# of that word, in its heights: x from, to, y from, to.
TIME_BOX = (4.6, 13.0, -0.8, 3.8)


def window_duration(screen, confirm):
    """How long the upgrade takes whose window is open, None if that can't be read."""
    left, right, top, bottom = (round(side * confirm.h) for side in TIME_BOX)
    area = screen[
        max(confirm.y + top, 0) : confirm.y + bottom,
        confirm.x + left : confirm.x + right,
    ]
    if not area.size:
        return None
    try:
        lines = redact.read_text(area, 2.0) or []
    except (OSError, ValueError, RuntimeError) as exc:
        log.warning("Plan: the upgrade's time is unreadable: %s", exc)
        return None
    found = [seconds for _, text in lines if (seconds := duration(text))]
    if len(found) == 1:
        return found[0]
    log.info("Plan: no upgrade time in the window: %s", [text for _, text in lines])
    return None


def eligible_names(game, tab, rows, lst):
    from farmbot.tasks import row_names

    allowed = {
        "buildings": BUILDER_BUILDINGS,
        "army": gamedata.TROOPS.values(),
    }.get(tab) if lst.builder_base else {
        "buildings": row_names.PICKABLE,
        "army": row_names.RESEARCHABLE,
        "pets": gamedata.PETS.values(),
    }.get(tab)
    if not allowed:
        return {}
    which = "buildings" if tab == "buildings" else "research"
    names = row_names.names(game, rows, lst, which) or {}
    return {row: name for row, name in names.items() if name in allowed}


class UnverifiedPayment(Exception):
    """The current upgrade list and its budget can no longer be trusted."""


def spend(game, row, budget, read_resources, what, lst):
    """Check the live row again. A forecast is never permission to spend."""
    from farmbot.tasks import upgrade

    mobile = getattr(game, "mobile", None)
    if mobile and mobile.unverified:
        raise UnverifiedPayment("earlier payment not verified")
    touch = getattr(game.device, "player_touch", None)
    name = upgrade._phone_job(game, row, lst)
    if (
        not name
        or row.price <= 0
        or row.price > budget[row.kind]
        or touch != getattr(game.device, "player_touch", None)
        or (mobile and not mobile.can_pay(game.list_tab[1], lst.builder_base))
    ):
        log.warning(
            "Upgrades: no confirmed eligible %s with a free slot and budget", what
        )
        return upgrade.FAILED

    tab = game.list_tab[1]
    kept = getattr(budget, "kept", {}).get(row.kind, 0)
    expected = budget[row.kind] + kept - row.price
    uncertain = True
    if mobile:
        # (A Builder Base window shows the time elsewhere: its row has it too.)
        mobile.window_time = durations(game.screen, [row]).get(row) if lst.builder_base else None
    try:
        outcome = upgrade.upgrade_row(game, row, lst)
        if not upgrade.started(outcome):
            uncertain = False
            return outcome
        if outcome == upgrade.PLACED:
            raise UnverifiedPayment("unexpected new building placement")
        right = game.size[0] - hud.inset(game, measure_now=False)
        shift = round(
            upgrade.HUD_SHIFT_PX * upgrade.tab_scale(game.screen[:, :right], lst)
        )
        for look in range(DEBIT_LOOKS):
            if look:
                game.wait(DEBIT_WAIT)
            # (Nobody has seen yet whether the Builder Base's list stays open after a payment.)
            aside = not lst.builder_base or upgrade.list_shown(game)
            after = read_resources(shift if aside else 0)
            if after is not None and getattr(after, row.kind) == expected:
                break
        # The normal resource reader also returns 0 for an unreadable dark bar.
        if mobile and row.kind == "dark" and expected == 0:
            from farmbot.tasks import search

            if search._own(game, mobile.bot.config.regions, "own_dark", shift) != 0:
                raise UnverifiedPayment(f"dark elixir unreadable after {name}")
        if (
            after is None
            or getattr(after, row.kind) != expected
            or touch != getattr(game.device, "player_touch", None)
            or (mobile and mobile.current_player() != mobile.key)
        ):
            raise UnverifiedPayment(
                f"could not confirm the exact debit for {name}: {expected:,} {row.kind} expected, {after} read"
            )
        uncertain = False
    finally:
        if uncertain and mobile:
            mobile.uncertain_payment(name)
    budget[row.kind] -= row.price
    if mobile:
        mobile.spent(tab, name, row, after, lst.builder_base)
    log.info("Upgraded %s for %s %s", name, f"{row.price:,}", row.kind)
    return outcome


def observe_builders(game, lst):
    """Read what the builders can start, as the list opens. It opens with the
    filter it had, often this bot's own from the last payment, which can hide
    every upgrade there is loot for: once a run, it's then read without one.
    A quick visit leaves the filter be when an earlier run saw the whole list."""
    from farmbot.mobile import progress
    from farmbot.tasks import upgrade

    session = game.mobile
    slot = progress.slot_of("buildings", lst.builder_base)
    if not upgrade.tab_open(game, "buildings", lst):
        return
    game.list_filtered = False
    session.observe_tab(game, "buildings", lst)
    known = any(offer[0] == slot for offer in session.prices)
    if slot in session.unfiltered or known and (session.quick or not game.list_filtered):
        return
    session.unfiltered.add(slot)
    game.list_tab = (lst.builder_base, "buildings")
    if upgrade.set_filter(game, lst=lst):
        session.observe_tab(game, "buildings", lst)


def observe_busy(game, lst, kinds):
    """Read each busy queue once while the list is open, without selecting a job."""
    from farmbot.tasks import upgrade

    session = game.mobile
    for kind, tab, slot in (("research", "army", "lab"), ("pets", "pets", "pets")):
        if kind not in kinds or slot in session.observed_at:
            continue
        if session.unverified or not upgrade.list_shown(game):
            return
        if upgrade.tab_free(game, tab, lst) == 0:
            if any(offer[0] == slot for offer in session.recalled):
                # What comes next there is known from the last run.
                session.available[slot] = 0
                session.observed_at[slot] = int(time.time())
                continue
            # open_tab records the prices only after verifying the active tab.
            upgrade.open_tab(game, tab, lst)
