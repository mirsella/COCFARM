"""Android Build list observations and the independent checks required to pay."""

from __future__ import annotations

import logging
import re

from farmbot import gamedata, hud, redact

log = logging.getLogger(__name__)


def duration(text: str) -> int | None:
    """Parse the English timer, rejecting partial numbers and reordered units."""
    if re.search(r"\d\s+\d", text):
        return None  # Two numbers without a unit between them aren't one timer.
    match = re.fullmatch(
        r"(?:(\d{1,2})d)?(?:(\d{1,2})h)?(?:(\d{1,2})m)?(?:(\d{1,2})s)?",
        "".join(text.lower().split()),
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


def eligible_names(game, tab, rows, lst):
    from farmbot.tasks import row_names

    allowed = {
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
        or (mobile and not mobile.can_pay(game.list_tab[1]))
    ):
        log.warning(
            "Upgrades: no confirmed eligible %s with a free slot and budget", what
        )
        return upgrade.FAILED

    tab = game.list_tab[1]
    kept = getattr(budget, "kept", {}).get(row.kind, 0)
    expected = budget[row.kind] + kept - row.price
    uncertain = True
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
        after = read_resources(shift)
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
            raise UnverifiedPayment(f"could not confirm the exact debit for {name}")
        uncertain = False
    finally:
        if uncertain and mobile:
            mobile.uncertain_payment(name)
    budget[row.kind] -= row.price
    if mobile:
        mobile.spent(tab, name, row, after)
    log.info("Upgraded %s for %s %s", name, f"{row.price:,}", row.kind)
    return outcome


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
            # open_tab records the prices only after verifying the active tab.
            upgrade.open_tab(game, tab, lst)
